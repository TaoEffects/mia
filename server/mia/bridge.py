"""Mia.bridge — secure per-account local Mac/Windows workspace bridge.

Reuses the exact outbound-worker pattern of blender.py:
- Zero inbound ports on the user's Mac or Windows machine.
- Pairing via 43-char Bearer token (SHA-256 stored) + per-request HMAC-SHA256 signature with timestamp anti-replay.
- Configurable per-device permissions (write auto/ask, exec ask/deny, binary allowlist).
- Explicit user approval workflow for sensitive local actions (commands, writes when ask-mode, deletes).
"""
import asyncio
import hashlib
import hmac
import io
import json
import secrets
import time
import urllib.parse
import uuid
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .auth import current_user
from . import permissions as permissions_mod

router = APIRouter(prefix="/api/agent/bridge")

BRIDGE_VERSION = "2.1.0"
PAIR_CODE_TTL_S = 600
PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_PAIR_ATTEMPTS: dict[str, list[float]] = defaultdict(list)

DEFAULT_ALLOWED_BINS = ["node", "npm", "npx", "python3", "python", "pytest", "pip", "pip3", "uv", "git", "blender"]
DEFAULT_PERMISSIONS = {
    "allow_write": "auto",   # "auto" (within authorized folder) | "ask"
    "allow_exec": "ask",     # "ask" (explicit confirmation) | "deny"
    "allow_delete": "ask",   # "ask" | "deny"
    "allowed_bins": DEFAULT_ALLOWED_BINS,
}
ONLINE_WINDOW_S = 25
APPROVAL_TIMEOUT_S = 300
EXEC_TIMEOUT_S = 180
REPLAY_WINDOW_S = 90


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PermissionsBody(Data):
    allow_write: Literal["auto", "ask"] = "auto"
    allow_exec: Literal["ask", "deny"] = "ask"
    allow_delete: Literal["ask", "deny"] = "ask"
    allowed_bins: list[str] = Field(default_factory=lambda: list(DEFAULT_ALLOWED_BINS), max_length=24)


class HelloBody(Data):
    device_name: str = Field(default="", max_length=80)
    os_name: str = Field(default="", max_length=40)
    root_label: str = Field(default="", max_length=120)
    capabilities: list[str] = Field(default_factory=list, max_length=24)


class FailureBody(Data):
    error: str = Field(min_length=1, max_length=600)


class PairExchangeBody(Data):
    code: str = Field(min_length=4, max_length=16)
    device_name: str = Field(default="", max_length=80)
    os_name: str = Field(default="", max_length=40)
    root_label: str = Field(default="", max_length=120)
    capabilities: list[str] = Field(default_factory=list, max_length=24)


def init(store):
    with store.connect() as c:
        c.executescript("""
            create table if not exists bridge_devices (
                owner text primary key,
                token_hash text not null unique,
                secret text not null,
                device_name text not null default '',
                os_name text not null default '',
                root_label text not null default '',
                permissions text not null default '{}',
                capabilities text not null default '[]',
                seen real not null default 0
            );
            create table if not exists bridge_pairing_codes (
                code text primary key,
                owner text not null,
                expires real not null,
                used integer not null default 0
            );
            create table if not exists bridge_jobs (
                id text primary key,
                owner text not null,
                project text not null default '',
                action text not null,
                payload text not null default '{}',
                status text not null,
                requires_approval integer not null default 0,
                summary text not null default '',
                result text not null default '{}',
                error text not null default '',
                created real not null,
                updated real not null
            );
            create index if not exists bridge_jobs_owner on bridge_jobs(owner, status, created);
            update bridge_jobs set status='failed', error='Mia a redémarré pendant l''action locale.'
                where status in ('pending_approval', 'queued', 'running');
        """)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def sign_request(secret: str, ts: str, method: str, path: str, body_bytes: bytes) -> str:
    body_hash = hashlib.sha256(body_bytes).hexdigest()
    msg = f"{ts}\n{method.upper()}\n{path}\n{body_hash}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def _parse_permissions(raw: str | None) -> dict:
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        data = {}
    out = dict(DEFAULT_PERMISSIONS)
    if data.get("allow_write") in {"auto", "ask"}:
        out["allow_write"] = data["allow_write"]
    if data.get("allow_exec") in {"ask", "deny"}:
        out["allow_exec"] = data["allow_exec"]
    if data.get("allow_delete") in {"ask", "deny"}:
        out["allow_delete"] = data["allow_delete"]
    bins = data.get("allowed_bins")
    if isinstance(bins, list):
        clean = [str(b).strip()[:32] for b in bins if isinstance(b, str) and b.strip() and "/" not in b and "\\" not in b]
        out["allowed_bins"] = clean[:24]
    return out


