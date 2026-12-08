"""Per-account Blender jobs. Workers pull bounded scene data, never executable model output."""
import asyncio
import base64
import contextlib
import hashlib
import io
import json
import logging
import secrets
import time
import uuid
import zipfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from .agent import access, models_for
from .auth import current_user
from .family import DEFAULT_ENGINE
from .llm import load_fully
from .settings import enabled_features

router = APIRouter(prefix="/api/agent/blender")
ACTIVE = ("design", "texture", "queued", "rendering")
FILES = {"scene.blend", "objet.glb", "apercu.png"}
MAX_RESULT = 24 * 1024 * 1024
LEASE = 360
log = logging.getLogger(__name__)


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Material(Data):
    color: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    metallic: float = Field(default=0, ge=0, le=1)
    roughness: float = Field(default=.45, ge=0, le=1)


class Part(Data):
    kind: Literal["box", "cylinder", "sphere", "text"]
    name: str = Field(min_length=1, max_length=60)
    at: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    size: tuple[FiniteFloat, FiniteFloat, FiniteFloat]
    material: str = Field(max_length=32)
    rotation: tuple[FiniteFloat, FiniteFloat, FiniteFloat] = (0, 0, 0)
    bevel: float = Field(default=.02, ge=0, le=.2)
    text: str = Field(default="", max_length=48)


class Plan(Data):
    title: str = Field(min_length=1, max_length=80)
    materials: dict[str, Material] = Field(min_length=1, max_length=16)
    parts: list[Part] = Field(min_length=1, max_length=180)
    texture_material: str = Field(default="", max_length=32)
    texture_prompt: str = Field(default="", max_length=360)


class Brief(Data):
    prompt: str = Field(min_length=1, max_length=3000)
    texture: bool = True


class Failure(Data):
    error: str = Field(min_length=1, max_length=300)


SYSTEM = """Tu conçois un accessoire Blender statique. Réponds uniquement par un objet JSON.
Schéma exemple : {"title":"Radio","materials":{"bois":{"color":[0.22,0.11,0.04],"roughness":0.5},"laiton":{"color":[0.8,0.58,0.25],"metallic":0.8}},"parts":[{"kind":"box","name":"boîtier","at":[0,0,1],"size":[3,1,2],"material":"bois","bevel":0.12},{"kind":"cylinder","name":"bouton","at":[1,-0.58,1],"size":[0.3,0.3,0.14],"rotation":[90,0,0],"material":"laiton"}],"texture_material":"bois","texture_prompt":"Flat scan of warm fine walnut grain, even diffuse lighting, no objects"}.
X largeur, Y profondeur (façade vers Y négatif), Z hauteur. Taille = dimensions totales avant rotation, angles en degrés. Cylindre vertical par défaut. Texte orienté vers la façade par défaut, taille de police dans size[0], contenu dans text. Vise 20 à 45 pièces, avec des dimensions plausibles. Garde les pièces assemblées et les détails visibles, pose le bas près de Z=0. Donne des détails soignés sur l'avant et le dos. Pas de sol, caméra ni lumière : le studio est fourni. Les dimensions sont en décimètres (une largeur de 3 devient 30 cm dans le GLB). Pour la texture, fournis un seul matériau cible et un prompt FLUX pour une image couleur à plat, sans éclairage marqué. Si inutile, laisse les deux champs vides. Ni code, ni chemins."""


def init(store):
    with store.connect() as c:
        c.executescript("""
            create table if not exists blender_devices (
                owner text primary key, token text not null unique, seen real not null default 0);
            create table if not exists blender_jobs (
                owner text primary key, id text not null unique, status text not null,
                prompt text not null, updated real not null, plan text, texture blob,
                result blob, error text not null default '');
            update blender_jobs set status='failed', error='Mia a redémarré pendant la préparation.'
                where status in ('design','texture');
        """)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def update(store, id, status, **fields):
    columns = {"status": status, "updated": time.time(), **fields}
    with store.connect() as c:
        c.execute(f"update blender_jobs set {', '.join(k + '=?' for k in columns)} where id=?",
                  (*columns.values(), id))


def expire(c, owner):
    c.execute("update blender_jobs set status='failed', error='Le rendu a expiré. Relance la demande.' "
              "where owner=? and status='rendering' and updated<?", (owner, time.time() - LEASE))


