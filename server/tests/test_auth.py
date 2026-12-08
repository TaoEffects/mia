from pathlib import Path
from fastapi.testclient import TestClient

from mia.auth import COOKIE


def test_first_name_signs_in(app):
    c = TestClient(app, headers={"X-Mia": "1"})
    r = c.post("/api/login", json={"login": "  Zaza ", "password": "mdp-de-test-zaza"})
    assert r.status_code == 200
    assert r.json() == {"id": "u-zaza", "name": "Zaza", "email": "zaza@example.org", "role": "user", "locale": "fr-FR",
                        "color": "#C8A97E", "fill": "#C8A97E", "on_color": "#3B2E1E", "display_name": "Zaza", "hello": [], "hello_sub": [], "text_size": "grand", "theme": "auto", "nickname": "",
                        "avatar": "", "copy_buttons": False, "reduced_motion": False, "must_change_password": False}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    assert c.get("/api/me").json()["id"] == "u-zaza"


def test_wrong_password_and_unknown_name(app):
    c = TestClient(app, headers={"X-Mia": "1"})
    assert c.post("/api/login", json={"login": "zaza", "password": "non"}).status_code == 401
    assert c.post("/api/login", json={"login": "personne", "password": "non"}).status_code == 401
    assert c.get("/api/me").status_code == 401


def test_cookie_value_is_not_stored(app, zaza):
    token = zaza.cookies[COOKIE]
    with app.state.store.connect() as db:
        stored = [r[0] for r in db.execute("select token_hash from sessions")]
    assert stored and token not in stored


def test_logout_ends_the_session(app, zaza):
    token = zaza.cookies[COOKIE]
    assert zaza.post("/api/logout").status_code == 200
    replay = TestClient(app, headers={"X-Mia": "1"}, cookies={COOKIE: token})
    assert replay.get("/api/me").status_code == 401


def test_changes_need_the_x_mia_header(app, zaza):
    bare = TestClient(app, cookies={COOKIE: zaza.cookies[COOKIE]})
    assert bare.post("/api/chats", json={}).status_code == 403
    assert bare.post("/api/login", json={"login": "zaza", "password": "mdp-de-test-zaza"}).status_code == 403
    assert bare.get("/api/me").status_code == 200  # reading is fine


def test_secure_cookie_behind_https(tmp_path):
    import bcrypt

    from mia.config import Settings
    from mia.main import create_app
    app = create_app(Settings(family_path=Path(__file__).with_name("famille.test.toml"), login_domain="example.org", db_path=tmp_path / "m.db", secure_cookies=True))
    app.state.store.upsert_user(id="t", email="t@example.org", name="T", role="user",
                                password_hash=bcrypt.hashpw(b"x", bcrypt.gensalt(4)).decode())
    r = TestClient(app, headers={"X-Mia": "1"}).post("/api/login", json={"login": "t", "password": "x"})
    assert "secure" in r.headers["set-cookie"].lower()


# ---------------------------------------------------------------- lot 1 review (R5): bcrypt reads 72 bytes at most

def _account(app, password: str):
    import bcrypt
    app.state.store.upsert_user(id="long", email="long@example.org", name="L", role="user",
                                password_hash=bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode())


def test_72_byte_password_works(app):
    _account(app, "a" * 72)
    c = TestClient(app, headers={"X-Mia": "1"})
    assert c.post("/api/login", json={"login": "long", "password": "a" * 72}).status_code == 200


def test_longer_passwords_are_refused_cleanly(app):
    _account(app, "a" * 72)
    c = TestClient(app, headers={"X-Mia": "1"})
    for password in ("a" * 73, "a" * 72 + "é", "é" * 37):  # ASCII and multibyte, over 72 bytes
        assert c.post("/api/login", json={"login": "long", "password": password}).status_code == 401
        assert c.post("/api/login", json={"login": "personne", "password": password}).status_code == 401
