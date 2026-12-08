"""Owned project API and read-only, capability-scoped sandbox previews."""
import json
import io
import mimetypes
import re
import shutil
import unicodedata
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .auth import current_user
from .family import DEFAULT_ENGINE
from .agent_libs import available_preinstalled
from .agent_runner import ACTIVE, REFLECTION, SYSTEM, build_resume_prompt, compact, estimate
from .agent_store import checked_path

router = APIRouter(prefix="/api/agent")


def access(request, user):
    state = request.app.state
    if not state.store.get_settings(user["id"]).get("agent_enabled", False):
        raise HTTPException(403, "Active mia.gent dans tes paramètres.")
    return state, state.agent_store


def owned(store, user, id):
    try:
        return store.project(user["id"], id)
    except KeyError:
        raise HTTPException(404, "projet introuvable") from None


def models_for(state, user):
    p = state.family.for_user(user)
    return [state.family.models[id] for id in dict.fromkeys(p.models + p.extra_models)
            if state.family.models[id].kind == "text"]


def system_telemetry() -> dict:
    """Read live available RAM, zram physical usage, disk swap, and APU temperature on Linux/PS5."""
    ram_avail_gb = None
    ram_avail_mb = None
    ram_total_gb = None
    zram_phys_mb = None
    zram_data_mb = None
    disk_swap_used_mb = None
    disk_swap_total_mb = None
    apu_temp_c = None
    try:
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            vals = {}
            for line in meminfo.read_text().splitlines():
                if line.startswith(("MemTotal:", "MemAvailable:")):
                    parts = line.split()
                    if len(parts) >= 2:
                        vals[parts[0].rstrip(":")] = int(parts[1])
            if "MemAvailable" in vals:
                ram_avail_mb = round(vals["MemAvailable"] / 1024)
                ram_avail_gb = round(vals["MemAvailable"] / (1024 * 1024), 1)
            if "MemTotal" in vals:
                ram_total_gb = round(vals["MemTotal"] / (1024 * 1024), 1)
    except OSError:
        pass
    try:
        mm_stat = Path("/sys/block/zram0/mm_stat")
        if mm_stat.is_file():
            cols = mm_stat.read_text().split()
            if len(cols) >= 3:
                zram_data_mb = round(int(cols[0]) / (1024 * 1024))
                zram_phys_mb = round(int(cols[2]) / (1024 * 1024))
    except (OSError, ValueError):
        pass
    try:
        swaps = Path("/proc/swaps")
        if swaps.is_file():
            d_used = 0
            d_total = 0
            found_disk = False
            for line in swaps.read_text().splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and "zram" not in parts[0]:
                    found_disk = True
                    d_total += int(parts[2])
                    d_used += int(parts[3])
            if found_disk:
                disk_swap_total_mb = round(d_total / 1024)
                disk_swap_used_mb = round(d_used / 1024)
    except (OSError, ValueError):
        pass
    try:
        hwmon = Path("/sys/class/hwmon")
        if hwmon.is_dir():
            candidates = {}
            for d in sorted(hwmon.iterdir()):
                name_f = d / "name"
                temp_f = d / "temp1_input"
                if name_f.is_file() and temp_f.is_file():
                    n = name_f.read_text().strip().lower()
                    candidates[n] = temp_f
            chosen = candidates.get("k10temp") or candidates.get("ps5_fan")
            if chosen is not None:
                raw = int(chosen.read_text().strip())
                apu_temp_c = round(raw / 1000.0, 1) if raw > 200 else round(float(raw), 1)
    except (OSError, ValueError):
        pass
    return {
        "ram_available_gb": ram_avail_gb,
        "ram_available_mb": ram_avail_mb,
        "ram_total_gb": ram_total_gb,
        "zram_phys_mb": zram_phys_mb,
        "zram_data_mb": zram_data_mb,
        "disk_swap_used_mb": disk_swap_used_mb,
        "disk_swap_total_mb": disk_swap_total_mb,
        "apu_temp_c": apu_temp_c,
    }


def export_zip_name(project_name: str, version: int) -> str:
    norm = unicodedata.normalize("NFKD", project_name or "").encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", norm.lower()).strip("-")[:48] or "mia-gent"
    return f"{slug}-v{max(1, int(version))}.zip"


