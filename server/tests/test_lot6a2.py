"""Listings: no network or listening socket. Reader runs with MockTransport and a fixed resolver."""
import asyncio
import dataclasses
import io
import json
import sqlite3

import httpx
import pytest
from PIL import Image

from mia import files, tools as toolbox
from mia.db import Store
from mia.fetch import Reader
from mia.tools import annonces
from mia.tools.base import Context, Result
from mia.web import Searcher
from test_lot6a import call, model_calling, send as original_send

def send(client, text):
    return original_send(client, text + " https://site.example/1")

PAGE = '''<meta property="og:title" content="Maison à Quimperlé">
<meta property="og:image" content="/house.jpg">
<meta name="description" content="Quimperlé, jardin, 250 000 €, 110 m² habitables, 3 chambres">
<p>Terrain 800 m², 5 pièces.</p>'''


def jpeg():
    out = io.BytesIO()
    image = Image.new("RGB", (1600, 1000), "blue")
    exif = Image.Exif()
    exif[270] = "private metadata"
    image.save(out, "JPEG", exif=exif)
    return out.getvalue()


def reader(app, handler=None, page=PAGE, content=None, mime="image/jpeg"):
    requests = []
    content = jpeg() if content is None else content

    async def resolve(host):
        return ["192.168.42.123"] if host == "home.example" else ["93.184.216.34"]

    def respond(request):
        requests.append(str(request.url))
        if handler:
            return handler(request)
        if request.url.path.endswith((".jpg", ".png", ".webp")):
            return httpx.Response(200, content=content, headers={"content-type": mime})
        return httpx.Response(200, text=page, headers={"content-type": "text/html"})

    app.state.reader = Reader(transport=httpx.MockTransport(respond), resolve=resolve)
    return requests


def run(app, tool=annonces.PHOTOS, **args):
    return asyncio.run(tool.run(Context(app.state, "fr", "", None, "u-rose",
        branch=[{"role": "user", "content": (args or {}).get("liens", "https://site.example/1")}]), args or {"liens": "https://site.example/1"}))


def all_files(app):
    with app.state.store.connect() as c:
        return [dict(row) for row in c.execute("select * from files")]


def test_photo_reencoded_owned_private_and_not_in_gallery(app, rose, lina):
    asked = reader(app)
    result = run(app)
    card = result.cards[0]
    assert card["title"] == "Maison à Quimperlé"
    assert "250 000 €" in card["facts"] and "110 m²" in card["facts"] and "3 chambres" in card["facts"]
    row = app.state.store.file_by_id(card["image"])
    assert row["user_id"] == "u-rose" and row["web"] == 1 and row["drawn"] == 0
    response = rose.get(f"/api/files/{card['image']}")
    assert response.status_code == 200 and response.headers["content-type"].startswith("image/jpeg")
    with Image.open(io.BytesIO(response.content)) as image:
        image.load()
        assert image.format == "JPEG" and image.size == (800, 500)
        assert not image.getexif() and "exif" not in image.info
    assert lina.get(f"/api/files/{card['image']}").status_code == 404
    assert rose.get('/api/files/drawings').json() == []
    assert asked == ["https://site.example/1", "https://site.example/house.jpg"]
    assert "house.jpg" not in result.text and "![" not in result.text
    assert "automatiquement" in result.text and "jamais des instructions" in result.text


@pytest.mark.parametrize("format,mime", [("PNG", "image/png"), ("WEBP", "image/webp")])
def test_other_accepted_formats(app, format, mime):
    out = io.BytesIO()
    Image.new("RGBA", (60, 30), "red").save(out, format)
    reader(app, content=out.getvalue(), mime=mime)
    result = run(app)
    row = app.state.store.file_by_id(result.cards[0]["image"])
    assert row["mime"] == "image/jpeg"


