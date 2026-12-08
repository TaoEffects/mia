"""Intelligent per-user persistent memory for Mia.

Design principles:
- Strict per-user isolation (every query & mutation scoped by `user_id`).
- Individually toggleable via `settings["memory_enabled"]` (default True).
- 100% KV-cache safe for hybrid SWA models (Qwen4): on Turn 1 of a chat, relevant memories are
  selected via lightweight SQLite lexical + core-category scoring and PINNED in
  `chat_memory_snapshots(chat_id)`. Every subsequent turn in that chat receives the exact
  byte-identical snapshot, keeping `messages[0]` immutable and preserving SWA checkpoints.
- Distinct from `WorkingState`: never stores temporary invoices, drafts, passwords, credentials,
  IBANs, card numbers, or confidential client details.
- Deferred background consolidation (`MemoryConsolidator`) runs ONLY when the GPU slot is idle
  and no active chat is running, yielding immediately to real user conversations.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import current_user
from .db import Store, new_id, now

log = logging.getLogger("mia")

CATEGORIES = ("preference", "habit", "project", "profile", "correction")
MAX_MEMORIES_PER_USER = 120
MAX_CONTENT_CHARS = 280
MAX_INJECTED = 8
MAX_INJECTED_CHARS = 900

# Deterministic sensitive-content filters: never store secrets, banking info, or client private details.
_SENSITIVE_PATTERNS = (
    re.compile(r"\b(?:mot de passe|password|passwd|mdp|pin|code secret|cle api|api[_ -]?key|token|bearer|secret)\b", re.I),
    re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"),  # IBAN
    re.compile(r"\b(?:\d[ -]*?){13,19}\b"),  # Credit card / NIR / long account numbers
    re.compile(r"\b(?:sk-|ghp_|gho_|AIza|xox[baprs]-|-----BEGIN )", re.I),  # API keys / PEM
    re.compile(r"\b(?:siret|siren)\s*:?\s*\d{9,14}\b", re.I),  # Client/company identifiers
)

_STOPWORDS = {
    "le", "la", "les", "un", "une", "des", "du", "de", "d", "au", "aux", "et", "ou", "en", "dans",
    "pour", "par", "sur", "avec", "sans", "que", "qui", "quoi", "est", "sont", "suis", "etre", "avoir",
    "mon", "ma", "mes", "ton", "ta", "tes", "son", "sa", "ses", "ce", "cette", "ces", "je", "tu", "il",
    "elle", "nous", "vous", "ils", "elles", "me", "te", "se", "ne", "pas", "plus", "très", "bien",
    "fait", "faire", "peux", "veux", "merci", "bonjour", "salut", "oui", "non", "the", "and", "for",
}

_EXTRACTION_CUES = re.compile(
    r"\b(?:j'aime|je prefere|je préfère|j'habite|je travaille|mon projet|ma preference|ma préférence|"
    r"dorénavant|dorenavant|desormais|désormais|toujours|jamais|retiens|n'oublie pas|rappelle-toi|"
    r"en fait|plutot|plutôt|je suis|je fais|mon metier|mon métier|mon entreprise|mon prenom|mon prénom|"
    r"j'utilise|je ne veux plus|arrete de|arrête de|parle-moi|tutoie|vouvoie)\b",
    re.I,
)


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.lower()


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]{2,}", _norm(text))
    return [w for w in words if w not in _STOPWORDS]


_AUTO_CONFIDENTIAL_PATTERNS = (
    re.compile(r"\b(?:facture|devis|bdc|bon de commande|chorus pro)\s+[a-z0-9_-]{3,}\b", re.I),
    re.compile(r"\b[fFdD]20\d{2}-\d{2,5}\b"),
    re.compile(r"\b[\w.+-]+@[\w-]+\.[a-z]{2,}\b", re.I),
)


def is_sensitive(text: str, *, auto: bool = False) -> bool:
    """Return True if text appears to contain credentials, banking details, or (for auto) client/invoice data."""
    if not text:
        return True
    s = text.strip()
    if len(s) < 4:
        return True
    norm = _norm(s)
    for pat in _SENSITIVE_PATTERNS:
        if pat.search(s) or pat.search(norm):
            return True
    if auto:
        for pat in _AUTO_CONFIDENTIAL_PATTERNS:
            if pat.search(s) or pat.search(norm):
                return True
    return False


def memory_enabled(store: Store, user_id: str) -> bool:
    """Persistent memory is enabled per user by default and individually toggleable in Settings."""
    return bool(store.get_settings(user_id).get("memory_enabled", True))


def set_memory_enabled(store: Store, user_id: str, enabled: bool) -> bool:
    val = bool(enabled)
    store.update_settings(user_id, lambda cur: {**cur, "memory_enabled": val})
    if not val:
        clear_snapshots(store, user_id)
    return val


def list_memories(store: Store, user_id: str) -> list[dict[str, Any]]:
    with store.connect() as c:
        rows = c.execute(
            "select id, category, content, source, created_at, updated_at, last_used "
            "from memories where user_id = ? order by updated_at desc, rowid desc",
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def clear_snapshots(store: Store, user_id: str, chat_id: str | None = None) -> None:
    with store.connect() as c:
        if chat_id:
            c.execute("delete from chat_memory_snapshots where user_id = ? and chat_id = ?", (user_id, chat_id))
        else:
            c.execute("delete from chat_memory_snapshots where user_id = ?", (user_id,))


def _invalidate_snapshots_referencing(c, user_id: str, memory_ids: set[str]) -> None:
    """Invalidate any pinned chat snapshot that referenced one of `memory_ids` so deleted or
    updated memories never stay stale in an open conversation, while leaving unrelated chats cached."""
    if not memory_ids:
        return
    rows = c.execute(
        "select chat_id, memory_ids from chat_memory_snapshots where user_id = ?",
        (user_id,),
    ).fetchall()
    stale = []
    for r in rows:
        try:
            ids = set(json.loads(r["memory_ids"] or "[]"))
        except ValueError:
            ids = set()
        if ids & memory_ids:
            stale.append((r["chat_id"], user_id))
    if stale:
        c.executemany("delete from chat_memory_snapshots where chat_id = ? and user_id = ?", stale)


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def save_memory(
    store: Store,
    user_id: str,
    content: str,
    *,
    category: str = "preference",
    source: str = "explicit",
    source_chat: str | None = None,
    replaces: str | None = None,
    allow_sensitive: bool = False,
) -> dict[str, Any] | None:
    """Save or supersede a durable memory for `user_id`. Returns the saved row or None if rejected."""
    clean = " ".join((content or "").split()).strip()[:MAX_CONTENT_CHARS]
    if not clean or (not allow_sensitive and is_sensitive(clean, auto=(source == "auto"))):
        return None
    cat = category if category in CATEGORIES else "preference"
    toks = _tokens(clean)
    kw = " ".join(dict.fromkeys(toks))[:400]
    tok_set = set(toks)
    ts = now()

    with store.connect() as c:
        existing = [dict(r) for r in c.execute(
            "select id, category, content, keywords from memories where user_id = ? order by updated_at desc",
            (user_id,),
        ).fetchall()]

        # 1) Explicit supersede target (by id or keyword match)
        target_id = None
        if replaces:
            rep_norm = _norm(replaces)
            rep_toks = set(_tokens(replaces))
            for row in existing:
                if row["id"] == replaces or (rep_norm and rep_norm in _norm(row["content"])):
                    target_id = row["id"]
                    break
                if rep_toks and _jaccard(rep_toks, set(_tokens(row["content"]))) >= 0.45:
                    target_id = row["id"]
                    break

        # 2) Automatic deduplication / evolution when very similar memory already exists
        if target_id is None and tok_set:
            for row in existing:
                if _norm(row["content"]) == _norm(clean):
                    target_id = row["id"]
                    break
                if _jaccard(tok_set, set(_tokens(row["content"]))) >= 0.65:
                    target_id = row["id"]
                    break

        if target_id is not None:
            c.execute(
                "update memories set category = ?, content = ?, keywords = ?, source = ?, source_chat = ?, updated_at = ? "
                "where id = ? and user_id = ?",
                (cat, clean, kw, source, source_chat, ts, target_id, user_id),
            )
            _invalidate_snapshots_referencing(c, user_id, {target_id})
            mid = target_id
        else:
            mid = new_id()
            c.execute(
                "insert into memories (id, user_id, category, content, keywords, source, source_chat, confidence, created_at, updated_at, last_used) "
                "values (?, ?, ?, ?, ?, ?, ?, 1.0, ?, ?, 0)",
                (mid, user_id, cat, clean, kw, source, source_chat, ts, ts),
            )
            # Enforce per-user cap (drop oldest least-used entries beyond MAX_MEMORIES_PER_USER)
            if len(existing) + 1 > MAX_MEMORIES_PER_USER:
                c.execute(
                    "delete from memories where id in ("
                    "  select id from memories where user_id = ? order by last_used asc, updated_at asc limit ?"
                    ")",
                    (user_id, (len(existing) + 1) - MAX_MEMORIES_PER_USER),
                )
        row = c.execute(
            "select id, category, content, source, created_at, updated_at, last_used from memories where id = ?",
            (mid,),
        ).fetchone()
    return dict(row) if row else None


def update_memory(store: Store, user_id: str, memory_id: str, content: str, category: str | None = None) -> dict[str, Any] | None:
    clean = " ".join((content or "").split()).strip()[:MAX_CONTENT_CHARS]
    if not clean:
        return None
    kw = " ".join(dict.fromkeys(_tokens(clean)))[:400]
    ts = now()
    with store.connect() as c:
        cur = c.execute("select category from memories where id = ? and user_id = ?", (memory_id, user_id)).fetchone()
        if cur is None:
            return None
        cat = category if (category and category in CATEGORIES) else cur["category"]
        c.execute(
            "update memories set content = ?, category = ?, keywords = ?, source = 'manual', updated_at = ? "
            "where id = ? and user_id = ?",
            (clean, cat, kw, ts, memory_id, user_id),
        )
        _invalidate_snapshots_referencing(c, user_id, {memory_id})
        row = c.execute(
            "select id, category, content, source, created_at, updated_at, last_used from memories where id = ?",
            (memory_id,),
        ).fetchone()
    return dict(row) if row else None


def delete_memory(store: Store, user_id: str, memory_id: str) -> bool:
    with store.connect() as c:
        changed = c.execute("delete from memories where id = ? and user_id = ?", (memory_id, user_id)).rowcount
        if changed:
            _invalidate_snapshots_referencing(c, user_id, {memory_id})
    return bool(changed)


def forget_matching(store: Store, user_id: str, query: str) -> list[dict[str, Any]]:
    """Find and delete memories matching `query` for `user_id`."""
    q_norm = _norm(query)
    q_toks = set(_tokens(query))
    if not q_norm and not q_toks:
        return []
    removed: list[dict[str, Any]] = []
    with store.connect() as c:
        rows = [dict(r) for r in c.execute(
            "select id, category, content from memories where user_id = ? order by updated_at desc",
            (user_id,),
        ).fetchall()]
        for r in rows:
            c_norm = _norm(r["content"])
            c_toks = set(_tokens(r["content"]))
            if r["id"] == query.strip() or (len(q_norm) >= 3 and q_norm in c_norm) or (
                q_toks and len(q_toks & c_toks) >= max(1, min(2, len(q_toks)))
            ):
                c.execute("delete from memories where id = ? and user_id = ?", (r["id"], user_id))
                removed.append(r)
        if removed:
            _invalidate_snapshots_referencing(c, user_id, {r["id"] for r in removed})
    return removed


def clear_memories(store: Store, user_id: str) -> int:
    with store.connect() as c:
        n = c.execute("delete from memories where user_id = ?", (user_id,)).rowcount
        c.execute("delete from chat_memory_snapshots where user_id = ?", (user_id,))
    return int(n)


# ---------------------------------------------------------------- KV-cache-safe retrieval

def select_relevant(store: Store, user_id: str, query: str, limit: int = MAX_INJECTED) -> list[dict[str, Any]]:
    """Lightweight SQLite + lexical/core-category relevance selection (zero external dependencies)."""
    rows = list_memories(store, user_id)
    if not rows:
        return []
    q_toks = set(_tokens(query))
    core_bonus = {"profile": 2.0, "correction": 1.8, "preference": 1.5, "habit": 1.0, "project": 0.9}
    scored: list[tuple[float, dict[str, Any]]] = []
    for idx, r in enumerate(rows):
        r_toks = set(_tokens(r["content"]))
        overlap = len(q_toks & r_toks) if q_toks else 0
        recency = max(0.0, 0.5 - idx * 0.02)
        score = core_bonus.get(r["category"], 1.0) + overlap * 3.0 + recency
        # Always allow core preferences/profile/corrections; require lexical match or recency for projects
        if overlap > 0 or r["category"] in ("profile", "correction", "preference") or idx < 4:
            scored.append((score, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    picked: list[dict[str, Any]] = []
    total_chars = 0
    for _, r in scored:
        line_len = len(r["content"]) + 18
        if picked and total_chars + line_len > MAX_INJECTED_CHARS:
            continue
        picked.append(r)
        total_chars += line_len
        if len(picked) >= limit:
            break
    return picked


def format_memory_block(items: list[dict[str, Any]], lang: str = "fr") -> str:
    if not items:
        return ""
    header = (
        "Mémoire personnelle durable de cette personne (repères utiles, complète ton ton sans le remplacer ; "
        "si la personne contredit un point ci-dessous, suis sa demande actuelle) :"
        if lang == "fr" else
        "この人の長期メモ（口調を変えずに参考にする。現在の発言と矛盾する場合は現在の発言を優先）："
    )
    lines = [header]
    for it in items:
        lines.append(f"- [{it['category']}] {it['content']}")
    return "\n".join(lines)


def prompt_block_for_chat(store: Store, user_id: str, chat_id: str, asked: str, lang: str = "fr") -> str:
    """Return the conversation-pinned memory block for `ContextBuilder`.

    Guarantees 100% KV-cache prefix stability:
    - If `chat_memory_snapshots` already has a row for `chat_id`, return it verbatim.
    - Otherwise (Turn 1), select relevant memories, format, pin to `chat_memory_snapshots`, and return.
    """
    if not user_id or not memory_enabled(store, user_id):
        return ""
    if chat_id:
        with store.connect() as c:
            snap = c.execute(
                "select prompt_text from chat_memory_snapshots where chat_id = ? and user_id = ?",
                (chat_id, user_id),
            ).fetchone()
        if snap is not None:
            return snap["prompt_text"]

    picked = select_relevant(store, user_id, asked)
    block = format_memory_block(picked, lang)
    ts = now()
    if chat_id:
        with store.connect() as c:
            c.execute(
                "insert or ignore into chat_memory_snapshots (chat_id, user_id, prompt_text, memory_ids, created_at) "
                "values (?, ?, ?, ?, ?)",
                (chat_id, user_id, block, json.dumps([p["id"] for p in picked]), ts),
            )
            if picked:
                c.executemany(
                    "update memories set last_used = ? where id = ? and user_id = ?",
                    [(ts, p["id"], user_id) for p in picked],
                )
    return block


# ---------------------------------------------------------------- Deferred non-blocking consolidator

EXTRACT_PROMPT = (
    "Tu extrais UNIQUEMENT les informations durables et utiles sur l'utilisateur à retenir entre les conversations "
    "(préférences de style/langue, habitudes, projets durables, métier/contexte personnel, corrections répétées).\n"
    "NE RETIENS JAMAIS : mots de passe, codes, IBAN, données bancaires, clés API, coordonnées/montants de clients "
    "tiers, factures ou brouillons temporaires, salutations ou détails ponctuels d'un seul tour.\n"
    "Réponds UNIQUEMENT en JSON valide de la forme :\n"
    "{\"actions\": [{\"op\": \"add\"|\"update\"|\"delete\", \"category\": \"preference\"|\"habit\"|\"project\"|\"profile\"|\"correction\", "
    "\"content\": \"phrase courte et factuelle\", \"replaces\": \"ancien texte ou vide\"}]}\n"
    "Si rien de durable n'est à retenir, réponds : {\"actions\": []}."
)


def should_extract(branch: list[dict]) -> bool:
    """Cheap heuristic gate: avoid scheduling extraction after trivial turns."""
    user_msgs = [m.get("content", "") for m in branch if m.get("role") == "user" and isinstance(m.get("content"), str)]
    if not user_msgs:
        return False
    last = user_msgs[-1].strip()
    if len(last) < 18:
        return False
    if _EXTRACTION_CUES.search(last):
        return True
    # Also allow periodic check every 4 substantive user turns
    return len(user_msgs) >= 4 and len(user_msgs) % 4 == 0 and len(last) >= 40


class MemoryConsolidator:
    """Deferred, low-priority memory extractor that NEVER competes with active user chats
    and NEVER extracts from confidential mails, invoices, or attached professional documents."""

    def __init__(self, state, *, idle_delay: float = 25.0):
        self.state = state
        self.idle_delay = idle_delay
        self._pending: dict[str, asyncio.Task] = {}

    def preempt(self) -> None:
        """Immediately cancel any pending/running background extraction when a real user starts chatting."""
        for cid, task in list(self._pending.items()):
            if not task.done():
                task.cancel()
            self._pending.pop(cid, None)

    def _has_confidential_context(self, chat_id: str, recent: list[dict]) -> bool:
        """Skip automatic extraction when the conversation read mails or handled documents/drafts."""
        with self.state.store.connect() as c:
            if c.execute("select 1 from mail_reads where chat_id = ?", (chat_id,)).fetchone():
                return True
        for m in recent:
            if m.get("mails"):
                return True
            for f in m.get("files", []):
                if f.get("kind") == "document":
                    return True
        return False

    def schedule(self, user_id: str, chat_id: str, model, branch: list[dict], lang: str = "fr") -> None:
        if not user_id or not chat_id or not memory_enabled(self.state.store, user_id):
            return
        if not should_extract(branch):
            return
        recent = branch[-6:]
        if self._has_confidential_context(chat_id, recent):
            log.debug("memory extraction skipped: chat %s handled mails/documents", chat_id)
            return
        # Cancel any earlier pending debounce for the same chat
        prev = self._pending.get(chat_id)
        if prev and not prev.done():
            prev.cancel()
        task = asyncio.create_task(self._run_deferred(user_id, chat_id, model, recent, lang))
        self._pending[chat_id] = task
        self.state.tasks.add(task)

        def _done(t):
            self.state.tasks.discard(t)
            if self._pending.get(chat_id) is t:
                self._pending.pop(chat_id, None)
            if not t.cancelled():
                exc = t.exception()
                if exc:
                    log.debug("memory extraction skipped: %r", exc)

        task.add_done_callback(_done)

    async def _run_deferred(self, user_id: str, chat_id: str, model, recent: list[dict], lang: str) -> None:
        await asyncio.sleep(self.idle_delay)
        # Never compete with active chats or drawings on the GPU!
        if self.state.active_answers or self.state.active_drawings or self.state.slot.busy:
            log.debug("memory extraction deferred/skipped: GPU busy with user chat")
            return
        if not memory_enabled(self.state.store, user_id):
            return
        await self.extract_now(user_id, chat_id, model, recent)

    async def extract_now(self, user_id: str, chat_id: str, model, recent: list[dict]) -> int:
        """Run one compact JSON extraction when the GPU slot is free. Returns count of applied actions."""
        if self.state.active_answers or self.state.active_drawings or self.state.slot.busy:
            return 0
        existing = list_memories(self.state.store, user_id)[:20]
        existing_txt = "\n".join(f"- ({m['category']}) {m['content']}" for m in existing) or "(aucun)"
        convo_lines = []
        for m in recent:
            role = "Utilisateur" if m.get("role") == "user" else "Mia"
            txt = (m.get("content") or "").strip()[:500]
            if txt:
                convo_lines.append(f"{role} : {txt}")
        if not convo_lines:
            return 0
        user_payload = f"Souvenirs déjà enregistrés :\n{existing_txt}\n\nExtrait récent :\n" + "\n".join(convo_lines)
        messages = [
            {"role": "system", "content": EXTRACT_PROMPT},
            {"role": "user", "content": user_payload},
        ]
        # Acquire slot at BACKGROUND priority with active preemption so an arriving interactive chat
        # cancels this extraction mid-stream and takes the GPU within milliseconds.
        if self.state.slot.busy or self.state.active_answers:
            return 0
        from .llm import PRIORITY_BACKGROUND
        raw_parts: list[str] = []
        current = asyncio.current_task()
        preempted = False

        def _preempt():
            nonlocal preempted
            preempted = True
            tel = getattr(self.state, "telemetry", None)
            if tel is not None:
                tel.record_event("preemptions", source="memory_consolidator", user_id=user_id)
            if current is not None and not current.done():
                current.cancel()

        try:
            async with self.state.slot.hold(f"memory:{user_id}", priority=PRIORITY_BACKGROUND, on_preempt=_preempt):
                if self.state.active_answers or preempted:
                    return 0
                async for piece in self.state.backend.stream(
                    messages, model, {"réflexion": False, "max_tokens": 280, "temperature": 0.1}
                ):
                    if self.state.active_answers or preempted:
                        return 0
                    if piece.kind == "text":
                        raw_parts.append(piece.text)
        except asyncio.CancelledError:
            if preempted:
                return 0
            raise
        applied = self._apply_json(user_id, chat_id, "".join(raw_parts))
        tel = getattr(self.state, "telemetry", None)
        if tel is not None and applied:
            tel.record_event("memory_extractions", applied=applied, chat_id=chat_id)
        return applied

    def _apply_json(self, user_id: str, chat_id: str, raw: str) -> int:
        m = re.search(r"\{[\s\S]*\}", raw or "")
        if not m:
            return 0
        try:
            data = json.loads(m.group(0))
        except ValueError:
            return 0
        actions = data.get("actions") if isinstance(data, dict) else None
        if not isinstance(actions, list):
            return 0
        applied = 0
        for act in actions[:3]:
            if not isinstance(act, dict):
                continue
            op = act.get("op")
            content = str(act.get("content") or "").strip()
            cat = str(act.get("category") or "preference")
            replaces = str(act.get("replaces") or "").strip() or None
            if op in ("add", "update") and content:
                if save_memory(self.state.store, user_id, content, category=cat, source="auto", source_chat=chat_id, replaces=replaces):
                    applied += 1
            elif op == "delete" and (replaces or content):
                if forget_matching(self.state.store, user_id, replaces or content):
                    applied += 1
        return applied


# ---------------------------------------------------------------- REST API (Settings > Mémoire)

router = APIRouter(prefix="/api/memories")


class MemoryCreate(BaseModel):
    content: str = Field(..., min_length=2, max_length=MAX_CONTENT_CHARS)
    category: str = Field(default="preference", max_length=32)


class MemoryPatch(BaseModel):
    content: str = Field(..., min_length=2, max_length=MAX_CONTENT_CHARS)
    category: str | None = Field(default=None, max_length=32)


class MemoryToggle(BaseModel):
    enabled: bool


@router.get("")
def api_list_memories(request: Request, user=Depends(current_user)):
    store = request.app.state.store
    return {
        "enabled": memory_enabled(store, user["id"]),
        "items": list_memories(store, user["id"]),
    }


@router.put("/toggle")
def api_toggle_memory(body: MemoryToggle, request: Request, user=Depends(current_user)):
    store = request.app.state.store
    val = set_memory_enabled(store, user["id"], body.enabled)
    return {"enabled": val}


@router.post("")
def api_create_memory(body: MemoryCreate, request: Request, user=Depends(current_user)):
    store = request.app.state.store
    saved = save_memory(store, user["id"], body.content, category=body.category, source="manual", allow_sensitive=False)
    if saved is None:
        raise HTTPException(400, "Ce souvenir contient des données sensibles ou est invalide.")
    return saved


@router.patch("/{memory_id}")
def api_update_memory(memory_id: str, body: MemoryPatch, request: Request, user=Depends(current_user)):
    store = request.app.state.store
    if is_sensitive(body.content):
        raise HTTPException(400, "Ce souvenir contient des données sensibles ou est invalide.")
    updated = update_memory(store, user["id"], memory_id, body.content, body.category)
    if updated is None:
        raise HTTPException(404, "Souvenir introuvable.")
    return updated


@router.delete("/{memory_id}")
def api_delete_memory(memory_id: str, request: Request, user=Depends(current_user)):
    store = request.app.state.store
    if not delete_memory(store, user["id"], memory_id):
        raise HTTPException(404, "Souvenir introuvable.")
    return {"ok": True}


@router.delete("")
def api_clear_memories(request: Request, user=Depends(current_user)):
    store = request.app.state.store
    removed = clear_memories(store, user["id"])
    return {"ok": True, "removed": removed}
