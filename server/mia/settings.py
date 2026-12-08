"""Réglages: what each person switched on, within what famille.toml allows them, and their model menu.

Stored per person as a small JSON object; anything missing takes its default (features on, extra models off,
Internet mode from famille.toml, first model of the menu). Values for things a person may not have are
never stored or returned.
"""
import asyncio
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from .auth import current_user
from .family import TEXT_SIZES, WEB_MODES, Family, Model, Person


def extra_enabled(stored: dict, model_id: str) -> bool:
    # A saved selection is already an explicit choice, including accounts predating
    # the opt-in defaults. A later off switch still takes precedence over it.
    return stored.get("extra_models", {}).get(model_id, stored.get("model") == model_id)


def menu(family: Family, person: Person, stored: dict) -> list[Model]:
    features = enabled_features(person, stored)
    base = [family.models[m] for m in person.models if family.models[m].kind == "text" or "images" in features]
    extras = [family.models[m] for m in person.extra_models if extra_enabled(stored, m)]
    return base + extras


def enabled_features(person: Person, stored: dict) -> set[str]:
    switched = stored.get("features", {})
    return {f for f in person.features if switched.get(f, True)}


def current_model(family: Family, person: Person, stored: dict) -> Model | None:
    models = menu(family, person, stored)
    return next((m for m in models if m.id == stored.get("model")), models[0] if models else None)


def view(family: Family, person: Person, stored: dict) -> dict:
    """What the interface gets: only what this person may have."""
    features = enabled_features(person, stored)
    model = current_model(family, person, stored)
    from .tools.mails import public_view
    return {
        **({"mail": public_view(stored)} if "mail" in person.features else {}),
        "features": {f: f in features for f in person.features},
        "web_mode": stored.get("web_mode", person.web_mode),
        "extra_models": [{"id": m, "name": family.models[m].name,
                          "about": family.models[m].about, "about_ja": family.models[m].about_ja,
                          "on": extra_enabled(stored, m)} for m in person.extra_models],
        "menu": [{"id": m.id, "name": m.name, "kind": m.kind, "vision": m.vision, "about": m.about, "about_ja": m.about_ja,
                  "speed": m.speed, "icon": m.icon, "context": m.context} for m in menu(family, person, stored)],
        "model": model.id if model else None,
        "agent_enabled": bool(stored.get("agent_enabled", False)),
        "memory_enabled": bool(stored.get("memory_enabled", True)),
        "browser_enabled": bool(stored.get("browser_enabled", True)),
        "browser_visible": bool(stored.get("browser_visible", False)),
        "permission_level": stored.get("permission_level", "ask") if stored.get("permission_level") in ("read_only", "ask", "full_auto") else "ask",
        "workspace_mode": stored.get("workspace_mode", "chat") if stored.get("agent_enabled", False) else "chat",
        "shortcuts": {k: stored.get("shortcuts", {}).get(k, "menu") for k in ("images", "papers", "agent")},
        **colours_of(person, stored),
        **personalization(stored),
        "text_size": text_size_of(person, stored),
        **hello_of(person, stored),
        "hello_custom": list(stored.get("hello", [])),  # the person's own lines ([] = the ones of famille.toml)
        "hello_family": list(person.hello),  # famille.toml's lines, shown as the examples in Réglages
        "icons_only": stored.get("icons_only", False),  # Affichage: buttons of the input box without their text
        "list_style": stored.get("list_style", "groups"),
        # Réflexion and images: « button » (a button in the input box) or « auto » (Mia decides, mia/auto.py).
        "reflexion_mode": stored.get("reflexion_mode", "button"),
        "image_mode": stored.get("image_mode", "button"),  # conversations: grouped by date, or one plain list
        # The shared palette (famille.toml); "" = the one famille.toml gives.
        "colours": [{"id": c[0], "color": c[1], "fill": c[2], "on_color": c[3]} for c in person.colours],
        "colour": stored.get("colour", "") if any(c[0] == stored.get("colour") for c in person.colours) else "",
    }


