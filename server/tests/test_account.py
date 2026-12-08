"""Lot 12: HTTP authorization and persistence with fake accounts only."""
import bcrypt
import pytest
from fastapi.testclient import TestClient
from conftest import PEOPLE, signed_in
from mia.auth import COOKIE
from mia.family import Family

NEW = {"login": "  Camille  ", "display_name": "Camille", "locale": "fr", "password": "initial-test-123", "confirmation": "initial-test-123"}
CHANGE = {"current_password": PEOPLE["tao"][4], "password": "nouveau-test-123", "confirmation": "nouveau-test-123"}

@pytest.mark.parametrize("method,path,body", [
    ("get", "/api/admin/accounts", None), ("post", "/api/admin/accounts", NEW),
    ("put", "/api/admin/accounts/u-tao/active", {"active": False}),
    ("put", "/api/admin/accounts/u-tao/active", {"active": True})])
def test_admin_only(zaza, aina, app, method, path, body):
    for client, status in [(zaza, 403), (aina, 403), (TestClient(app, headers={"X-Mia": "1"}), 401)]:
        assert client.request(method, path, **({} if body is None else {"json": body})).status_code == status


def test_create_duplicate_defaults_and_forced_change(tao, app):
    assert tao.post("/api/admin/accounts", json=NEW).status_code == 201
    assert tao.post("/api/admin/accounts", json=NEW | {"login": "cAMILLE"}).status_code == 409
    row = app.state.store.user_by_email("camille@example.org")
    assert row["name"] == "Camille" and row["must_change_password"] == 1
    assert bcrypt.checkpw(NEW["password"].encode(), row["password_hash"].encode())
    new = TestClient(app, headers={"X-Mia": "1"})
    result = new.post("/api/login", json={"login": " CAMILLE ", "password": NEW["password"]})
    assert result.status_code == 200 and result.json()["must_change_password"]
    assert NEW["password"] not in result.text and "password_hash" not in result.text
    for method, path, body in [("get", "/api/chats", None), ("get", "/api/settings", None),
        ("get", "/api/admin/accounts", None), ("put", "/api/account/name", {"display_name": "Autre"}), ("post", "/api/chats", {})]:
        assert new.request(method, path, **({} if body is None else {"json": body})).status_code == 403
    assert new.get("/api/me").status_code == 200
    changed = new.post("/api/account/password", json=CHANGE | {"current_password": NEW["password"]})
    assert changed.status_code == 200 and not changed.json()["must_change_password"]
    settings = new.get("/api/settings").json()
    assert set(settings["features"]) == set(app.state.family._defaults["features"])
    assert "mail" not in settings and "devis" not in settings["features"]
    assert new.post("/api/chats", json={}).status_code == 200


def test_new_account_never_inherits_named_config(tao, app):
    app.state.family = Family({"defaults": {"features": ["web"], "models": []}, "people": {
        "camille@example.org": {"color": "red", "on_color": "white", "features": ["mail", "devis"]}}})
    assert tao.post("/api/admin/accounts", json=NEW | {"must_change_password": False}).status_code == 201
    row = app.state.store.user_by_email("camille@example.org")
    assert app.state.family.for_user(row).features == ("web",)


def test_password_wrong_current_keeps_sessions_then_revokes_others(tao, app):
    other = signed_in(app, "tao")
    cookie = tao.cookies.get(COOKIE)
    assert tao.post("/api/account/password", json=CHANGE | {"current_password": "faux"}).status_code == 400
    assert other.get("/api/me").status_code == 200
    result = tao.post("/api/account/password", json=CHANGE)
    assert result.status_code == 200 and CHANGE["password"] not in result.text
    assert tao.cookies.get(COOKIE) == cookie and tao.get("/api/me").status_code == 200
    assert other.get("/api/me").status_code == 401
    row = app.state.store.user_by_email("tao@example.org")
    assert bcrypt.checkpw(CHANGE["password"].encode(), row["password_hash"].encode())
    client = TestClient(app, headers={"X-Mia": "1"})
    assert client.post("/api/login", json={"login": "tao", "password": PEOPLE["tao"][4]}).status_code == 401
    assert client.post("/api/login", json={"login": "tao", "password": CHANGE["password"]}).status_code == 200


def test_password_attempts_are_limited(tao):
    results = [tao.post("/api/account/password", json=CHANGE | {"current_password": "faux"}).status_code for _ in range(10)]
    assert 400 in results and 429 in results

@pytest.mark.parametrize("patch", [{"password": "", "confirmation": ""}, {"confirmation": "different"},
    {"password": "あ" * 25, "confirmation": "あ" * 25},
    {"password": PEOPLE["tao"][4], "confirmation": PEOPLE["tao"][4]},
    {"current_password": {"secret": "SECRET-NEVER-RETURN"}}])
