"""Reference tests for the refactored Mia chat harness (WorkingState, ContextBuilder, JSON Schema Tool,
modifier_brouillon_mail partial patch, strict non-recency attachment resolution, and ChatRuntime)."""
import asyncio
import json
from types import SimpleNamespace

from mia import files as mia_files
from mia.context import ContextBuilder, fit_history
from mia.db import Store, now
from mia.family import Model
from mia.tools import base, mails
from mia.working_state import WorkingState


def test_tool_schema_supports_nested_arrays_objects_and_enums():
    t = base.Tool(
        name="structured_tool",
        feature="pdf",
        description="test",
        parameters={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["DEVIS", "FACTURE"]},
                "items": {
                    "type": "array",
                    "maxItems": 10,
                    "items": {
                        "type": "object",
                        "properties": {
                            "qty": {"type": "number", "minimum": 0},
                            "label": {"type": "string", "maxLength": 100},
                        },
                        "required": ["qty", "label"],
                    },
                },
            },
            "required": ["kind", "items"],
        },
        budget=1,
        status="preparing_document",
        prompt="pdf",
        run=lambda ctx, args: None,
    )
    ok = t.arguments(json.dumps({"kind": "FACTURE", "items": [{"qty": 2, "label": "Repas"}]}))
    assert ok == {"kind": "FACTURE", "items": [{"qty": 2.0, "label": "Repas"}]}
    assert t.arguments(json.dumps({"kind": "INVALID", "items": []})) is None
    assert t.arguments(json.dumps({"kind": "FACTURE", "items": [{"qty": 2}]})) is None


def test_working_state_and_context_builder_inject_explicit_refs_and_memory_hook(tmp_path):
    store = Store(tmp_path / "mia.db")
    uid, cid = "u1", "c1"
    with store.connect() as c:
        c.execute("insert into users (id, email, name, password_hash, role, locale, active, created_at) values (?, ?, ?, ?, 'user', 'fr', 1, ?)",
                  (uid, "u1@example.org", "U1", "x", now()))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values (?, ?, 'Test', ?, ?)",
                  (cid, uid, now(), now()))
    p = mia_files.folder(store) / uid / "f1"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"%PDF-1.4\n%%EOF\n")
    p.with_suffix(".txt").write_text("Facture F2026-001 Client A", encoding="utf-8")
    store.add_file(id="f1", user_id=uid, name="Facture F2026-001 Client A.pdf", kind="document", mime="application/pdf", size=16)

    branch = [
        {"role": "user", "content": "Fais la facture"},
        {"role": "assistant", "content": "ok", "files": [{"id": "f1", "name": "Facture F2026-001 Client A.pdf", "kind": "document", "mime": "application/pdf", "tool": "creer_document_pdf", "args": {"client": "Client A"}}]},
        {"role": "user", "content": "Prépare le mail"},
    ]
    ws = WorkingState.build(store, uid, cid, branch)
    assert len(ws.documents) == 1
    assert ws.documents[0].ref_id == "doc_1"
    assert ws.resolve_document("doc_1").file_id == "f1"
    assert ws.resolve_document("Client A").file_id == "f1"

    builder = ContextBuilder(memory_provider=lambda u, q: "Mémoire persistante : préfère les phrases courtes.")
    model = Model(id="q", name="Qwen", engine="qwen4")
    msgs = builder.build_messages(system="Règles.", store=store, branch=branch, model=model, lang="fr", user_id=uid, asked="Prépare le mail", working_state=ws)
    sys_text = msgs[0]["content"]
    tool_result_text = next(m["content"] for m in msgs if m.get("role") == "tool")
    # System prompt stays stable across turns (KV-cache friendly); doc_1 is embedded deterministically in files.for_model()
    assert "Mémoire persistante" in sys_text
    assert "doc_1:" not in sys_text
    assert "(doc_1)" in tool_result_text and "Facture F2026-001 Client A.pdf" in tool_result_text
    # Latest user message is NOT mutated with transient prefixes (append-only prefix for SWA KV-cache!)
    assert msgs[-1]["content"] == "Prépare le mail"