def text_size_of(person: Person, stored: dict) -> str:
    value = stored.get("text_size", person.text_size)
    return value if value in TEXT_SIZES else person.text_size


def colours_of(person: Person, stored: dict) -> dict:
    """The person's colours, the one they picked if famille.toml lets them pick."""
    chosen = next((c for c in person.colours if c[0] == stored.get("colour")), None)
    if chosen:
        return {"color": chosen[1], "fill": chosen[2], "on_color": chosen[3]}
    return {"color": person.color, "fill": person.fill, "on_color": person.on_color}


def personalization(stored: dict) -> dict:
    import hashlib
    photo = stored.get("profile_photo", "")
    return {"theme": stored.get("theme", "auto"), "nickname": stored.get("nickname", ""),
            "reduced_motion": stored.get("reduced_motion", False), "copy_buttons": stored.get("copy_buttons", False),
            "avatar": "/api/settings/photo?v=" + hashlib.sha256(photo.encode()).hexdigest()[:16] if photo else ""}


HELLO_MAX = 60  # characters per welcome line


def hello_of(person: Person, stored: dict) -> dict:
    """The welcome of the empty conversation: the person's own lines (Réglages), else famille.toml's.
    One line for the whole day, or three: morning, afternoon, evening. Own lines come without a second line."""
    own = stored.get("hello")
    if own:
        return {"hello": list(own), "hello_sub": []}
    return {"hello": list(person.hello), "hello_sub": list(person.hello_sub)}


class Patch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)  # reject unknown settings and implicit type conversions
    theme: str | None = None
    nickname: str | None = None
    reduced_motion: bool | None = None
    copy_buttons: bool | None = None
    features: dict[str, bool] | None = None
    web_mode: str | None = None
    extra_models: dict[str, bool] | None = None
    model: str | None = None
    text_size: str | None = None
    icons_only: bool | None = None
    list_style: str | None = None
    colour: str | None = None
    reflexion_mode: str | None = None
    image_mode: str | None = None
    agent_enabled: bool | None = None
    browser_enabled: bool | None = None
    browser_visible: bool | None = None
    permission_level: str | None = None
    workspace_mode: str | None = None
    shortcuts: dict[str, str] | None = None
    hello: list[str] | None = None  # [] = back to famille.toml's welcome


