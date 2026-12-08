"""Synthetic Open WebUI copies, no family data or network."""
import json
import sqlite3

import pytest

from mia.db import Store
from mia.import_openwebui import MAX_CHAT_BYTES, import_chats, main
from mia.limits import MESSAGE_MAX_CHARS


@pytest.fixture
def migration(tmp_path):
    source = tmp_path / "copie ?#.db"
    with sqlite3.connect(source) as db:
        db.execute("create table chat (id text, user_id text, title text, created_at integer, "
                   "updated_at integer, chat text, archived integer, deleted integer)")
    store = Store(tmp_path / "mia.db")
    for uid, email in [("tao", "tao@example.org"), ("aina", "aina@example.org")]:
        store.upsert_user(id=uid, email=email, name=uid, role="user", password_hash="$2fake")

    def add(cid="c", data=None, user="tao", archived=0, deleted=0):
        if data is None:
            data = {"messages": [{"role": "user", "content": "Bonjour"},
                                 {"role": "assistant", "content": "こんにちは", "model": "ancien-mao"}]}
        with sqlite3.connect(source) as db:
            db.execute("insert into chat values (?, ?, ?, ?, ?, ?, ?, ?)",
                       (cid, user, "Titre 日本語", 1700000000, 1700100000,
                        json.dumps(data, ensure_ascii=False), archived, deleted))
    return source, store, add


def test_displayed_branch_regenerations_and_dates(migration):
    source, store, add = migration
    add(data={"history": {"currentId": "a2", "messages": {
        "q": {"role": "user", "content": "Question", "parentId": None,
              "childrenIds": ["a1", "a2"], "timestamp": 1700000001},
        "a1": {"role": "assistant", "content": "Ancienne réponse", "parentId": "q"},
        "a2": {"role": "assistant", "content": "Réponse régénérée", "model": "assistant-tao",
               "parentId": "q", "timestamp": 1700000002500, "childrenIds": ["q2"]},
        "q2": {"role": "user", "content": "Branche non affichée", "parentId": "a2"},
    }}, "messages": [{"role": "user", "content": "Liste périmée"}]})
    assert import_chats(str(source), store.path)["tao@example.org"] == [1, 2]
    chat = store.chat_of("tao", "c")
    assert (chat["created_at"], chat["updated_at"], chat["title"]) == (1700000000, 1700100000, "Titre 日本語")
    messages = store.messages_of("c")
    assert [(m["content"], m["created_at"]) for m in messages] == [
        ("Question", 1700000001), ("Réponse régénérée", 1700000002)]
    assert messages[1]["model"] == "assistant-tao"
    assert messages[0]["parent_id"] is None
    assert messages[1]["parent_id"] == messages[0]["id"]
    assert chat["current_id"] == messages[1]["id"]
    assert store.chat_of("aina", "c") is None


def test_list_fallback_filters_roles_and_preserves_text(migration):
    source, store, add = migration
    add(data={"messages": [{"role": "system", "content": "Ancienne consigne"},
                            {"role": "user", "content": "  Japonais 日本語\n"},
                            {"role": "tool", "content": "outil"},
                            {"role": "assistant", "content": "texte"}]})
    import_chats(str(source), store.path)
    messages = store.messages_of("c")
    assert [m["content"] for m in messages] == ["  Japonais 日本語\n", "texte"]
    assert [m["created_at"] for m in messages] == [1700000000, 1700000000]
    assert messages[1]["parent_id"] == messages[0]["id"]


def test_attachments_and_html_are_data(migration):
    source, store, add = migration
    payload = '<script>alert(1)</script><a href="javascript:alert(2)">clic</a>'
    add(data={"messages": [
        {"role": "user", "content": [{"type": "text", "text": payload},
                                      {"type": "image_url", "image_url": {"url": "data:image/png;base64,SECRET"}}],
         "files": [{"name": "facture.pdf", "url": "/api/v1/files/secret"}]},
        {"role": "assistant", "content": '![dessin](data:image/png;base64,SECRET) <img src="https://exemple/image">'}]})
    import_chats(str(source), store.path)
    messages = store.messages_of("c")
    assert payload in messages[0]["content"]
    assert "(pièce jointe de l'ancienne interface non reprise : facture.pdf)" in messages[0]["content"]
    assert "(pièce jointe de l'ancienne interface non reprise : dessin)" in messages[1]["content"]
    assert not any("SECRET" in m["content"] or "/api/v1/files" in m["content"] or "<img" in m["content"] for m in messages)
    with store.connect() as db:
        assert db.execute("select count(*) from files").fetchone()[0] == 0