def test_preparer_mail_never_auto_attaches_by_recency_and_update_draft_patches_cleanly(tmp_path):
    store = Store(tmp_path / "mia.db")
    uid, cid = "u1", "c1"
    with store.connect() as c:
        c.execute("insert into users (id, email, name, password_hash, role, locale, active, created_at) values (?, ?, ?, ?, 'user', 'fr', 1, ?)",
                  (uid, "u1@example.org", "U1", "x", now()))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values (?, ?, 'Test', ?, ?)",
                  (cid, uid, now(), now()))
    for fid, name in (("f1", "Facture F2026-001 Client A.pdf"), ("f2", "Facture F2026-002 Client B.pdf")):
        p = mia_files.folder(store) / uid / fid
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"%PDF-1.4\n%%EOF\n")
        store.add_file(id=fid, user_id=uid, name=name, kind="document", mime="application/pdf", size=16)
    store.add_message(cid, id="a1", parent_id=None, role="assistant", content="ok", status="done")
    enc = mails.cipher(store).encrypt(b"secret").decode()
    store.update_settings(uid, lambda cur: {**cur, "mail": {
        "adresse": "pro@exemple.fr", "nom_expediteur": "Lina", "signature": "",
        "bonjour_auto": False, "copie_a_moi": False,
        "serveur_imap": "imap.exemple.fr", "serveur_smtp": "smtp.exemple.fr", "secret": enc,
    }})

    branch = [
        {"role": "assistant", "content": "f1", "files": [{"id": "f1", "name": "Facture F2026-001 Client A.pdf", "kind": "document", "mime": "application/pdf", "args": {"client": "Client A"}}]},
        {"role": "assistant", "content": "f2", "files": [{"id": "f2", "name": "Facture F2026-002 Client B.pdf", "kind": "document", "mime": "application/pdf", "args": {"client": "Client B"}}]},
        {"role": "user", "content": "Envoie la facture à clientb@exemple.fr"},
    ]
    ws = WorkingState.build(store, uid, cid, branch)
    ctx = SimpleNamespace(state=SimpleNamespace(store=store), user_id=uid, chat_id=cid, answer_id="a1", lang="fr", branch=branch, working_state=ws)

    # 1) Omitting `document` in preparer_mail MUST NOT auto-attach by recency
    r_no_doc = asyncio.run(mails.preparer_mail(ctx, {"destinataire": "clientb@exemple.fr", "objet": "Facture B", "message": "Bonjour, voici votre facture."}))
    assert r_no_doc.mails[0]["attachment"] is None
    assert r_no_doc.terminal_reply is not None

    # 2) Explicit doc_id="doc_2" attaches the exact right PDF
    r_with_doc = asyncio.run(mails.preparer_mail(ctx, {"destinataire": "clientb@exemple.fr", "objet": "Facture B", "message": "Bonjour, ci-joint.", "document": "doc_2"}))
    draft_id = r_with_doc.mails[0]["id"]
    assert r_with_doc.mails[0]["attachment"]["id"] == "f2"

    # 3) modifier_brouillon_mail patches ONLY destinataire -> preserves objet, corps, AND attachment, and cancels old draft
    branch2 = branch + [
        {"role": "assistant", "mails": r_with_doc.mails, "content": "ok"},
        {"role": "user", "content": "Change l'adresse et mets autre@exemple.fr"},
    ]
    ws2 = WorkingState.build(store, uid, cid, branch2)
    ctx2 = SimpleNamespace(state=SimpleNamespace(store=store), user_id=uid, chat_id=cid, answer_id="a1", lang="fr", branch=branch2, working_state=ws2)
    r_mod = asyncio.run(mails.modifier_brouillon_mail(ctx2, {"destinataire": "autre@exemple.fr"}))
    assert r_mod.mails[0]["destinataire"] == "autre@exemple.fr"
    assert r_mod.mails[0]["objet"] == "Facture B"
    assert r_mod.mails[0]["corps"] == "Bonjour, ci-joint."
    assert r_mod.mails[0]["attachment"]["id"] == "f2"
    with store.connect() as c:
        assert c.execute("select state from mail_drafts where id=?", (draft_id,)).fetchone()["state"] == "cancelled"