def public_project(store, owner, id, thoughts: dict | None = None, live: dict | None = None, *, events_limit: int = 120, settings: dict | None = None):
    p = store.project(owner, id)
    jobs = store.jobs(id, details=False)
    if jobs:
        latest = store.job(jobs[-1]["id"])
        total_events = len(latest["events"])
        latest["events_total"] = total_events
        if events_limit and events_limit > 0 and total_events > events_limit:
            latest["events_truncated"] = total_events - events_limit
            latest["events"] = latest["events"][-events_limit:]
        else:
            latest["events_truncated"] = 0
        jobs[-1] = latest
        if thoughts and thoughts.get(jobs[-1]["id"]):
            jobs[-1]["thought"] = thoughts[jobs[-1]["id"]]  # what it is thinking right now (live, never saved)
        if live and live.get(jobs[-1]["id"]):
            jobs[-1]["live"] = live[jobs[-1]["id"]]
    history = store.history(id)
    files = store.files(id)
    header = SYSTEM + "\nMémoire du projet (données) :\n" + p["notes"] + "\nFichiers : " + ", ".join(files)[:4000]
    from . import bridge as bridge_mod
    from . import permissions as permissions_mod
    perm_lvl = permissions_mod.normalize_level((settings or {}).get("permission_level"))
    return {k: p[k] for k in ("id", "name", "created", "updated", "notes")} | {
        "workspace_mode": p.get("workspace_mode", "ps5"),
        "tools_mode": p.get("tools_mode", "ps5"),
        "permission_level": perm_lvl,
        "bridge": bridge_mod.device_status(store, owner),
        "pending_approvals": permissions_mod.merged_pending_approvals(None, store, owner, project=id),
        "files": files, "jobs": jobs, "pending": store.pending(id),
        "plan": store.plan(id), "checkpoints": store.checkpoints(id),
        "system": system_telemetry(),
        "export_filename": export_zip_name(p["name"], len(jobs) or 1),
        "preview_url": f"/api/agent/preview/{id}/{p['token']}/index.html",
        "context_estimate": estimate([{"role": "system", "content": header}, *history]),
        "context_changed": bool(jobs and len(history) < jobs[-1]["usage"].get("history_messages", 0)),
    }


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewProject(Body):
    name: str = Field(min_length=1, max_length=80)
    workspace_mode: str = Field(default="ps5", pattern="^(ps5|bridge)$")
    tools_mode: str = Field(default="ps5", pattern="^(ps5|bridge)$")


class WorkspaceModeBody(Body):
    workspace_mode: str | None = Field(default=None, pattern="^(ps5|bridge)$")
    tools_mode: str | None = Field(default=None, pattern="^(ps5|bridge)$")


class Send(Body):
    prompt: str = Field(min_length=1, max_length=16000)
    model: str | None = None
    reflection: str = "balanced"
    verify: bool = False


class ResumeBody(Body):
    model: str | None = None
    reflection: str | None = None
    verify: bool | None = None
    guidance: str | None = Field(default=None, max_length=2000)


class Command(Body):
    command: str = Field(min_length=1, max_length=100)


class ImportFile(Body):
    path: str = Field(min_length=1, max_length=200)
    content: str = Field(max_length=100000)


class CheckpointBody(Body):
    label: str = Field(min_length=1, max_length=120)


@router.get("/projects")
def projects(request: Request, user=Depends(current_user)):
    state, store = access(request, user)
    models = models_for(state, user)
    default = next((m.id for m in models if m.engine == DEFAULT_ENGINE), models[0].id if models else None)
    return {"projects": store.projects(user["id"]), "models": [
        {"id": m.id, "name": m.name, "context": m.context} for m in models], "default_model": default,
        "environment": "PS5" if state.settings.llm == "router" else "cet ordinateur"}


@router.post("/projects", status_code=201)
def create(body: NewProject, request: Request, user=Depends(current_user)):
    _, store = access(request, user)
    name = body.name.strip()
    if not name or any(ord(c) < 32 for c in name):
        raise HTTPException(400, "nom invalide")
    try:
        p = store.create(user["id"], name, workspace_mode=body.workspace_mode, tools_mode=body.tools_mode)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return public_project(store, user["id"], p["id"])


