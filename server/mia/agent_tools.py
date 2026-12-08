"""Bounded tools for owned static sites; isolated sandbox terminal, code search, checkpoints, planner, FLUX & Blender."""
import asyncio
import difflib
import inspect
import json
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from .agent_assets import generate_flux_asset, run_blender_asset, run_sandbox_command
from .agent_libs import CATALOG, install_library
from .agent_store import ASSET_EXTENSIONS, AgentStore
from .llm import wait_out

IMAGE = "localhost/mia-agent-browser:1.64.1"


def spec(name, description, properties=None, required=None):
    properties = properties or {}
    return {"type": "function", "function": {"name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required or [],
                       "additionalProperties": False}}}


STRING = {"type": "string"}
STEP_SCHEMA = {
    "type": "array", "maxItems": 12, "items": {"type": "object",
        "properties": {"action": {"type": "string", "enum": ["click", "fill", "press", "reload", "wait",
            "expect_visible", "expect_text", "expect_count"]},
            "selector": STRING, "value": STRING, "name": STRING},
        "required": ["action"], "additionalProperties": False}
}

TOOLS = [
    spec("list_files", "Liste les fichiers du projet."),
    spec("read_file", "Lit une portion d'un fichier (max. 120 lignes).",
         {"path": STRING, "start": {"type": "integer", "minimum": 1},
          "offset": {"type": "integer", "minimum": 0, "description": "décalage en caractères pour un fichier minifié"}}, ["path"]),
    spec("search_code", "Recherche ciblée (texte ou regex) dans les fichiers du projet sans tout relire. "
         "Ignore vendor/ et les binaires assets/ par défaut.",
         {"query": {"type": "string", "description": "texte ou motif regex à chercher"},
          "path": {"type": "string", "description": "préfixe de dossier ou fichier spécifique (optionnel)"},
          "regex": {"type": "boolean", "description": "interpréter query comme expression régulière"},
          "include_vendor": {"type": "boolean", "description": "inclure vendor/ dans la recherche"},
          "max_results": {"type": "integer", "minimum": 1, "maximum": 80}}, ["query"]),
    spec("file_outline", "Extrait la structure d'un fichier (fonctions, classes, constantes exportées, sélecteurs CSS, IDs HTML) avec numéros de ligne.",
         {"path": STRING}, ["path"]),
    spec("write_file", "Crée ou remplace un fichier du projet.",
         {"path": STRING, "content": STRING}, ["path", "content"]),
    spec("replace_text", "Remplace une occurrence unique exacte.",
         {"path": STRING, "old": STRING, "new": STRING}, ["path", "old", "new"]),
    spec("create_dir", "Crée un dossier (y compris les dossiers parents) dans le projet autorisé.",
         {"path": STRING}, ["path"]),
    spec("delete_file", "Supprime un fichier autorisé du projet.",
         {"path": STRING}, ["path"]),
    spec("install_library",
         "Installe une bibliothèque web dans vendor/ pour une utilisation 100 % hors ligne (aperçu, tests et export ZIP). "
         "Préinstallées instantanées : " + ", ".join(sorted(CATALOG)) + ". "
         "Peut aussi télécharger en sécurité depuis cdn.jsdelivr.net, unpkg.com ou cdnjs.cloudflare.com. "
         "Sans arguments, liste les bibliothèques préinstallées.",
         {"name": {"type": "string", "description": "nom préinstallé (ex. three, chart.js, lucide, leaflet) ou paquet npm"},
          "url": {"type": "string", "description": "URL https:// directe sur un CDN autorisé (optionnel)"},
          "filename": {"type": "string", "description": "nom de fichier cible dans vendor/ (optionnel)"}}),
    spec("run_terminal", "Exécute une commande dans un terminal isolé sans réseau (Python 3, Node.js, npm, scripts de build/vérification) sur le dossier du projet.",
         {"command": {"type": "string", "description": "commande shell (ex. node --check app.js, python3 script.py)"},
          "timeout_s": {"type": "integer", "minimum": 1, "maximum": 60}}, ["command"]),
    spec("update_plan", "Met à jour le planificateur persistant du projet (conservé même après compaction). "
         "Statuts : pending, in_progress, done, blocked.",
         {"tasks": {"type": "array", "maxItems": 30, "items": {"type": "object",
             "properties": {"id": STRING, "title": STRING,
                            "status": {"type": "string", "enum": ["pending", "in_progress", "done", "blocked"]},
                            "note": STRING},
             "required": ["title", "status"], "additionalProperties": False}}}, ["tasks"]),
    spec("create_checkpoint", "Crée un checkpoint nommé de tous les fichiers actuels du projet pour pouvoir y revenir facilement.",
         {"label": {"type": "string", "description": "nom court du checkpoint (ex. avant refonte physique)"}}, ["label"]),
    spec("list_checkpoints", "Liste les checkpoints disponibles du projet (automatiques et manuels)."),
    spec("restore_checkpoint", "Restaure les fichiers du projet à un checkpoint précis.",
         {"checkpoint_id": STRING}, ["checkpoint_id"]),
    spec("local_server", "Démarre, inspecte ou arrête un serveur web local (127.0.0.1 uniquement) dans le dossier autorisé sur Mac via Mia.bridge.",
         {"action": {"type": "string", "enum": ["start", "status", "stop", "logs"]},
          "command": {"type": "string", "description": "commande pour action=start (ex. node server.js --port 4173)"},
          "port": {"type": "integer", "minimum": 1024, "maximum": 65535},
          "wait_s": {"type": "integer", "minimum": 1, "maximum": 15}}, ["action"]),
    spec("generate_image", "Génère une image ou texture via le service FLUX local et l'enregistre dans assets/<filename>.png.",
         {"prompt": {"type": "string", "description": "description précise de l'image ou texture à générer"},
          "filename": {"type": "string", "description": "nom de fichier cible sans dossier (ex. hero, texture-bois)"},
          "width": {"type": "integer", "minimum": 256, "maximum": 1536},
          "height": {"type": "integer", "minimum": 256, "maximum": 1536}}, ["prompt"]),
    spec("blender_asset", "Accède au service Blender existant pour vérifier le PC Blender, créer un modèle 3D (.glb + aperçu PNG) ou importer le dernier rendu dans assets/.",
         {"action": {"type": "string", "enum": ["status", "create", "import_latest"]},
          "prompt": {"type": "string", "description": "description 3D (pour action=create)"},
          "filename": {"type": "string", "description": "préfixe du fichier dans assets/ (ex. radio -> assets/radio.glb)"},
          "texture": {"type": "boolean", "description": "générer aussi une texture FLUX"},
          "wait_s": {"type": "integer", "minimum": 5, "maximum": 240}}, ["action"]),
    spec("save_notes", "Mémoire structurée du projet : exigences initiales, décisions techniques, travail restant (6000 caractères).",
         {"notes": STRING}, ["notes"]),
    spec("run_checks", "Vérifie le site dans Chromium isolé sur ordinateur et mobile, avec capture d'écran analysable visuellement. "
         "Ajoute des étapes pour les interactions demandées. Pas de code JavaScript arbitraire.",
         {"steps": STEP_SCHEMA}),
    spec("capture_screenshot", "Prend une capture d'écran du rendu réel dans Chromium isolé pour l'inspecter visuellement "
         "(vérifier que l'écran n'est pas vide, que WebGL/Canvas/CSS s'affichent bien).",
         {"viewport": {"type": "string", "enum": ["ordinateur", "mobile", "both"], "description": "ordinateur (défaut), mobile ou both"},
          "full_page": {"type": "boolean", "description": "capturer toute la hauteur de la page"},
          "steps": STEP_SCHEMA}),
    spec("naviguer_web", "Contrôle un navigateur web interactif isolé (ouvrir une URL publique, cliquer e1/e2…, remplir un champ, défiler, onglets, télécharger, reset, restart). "
         "Réservé aux sites dynamiques ou interactions réelles ; en cas de blocage anti-bot, bascule sur chercher_sur_internet.",
         {"action": {"type": "string", "enum": ["open", "click", "fill", "select", "scroll", "wait", "back", "tabs", "new_tab", "switch_tab", "close_tab", "screenshot", "upload", "reset", "restart", "close"]},
          "url": STRING, "element": STRING, "texte": STRING, "valeur": STRING,
          "direction": {"type": "string", "enum": ["down", "up"]},
          "onglet": {"type": "integer", "minimum": 0, "maximum": 10},
          "fichier": STRING, "sensible": {"type": "boolean"}}, ["action"]),
    spec("chercher_sur_internet", "Recherche rapide sur le web via SearXNG (textes et liens). À privilégier pour les requêtes factuelles ou en repli si naviguer_web rencontre un blocage anti-bot.",
         {"requete": {"type": "string", "description": "mots-clés de recherche"}}, ["requete"]),
]