def test_fit_history_compacts_old_tool_outputs_before_dropping_user_turns():
    model = Model(id="small", name="Small", engine="small", context=500)  # budget = 500 * 0.6 * 3 = 900 chars
    history = [
        {"role": "user", "content": "Question importante du début"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "web", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "1", "content": "X" * 3000},
        {"role": "assistant", "content": "Réponse 1"},
        {"role": "user", "content": "Question 2"},
        {"role": "assistant", "content": "Réponse 2"},
        {"role": "user", "content": "Question 3"},
    ]
    kept = fit_history(history, model)
    assert kept[-1]["content"] == "Question 3"
    # Never starts on an orphaned tool result
    assert kept[0]["role"] != "tool"



def test_ambiguous_multi_client_documents_refuse_to_guess_and_return_candidates(tmp_path):
    """When 2 clients' invoices exist in the same chat, an ambiguous query ('facture') MUST NOT
    silently attach the most recent client's PDF; it must return retryable ToolError with candidates."""
    store = Store(tmp_path / "mia.db")
    uid, cid = "u1", "c1"
    with store.connect() as c:
        c.execute("insert into users (id, email, name, password_hash, role, locale, active, created_at) values (?, ?, ?, ?, 'user', 'fr', 1, ?)",
                  (uid, "u1@example.org", "U1", "x", now()))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values (?, ?, 'Test', ?, ?)",
                  (cid, uid, now(), now()))
    for fid, name in (("f1", "Facture F2026-001 Boulangerie Martin.pdf"), ("f2", "Facture F2026-002 Garage Dupont.pdf")):
        p = mia_files.folder(store) / uid / fid
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"%PDF-1.4\n%%EOF\n")
        p.with_suffix(".txt").write_text(name, encoding="utf-8")
        store.add_file(id=fid, user_id=uid, name=name, kind="document", mime="application/pdf", size=16)
    store.add_message(cid, id="a1", parent_id=None, role="assistant", content="ok", status="done")
    enc = mails.cipher(store).encrypt(b"secret").decode()
    store.update_settings(uid, lambda cur: {**cur, "mail": {
        "adresse": "pro@exemple.fr", "nom_expediteur": "Lina", "signature": "",
        "bonjour_auto": False, "copie_a_moi": False,
        "serveur_imap": "imap.exemple.fr", "serveur_smtp": "smtp.exemple.fr", "secret": enc,
    }})
    branch = [
        {"role": "assistant", "content": "f1", "files": [{"id": "f1", "name": "Facture F2026-001 Boulangerie Martin.pdf", "kind": "document", "mime": "application/pdf", "args": {"client": "Boulangerie Martin"}}]},
        {"role": "assistant", "content": "f2", "files": [{"id": "f2", "name": "Facture F2026-002 Garage Dupont.pdf", "kind": "document", "mime": "application/pdf", "args": {"client": "Garage Dupont"}}]},
        {"role": "user", "content": "Envoie la facture à martin@boulangerie.fr"},
    ]
    ws = WorkingState.build(store, uid, cid, branch)
    # Ambiguous substring matches both -> must return None (never guess most recent!)
    assert ws.resolve_document("Facture") is None
    ctx = SimpleNamespace(state=SimpleNamespace(store=store), user_id=uid, chat_id=cid, answer_id="a1", lang="fr", branch=branch, working_state=ws)
    res_ambig = asyncio.run(mails.preparer_mail(ctx, {"destinataire": "martin@boulangerie.fr", "objet": "Facture", "message": "Bonjour, ci-joint.", "document": "Facture"}))
    assert not res_ambig.mails
    assert res_ambig.retryable is True
    assert res_ambig.error is not None and res_ambig.error.code == "not_found"
    assert len(res_ambig.error.candidates) == 2

    # Unambiguous ref ("doc_1" or "Boulangerie Martin") -> attaches exact Client A PDF
    res_exact = asyncio.run(mails.preparer_mail(ctx, {"destinataire": "martin@boulangerie.fr", "objet": "Facture", "message": "Bonjour, ci-joint.", "document": "doc_1"}))
    assert res_exact.mails[0]["attachment"]["id"] == "f1"

    # Removing attachment explicitly via modifier_brouillon_mail preserves destinataire/objet/corps
    branch2 = branch + [{"role": "assistant", "content": "ok", "mails": res_exact.mails}, {"role": "user", "content": "Retire la pièce jointe"}]
    ws2 = WorkingState.build(store, uid, cid, branch2)
    ctx2 = SimpleNamespace(state=SimpleNamespace(store=store), user_id=uid, chat_id=cid, answer_id="a1", lang="fr", branch=branch2, working_state=ws2)
    res_no_att = asyncio.run(mails.modifier_brouillon_mail(ctx2, {"retirer_piece_jointe": True}))
    assert res_no_att.mails[0]["destinataire"] == "martin@boulangerie.fr"
    assert res_no_att.mails[0]["objet"] == "Facture"
    assert res_no_att.mails[0]["attachment"] is None