@router.put("/projects/{id}/workspace")
def set_workspace(id: str, body: WorkspaceModeBody, request: Request, user=Depends(current_user)):
    _, store = access(request, user)
    owned(store, user, id)
    if any(j["state"] in ACTIVE for j in store.jobs(id)):
        raise HTTPException(409, "arrête la tâche avant de changer d'espace de travail")
    store.set_workspace_mode(user["id"], id, workspace_mode=body.workspace_mode, tools_mode=body.tools_mode)
    return public_project(store, user["id"], id)


@router.get("/projects/{id}")
def project(id: str, request: Request, events_limit: int = 120, user=Depends(current_user)):
    state, store = access(request, user)
    owned(store, user, id)
    runner = request.app.state.agent_runner
    st_settings = state.store.get_settings(user["id"])
    return public_project(store, user["id"], id, getattr(runner, "thoughts", None), getattr(runner, "live", None),
                          events_limit=max(0, min(2000, events_limit)), settings=st_settings)


@router.get("/projects/{id}/jobs/{job_id}/events")
def job_events(id: str, job_id: str, request: Request, offset: int = 0, limit: int = 120, user=Depends(current_user)):
    _, store = access(request, user)
    owned(store, user, id)
    try:
        j = store.job(job_id)
    except KeyError:
        raise HTTPException(404, "tâche introuvable") from None
    if j["project"] != id:
        raise HTTPException(404, "tâche introuvable")
    evs = j["events"]
    total = len(evs)
    start = max(0, min(total, offset))
    end = total if limit <= 0 else min(total, start + min(limit, 500))
    return {"events": evs[start:end], "total": total, "offset": start, "limit": end - start}


@router.post("/projects/{id}/jobs", status_code=202)
async def send(id: str, body: Send, request: Request, user=Depends(current_user)):
    state, store = access(request, user)
    owned(store, user, id)
    if not body.prompt.strip() or body.prompt.lstrip().startswith("/"):
        raise HTTPException(400, "utilise une commande mia.gent ou écris une demande")
    models = models_for(state, user)
    # A project may remember a model that left the menu (Gemma 12B before 4/12): fall back to the default one.
    default = next((m for m in models if m.engine == DEFAULT_ENGINE), models[0] if models else None)
    model = next((m for m in models if m.id == body.model), default) if body.model else default
    if model is None:
        raise HTTPException(403, "modèle indisponible")
    if body.reflection not in REFLECTION:
        raise HTTPException(400, "niveau de réflexion invalide")
    try:
        queued = store.enqueue(user["id"], id, body.prompt.strip())
        if queued:
            return store.job(queued)
        job = store.start(user["id"], id, body.prompt.strip(), model.id, body.reflection, verify=body.verify)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    state.agent_runner.launch(job, user["id"], model)
    return job


@router.post("/projects/{id}/resume", status_code=202)
async def resume(id: str, request: Request, body: ResumeBody | None = None, user=Depends(current_user)):
    state, store = access(request, user)
    info = owned(store, user, id)
    jobs = store.jobs(id)
    if any(j["state"] in ACTIVE for j in jobs):
        raise HTTPException(409, "Une tâche est déjà en cours sur ce projet.")
    last_job = jobs[-1] if jobs else None
    models = models_for(state, user)
    default = next((m for m in models if m.engine == DEFAULT_ENGINE), models[0] if models else None)
    wanted_model = (body.model if body and body.model else None) or (last_job["model"] if last_job else None)
    model = next((m for m in models if m.id == wanted_model), default) if wanted_model else default
    if model is None:
        raise HTTPException(403, "modèle indisponible")
    reflection = (body.reflection if body and body.reflection else None) or (last_job["reflection"] if last_job else "balanced")
    if reflection not in REFLECTION:
        reflection = "balanced"
    verify = body.verify if (body and body.verify is not None) else (bool(last_job.get("verify", False)) if last_job else False)
    guidance = (body.guidance or "").strip() if body else ""
    prompt = build_resume_prompt(info, store.files(id), last_job, plan=store.plan(id), guidance=guidance or None)
    try:
        job = store.start(user["id"], id, prompt, model.id, reflection, verify=verify)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    state.agent_runner.launch(job, user["id"], model)
    return job


