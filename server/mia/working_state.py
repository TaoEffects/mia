"""Explicit per-conversation WorkingState: gives the model and tools a clean, unambiguous view of
the documents created in this chat, the active pending mail draft (if any), and uploaded files.

Design invariant: NEVER guess or auto-attach a document to a recipient solely by recency.
Every artifact carries a short stable reference (`doc_1`, `draft_1`, `up_1`) and its owner/client metadata
so the model references it explicitly and the server validates ownership strictly.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .db import now as _now


@dataclass(frozen=True)
class DocumentRef:
    ref_id: str  # short handle for the model: doc_1, doc_2...
    file_id: str
    name: str
    mime: str
    tool: str = ""
    client: str = ""
    period: str = ""


@dataclass(frozen=True)
class UploadedRef:
    ref_id: str  # up_1, up_2...
    file_id: str
    name: str
    kind: str
    mime: str


@dataclass(frozen=True)
class DraftRef:
    ref_id: str  # draft_1
    draft_id: str
    state: str
    destinataire: str
    objet: str
    corps: str
    attachment_file_id: str | None = None
    attachment_name: str | None = None


@dataclass
class WorkingState:
    documents: list[DocumentRef] = field(default_factory=list)
    uploaded: list[UploadedRef] = field(default_factory=list)
    active_draft: DraftRef | None = None
    sent_drafts: list[DraftRef] = field(default_factory=list)

    @classmethod
    def build(cls, store, user_id: str, chat_id: str, branch: list[dict]) -> WorkingState:
        """Build the verified WorkingState of a conversation from the persisted branch and DB."""
        docs: list[DocumentRef] = []
        ups: list[UploadedRef] = []
        seen_docs: set[str] = set()
        seen_ups: set[str] = set()

        for msg in branch or []:
            role = msg.get("role")
            for f in msg.get("files", []):
                fid = f.get("id")
                if not fid:
                    continue
                row = store.file_of(user_id, fid) if user_id else store.file_by_id(fid)
                if row is None:
                    continue
                if role == "assistant" and row["kind"] == "document":
                    if fid in seen_docs:
                        continue
                    seen_docs.add(fid)
                    args = f.get("args") if isinstance(f.get("args"), dict) else {}
                    docs.append(DocumentRef(
                        ref_id=f"doc_{len(docs) + 1}",
                        file_id=row["id"],
                        name=row["name"],
                        mime=row["mime"],
                        tool=f.get("tool", ""),
                        client=str(args.get("client") or "").strip(),
                        period=str(args.get("periode") or "").strip(),
                    ))
                elif role == "user" and not row["drawn"] and not row["web"]:
                    if fid in seen_ups:
                        continue
                    seen_ups.add(fid)
                    ups.append(UploadedRef(
                        ref_id=f"up_{len(ups) + 1}",
                        file_id=row["id"],
                        name=row["name"],
                        kind=row["kind"],
                        mime=row["mime"],
                    ))

        active_draft: DraftRef | None = None
        sent_drafts: list[DraftRef] = []
        if chat_id and user_id:
            with store.connect() as c:
                rows = c.execute(
                    "select id, state, created_at, data from mail_drafts "
                    "where user_id = ? and chat_id = ? and state in ('pending', 'sent') "
                    "order by created_at desc limit 10",
                    (user_id, chat_id),
                ).fetchall()
            cutoff = _now() - 1800
            for r in rows:
                try:
                    d = json.loads(r["data"])
                except ValueError:
                    continue
                att = d.get("attachment") or {}
                att_id = att.get("id") if isinstance(att, dict) else None
                att_name = att.get("name") if isinstance(att, dict) else None
                if r["state"] == "pending" and r["created_at"] > cutoff and active_draft is None:
                    active_draft = DraftRef(
                        ref_id="draft_1",
                        draft_id=r["id"],
                        state="pending",
                        destinataire=d.get("destinataire", ""),
                        objet=d.get("objet", ""),
                        corps=d.get("corps", ""),
                        attachment_file_id=att_id,
                        attachment_name=att_name,
                    )
                elif r["state"] == "sent":
                    sent_drafts.append(DraftRef(
                        ref_id=f"sent_{len(sent_drafts) + 1}",
                        draft_id=r["id"],
                        state="sent",
                        destinataire=d.get("destinataire", ""),
                        objet=d.get("objet", ""),
                        corps=d.get("corps", ""),
                        attachment_file_id=att_id,
                        attachment_name=att_name,
                    ))

        return cls(documents=docs, uploaded=ups, active_draft=active_draft, sent_drafts=sent_drafts[:3])

    def resolve_document(self, query: str) -> DocumentRef | None:
        """Resolve an explicit reference (`doc_1`, file_id, exact name, or unambiguous substring) from this chat."""
        q = (query or "").strip()
        if not q:
            return None
        ql = q.lower()
        for d in self.documents:
            if d.ref_id.lower() == ql or d.file_id == q or d.name.lower() == ql:
                return d
        matches = [d for d in self.documents if ql in d.name.lower() or (d.client and ql in d.client.lower())]
        if len(matches) == 1:
            return matches[0]
        return None

    def to_prompt_block(self, lang: str = "fr") -> str:
        """Compact state summary injected into the system context only when the chat has live artifacts."""
        if not self.documents and not self.active_draft and not self.uploaded:
            return ""
        lines: list[str] = []
        if lang == "ja":
            lines.append("この会話の現在の状態（推測せず、下のIDをそのまま使うこと）：")
        else:
            lines.append("État actuel de cette conversation (utilise ces identifiants exacts sans deviner) :")

        if self.documents:
            header = "Documents créés :" if lang == "fr" else "作成した書類："
            lines.append(header)
            for d in self.documents[-8:]:
                meta = f" · client: {d.client}" if d.client else ""
                lines.append(f"- {d.ref_id}: « {d.name} »{meta}")

        if self.active_draft:
            dr = self.active_draft
            pj = f"« {dr.attachment_name} »" if dr.attachment_name else ("aucune" if lang == "fr" else "なし")
            if lang == "fr":
                lines.append(
                    f"Brouillon mail en attente ({dr.ref_id}) : à={dr.destinataire} · objet=« {dr.objet} » · pièce jointe={pj}. "
                    "Pour le modifier sans perdre les autres champs, utilise modifier_brouillon_mail."
                )
            else:
                lines.append(
                    f"未送信メール下書き ({dr.ref_id})：宛先={dr.destinataire} · 件名=「{dr.objet}」 · 添付={pj}。"
                    "一部だけ直すときは modifier_brouillon_mail を使ってください。"
                )

        if self.uploaded:
            header = "Fichiers envoyés par la personne :" if lang == "fr" else "本人が送ったファイル："
            lines.append(header)
            for u in self.uploaded[-6:]:
                lines.append(f"- {u.ref_id}: « {u.name} » ({u.kind})")

        return "\n".join(lines)