def test_unknown_archived_deleted_and_existing_are_skipped(migration, capsys):
    source, store, add = migration
    add("ok")
    add("unknown", user="absent")
    add("archive", archived=1)
    add("deleted", deleted=1)
    add("json-deleted", data={"deleted": True})
    assert import_chats(str(source), store.path) == {"tao@example.org": [1, 2], "aina@example.org": [0, 0]}
    original = store.messages_of("ok")
    assert import_chats(str(source), store.path)["tao@example.org"] == [0, 0]
    assert store.messages_of("ok") == original
    err = capsys.readouterr().err
    assert "utilisateur absent de Mia : absent" in err
    assert "archivée ou supprimée" in err and "déjà présent" in err


def test_message_ids_shared_between_chats_do_not_collide(migration):
    source, store, add = migration
    data = {"messages": [{"id": "reused", "role": "user", "content": "q"}]}
    add("one", data=data)
    add("two", data=data, user="aina")
    assert import_chats(str(source), store.path) == {"tao@example.org": [1, 1], "aina@example.org": [1, 1]}
    assert store.messages_of("one")[0]["id"] != store.messages_of("two")[0]["id"]


def test_dry_run_cli_does_not_change_any_file(migration, monkeypatch, capsys):
    source, store, add = migration
    add()
    add("aina", user="aina")
    before = {p: (p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns)
              for p in source.parent.iterdir() if p.is_file()}
    monkeypatch.setenv("MIA_DB", str(store.path))
    main([str(source), "--chats", "--dry-run"])
    after = {p: (p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns)
             for p in source.parent.iterdir() if p.is_file()}
    assert before == after
    out = capsys.readouterr().out
    assert "tao@example.org : 1 conversations, 2 messages à importer (dry-run)" in out
    assert "aina@example.org : 1 conversations, 2 messages" in out
    assert not store.chats_of("tao")


def test_truncation_stays_within_api_limit_and_is_reported(migration, capsys):
    source, store, add = migration
    add(data={"messages": [{"role": "assistant", "content": "あ" * (MESSAGE_MAX_CHARS + 1)}]})
    import_chats(str(source), store.path)
    text = store.messages_of("c")[0]["content"]
    assert len(text) == MESSAGE_MAX_CHARS
    assert text.endswith("(message tronqué à l’import de l’ancienne interface)")
    assert "tronqué : c, message 1" in capsys.readouterr().err


@pytest.mark.parametrize("history", [
    {"currentId": "missing", "messages": {"q": {"role": "user"}}},
    {"currentId": "q", "messages": {"q": {"role": "user", "parentId": "q"}}},
    {"currentId": "q", "messages": {"q": {"role": "user", "parentId": "missing"}}},
])
def test_broken_history_is_reported_not_silently_replaced(migration, history, capsys):
    source, store, add = migration
    add(data={"history": history, "messages": [{"role": "user", "content": "wrong branch"}]})
    add("valid")
    assert import_chats(str(source), store.path)["tao@example.org"] == [1, 2]
    assert store.chat_of("tao", "c") is None
    assert "ignoré : c" in capsys.readouterr().err


def test_conversation_transaction_rolls_back_all_messages(migration, capsys):
    source, store, add = migration
    add()
    add("valid", user="aina")
    with store.connect() as db:
        db.executescript("""create trigger refuse_second before insert on messages
            when new.chat_id = 'c' and new.role = 'assistant'
            begin select raise(ABORT, 'synthetic failure'); end;""")
    assert import_chats(str(source), store.path) == {"tao@example.org": [0, 0], "aina@example.org": [1, 2]}
    assert store.chat_of("tao", "c") is None and store.messages_of("c") == []
    assert "synthetic failure" in capsys.readouterr().err


def test_large_or_invalid_json_is_reported_then_next_chat_imported(migration, capsys):
    source, store, add = migration
    add("large")
    add("broken")
    add("valid")
    with sqlite3.connect(source) as db:
        db.execute("update chat set chat = ? where id = 'large'", ('"' + 'x' * MAX_CHAT_BYTES + '"',))
        db.execute("update chat set chat = '{' where id = 'broken'")
    assert import_chats(str(source), store.path)["tao@example.org"] == [1, 2]
    assert "JSON trop volumineux" in capsys.readouterr().err