def test_legacy_conversations_and_pre_refactor_drafts_remain_compatible(tmp_path):
    """Conversations & mail_drafts created before the harness refactor (files without tool/args,
    existing pending draft rows, no WorkingState metadata) work seamlessly."""
    store = Store(tmp_path / "legacy.db")
    uid, cid = "u1", "c-old"
    with store.connect() as c:
        c.execute("insert into users (id, email, name, password_hash, role, locale, active, created_at) values (?, ?, ?, ?, 'user', 'fr', 1, ?)",
                  (uid, "u1@example.org", "U1", "x", now()))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values (?, ?, 'Ancien chat', ?, ?)",
                  (cid, uid, now(), now()))
    p = mia_files.folder(store) / uid / "oldpdf"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"%PDF-1.4\n%%EOF\n")
    p.with_suffix(".txt").write_text("Ancienne facture", encoding="utf-8")
    store.add_file(id="oldpdf", user_id=uid, name="Facture F2026-000 Ancien.pdf", kind="document", mime="application/pdf", size=16)
    store.add_message(cid, id="a1", parent_id=None, role="assistant", content="Voici", status="done")
    enc = mails.cipher(store).encrypt(b"secret").decode()
    store.update_settings(uid, lambda cur: {**cur, "mail": {
        "adresse": "pro@exemple.fr", "nom_expediteur": "Lina", "signature": "",
        "bonjour_auto": False, "copie_a_moi": False,
        "serveur_imap": "imap.exemple.fr", "serveur_smtp": "smtp.exemple.fr", "secret": enc,
    }})
    # Legacy pending draft inserted directly into mail_drafts (pre-refactor format)
    legacy_draft = {
        "destinataire": "ancien@exemple.fr", "objet": "Ancien objet", "corps": "Bonjour ancien.",
        "attachment": {"id": "oldpdf", "name": "Facture F2026-000 Ancien.pdf"},
        "headers": {}, "repondre_au_mail": "", "unknown_recipient": False, "external_mail": False,
        "adresse": "pro@exemple.fr", "nom_expediteur": "Lina", "copie_a_moi": False,
    }
    with store.connect() as c:
        c.execute("insert into mail_drafts values (?, ?, ?, ?, ?, 'pending', ?)",
                  ("d-old", uid, cid, "a1", now(), json.dumps(legacy_draft)))
    # Legacy branch with file entry lacking 'tool' and 'args'
    branch = [
        {"role": "assistant", "content": "Voici", "files": [{"id": "oldpdf", "name": "Facture F2026-000 Ancien.pdf", "kind": "document", "mime": "application/pdf"}]},
        {"role": "user", "content": "Change juste l'objet"},
    ]
    ws = WorkingState.build(store, uid, cid, branch)
    assert len(ws.documents) == 1 and ws.documents[0].file_id == "oldpdf"
    assert ws.active_draft is not None and ws.active_draft.draft_id == "d-old"
    ctx = SimpleNamespace(state=SimpleNamespace(store=store), user_id=uid, chat_id=cid, answer_id="a1", lang="fr", branch=branch, working_state=ws)
    patched = asyncio.run(mails.modifier_brouillon_mail(ctx, {"objet": "Nouvel objet"}))
    assert patched.mails[0]["destinataire"] == "ancien@exemple.fr"
    assert patched.mails[0]["objet"] == "Nouvel objet"
    assert patched.mails[0]["attachment"]["id"] == "oldpdf"


