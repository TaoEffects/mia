"""SQLite storage. One short connection per operation: cheap with SQLite, and safe from both the
request threads and the streaming tasks."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

UPLOAD_COUNT = 500
UPLOAD_BYTES = 256 * 1024 * 1024
FREE_RESERVE = 512 * 1024 * 1024

SCHEMA = """
create table if not exists users (
    id            text primary key,            -- same id as in Open WebUI (files and papers refer to it)
    email         text not null unique,
    name          text not null,
    role          text not null check (role in ('admin', 'user')),
    password_hash text not null,               -- bcrypt
    locale        text not null default 'fr-FR',
    created_at    integer not null
);
create table if not exists sessions (
    token_hash text primary key,               -- sha256 of the cookie value; the value itself is never stored
    user_id    text not null references users(id) on delete cascade,
    created_at integer not null,
    expires_at integer not null
);
create table if not exists chats (
    id         text primary key,
    user_id    text not null references users(id) on delete cascade,
    title      text not null,
    current_id text,                           -- last message of the branch on screen
    created_at integer not null,
    updated_at integer not null
);
create index if not exists chats_by_user on chats(user_id, updated_at desc);
-- Messages form a tree (parent_id): a regenerated answer is a sibling, so old branches are kept.
create table if not exists messages (
    id         text primary key,
    chat_id    text not null references chats(id) on delete cascade,
    parent_id  text references messages(id) on delete cascade,
    role       text not null check (role in ('user', 'assistant')),
    content    text not null,
    model      text,
    status     text not null default 'done' check (status in ('done', 'partial', 'error')),
    created_at integer not null,
    meta       text                            -- JSON: {"sources": [{title, url}]} of an answer that searched
);
create index if not exists messages_by_chat on messages(chat_id, created_at);
create table if not exists files (
    id         text primary key,
    user_id    text not null references users(id) on delete cascade,
    name       text not null,                  -- a label only, never a path
    kind       text not null check (kind in ('photo', 'document')),
    mime       text not null,
    size       integer not null,
    created_at integer not null,
    drawn      integer not null default 0,    -- 1: drawn by Mia (FLUX), shown in « Mes images »
    web        integer not null default 0     -- 1: downloaded listing photo, never in « Mes images »
);
create table if not exists upload_reservations (
 id text primary key, user_id text not null, created_at integer not null
);
create table if not exists paper_jobs (
 id text primary key, batch_id text not null, user_id text not null references users(id),
 source_id text not null, name text not null,
 state text not null check(state in ('pending','running','done','error')),
 error text not null default '', file_id text, created_at integer not null
);
create index if not exists paper_jobs_by_user on paper_jobs(user_id, created_at);
create unique index if not exists paper_jobs_active_source on paper_jobs(source_id)
 where state in ('pending','running');