def test_bad_password_inputs_never_echo(tao, patch):
    result = tao.post("/api/account/password", json=CHANGE | patch)
    assert result.status_code == 422
    assert "SECRET-NEVER-RETURN" not in result.text and CHANGE["password"] not in result.text

@pytest.mark.parametrize("name", ["", "   ", "x" * 41, "a\nb", "a\x00b", "a\u202eb", "\nTao", "Tao\t"])
def test_invalid_names(tao, name):
    assert tao.put("/api/account/name", json={"display_name": name}).status_code == 422


def test_display_name_and_hello_unchanged(aina, tao):
    before = aina.get("/api/me").json()
    assert before["display_name"] == "ミカ"
    assert aina.put("/api/account/name", json={"display_name": "愛菜"}).status_code == 200
    user = aina.get("/api/me").json()
    assert user["display_name"] == "愛菜" and user["name"] == "Aina" and user["email"] == before["email"]
    assert user["hello"] == before["hello"]
    listed = tao.get("/api/admin/accounts").json()
    assert next(a for a in listed if a["id"] == "u-aina")["display_name"] == "愛菜"
    assert tao.put("/api/account/name", json={"display_name": "François"}).json()["display_name"] == "François"


def test_disable_reactivate_self_and_admin_guard(tao, zaza, app):
    listed = tao.get("/api/admin/accounts").json()
    assert all(a["last_login"] for a in listed if a["id"] in ("u-tao", "u-zaza"))
    assert tao.put("/api/admin/accounts/u-zaza/active", json={"active": False}).status_code == 200
    assert zaza.get("/api/me").status_code == 401
    client = TestClient(app, headers={"X-Mia": "1"})
    assert client.post("/api/login", json={"login": "zaza", "password": PEOPLE["zaza"][4]}).status_code == 401
    assert tao.put("/api/admin/accounts/u-tao/active", json={"active": False}).status_code == 409
    assert tao.put("/api/admin/accounts/absent/active", json={"active": False}).status_code == 404
    assert tao.put("/api/admin/accounts/u-zaza/active", json={"active": True}).status_code == 200
    assert zaza.get("/api/me").status_code == 401
    assert app.state.store.user_by_email("zaza@example.org") is not None
    assert client.post("/api/login", json={"login": "zaza", "password": PEOPLE["zaza"][4]}).status_code == 200

@pytest.mark.parametrize("patch", [{"locale": "en"}, {"login": "person@mail.invalid"}, {"login": "\n"},
    {"display_name": "bad\x00name"}, {"password": "", "confirmation": ""}, {"confirmation": "different"}, {"role": "admin"}])
def test_invalid_create(tao, patch):
    assert tao.post("/api/admin/accounts", json=NEW | patch).status_code == 422


def test_password_change_detects_race(tao, app, monkeypatch):
    original = bcrypt.hashpw
    def competing_change(password, salt):
        hashed = original(password, salt)
        with app.state.store.connect() as c:
            c.execute("update users set password_hash = 'changed-concurrently' where id = 'u-tao'")
        return hashed
    monkeypatch.setattr(bcrypt, "hashpw", competing_change)
    assert tao.post("/api/account/password", json=CHANGE).status_code == 409
    assert app.state.store.user_by_email("tao@example.org")["password_hash"] == "changed-concurrently"

@pytest.mark.parametrize("method,path,body", [
    ("post", "/api/account/password", CHANGE), ("put", "/api/account/name", {"display_name": "Tao"}),
    ("post", "/api/admin/accounts", NEW), ("put", "/api/admin/accounts/u-zaza/active", {"active": False})])
def test_account_mutations_need_csrf_header(tao, app, method, path, body):
    bare = TestClient(app, cookies={COOKIE: tao.cookies.get(COOKIE)})
    assert bare.request(method, path, json=body).status_code == 403


def test_disable_preserves_conversations(tao, zaza):
    chat = zaza.post("/api/chats", json={}).json()["id"]
    assert tao.put("/api/admin/accounts/u-zaza/active", json={"active": False}).status_code == 200
    assert tao.put("/api/admin/accounts/u-zaza/active", json={"active": True}).status_code == 200
    assert zaza.post("/api/login", json={"login": "zaza", "password": PEOPLE["zaza"][4]}).status_code == 200
    assert zaza.get(f"/api/chats/{chat}").status_code == 200


