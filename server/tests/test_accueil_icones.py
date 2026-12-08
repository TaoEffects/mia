"""Réglage « message d'accueil » (chacun le sien) et icônes des sites des sources."""
import asyncio

import pytest

from mia.favicons import kind_of, valid_host
from mia.fetch import Page

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20


def test_hello_own_lines_then_back_to_family(tao, zaza):
    base = tao.get('/api/me').json()
    assert tao.put('/api/settings', json={'hello': ['coucou', 'salut', 'bonne nuit']}).status_code == 200
    s = tao.get('/api/settings').json()
    assert s['hello_family'] == base['hello']  # famille.toml's lines stay known, as examples
    assert s['hello'] == ['coucou', 'salut', 'bonne nuit'] and s['hello_custom'] == ['coucou', 'salut', 'bonne nuit']
    me = tao.get('/api/me').json()
    assert me['hello'] == ['coucou', 'salut', 'bonne nuit'] and me['hello_sub'] == []
    assert zaza.get('/api/me').json()['hello'] != me['hello']  # private to each person
    assert tao.put('/api/settings', json={'hello': ['  bienvenue  ']}).json()['hello'] == ['bienvenue']
    assert tao.put('/api/settings', json={'hello': ['', ' ', '']}).json()['hello_custom'] == []
    assert tao.get('/api/me').json()['hello'] == base['hello']


@pytest.mark.parametrize('lines', [['a', 'b'], ['x' * 61], ['ligne\u0007'], ['a', 'b', 'c', 'd']])
def test_hello_invalid(tao, lines):
    assert tao.put('/api/settings', json={'hello': lines}).status_code == 400


def test_hello_must_be_strings(tao):
    assert tao.put('/api/settings', json={'hello': [1]}).status_code == 422


def test_host_and_image_checks():
    assert valid_host('quechoisir.org') and valid_host('news.next.ink')
    for bad in ('go', 'localhost', 'box.lan', 'a..b', '192.168.1.42', 'x_y.com', '../etc', 'printer.local'):
        assert not valid_host(bad), bad
    assert kind_of(PNG) == 'image/png' and kind_of(b'\x00\x00\x01\x00rest') == 'image/x-icon'
    assert kind_of(b'<svg xmlns="http://www.w3.org/2000/svg"/>') is None and kind_of(b'<html>') is None


class FakeReader:
    def __init__(self, body):
        self.body, self.urls = body, []

    async def get(self, url, max_bytes, kinds, params=None, *, reject_oversize=False):
        self.urls.append(url)
        return Page(url=url, kind='image/x-icon', body=self.body, encoding=None) if self.body else None


def test_favicon_fetched_once_and_kept(app, tao):
    app.state.reader = reader = FakeReader(PNG)
    r = tao.get('/api/favicon/www.Example.org')
    assert r.status_code == 200 and r.headers['content-type'] == 'image/png' and r.content == PNG
    assert tao.get('/api/favicon/example.org').status_code == 200
    assert reader.urls == ['https://example.org/favicon.ico']


def test_favicon_missing_remembered_and_refused(app, tao):
    app.state.reader = reader = FakeReader(b'<html>not an icon</html>')
    assert tao.get('/api/favicon/sans-icone.org').status_code == 404
    assert tao.get('/api/favicon/sans-icone.org').status_code == 404
    assert reader.urls == ['https://sans-icone.org/favicon.ico']
    assert tao.get('/api/favicon/go').status_code == 404
    assert tao.get('/api/favicon/box.lan').status_code == 404
    assert len(reader.urls) == 1


def test_favicon_needs_sign_in(app):
    from fastapi.testclient import TestClient
    assert TestClient(app).get('/api/favicon/example.org').status_code == 401


# ---------------------------------------------------------------- « voir ce qu'il cogite » (05/12)

def test_reasoning_shown_live_but_never_saved(app, aina):
    import json
    chat = aina.post('/api/chats', json={}).json()
    r = aina.post(f"/api/chats/{chat['id']}/messages", json={'content': 'x', 'options': {'reflexion': True}})
    events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith('data: ')]
    thoughts = [e['text'] for e in events if e['type'] == 'thinking']
    assert thoughts and thoughts[-1] == 'je réfléchis…'
    kinds = [e['type'] for e in events]
    assert kinds.index('thinking') < kinds.index('delta')  # the reasoning comes before the answer
    saved = aina.get(f"/api/chats/{chat['id']}").json()['messages'][-1]
    assert 'thinking' not in saved and 'réfléchis' not in saved['content']


def test_reasoning_bounded():
    from mia import chat
    assert chat.THOUGHT_CHARS == 4000 and chat.THOUGHT_EVERY < 1