VERIFIER_TOOL_NAMES = frozenset({"list_files", "read_file", "search_code", "file_outline", "run_checks", "capture_screenshot"})
VERIFIER_TOOLS = [t for t in TOOLS if t["function"]["name"] in VERIFIER_TOOL_NAMES]


def _search_code(store: AgentStore, project: str, query: str, path_filter: str = "",
                 use_regex: bool = False, include_vendor: bool = False, max_results: int = 40) -> dict:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query requis")
    if len(query) > 300:
        raise ValueError("query trop long (max 300 caractères)")
    max_results = max(1, min(80, int(max_results)))
    flags = re.IGNORECASE
    try:
        pattern = re.compile(query if use_regex else re.escape(query), flags)
    except re.error as exc:
        raise ValueError(f"regex invalide : {exc}") from None

    matches = []
    files_searched = 0
    for rel in store.files(project):
        if path_filter and not (rel == path_filter or rel.startswith(path_filter.rstrip("/") + "/")):
            continue
        if not include_vendor and rel.startswith("vendor/"):
            continue
        if rel.startswith("assets/") and Path(rel).suffix.lower() in ASSET_EXTENSIONS:
            continue
        files_searched += 1
        try:
            lines = store.read(project, rel).splitlines()
        except OSError:
            continue
        for idx, line in enumerate(lines, 1):
            if pattern.search(line):
                matches.append({"path": rel, "line": idx, "text": line[:240]})
                if len(matches) >= max_results:
                    return {"matches": matches, "truncated": True, "files_searched": files_searched}
    return {"matches": matches, "truncated": False, "files_searched": files_searched}