@router.post("/projects/{id}/stop")
async def stop(id: str, request: Request, user=Depends(current_user)):
    state, store = access(request, user)
    owned(store, user, id)
    jobs = store.jobs(id)
    active = next((j for j in reversed(jobs) if j["state"] in ACTIVE), None)
    store.discard_pending(id)
    return state.agent_runner.stop(active) if active else {"state": "idle"}


@router.post("/projects/{id}/commands")
async def command(id: str, body: Command, request: Request, user=Depends(current_user)):
    state, store = access(request, user)
    owned(store, user, id)
    cmd = body.command.strip().lower()
    if cmd == "/help":
        return {"text": "/help — les commandes\n/usage — contexte et tokens de la tâche\n"
                "/compact — alléger l'historique, conserver les exigences, décisions, fichiers et mémoire\n"
                "/libs — bibliothèques web préinstallées hors ligne\n"
                "/files — fichiers du projet\n/stop — arrêter la tâche"}
    if cmd == "/libs":
        libs = available_preinstalled()
        lines = [f"• {lib['name']} : {lib['description']} ({', '.join(lib['files'])})" for lib in libs]
        return {"text": "\n".join(lines) or "Aucune bibliothèque préinstallée."}
    if cmd == "/files":
        return {"text": "\n".join(store.files(id)) or "Aucun fichier pour le moment."}
    if cmd == "/stop":
        await stop(id, request, user)
        return {"text": "Arrêt demandé."}
    if cmd == "/usage":
        jobs = store.jobs(id)
        return {"text": json.dumps(jobs[-1]["usage"], ensure_ascii=False, indent=2)
                if jobs else "Aucun appel au modèle.", "usage": jobs[-1]["usage"] if jobs else {}}
    if cmd == "/compact":
        if any(j["state"] in ACTIVE for j in store.jobs(id)):
            raise HTTPException(409, "Attends la fin ou utilise /stop avant de compacter.")
        info = store.project(user["id"], id)
        history = store.history(id)
        before = estimate(history)
        reduced = compact(history, keep=3, notes=info["notes"], files=store.files(id), plan=store.plan(id))
        store.save_history(id, reduced)
        return {"text": f"Historique allégé : ≈ {before} → {estimate(reduced)} tokens. "
                       "Les exigences initiales, décisions, fichiers et la mémoire du projet sont conservés."}
    raise HTTPException(400, "Commande inconnue. /help affiche les commandes disponibles.")


@router.get("/projects/{id}/file")
async def file(id: str, path: str, request: Request, user=Depends(current_user)):
    _, store = access(request, user)
    info = owned(store, user, id)
    if info.get("workspace_mode") == "bridge":
        from . import bridge as bridge_mod
        res = await bridge_mod.run_bridge_action(store, user["id"], id, "read_file", {"path": path, "start": 1}, permission_level="full_auto")
        if res.get("error"):
            raise HTTPException(404, res["error"])
        return {"path": path, "content": res.get("content", "")}
    try:
        return {"path": path, "content": store.read(id, path)}
    except (ValueError, OSError):
        raise HTTPException(404, "fichier introuvable") from None


@router.post("/projects/{id}/files")
async def import_file(id: str, body: ImportFile, request: Request, user=Depends(current_user)):
    _, store = access(request, user)
    owned(store, user, id)
    if any(j["state"] in ACTIVE for j in store.jobs(id)):
        raise HTTPException(409, "Attends la fin de la tâche avant d'importer des fichiers.")
    try:
        store.write(id, body.path, body.content)
        store.save_history(id, [])
    except (ValueError, OSError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"saved": body.path}


