"""Changes a person's password, typed by that person on the PS5: never on the command line, never in a log.

  ssh -t utilisateur@serveur.example.org 'cd /srv/mia-app/server && MIA_DB=../data/mia.db ../.venv/bin/python -m mia.passwd elio'

Their open sessions end (they sign in again with the new one: SEC-R4).
"""
import getpass
import sys

import bcrypt

from .auth import MAX_PASSWORD_BYTES, normalize_login
from .config import from_env
from .db import Store


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage : python -m mia.passwd <nom>")
    settings = from_env()
    store = Store(settings.db_path)
    row = store.user_by_email(normalize_login(sys.argv[1], settings.login_domain))
    if row is None:
        sys.exit(f"pas de compte « {sys.argv[1]} » dans {settings.db_path}")
    first = getpass.getpass(f"nouveau mot de passe de {row['name']} : ")
    second = getpass.getpass("encore une fois : ")
    if not first or first != second:
        sys.exit("vides ou différents : rien n'a changé")
    if len(first.encode()) > MAX_PASSWORD_BYTES:
        sys.exit("72 octets maximum : rien n’a changé")
    store.upsert_user(id=row["id"], email=row["email"], name=row["name"], role=row["role"], locale=row["locale"],
                      password_hash=bcrypt.hashpw(first.encode(), bcrypt.gensalt()).decode(), created_at=row["created_at"])
    print(f"mot de passe de {row['name']} changé ; ses sessions ouvertes sont fermées")


if __name__ == "__main__":
    main()