def _file_outline(store: AgentStore, project: str, path: str) -> dict:
    try:
        text = store.read(project, path)
    except FileNotFoundError:
        return {"error": f"fichier introuvable : {path}", "available_files": store.files(project)}
    lines = text.splitlines()
    ext = Path(path).suffix.lower()
    symbols = []

    if ext in {".js", ".mjs"}:
        js_re = re.compile(
            r"^\s*(?:export\s+(?:default\s+)?)?"
            r"(?:async\s+)?(function\s+[A-Za-z0-9_$]+|class\s+[A-Za-z0-9_$]+|"
            r"(?:const|let|var)\s+[A-Za-z0-9_$]+\s*=\s*(?:async\s+)?(?:\([^)]*\)\s*=>|function\b|[A-Za-z0-9_$]+\s*=>))"
        )
        for i, line in enumerate(lines, 1):
            m = js_re.search(line)
            if m:
                symbols.append({"line": i, "symbol": line.strip()[:140]})
    elif ext == ".css":
        css_re = re.compile(r"^\s*(?:@media|@keyframes|[.#][A-Za-z0-9_-][^{]*|--[A-Za-z0-9_-]+\s*:)")
        for i, line in enumerate(lines, 1):
            if css_re.search(line) and ("{" in line or ":" in line):
                symbols.append({"line": i, "symbol": line.strip()[:140]})
    elif ext == ".html":
        html_re = re.compile(r'<(?:section|header|main|footer|nav|canvas|script|link|form|dialog)\b[^>]*|id=["\']([^"\']+)["\']', re.I)
        for i, line in enumerate(lines, 1):
            if html_re.search(line):
                symbols.append({"line": i, "symbol": line.strip()[:140]})
    else:
        for i, line in enumerate(lines, 1):
            if line.lstrip().startswith("#"):
                symbols.append({"line": i, "symbol": line.strip()[:140]})

    return {"path": path, "total_lines": len(lines), "symbols": symbols[:120], "truncated": len(symbols) > 120}


