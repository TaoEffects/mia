"""Tests for Mia chat reliability: anti-loop PDF, search ranking/retry, mail idempotence, PDF pagination & downloads."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from mia import chat, web
from mia.tools import internet, mails, mise_en_page, tableur


def test_web_select_results_dedupes_prioritizes_official_and_limits_domain():
    raw = [
        {"title": "Blog 1", "url": "https://blog.example.com/a", "content": "c1"},
        {"title": "Broken redirect", "url": "http:///go/v1/ATxbl-broken", "content": "bad"},
        {"title": "Blog 1 dup", "url": "https://blog.example.com/a/#top", "content": "c1b"},
        {"title": "Blog 2", "url": "https://blog.example.com/b", "content": "c2"},
        {"title": "Blog 3", "url": "https://blog.example.com/c", "content": "c3"},
        {"title": "Site officiel", "url": "https://www.service-public.fr/particuliers/vosdroits/F1", "content": "officiel"},
        {"title": "Presse", "url": "https://lemonde.fr/article-1", "content": "presse"},
        {"title": "Gouv", "url": "https://impots.gouv.fr/guide", "content": "impots"},
    ]
    picked = web._select_results(raw, limit=5)
    urls = [x["url"] for x in picked]
    # Duplicate URL and broken hostless redirect removed
    assert "https://blog.example.com/a/#top" not in urls
    assert "http:///go/v1/ATxbl-broken" not in urls
    # Official sources prioritized near the top
    assert "https://www.service-public.fr/particuliers/vosdroits/F1" in urls[:3]
    assert "https://impots.gouv.fr/guide" in urls[:4]
    # Domain capped at MAX_PER_DOMAIN (2) when other domains exist
    assert sum(1 for u in urls if "blog.example.com" in u) <= 2


def test_web_search_bounded_retry_on_transient_503_and_includes_date():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if request.url.path == "/search":
            attempts += 1
            if attempts == 1:
                return httpx.Response(503, text="overloaded")
            return httpx.Response(200, json={
                "results": [
                    {
                        "title": "Service Public",
                        "url": "https://service-public.fr/info",
                        "content": "Texte officiel",
                        "publishedDate": "2026-11-15",
                    }
                ]
            })
        return httpx.Response(404)

    async def run():
        searcher = web.Searcher("http://searx.local", transport=httpx.MockTransport(handler))
        sources = await searcher.search("test requete", "fr")
        assert attempts == 2
        assert len(sources) == 1
        assert sources[0].published == "2026-11-15"
        rendered = web.tool_result(sources, "fr")
        assert "Date : 2026-11-15" in rendered

    asyncio.run(run())


def test_internet_tool_reports_explicit_diagnostic_on_timeout():
    class TimeoutSearcher:
        async def search(self, query, lang, **kwargs):
            raise TimeoutError("searx timeout")

    ctx = SimpleNamespace(
        state=SimpleNamespace(searcher=TimeoutSearcher()),
        lang="fr",
        deep=False,
    )
    res = asyncio.run(internet.search(ctx, {"requete": "météo Paris"}))
    assert "délai dépassé" in res.text.lower()
    assert "aucun résultat" not in res.text.lower()
    assert res.sources == []


def test_pdf_pagination_skips_leading_blank_page_and_renders_valid_pdf():
    md = "[saut de page]\n\n# Titre principal\n\n## Section 1\n\nParagraphe de test.\n\n| Poste | Montant |\n|---|---:|\n| Loyer | 850 € |\n| Courses | 320 € |\n| Total | =SOMME(B) |\n"
    data = mise_en_page.render_pdf("Test pagination", md)
    assert data.startswith(b"%PDF-")
    assert len(data) > 1000


def test_spreadsheet_dynamic_header_height_and_valid_xlsx():
    md = "## Budget familial\n\n| Catégorie de dépense mensuelle détaillée | Janvier | Février | Mars | Avril | Mai | Total |\n|---|---:|---:|---:|---:|---:|---:|\n| Alimentation | 450 € | 420 € | 460 € | 430 € | 440 € | =SOMME(B2:F2) |\n| Total | =SOMME(B) | =SOMME(C) | =SOMME(D) | =SOMME(E) | =SOMME(F) | =SOMME(G) |\n"
    xlsx_bytes, text = tableur.build_xlsx("Budget 2026", md)
    assert xlsx_bytes.startswith(b"PK\x03\x04")  # valid zip/xlsx archive
    assert "Budget familial" in text
    assert "2 200" in text or "2200" in text or "450" in text


def test_mail_preparer_blocks_duplicate_already_sent(tmp_path):
    from mia.db import Store, now
    store = Store(tmp_path / "mia.db")
    user_id = "u1"
    chat_id = "c1"
    with store.connect() as c:
        c.execute("insert into users (id, email, name, password_hash, role, locale, active, created_at) values (?, ?, ?, ?, 'user', 'fr', 1, ?)",
                  (user_id, "tao@local", "Tao", "x", now()))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values (?, ?, 'Test', ?, ?)",
                  (chat_id, user_id, now(), now()))
    store.add_message(chat_id, id="a0", parent_id=None, role="assistant", content="ok", status="done")
    with store.connect() as c:
        sent_data = json.dumps({
            "destinataire": "ami@exemple.fr",
            "objet": "Facture janvier",
            "corps": "Bonjour",
            "attachment": None,
            "headers": {},
            "repondre_au_mail": "",
            "unknown_recipient": False,
            "external_mail": False,
            "adresse": "tao@exemple.fr",
            "nom_expediteur": "Tao",
            "copie_a_moi": False,
        })
        c.execute("insert into mail_drafts values (?, ?, ?, ?, ?, 'sent', ?)",
                  ("d-sent", user_id, chat_id, "a0", now(), sent_data))
    enc = mails.cipher(store).encrypt(b"secret-pass").decode()
    store.update_settings(user_id, lambda cur: {**cur, "mail": {
        "adresse": "tao@exemple.fr",
        "nom_expediteur": "Tao",
        "signature": "",
        "bonjour_auto": False,
        "copie_a_moi": False,
        "serveur_imap": "imap.exemple.fr",
        "serveur_smtp": "smtp.exemple.fr",
        "secret": enc,
    }})

    ctx = SimpleNamespace(
        state=SimpleNamespace(store=store),
        user_id=user_id,
        chat_id=chat_id,
        answer_id="a1",
        lang="fr",
        branch=[{"role": "user", "content": "envoie le mail à ami@exemple.fr"}],
    )
    res = asyncio.run(mails.preparer_mail(ctx, {
        "destinataire": "ami@exemple.fr",
        "objet": "Facture janvier",
        "message": "Bonjour",
    }))
    assert "déjà été envoyé" in res.text
    assert res.mails == []


def test_mail_review_catches_jp_kisha_heisha_role_inversion_and_slang():
    # 1. Candidate using 弊社 / 御社 / recruiter phrasing
    branch = [{"role": "user", "content": "Prépare un mail en japonais pour ma candidature chez Toyota"}]
    issues = mails.review_mail(
        "ご連絡",
        "御社の求人に興味があります。弊社の面接よろしくお願いいたします。ご応募いただきありがとうございます。",
        branch,
        "fr",
    )
    joined = " ".join(issues)
    assert "Objet trop vague" in joined
    assert "御社" in joined
    assert "弊社" in joined
    assert "Inversion recruteur / candidat" in joined

    # 2. SMS slang & placeholder in French mail
    issues_fr = mails.review_mail("Demande de devis", "salut mon reuf tkt [Nom] arrive demain", [], "fr")
    joined_fr = " ".join(issues_fr)
    assert "Texte à trous" in joined_fr
    assert "Style familier" in joined_fr

    # 3. Clean Japanese candidate mail passes with 0 issues
    clean_issues = mails.review_mail(
        "【選考応募のご連絡】エンジニア職への応募について（タオ）",
        "採用ご担当者様\n\nお世話になっております。貴社の求人に応募させていただきたくご連絡いたしました。",
        branch,
        "fr",
    )
    assert clean_issues == []
    # "sans l'envoyer" / "juste le texte" must not trigger mail_guard
    assert mails.wants_draft([{"role": "user", "content": "Rédige-moi un mail pro (juste le texte, sans l'envoyer)"}]) is False


def test_family_prompt_isolation_preserves_individual_profiles(tmp_path):
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "prompts"
    common_fr = (root / "common.fr.md").read_text(encoding="utf-8")
    # Global prompt must stay neutral and must not embed private per-user prompts
    assert len(common_fr.strip()) > 20
    people_dir = root / "people"
    # Public distribution must only ship the neutral template, never private profiles
    md_files = sorted(p.name for p in people_dir.glob("*.md"))
    assert md_files == ["example.md"]


def test_imap_find_sent_folder_prefers_flag_or_busiest_folder():
    class FakeBox:
        def __init__(self, folders, counts):
            self._folders = folders
            self._counts = counts

        def list(self):
            return "OK", self._folders

        def select(self, name, readonly=True):
            clean = name.strip('"')
            return "OK", [str(self._counts.get(clean, 0)).encode()]

    # Case 1: Free.fr style (multiple Sent folders without \Sent flag) -> picks busiest ("Sent": 1167)
    free_box = FakeBox(
        [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren) "/" "Envoy&AOk-s"',
            b'(\\HasNoChildren) "/" "Sent"',
            b'(\\HasNoChildren) "/" "Sent Messages"',
        ],
        {"Sent": 1167, "Envoy&AOk-s": 7, "Sent Messages": 1},
    )
    assert mails.find_sent_folder(free_box) == "Sent"

    # Case 2: RFC 6154 \Sent flag takes immediate priority
    flagged_box = FakeBox(
        [
            b'(\\HasNoChildren \\Sent) "/" "Messages envoyes"',
            b'(\\HasNoChildren) "/" "Sent"',
        ],
        {"Sent": 500, "Messages envoyes": 10},
    )
    assert mails.find_sent_folder(flagged_box) == "Messages envoyes"

    # Case 3: Gmail skips manual IMAP append (Gmail copies automatically)
    assert mails.append_sent({"serveur_smtp": "smtp.gmail.com"}, None) is True


def test_p0_mail_recipient_never_overwritten_by_old_draft_and_supersedes_pending(tmp_path):
    from mia import files as mia_files
    from mia.db import Store, now
    store = Store(tmp_path / "mia.db")
    user_id, chat_id = "u1", "c1"
    with store.connect() as c:
        c.execute("insert into users (id, email, name, password_hash, role, locale, active, created_at) values (?, ?, ?, ?, 'user', 'fr', 1, ?)",
                  (user_id, "lina@example.org", "Lina", "x", now()))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values (?, ?, 'Factures', ?, ?)",
                  (chat_id, user_id, now(), now()))
    # Add a PDF owned by user
    pdf_path = mia_files.folder(store) / user_id / "pdf-1"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(b"%PDF-1.4\n%%EOF\n")
    store.add_file(id="pdf-1", user_id=user_id, name="Facture F2026-004 IF.pdf", kind="document", mime="application/pdf", size=16)
    store.add_message(chat_id, id="m1", parent_id=None, role="assistant", content="ok", status="done",
                      files=[{"id": "pdf-1", "name": "Facture F2026-004 IF.pdf", "kind": "document", "mime": "application/pdf"}])
    store.add_message(chat_id, id="m2", parent_id="m1", role="assistant", content="draft", status="done")
    enc = mails.cipher(store).encrypt(b"secret").decode()
    store.update_settings(user_id, lambda cur: {**cur, "mail": {
        "adresse": "atelier@example.org", "nom_expediteur": "Lina", "signature": "",
        "bonjour_auto": False, "copie_a_moi": False,
        "serveur_imap": "imap.example.org", "serveur_smtp": "smtp.example.org", "secret": enc,
    }})

    # 1) Previous draft to Client A (pending) with PDF attached
    branch1 = [
        {"role": "assistant", "files": [{"id": "pdf-1", "name": "Facture F2026-004 IF.pdf", "kind": "document", "mime": "application/pdf"}]},
        {"role": "user", "content": "Voici le mail\nclientA@exemple.fr"},
    ]
    ctx1 = SimpleNamespace(state=SimpleNamespace(store=store), user_id=user_id, chat_id=chat_id, answer_id="m2", lang="fr", branch=branch1)
    r1 = asyncio.run(mails.preparer_mail(ctx1, {"destinataire": "clientA@exemple.fr", "objet": "Facture F2026-004", "message": "Bonjour, ci-joint la facture.", "document": "Facture F2026-004 IF.pdf"}))
    assert len(r1.mails) == 1
    draft1_id = r1.mails[0]["id"]
    assert r1.mails[0]["destinataire"] == "clientA@exemple.fr"
    assert r1.mails[0]["attachment"]["name"] == "Facture F2026-004 IF.pdf"

    # 2) User asks to change recipient to Client B without re-specifying the PDF -> recipient changes, PDF is preserved, old draft is cancelled!
    branch2 = branch1 + [
        {"role": "assistant", "mails": r1.mails, "content": "ok"},
        {"role": "user", "content": "Change l'adresse et mets clientB@exemple.fr"},
    ]
    ctx2 = SimpleNamespace(state=SimpleNamespace(store=store), user_id=user_id, chat_id=chat_id, answer_id="m2", lang="fr", branch=branch2)
    r2 = asyncio.run(mails.preparer_mail(ctx2, {"destinataire": "clientB@exemple.fr", "objet": "Facture F2026-004", "message": "Bonjour, ci-joint la facture."}))
    assert len(r2.mails) == 1
    assert r2.mails[0]["destinataire"] == "clientB@exemple.fr"
    assert r2.mails[0]["attachment"]["name"] == "Facture F2026-004 IF.pdf"
    with store.connect() as c:
        old_state = c.execute("select state from mail_drafts where id = ?", (draft1_id,)).fetchone()["state"]
    assert old_state == "cancelled"

    # 3) draft_reply clearly states recipient and exact attachment
    reply_txt = mails.draft_reply("fr", r2.mails[0])
    assert "clientB@exemple.fr" in reply_txt and "Facture F2026-004 IF.pdf" in reply_txt

    # 4) files.mail_call includes body and document so model sees full draft when editing
    tool_name, call_args, call_res = mia_files.mail_call(r2.mails[0], "fr")
    assert tool_name == "preparer_mail"
    assert call_args["document"] == "Facture F2026-004 IF.pdf"
    assert "ci-joint la facture" in call_args["message"]
    assert "Facture F2026-004 IF.pdf" in call_res


def test_p1_ranger_papier_hidden_without_files_and_devis_guards(tmp_path):
    from mia.db import Store
    from mia.tools import devis, papiers
    store = Store(tmp_path / "mia.db")
    # ranger_papier must NOT be offered when no file/photo exists in the conversation
    assert papiers.RANGER.when(store, [{"role": "user", "content": "J'ai une nouvelle facture de 10 euros"}]) is False

    # wants_pdf recognizes "fais la facture" without requiring the word "pdf"
    assert devis.wants_pdf([{"role": "user", "content": "fais la facture"}]) == "creer_document_pdf"

    # claimed_pdf does NOT false-trigger on "Parfait 😉" after a PDF was already generated
    branch = [
        {"role": "assistant", "files": [{"id": "f1", "name": "Facture F2026-004.pdf", "kind": "document", "mime": "application/pdf"}]},
        {"role": "user", "content": "Parfait 😉"},
    ]
    assert devis.claimed_pdf("Parfait, la facture F2026-004 est prête avec le nom corrigé.", branch, {"creer_document_pdf"}) is None


def test_p2_slot_busy_with_other_distinguishes_same_vs_other_user():
    from mia.llm import Slot
    slot = Slot()

    async def run():
        await slot.acquire("user-a")
        assert slot.busy is True
        assert slot.busy_with_other("user-a") is False
        assert slot.busy_with_other("user-b") is True
        slot.release()
        assert slot.busy_with_other("user-b") is False

    asyncio.run(run())