async def _auth_worker(request: Request, c) -> tuple[str, dict]:
    """Authenticate worker via Bearer token + per-request HMAC-SHA256 anti-replay signature."""
    header = request.headers.get("authorization", "")
    token = header.removeprefix("Bearer ")
    if not header.startswith("Bearer ") or len(token) != 43:
        raise HTTPException(401, "Mia.bridge non jumelé")
    row = c.execute("select * from bridge_devices where token_hash=?", (_digest(token),)).fetchone()
    if not row:
        raise HTTPException(401, "jumelage Mia.bridge révoqué")
    ts_raw = request.headers.get("x-mia-bridge-ts", "")
    sig = request.headers.get("x-mia-bridge-sig", "")
    try:
        ts_val = float(ts_raw)
    except ValueError:
        raise HTTPException(401, "horodatage de signature invalide") from None
    if abs(time.time() - ts_val) > REPLAY_WINDOW_S:
        raise HTTPException(401, "requête expirée (vérifie l'horloge du Mac/PC)")
    body_bytes = await request.body()
    expected = sign_request(row["secret"], ts_raw, request.method, request.url.path, body_bytes)
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(401, "signature HMAC invalide")
    owner = row["owner"]
    user = request.app.state.store.user_by_id(owner)
    if not user or not user["active"] or user["must_change_password"]:
        raise HTTPException(403, "compte indisponible")
    return owner, dict(row)


def device_status(store, owner: str) -> dict:
    with store.connect() as c:
        row = c.execute("select * from bridge_devices where owner=?", (owner,)).fetchone()
        pending = c.execute(
            "select id, project, action, summary, payload, created from bridge_jobs "
            "where owner=? and status='pending_approval' order by created asc",
            (owner,),
        ).fetchall()
    if not row:
        return {
            "paired": False,
            "online": False,
            "device_name": "",
            "os_name": "",
            "root_label": "",
            "capabilities": [],
            "permissions": dict(DEFAULT_PERMISSIONS),
            "pending_approvals": [],
        }
    return {
        "paired": True,
        "online": bool(row["seen"] > time.time() - ONLINE_WINDOW_S),
        "device_name": row["device_name"],
        "os_name": row["os_name"],
        "root_label": row["root_label"],
        "capabilities": json.loads(row["capabilities"] or "[]"),
        "permissions": _parse_permissions(row["permissions"]),
        "pending_approvals": [
            {
                "id": p["id"],
                "project": p["project"],
                "action": p["action"],
                "summary": p["summary"],
                "payload": json.loads(p["payload"] or "{}"),
                "created": p["created"],
            }
            for p in pending
        ],
    }


def _needs_approval(action: str, perms: dict, permission_level: str = "ask") -> tuple[bool, str | None]:
    """Return (requires_approval, deny_reason) using centralized permissions.evaluate."""
    dec = permissions_mod.evaluate(permission_level, "bridge", action, bridge_perms=perms)
    if dec.decision == "deny":
        return False, dec.reason
    return dec.decision == "confirm", None