def apply(family: Family, person: Person, stored: dict, patch: Patch) -> dict:
    """The new stored settings; PermissionError for something this person may not have, ValueError if invalid."""
    new = {k: (dict(v) if isinstance(v, dict) else v) for k, v in stored.items()}
    if patch.agent_enabled is not None:
        new["agent_enabled"] = patch.agent_enabled
        if not patch.agent_enabled:
            new["workspace_mode"] = "chat"
    if patch.workspace_mode is not None:
        if patch.workspace_mode not in ("chat", "agent"):
            raise ValueError("workspace_mode")
        if patch.workspace_mode == "agent" and not new.get("agent_enabled"):
            raise PermissionError("mia.gent désactivé")
        new["workspace_mode"] = patch.workspace_mode
    for key, where in (patch.shortcuts or {}).items():
        if key not in ("images", "papers", "agent") or where not in ("menu", "settings"):
            raise ValueError("shortcuts")
        new.setdefault("shortcuts", {})[key] = where
    for f, on in (patch.features or {}).items():
        if f not in person.features:
            raise PermissionError(f"feature {f}")
        new.setdefault("features", {})[f] = on
    if patch.web_mode is not None:
        if patch.web_mode not in WEB_MODES:
            raise ValueError("web_mode")
        new["web_mode"] = patch.web_mode
    for m, on in (patch.extra_models or {}).items():
        if m not in person.extra_models:
            raise PermissionError(f"model {m}")
        new.setdefault("extra_models", {})[m] = on
    if patch.model is not None:
        if patch.model not in {m.id for m in menu(family, person, new)}:
            raise PermissionError(f"model {patch.model}")
        new["model"] = patch.model
    if patch.theme is not None:
        if patch.theme not in ("auto", "light", "dark"):
            raise ValueError("theme")
        new["theme"] = patch.theme
    if patch.nickname is not None:
        import unicodedata
        nickname = patch.nickname.strip()
        if len(nickname) > 40 or any(unicodedata.category(c).startswith("C") for c in nickname):
            raise ValueError("nickname")
        new["nickname"] = nickname
    for key in ("reduced_motion", "copy_buttons"):
        if getattr(patch, key) is not None:
            new[key] = getattr(patch, key)
    if patch.text_size is not None:
        if patch.text_size not in TEXT_SIZES:
            raise ValueError("text_size")
        new["text_size"] = patch.text_size
    if patch.icons_only is not None:
        new["icons_only"] = patch.icons_only
    if patch.browser_enabled is not None:
        new["browser_enabled"] = patch.browser_enabled
    if patch.browser_visible is not None:
        new["browser_visible"] = patch.browser_visible
    if patch.permission_level is not None:
        if patch.permission_level not in ("read_only", "ask", "full_auto"):
            raise ValueError("permission_level")
        new["permission_level"] = patch.permission_level
    for key in ("reflexion_mode", "image_mode"):
        value = getattr(patch, key)
        if value is not None:
            if value not in WEB_MODES:
                raise ValueError(key)
            new[key] = value
    if patch.list_style is not None:
        if patch.list_style not in ("groups", "flat"):
            raise ValueError("list_style")
        new["list_style"] = patch.list_style
    if patch.hello is not None:
        import unicodedata
        lines = [line.strip() for line in patch.hello]
        if not any(lines):
            lines = []
        if len(lines) not in (0, 1, 3) or any(len(line) > HELLO_MAX for line in lines) \
                or any(unicodedata.category(c).startswith("C") for line in lines for c in line):
            raise ValueError("hello")
        new["hello"] = lines
    if patch.colour is not None:
        if patch.colour and patch.colour not in {c[0] for c in person.colours}:
            raise PermissionError(f"colour {patch.colour}")
        new["colour"] = patch.colour
    return new


router = APIRouter(prefix="/api/settings")


def _context(request: Request, user):
    state = request.app.state
    return state.family, state.family.for_user(user), state.store.get_settings(user["id"])


@router.get("")
def get_settings(request: Request, user=Depends(current_user)):
    return view(*_context(request, user))


@router.put("")
def put_settings(patch: Patch, request: Request, user=Depends(current_user)):
    family = request.app.state.family
    person = family.for_user(user)
    try:
        new = request.app.state.store.update_settings(user["id"], lambda stored: apply(family, person, stored, patch))
    except PermissionError as e:
        raise HTTPException(403, f"not allowed: {e}") from None
    except ValueError as e:
        raise HTTPException(400, f"invalid: {e}") from None
    return view(family, person, new)


# ---------------------------------------------------------------- model menu: states and preloading
models_router = APIRouter(prefix="/api/models")


@models_router.get("")
async def list_models(request: Request, user=Depends(current_user)):
    family, person, stored = _context(request, user)
    return [{"id": m.id, "name": m.name, "kind": m.kind, "context": m.context,
             "state": await model_state(request.app.state, m.engine) if m.kind == "text" else "asleep"}
            for m in menu(family, person, stored)]


async def model_state(state, engine: str) -> str:
    current = await state.backend.state(engine)
    # A preload counts as loading from the moment it took the slot, before its task has even asked the router;
    # « waiting » (the router makes it wait for another service's answer) is shown as such.
    if state.preloading == engine and current == "asleep":
        return "loading"
    if current == "asleep" and state.preloads.waiting(engine):
        return "waiting" if state.slot.busy else "loading"
    return current


