"""Low-level mail transport, encryption, SSRF-safe IMAP/SMTP connections, and Sent folder sync."""
from __future__ import annotations

import email
import fcntl
import imaplib
import os
import re
import smtplib
import socket
import ssl
from pathlib import Path

from cryptography.fernet import Fernet

from ..db import now
from ..fetch import is_public

MAX_FETCH = 2_000_000
FIELDS = {
    "adresse": "",
    "nom_expediteur": "",
    "signature": "",
    "bonjour_auto": False,
    "copie_a_moi": False,
    "serveur_imap": "imap.gmail.com",
    "serveur_smtp": "smtp.gmail.com",
}
SENT_CANDIDATES = (
    "sent",
    "envoy&aok-s",
    "sent messages",
    "sent items",
    "inbox/sent-mail",
    "inbox.sent",
    "inbox/sent",
)


def cipher(store):
    """Per-database Fernet cipher stored with 0600 permissions under an exclusive flock."""
    path = store.path.parent / "mail.key"
    with open(str(path) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as out:
                out.write(Fernet.generate_key())
        os.chmod(path, 0o600)
        return Fernet(path.read_bytes())


def public_view(stored: dict) -> dict:
    v = stored.get("mail", {})
    return {**{k: v.get(k, default) for k, default in FIELDS.items()}, "configure": bool(v.get("secret"))}


def credentials(store, uid: str) -> dict:
    v = store.get_settings(uid).get("mail", {}).copy()
    v["password"] = cipher(store).decrypt(v.pop("secret").encode()).decode()
    return v


def public_socket(host: str, port: int, timeout: int = 30):
    """Resolve once at connection time and connect only to verified public IPs on 993/465."""
    addresses = list(dict.fromkeys(x[4][0] for x in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    if port not in (993, 465) or not is_public(host.lower(), addresses):
        raise OSError("mail server refused")
    return socket.create_connection((addresses[0], port), timeout)


def imap(v: dict):
    class PublicIMAP(imaplib.IMAP4_SSL):
        def _create_socket(self, timeout):
            sock = public_socket(self.host, self.port, timeout)
            try:
                return self.ssl_context.wrap_socket(sock, server_hostname=self.host)
            except BaseException:
                sock.close()
                raise

    box = PublicIMAP(v["serveur_imap"], 993, ssl_context=ssl.create_default_context(), timeout=30)
    try:
        box.login(v["adresse"], v["password"])
        status, _ = box.select("INBOX", readonly=True)
        if status != "OK":
            raise OSError("mailbox refused")
        return box
    except BaseException:
        box.logout()
        raise


def smtp(v: dict, message) -> None:
    class PublicSMTP(smtplib.SMTP_SSL):
        def _get_socket(self, host, port, timeout):
            sock = public_socket(host, port, timeout)
            try:
                return self.context.wrap_socket(sock, server_hostname=host)
            except BaseException:
                sock.close()
                raise

    with PublicSMTP(v["serveur_smtp"], 465, context=ssl.create_default_context(), timeout=30) as conn:
        conn.login(v["adresse"], v["password"])
        if conn.send_message(message):
            raise OSError("recipient refused")


def _parse_imap_list_line(line: bytes | str) -> tuple[str, str] | None:
    text = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
    m = re.match(r'^\(([^)]*)\)\s+"[^"]*"\s+(.+)$', text.strip())
    if not m:
        return None
    flags, raw_name = m.group(1), m.group(2).strip()
    name = raw_name[1:-1] if raw_name.startswith('"') and raw_name.endswith('"') else raw_name
    return flags, name


def find_sent_folder(box) -> str | None:
    """Detect the active IMAP Sent folder (RFC 6154 \\Sent flag, else busiest matching Sent folder)."""
    status, folders = box.list()
    if status != "OK" or not folders:
        return None
    parsed = [p for f in folders if (p := _parse_imap_list_line(f))]
    for flags, name in parsed:
        if "\\sent" in flags.lower():
            return name
    matches = [name for _, name in parsed if name.lower() in SENT_CANDIDATES]
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    best_name, best_count = matches[0], -1
    for name in matches:
        try:
            quoted = f'"{name}"' if " " in name or "&" in name else name
            st, data = box.select(quoted, readonly=True)
            if st == "OK" and data and data[0]:
                count = int(data[0].decode())
                if count > best_count:
                    best_name, best_count = name, count
        except Exception:
            continue
    return best_name


def append_sent(v: dict, message) -> bool:
    """Copy an SMTP-sent message into the provider's IMAP Sent folder (required by Free.fr and standard SMTP).
    Skipped for Gmail, which automatically stores every SMTP-sent message in Sent Mail."""
    if v.get("serveur_smtp", "").lower().endswith("gmail.com"):
        return True
    if not v.get("serveur_imap"):
        return False
    box = imap(v)
    try:
        folder = find_sent_folder(box)
        if not folder:
            return False
        quoted = f'"{folder}"' if " " in folder or "&" in folder else folder
        st, _ = box.append(quoted, "\\Seen", imaplib.Time2Internaldate(now()), message.as_bytes())
        return st == "OK"
    finally:
        try:
            box.logout()
        except Exception:
            pass


def fetch(box, uid: str):
    if not re.fullmatch(r"\d+", uid):
        raise ValueError("mail number")
    status, data = box.uid("fetch", uid, "(RFC822.SIZE)")
    found = re.search(rb"RFC822\.SIZE (\d+)", data[0]) if status == "OK" and data and data[0] else None
    if not found:
        raise ValueError("missing mail")
    big = int(found[1]) > MAX_FETCH
    status, data = box.uid("fetch", uid, "(BODY.PEEK[HEADER])" if big else "(BODY.PEEK[])")
    raw = next((d[1] for d in data if isinstance(d, tuple)), b"")
    if status != "OK" or not raw:
        raise ValueError("missing mail")
    return email.message_from_bytes(raw), big