def device(request, c):
    header = request.headers.get("authorization", "")
    token = header.removeprefix("Bearer ")
    if not header.startswith("Bearer ") or len(token) != 43:
        raise HTTPException(401, "lanceur non jumelé")
    row = c.execute("select owner from blender_devices where token=?", (digest(token),)).fetchone()
    if not row:
        raise HTTPException(401, "jumelage révoqué")
    owner = row["owner"]
    state = request.app.state
    user = state.store.user_by_id(owner)
    if not user or not user["active"] or user["must_change_password"]:
        raise HTTPException(403, "compte indisponible")
    access(request, user)
    return owner


def parse_plan(raw):
    raw = raw.strip()
    if raw.startswith("```") and raw.endswith("```"):
        raw = raw.partition("\n")[2][:-3].strip()
    plan = Plan.model_validate_json(raw)
    if any(not all(0 <= channel <= 1 for channel in mat.color) for mat in plan.materials.values()):
        raise ValueError("couleur invalide")
    if plan.texture_material and plan.texture_material not in plan.materials:
        raise ValueError("matériau de texture invalide")
    for part in plan.parts:
        if (part.material not in plan.materials or not all(.001 <= x <= 30 for x in part.size)
                or any(abs(x) > 30 for x in part.at) or any(abs(x) > 360 for x in part.rotation)):
            raise ValueError("pièce hors limites")
    return plan


def texture_allowed(state, user):
    return "images" in enabled_features(state.family.for_user(user), state.store.get_settings(user["id"]))


async def prepare(state, store, owner, id, brief, model, previous):
    try:
        messages = [{"role": "system", "content": SYSTEM}]
        if previous and previous["plan"]:
            messages.extend([{"role": "user", "content": previous["prompt"]},
                             {"role": "assistant", "content": previous["plan"]}])
        messages.append({"role": "user", "content": brief.prompt})
        async with asyncio.timeout(360):
            async with state.slot.hold(owner):
                await load_fully(state.backend, model.engine)
                async with contextlib.aclosing(state.backend.stream(messages, model, {"max_tokens": 7200, "agent_metrics": True, "temperature": .25})) as stream:
                    raw = "".join([p.text async for p in stream if p.kind == "text"])
        plan = parse_plan(raw)
        image = None
        if brief.texture and plan.texture_material and plan.texture_prompt:
            update(store, id, "texture")
            async with state.slot.hold(owner):
                image = await state.painter.draw(plan.texture_prompt, [], id, size=(768, 512))
        update(store, id, "queued", plan=plan.model_dump_json(), texture=image)
    except ValueError:
        update(store, id, "failed", error="Gemma a produit une scène invalide. Essaie une demande plus ciblée.")
    except Exception:
        log.exception("Blender preparation failed")
        update(store, id, "failed", error="La préparation de la scène a échoué.")


@router.get("")
def status(request: Request, user=Depends(current_user)):
    state, store = access(request, user)
    with store.connect() as c:
        expire(c, user["id"])
        paired = c.execute("select seen from blender_devices where owner=?", (user["id"],)).fetchone()
        job = c.execute("select id,status,prompt,error from blender_jobs where owner=?", (user["id"],)).fetchone()
    return {"paired": paired is not None, "online": bool(paired and paired["seen"] > time.time() - 20),
            "texture_allowed": texture_allowed(state, user), "job": dict(job) if job else None}


@router.post("/pair")
def pair(request: Request, user=Depends(current_user)):
    _, store = access(request, user)
    token = secrets.token_urlsafe(32)
    with store.connect() as c:
        c.execute("begin immediate")
        expire(c, user["id"])
        if c.execute("select 1 from blender_jobs where owner=? and status='rendering'", (user["id"],)).fetchone():
            raise HTTPException(409, "Attends la fin du rendu avant de changer de PC.")
        c.execute("insert into blender_devices(owner,token) values(?,?) "
                  "on conflict(owner) do update set token=excluded.token,seen=0", (user["id"], digest(token)))
    return {"token": token}