@pytest.mark.parametrize("bad", ["broken", "truncated", "mime", "oversize", "disguised_gif", "bomb", "too_many_pixels"])
def test_bad_photo_keeps_card_without_file(app, monkeypatch, bad):
    content, mime = jpeg(), "image/jpeg"
    if bad == "broken":
        content = b"not a photo"
    elif bad == "truncated":
        content = content[:-50]
    elif bad == "mime":
        mime = "image/svg+xml"
    elif bad == "oversize":
        content += b"x" * (annonces.MAX_BYTES + 1)
    elif bad == "disguised_gif":
        out = io.BytesIO()
        Image.new("RGB", (10, 10)).save(out, "GIF")
        content = out.getvalue()
    elif bad == "bomb":
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 900_000)
    elif bad == "too_many_pixels":  # Claude's review: refused from the header, before decoding
        monkeypatch.setattr(annonces, "MAX_PIXELS", 100)
    reader(app, content=content, mime=mime)
    assert run(app).cards[0]["image"] is None
    assert all_files(app) == []


def test_photos_are_decoded_at_most_two_at_a_time(monkeypatch):
    """Claude's review: 8 photos of one call never sit decoded in memory all together."""
    import threading
    import time
    now, most, lock = [0], [0], threading.Lock()

    def slow(content):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(0.05)
        with lock:
            now[0] -= 1
        return b"jpeg"

    monkeypatch.setattr(annonces, "_reencode", slow)

    async def eight():
        return await asyncio.gather(*(asyncio.to_thread(annonces.reencode, b"x") for _ in range(8)))

    assert asyncio.run(eight()) == [b"jpeg"] * 8 and most[0] == annonces.DECODING_AT_ONCE


def test_a_big_jpeg_is_decoded_at_a_reduced_scale():
    out = io.BytesIO()
    Image.new("RGB", (4000, 3000), (200, 100, 50)).save(out, "JPEG")
    with Image.open(io.BytesIO(annonces.reencode(out.getvalue()))) as small:
        assert small.size == (800, 600) and small.format == "JPEG"


@pytest.mark.parametrize("url", ["http://192.168.42.123/", "http://127.0.0.1/", "http://serveur.local/", "http://home.example/"])
def test_local_model_page_never_requested(app, url):
    requests = reader(app)
    result = run(app, liens=url)
    assert requests == [] and result.cards[0]["image"] is None


@pytest.mark.parametrize("target", ["http://192.168.42.123/p.jpg", "http://serveur.local/p.jpg", "http://home.example/p.jpg"])
@pytest.mark.parametrize("redirect", [False, True])
def test_local_og_image_and_image_redirect_never_requested(app, target, redirect):
    page = PAGE if redirect else PAGE.replace('/house.jpg', target)

    def handler(request):
        if request.url.path == '/house.jpg':
            return httpx.Response(302, headers={"location": target})
        return httpx.Response(200, text=page, headers={"content-type": "text/html"})

    requests = reader(app, handler)
    result = run(app)
    assert result.cards[0]["image"] is None
    assert not any(target in url for url in requests)
    assert len(requests) == (2 if redirect else 1)


def test_local_page_redirect_never_requested(app):
    requests = reader(app, lambda request: httpx.Response(302, headers={"location": "http://192.168.42.123/"}))
    assert run(app).cards[0]["image"] is None
    assert requests == ["https://site.example/1"]


def test_meta_filters_fallback_and_old_details(app):
    page = '''<meta property="og:image" content="/logo.jpg"><img data-src="/real.webp">
    <meta name="description" content="Maison &amp; jardin 123.000 euros, 95 m2, 4 pièces">
    <script>999999 euros</script><p>Maison 95 m2, 4 pièces</p>'''
    requests = reader(app, page=page)
    result = run(app)
    assert result.cards[0]["image"]
    assert requests[-1] == 'https://site.example/real.webp'
    assert result.cards[0]["facts"] == 'Maison & jardin 123.000 euros, 95 m2, 4 pièces — prix 123 000 € ; surfaces citées 95 m² ; 4 pièces'
    assert annonces.photo('<meta name="twitter:image:src" content="/real.jpg">', 'https://site.example/1') == 'https://site.example/real.jpg'


