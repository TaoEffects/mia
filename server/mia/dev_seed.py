"""Test accounts for trying the interface on the Mac: one per person of famille.toml (so each one shows
their colours and rights), with random passwords written to data/dev-credentials.txt (git-ignored).

Refuses a database that holds real accounts (any id not starting with « dev- »).

  MIA_DB=../data/dev.db uv run python -m mia.dev_seed
"""
import os
import secrets
import sys
from pathlib import Path

import bcrypt

from .config import from_env
from .db import Store
from .family import Family

# Optional login for Japanese test accounts; no personal address embedded.
JA_LOGIN = os.environ.get("MIA_DEV_JA_LOGIN", "mika")


def main():
    settings = from_env()
    store = Store(settings.db_path)
    with store.connect() as c:
        real = [r[0] for r in c.execute("select email from users where id not like 'dev-%'")]
    if real:
        sys.exit(f"{settings.db_path} contient de vrais comptes ({', '.join(real)}) : utilise une base d'essai")
    lines = []
    for index, email in enumerate(Family.load(settings.family_path)._people):
        login = email.split("@")[0]
        password = secrets.token_urlsafe(9)
        store.upsert_user(id=f"dev-{login}", email=email, name=login.capitalize(), role="admin" if index == 0 else "user",
                          password_hash=bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode(),
                          locale="ja-JP" if login == JA_LOGIN else "fr-FR")
        lines.append(f"{login} / {password}")
    out = Path(settings.db_path).parent / "dev-credentials.txt"
    out.write_text("\n".join(lines) + "\n")
    out.chmod(0o600)
    print(f"{len(lines)} comptes d'essai ; identifiants dans {out}")


if __name__ == "__main__":
    main()
