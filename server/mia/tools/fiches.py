"""The service-public.gouv.fr fiches, searched like the old Open WebUI tool (src/llm/tools/demarches.py) did, but
from a SQLite copy searched on disk instead of the whole JSON in memory (55 MB on disk, ~270 MB once loaded;
the copy is about 90 MB on disk, a few MB in memory while searching).

The JSON (all the official fiches, rebuilt weekly on the PS5 by ps5-fiches-sp) stays the source: the copy is
rebuilt, in a separate process (its memory is given back when it ends), whenever the JSON is newer.

  python -m mia.tools.fiches build <fiches.json> <fiches.db>
"""
import asyncio
import fcntl
import json
import logging
import math
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
from pathlib import Path

log = logging.getLogger("mia")
BUILD_TIMEOUT = 300  # seconds (about 5 s on the PS5)

STOP = set("le la les un une des de du d l a au aux et ou en pour par sur dans avec sans mon ma mes son sa ses ce cette "
           "est sont faire fait comment quoi quel quelle quels quelles qui que qu je j tu il elle on nous vous ils "
           "me te se ne pas plus il y the of to and for".split())
# Everyday words that the cards and fiches do not use (copied from the old tool; a later key wins, as there).
ALIASES = {
    "impot": "revenu declarer 2042", "impots": "revenu declarer 2042", "case": "2042 cases",
    "cases": "2042 cases", "carte grise": "ants immatriculation",
    "demenage": "changement adresse", "demenagement": "changement adresse", "cni": "carte identite",
    "apl": "logement caf", "loyer": "logement caf", "secu": "vitale assurance maladie",
    "micro entreprise": "auto entrepreneur", "micro entrepreneur": "auto entrepreneur",
    "auto entrepreneur": "micro entrepreneur", "siret": "entreprise",
    "travaux": "permis construire declaration prealable", "abri": "permis construire declaration prealable",
    "veranda": "permis construire declaration prealable", "piscine": "permis construire declaration prealable",
    "nounou": "garde enfant", "nourrice": "garde enfant",
    "case": "declaration revenu", "carte grise": "certificat immatriculation",
    "cni": "carte identite", "perime": "renouvellement", "perimee": "renouvellement",
    "chez moi": "emploi salarie domicile", "a domicile": "emploi salarie domicile", "au domicile": "emploi salarie domicile",
    "femme de menage": "emploi salarie domicile", "don": "2042 case reduction", "dons": "2042 case reduction",
}


def words(text: str, question: bool = False) -> set[str]:
    t = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    for k, v in ALIASES.items() if question else ():
        if re.search(rf"\b{k}\b", t):
            t += " " + v
    # Crude plural folding (impots -> impot, cases -> case) so question and fiches meet.
    return {re.sub(r"(?<=\w{3})[sx]$", "", w) for w in re.findall(r"[a-z0-9]{2,}", t) if w not in STOP}


def fingerprint(st: os.stat_result) -> str:
    """Which version of the JSON: the file itself (device, inode: a replaced file is another one), its date, its size."""
    return f"{st.st_dev}:{st.st_ino}:{st.st_mtime_ns}:{st.st_size}"


def _read(source: Path) -> tuple[bytes, str]:
    """The JSON's bytes and the fingerprint of the version really read (Sol, L6a-1-R2): taken on the open file
    before reading, and checked unchanged after. A file replaced afterwards keeps its new fingerprint on the
    path, so the copy made from the old one stays stale."""
    with open(source, "rb") as f:
        before = os.fstat(f.fileno())
        raw = f.read()
        after = os.fstat(f.fileno())
    if fingerprint(before) != fingerprint(after):
        raise RuntimeError(f"{source} changed while being read")
    return raw, fingerprint(before)