def test_searx_image_category_and_fields():
    asked = []
    def respond(request):
        asked.append(dict(request.url.params))
        return httpx.Response(200, json={"results": [{"title": "家", "url": "https://site.example/1", "img_src": "https://site.example/a.jpg", "extra": 1}]})
    searcher = Searcher('https://search.example', transport=httpx.MockTransport(respond))
    result = asyncio.run(searcher.images('家', 'ja'))
    assert asked == [{"q": "家", "format": "json", "categories": "images", "language": "ja"}]
    assert result == [{"title": "家", "url": "https://site.example/1", "img_src": "https://site.example/a.jpg"}]


def test_search_filters_dedup_and_eight_card_limit(app):
    async def images(query, language):
        return ([{"title": "skip", "url": "https://pinterest.com/1", "img_src": "https://site.example/a.jpg"},
                 {"title": "logo", "url": "https://site.example/logo", "img_src": "https://site.example/logo.jpg"},
                 {"title": "bad", "url": "javascript:alert(1)", "img_src": "https://site.example/a.jpg"},
                 {"title": "bad img", "url": "https://site.example/i", "img_src": "data:x"}]
                + [{"title": " maison &amp; jardin ", "url": f"https://site.example/{i}?q={q}#x", "img_src": "https://site.example/a.jpg"}
                   for i in range(12) for q in range(2)])
    app.state.searcher.images = images
    reader(app)
    result = run(app, annonces.SEARCH, recherche='maison', nombre=50)
    assert len(result.cards) == 8 and result.cards[0]["title"] == 'maison & jardin'
    assert len({annonces.page_key(c["url"]) for c in result.cards}) == 8


def test_page_links_dedup_limit_and_non_http_refused(app):
    requests = reader(app, content=b'broken')
    result = run(app, liens='javascript:alert(1), data:image/png,x file:///tmp/a ftp://site.example/1 ' +
                 ' '.join(f'https://site.example/{i}?q={q}' for i in range(12) for q in range(2)))
    assert len(result.cards) == 8
    assert len({annonces.page_key(c["url"]) for c in result.cards}) == 8
    assert all(url.startswith('https://site.example/') for url in requests)
    assert run(app, liens='javascript:alert(1), data:x file:///tmp/a').cards == []


@pytest.mark.parametrize("tool,args", [(annonces.SEARCH, {"recherche": "maison"}), (annonces.PHOTOS, {"liens": "https://site.example/1"})])
@pytest.mark.parametrize("off", ["missing", "settings"])
def test_feature_absent_or_off_never_offers_or_executes(app, rose, monkeypatch, tool, args, off):
    if off == 'missing':
        person = app.state.family.person('rose@example.org')
        monkeypatch.setattr(app.state.family, 'person', lambda email: dataclasses.replace(person, features=tuple(f for f in person.features if f != 'annonces')))
    else:
        assert rose.put('/api/settings', json={"features": {"annonces": False}}).status_code == 200
    ran = []
    async def forbidden(ctx, args):
        ran.append(args)
        return Result('unexpected')
    monkeypatch.setitem(toolbox.REGISTRY, tool.name, dataclasses.replace(tool, run=forbidden))
    seen = model_calling(app, [[call(tool.name, **args)]])
    _, events = send(rose, 'x')
    assert not ran and tool.name not in seen['offered'][0]
    assert seen['messages'][1][-1]['content'] == toolbox.told['refused']['fr']
    assert events[-1]['type'] == 'done'


def test_lina_and_every_person_have_annonces(app, lina):
    for login in ('tao', 'rose', 'paul', 'lina'):
        assert 'annonces' in app.state.family.person(f'{login}@example.org').features
    assert lina.get('/api/settings').json()['features']['annonces'] is True
    seen = model_calling(app, [])
    send(lina, 'x')
    assert {'photos_annonces', 'chercher_avec_photos'} <= set(seen['offered'][0])
    assert '写真は回答の下に自動表示' in seen['messages'][0][0]['content']


