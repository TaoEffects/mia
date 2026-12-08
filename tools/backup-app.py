"""Run on the PS5 before a deployment. Private dated copy; live SQLite uses backup().

No service is stopped, source database changed, password entered or account created.
The COMPLETE marker is written only after all backup hashes and databases verify.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3

parser = argparse.ArgumentParser()
parser.add_argument("--app", default="/srv/mia-app")
parser.add_argument("--label", default="avant-miagent")
args = parser.parse_args()
if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", args.label):
    raise ValueError("invalid backup label")
app = Path(args.app).resolve()
if not (app/"server").is_dir() or not (app/"web").is_dir():
    raise RuntimeError("application not found")
os.umask(0o077)
destination = app/"backups"/(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+args.label)
destination.mkdir(parents=True, mode=0o700)
(destination/"STATE.txt").write_text("Sauvegarde en cours, ne pas utiliser pour un retour arrière.\n")
sqlite_files = []


def copy_file(source, target):
    source, target = Path(source), Path(target)
    with source.open("rb") as stream:
        sqlite = stream.read(16) == b"SQLite format 3\x00"
    if sqlite:
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True)) as original:
            with closing(sqlite3.connect(target)) as backup:
                original.backup(backup, pages=256, sleep=.01)
                if backup.execute("pragma quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("backup SQLite check failed")
        target.chmod(0o600)
        sqlite_files.append(str(target.relative_to(destination)))
    else:
        shutil.copy2(source, target)
        target.chmod(0o600)
    return str(target)


def ignore(directory, names):
    return [n for n in names if n == "__pycache__" or n.endswith((".pyc", "-wal", "-shm", "-journal"))]


for name in ("server", "web", "data", "private"):
    source = app/name
    if source.is_dir():
        shutil.copytree(source, destination/name, copy_function=copy_file, ignore=ignore, symlinks=True)
for name in ("relancer.sh", "requirements.txt"):
    if (app/name).is_file():
        copy_file(app/name, destination/name)

manifest, total = [], 0
for path in sorted(destination.rglob("*")):
    relative = str(path.relative_to(destination))
    if relative == "STATE.txt" or relative.endswith(("-wal", "-shm", "-journal")):
        continue
    if path.is_symlink():
        manifest.append({"path": relative, "link": os.readlink(path)})
    elif path.is_file():
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        size = path.stat().st_size
        manifest.append({"path": relative, "sha256": digest, "bytes": size})
        total += size

# Read back the copied bytes. Source files are never inspected or printed here.
for entry in manifest:
    path = destination/entry["path"]
    if "link" in entry:
        assert os.readlink(path) == entry["link"]
    else:
        with path.open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == entry["sha256"]

(destination/"manifest.json").write_text(json.dumps({
    "label": args.label, "created": datetime.now(timezone.utc).isoformat(),
    "sqlite_backups": sqlite_files, "bytes": total, "files": manifest}, indent=2))
(destination/"README.txt").write_text(
    "Copie avant déploiement : serveur, interface, configuration privée et données.\n"
    "SQLite est copié par son API backup, jamais en copiant un fichier WAL actif.\n"
    "Pour revenir à l'ancienne application : rétablir server/ et web/ depuis cette copie,\n"
    "puis utiliser relancer.sh. Conserver les bases actuelles pour garder les nouveaux messages.\n"
    "Ne rétablir une ancienne base que sur instruction explicite : elle ne contient pas les messages ultérieurs.\n")
(destination/"STATE.txt").write_text("COMPLETE — fichiers SHA-256 et bases SQLite vérifiés.\n")
print(json.dumps({"backup": str(destination), "bytes": total, "sqlite_databases": len(sqlite_files),
                  "verified": True}, ensure_ascii=False))
