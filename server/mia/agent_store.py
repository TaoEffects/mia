"""Private, versioned web projects. Separate database; no migration of the chat database."""
import json
import os
import re
import secrets
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

EXTENSIONS = {".html", ".css", ".js", ".mjs", ".json", ".md", ".svg", ".txt"}
VENDOR_EXTENSIONS = {".js", ".mjs", ".css", ".json", ".svg"}
ASSET_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".glb"}
FILE_LIMIT = 100_000
PROJECT_LIMIT = 4_000_000
VENDOR_FILE_LIMIT = 2_000_000
VENDOR_TOTAL_LIMIT = 8_000_000
ASSET_FILE_LIMIT = 10_000_000
ASSET_TOTAL_LIMIT = 24_000_000
NOTES_LIMIT = 6_000
MAX_CHECKPOINTS = 25
PLAN_STATUSES = {"pending", "in_progress", "done", "blocked"}


def checked_path(root: Path, name: str) -> Path:
    """Only ordinary project files. Neither links, hidden paths nor parent traversal."""
    parts = PurePosixPath(name).parts
    if (not parts or len(name) > 200 or "\\" in name or "\x00" in name
            or any(ord(c) < 32 for c in name)
            or name.startswith("/") or any(p.startswith(".") or ":" in p for p in parts)):
        raise ValueError("chemin de projet invalide")
    suffix = Path(name).suffix.lower()
    allowed = suffix in EXTENSIONS or (parts[0] == "assets" and suffix in ASSET_EXTENSIONS)
    if not allowed:
        raise ValueError("format indisponible dans les projets web")
    target = root.joinpath(*parts)
    for part in [target, *target.parents]:
        if part == root:
            break
        if part.is_symlink():
            raise ValueError("les liens symboliques ne sont pas autorisés")
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("chemin hors projet")
    return target