@router.post("/jobs", status_code=202)
async def start(brief: Brief, request: Request, user=Depends(current_user)):
    state, store = access(request, user)
    models = [m for m in models_for(state, user) if m.kind == "text"]
    model = next((m for m in models if m.engine == DEFAULT_ENGINE), models[0] if models else None)
    if model is None:
        raise HTTPException(403, "Aucun modèle de texte n’est disponible pour ce compte.")
    if not brief.prompt.strip():
        raise HTTPException(400, "Décris la scène à créer.")
    if brief.texture and not texture_allowed(state, user):
        raise HTTPException(403, "La génération d’images est désactivée pour ce compte.")
    owner, id = user["id"], uuid.uuid4().hex
    with store.connect() as c:
        c.execute("begin immediate")
        expire(c, owner)
        if not c.execute("select 1 from blender_devices where owner=?", (owner,)).fetchone():
            raise HTTPException(409, "Jumelle d’abord ton ordinateur.")
        old = c.execute("select status,prompt,plan from blender_jobs where owner=?", (owner,)).fetchone()
        if old and old["status"] in ACTIVE:
            raise HTTPException(409, "Une scène est déjà en cours.")
        c.execute("delete from blender_jobs where owner=?", (owner,))
        c.execute("insert into blender_jobs(owner,id,status,prompt,updated) values(?,?,?,?,?)",
                  (owner, id, "design", brief.prompt, time.time()))
    task = asyncio.create_task(prepare(state, store, owner, id, brief, model, old))
    state.tasks.add(task)
    task.add_done_callback(state.tasks.discard)
    return {"id": id}


@router.post("/worker/next")
def claim(request: Request):
    store = request.app.state.agent_store
    with store.connect() as c:
        c.execute("begin immediate")
        owner = device(request, c)
        c.execute("update blender_devices set seen=? where owner=?", (time.time(), owner))
        expire(c, owner)
        job = c.execute("select id,plan,texture from blender_jobs where owner=? and status='queued'", (owner,)).fetchone()
        if not job:
            return None
        c.execute("update blender_jobs set status='rendering',updated=? where id=?", (time.time(), job["id"]))
    return {"id": job["id"], "plan": json.loads(job["plan"]),
            "texture": base64.b64encode(job["texture"]).decode() if job["texture"] else None}


@router.put("/worker/{id}")
async def upload(id: str, request: Request):
    store = request.app.state.agent_store
    with store.connect() as c:
        owner = device(request, c)
        if not c.execute("select 1 from blender_jobs where id=? and owner=? and status='rendering' and updated>=?",
                         (id, owner, time.time() - LEASE)).fetchone():
            raise HTTPException(409, "tâche expirée")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_RESULT:
            raise HTTPException(413, "export trop volumineux")
        data.extend(chunk)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if (len(z.infolist()) != len(FILES) or set(z.namelist()) != FILES
                    or sum(i.file_size for i in z.infolist()) > MAX_RESULT or z.testzip()):
                raise ValueError("bad archive")
            for name, signature in (("objet.glb", b"glTF"), ("apercu.png", b"\x89PNG\r\n\x1a\n")):
                with z.open(name) as item:
                    if item.read(len(signature)) != signature:
                        raise ValueError("bad asset")
    except (ValueError, zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError):
        raise HTTPException(400, "archive Blender invalide") from None
    with store.connect() as c:
        c.execute("begin immediate")
        owner = device(request, c)
        expire(c, owner)
        if not c.execute("update blender_jobs set status='done',result=?,texture=null,updated=? "
                         "where id=? and owner=? and status='rendering'", (data, time.time(), id, owner)).rowcount:
            raise HTTPException(409, "tâche expirée")
    return {"ok": True}


@router.post("/worker/{id}/failure")
def failure(id: str, failure: Failure, request: Request):
    store = request.app.state.agent_store
    with store.connect() as c:
        c.execute("begin immediate")
        owner = device(request, c)
        c.execute("update blender_jobs set status='failed',error=?,updated=? where id=? and owner=? and status='rendering'",
                  (failure.error, time.time(), id, owner))
    return {"ok": True}


@router.get("/jobs/{id}/{name}")
def download(id: str, name: str, request: Request, user=Depends(current_user)):
    _, store = access(request, user)
    with store.connect() as c:
        row = c.execute("select result from blender_jobs where owner=? and id=? and status='done'",
                        (user["id"], id)).fetchone()
    if not row or name not in FILES | {"blender.zip"}:
        raise HTTPException(404, "fichier introuvable")
    if name == "blender.zip":
        return Response(row["result"], media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="blender.zip"'})
    with zipfile.ZipFile(io.BytesIO(row["result"])) as z:
        data = z.read(name)
    return Response(data, media_type="image/png" if name == "apercu.png" else "application/octet-stream",
                    headers={} if name == "apercu.png" else {"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/launcher")
def launcher(request: Request, user=Depends(current_user)):
    access(request, user)
    folder = Path(__file__).with_name("blender_worker")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("lanceur.py", "construire.py", "LISEZ-MOI.txt"):
            z.write(folder / name, name)
    return Response(out.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="mia-blender.zip"'})