async def run_bridge_action(
    store,
    owner: str,
    project: str,
    action: str,
    payload: dict,
    *,
    summary: str = "",
    on_approval_wait=None,
    on_approval_done=None,
    permission_level: str | None = None,
    job_id_ctx: str = "",
    state=None,
) -> dict:
    """Enqueue an action on the user's paired local Mia.bridge worker and wait for approval + result."""
    st = device_status(store, owner)
    if not st["paired"]:
        return {"error": "Aucun appareil Mia.bridge jumelé. Ouvre le menu Mia.bridge pour jumeler ton Mac/PC."}
    if not st["online"]:
        return {"error": "Ton appareil Mia.bridge est hors ligne. Lance Mia Bridge sur ton Mac/PC puis réessaie."}

    perms = st["permissions"]
    eff_level = permission_level
    if eff_level is None and state is not None:
        eff_level = state.store.get_settings(owner).get("permission_level", "ask")
    eff_level = permissions_mod.normalize_level(eff_level)

    needs_approval, deny_reason = _needs_approval(action, perms, eff_level)
    if deny_reason:
        return {"error": deny_reason, "permission_denied": True}

    job_id = uuid.uuid4().hex
    now = time.time()
    initial_status = "pending_approval" if needs_approval else "queued"
    job_payload = {**payload, "_allowed_bins": perms.get("allowed_bins", DEFAULT_ALLOWED_BINS)}
    with store.connect() as c:
        c.execute(
            "insert into bridge_jobs(id,owner,project,action,payload,status,requires_approval,summary,created,updated) "
            "values(?,?,?,?,?,?,?,?,?,?)",
            (job_id, owner, project, action, json.dumps(job_payload, ensure_ascii=False),
             initial_status, 1 if needs_approval else 0, summary[:240], now, now),
        )

    if needs_approval:
        store.create_approval(
            approval_id=job_id,
            owner=owner,
            project=project,
            job=job_id_ctx,
            scope="bridge",
            action=action,
            summary=summary or action,
            reason=f"Approbation locale Mia.bridge requise ({action}).",
            payload={**payload, "bridge_job_id": job_id},
            hard_confirm=(action == "restore_checkpoint"),
        )
        if on_approval_wait:
            on_approval_wait(job_id, summary)

    deadline = time.monotonic() + (APPROVAL_TIMEOUT_S if needs_approval else EXEC_TIMEOUT_S)
    try:
        while time.monotonic() < deadline:
            await asyncio.sleep(0.35)
            with store.connect() as c:
                row = c.execute("select status, result, error from bridge_jobs where id=?", (job_id,)).fetchone()
            if not row:
                return {"error": "action Mia.bridge introuvable"}
            status = row["status"]
            if status == "done":
                if needs_approval:
                    store.resolve_approval(owner, job_id, "approved", {"ok": True})
                    if on_approval_done:
                        on_approval_done(job_id, "done")
                try:
                    out = json.loads(row["result"] or "{}")
                    if isinstance(out, dict):
                        out.setdefault("executed_on", "bridge")
                    return out
                except ValueError:
                    return {"ok": True, "executed_on": "bridge"}
            if status == "denied":
                if needs_approval:
                    store.resolve_approval(owner, job_id, "denied", {"denied": True})
                    if on_approval_done:
                        on_approval_done(job_id, "denied")
                return {"error": "Action refusée par l'utilisateur sur Mia.bridge.", "denied": True, "executed_on": "bridge"}
            if status == "cancelled":
                if needs_approval:
                    store.resolve_approval(owner, job_id, "denied", {"cancelled": True})
                return {"error": "Action annulée par l'utilisateur.", "cancelled": True, "executed_on": "bridge"}
            if status == "failed":
                if needs_approval:
                    store.resolve_approval(owner, job_id, "approved", {"ok": False})
                    if on_approval_done:
                        on_approval_done(job_id, "failed")
                return {"error": row["error"] or "L'action locale Mia.bridge a échoué.", "executed_on": "bridge"}
        with store.connect() as c:
            c.execute("update bridge_jobs set status='failed', error='Délai dépassé.', updated=? where id=?", (time.time(), job_id))
        if needs_approval:
            store.resolve_approval(owner, job_id, "expired", {"error": "Délai dépassé."})
            if on_approval_done:
                on_approval_done(job_id, "expired")
        return {"error": "Délai dépassé en attendant Mia.bridge (approbation ou exécution).", "executed_on": "bridge"}
    except asyncio.CancelledError:
        with store.connect() as c:
            c.execute(
                "update bridge_jobs set status='cancelled', error='Tâche arrêtée.', updated=? "
                "where id=? and status in ('pending_approval','queued','running')",
                (time.time(), job_id),
            )
        if needs_approval:
            store.resolve_approval(owner, job_id, "denied", {"cancelled": True})
        raise


def _bridge_dist_dir() -> Path | None:
    """Locate prebuilt Mia Bridge desktop packages (repo or PS5 /srv/mia-app)."""
    candidates = [
        Path(__file__).resolve().parents[2] / "deploy" / "mia-bridge" / "dist",
        Path("/srv/mia-app/deploy/mia-bridge/dist"),
    ]
    for d in candidates:
        if d.is_dir():
            return d
    return None