def _validate_steps(steps):
    if not isinstance(steps, list) or len(steps) > 12:
        raise ValueError("12 étapes maximum")
    actions = {"click", "fill", "press", "reload", "wait", "expect_visible", "expect_text", "expect_count"}
    for step in steps:
        if not isinstance(step, dict) or step.get("action") not in actions:
            raise ValueError("action de vérification invalide")
        if step["action"] not in {"reload", "wait"} and (not isinstance(step.get("selector"), str)
                or not step["selector"] or len(step["selector"]) > 300):
            raise ValueError("sélecteur de vérification invalide")
        if "value" in step and (not isinstance(step["value"], str) or len(step["value"]) > 1000):
            raise ValueError("valeur de vérification invalide")


async def _call_checker(checker, work: Path, steps, *, capture_screenshots: bool = True,
                        viewports: list[str] | None = None, full_page: bool = False):
    """Call checker while staying compatible with 2-argument test doubles `(work, steps)`."""
    params = inspect.signature(checker).parameters
    if len(params) <= 2 and not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return await checker(work, steps)
    return await checker(work, steps, capture_screenshots=capture_screenshots, viewports=viewports, full_page=full_page)


_CONTAINER_SEM: asyncio.Semaphore | None = None


def container_semaphore() -> asyncio.Semaphore:
    """Serialize heavy Podman containers (Chromium / sandbox) so they never spike RAM simultaneously."""
    global _CONTAINER_SEM
    if _CONTAINER_SEM is None:
        _CONTAINER_SEM = asyncio.Semaphore(1)
    return _CONTAINER_SEM