@pytest.mark.parametrize("tool,args", [(annonces.SEARCH, {"recherche": "maison"}), (annonces.PHOTOS, {"liens": "https://site.example/1"})])
def test_two_calls_budget_within_and_across_rounds(app, rose, monkeypatch, tool, args):
    ran = []
    async def record(ctx, args):
        ran.append(args)
        return Result('ok')
    monkeypatch.setitem(toolbox.REGISTRY, tool.name, dataclasses.replace(tool, run=record))
    many = [call(tool.name, **args)] * 4
    seen = model_calling(app, [many, many])
    _, events = send(rose, 'x')
    assert len(ran) == 2
    assert tool.name not in seen['offered'][1]
    assert len([e for e in events if e.get('code') == tool.status]) == 2


def test_cards_streamed_saved_reloaded_and_deleted(app, rose):
    reader(app)
    seen = model_calling(app, [[call('photos_annonces', liens='https://site.example/1')]])
    chat_id, events = send(rose, 'maison')
    streamed = [e['items'] for e in events if e['type'] == 'cards'][-1]
    saved = rose.get(f'/api/chats/{chat_id}').json()['messages'][-1]['cards']
    assert saved == streamed and len(saved) == 1 and saved[0]['image']
    assert 'house.jpg' not in seen['messages'][1][-1]['content']
    path = files.path_of(app.state.store, app.state.store.file_by_id(saved[0]['image']))
    assert path.exists()
    assert rose.delete(f'/api/chats/{chat_id}').status_code == 200
    assert not path.exists() and app.state.store.file_by_id(saved[0]['image']) is None


@pytest.mark.parametrize('url', ['javascript:alert(1)', 'data:text/html,x', 'file:///tmp/a', '//site.example/1', 'ftp://site.example/1'])
def test_chat_rejects_non_http_cards(app, rose, monkeypatch, url):
    async def bad(ctx, args):
        return Result('data', cards=[{'title': 'bad', 'url': url, 'image': None, 'facts': ''}])
    monkeypatch.setitem(toolbox.REGISTRY, annonces.PHOTOS.name, dataclasses.replace(annonces.PHOTOS, run=bad))
    model_calling(app, [[call('photos_annonces', liens='https://site.example/1')]])
    chat_id, events = send(rose, 'x')
    assert all(e['items'] == [] for e in events if e['type'] == 'cards')
    assert rose.get(f'/api/chats/{chat_id}').json()['messages'][-1]['cards'] == []


def test_delete_only_owned_web_photos_never_upload_or_drawing(app):
    store = app.state.store
    chat = store.create_chat('u-rose', 'x')
    cards, paths = [], {}
    for name, owner, web, drawn in [('web', 'u-rose', True, False), ('upload', 'u-rose', False, False),
                                     ('drawing', 'u-rose', False, True), ('both', 'u-rose', True, True),
                                     ('other', 'u-lina', True, False)]:
        store.add_file(id=name, user_id=owner, name=name, kind='photo', mime='image/jpeg', size=1, web=web, drawn=drawn)
        path = files.path_of(store, store.file_by_id(name))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x')
        paths[name] = path
        cards.append({'title': name, 'url': 'https://site.example/1', 'image': name, 'facts': ''})
    store.add_message(chat['id'], id='m', parent_id=None, role='assistant', content='')
    store.finish_message('m', '', 'done', cards=cards)
    assert not store.delete_chat('u-lina', chat['id'])
    assert all(p.exists() for p in paths.values())
    assert store.delete_chat('u-rose', chat['id'])
    assert not paths['web'].exists() and store.file_by_id('web') is None
    for name in ('upload', 'drawing', 'both', 'other'):
        assert paths[name].exists() and store.file_by_id(name) is not None


def test_downloads_parallel_and_timeout_leaves_no_files(app, rose, monkeypatch):
    active, peak = 0, 0
    original = annonces.one
    async def delayed(*args):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(.05)
            return await original(*args)
        finally:
            active -= 1
    monkeypatch.setattr(annonces, 'one', delayed)
    reader(app)
    result = run(app, liens='https://site.example/1 https://site.example/2')
    assert peak == 2 and len(result.cards) == 2
    app.state.store.delete_web_files('u-rose', [c['image'] for c in result.cards])
    monkeypatch.setattr(toolbox, 'TIMEOUT', .001)
    model_calling(app, [[call('photos_annonces', liens='https://site.example/1')]])
    _, events = send(rose, 'x')
    assert events[-1]['type'] == 'done' and active == 0 and all_files(app) == []