@router.get("/discover")
def discover():
    """Lightweight LAN discovery endpoint (no user data)."""
    return {"app": "mia", "bridge_version": BRIDGE_VERSION}


@router.get("")
def status(request: Request, user=Depends(current_user)):
    store = request.app.state.agent_store
    st = device_status(store, user["id"])
    dist = _bridge_dist_dir()
    st["bridge_version"] = BRIDGE_VERSION
    st["downloads"] = {
        "macos": bool(dist and (dist / "MiaBridge-macOS.zip").is_file()),
        "windows": bool(dist and (dist / "MiaBridge-Windows.zip").is_file()),
    }
    return st


@router.post("/pairing-code")
def create_pairing_code(request: Request, user=Depends(current_user)):
    """Generate a 6-character temporary pairing code + miabridge:// deep-link (10 min TTL)."""
    store = request.app.state.agent_store
    raw = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(6))
    display = f"{raw[:3]}-{raw[3:]}"
    expires = time.time() + PAIR_CODE_TTL_S
    with store.connect() as c:
        c.execute("delete from bridge_pairing_codes where owner=? or expires < ?", (user["id"], time.time()))
        c.execute(
            "insert into bridge_pairing_codes(code, owner, expires, used) values(?,?,?,0)",
            (raw, user["id"], expires),
        )
    server_url = str(request.base_url).rstrip("/")
    deep_link = f"miabridge://pair?server={urllib.parse.quote(server_url, safe='')}&code={display}"
    return {"code": display, "expires_in": PAIR_CODE_TTL_S, "server_url": server_url, "deep_link": deep_link}


@router.post("/pair/exchange")
def exchange_pairing_code(body: PairExchangeBody, request: Request):
    """Exchange a 6-char temporary code for permanent Bearer token + HMAC secret."""
    client_ip = request.client.host if request.client else "unknown"
    now = time.time()
    recent = [t for t in _PAIR_ATTEMPTS[client_ip] if now - t < 300]
    if len(recent) >= 12:
        raise HTTPException(429, "Trop de tentatives d'appairage. Réessaie dans quelques minutes.")
    recent.append(now)
    _PAIR_ATTEMPTS[client_ip] = recent

    normalized = "".join(ch for ch in body.code.upper() if ch.isalnum())
    if len(normalized) != 6:
        raise HTTPException(400, "Code d'appairage invalide (6 caractères attendus).")

    store = request.app.state.agent_store
    with store.connect() as c:
        row = c.execute(
            "select code, owner, expires, used from bridge_pairing_codes where code=?",
            (normalized,),
        ).fetchone()
        if not row or row["used"] or row["expires"] < now:
            raise HTTPException(400, "Code expiré ou invalide. Génère un nouveau code dans Mia.")
        user = request.app.state.store.user_by_id(row["owner"])
        if not user or not user["active"] or user["must_change_password"]:
            raise HTTPException(403, "Compte indisponible.")
        c.execute("update bridge_pairing_codes set used=1 where code=?", (normalized,))
        token = secrets.token_urlsafe(32)
        secret = secrets.token_urlsafe(32)
        perms = dict(DEFAULT_PERMISSIONS)
        if body.os_name.lower().startswith("windows"):
            perms["allow_exec"] = "deny"
        c.execute(
            "insert into bridge_devices(owner, token_hash, secret, device_name, os_name, root_label, capabilities, permissions, seen) "
            "values(?,?,?,?,?,?,?,?,?) "
            "on conflict(owner) do update set token_hash=excluded.token_hash, secret=excluded.secret, "
            "device_name=excluded.device_name, os_name=excluded.os_name, root_label=excluded.root_label, "
            "capabilities=excluded.capabilities, permissions=excluded.permissions, seen=excluded.seen",
            (
                row["owner"], _digest(token), secret,
                body.device_name[:80], body.os_name[:40], body.root_label[:120],
                json.dumps(body.capabilities[:24], ensure_ascii=False),
                json.dumps(perms, ensure_ascii=False), now,
            ),
        )
    return {
        "token": token,
        "secret": secret,
        "user_name": user["display_name"] or user["name"],
        "permissions": perms,
        "bridge_version": BRIDGE_VERSION,
    }


