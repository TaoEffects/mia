"""Isolated Python/Node sandbox terminal and FLUX/Blender asset helpers for mia.gent.

All execution preserves Mia's existing security boundaries:
- Terminal runs in a networkless, read-only rootfs, cap-dropped Podman container on a disposable copy of work/.
- Only valid ordinary files matching project quotas are synced back from the sandbox.
- FLUX and Blender reuse Mia's existing services, feature permissions, and GPU Slot serialization.
"""
import asyncio
import io
import re
import shutil
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from .agent_store import ASSET_EXTENSIONS, EXTENSIONS, AgentStore, checked_path
from .llm import wait_out
from .settings import enabled_features

SANDBOX_IMAGE = "localhost/mia-agent-sandbox:1"


def _safe_stem(raw: str, default: str = "asset") -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]", "-", (raw or "").strip().split("/")[-1])
    stem = stem.lstrip(".")
    for ext in (".png", ".jpg", ".jpeg", ".webp", ".glb"):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
    return (stem or default)[:80]


async def run_sandbox_command(
    store: AgentStore,
    project: str,
    command: str,
    *,
    timeout_s: int = 30,
    image: str = SANDBOX_IMAGE,
) -> dict:
    """Execute a shell/Python/Node command inside an isolated networkless container on a disposable copy of work/."""
    if not isinstance(command, str) or not command.strip():
        raise ValueError("commande vide")
    if len(command) > 4000:
        raise ValueError("commande trop longue (max 4000 caractères)")
    timeout_s = max(1, min(60, int(timeout_s)))

    if not shutil.which("podman"):
        return {"available": False, "ok": False, "error": "Le terminal isolé (podman) n'est pas installé."}

    work = store.work(project)
    name = "mia-agent-term-" + uuid.uuid4().hex
    proc = None

    # Snapshot hashes/mtimes before running so we only sync back changed or created files.
    before_bytes: dict[str, bytes] = {}
    for rel in store.files(project):
        try:
            before_bytes[rel] = checked_path(work, rel).read_bytes()
        except OSError:
            pass

    with tempfile.TemporaryDirectory(prefix="mia-term-") as tmp:
        site = Path(tmp) / "work"
        shutil.copytree(work, site, symlinks=False)
        cmd = [
            "podman", "run", "--rm", "--pull=never", "--name", name,
            "--network=none", "--read-only", "--cap-drop=all",
            "--security-opt=no-new-privileges",
            "--memory=384m", "--memory-swap=1536m", "--oom-score-adj=500",
            "--cpus=2", "--pids-limit=128",
            "--tmpfs=/tmp:rw,nosuid,size=128m",
            "--volume", f"{site}:/work:rw,Z",
            "-w", "/work",
            image, command,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except TimeoutError:
            return {
                "available": True,
                "ok": False,
                "exit_code": -1,
                "error": f"Commande interrompue après {timeout_s} s.",
                "stdout": "",
                "stderr": "",
            }
        finally:
            if proc and proc.returncode is None:
                async def cleanup():
                    rm = await asyncio.create_subprocess_exec(
                        "podman", "rm", "--force", name,
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                    )
                    await rm.wait()
                    if proc.returncode is None:
                        proc.kill()
                    await proc.wait()
                await wait_out(asyncio.create_task(cleanup()))

        stdout = out.decode(errors="replace")[:12000]
        stderr = err.decode(errors="replace")[:12000]
        exit_code = proc.returncode

        # Sync back ONLY valid, non-symlink ordinary files within project rules and quotas.
        changed: list[str] = []
        skipped: list[str] = []
        for p in sorted(site.rglob("*")):
            if not p.is_file() or p.is_symlink():
                continue
            rel = str(p.relative_to(site))
            if any(part.startswith(".") for part in Path(rel).parts):
                continue
            try:
                checked_path(work, rel)
            except ValueError:
                skipped.append(rel)
                continue
            data = p.read_bytes()
            if before_bytes.get(rel) == data:
                continue
            try:
                if rel.startswith("assets/") and Path(rel).suffix.lower() in ASSET_EXTENSIONS:
                    store.write_asset(project, rel, data)
                elif rel.startswith("vendor/"):
                    store.write_vendor(project, rel, data)
                elif Path(rel).suffix.lower() in EXTENSIONS:
                    store.write(project, rel, data.decode("utf-8", errors="replace"))
                else:
                    skipped.append(rel)
                    continue
                changed.append(rel)
            except ValueError as exc:
                skipped.append(f"{rel} ({exc})")

        res = {
            "available": True,
            "ok": exit_code == 0,
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "changed_files": changed[:40],
        }
        if skipped:
            res["skipped_files"] = skipped[:20]
        if exit_code != 0:
            res["error"] = f"commande terminée avec le code {exit_code}"
        return res


async def generate_flux_asset(
    state,
    store: AgentStore,
    owner: str,
    project: str,
    prompt: str,
    filename: str = "image",
    width: int = 1024,
    height: int = 1024,
) -> dict:
    """Generate an image asset using Mia's existing FLUX service (state.painter) and save into assets/."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt d'image requis")
    user = state.store.user_by_id(owner)
    if user is None or not user["active"]:
        raise ValueError("compte indisponible")
    features = enabled_features(state.family.for_user(user), state.store.get_settings(owner))
    if "images" not in features:
        raise ValueError("la génération d'images (FLUX) n'est pas activée pour ce compte")
    painter = getattr(state, "painter", None)
    if painter is None:
        raise ValueError("service FLUX indisponible")

    w = max(256, min(1536, int(width)))
    h = max(256, min(1536, int(height)))
    # Round to multiples of 64 for FLUX
    w = max(256, (w // 64) * 64)
    h = max(256, (h // 64) * 64)

    task_id = "agent-img-" + uuid.uuid4().hex[:12]
    from .llm import PRIORITY_AGENT
    async with state.slot.hold(owner, priority=PRIORITY_AGENT):
        png = await painter.draw(prompt.strip()[:1200], [], task_id, size=(w, h))

    stem = _safe_stem(filename, "image")
    dest = f"assets/{stem}.png"
    store.write_asset(project, dest, png)
    return {
        "saved": dest,
        "bytes": len(png),
        "width": w,
        "height": h,
        "usage": f'<img src="{dest}" alt="">',
        "note": "Image générée par FLUX et enregistrée dans assets/ (utilisable hors ligne).",
    }


def _extract_blender_result(store: AgentStore, project: str, result_bytes: bytes, stem: str) -> dict:
    saved = []
    with zipfile.ZipFile(io.BytesIO(result_bytes)) as z:
        if "objet.glb" in z.namelist():
            glb = z.read("objet.glb")
            glb_path = f"assets/{stem}.glb"
            store.write_asset(project, glb_path, glb)
            saved.append({"path": glb_path, "bytes": len(glb)})
        if "apercu.png" in z.namelist():
            png = z.read("apercu.png")
            png_path = f"assets/{stem}-apercu.png"
            store.write_asset(project, png_path, png)
            saved.append({"path": png_path, "bytes": len(png)})
    if not saved:
        raise ValueError("archive Blender sans objet.glb ni apercu.png")
    return {
        "saved": [s["path"] for s in saved],
        "files": saved,
        "usage": f"Charge assets/{stem}.glb avec GLTFLoader (install_library('three')) ou affiche assets/{stem}-apercu.png.",
    }


async def run_blender_asset(
    state,
    store: AgentStore,
    owner: str,
    project: str,
    model,
    action: str = "status",
    prompt: str = "",
    filename: str = "objet",
    texture: bool = True,
    wait_s: int = 150,
) -> dict:
    """Interact with Mia's existing Blender worker to inspect status, generate 3D assets, or import the latest GLB."""
    from . import blender as blender_mod

    user = state.store.user_by_id(owner)
    if user is None or not user["active"]:
        raise ValueError("compte indisponible")

    stem = _safe_stem(filename, "objet")

    with store.connect() as c:
        blender_mod.expire(c, owner)
        paired = c.execute("select seen from blender_devices where owner=?", (owner,)).fetchone()
        job_row = c.execute("select id,status,prompt,error,result from blender_jobs where owner=?", (owner,)).fetchone()

    online = bool(paired and paired["seen"] > time.time() - 20)

    if action == "status":
        return {
            "paired": paired is not None,
            "online": online,
            "texture_allowed": blender_mod.texture_allowed(state, user),
            "latest_job": {
                "id": job_row["id"],
                "status": job_row["status"],
                "prompt": job_row["prompt"],
                "error": job_row["error"],
                "has_result": bool(job_row["result"]),
            } if job_row else None,
        }

    if action == "import_latest":
        if not job_row or job_row["status"] != "done" or not job_row["result"]:
            raise ValueError("aucun rendu Blender terminé disponible à importer")
        return _extract_blender_result(store, project, bytes(job_row["result"]), stem)

    if action != "create":
        raise ValueError("action blender_asset invalide (status, create ou import_latest)")

    if not prompt or not prompt.strip():
        raise ValueError("prompt 3D requis pour blender_asset(create)")
    if paired is None:
        raise ValueError("aucun PC Blender jumelé pour ce compte (jumele-le depuis le menu + -> Blender)")
    if texture and not blender_mod.texture_allowed(state, user):
        texture = False

    if job_row and job_row["status"] in blender_mod.ACTIVE:
        raise ValueError(f"une scène Blender est déjà en cours ({job_row['status']})")

    job_id = uuid.uuid4().hex
    with store.connect() as c:
        c.execute("delete from blender_jobs where owner=?", (owner,))
        c.execute("insert into blender_jobs(owner,id,status,prompt,updated) values(?,?,?,?,?)",
                  (owner, job_id, "design", prompt.strip()[:3000], time.time()))

    brief = blender_mod.Brief(prompt=prompt.strip()[:3000], texture=bool(texture))
    # Run prepare() directly (uses state.slot internally for LLM + optional FLUX texture)
    await blender_mod.prepare(state, store, owner, job_id, brief, model, job_row)

    # Check if prepare failed
    with store.connect() as c:
        cur = c.execute("select status,error,result from blender_jobs where id=?", (job_id,)).fetchone()
    if not cur or cur["status"] == "failed":
        raise ValueError((cur["error"] if cur else "") or "la préparation Blender a échoué")

    # Wait for the paired Blender worker PC to render & upload result (bounded wait)
    deadline = time.monotonic() + max(5, min(240, int(wait_s)))
    while time.monotonic() < deadline:
        with store.connect() as c:
            blender_mod.expire(c, owner)
            cur = c.execute("select status,error,result from blender_jobs where id=?", (job_id,)).fetchone()
        if not cur:
            break
        if cur["status"] == "done" and cur["result"]:
            return _extract_blender_result(store, project, bytes(cur["result"]), stem)
        if cur["status"] == "failed":
            raise ValueError(cur["error"] or "le rendu Blender a échoué")
        await asyncio.sleep(2.0)

    return {
        "status": cur["status"] if cur else "queued",
        "job_id": job_id,
        "online": online,
        "note": "La scène Blender est prête et en attente du PC Blender. "
                "Appelle blender_asset(action='import_latest') dès que le rendu est terminé.",
    }