def test_agent_project_shows_live_thought_of_running_job(app, tao):
    from mia.agent import public_project
    store, me = app.state.agent_store, tao.get('/api/me').json()['id']
    p = store.create(me, 'essai')
    job = store.start(me, p['id'], 'fais un site', 'qwen4-35b-a3b', 'medium')
    view = public_project(store, me, p['id'], {job['id']: 'je pèse deux options'})
    assert view['jobs'][-1]['thought'] == 'je pèse deux options'
    assert 'thought' not in public_project(store, me, p['id'])['jobs'][-1]


# ---------------------------------------------------------------- recherche approfondie (05/12)

def test_deep_search_reads_pages_further_and_allows_more_searches(app, aina):
    import json
    from mia import tools as toolbox
    seen = []

    class Searcher:
        async def search(self, query, language='fr', chars=None):
            seen.append(chars)
            from mia.web import Source
            return [Source('Page', 'https://exemple.org/page', 'texte')]
    app.state.searcher = Searcher()
    chat = aina.post('/api/chats', json={}).json()
    r = aina.post(f"/api/chats/{chat['id']}/messages", json={'content': 'le sujet', 'options': {'profonde': True}})
    events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith('data: ')]
    assert any(e.get('code') == 'searching' for e in events)
    assert seen == [toolbox.web_search.DEEP_CHARS]
    search = toolbox.REGISTRY[toolbox.web_search.NAME]
    assert toolbox.offered([search], {search.name: 3}, 4, 'auto')[0] == []  # normal: 3 searches at most
    assert toolbox.offered([search], {search.name: 3}, 4, 'auto', deep=True)[0] == [search]
    assert toolbox.max_rounds(True) > toolbox.max_rounds(False)


def test_deep_search_needs_internet(app, aina):
    from mia.settings import apply, Patch
    store = app.state.store
    me = aina.get('/api/me').json()['id']
    person = app.state.family.for_user(store.user_by_id(me))
    if 'web' not in person.features:
        chat = aina.post('/api/chats', json={}).json()
        assert aina.post(f"/api/chats/{chat['id']}/messages", json={'content': 'x', 'options': {'profonde': True}}).status_code == 403
        return
    aina.put('/api/settings', json={'features': {'web': False}})
    chat = aina.post('/api/chats', json={}).json()
    assert aina.post(f"/api/chats/{chat['id']}/messages", json={'content': 'x', 'options': {'profonde': True}}).status_code == 403


# ---------------------------------------------------------------- conversation éphémère (05/12)

def test_ephemeral_chat_never_listed_and_gone_with_its_files(app, aina):
    store = app.state.store
    me = aina.get('/api/me').json()['id']
    normal = aina.post('/api/chats', json={}).json()
    chat = aina.post('/api/chats', json={'ephemeral': True}).json()
    assert chat['ephemeral'] is True and normal['ephemeral'] is False
    r = aina.post(f"/api/chats/{chat['id']}/messages", json={'content': 'un secret'})
    assert r.status_code == 200
    assert aina.get(f"/api/chats/{chat['id']}").json()['ephemeral'] is True
    assert [c['id'] for c in aina.get('/api/chats').json()] == [normal['id']]  # never in the list
    # a file only this chat used goes with it
    store.add_message(chat['id'], id='mf', parent_id=None, role='user', content='photo',
                      files=[{'id': 'f-eph', 'name': 'p.jpg', 'kind': 'photo', 'mime': 'image/jpeg'}])
    with store.connect() as c:
        c.execute("insert into files (id, user_id, name, kind, mime, size, created_at) values ('f-eph', ?, 'p.jpg', 'photo', 'image/jpeg', 1, 0)", (me,))
    assert aina.delete(f"/api/chats/{chat['id']}").status_code == 200
    assert aina.get(f"/api/chats/{chat['id']}").status_code == 404
    with store.connect() as c:
        assert c.execute("select 1 from files where id = 'f-eph'").fetchone() is None
    assert aina.get(f"/api/chats/{normal['id']}").status_code == 200


def test_ephemeral_left_behind_is_cleaned(app, aina):
    store = app.state.store
    chat = aina.post('/api/chats', json={'ephemeral': True}).json()
    kept = aina.post('/api/chats', json={}).json()
    assert store.delete_stale_ephemeral(idle_seconds=3600) == 0  # still fresh
    with store.connect() as c:
        c.execute("update chats set updated_at = 0")
    assert store.delete_stale_ephemeral(idle_seconds=3600) == 1
    assert aina.get(f"/api/chats/{chat['id']}").status_code == 404
    assert aina.get(f"/api/chats/{kept['id']}").status_code == 200  # normal chats are never touched


def test_ephemeral_private(app, aina, zaza):
    chat = aina.post('/api/chats', json={'ephemeral': True}).json()
    assert zaza.delete(f"/api/chats/{chat['id']}").status_code == 404
    assert aina.get(f"/api/chats/{chat['id']}").status_code == 200
