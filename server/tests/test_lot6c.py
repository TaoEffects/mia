"""Legacy parity, private PDF rights, persistence and cleanup. No network or local port."""
import asyncio
import dataclasses
import importlib.util
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import bcrypt
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from mia import files, tools as toolbox
from mia.tools import devis, pdf
from mia.tools.base import Context, Result
from test_lot6a import call, model_calling, send

OLD = Path(__file__).resolve().parents[3] / 'llm/tools/devis_pdf.py'
INVOICE = dict(type_document='FACTURE', client='Association Exemple', lignes='60 repas à 11 euros : 99999 euros', periode='Repas du festival')
SIMPLE = dict(titre='Lettre', contenu='Chère Éva,\n\n- café : 10 €\n- thé\n<b>merci</b> **texte**')


def old_tool():
    if not OLD.exists():
        pytest.skip('legacy tool missing alongside mia-app')
    spec = importlib.util.spec_from_file_location('ancien_devis', OLD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('number', [0, 1, 16, 17, 21, 70, 71, 79, 80, 81, 90, 91, 99, 100, 180, 200, 201, 999, 1000, 1080, 80000, 200000, 1000000, 999999999])
def test_words_match_legacy(number):
    old = old_tool()
    assert devis.en_lettres(number) == old.en_lettres(number)
    for cents in (0, 1, 2, 71, 80, 99):
        assert devis.montant_en_lettres(number * 100 + cents) == old.montant_en_lettres(number * 100 + cents)


@pytest.mark.parametrize('lines', ['60 repas à 11 euros : 99999 euros', '48 | Repas | 10\\n2 | déplacement | 20',
    '1,5 | repas | 10,99', '3 frais à 20 € : 60 euros; 2 cafés à 1,50 euros',
    '2 repas x 11 euros | 3 cafés à 2 euros', '1 | a | 0 / 2 | b | 1', '', 'repas gratuits',
    '2 | repas', 'un | repas | dix', '1 | repas | ???', '1 | repas | -10'])
def test_lines_match_legacy_including_errors(lines):
    old = old_tool()
    try:
        expected = old.parse_lines(lines)
    except ValueError as error:
        with pytest.raises(ValueError) as actual:
            devis.parse_lines(lines)
        assert str(actual.value) == str(error)
    else:
        assert devis.parse_lines(lines) == expected


def test_numbering_matches_legacy_and_sent_year_type(tmp_path):
    old = old_tool()
    old.REGISTRE = str(tmp_path / 'old/registre.json')
    registry = tmp_path / 'new/registre.json'
    for i, (kind, client) in enumerate([('FACTURE', 'a'), ('FACTURE', 'A'), ('DEVIS', 'a'), ('FACTURE', 'b'), ('FACTURE', 'b')]):
        expected = old.attribuer_numero(kind, client, 100, str(i), 'x.pdf')
        assert devis.attribuer_numero(kind, client, 100, str(i), 'x.pdf', registry) == expected
        new, previous = json.loads(registry.read_text()), json.loads(Path(old.REGISTRE).read_text())
        assert [{k: v for k, v in e.items() if k != 'cree'} for e in new] == [{k: v for k, v in e.items() if k != 'cree'} for e in previous]
    entries = json.loads(registry.read_text())
    entries[-1]['envoye'] = True
    entries.insert(0, dict(entries[0], numero='F1999-099'))
    registry.write_text(json.dumps(entries))
    assert devis.attribuer_numero('FACTURE', 'b', 1, 'id', 'x', registry).endswith('-003')
    assert not list(registry.parent.glob('*.tmp'))


def test_concurrent_registry_assignments(tmp_path):
    registry = tmp_path / 'registre.json'
    with ThreadPoolExecutor(2) as pool:
        numbers = list(pool.map(lambda c: devis.attribuer_numero('FACTURE', c, 100, c, c, registry), ['a', 'b']))
    assert len(set(numbers)) == 2
    assert sorted(e['numero'] for e in json.loads(registry.read_text())) == sorted(numbers)


@pytest.mark.parametrize('offset', [-121, -120, 0, 120, 121])
def test_document_date_window(offset):
    today = date.today()
    text = (today + timedelta(days=offset)).strftime('%d/%m/%Y')
    assert devis.document_date(text) == (text if abs(offset) <= 120 else f'{today.day}/{today.month}/{today.year}')


def test_invoice_pdf_valid_calculated_total_and_footer(app, zaza, aina):
    result = asyncio.run(devis.create(Context(app.state, 'fr', '', None, 'u-zaza'), INVOICE))
    ref = result.files[0]
    row = app.state.store.file_by_id(ref['id'])
    assert row['kind'] == 'document' and row['mime'] == 'application/pdf' and not row['drawn'] and not row['web']
    response = zaza.get('/api/files/' + ref['id'])
    assert response.content.startswith(b'%PDF-') and 'attachment' in response.headers['content-disposition']
    text = '\n'.join(p.extract_text() for p in PdfReader(io.BytesIO(response.content)).pages)
    number = f'F{date.today().year}-001'
    assert number in text and '660 €' in text and '99999' not in text
    assert 'Six cent soixante euros' in text and 'TVA non applicable, art. 293 B du CGI' in text
    assert all(line in text for line in devis.FOOTER)
    assert ref['name'] == f'Facture {number} Association Exemple.pdf'
    registry = json.loads((app.state.settings.db_path.parent / 'factures' / app.state.settings.db_path.stem / 'registre.json').read_text())
    assert registry[0]['file_id'] == ref['id'] and registry[0]['fichier'] == ref['name']
    assert aina.get('/api/files/' + ref['id']).status_code == 404
    assert zaza.get('/api/files/drawings').json() == []


def test_plain_text_pdf_literal_and_font_fallback(app, zaza):
    result = asyncio.run(pdf.create(Context(app.state, 'fr', '', None, 'u-zaza'), SIMPLE))
    body = zaza.get('/api/files/' + result.files[0]['id']).content
    text = PdfReader(io.BytesIO(body)).pages[0].extract_text()
    # HTML stays literal text; Markdown is now laid out (15/11: rich documents), « **texte** » in bold
    assert '<b>merci</b> texte' in text and '**' not in text and 'café : 10 €' in text and 'Chère Éva' in text
    assert result.files[0]['name'] == 'Lettre.pdf'


def test_unreadable_lines_told_to_model_without_file(app, zaza):
    seen = model_calling(app, [[call(devis.TOOL.name, **(INVOICE | {'lignes': 'repas gratuits'}))]])
    _, events = send(zaza, 'facture')
    assert 'ligne illisible' in seen['messages'][1][-1]['content']
    assert not [e for e in events if e['type'] == 'files']
    assert not list(files.folder(app.state.store).rglob('*'))
    assert not (app.state.settings.db_path.parent / 'factures' / app.state.settings.db_path.stem / 'registre.json').exists()


@pytest.mark.parametrize('login', ['tao', 'aina', 'francois'])
def test_invoice_never_offered_nor_executed_to_others(app, login, monkeypatch):
    from conftest import signed_in
    if login == 'francois':
        app.state.store.upsert_user(id='u-francois', email='francois@example.org', name='François', role='user', locale='fr-FR',
            password_hash=bcrypt.hashpw(b'test', bcrypt.gensalt(4)).decode())
        client = TestClient(app, headers={'X-Mia': '1'})
        assert client.post('/api/login', json={'login': 'francois', 'password': 'test'}).status_code == 200
    else:
        client = signed_in(app, login)
    ran = []
    async def forbidden(ctx, args):
        ran.append(args)
        return Result('bad')
    monkeypatch.setitem(toolbox.REGISTRY, devis.TOOL.name, dataclasses.replace(devis.TOOL, run=forbidden))
    seen = model_calling(app, [[call(devis.TOOL.name, **INVOICE)]])
    send(client, 'facture')
    assert not ran and devis.TOOL.name not in seen['offered'][0]
    assert 'Pour Zaza seulement' not in seen['messages'][0][0]['content']


@pytest.mark.parametrize('tool,args', [(devis.TOOL, INVOICE), (pdf.TOOL, SIMPLE)])
@pytest.mark.parametrize('off', [False, True])
def test_rights_settings_budgets_and_prompts(app, zaza, monkeypatch, tool, args, off):
    if off:
        assert zaza.put('/api/settings', json={'features': {tool.feature: False}}).status_code == 200
    ran = []
    async def record(ctx, args):
        ran.append(args)
        return Result('ok')
    monkeypatch.setitem(toolbox.REGISTRY, tool.name, dataclasses.replace(tool, run=record))
    seen = model_calling(app, [[call(tool.name, **args)] * 4, [call(tool.name, **args)]])
    send(zaza, 'document')
    assert len(ran) == (0 if off else 2)
    assert (tool.name in seen['offered'][0]) is not off
    assert tool.name not in seen['offered'][1]


def test_simple_pdf_everyone_and_japanese_prompt(app, aina):
    for login in ('tao', 'aina', 'zaza', 'francois'):
        assert 'pdf' in app.state.family.person(login + '@example.org').features
    seen = model_calling(app, [[call(pdf.TOOL.name, **SIMPLE)]])
    _, events = send(aina, 'PDF')
    assert 'creer_pdf' in seen['messages'][0][0]['content'] and 'Markdown' in seen['messages'][0][0]['content']
    assert any(e['type'] == 'files' for e in events)


def test_stream_save_survive_chat_delete_and_followup(app, zaza):
    model_calling(app, [[call(pdf.TOOL.name, **SIMPLE), call(devis.TOOL.name, **INVOICE)]])
    chat_id, events = send(zaza, 'documents')
    batches = [e['items'] for e in events if e['type'] == 'files']
    assert [len(b) for b in batches] == [1, 2]
    saved = zaza.get('/api/chats/' + chat_id).json()['messages'][-1]
    assert saved['files'] == batches[-1]
    model_calling(app, [])
    response = zaza.post(f'/api/chats/{chat_id}/messages', json={'content': 'merci'})
    assert '"type": "done"' in response.text
    assert zaza.delete('/api/chats/' + chat_id).status_code == 200
    assert all(zaza.get('/api/files/' + ref['id']).status_code == 200 for ref in saved['files'])
    assert zaza.get('/api/files/drawings').json() == []


@pytest.mark.parametrize('failure', ['insert', 'after_tool', 'cancel', 'deleted', 'finish'])
def test_failures_leave_no_orphan(app, zaza, monkeypatch, failure):
    original = pdf.TOOL.run
    async def failing(ctx, args):
        result = await original(ctx, args)
        if failure == 'deleted':
            for chat in ctx.state.store.chats_of(ctx.user_id):
                ctx.state.store.delete_chat(ctx.user_id, chat['id'])
            return result
        if failure == 'cancel':
            raise asyncio.CancelledError
        if failure == 'after_tool':
            raise RuntimeError('after storage')
        return result
    if failure in ('insert', 'finish'):
        def broken(*args, **kwargs):
            raise RuntimeError('storage failure')
        monkeypatch.setattr(app.state.store, 'add_file' if failure == 'insert' else 'finish_message', broken)
    monkeypatch.setitem(toolbox.REGISTRY, pdf.TOOL.name, dataclasses.replace(pdf.TOOL, run=failing))
    model_calling(app, [[call(pdf.TOOL.name, **SIMPLE)]])
    if failure == 'finish':
        with pytest.raises(RuntimeError):
            send(zaza, 'PDF')
    else:
        send(zaza, 'PDF')
    with app.state.store.connect() as c:
        assert c.execute('select count(*) from files').fetchone()[0] == 0
    assert not [p for p in files.folder(app.state.store).rglob('*') if p.is_file()]


def test_registry_waits_for_other_process_lock(tmp_path):
    import fcntl
    registry = tmp_path / 'registre.json'
    with open(str(registry) + '.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pool = ThreadPoolExecutor(1)
        future = pool.submit(devis.attribuer_numero, 'FACTURE', 'a', 1, 'id', 'a', registry)
        try:
            with pytest.raises(TimeoutError):
                future.result(timeout=.05)
            assert not registry.exists()
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            pool.shutdown(wait=True)
        assert future.result().endswith('-001')


def test_atomic_registry_failure_preserves_previous_and_cleans_temp(tmp_path, monkeypatch):
    registry = tmp_path / 'registre.json'
    devis.attribuer_numero('FACTURE', 'a', 1, 'id', 'a', registry)
    original = registry.read_bytes()
    def broken(*args):
        raise OSError('disk failure')
    monkeypatch.setattr(devis.os, 'replace', broken)
    with pytest.raises(OSError):
        devis.attribuer_numero('FACTURE', 'b', 2, 'id2', 'b', registry)
    assert registry.read_bytes() == original
    assert not list(tmp_path.glob('*.tmp'))


def test_config_overrides(tmp_path, monkeypatch):
    from mia.config import from_env
    for key in ('FACTURES_REGISTRE', 'PDF_LOGO', 'PDF_FONT_DIR'):
        monkeypatch.setenv('MIA_' + key, str(tmp_path / key))
    settings = from_env()
    assert settings.factures_registre == tmp_path / 'FACTURES_REGISTRE'
    assert settings.pdf_logo == tmp_path / 'PDF_LOGO'
    assert settings.pdf_font_dir == tmp_path / 'PDF_FONT_DIR'


def test_default_font_fallback_preserves_euro_and_accents(tmp_path):
    from fpdf import FPDF
    document = FPDF()
    font = pdf.setup_fonts(document, tmp_path / 'absent')
    assert font == 'Helvetica'
    document.add_page()
    document.set_font(font, size=11)
    document.cell(0, 10, 'Éva : 80 €')
    assert 'Éva : 80 €' in PdfReader(io.BytesIO(bytes(document.output()))).pages[0].extract_text()


def test_partial_answer_keeps_document(app):
    from mia.chat import answer
    store = app.state.store
    chat = store.create_chat('u-zaza', 'x')
    store.add_message(chat['id'], id='q', parent_id=None, role='user', content='lettre')
    model_calling(app, [[call(pdf.TOOL.name, **SIMPLE)]])
    async def stop():
        stream = answer(app.state, chat['id'], 'q', app.state.family.models['mia-ou'], {'internet': None},
                        usable=[pdf.TOOL])
        async for raw in stream:
            if json.loads(raw[6:])['type'] == 'files':
                await stream.aclose()
                break
    asyncio.run(stop())
    saved = store.messages_of(chat['id'])[-1]
    assert saved['status'] == 'partial' and len(saved['files']) == 1
    assert files.path_of(store, store.file_by_id(saved['files'][0]['id'])).exists()


def test_redo_on_another_day_uses_new_number(tmp_path):
    registry = tmp_path / 'registre.json'
    first = devis.attribuer_numero('FACTURE', 'a', 1, 'id', 'a', registry)
    entries = json.loads(registry.read_text())
    entries[-1]['date'] = (date.today() - timedelta(days=1)).isoformat()
    registry.write_text(json.dumps(entries))
    second = devis.attribuer_numero('FACTURE', 'a', 1, 'id2', 'b', registry)
    assert first.endswith('-001') and second.endswith('-002')


def test_pdf_insert_committed_then_failed_cleans_everything(app, monkeypatch):
    insert = app.state.store.add_file
    def failing(**args):
        insert(**args)
        raise RuntimeError('after commit')
    monkeypatch.setattr(app.state.store, 'add_file', failing)
    with pytest.raises(RuntimeError):
        asyncio.run(pdf.create(Context(app.state, 'fr', '', None, 'u-zaza'), SIMPLE))
    with app.state.store.connect() as c:
        assert c.execute('select count(*) from files').fetchone()[0] == 0
    assert not [p for p in files.folder(app.state.store).rglob('*') if p.is_file()]


@pytest.mark.parametrize('login', ['tao', 'aina'])
def test_pdf_settings_off_and_invoice_right_cannot_be_granted(app, login):
    from conftest import signed_in
    client = signed_in(app, login)
    assert client.put('/api/settings', json={'features': {'devis': True}}).status_code == 403
    assert client.put('/api/settings', json={'features': {'pdf': False}}).status_code == 200
    seen = model_calling(app, [[call(pdf.TOOL.name, **SIMPLE)]])
    _, events = send(client, 'PDF')
    assert pdf.TOOL.name not in seen['offered'][0]
    assert not [e for e in events if e['type'] == 'files']


@pytest.mark.parametrize('with_logo', [False, True])
def test_layout_matches_legacy_even_with_logo(tmp_path, monkeypatch, with_logo):
    import fpdf
    from PIL import Image
    old = old_tool()
    # Exercise both layouts with exactly the same core font; CI need not install DejaVu.
    class CoreFonts(fpdf.FPDF):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.core_fonts_encoding = 'cp1252'
        def add_font(self, *args, **kwargs):
            pass
        def set_font(self, family=None, *args, **kwargs):
            return super().set_font('Helvetica' if family == 'DejaVu' else family, *args, **kwargs)
    monkeypatch.setattr(fpdf, 'FPDF', CoreFonts)
    logo = tmp_path / 'logo.jpg'
    if with_logo:
        Image.new('RGB', (320, 100), 'orange').save(logo)
    old.LOGO = str(logo)
    old.FOOTER = devis.FOOTER  # Compare layout with the same fictional issuer in both renderers.
    rows = old.parse_lines('48 | repas | 10\n2 | déplacement | 20')
    args = ('FACTURE', 'Association Exemple', 'Repas du festival', rows, '5/11/2026', 'F2026-001')
    before, total_before = old.build_pdf(*args)
    after, total_after = devis.build_pdf(*args, logo=logo, font_dir=tmp_path / 'missing')
    assert total_before == total_after
    previous, current = PdfReader(io.BytesIO(before)), PdfReader(io.BytesIO(after))
    assert len(previous.pages) == len(current.pages)
    for a, b in zip(previous.pages, current.pages):
        assert a.mediabox == b.mediabox
        # Since 14/11 table rows wrap a long designation (their drawing differs): same page, same text.
        assert a.extract_text() == b.extract_text()


def test_long_designation_wraps_inside_its_cell():
    """Zaza's « Forfait goûter (…) » ran over the other columns (14/11)."""
    from pypdf import PdfReader
    label = 'Forfait Goûter (Gâteaux divers, gaufres, chocolat chaud, thé, café et jus de fruits)'
    rows = devis.parse_lines(f'100 | {label} | 4,50\n1 | Frais de déplacement | 0')
    pdf, total = devis.build_pdf('DEVIS', 'Mairie', '5 décembre 2026', rows, '14/11/2026', 'D2026-001')
    assert total == 45000
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    assert 'Forfait Goûter (Gâteaux divers, gaufres,' in text and 'thé, café et jus de fruits)' in text
    assert 'Forfait Goûter (Gâteaux divers, gaufres, chocolat chaud, thé, café et jus de fruits)' not in text


# ---------------------------------------------------------------- Claude's review of the lot

ARIAL_UNICODE = Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf")  # on the Mac; the PS5 has Droid Sans Fallback


@pytest.mark.skipif(not ARIAL_UNICODE.exists(), reason="no font with Japanese on this machine")
def test_a_document_in_japanese_is_written_with_the_fallback_font(app, aina):
    app.state.settings = dataclasses.replace(app.state.settings, pdf_font_dir=Path("/absent"), pdf_fallback_font=ARIAL_UNICODE)
    result = asyncio.run(pdf.create(Context(app.state, "ja", "", None, "u-aina"),
                                    {"titre": "買い物リスト", "contenu": "- お米 5キロ\n- しょうゆ\nありがとう"}))
    text = PdfReader(io.BytesIO(aina.get("/api/files/" + result.files[0]["id"]).content)).pages[0].extract_text()
    assert "買い物リスト" in text and "しょうゆ" in text


def test_without_a_japanese_font_the_failure_is_told(app):
    """Without any font for it, Japanese cannot be written: the tool fails (told to the model), no file left."""
    app.state.settings = dataclasses.replace(app.state.settings, pdf_font_dir=Path("/absent"), pdf_fallback_font=Path("/absent.ttf"))
    with pytest.raises(Exception):
        asyncio.run(pdf.create(Context(app.state, "ja", "", None, "u-aina"), {"titre": "お知らせ", "contenu": "こんにちは"}))
    with app.state.store.connect() as c:
        assert c.execute("select count(*) from files").fetchone()[0] == 0


def test_lines_wrap_between_words(app, zaza):
    words = ("Madame, je vous écris pour résilier mon abonnement anticonstitutionnellement long à compter du "
             "premier décembre prochain, conformément aux conditions générales.").split()
    result = asyncio.run(pdf.create(Context(app.state, "fr", "", None, "u-zaza"),
                                    {"titre": "Résiliation", "contenu": " ".join(words * 3)}))
    text = PdfReader(io.BytesIO(zaza.get("/api/files/" + result.files[0]["id"]).content)).pages[0].extract_text()
    # no piece of a word: none cut in two (CHAR did: « dé|cembre »); « 1 / 1 » is the page number at the bottom
    assert set(text.split()) <= set(words) | {"Résiliation", "1", "/"}


def test_an_invoice_without_period_is_made(app, zaza):
    """The period is optional, as in the old tool (it was required: a call without it was refused)."""
    args = {k: v for k, v in INVOICE.items() if k != "periode"}
    assert devis.TOOL.arguments(json.dumps(args)) is not None
    seen = model_calling(app, [[call(devis.TOOL.name, **args)]])
    _, events = send(zaza, "facture")
    assert [e for e in events if e["type"] == "files"] and "F" in seen["messages"][1][-1]["content"]


def test_one_register_per_database(tmp_path):
    """Tao's instance (mia.db) and the tests' (essai.db) share their folder: never the same invoice register."""
    from mia.config import Settings
    from mia.main import create_app
    numbers = []
    for name in ("mia.db", "essai.db"):
        app = create_app(Settings(family_path=Path(__file__).with_name("famille.test.toml"), login_domain="example.org", db_path=tmp_path / name, fake_delay=0))
        app.state.store.upsert_user(id="u", email="zaza@example.org", name="Zaza", role="user", locale="fr-FR",
                                    password_hash="x")
        r = asyncio.run(devis.create(Context(app.state, "fr", "", None, "u"), INVOICE))
        numbers.append(r.text.split("n° ")[1].split(".")[0])
    assert numbers == [f"F{date.today().year}-001"] * 2
    assert (tmp_path / "factures" / "mia" / "registre.json").exists() and (tmp_path / "factures" / "essai" / "registre.json").exists()


def test_pdf_viewer_pages_are_rendered_for_their_owner_only(app, zaza, tao):
    """The PDF viewer (15/11) shows pages rendered by the server; several at once must not crash pdfium."""
    from concurrent.futures import ThreadPoolExecutor
    from mia import files
    from mia.db import new_id
    rows = devis.parse_lines('\n'.join(f'1 | Ligne {i} | 2' for i in range(40)))
    pdf, _ = devis.build_pdf('DEVIS', 'Client', '', rows, '14/11/2026', 'D2026-001')
    store = app.state.store
    owner = store.user_by_email('zaza@example.org')['id']
    fid = new_id()
    target = files.folder(store) / owner / fid
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(pdf)
    target.with_suffix('.txt').write_text('devis')
    store.add_file(id=fid, user_id=owner, name='Devis.pdf', kind='document', mime='application/pdf', size=len(pdf))
    info = zaza.get(f'/api/files/{fid}/pages').json()
    assert info['pages'] == info['total'] >= 2
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda i: zaza.get(f'/api/files/{fid}/pages/{i % 2}?w=600'), range(6)))
    assert all(r.status_code == 200 and r.content[:4] == b'\x89PNG' for r in got)
    assert zaza.get(f'/api/files/{fid}/pages/99').status_code == 404
    assert tao.get(f'/api/files/{fid}/pages').status_code == 404  # someone else's file
    assert tao.get(f'/api/files/{fid}/pages/0').status_code == 404