@router.get("/download/{platform}")
def download_app(platform: Literal["macos", "windows"], request: Request, user=Depends(current_user)):
    dist = _bridge_dist_dir()
    filename = "MiaBridge-macOS.zip" if platform == "macos" else "MiaBridge-Windows.zip"
    if not dist or not (dist / filename).is_file():
        raise HTTPException(404, f"Paquet {filename} non généré sur ce serveur.")
    return FileResponse(
        dist / filename,
        media_type="application/zip",
        filename=filename,
        headers={"Cache-Control": "no-store"},
    )


@router.post("/pair")
def pair(request: Request, user=Depends(current_user)):
    store = request.app.state.agent_store
    token = secrets.token_urlsafe(32)
    secret = secrets.token_urlsafe(32)
    with store.connect() as c:
        c.execute(
            "insert into bridge_devices(owner, token_hash, secret, permissions, seen) values(?,?,?,?,0) "
            "on conflict(owner) do update set token_hash=excluded.token_hash, secret=excluded.secret, seen=0",
            (user["id"], _digest(token), secret, json.dumps(DEFAULT_PERMISSIONS)),
        )
    return {"token": token, "secret": secret}


@router.delete("/pair")
def unpair(request: Request, user=Depends(current_user)):
    store = request.app.state.agent_store
    with store.connect() as c:
        c.execute("delete from bridge_devices where owner=?", (user["id"],))
        c.execute("delete from bridge_pairing_codes where owner=?", (user["id"],))
        c.execute("update bridge_jobs set status='denied', error='Jumelage révoqué.', updated=? "
                  "where owner=? and status in ('pending_approval','queued')", (time.time(), user["id"]))
    return {"ok": True}


@router.put("/permissions")
def update_permissions(body: PermissionsBody, request: Request, user=Depends(current_user)):
    store = request.app.state.agent_store
    perms = _parse_permissions(body.model_dump_json())
    with store.connect() as c:
        cur = c.execute("update bridge_devices set permissions=? where owner=?",
                        (json.dumps(perms, ensure_ascii=False), user["id"]))
        if cur.rowcount == 0:
            raise HTTPException(404, "aucun appareil Mia.bridge jumelé")
    return {"permissions": perms}


@router.post("/jobs/{id}/approve")
def approve_job(id: str, request: Request, user=Depends(current_user)):
    store = request.app.state.agent_store
    with store.connect() as c:
        cur = c.execute(
            "update bridge_jobs set status='queued', updated=? where id=? and owner=? and status='pending_approval'",
            (time.time(), id, user["id"]),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "demande d'approbation introuvable ou déjà traitée")
    item = store.get_approval(user["id"], id)
    if item:
        store.resolve_approval(user["id"], id, "approved", {"ok": True})
        if item.get("job"):
            request.app.state.agent_runner.notify_approval(item["job"])
    return {"ok": True, "status": "queued"}


@router.post("/jobs/{id}/deny")
def deny_job(id: str, request: Request, user=Depends(current_user)):
    store = request.app.state.agent_store
    with store.connect() as c:
        cur = c.execute(
            "update bridge_jobs set status='denied', error='Refusé par l''utilisateur.', updated=? "
            "where id=? and owner=? and status='pending_approval'",
            (time.time(), id, user["id"]),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "demande d'approbation introuvable ou déjà traitée")
    item = store.get_approval(user["id"], id)
    if item:
        store.resolve_approval(user["id"], id, "denied", {"denied": True})
        if item.get("job"):
            request.app.state.agent_runner.notify_approval(item["job"])
    return {"ok": True, "status": "denied"}


@router.post("/jobs/{id}/cancel")
def cancel_job(id: str, request: Request, user=Depends(current_user)):
    store = request.app.state.agent_store
    with store.connect() as c:
        cur = c.execute(
            "update bridge_jobs set status='cancelled', error='Annulé par l''utilisateur.', updated=? "
            "where id=? and owner=? and status in ('pending_approval','queued','running')",
            (time.time(), id, user["id"]),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "tâche Mia.bridge introuvable ou déjà terminée")
    return {"ok": True, "status": "cancelled"}


