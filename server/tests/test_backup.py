"""Backup utility regression: a live WAL database must become a standalone verified copy."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_backup_live_wal_and_private_files(tmp_path):
    app = tmp_path/"application"
    for folder in ("server", "web", "data", "private"):
        (app/folder).mkdir(parents=True)
    (app/"server/main.py").write_text("old version")
    (app/"web/index.html").write_text("old interface")
    (app/"private/settings.json").write_text('{"private":"synthetic"}')
    (app/"server/link.py").symlink_to("main.py")
    original = sqlite3.connect(app/"data/test.db")
    try:
        original.execute("pragma journal_mode=wal")
        original.execute("create table messages(text)")
        original.execute("insert into messages values('saved message')")
        original.commit()
        tool = Path(__file__).resolve().parents[2]/"tools/backup-app.py"
        result = subprocess.run([sys.executable, str(tool), "--app", str(app), "--label", "test"],
                                capture_output=True, text=True, check=True)
        info = json.loads(result.stdout)
        assert info["verified"] and info["sqlite_databases"] == 1
        backup = Path(info["backup"])
        assert (backup/"STATE.txt").read_text().startswith("COMPLETE")
        assert not list(backup.rglob("*-wal"))
        assert not list(backup.rglob("*-shm"))
        with sqlite3.connect("file:"+str(backup/"data/test.db")+"?mode=ro", uri=True) as copy:
            assert copy.execute("select text from messages").fetchone()[0] == "saved message"
        assert (backup/"server/link.py").is_symlink()
        manifest = json.loads((backup/"manifest.json").read_text())
        assert any(entry.get("link") == "main.py" for entry in manifest["files"])
        assert original.execute("select count(*) from messages").fetchone()[0] == 1
    finally:
        original.close()
