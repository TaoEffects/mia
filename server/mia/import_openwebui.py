"""Import an Open WebUI database COPY (never the live file) into Mia.

Default: accounts, with the same ids and password hashes. --chats: conversations only,
for accounts already in Mia. --chats --dry-run: read-only preview, including the target.
Existing conversation ids are skipped, never overwritten. Only the displayed branch is kept.

  MIA_DB=data/mia.db uv run python -m mia.import_openwebui COPY.db --chats --dry-run
"""
import argparse
import json
import math
import re
import shutil
import sqlite3
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from .config import from_env
from .db import Store
from .limits import MESSAGE_MAX_CHARS

LIVE_DB = "/srv/llm/open-webui/webui.db"
MAX_CHAT_BYTES = 8 * 1024 * 1024
MAX_MESSAGES = 10_000
CUT_NOTICE = "\n(message tronqué à l’import de l’ancienne interface)"


def source_path(source: str) -> Path:
    path = Path(source).resolve()
    live = Path(LIVE_DB)
    if path == live.resolve() or (path.exists() and live.exists() and path.samefile(live)):
        raise SystemExit("import from a copy (backup), not from the live Open WebUI database")
    return path


@contextmanager
def readonly(path: Path):
    """Read a stable private snapshot, including committed WAL transactions.

    SQLite mode=ro alone can create/update -wal/-shm files beside a WAL database.
    Copying the two data files first avoids even those writes during a dry-run.
    Refuse a moving snapshot rather than silently previewing inconsistent data.
    """
    path = path.resolve()
    files = [path, Path(str(path) + "-wal")]

    def fingerprint():
        return [(p.stat().st_ino, p.stat().st_size, p.stat().st_mtime_ns)
                if p.exists() else None for p in files]

    with tempfile.TemporaryDirectory(prefix="mia-import-") as temporary:
        before = fingerprint()
        snapshot = Path(temporary) / "snapshot.db"
        for original, stamp, suffix in zip(files, before, ("", "-wal")):
            if stamp is not None:
                shutil.copyfile(original, str(snapshot) + suffix)
        if before != fingerprint():
            raise SystemExit("base modifiée pendant la lecture ; réessayer sur une copie stable")
        c = sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        try:
            yield c
        finally:
            c.close()


def import_users(source: str, store: Store, locales: dict[str, str]) -> int:
    with readonly(source_path(source)) as src:
        rows = src.execute("select u.id, u.email, u.name, u.role, a.password, u.created_at "
                           "from user u join auth a on a.id = u.id where a.active = 1").fetchall()
    count = 0
    for id, email, name, role, password, created_at in rows:
        if role not in ("admin", "user") or not (password or "").startswith("$2"):
            print(f"ignoré : {email} (rôle {role} ou mot de passe non bcrypt)", file=sys.stderr)
            continue
        store.upsert_user(id=id, email=email.lower(), name=name, role=role, password_hash=password,
                          locale=locales.get(email.lower(), "fr-FR"), created_at=created_at)
        count += 1
    return count


def timestamp(value, fallback=None) -> int:
    if value is None and fallback is not None:
        return fallback
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError("date absente ou invalide")
    # Some exported messages use milliseconds; chat columns use Unix seconds.
    if value > 100_000_000_000:
        value /= 1000
    if not 0 <= value <= 253402300799:
        raise ValueError("date hors limites")
    return int(value)


def displayed_branch(data: dict) -> list[dict]:
    history = data.get("history")
    if isinstance(history, dict) and history.get("messages"):
        messages = history["messages"]
        if not isinstance(messages, dict) or len(messages) > MAX_MESSAGES:
            raise ValueError("historique invalide ou trop long")
        current = history.get("currentId")
        if current not in messages:
            raise ValueError("history.currentId absent de l’historique")
        branch, seen = [], set()
        while current is not None:
            if not isinstance(current, str) or current in seen or current not in messages:
                raise ValueError("parent absent ou cycle dans l’historique")
            seen.add(current)
            message = messages[current]
            if not isinstance(message, dict):
                raise ValueError("message invalide")
            branch.append(message)
            current = message.get("parentId")
        return branch[::-1]
    messages = data.get("messages", [])
    if not isinstance(messages, list) or len(messages) > MAX_MESSAGES:
        raise ValueError("liste de messages invalide ou trop longue")
    if not all(isinstance(m, dict) for m in messages):
        raise ValueError("message invalide")
    return messages


def attachment(item) -> str:
    name = "sans nom"
    if isinstance(item, dict):
        nested = item.get("file")
        name = item.get("name") or item.get("filename") or (
            nested.get("name") if isinstance(nested, dict) else None) or name
    # A label only: never retain a URL, base64 image, or file contents as the name.
    name = re.sub(r"[\x00-\x1f\x7f]", " ", str(name))[:200]
    return f"(pièce jointe de l'ancienne interface non reprise : {name})"


def message_text(message: dict) -> str:
    content = message.get("content", "")
    if content is None:  # photo/file-only messages in some Open WebUI versions
        content = ""
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text", "")))
            elif isinstance(part, dict):
                parts.append(attachment(part))
        content = "\n".join(parts)
    if not isinstance(content, str):
        raise ValueError("contenu de message invalide")
    # Open WebUI drawings/photos can also be embedded in Markdown or HTML.
    content = re.sub(r"!\[([^\]\n]*)\]\([^\n]*?\)",
                     lambda m: attachment({"name": m[1] or "image"}), content)
    content = re.sub(r"<img\b[^>]*>", lambda m: attachment({"name": "image"}), content, flags=re.I)
    files = message.get("files") or []
    if not isinstance(files, list):
        raise ValueError("liste de pièces jointes invalide")
    return "\n".join([content, *(attachment(f) for f in files)])