def build(source: Path, target: Path) -> None:
    """Writes the copy into a temporary file of its own next to its final place, then swaps it in (a search
    never sees half a copy, and another builder's file is never touched). See build_once for the lock."""
    raw, version = _read(source)
    data = json.loads(raw.decode("utf-8"))
    fiches, index = data["fiches"], data["index"]
    fd, name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    os.close(fd)
    tmp = Path(name)
    try:
        db = sqlite3.connect(tmp)
        db.executescript("""
            create table fiches (doc integer primary key, url text, title text, trail text, date text, text text);
            create table words (word text, doc integer, weight real, in_title integer);
            create table meta (key text primary key, value);
        """)
        db.executemany("insert into fiches values (?, ?, ?, ?, ?, ?)",
                       ((i, f["url"], f["title"], f["trail"], f["date"], f["text"]) for i, f in enumerate(fiches)))
        titles = [words(f["title"]) for f in fiches]
        db.executemany("insert into words values (?, ?, ?, ?)",
                       ((w, int(d), weight, w in titles[int(d)]) for w, docs in index.items() for d, weight in docs.items()))
        db.execute("create index words_word on words (word)")
        avg = sum(len(f["text"]) for f in fiches) / len(fiches)
        db.executemany("insert into meta values (?, ?)", [("count", len(fiches)), ("avg", avg), ("source", version)])
        db.commit()
        db.close()
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)  # only if it was not swapped in


def build_once(source: Path, target: Path) -> None:
    """The build, one at a time for this copy across processes (Sol, L6a-1-R1: the two instances, Tao's and the
    tests', share data/fiches.db): an exclusive lock on <copy>.lock, then the copy is checked again — another
    builder may have just made it."""
    with open(target.with_name(target.name + ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if stale(source, target):
            build(source, target)


def stale(source: Path, target: Path) -> bool:
    """True if the copy is missing, unreadable, or was made from another version of the JSON."""
    if not target.exists():
        return True
    try:
        version = fingerprint(source.stat())
        with sqlite3.connect(f"file:{target}?mode=ro", uri=True) as db:
            row = db.execute("select value from meta where key = 'source'").fetchone()
    except (OSError, sqlite3.Error):
        return True
    return row is None or row[0] != version


def candidates(target: Path, question: str, n: int = 12) -> list[dict]:
    """The n best fiches for the question, scored exactly like the old tool (BM25-style: saturating word weights,
    long fiches slightly penalised, words of the title boosted)."""
    q = words(question, question=True)
    with sqlite3.connect(f"file:{target}?mode=ro", uri=True) as db:
        meta = dict(db.execute("select key, value from meta"))
        count, avg = int(meta["count"]), float(meta["avg"])
        scores: dict[int, float] = {}
        for t in q:
            rows = db.execute("select w.doc, w.weight, w.in_title, length(f.text) from words w "
                              "join fiches f on f.doc = w.doc where w.word = ?", (t,)).fetchall()
            idf = math.log(count / (1 + len(rows)))
            for d, w, in_title, size in rows:
                norm = 1.2 * (0.25 + 0.75 * size / avg)
                scores[d] = scores.get(d, 0) + idf * (1.5 if in_title else 1.0) * w * 2.2 / (w + norm)
        best = sorted(scores, key=scores.get, reverse=True)[:n]
        out = []
        for d in best:
            url, title, trail, date, text = db.execute(
                "select url, title, trail, date, text from fiches where doc = ?", (d,)).fetchone()
            out.append({"url": url, "title": title, "trail": trail, "date": date, "text": text})
        return out


class Index:
    """The copy used by the app: rebuilt when needed, in its own process; one build at a time within this
    instance (the asyncio lock) and across instances (build_once's file lock)."""

    def __init__(self, source: Path, target: Path):
        self.source, self.target = source, target
        self._lock = asyncio.Lock()

    async def ready(self) -> bool:
        """True when the copy matches the JSON (building it first if needed); False without the JSON, or if the
        build failed (the tool then goes online)."""
        if not self.source.exists():
            return False
        async with self._lock:
            if not await asyncio.to_thread(stale, self.source, self.target):
                return True
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "mia.tools.fiches", "build", str(self.source), str(self.target),
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                cwd=Path(__file__).parents[2])
            try:
                _, err = await asyncio.wait_for(proc.communicate(), BUILD_TIMEOUT)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                proc.kill()
                await proc.wait()
                raise
            if proc.returncode != 0:
                log.warning("fiches: build failed: %s", err.decode(errors="replace")[-500:])
                return False
            return not await asyncio.to_thread(stale, self.source, self.target)


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "build":
    build_once(Path(sys.argv[2]), Path(sys.argv[3]))