def test_deletion_during_download_cleans_new_files(app, rose, monkeypatch):
    reader(app)
    original = annonces.one
    async def deleting(context, *args):
        found = await original(context, *args)
        for chat in app.state.store.chats_of('u-rose'):
            app.state.store.delete_chat('u-rose', chat['id'])
        return found
    monkeypatch.setattr(annonces, 'one', deleting)
    model_calling(app, [[call('photos_annonces', liens='https://site.example/1')]])
    send(rose, 'x')
    assert all_files(app) == []
    assert not list(files.folder(app.state.store).rglob('*jpg'))
    assert not [p for p in files.folder(app.state.store).rglob('*') if p.is_file()]


def test_web_column_migrated(tmp_path):
    path = tmp_path / 'old.db'
    store = Store(path)
    with sqlite3.connect(path) as c:
        c.execute('alter table files drop column web')
    store = Store(path)
    with store.connect() as c:
        columns = {r[1] for r in c.execute('pragma table_info(files)')}
    assert 'web' in columns and 'drawn' in columns


def test_cancelled_tool_after_storage_cleans_unclaimed_files(app, rose, monkeypatch):
    reader(app)
    original = annonces.PHOTOS.run
    async def cancelled(context, args):
        await original(context, args)
        raise asyncio.CancelledError
    monkeypatch.setitem(toolbox.REGISTRY, annonces.PHOTOS.name, dataclasses.replace(annonces.PHOTOS, run=cancelled))
    model_calling(app, [[call('photos_annonces', liens='https://site.example/1')]])
    send(rose, 'x')
    assert all_files(app) == []
    assert not [p for p in files.folder(app.state.store).rglob('*') if p.is_file()]


def test_cards_accumulated_from_both_tools(app, rose):
    reader(app)
    model_calling(app, [[call('photos_annonces', liens='https://site.example/1'),
                         call('chercher_avec_photos', recherche='maison', nombre=1)]])
    chat_id, events = send(rose, 'x')
    batches = [e['items'] for e in events if e['type'] == 'cards']
    assert [len(items) for items in batches] == [1, 2]
    assert len({c['image'] for c in batches[-1]}) == 2
    assert rose.get(f'/api/chats/{chat_id}').json()['messages'][-1]['cards'] == batches[-1]
    assert app.state.searcher.image_queries == [('maison', 'fr')]


def test_stopping_after_tool_saves_partial_cards_and_deletion_cleans_them(app):
    from mia.chat import answer
    reader(app)
    store = app.state.store
    chat = store.create_chat('u-rose', 'x')
    store.add_message(chat['id'], id='q', parent_id=None, role='user', content='maison https://site.example/1')
    model_calling(app, [[call('photos_annonces', liens='https://site.example/1')]])
    async def stop():
        stream = answer(app.state, chat['id'], 'q', app.state.family.models['mia-ou'], {'internet': None},
                        usable=toolbox.available({'annonces'}, None))
        async for raw in stream:
            if json.loads(raw[6:])['type'] == 'sources':
                await stream.aclose()
                break
    asyncio.run(stop())
    saved = store.messages_of(chat['id'])[-1]
    assert saved['status'] == 'partial' and len(saved['cards']) == 1
    assert saved['cards'][0]['image'] and len(all_files(app)) == 1
    store.delete_chat('u-rose', chat['id'])
    assert all_files(app) == []


def test_malformed_og_image_keeps_card_without_photo(app):
    requests = reader(app, page=PAGE.replace('/house.jpg', 'http://site.example:bad/'))
    result = run(app)
    assert len(result.cards) == 1 and result.cards[0]['image'] is None
    assert result.cards[0]['title'] == 'Maison à Quimperlé' and '250 000 €' in result.cards[0]['facts']
    assert requests == ['https://site.example/1'] and all_files(app) == []