def test_live_source_aliases_and_same_destination_refused(migration, monkeypatch):
    source, store, add = migration
    monkeypatch.setattr("mia.import_openwebui.LIVE_DB", str(source))
    alias = source.parent / "alias.db"
    alias.symlink_to(source)
    hardlink = source.parent / "hardlink.db"
    hardlink.hardlink_to(source)
    for path in (source, alias, hardlink):
        with pytest.raises(SystemExit, match="copy"):
            import_chats(str(path), store.path, dry_run=True)
    monkeypatch.setattr("mia.import_openwebui.LIVE_DB", "/not-the-live-file")
    with pytest.raises(SystemExit, match="différentes"):
        import_chats(str(source), source)


def test_minimal_schema_without_optional_flags(migration):
    source, store, add = migration
    add()
    with sqlite3.connect(source) as db:
        db.execute("alter table chat drop column archived")
        db.execute("alter table chat drop column deleted")
    assert import_chats(str(source), store.path)["tao@example.org"] == [1, 2]


def test_dry_run_reads_committed_wal_without_touching_sidecars(migration):
    source, store, add = migration
    add()
    # Keep both writers open, so the new user and chat exist in WAL, not the main file.
    with sqlite3.connect(source) as src, sqlite3.connect(store.path) as dst:
        src.execute("pragma journal_mode=wal")
        src.execute("insert into chat select 'wal-chat', user_id, title, created_at, updated_at, chat, archived, deleted from chat")
        src.commit()
        dst.execute("insert into users (id,email,name,role,password_hash,locale,created_at) values ('wal-user', 'wal@example.org', 'Wal', 'user', '$2fake', 'fr-FR', 1)")
        dst.commit()
        before = {p: (p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns)
                  for p in source.parent.iterdir() if p.is_file()}
        assert import_chats(str(source), store.path, dry_run=True) == {
            "tao@example.org": [2, 4], "aina@example.org": [0, 0], "wal@example.org": [0, 0]}
        after = {p: (p.read_bytes(), p.stat().st_mode, p.stat().st_mtime_ns)
                 for p in source.parent.iterdir() if p.is_file()}
        assert before == after


def test_existing_chat_of_another_owner_is_never_overwritten(migration):
    source, store, add = migration
    add()
    with store.connect() as db:
        db.execute("insert into chats (id, user_id, title, current_id, created_at, updated_at) values ('c', 'aina', 'conversation Mia', null, 1, 2)")
    assert import_chats(str(source), store.path)["tao@example.org"] == [0, 0]
    assert store.chat_of("aina", "c")["title"] == "conversation Mia"
    assert store.messages_of("c") == []


def test_missing_target_in_dry_run_is_not_created(migration):
    source, store, add = migration
    missing = source.parent / 'missing.db'
    with pytest.raises(sqlite3.OperationalError):
        import_chats(str(source), missing, dry_run=True)
    assert not missing.exists()


def test_photo_only_null_content_and_empty_history_fallback(migration):
    source, store, add = migration
    add(data={"history": {"messages": {}, "currentId": None}, "messages": [
        {"role": "user", "content": None, "files": [{"file": {"name": "photo.jpg"}}]}]})
    assert import_chats(str(source), store.path)["tao@example.org"] == [1, 1]
    assert "non reprise : photo.jpg)" in store.messages_of("c")[0]["content"]


def test_conversations_keep_original_recency_order(migration):
    source, store, add = migration
    add("older")
    add("newer")
    with sqlite3.connect(source) as db:
        db.execute("update chat set updated_at = 1700200000 where id = 'newer'")
    import_chats(str(source), store.path)
    assert [(c["id"], c["updated_at"]) for c in store.chats_of("tao")] == [
        ("newer", 1700200000), ("older", 1700100000)]


def test_empty_conversation_is_preserved(migration):
    source, store, add = migration
    add(data={"messages": []})
    assert import_chats(str(source), store.path)["tao@example.org"] == [1, 0]
    chat = store.chat_of("tao", "c")
    assert chat["title"] == "Titre 日本語" and chat["current_id"] is None
    assert store.messages_of("c") == []