@models_router.post("/{model_id}/load")
async def load_model(model_id: str, request: Request, user=Depends(current_user)):
    """Only an authorised menu id, no prompt or other free body. Latest intention wins server-side."""
    if await request.body():
        raise HTTPException(422, "no body allowed")
    family, person, stored = _context(request, user)
    model = next((m for m in menu(family, person, stored) if m.id == model_id), None)
    if model is None:
        raise HTTPException(404, "no such model")
    state = request.app.state
    await state.preloads.ask(user, model)
    return {"state": await model_state(state, model.engine) if model.kind == "text" else "asleep"}


@router.put('/mail')
async def put_mail(request: Request, user=Depends(current_user)):
    # Parse separately: validation errors must never echo a submitted password, even on malformed input.
    from .tools.mails import FIELDS, EMAIL, cipher
    state = request.app.state
    person = state.family.for_user(user)
    if 'mail' not in person.features:
        raise HTTPException(403, 'mail unavailable')
    try:
        patch = await request.json()
        if not isinstance(patch, dict) or set(patch) - (set(FIELDS) | {'mot_de_passe'}):
            raise ValueError()
        for k, v in patch.items():
            if k in FIELDS and isinstance(FIELDS[k], bool):
                if not isinstance(v, bool):
                    raise ValueError()
            elif not isinstance(v, str) or len(v) > 6000 or '\x00' in v:
                raise ValueError()
            if k in ('adresse', 'nom_expediteur', 'serveur_imap', 'serveur_smtp') and ('\r' in v or '\n' in v):
                raise ValueError()
        if 'adresse' in patch and not EMAIL.fullmatch(patch['adresse']):
            raise ValueError()
        for k in ('serveur_imap', 'serveur_smtp'):
            if k in patch and not re.fullmatch(r'[A-Za-z0-9.-]{1,253}', patch[k]):
                raise ValueError()
        password = patch.pop('mot_de_passe', '')
        if password:
            patch['secret'] = cipher(state.store).encrypt(password.encode()).decode()
        def change(stored):
            stored['mail'] = {**FIELDS, **stored.get('mail', {}), **patch}
            return stored
        new = state.store.update_settings(user['id'], change)
    except Exception:
        raise HTTPException(400, 'invalid mailbox settings') from None
    return view(state.family, person, new)


@router.put("/photo")
async def put_photo(request: Request, user=Depends(current_user)):
    """One small reencoded avatar per account; no original or abandoned uploads retained."""
    from . import files
    mime = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if mime not in files.PHOTOS:
        raise HTTPException(415, "file_type_refused")
    if not files.UPLOADS.acquire(blocking=False):
        raise HTTPException(429, "file_processing_limit")
    try:
        content = bytearray()
        try:
            async with asyncio.timeout(files.UPLOAD_SECONDS):
                async for chunk in request.stream():
                    content += chunk
                    if len(content) > files.MAX_BYTES:
                        raise HTTPException(413, "file_too_large")
        except TimeoutError:
            raise HTTPException(408, "file_processing_limit") from None
        try:
            parsed = await asyncio.to_thread(files.parse_arrival, bytes(content), "profile:" + mime)
        except ValueError as exc:
            code = str(exc) if str(exc) in {"too_many_pixels", "file_invalid", "file_processing_limit"} else "file_processing_limit"
            raise HTTPException(400, code) from None
        family, person, _ = _context(request, user)
        def change(stored):
            stored["profile_photo"] = parsed["photo"]
            return stored
        new = request.app.state.store.update_settings(user["id"], change)
        return view(family, person, new)
    finally:
        files.UPLOADS.release()


@router.get("/photo")
def get_photo(request: Request, user=Depends(current_user)):
    import base64
    from fastapi.responses import Response
    photo = request.app.state.store.get_settings(user["id"]).get("profile_photo")
    if not photo:
        raise HTTPException(404, "no photo")
    return Response(base64.b64decode(photo), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.delete("/photo")
def delete_photo(request: Request, user=Depends(current_user)):
    family, person, _ = _context(request, user)
    def change(stored):
        stored.pop("profile_photo", None)
        return stored
    new = request.app.state.store.update_settings(user["id"], change)
    return view(family, person, new)
