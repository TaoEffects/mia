from pathlib import Path
import sqlite3

import bcrypt
import pytest
from fastapi.testclient import TestClient

from mia.config import Settings
from mia.import_openwebui import import_users
from mia.main import create_app


def fake_openwebui(path):
    """The two Open WebUI tables the import reads, with their real column names (0.12.5)."""
    db = sqlite3.connect(path)
    db.execute("create table user (id text, name text, email text, role text, created_at integer)")
    db.execute("create table auth (id text, email text, password text, active integer)")
    people = [("u1", "Tao", "tao@example.org", "admin", "a"), ("u2", "Aina", "Aina@example.org", "user", "b"),
              ("u3", "Nouveau", "n@example.org", "pending", "c")]
    for id, name, email, role, pw in people:
        db.execute("insert into user values (?, ?, ?, ?, 1700000000)", (id, name, email, role))
        db.execute("insert into auth values (?, ?, ?, 1)", (id, email, bcrypt.hashpw(pw.encode(), bcrypt.gensalt(4)).decode()))
    db.commit()
    db.close()


def test_accounts_keep_their_ids_and_passwords(tmp_path):
    fake_openwebui(tmp_path / "copie.db")
    app = create_app(Settings(family_path=Path(__file__).with_name("famille.test.toml"), login_domain="example.org", db_path=tmp_path / "mia.db"))
    store = app.state.store
    assert import_users(str(tmp_path / "copie.db"), store, {"aina@example.org": "ja-JP"}) == 2
    assert import_users(str(tmp_path / "copie.db"), store, {"aina@example.org": "ja-JP"}) == 2  # rerun
    with store.connect() as db:
        rows = db.execute("select id, email, role, locale from users order by id").fetchall()
    assert [tuple(r) for r in rows] == [("u1", "tao@example.org", "admin", "fr-FR"), ("u2", "aina@example.org", "user", "ja-JP")]
    r = TestClient(app, headers={"X-Mia": "1"}).post("/api/login", json={"login": "aina", "password": "b"})
    assert r.status_code == 200 and r.json()["locale"] == "ja-JP"


def test_refuses_the_live_database(tmp_path):
    app = create_app(Settings(family_path=Path(__file__).with_name("famille.test.toml"), login_domain="example.org", db_path=tmp_path / "mia.db"))
    with pytest.raises(SystemExit):
        import_users("/srv/llm/open-webui/webui.db", app.state.store, {})