def test_kv_cache_prefix_stability_across_turns(tmp_path):
    """System prompt (messages[0]) and available tool list remain 100% identical across turns
    even as PDFs and pending mail drafts are created, preserving llama.cpp KV-cache reuse."""
    from mia import tools as toolbox
    store = Store(tmp_path / "kv.db")
    uid, cid = "u1", "c1"
    with store.connect() as c:
        c.execute("insert into users (id, email, name, password_hash, role, locale, active, created_at) values (?, ?, ?, ?, 'user', 'fr', 1, ?)",
                  (uid, "u1@example.org", "U1", "x", now()))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values (?, ?, 'KV', ?, ?)",
                  (cid, uid, now(), now()))
    p = mia_files.folder(store) / uid / "f1"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"%PDF-1.4\n%%EOF\n")
    p.with_suffix(".txt").write_text("Facture", encoding="utf-8")
    store.add_file(id="f1", user_id=uid, name="Facture F2026-001.pdf", kind="document", mime="application/pdf", size=16)

    builder = ContextBuilder()
    model = Model(id="q", name="Qwen", engine="qwen4")
    b1 = [{"role": "user", "content": "Fais une facture"}]
    b2 = b1 + [
        {"role": "assistant", "content": "ok", "files": [{"id": "f1", "name": "Facture F2026-001.pdf", "kind": "document", "mime": "application/pdf"}]},
        {"role": "user", "content": "Prépare le mail"},
    ]
    m1 = builder.build_messages(system="System stable.", store=store, branch=b1, model=model, lang="fr", working_state=WorkingState.build(store, uid, cid, b1))
    m2 = builder.build_messages(system="System stable.", store=store, branch=b2, model=model, lang="fr", working_state=WorkingState.build(store, uid, cid, b2))
    assert m1[0]["content"] == m2[0]["content"] == "System stable."
    t1 = [t.name for t in toolbox.available({"mail", "devis", "pdf"}, "auto", store, b1)]
    t2 = [t.name for t in toolbox.available({"mail", "devis", "pdf"}, "auto", store, b2)]
    assert t1 == t2 and "modifier_brouillon_mail" in t1



def test_append_only_prefix_across_three_turns_for_swa_kv_cache(tmp_path):
    """Ensure Turn N+1 is a strict append-only extension of Turn N (no transient WorkingState
    mutation on messages[0] or previous user messages), preserving llama.cpp SWA checkpoints."""
    store = Store(tmp_path / "swa.db")
    uid, cid = "u1", "c1"
    with store.connect() as c:
        c.execute("insert into users (id, email, name, password_hash, role, locale, active, created_at) values (?, ?, ?, ?, 'user', 'fr', 1, ?)",
                  (uid, "u1@example.org", "U1", "x", now()))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values (?, ?, 'SWA', ?, ?)",
                  (cid, uid, now(), now()))
    p = mia_files.folder(store) / uid / "f1"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"%PDF-1.4\n%%EOF\n")
    p.with_suffix(".txt").write_text("Facture Client A", encoding="utf-8")
    store.add_file(id="f1", user_id=uid, name="Facture F2026-001 Client A.pdf", kind="document", mime="application/pdf", size=16)

    builder = ContextBuilder()
    model = Model(id="q", name="Qwen", engine="qwen4")
    b1 = [{"id": "u1", "role": "user", "content": "Fais une facture"}]
    b2 = b1 + [
        {"id": "a1", "role": "assistant", "content": "C'est prêt.", "files": [{"id": "f1", "name": "Facture F2026-001 Client A.pdf", "kind": "document", "mime": "application/pdf", "tool": "creer_document_pdf", "args": {"client": "Client A"}}]},
        {"id": "u2", "role": "user", "content": "Prépare le mail"},
    ]
    b3 = b2 + [
        {"id": "a2", "role": "assistant", "content": "Brouillon prêt.", "mails": [{"state": "pending", "destinataire": "a@b.fr", "objet": "Facture", "corps": "Bonjour", "attachment": {"id": "f1", "name": "Facture F2026-001 Client A.pdf"}}]},
        {"id": "u3", "role": "user", "content": "Change l'adresse"},
    ]
    m1 = builder.build_messages(system="Sys", store=store, branch=b1, model=model, lang="fr", working_state=WorkingState.build(store, uid, cid, b1))
    m2 = builder.build_messages(system="Sys", store=store, branch=b2, model=model, lang="fr", working_state=WorkingState.build(store, uid, cid, b2))
    m3 = builder.build_messages(system="Sys", store=store, branch=b3, model=model, lang="fr", working_state=WorkingState.build(store, uid, cid, b3))
    # Strict prefix equality: every prior message in m1 is byte-identical in m2, and m2 in m3!
    assert m2[:len(m1)] == m1
    assert m3[:len(m2)] == m2