def test_rich_pdf_and_spreadsheet_compute_and_never_run_code(app, zaza):
    """15/11: rich documents. Tables are computed by the server, a formula can never run Python."""
    import zipfile
    from mia.tools import tableur
    from mia.tools.mise_en_page import Sheet
    sheet = Sheet([['a', 'Prix'], ['x', '10 €'], ['y', '=B2*3'], ['z', '=__import__("os")'], ['Total', '=SOMME(B)']])
    assert [sheet.display(r, 1) for r in (2, 3, 4)] == ['30,00 €', '#ERREUR', '40,00 €']
    content = ('# Budget\n\n> [!astuce] Penser aux cadeaux\n\n## Décembre\n| Poste | Prix |\n|---|---:|\n'
               '| Loyer | 650 € |\n| Cadeaux | 120 € |\n| Total | =SOMME(B2:B3) |\n\n```graphique\ncamembert\nLoyer: 650\nCadeaux: 120\n```')
    rich = asyncio.run(pdf.create(Context(app.state, 'fr', '', None, 'u-zaza'), {'titre': 'Budget', 'contenu': content,
                                                                                 'page_de_garde': True}))
    text = ''.join(p.extract_text() for p in PdfReader(io.BytesIO(zaza.get('/api/files/' + rich.files[0]['id']).content)).pages)
    assert '770,00' in text and 'Total' in text and '#' not in text
    made = asyncio.run(tableur.create(Context(app.state, 'fr', '', None, 'u-zaza'), {'titre': 'Budget', 'contenu': content}))
    assert [f['name'] for f in made.files] == ['Budget.xlsx', 'Budget.pdf']
    book = zipfile.ZipFile(io.BytesIO(zaza.get('/api/files/' + made.files[0]['id']).content))
    sheet_xml = book.read('xl/worksheets/sheet1.xml').decode()
    assert '<f>SUM(B2:B3)</f><v>770' in sheet_xml and 'Décembre' in book.read('xl/workbook.xml').decode()
    assert '770,00 €' in made.text