class AgentStore:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = root / "agent.sqlite"
        with self.connect() as c:
            c.executescript("""
                create table if not exists projects (
                  id text primary key, owner text not null, name text not null,
                  created real not null, updated real not null, token text not null,
                  notes text not null default '', history text not null default '[]');
                create index if not exists owned_projects on projects(owner, updated desc);
                create table if not exists jobs (
                  id text primary key, project text not null references projects(id),
                  state text not null, prompt text not null, model text not null,
                  reflection text not null, created real not null, updated real not null,
                  answer text not null default '', events text not null default '[]',
                  usage text not null default '{}', error text not null default '');
                create index if not exists project_jobs on jobs(project, created);
                create table if not exists inbox (
                  id text primary key, job text not null references jobs(id) on delete cascade,
                  prompt text not null, created real not null, consumed integer not null default 0);

            """)
            # Safe migrations for verify, persistent plan, and automatic checkpoints on existing databases.
            cols = {r[1] for r in c.execute("pragma table_info(jobs)")}
            if "verify" not in cols:
                c.execute("alter table jobs add column verify integer not null default 0")
            pcols = {r[1] for r in c.execute("pragma table_info(projects)")}
            if "plan" not in pcols:
                c.execute("alter table projects add column plan text not null default '[]'")
            if "workspace_mode" not in pcols:
                c.execute("alter table projects add column workspace_mode text not null default 'ps5'")
            if "tools_mode" not in pcols:
                c.execute("alter table projects add column tools_mode text not null default 'ps5'")
            c.executescript("""
                create table if not exists checkpoints (
                  id text primary key, project text not null references projects(id) on delete cascade,
                  label text not null, auto integer not null default 1,
                  created real not null, files_count integer not null default 0);
                create index if not exists project_checkpoints on checkpoints(project, created desc);
                create table if not exists approvals (
                  id text primary key,
                  owner text not null,
                  project text not null default '',
                  job text not null default '',
                  scope text not null,
                  action text not null,
                  summary text not null default '',
                  reason text not null default '',
                  payload text not null default '{}',
                  binding_hash text not null default '',
                  hard_confirm integer not null default 0,
                  status text not null default 'pending',
                  result text not null default '{}',
                  created real not null,
                  updated real not null
                );
                create index if not exists approvals_owner_status on approvals(owner, status, created);
            """)
            # A server crash cannot silently repeat writes. Queued/running/stopping become interrupted;
            # awaiting_approval keeps its pending approvals rows intact across refreshes and restarts.
            c.execute("update jobs set state='interrupted', error=? where state in ('queued','running','stopping')",
                      ("Mia a redémarré. Les fichiers sont conservés ; tu peux reprendre la demande.",))

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("pragma foreign_keys=on")
        try:
            with c:
                yield c
        finally:
            c.close()

    def project(self, owner, id):
        with self.connect() as c:
            row = c.execute("select * from projects where id=? and owner=?", (id, owner)).fetchone()
        if row is None:
            raise KeyError("projet introuvable")
        return dict(row)

    def projects(self, owner):
        with self.connect() as c:
            return [dict(r) for r in c.execute(
                "select id,name,created,updated,workspace_mode,tools_mode from projects where owner=? order by updated desc", (owner,))]

    def create(self, owner, name, workspace_mode: str = "ps5", tools_mode: str = "ps5"):
        mode = "bridge" if workspace_mode == "bridge" else "ps5"
        tmode = "bridge" if tools_mode == "bridge" else "ps5"
        id, now = str(uuid.uuid4()), time.time()
        with self.connect() as c:
            c.execute("begin immediate")
            if c.execute("select count(*) from projects where owner=?", (owner,)).fetchone()[0] >= 12:
                raise ValueError("12 projets maximum ; réutilise un projet existant")
            c.execute("insert into projects(id,owner,name,created,updated,token,workspace_mode,tools_mode) values(?,?,?,?,?,?,?,?)",
                      (id, owner, name, now, now, secrets.token_urlsafe(32), mode, tmode))
        self.work(id).mkdir(parents=True, mode=0o700)
        return self.project(owner, id)

    def set_workspace_mode(self, owner, id, workspace_mode: str | None = None, tools_mode: str | None = None):
        cur = self.project(owner, id)
        mode = ("bridge" if workspace_mode == "bridge" else "ps5") if workspace_mode is not None else cur.get("workspace_mode", "ps5")
        tmode = ("bridge" if tools_mode == "bridge" else "ps5") if tools_mode is not None else cur.get("tools_mode", "ps5")
        with self.connect() as c:
            c.execute("update projects set workspace_mode=?,tools_mode=?,updated=? where id=? and owner=?",
                      (mode, tmode, time.time(), id, owner))
        return self.project(owner, id)

    def work(self, id):
        # Identifiers come from owned database rows, never arbitrary request paths.
        return self.root / str(uuid.UUID(id)) / "work"

    def files(self, id):
        root = self.work(id)
        out = []
        for p in root.rglob("*"):
            if not p.is_file() or p.is_symlink():
                continue
            rel = str(p.relative_to(root))
            suf = p.suffix.lower()
            if suf in EXTENSIONS or (rel.startswith("assets/") and suf in ASSET_EXTENSIONS):
                out.append(rel)
        return sorted(out)

    def read(self, id, name):
        return checked_path(self.work(id), name).read_text(errors="replace")

    def read_bytes(self, id, name):
        return checked_path(self.work(id), name).read_bytes()

    def write(self, id, name, content):
        encoded = content.encode()
        if len(encoded) > FILE_LIMIT:
            raise ValueError("fichier trop long : découpe-le en plusieurs fichiers")
        root = self.work(id)
        path = checked_path(root, name)
        files = self.files(id)
        if name not in files and len(files) >= 100:
            raise ValueError("100 fichiers maximum")
        total = sum(checked_path(root, f).stat().st_size for f in files
                    if f != name and not f.startswith("vendor/") and not f.startswith("assets/"))
        if total + len(encoded) > PROJECT_LIMIT:
            raise ValueError("projet trop volumineux")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Hidden temporary paths are inaccessible to both the model and the preview.
        tmp = path.parent / (".write-" + secrets.token_hex(8))
        try:
            tmp.write_bytes(encoded)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def write_vendor(self, id, name, content: bytes):
        if not name.startswith("vendor/") or Path(name).suffix.lower() not in VENDOR_EXTENSIONS:
            raise ValueError("les bibliothèques doivent être enregistrées dans vendor/ (.js, .mjs, .css, .json, .svg)")
        if len(content) > VENDOR_FILE_LIMIT:
            raise ValueError("bibliothèque trop volumineuse (max 2 Mo)")
        root = self.work(id)
        path = checked_path(root, name)
        files = self.files(id)
        if name not in files and len(files) >= 100:
            raise ValueError("100 fichiers maximum")
        vendor_total = sum(checked_path(root, f).stat().st_size for f in files if f != name and f.startswith("vendor/"))
        if vendor_total + len(content) > VENDOR_TOTAL_LIMIT:
            raise ValueError("espace vendor/ plein (max 8 Mo)")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = path.parent / (".write-" + secrets.token_hex(8))
        try:
            tmp.write_bytes(content)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def write_asset(self, id, name: str, content: bytes):
        if not name.startswith("assets/") or Path(name).suffix.lower() not in ASSET_EXTENSIONS:
            raise ValueError("les assets doivent être enregistrés dans assets/ (.png, .jpg, .jpeg, .webp, .glb)")
        if len(content) > ASSET_FILE_LIMIT:
            raise ValueError("asset trop volumineux (max 10 Mo)")
        root = self.work(id)
        path = checked_path(root, name)
        files = self.files(id)
        if name not in files and len(files) >= 100:
            raise ValueError("100 fichiers maximum")
        asset_total = sum(checked_path(root, f).stat().st_size for f in files if f != name and f.startswith("assets/"))
        if asset_total + len(content) > ASSET_TOTAL_LIMIT:
            raise ValueError("espace assets/ plein (max 24 Mo)")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = path.parent / (".write-" + secrets.token_hex(8))
        try:
            tmp.write_bytes(content)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def plan(self, id) -> list[dict]:
        with self.connect() as c:
            row = c.execute("select plan from projects where id=?", (id,)).fetchone()
        if not row:
            return []
        try:
            data = json.loads(row[0] or "[]")
            return data if isinstance(data, list) else []
        except ValueError:
            return []

    def save_plan(self, id, tasks: list[dict]) -> list[dict]:
        if not isinstance(tasks, list) or len(tasks) > 30:
            raise ValueError("le plan doit contenir au maximum 30 tâches")
        cleaned = []
        for idx, item in enumerate(tasks, 1):
            if not isinstance(item, dict):
                raise ValueError("chaque tâche du plan doit être un objet")
            title = str(item.get("title") or "").strip()[:160]
            if not title:
                raise ValueError("chaque tâche doit avoir un titre")
            status = str(item.get("status") or "pending").strip().lower()
            if status not in PLAN_STATUSES:
                raise ValueError(f"statut de tâche invalide : {status}")
            tid = str(item.get("id") or idx).strip()[:32]
            note = str(item.get("note") or "").strip()[:240]
            entry = {"id": tid, "title": title, "status": status}
            if note:
                entry["note"] = note
            cleaned.append(entry)
        with self.connect() as c:
            c.execute("update projects set plan=?,updated=? where id=?",
                      (json.dumps(cleaned, ensure_ascii=False), time.time(), id))
        return cleaned

    def create_checkpoint(self, project: str, label: str, auto: bool = True, source_dir: Path | None = None) -> dict:
        cp_id = uuid.uuid4().hex[:12]
        now = time.time()
        clean_label = (label or "checkpoint").strip()[:120]
        src = source_dir if source_dir is not None else self.work(project)
        dest = self.root / project / "checkpoints" / cp_id
        shutil.copytree(src, dest, dirs_exist_ok=True, symlinks=False)
        files_count = sum(1 for p in dest.rglob("*") if p.is_file() and not p.is_symlink())
        with self.connect() as c:
            c.execute("insert into checkpoints(id,project,label,auto,created,files_count) values(?,?,?,?,?,?)",
                      (cp_id, project, clean_label, 1 if auto else 0, now, files_count))
            # Keep manual and automatic checkpoints in separate retention pools:
            # automatic checkpoints NEVER evict manual checkpoints.
            limit = 10 if auto else 20
            rows = c.execute(
                "select id from checkpoints where project=? and auto=? order by created desc",
                (project, 1 if auto else 0),
            ).fetchall()
            if len(rows) > limit:
                for row in rows[limit:]:
                    old_id = row["id"]
                    c.execute("delete from checkpoints where id=?", (old_id,))
                    shutil.rmtree(self.root / project / "checkpoints" / old_id, ignore_errors=True)
        return {"id": cp_id, "project": project, "label": clean_label, "auto": bool(auto),
                "created": now, "files_count": files_count}

    def checkpoints(self, project: str) -> list[dict]:
        with self.connect() as c:
            rows = c.execute(
                "select id,project,label,auto,created,files_count from checkpoints where project=? order by created desc",
                (project,)).fetchall()
        return [dict(r) | {"auto": bool(r["auto"])} for r in rows]

    def restore_checkpoint(self, owner: str, project: str, cp_id: str) -> dict:
        self.project(owner, project)
        if any(j["state"] in {"queued", "running", "stopping"} for j in self.jobs(project)):
            raise ValueError("arrête la tâche avant de restaurer un checkpoint")
        with self.connect() as c:
            row = c.execute("select * from checkpoints where id=? and project=?", (cp_id, project)).fetchone()
        if row is None:
            raise KeyError("checkpoint introuvable")
        source = self.root / project / "checkpoints" / cp_id
        if not source.is_dir():
            raise ValueError("données du checkpoint indisponibles")
        current = self.work(project)
        saved = current.with_name("restored-from")
        if saved.exists():
            shutil.rmtree(saved)
        os.replace(current, saved)
        try:
            shutil.copytree(source, current)
        except BaseException:
            if current.exists():
                shutil.rmtree(current)
            os.replace(saved, current)
            raise
        self.save_history(project, [])
        return dict(row) | {"auto": bool(row["auto"])}

    def history(self, id):
        with self.connect() as c:
            row = c.execute("select history from projects where id=?", (id,)).fetchone()
        return json.loads(row[0])

    def save_history(self, id, messages):
        with self.connect() as c:
            c.execute("update projects set history=?,updated=? where id=?",
                      (json.dumps(messages, ensure_ascii=False), time.time(), id))

    def notes(self, id, notes):
        if len(notes) > NOTES_LIMIT:
            raise ValueError(f"mémoire limitée à {NOTES_LIMIT} caractères")
        with self.connect() as c:
            c.execute("update projects set notes=?,updated=? where id=?", (notes, time.time(), id))

    def job(self, id):
        with self.connect() as c:
            row = c.execute("select * from jobs where id=?", (id,)).fetchone()
        if row is None:
            raise KeyError("tâche introuvable")
        job = dict(row)
        job["events"], job["usage"] = json.loads(job["events"]), json.loads(job["usage"])
        job["verify"] = bool(job.get("verify", 0))
        return job

    def jobs(self, project, details=True):
        with self.connect() as c:
            if not details:
                rows = c.execute("""select id,project,state,prompt,model,reflection,verify,created,updated,
                                    answer,usage,error,events from jobs where project=? order by created""", (project,)).fetchall()
                return [dict(r) | {"verify": bool(r["verify"]),
                                   "events": [e for e in json.loads(r["events"]) if e["name"] in {"direction", "verify", "loop", "autonomy_continue"}],
                                   "usage": json.loads(r["usage"])} for r in rows]
            ids = [r[0] for r in c.execute("select id from jobs where project=? order by created", (project,))]
        return [self.job(id) for id in ids]

    def pending(self, project):
        with self.connect() as c:
            return [dict(r) for r in c.execute("""select i.id,i.prompt,i.created from inbox i
                join jobs j on j.id=i.job where j.project=? and i.consumed=0 order by i.created,i.id""", (project,))]

    def enqueue(self, owner, project, prompt):
        self.project(owner, project)
        with self.connect() as c:
            c.execute("begin immediate")
            job = c.execute("select id,state from jobs where project=? and state in ('queued','running','awaiting_approval','stopping')",
                            (project,)).fetchone()
            if job is None:
                return None
            if job["state"] == "stopping":
                raise ValueError("arrêt en cours ; attends la fin avant de reprendre")
            if c.execute("""select count(*) from inbox i join jobs j on j.id=i.job
                            where j.project=? and i.consumed=0""", (project,)).fetchone()[0] >= 8:
                raise ValueError("8 précisions en attente maximum")
            c.execute("insert into inbox(id,job,prompt,created) values(?,?,?,?)",
                      (str(uuid.uuid4()), job["id"], prompt, time.time()))
            return job["id"]

    def consume(self, project, messages):
        # Persist the instruction in history atomically with its acknowledgement.
        with self.connect() as c:
            c.execute("begin immediate")
            rows = c.execute("""select i.id,i.prompt from inbox i join jobs j on j.id=i.job
                              where j.project=? and i.consumed=0 order by i.created,i.id""", (project,)).fetchall()
            additions = [{"role": "user", "content": r["prompt"]} for r in rows]
            if rows:
                c.execute("update projects set history=?,updated=? where id=?",
                          (json.dumps(messages + additions, ensure_ascii=False), time.time(), project))
                c.executemany("update inbox set consumed=1 where id=?", [(r["id"],) for r in rows])
        messages.extend(additions)
        return [r["prompt"] for r in rows]

    def discard_pending(self, project):
        with self.connect() as c:
            c.execute("""update inbox set consumed=2 where consumed=0 and job in
                         (select id from jobs where project=?)""", (project,))

    def start(self, owner, project, prompt, model, reflection, verify: bool = False):
        self.project(owner, project)
        owned_ids = [p["id"] for p in self.projects(owner)]
        used = sum(p.stat().st_size for id in owned_ids for p in (self.root/id).rglob("*")
                   if p.is_file() and not p.is_symlink())
        if used + PROJECT_LIMIT * 2 > 256_000_000 or shutil.disk_usage(self.root).free < 512 * 1024 * 1024:
            raise ValueError("espace de projets plein : télécharge et supprime un ancien projet")
        id, now = str(uuid.uuid4()), time.time()
        with self.connect() as c:
            c.execute("begin immediate")
            if c.execute("""select count(*) from jobs j join projects p on p.id=j.project
                         where p.owner=? and j.state in ('queued','running','awaiting_approval','stopping')""", (owner,)).fetchone()[0]:
                raise ValueError("une tâche mia.gent est déjà en cours")
            if c.execute("select count(*) from jobs where state in ('queued','running','awaiting_approval','stopping')").fetchone()[0] >= 8:
                raise ValueError("mia.gent est occupé ; réessaie dans un instant")
            if c.execute("select count(*) from jobs where project=?", (project,)).fetchone()[0] >= 40:
                raise ValueError("40 versions maximum dans ce projet")
            c.execute("""insert into jobs(id,project,state,prompt,model,reflection,verify,created,updated)
                         values(?,?,'queued',?,?,?,?,?,?)""", (id, project, prompt, model, reflection, 1 if verify else 0, now, now))
        self.snapshot(project, id, "before")
        return self.job(id)

    def update_job(self, id, **change):
        allowed = {"state", "answer", "events", "usage", "error"}
        assert set(change) <= allowed
        values = {k: json.dumps(v, ensure_ascii=False) if k in {"events", "usage"} else v for k, v in change.items()}
        values["updated"] = time.time()
        with self.connect() as c:
            c.execute("update jobs set " + ",".join(k + "=?" for k in values) + " where id=?",
                      (*values.values(), id))

    def snapshot(self, project, job, stage):
        destination = self.root / project / "versions" / job / stage
        shutil.copytree(self.work(project), destination, dirs_exist_ok=True, symlinks=False)

    def restore(self, owner, project, job, stage="before"):
        if stage not in {"before", "after"}:
            raise ValueError("version invalide")
        self.project(owner, project)
        if self.job(job)["project"] != project:
            raise KeyError("version introuvable")
        if any(j["state"] in {"queued", "running", "stopping"} for j in self.jobs(project)):
            raise ValueError("arrête la tâche avant de restaurer une version")
        source = self.root / project / "versions" / job / stage
        if not source.is_dir():
            raise ValueError("version indisponible")
        current = self.work(project)
        # Preserve the current work too: restoration itself is reversible.
        saved = current.with_name("restored-from")
        if saved.exists():
            shutil.rmtree(saved)
        os.replace(current, saved)
        try:
            shutil.copytree(source, current)
        except BaseException:
            if current.exists():
                shutil.rmtree(current)
            os.replace(saved, current)
            raise
        self.save_history(project, [])  # earlier tool results no longer describe these files
        self.notes(project, "")

    def create_approval(
        self,
        *,
        approval_id: str | None = None,
        owner: str,
        project: str = "",
        job: str = "",
        scope: str,
        action: str,
        summary: str = "",
        reason: str = "",
        payload: dict | None = None,
        binding_hash: str = "",
        hard_confirm: bool = False,
    ) -> dict:
        aid = approval_id or uuid.uuid4().hex[:16]
        now = time.time()
        with self.connect() as c:
            c.execute(
                "insert into approvals(id,owner,project,job,scope,action,summary,reason,payload,binding_hash,hard_confirm,status,result,created,updated) "
                "values(?,?,?,?,?,?,?,?,?,?,?,'pending','{}',?,?)",
                (
                    aid, owner, project or "", job or "", scope, action,
                    summary[:240], reason[:400], json.dumps(payload or {}, ensure_ascii=False),
                    binding_hash, 1 if hard_confirm else 0, now, now,
                ),
            )
        return self.get_approval(owner, aid)  # type: ignore[return-value]

    def _approval_row(self, row) -> dict:
        d = dict(row)
        d["hard_confirm"] = bool(d.get("hard_confirm", 0))
        try:
            d["payload"] = json.loads(d.get("payload") or "{}")
        except ValueError:
            d["payload"] = {}
        try:
            d["result"] = json.loads(d.get("result") or "{}")
        except ValueError:
            d["result"] = {}
        return d

    def get_approval(self, owner: str, approval_id: str) -> dict | None:
        with self.connect() as c:
            row = c.execute("select * from approvals where id=? and owner=?", (approval_id, owner)).fetchone()
        return self._approval_row(row) if row is not None else None

    def pending_approvals(self, owner: str, *, project: str | None = None, job: str | None = None) -> list[dict]:
        clauses = ["owner=?", "status='pending'"]
        params: list = [owner]
        if project is not None:
            clauses.append("(project=? or project='')")
            params.append(project)
        if job is not None:
            clauses.append("job=?")
            params.append(job)
        sql = "select * from approvals where " + " and ".join(clauses) + " order by created asc"
        with self.connect() as c:
            rows = c.execute(sql, params).fetchall()
        return [self._approval_row(r) for r in rows]

    def list_job_approvals(self, owner: str, job_id: str) -> list[dict]:
        with self.connect() as c:
            rows = c.execute(
                "select * from approvals where owner=? and job=? order by created asc",
                (owner, job_id),
            ).fetchall()
        return [self._approval_row(r) for r in rows]

    def resolve_approval(self, owner: str, approval_id: str, status: str, result: dict | None = None) -> dict | None:
        assert status in {"approved", "denied", "expired"}
        now = time.time()
        with self.connect() as c:
            c.execute(
                "update approvals set status=?, result=?, updated=? where id=? and owner=?",
                (status, json.dumps(result or {}, ensure_ascii=False), now, approval_id, owner),
            )
        return self.get_approval(owner, approval_id)

    def expire_stale_approvals(self, max_age_s: float = 1800.0) -> int:
        cutoff = time.time() - max_age_s
        now = time.time()
        with self.connect() as c:
            cur = c.execute(
                "update approvals set status='expired', updated=? where status='pending' and created < ?",
                (now, cutoff),
            )
            return cur.rowcount

    def token_project(self, id, token):
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise KeyError("aperçu introuvable")
        with self.connect() as c:
            row = c.execute("select * from projects where id=?", (id,)).fetchone()
        if row is None or not secrets.compare_digest(row["token"], token):
            raise KeyError("aperçu introuvable")
        return dict(row)