async def browser_checks(work: Path, steps=None, *, capture_screenshots: bool = True,
                         viewports: list[str] | None = None, full_page: bool = False):
    if not shutil.which("podman"):
        return {"available": False, "passed": False, "error": "Le navigateur isolé n'est pas installé."}
    name = "mia-agent-check-" + uuid.uuid4().hex
    proc = None
    payload = {
        "steps": steps or [],
        "capture_screenshots": bool(capture_screenshots),
        "full_page": bool(full_page),
    }
    if viewports:
        payload["viewports"] = viewports
    async with container_semaphore():
        with tempfile.TemporaryDirectory(prefix="mia-check-") as tmp:
            site = Path(tmp) / "site"
            shutil.copytree(work, site)
            # The copy contains only tool-created ordinary files. Never mount the parent/Mia data.
            # Cap physical RAM (384m) while allowing generous swap (2048m total) and high OOM score
            # so Chromium swaps willingly and never evicts llama-server.
            cmd = ["podman", "run", "--rm", "--pull=never", "--name", name,
                   "--network=none", "--read-only", "--cap-drop=all",
                   "--security-opt=no-new-privileges", "--memory=384m", "--memory-swap=2048m",
                   "--oom-score-adj=500", "--cpus=2", "--pids-limit=256", "--shm-size=128m",
                   "--tmpfs=/tmp:rw,nosuid,size=256m", "--tmpfs=/run:rw,nosuid,size=16m",
                   "--volume", f"{site}:/work:ro,Z", "-i", IMAGE]
            try:
                proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                out, err = await asyncio.wait_for(
                    proc.communicate(json.dumps(payload).encode()), timeout=80)
                if proc.returncode:
                    # Never mistake unavailable runtime, timeout or browser crash for a passing test.
                    return {"available": False, "passed": False,
                            "error": "Le navigateur isolé n'a pas pu finir ses vérifications.",
                            "details": err.decode(errors="replace")[-2000:]}
                return json.loads(out)
            except TimeoutError:
                return {"available": False, "passed": False, "error": "Vérifications interrompues après 80 secondes."}
            finally:
                if proc and proc.returncode is None:
                    # Cancel precisely our own container, then reap its host process before returning.
                    async def cleanup():
                        remove = await asyncio.create_subprocess_exec(
                            "podman", "rm", "--force", name,
                            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                        await remove.wait()
                        if proc.returncode is None:
                            proc.kill()
                        await proc.wait()
                    task = asyncio.create_task(cleanup())
                    await wait_out(task)


BRIDGE_FILE_TOOLS = {
    "list_files": "list_files",
    "read_file": "read_file",
    "search_code": "search_code",
    "file_outline": "file_outline",
    "write_file": "write_file",
    "replace_text": "replace_text",
    "create_dir": "create_dir",
    "delete_file": "delete_file",
    "create_checkpoint": "create_checkpoint",
    "list_checkpoints": "list_checkpoints",
    "restore_checkpoint": "restore_checkpoint",
}


def _pack_work_zip_b64(work: Path, max_bytes: int = 8 * 1024 * 1024) -> str | None:
    """Pack ordinary project files into a base64 ZIP for remote browser_check on Mia.bridge."""
    import base64
    import io
    import zipfile
    buf = io.BytesIO()
    total = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(work.rglob("*")):
            if not p.is_file() or p.is_symlink():
                continue
            sz = p.stat().st_size
            if total + sz > max_bytes:
                return None
            total += sz
            zf.write(p, str(p.relative_to(work)).replace("\\", "/"))
    return base64.b64encode(buf.getvalue()).decode("ascii")


async def execute(store: AgentStore, project, name, args, checker=browser_checks, *,
                  reader=None, read_only: bool = False, state=None, owner: str | None = None,
                  model=None, terminal=run_sandbox_command, job_id: str = "",
                  on_approval_wait=None, on_approval_done=None):
    if read_only and name not in VERIFIER_TOOL_NAMES:
        raise ValueError(f"outil interdit en mode vérification lecture seule : {name}")
    from . import permissions as permissions_mod
    perm_level = (
        permissions_mod.normalize_level(state.store.get_settings(owner).get("permission_level"))
        if state is not None and owner
        else "ask"
    )
    proj_info = {}
    if owner:
        try:
            proj_info = store.project(owner, project)
        except KeyError:
            proj_info = {}
    ws_mode = proj_info.get("workspace_mode", "ps5")
    t_mode = proj_info.get("tools_mode", "ps5")

    # Centralized permission check for workspace / terminal tools (browser & bridge have specialized checks below)
    if name not in {"naviguer_web"} and not (
        (ws_mode == "bridge" and name in BRIDGE_FILE_TOOLS)
        or (t_mode == "bridge" and name in {"run_terminal", "local_server"})
    ):
        scope = "terminal" if name == "run_terminal" else "workspace"
        act_key = f"{name}:{args.get('action', '')}" if name == "blender_asset" else name
        dec = permissions_mod.evaluate(
            perm_level, scope, act_key,
            irreversible=(name in {"delete_file", "restore_checkpoint"}),
            workspace_mode=ws_mode,
        )
        if dec.decision == "deny":
            return {"error": dec.reason, "permission_denied": True}

    # Independent routing:
    # - workspace_mode == "bridge": file tools target the user's local Mac/Windows folder (NO silent PS5 fallback!).
    # - tools_mode == "bridge": run_terminal, local_server, run_checks, capture_screenshot target Mia.bridge.
    if owner:
        if ws_mode == "bridge" and name in BRIDGE_FILE_TOOLS:
            from . import bridge as bridge_mod
            mapped = BRIDGE_FILE_TOOLS[name]
            summary = ""
            if name in {"write_file", "replace_text", "create_dir"}:
                summary = f"Modification locale : {str(args.get('path') or '')[:160]}"
            elif name == "delete_file":
                summary = f"Suppression locale : {str(args.get('path') or '')[:160]}"
            elif name in {"create_checkpoint", "restore_checkpoint"}:
                summary = f"Checkpoint local : {str(args.get('label') or args.get('checkpoint_id') or '')[:120]}"
            return await bridge_mod.run_bridge_action(
                store, owner, project, mapped, args,
                summary=summary,
                permission_level=perm_level,
                job_id_ctx=job_id,
                state=state,
                on_approval_wait=on_approval_wait,
                on_approval_done=on_approval_done,
            )
        if t_mode == "bridge" and name == "local_server":
            from . import bridge as bridge_mod
            if not bridge_mod.device_status(store, owner).get("online"):
                return {"error": "Mia.bridge est hors ligne ; impossible de gérer le serveur local sur ton Mac/PC.", "executed_on": "bridge"}
            act = str(args.get("action") or "status")
            bridge_act = "local_server_start" if act == "start" else ("local_server_stop" if act == "stop" else f"local_server_{act}")
            return await bridge_mod.run_bridge_action(
                store, owner, project, bridge_act, args,
                summary=f"Serveur local ({act}) : {str(args.get('command') or '')[:120]}",
                permission_level=perm_level,
                job_id_ctx=job_id,
                state=state,
                on_approval_wait=on_approval_wait,
                on_approval_done=on_approval_done,
            )
        if t_mode == "bridge" and name == "run_terminal":
            from . import bridge as bridge_mod
            if bridge_mod.device_status(store, owner).get("online"):
                return await bridge_mod.run_bridge_action(
                    store, owner, project, "run_command", args,
                    summary=f"Commande locale : {str(args.get('command') or '')[:160]}",
                    permission_level=perm_level,
                    job_id_ctx=job_id,
                    state=state,
                    on_approval_wait=on_approval_wait,
                    on_approval_done=on_approval_done,
                )
            # Never silently fall back to PS5 when project lives on the user's Mac/PC!
            if ws_mode == "bridge":
                return {"error": "Mia.bridge est hors ligne ; impossible d'exécuter la commande sur le dossier local.", "executed_on": "bridge"}
        if t_mode == "bridge" and name in {"run_checks", "capture_screenshot"}:
            from . import bridge as bridge_mod
            if bridge_mod.device_status(store, owner).get("online"):
                steps = args.get("steps", [])
                _validate_steps(steps)
                vp = args.get("viewport", "ordinateur") if name == "capture_screenshot" else "both"
                viewports = ["ordinateur", "mobile"] if vp == "both" else ([vp] if vp in {"ordinateur", "mobile"} else ["ordinateur"])
                payload: dict = {
                    "steps": steps,
                    "capture_screenshots": True,
                    "viewports": viewports,
                    "full_page": bool(args.get("full_page", False)),
                    "use_root": ws_mode == "bridge",
                }
                if ws_mode != "bridge":
                    zip_b64 = _pack_work_zip_b64(store.work(project))
                    if zip_b64:
                        payload["site_zip_b64"] = zip_b64
                if payload.get("use_root") or payload.get("site_zip_b64"):
                    remote = await bridge_mod.run_bridge_action(
                        store, owner, project, "browser_check", payload,
                        summary=f"Vérification navigateur sur Mac/PC ({name})",
                        permission_level=perm_level,
                        job_id_ctx=job_id,
                        state=state,
                        on_approval_wait=on_approval_wait,
                        on_approval_done=on_approval_done,
                    )
                    if isinstance(remote, dict) and (remote.get("available") or ws_mode == "bridge"):
                        return remote
            if ws_mode == "bridge":
                return {"available": False, "passed": False, "executed_on": "bridge",
                        "error": "Mia.bridge est hors ligne ; vérification navigateur locale impossible sur Mac/PC sans basculer sur la PS5."}
    if name in {"read_file", "file_outline", "write_file", "replace_text", "create_dir", "delete_file"} and not isinstance(args.get("path"), str):
        raise ValueError("path doit être un chemin texte")
    if name == "local_server":
        return {"error": "L'outil local_server nécessite l'espace/outils Mia.bridge (Mac/PC). Sur PS5, utilise run_checks ou capture_screenshot.", "executed_on": "ps5"}
    if name == "create_dir":
        from .agent_store import checked_path
        target = checked_path(store.work(project), args["path"])
        target.mkdir(parents=True, exist_ok=True)
        return {"created": args["path"], "executed_on": "ps5"}
    if name == "delete_file":
        from .agent_store import checked_path
        target = checked_path(store.work(project), args["path"])
        if not target.is_file():
            return {"error": f"fichier introuvable : {args['path']}", "executed_on": "ps5"}
        target.unlink()
        return {"deleted": args["path"], "executed_on": "ps5"}
    if name == "list_checkpoints":
        return {"checkpoints": store.checkpoints(project), "executed_on": "ps5"}
    if name == "restore_checkpoint":
        if not owner:
            raise ValueError("propriétaire requis pour restaurer un checkpoint")
        return {**store.restore_checkpoint(owner, project, str(args.get("checkpoint_id") or "")), "executed_on": "ps5"}
    if name == "list_files":
        return {"files": store.files(project)}
    if name == "search_code":
        return _search_code(
            store, project,
            query=args.get("query", ""),
            path_filter=str(args.get("path") or ""),
            use_regex=bool(args.get("regex", False)),
            include_vendor=bool(args.get("include_vendor", False)),
            max_results=int(args.get("max_results", 40)),
        )
    if name == "file_outline":
        return _file_outline(store, project, args["path"])
    if name == "read_file":
        try:
            text = store.read(project, args["path"])
        except FileNotFoundError:
            return {
                "error": f"fichier introuvable : {args['path']}",
                "available_files": store.files(project),
                "recovery_hint": "Vérifie le chemin exact dans available_files ou crée le fichier avec write_file.",
            }
        if "offset" in args:
            offset = max(0, int(args["offset"]))
            return {"path": args["path"], "content": text[offset:offset+24000],
                    "next_offset": offset+24000 if len(text) > offset+24000 else None}
        lines = text.splitlines()
        start = max(0, int(args.get("start", 1))-1)
        part = "\n".join(lines[start:start+120])
        return {"path": args["path"], "start": start+1, "total_lines": len(lines),
                "content": part[:24000], "truncated": len(part) > 24000,
                "hint": "utilise offset pour la suite d'une ligne longue" if len(part) > 24000 else ""}
    if name == "install_library":
        lib_name = args.get("name")
        lib_url = args.get("url")
        lib_filename = args.get("filename")
        if lib_name is not None and not isinstance(lib_name, str):
            raise ValueError("name doit être un texte")
        if lib_url is not None and not isinstance(lib_url, str):
            raise ValueError("url doit être un texte")
        if lib_filename is not None and not isinstance(lib_filename, str):
            raise ValueError("filename doit être un texte")
        return await install_library(store, project, name=lib_name, url=lib_url, filename=lib_filename, reader=reader)
    if name == "run_terminal":
        return await terminal(store, project, args.get("command", ""), timeout_s=int(args.get("timeout_s", 30)))
    if name == "update_plan":
        saved = store.save_plan(project, args.get("tasks", []))
        done = sum(1 for t in saved if t["status"] == "done")
        return {"plan": saved, "done": done, "total": len(saved)}
    if name == "create_checkpoint":
        cp = store.create_checkpoint(project, str(args.get("label") or "checkpoint"), auto=False)
        return {"checkpoint": cp}
    if name == "generate_image":
        if state is None or owner is None:
            raise ValueError("service FLUX indisponible dans ce contexte")
        return await generate_flux_asset(
            state, store, owner, project,
            prompt=args.get("prompt", ""),
            filename=str(args.get("filename") or "image"),
            width=int(args.get("width", 1024)),
            height=int(args.get("height", 1024)),
        )
    if name == "blender_asset":
        if state is None or owner is None:
            raise ValueError("service Blender indisponible dans ce contexte")
        return await run_blender_asset(
            state, store, owner, project, model,
            action=str(args.get("action") or "status"),
            prompt=str(args.get("prompt") or ""),
            filename=str(args.get("filename") or "objet"),
            texture=bool(args.get("texture", True)),
            wait_s=int(args.get("wait_s", 150)),
        )
    if name == "save_notes":
        if not isinstance(args.get("notes"), str):
            raise ValueError("notes doit être un texte")
        store.notes(project, args["notes"])
        return {"saved": "mémoire du projet"}
    if name == "run_checks":
        steps = args.get("steps", [])
        _validate_steps(steps)
        return await _call_checker(checker, store.work(project), steps, capture_screenshots=True)
    if name == "capture_screenshot":
        steps = args.get("steps", [])
        _validate_steps(steps)
        vp = args.get("viewport", "ordinateur")
        viewports = ["ordinateur", "mobile"] if vp == "both" else ([vp] if vp in {"ordinateur", "mobile"} else ["ordinateur"])
        full_page = bool(args.get("full_page", False))
        return await _call_checker(checker, store.work(project), steps, capture_screenshots=True,
                                   viewports=viewports, full_page=full_page)
    if name == "naviguer_web":
        bm = getattr(state, "browser", None) if state is not None else None
        if bm is None or not owner:
            return {"error": "Navigateur interactif indisponible dans ce contexte."}
        return await bm.execute_action(owner, args, project=project, job_id=job_id)
    if name == "chercher_sur_internet":
        searcher = getattr(state, "searcher", None) if state is not None else None
        if searcher is None:
            return {"error": "Recherche Internet indisponible dans ce contexte."}
        query = str(args.get("requete") or "").strip()[:300]
        if not query:
            return {"error": "requete requis"}
        from . import web
        found = await searcher.search(query, "fr")
        return {
            "query": query,
            "text": web.tool_result(found, "fr"),
            "sources": [{"title": s.title, "url": s.url} for s in found],
            "count": len(found),
        }
    if name not in {"write_file", "replace_text"}:
        raise ValueError("outil inconnu")
    path = args["path"]
    try:
        before = store.read(project, path)
    except FileNotFoundError:
        before = ""
    if name == "write_file":
        if not isinstance(args.get("content"), str):
            raise ValueError("content doit être un texte")
        after = args["content"]
    else:
        if not isinstance(args.get("old"), str) or not isinstance(args.get("new"), str):
            raise ValueError("old et new doivent être des textes")
        old = args["old"]
        count = before.count(old) if old else 0
        if not old or count != 1:
            if count == 0:
                first_line = old.splitlines()[0].strip() if old.splitlines() else ""
                near = [i + 1 for i, line in enumerate(before.splitlines()) if first_line and first_line[:30] in line][:5]
                hint = (f"Lignes proches contenant le début : {near}. " if near else "") + "Relis le fichier avec read_file avant de réessayer."
                return {"error": "ancien texte absent : relis le fichier", "recovery_hint": hint}
            return {"error": f"ancien texte non unique ({count} occurrences) : inclus plus de contexte autour.",
                    "recovery_hint": "Ajoute 2-3 lignes de contexte autour de old pour le rendre unique."}
        after = before.replace(old, args["new"], 1)
    try:
        store.write(project, path, after)
    except ValueError as exc:
        msg = str(exc)
        hint = "Utilise install_library pour les bibliothèques externes ou découpe ton code en plusieurs modules." if "trop long" in msg else ""
        if hint:
            return {"error": msg, "recovery_hint": hint}
        raise
    before_lines, after_lines = before.splitlines(), after.splitlines()
    diff = list(difflib.unified_diff(before_lines, after_lines, fromfile=path, tofile=path, lineterm=""))
    changes = difflib.SequenceMatcher(a=before_lines, b=after_lines).get_opcodes()
    added = sum(j2-j1 for kind, i1, i2, j1, j2 in changes if kind in {"insert", "replace"})
    removed = sum(i2-i1 for kind, i1, i2, j1, j2 in changes if kind in {"delete", "replace"})
    return {"saved": path, "added": added, "removed": removed, "diff": "\n".join(diff)[:8000]}