create table if not exists mail_drafts (
 id text primary key, user_id text not null references users(id),
 chat_id text not null references chats(id) on delete cascade,
 answer_id text not null references messages(id) on delete cascade,
 created_at integer not null, state text not null, data text not null
);
create index if not exists drafts_by_answer on mail_drafts(answer_id);
create table if not exists mail_reads (
 chat_id text primary key references chats(id) on delete cascade
);
create table if not exists settings (
    user_id text primary key references users(id) on delete cascade,
    data    text not null                      -- JSON, see settings.py
);
create table if not exists memories (
    id          text primary key,
    user_id     text not null references users(id) on delete cascade,
    category    text not null default 'preference',
    content     text not null,
    keywords    text not null default '',
    source      text not null default 'explicit',
    source_chat text,
    confidence  real not null default 1.0,
    created_at  integer not null,
    updated_at  integer not null,
    last_used   integer not null default 0
);
create index if not exists memories_by_user on memories(user_id, updated_at desc);
create table if not exists chat_memory_snapshots (
    chat_id     text primary key references chats(id) on delete cascade,
    user_id     text not null references users(id) on delete cascade,
    prompt_text text not null,
    memory_ids  text not null default '[]',
    created_at  integer not null
);
"""


def now() -> int:
    return int(time.time())


def new_id() -> str:
    return str(uuid.uuid4())


class Store:
    def __init__(self, path: Path):
        import os
        os.umask(0o077)
        self.path = Path(path)
        from .security import private_tree
        private_tree(self.path.parent)
        with self.connect() as c:
            c.execute("pragma journal_mode = wal")
            c.executescript(SCHEMA)
            c.execute("begin immediate")
            user_columns = {r[1] for r in c.execute("pragma table_info(users)")}
            for column, definition in (("managed_defaults", "integer not null default 0"), ("display_name", "text"), ("active", "integer not null default 1"),
                                       ("must_change_password", "integer not null default 0"), ("last_login", "integer")):
                if column not in user_columns:
                    c.execute(f"alter table users add column {column} {definition}")
            if "last_login" not in user_columns:
                c.execute("update users set last_login = (select max(created_at) from sessions where user_id = users.id)")
            columns = {r[1] for r in c.execute("pragma table_info(files)")}
            for column in ("uploaded", "attached", "stored_size"):
                if column not in columns:
                    c.execute(f"alter table files add column {column} integer not null default 0")
            # Existing files keep their provenance (unknown means protected), but count their real disk use.
            from .files import path_of
            for row in list(c.execute("select * from files where stored_size = 0")):
                target = path_of(self, row)
                stored = max(row["size"], sum(p.stat().st_size for p in (target, target.with_suffix(".txt"), target.with_suffix(".cut")) if p.exists()))
                c.execute("update files set stored_size = ? where id = ?", (stored, row["id"]))
            if "meta" not in {r[1] for r in c.execute("pragma table_info(messages)")}:  # databases from lots 1-3
                c.execute("alter table messages add column meta text")
            if "web" not in {r[1] for r in c.execute("pragma table_info(files)")}:
                c.execute("alter table files add column web integer not null default 0")
            if "drawn" not in {r[1] for r in c.execute("pragma table_info(files)")}:  # databases from lot 5a
                c.execute("alter table files add column drawn integer not null default 0")
            if "ephemeral" not in {r[1] for r in c.execute("pragma table_info(chats)")}:  # 05/12
                c.execute("alter table chats add column ephemeral integer not null default 0")

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=10)
        self.path.chmod(0o600)
        for suffix in ("-wal", "-shm"):
            side = Path(str(self.path) + suffix)
            try:
                side.chmod(0o600)
            except FileNotFoundError:  # SQLite removes WAL/SHM when another connection closes
                pass
        c.row_factory = sqlite3.Row
        c.execute("pragma foreign_keys = on")
        try:
            with c:  # commits, or rolls back on error
                yield c
        finally:
            c.close()

    # ---------------------------------------------------------------- users and sessions
    def user_by_email(self, email: str):
        with self.connect() as c:
            return c.execute("select * from users where email = ?", (email,)).fetchone()

    def user_by_id(self, id: str):
        with self.connect() as c:
            return c.execute("select * from users where id = ?", (id,)).fetchone()

    def upsert_user(self, *, id: str, email: str, name: str, role: str, password_hash: str,
                    locale: str = "fr-FR", created_at: int | None = None) -> None:
        with self.connect() as c:
            c.execute("begin immediate")
            c.execute("delete from sessions where user_id = ? and exists (select 1 from users where id = ? and password_hash != ?)",
                      (id, id, password_hash))
            c.execute(
                "insert into users (id, email, name, role, password_hash, locale, created_at) values (?, ?, ?, ?, ?, ?, ?) "
                "on conflict(id) do update set email = excluded.email, name = excluded.name, role = excluded.role, "
                "password_hash = excluded.password_hash, locale = excluded.locale",
                (id, email, name, role, password_hash, locale, created_at or now()))

    def add_session(self, token_hash: str, user_id: str, days: int, expected_hash: str | None = None) -> None:
        with self.connect() as c:
            c.execute("begin immediate")
            row = c.execute("select * from users where id = ? and active = 1", (user_id,)).fetchone()
            if row is None or (expected_hash is not None and row["password_hash"] != expected_hash):
                raise ValueError("account changed")
            c.execute("update users set last_login = ? where id = ?", (now(), user_id))
            c.execute("insert into sessions values (?, ?, ?, ?)", (token_hash, user_id, now(), now() + days * 86400))

    def session_user(self, token_hash: str):
        with self.connect() as c:
            return c.execute(
                "select users.* from sessions join users on users.id = sessions.user_id "
                "where token_hash = ? and expires_at > ? and users.active = 1", (token_hash, now())).fetchone()

    def drop_session(self, token_hash: str) -> None:
        with self.connect() as c:
            c.execute("delete from sessions where token_hash = ?", (token_hash,))

    def get_settings(self, user_id: str) -> dict:
        with self.connect() as c:
            row = c.execute("select data from settings where user_id = ?", (user_id,)).fetchone()
            return json.loads(row[0]) if row else {}

    def update_settings(self, user_id: str, change) -> dict:
        """Reads, changes (change(stored) -> new) and writes in one transaction that locks the database
        before reading: two changes at the same time (two switches, two tabs) are applied one after the
        other, none is lost. If `change` raises, nothing is written."""
        with self.connect() as c:
            c.execute("begin immediate")
            row = c.execute("select data from settings where user_id = ?", (user_id,)).fetchone()
            new = change(json.loads(row[0]) if row else {})
            c.execute("insert into settings values (?, ?) on conflict(user_id) do update set data = excluded.data",
                      (user_id, json.dumps(new)))
            return new

    # ---------------------------------------------------------------- chats
    def chats_of(self, user_id: str) -> list[dict]:
        with self.connect() as c:
            rows = c.execute("select id, title, updated_at from chats where user_id = ? and ephemeral = 0 "
                             "order by updated_at desc", (user_id,))
            return [dict(r) for r in rows]

    def create_chat(self, user_id: str, title: str, ephemeral: bool = False) -> dict:
        """`ephemeral` (05/12): never listed, deleted with its files when the person leaves it (or by
        delete_stale_ephemeral when the page could not say so)."""
        chat = {"id": new_id(), "user_id": user_id, "title": title, "current_id": None,
                "created_at": now(), "updated_at": now(), "ephemeral": int(ephemeral)}
        with self.connect() as c:
            c.execute("insert into chats (id, user_id, title, current_id, created_at, updated_at, ephemeral) "
                      "values (:id, :user_id, :title, :current_id, :created_at, :updated_at, :ephemeral)", chat)
        return chat

    def forget_ephemeral(self, user_id: str, chat_id: str) -> bool:
        """Deletes an ephemeral chat and the files that only it used (sent photos, drawings, documents it made)."""
        from .files import path_of
        with self.connect() as c:
            c.execute("begin immediate")
            if not c.execute("select 1 from chats where id = ? and user_id = ? and ephemeral = 1", (chat_id, user_id)).fetchone():
                return False
            ids = {f.get("id") for row in c.execute("select meta from messages where chat_id = ?", (chat_id,))
                   for f in json.loads(row[0] or "{}").get("files", []) if isinstance(f, dict)}
            for file_id in filter(None, ids):
                elsewhere = c.execute("select 1 from messages where chat_id != ? and meta like ?",
                                      (chat_id, f'%"{file_id}"%')).fetchone()
                row = c.execute("select * from files where id = ? and user_id = ?", (file_id, user_id)).fetchone()
                if row is None or elsewhere:
                    continue
                target = path_of(self, row)
                for path in (target, target.with_suffix(".txt"), target.with_suffix(".cut")):
                    path.unlink(missing_ok=True)
                c.execute("delete from files where id = ?", (file_id,))
            cards = {card.get("image") for row in c.execute("select meta from messages where chat_id = ?", (chat_id,))
                     for card in json.loads(row[0] or "{}").get("cards", [])}
            self._delete_web_files(c, user_id, cards)
            c.execute("delete from chats where id = ?", (chat_id,))
            return True

    def delete_stale_ephemeral(self, idle_seconds: int = 6 * 3600) -> int:
        """Ephemeral chats left behind (a closed tab, a phone that never came back), after `idle_seconds`."""
        with self.connect() as c:
            rows = list(c.execute("select id, user_id from chats where ephemeral = 1 and updated_at < ?",
                                  (now() - idle_seconds,)))
        return sum(self.forget_ephemeral(r["user_id"], r["id"]) for r in rows)

    def chat_of(self, user_id: str, chat_id: str) -> dict | None:
        """The chat if it belongs to this person, else None (callers answer 404 either way)."""
        with self.connect() as c:
            row = c.execute("select * from chats where id = ? and user_id = ?", (chat_id, user_id)).fetchone()
            return dict(row) if row else None

    def chat_owner(self, chat_id: str) -> str | None:
        with self.connect() as c:
            row = c.execute("select user_id from chats where id = ?", (chat_id,)).fetchone()
            return row[0] if row else None

    def messages_of(self, chat_id: str) -> list[dict]:
        with self.connect() as c:
            rows = c.execute("select id, parent_id, role, content, model, status, created_at, meta from messages "
                             "where chat_id = ? order by created_at, rowid", (chat_id,))
            out = []
            for r in rows:
                m = dict(r)
                meta = json.loads(m.pop("meta") or "{}")
                m["cards"] = meta.get("cards", [])
                m["sources"] = meta.get("sources", [])
                m["files"] = meta.get("files", [])
                drafts = c.execute("select id, state, data from mail_drafts where answer_id = ?", (m["id"],)).fetchall()
                m["mails"] = [{"id": d["id"], "state": d["state"], **json.loads(d["data"])} for d in drafts]
                m["prompt"] = meta.get("prompt")  # the prompt of a drawing (to change it later)
                out.append(m)
            return out

    def message_in_chat(self, chat_id: str, message_id: str) -> bool:
        with self.connect() as c:
            return c.execute("select 1 from messages where id = ? and chat_id = ?",
                             (message_id, chat_id)).fetchone() is not None

    def add_message(self, chat_id: str, *, id: str, parent_id: str | None, role: str, content: str,
                    model: str | None = None, status: str = "done", files: list[dict] | None = None) -> None:
        meta = json.dumps({"files": files}, ensure_ascii=False) if files else None
        with self.connect() as c:
            c.execute("insert into messages (id, chat_id, parent_id, role, content, model, status, created_at, meta) "
                      "values (?, ?, ?, ?, ?, ?, ?, ?, ?)", (id, chat_id, parent_id, role, content, model, status, now(), meta))
            for file in files or []:
                c.execute("update files set attached = 1 where id = ?", (file["id"],))
            c.execute("update chats set current_id = ?, updated_at = ? where id = ?", (id, now(), chat_id))

    def message_exists(self, message_id: str) -> bool:
        with self.connect() as c:
            return c.execute("select 1 from messages where id = ?", (message_id,)).fetchone() is not None

    def finish_message(self, message_id: str, content: str, status: str, sources: list[dict] | None = None,
                       files: list[dict] | None = None, prompt: str | None = None, cards: list[dict] | None = None) -> None:
        """Final text of an answer. Does nothing if the chat was deleted meanwhile (an update creates nothing)."""
        extra = {k: v for k, v in {"sources": sources, "files": files, "prompt": prompt, "cards": cards}.items() if v}
        meta = json.dumps(extra, ensure_ascii=False) if extra else None
        with self.connect() as c:
            c.execute("update messages set content = ?, status = ?, meta = ? where id = ?",
                      (content, status, meta, message_id))
            c.execute("update chats set updated_at = ? where id = (select chat_id from messages where id = ?)",
                      (now(), message_id))

    # ---------------------------------------------------------------- files
    def add_file(self, *, id: str, user_id: str, name: str, kind: str, mime: str, size: int, drawn: bool = False, web: bool = False) -> None:
        with self.connect() as c:
            c.execute("begin immediate")
            from fastapi import HTTPException
            from .files import MAX_BYTES, folder
            import shutil
            count, volume = c.execute("select count(*), coalesce(sum(max(size, stored_size)), 0) from files where user_id = ?", (user_id,)).fetchone()
            reserved = c.execute("select count(*) from upload_reservations where user_id = ?", (user_id,)).fetchone()[0]
            target = folder(self) / user_id / id
            stored_size = max(size, sum(p.stat().st_size for p in (target, target.with_suffix(".txt"), target.with_suffix(".cut")) if p.exists()))
            if count + reserved >= UPLOAD_COUNT or volume + stored_size + reserved * (MAX_BYTES + 4_000_000) > UPLOAD_BYTES:
                raise HTTPException(413, "Ton espace de fichiers est plein.")
            all_reserved = c.execute("select count(*) from upload_reservations").fetchone()[0]
            if shutil.disk_usage(self.path.parent).free - all_reserved * (MAX_BYTES + 4_000_000) < FREE_RESERVE:
                raise HTTPException(507, "Il reste trop peu d'espace pour créer un fichier.")
            c.execute("insert into files (id, user_id, name, kind, mime, size, created_at, drawn, web) values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (id, user_id, name, kind, mime, size, now(), int(drawn), int(web)))
            c.execute("update files set stored_size = ? where id = ?", (stored_size, id))

    def reserve_upload(self, user_id, file_id):
        import shutil
        from fastapi import HTTPException
        from .files import MAX_BYTES
        with self.connect() as c:
            c.execute("begin immediate")
            count, size = c.execute("select count(*), coalesce(sum(max(size, stored_size)), 0) from files where user_id = ?", (user_id,)).fetchone()
            reserved = c.execute("select count(*) from upload_reservations where user_id = ?", (user_id,)).fetchone()[0]
            all_reserved = c.execute("select count(*) from upload_reservations").fetchone()[0]
            # Allow for original and extracted text while a deposit is in progress.
            if count + reserved >= UPLOAD_COUNT or size + (reserved + 1) * (MAX_BYTES + 4_000_000) > UPLOAD_BYTES:
                raise HTTPException(413, "Ton espace de fichiers est plein.")
            if shutil.disk_usage(self.path.parent).free - (all_reserved + 1) * (MAX_BYTES + 4_000_000) < FREE_RESERVE:
                raise HTTPException(507, "Il reste trop peu d'espace pour déposer un fichier.")
            c.execute("insert into upload_reservations values (?, ?, ?)", (file_id, user_id, now()))

    def commit_upload(self, *, id, user_id, name, kind, mime, size):
        with self.connect() as c:
            c.execute("begin immediate")
            if not c.execute("select 1 from upload_reservations where id = ? and user_id = ?", (id, user_id)).fetchone():
                raise ValueError("upload reservation expired")
            from .files import folder
            target = folder(self) / user_id / id
            stored_size = sum(p.stat().st_size for p in (target, target.with_suffix(".txt"), target.with_suffix(".cut")) if p.exists())
            c.execute("insert into files (id,user_id,name,kind,mime,size,created_at,uploaded,stored_size) values (?,?,?,?,?,?,?,1,?)",
                      (id,user_id,name,kind,mime,size,now(),stored_size))
            c.execute("delete from upload_reservations where id = ?", (id,))

    def drop_upload_reservation(self, file_id):
        with self.connect() as c:
            c.execute("delete from upload_reservations where id = ?", (file_id,))

    def cleanup_uploads(self):
        from .files import path_of
        with self.connect() as c:
            c.execute("begin immediate")
            rows = list(c.execute("select * from files where uploaded = 1 and attached = 0 and drawn = 0 "
                                  "and web = 0 and created_at < ? and id not in "
                                  "(select source_id from paper_jobs where state in ('pending','running'))",
                                  (now() - 86400,)))
            rows += list(c.execute("select id, user_id from upload_reservations where created_at < ?", (now() - 86400,)))
            for row in rows:
                target = path_of(self, row)
                for path in (target, target.with_suffix(".txt"), target.with_suffix(".cut")):
                    path.unlink(missing_ok=True)
                c.execute("delete from files where id = ? and attached = 0", (row["id"],))
                c.execute("delete from upload_reservations where id = ?", (row["id"],))

    def drawings_of(self, user_id: str) -> list[dict]:
        with self.connect() as c:
            rows = c.execute("select id, name, mime, created_at from files where user_id = ? and drawn = 1 "
                             "order by created_at desc, rowid desc", (user_id,))
            return [dict(r) for r in rows]

    def file_by_id(self, file_id: str):
        with self.connect() as c:
            return c.execute("select * from files where id = ?", (file_id,)).fetchone()

    def file_of(self, user_id: str, file_id: str):
        """The file if it belongs to this person, else None."""
        with self.connect() as c:
            return c.execute("select * from files where id = ? and user_id = ?", (file_id, user_id)).fetchone()

    def rename_chat(self, chat_id: str, title: str) -> None:
        with self.connect() as c:
            c.execute("update chats set title = ? where id = ?", (title, chat_id))

    def delete_chat(self, user_id: str, chat_id: str) -> bool:
        with self.connect() as c:
            c.execute("begin immediate")
            if not c.execute("select 1 from chats where id = ? and user_id = ?", (chat_id, user_id)).fetchone():
                return False
            ids = {card.get("image") for row in c.execute("select meta from messages where chat_id = ?", (chat_id,))
                   for card in json.loads(row[0] or "{}").get("cards", [])}
            self._delete_web_files(c, user_id, ids)
            c.execute("delete from chats where id = ?", (chat_id,))
            return True

    def delete_document_files(self, user_id: str, ids) -> None:
        """Only newly created PDFs tracked by an answer may be passed here, never conversation attachments."""
        from .files import path_of
        with self.connect() as c:
            for file_id in ids:
                row = c.execute("select * from files where id = ? and user_id = ? and kind = 'document'",
                                (file_id, user_id)).fetchone()
                if row is not None:
                    target = path_of(self, row)
                    for path in (target, target.with_suffix(".txt"), target.with_suffix(".cut")):
                        path.unlink(missing_ok=True)
                    c.execute("delete from files where id = ?", (file_id,))

    def delete_web_files(self, user_id: str, ids) -> None:
        with self.connect() as c:
            self._delete_web_files(c, user_id, ids)

    def _delete_web_files(self, c, user_id: str, ids) -> None:
        for file_id in ids:
            row = c.execute("select * from files where id = ? and user_id = ? and web = 1 and drawn = 0",
                            (file_id, user_id)).fetchone()
            if row is not None:
                from .files import path_of
                path_of(self, row).unlink(missing_ok=True)
                c.execute("delete from files where id = ?", (file_id,))

    def branch(self, chat_id: str, leaf_id: str | None) -> list[dict]:
        """Messages from the root down to leaf_id (what the model sees as the conversation)."""
        by_id = {m["id"]: m for m in self.messages_of(chat_id)}
        out = []
        while leaf_id in by_id:  # stops at None, or if the chat was deleted meanwhile
            m = by_id[leaf_id]
            out.append(m)
            leaf_id = m["parent_id"]
        return out[::-1]