@router.get("/projects/{id}/export")
def export_project(id: str, request: Request, user=Depends(current_user)):
    _, store = access(request, user)
    info = owned(store, user, id)
    jobs = store.jobs(id, details=False)
    if any(j["state"] in ACTIVE for j in jobs):
        raise HTTPException(409, "Attends la fin ou arrête la tâche avant de télécharger le projet.")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in store.files(id):
            archive.writestr(name, store.read_bytes(id, name))
    fname = export_zip_name(info["name"], len(jobs) or 1)
    return Response(out.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.post("/projects/{id}/restore/{job}")
async def restore(id: str, job: str, request: Request, user=Depends(current_user), stage: str = "before"):
    _, store = access(request, user)
    owned(store, user, id)
    try:
        store.restore(user["id"], id, job, stage)
    except KeyError:
        raise HTTPException(404, "version introuvable") from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return public_project(store, user["id"], id)


@router.post("/projects/{id}/checkpoints", status_code=201)
async def create_checkpoint(id: str, body: CheckpointBody, request: Request, user=Depends(current_user)):
    state, store = access(request, user)
    info = owned(store, user, id)
    if any(j["state"] in ACTIVE for j in store.jobs(id)):
        raise HTTPException(409, "Attends la fin de la tâche avant de créer un checkpoint manuel.")
    if info.get("workspace_mode") == "bridge":
        from . import bridge as bridge_mod
        await bridge_mod.run_bridge_action(store, user["id"], id, "create_checkpoint", {"label": body.label.strip()}, permission_level="full_auto")
    else:
        store.create_checkpoint(id, body.label.strip(), auto=False)
    return public_project(store, user["id"], id, settings=state.store.get_settings(user["id"]))


@router.post("/projects/{id}/checkpoints/{cp_id}/restore")
async def restore_checkpoint(id: str, cp_id: str, request: Request, user=Depends(current_user)):
    state, store = access(request, user)
    info = owned(store, user, id)
    if info.get("workspace_mode") == "bridge":
        from . import bridge as bridge_mod
        res = await bridge_mod.run_bridge_action(store, user["id"], id, "restore_checkpoint", {"checkpoint_id": cp_id}, permission_level="full_auto")
        if res.get("error"):
            raise HTTPException(409, res["error"])
        return public_project(store, user["id"], id, settings=state.store.get_settings(user["id"]))
    try:
        store.restore_checkpoint(user["id"], id, cp_id)
    except KeyError:
        raise HTTPException(404, "checkpoint introuvable") from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return public_project(store, user["id"], id, settings=state.store.get_settings(user["id"]))


@router.delete("/projects/{id}")
async def delete(id: str, request: Request, user=Depends(current_user)):
    _, store = access(request, user)
    owned(store, user, id)
    if any(j["state"] in ACTIVE for j in store.jobs(id)):
        raise HTTPException(409, "Arrête la tâche avant de supprimer son projet.")
    with store.connect() as c:
        c.execute("delete from jobs where project=?", (id,))
        c.execute("delete from projects where id=? and owner=?", (id, user["id"]))
    shutil.rmtree(store.work(id).parent)
    return {"ok": True}


@router.get("/preview/{id}/{token}/{path:path}")
def preview(id: str, token: str, path: str, request: Request):
    store = request.app.state.agent_store
    try:
        p = store.token_project(id, token)
        # Revoking the feature also revokes old preview capabilities.
        account = request.app.state.store.user_by_id(p["owner"])
        if account is None or not account["active"] or not request.app.state.store.get_settings(
                p["owner"]).get("agent_enabled"):
            raise KeyError()
        target = checked_path(store.work(id), path or "index.html")
        if not target.is_file():
            raise KeyError()
    except (KeyError, ValueError, OSError):
        raise HTTPException(404, "aperçu introuvable") from None
    prefix = str(request.base_url).rstrip("/") + f"/api/agent/preview/{id}/{token}/"
    has_glb = any(f.startswith("assets/") and f.lower().endswith(".glb") for f in store.files(id))
    connect_src = prefix if has_glb else "'none'"
    policy = (f"default-src 'none'; script-src 'unsafe-inline' {prefix}; "
              f"style-src 'unsafe-inline' {prefix}; img-src data: blob: {prefix}; "
              f"font-src data: {prefix}; media-src {prefix}; connect-src {connect_src}; "
              "base-uri 'none'; form-action 'none'; frame-src 'none'; "
              "sandbox allow-scripts; frame-ancestors 'self'")
    low = path.lower()
    if low.endswith(".mjs"):
        mime = "application/javascript"
    elif low.endswith(".glb"):
        mime = "model/gltf-binary"
    elif low.endswith(".webp"):
        mime = "image/webp"
    else:
        mime = mimetypes.guess_type(path)[0] or "text/plain"
    return FileResponse(target, media_type=mime, headers={
        "Content-Security-Policy": policy, "Access-Control-Allow-Origin": "*",
        "Cross-Origin-Resource-Policy": "cross-origin"})