def test_last_admin_survives_a_stale_authorized_request(tao, app):
    from mia.account import set_active, Active
    from fastapi import HTTPException
    from starlette.requests import Request
    with app.state.store.connect() as c:
        c.execute("update users set role = 'admin' where id = 'u-aina'")
        stale_actor = c.execute("select * from users where id = 'u-aina'").fetchone()
    assert tao.put("/api/admin/accounts/u-aina/active", json={"active": False}).status_code == 200
    # The other request had authenticated before the transaction above committed.
    with pytest.raises(HTTPException) as exc:
        set_active("u-tao", Active(active=False), Request({"type": "http", "app": app}), user=stale_actor)
    assert exc.value.status_code == 409
    assert app.state.store.user_by_email("tao@example.org")["active"] == 1


def test_stale_login_check_cannot_reopen_session_after_password_change(tao, app, monkeypatch):
    real = bcrypt.checkpw
    def changed_during_check(password, hashed):
        ok = real(password, hashed)
        with app.state.store.connect() as c:
            c.execute("update users set password_hash = 'changed-concurrently' where id = 'u-tao'")
        return ok
    monkeypatch.setattr(bcrypt, 'checkpw', changed_during_check)
    client = TestClient(app, headers={"X-Mia": "1"})
    assert client.post("/api/login", json={"login": "tao", "password": PEOPLE["tao"][4]}).status_code == 401
    assert not client.cookies.get(COOKIE)


def test_account_metadata_survives_import_and_restart(tao, app):
    from mia.db import Store
    tao.put('/api/account/name', json={'display_name': 'Nouveau nom'})
    row = app.state.store.user_by_email('tao@example.org')
    original_fields = {key: row[key] for key in ('id', 'email', 'name', 'role', 'password_hash', 'locale', 'created_at')}
    app.state.store.upsert_user(**original_fields)
    reopened = Store(app.state.store.path).user_by_email('tao@example.org')
    assert reopened['display_name'] == 'Nouveau nom'
    assert reopened['last_login'] and reopened['active'] == 1
    assert tao.get('/api/me').status_code == 200


def test_old_database_migration_preserves_accounts_and_session(tmp_path):
    import sqlite3
    from mia.db import Store
    path = tmp_path / 'old.db'
    with sqlite3.connect(path) as c:
        c.execute('create table users (id text primary key, email text unique, name text, role text, password_hash text, locale text, created_at integer)')
        c.execute("insert into users values ('old','old@example.org','Ancien','admin','hash','fr-FR',1)")
        c.execute('create table sessions (token_hash text primary key,user_id text,created_at integer,expires_at integer)')
        c.execute("insert into sessions values ('token','old',123,9999999999)")
    for _ in range(2):
        migrated = Store(path).session_user('token')
        assert migrated['name'] == 'Ancien' and migrated['active'] == 1
        assert not migrated['must_change_password'] and not migrated['managed_defaults']
        assert migrated['display_name'] is None and migrated['last_login'] == 123


@pytest.mark.parametrize('password', ['x', 'あ', 'é' * 36])
def test_nonempty_short_password_create_and_change(tao, app, password):
    assert tao.post('/api/admin/accounts', json=NEW | {'password': password, 'confirmation': password}).status_code == 201
    row = app.state.store.user_by_email('camille@example.org')
    assert bcrypt.checkpw(password.encode(), row['password_hash'].encode())
    assert tao.post('/api/account/password', json=CHANGE | {'password': password, 'confirmation': password}).status_code == 200
    row = app.state.store.user_by_email('tao@example.org')
    assert bcrypt.checkpw(password.encode(), row['password_hash'].encode())


@pytest.mark.parametrize('password,confirmation,success', [('x', 'x', True), ('', '', False), ('x', 'y', False), ('あ' * 25, 'あ' * 25, False)])
def test_passwd_cli_bounds_and_confirmation(app, monkeypatch, password, confirmation, success):
    from mia import passwd
    from types import SimpleNamespace
    row = app.state.store.user_by_email('tao@example.org')
    monkeypatch.setattr(passwd.sys, 'argv', ['passwd.py', 'tao'])
    monkeypatch.setattr(passwd, 'from_env', lambda: SimpleNamespace(db_path=app.state.store.path, login_domain='example.org'))
    answers = iter([password, confirmation])
    monkeypatch.setattr(passwd.getpass, 'getpass', lambda _: next(answers))
    if success:
        passwd.main()
        assert bcrypt.checkpw(password.encode(), app.state.store.user_by_email('tao@example.org')['password_hash'].encode())
    else:
        with pytest.raises(SystemExit):
            passwd.main()
        assert app.state.store.user_by_email('tao@example.org')['password_hash'] == row['password_hash']