def import_chats(source: str, target: Path, *, dry_run: bool = False) -> dict[str, list[int]]:
    """One transaction per conversation. Preview returns {email: [chats, messages]}.

    The target must already contain the imported accounts. In preview no Store is
    constructed: neither schema, permissions, settings nor accounts are changed.
    """
    source_file = source_path(source)
    target = Path(target).resolve()
    if source_file == target or (target.exists() and source_file.samefile(target)):
        raise SystemExit("source et cible doivent être deux bases différentes")
    totals = {}
    with readonly(source_file) as src, readonly(target) as preview:
        users = {r["id"]: r["email"] for r in preview.execute("select id, email from users")}
        totals = {email: [0, 0] for email in users.values()}
        # Reject large JSON before transferring/parsing it in Python.
        flags = [k for k in ("archived", "deleted", "is_deleted", "deleted_at")
                 if k in {r["name"] for r in src.execute("pragma table_info(chat)")}]
        columns = ", ".join(["id", "user_id", "title", "created_at", "updated_at", *flags])
        rows = src.execute(f"select {columns}, case when length(cast(chat as blob)) <= ? then chat else null end "
                           "as bounded_chat from chat", (MAX_CHAT_BYTES,))
        store = None if dry_run else Store(target)
        for row in rows:
            chat_id = row["id"]
            try:
                if any(row[k] for k in ("archived", "deleted", "is_deleted", "deleted_at") if k in row.keys()):
                    print(f"ignoré : {chat_id} (archivée ou supprimée)", file=sys.stderr)
                    continue
                email = users.get(row["user_id"])
                if email is None:
                    print(f"ignoré : {chat_id} (utilisateur absent de Mia : {row['user_id']})", file=sys.stderr)
                    continue
                if preview.execute("select 1 from chats where id = ?", (chat_id,)).fetchone():
                    print(f"ignoré : {chat_id} (déjà présent)", file=sys.stderr)
                    continue
                if not isinstance(chat_id, str) or not chat_id or len(chat_id) > 200:
                    raise ValueError("identifiant invalide")
                if row["bounded_chat"] is None:
                    raise ValueError("JSON trop volumineux")
                data = json.loads(row["bounded_chat"])
                if not isinstance(data, dict):
                    raise ValueError("JSON de conversation invalide")
                if any(data.get(k) for k in ("archived", "deleted", "is_deleted", "deleted_at")):
                    print(f"ignoré : {chat_id} (archivée ou supprimée)", file=sys.stderr)
                    continue
                created = timestamp(row["created_at"])
                updated = timestamp(row["updated_at"], created)
                messages = []
                parent = None
                for index, message in enumerate(displayed_branch(data)):
                    if message.get("role") not in ("user", "assistant"):
                        continue
                    text = message_text(message)
                    if len(text) > MESSAGE_MAX_CHARS:
                        text = text[:MESSAGE_MAX_CHARS - len(CUT_NOTICE)] + CUT_NOTICE
                        print(f"tronqué : {chat_id}, message {index + 1}", file=sys.stderr)
                    # Source message ids can be reused across chats; namespace by chat + position.
                    mid = str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(["openwebui", chat_id, index])))
                    model = message.get("model")
                    messages.append((mid, chat_id, parent, message["role"], text,
                                     model[:200] if isinstance(model, str) else None,
                                     timestamp(message.get("timestamp"), created)))
                    parent = mid
                if store is not None:
                    with store.connect() as db:
                        db.execute("begin immediate")
                        # Also protects against another importer started after our preview.
                        if db.execute("select 1 from chats where id = ?", (chat_id,)).fetchone():
                            continue
                        db.execute("insert into chats (id, user_id, title, current_id, created_at, updated_at) values (?, ?, ?, ?, ?, ?)",
                                   (chat_id, row["user_id"], str(row["title"] or "")[:200], parent, created, updated))
                        db.executemany("insert into messages "
                                       "(id, chat_id, parent_id, role, content, model, created_at) values (?, ?, ?, ?, ?, ?, ?)",
                                       messages)
                totals[email][0] += 1
                totals[email][1] += len(messages)
            except (ValueError, TypeError, RecursionError, sqlite3.IntegrityError) as exc:
                print(f"ignoré : {chat_id} ({exc})", file=sys.stderr)
    for email, (chats, messages) in sorted(totals.items()):
        print(f"{email} : {chats} conversations, {messages} messages "
              + ("à importer (dry-run)" if dry_run else "importés"))
    return totals


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("source")
    p.add_argument("--chats", action="store_true", help="conversations seulement (comptes déjà importés)")
    p.add_argument("--dry-run", action="store_true", help="aperçu des conversations sans écriture")
    p.add_argument("--locale", action="append", default=[], metavar="EMAIL=LOCALE")
    args = p.parse_args(argv)
    if args.dry_run and not args.chats:
        p.error("--dry-run nécessite --chats")
    target = from_env().db_path
    source = source_path(args.source)  # refuse live source before constructing Store
    if source == target.resolve() or (target.exists() and source.samefile(target)):
        p.error("source et cible doivent être deux bases différentes")
    if args.chats:
        import_chats(str(source), target, dry_run=args.dry_run)
    else:
        locales = dict(item.lower().split("=", 1) for item in args.locale)
        locales = {k: v[:2] + v[2:].upper() for k, v in locales.items()}
        n = import_users(str(source), Store(target), locales)
        print(f"{n} comptes importés")


if __name__ == "__main__":
    main()