@router.get("/launcher")
def launcher(request: Request, user=Depends(current_user)):
    folder = Path(__file__).parent / "bridge_worker"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname in ("mia_bridge.py", "LISEZ-MOI.txt"):
            p = folder / fname
            if p.is_file():
                zf.write(p, f"mia-bridge/{fname}")
    return Response(
        buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="mia-bridge.zip"', "Cache-Control": "no-store"},
    )


@router.post("/worker/hello")
async def worker_hello(body: HelloBody, request: Request):
    store = request.app.state.agent_store
    with store.connect() as c:
        owner, dev = await _auth_worker(request, c)
        perms = _parse_permissions(dev.get("permissions"))
        # Security: on Windows (no OS Seatbelt sandbox), disable local command execution by default on first connect.
        if body.os_name.lower().startswith("windows") and not dev.get("os_name"):
            perms["allow_exec"] = "deny"
        c.execute(
            "update bridge_devices set device_name=?, os_name=?, root_label=?, capabilities=?, permissions=?, seen=? where owner=?",
            (body.device_name[:80], body.os_name[:40], body.root_label[:120],
             json.dumps(body.capabilities[:24], ensure_ascii=False),
             json.dumps(perms, ensure_ascii=False), time.time(), owner),
        )
    browser_vis = bool(request.app.state.store.get_settings(owner).get("browser_visible", False))
    return {"ok": True, "permissions": perms, "browser_visible": browser_vis, "bridge_version": BRIDGE_VERSION}


@router.get("/worker/info")
async def worker_info(request: Request):
    store = request.app.state.agent_store
    with store.connect() as c:
        owner, dev = await _auth_worker(request, c)
        user = request.app.state.store.user_by_id(owner)
    browser_vis = bool(request.app.state.store.get_settings(owner).get("browser_visible", False))
    return {
        "ok": True,
        "user_name": (user["display_name"] or user["name"]) if user else "",
        "permissions": _parse_permissions(dev.get("permissions")),
        "browser_visible": browser_vis,
        "bridge_version": BRIDGE_VERSION,
    }


@router.post("/worker/cancelled")
async def worker_cancelled(request: Request):
    """Return IDs of running local jobs cancelled by the server or user so the worker can stop subprocesses."""
    store = request.app.state.agent_store
    with store.connect() as c:
        owner, _ = await _auth_worker(request, c)
        rows = c.execute(
            "select id from bridge_jobs where owner=? and status='cancelled' and updated > ?",
            (owner, time.time() - 120),
        ).fetchall()
    return {"cancelled": [r["id"] for r in rows]}


@router.post("/worker/next")
async def worker_next(request: Request):
    store = request.app.state.agent_store
    with store.connect() as c:
        owner, _ = await _auth_worker(request, c)
        now = time.time()
        c.execute("update bridge_devices set seen=? where owner=?", (now, owner))
        row = c.execute(
            "select id, action, payload from bridge_jobs where owner=? and status='queued' order by created asc limit 1",
            (owner,),
        ).fetchone()
        if not row:
            return None
        c.execute("update bridge_jobs set status='running', updated=? where id=?", (now, row["id"]))
    return {"id": row["id"], "action": row["action"], "payload": json.loads(row["payload"] or "{}")}


@router.post("/worker/{id}/result")
async def worker_result(id: str, request: Request):
    store = request.app.state.agent_store
    raw = await request.body()
    if len(raw) > 6 * 1024 * 1024:
        raise HTTPException(413, "résultat trop volumineux")
    try:
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "résultat JSON invalide") from None
    with store.connect() as c:
        owner, _ = await _auth_worker(request, c)
        cur = c.execute(
            "update bridge_jobs set status='done', result=?, updated=? where id=? and owner=? and status='running'",
            (json.dumps(parsed, ensure_ascii=False), time.time(), id, owner),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "tâche Mia.bridge introuvable")
    return {"ok": True}


@router.post("/worker/{id}/failure")
async def worker_failure(id: str, body: FailureBody, request: Request):
    store = request.app.state.agent_store
    with store.connect() as c:
        owner, _ = await _auth_worker(request, c)
        c.execute(
            "update bridge_jobs set status='failed', error=?, updated=? where id=? and owner=? and status='running'",
            (body.error[:600], time.time(), id, owner),
        )
    return {"ok": True}