def test_mail_attachment_reading_and_search(tmp_path, monkeypatch):
    """Verify lire_piece_jointe_mail reads PDF & text attachments cleanly, rejects ambiguity
    with candidates, marks mail_reads, and includes anti-injection warning."""
    from email.message import EmailMessage
    from fpdf import FPDF

    store = Store(tmp_path / "mailatt.db")
    uid, cid = "u1", "c1"
    with store.connect() as c:
        c.execute("insert into users (id, email, name, password_hash, role, locale, active, created_at) values (?, ?, ?, ?, 'user', 'fr', 1, ?)",
                  (uid, "u1@example.org", "U1", "x", now()))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values (?, ?, 'MailAtt', ?, ?)",
                  (cid, uid, now(), now()))
    enc = mails.cipher(store).encrypt(b"secret").decode()
    store.update_settings(uid, lambda cur: {**cur, "mail": {
        "adresse": "pro@exemple.fr", "nom_expediteur": "Lina", "signature": "",
        "bonjour_auto": False, "copie_a_moi": False,
        "serveur_imap": "imap.exemple.fr", "serveur_smtp": "smtp.exemple.fr", "secret": enc,
    }})

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.cell(0, 10, "Bon de commande Mairie de Toulouse E2987168 450 EUR")
    pdf_bytes = bytes(pdf.output())

    msg1 = EmailMessage()
    msg1["From"] = "mairie@toulouse.fr"
    msg1["To"] = "pro@exemple.fr"
    msg1["Subject"] = "Bon de commande Noel"
    msg1.set_content("Bonjour, veuillez trouver le BDC en piece jointe.")
    msg1.add_attachment(pdf_bytes, maintype="application", subtype="pdf", filename="BDC_Toulouse.pdf")
    msg1.add_attachment(b"Note interne 100 gouters", maintype="text", subtype="plain", filename="notes.txt")

    msg2 = EmailMessage()
    msg2["From"] = "newsletter@autre.fr"
    msg2["To"] = "pro@exemple.fr"
    msg2["Subject"] = "Promo semaine"
    msg2.set_content("Offre speciale.")

    raw_map = {"101": msg1.as_bytes(), "102": msg2.as_bytes()}

    class FakeIMAP:
        def uid(self, cmd, *args):
            if cmd == "search":
                return ("OK", [b"101 102"])
            if cmd == "fetch":
                uid_s, spec = args[0], args[1]
                raw = raw_map[uid_s]
                if "RFC822.SIZE" in spec:
                    return ("OK", [f"1 (UID {uid_s} RFC822.SIZE {len(raw)})".encode()])
                return ("OK", [(b"1 (BODY[] ...)", raw)])
            return ("NO", [])
        def logout(self):
            pass

    monkeypatch.setattr(mails, "imap", lambda creds: FakeIMAP())
    ctx = SimpleNamespace(state=SimpleNamespace(store=store), user_id=uid, chat_id=cid, answer_id="a1", lang="fr", branch=[])

    # 1) Search finds Mairie de Toulouse mail and lists its attachments
    r_list = asyncio.run(mails.lister_mails(ctx, {"recherche": "toulouse"}))
    assert "Bon de commande Noel" in r_list.text
    assert "BDC_Toulouse.pdf" in r_list.text
    assert "Promo semaine" not in r_list.text

    # 2) Omitting nom_fichier when 2 attachments exist returns retryable candidates
    r_ambig = asyncio.run(mails.lire_piece_jointe_mail(ctx, {"numero": "101"}))
    assert r_ambig.retryable is True and r_ambig.error.code == "ambiguous"
    assert set(r_ambig.error.candidates) == {"BDC_Toulouse.pdf", "notes.txt"}

    # 3) Explicit PDF attachment extracts exact text + marks mail_reads + anti-injection warning
    r_pdf = asyncio.run(mails.lire_piece_jointe_mail(ctx, {"numero": "101", "nom_fichier": "BDC_Toulouse.pdf"}))
    assert "E2987168" in r_pdf.text and "450 EUR" in r_pdf.text
    assert mails.EXTERNAL in r_pdf.text
    with store.connect() as c:
        assert c.execute("select 1 from mail_reads where chat_id=?", (cid,)).fetchone() is not None
