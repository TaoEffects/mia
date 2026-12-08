#!/usr/bin/env python3
"""Mia.bridge — Local Mac/Windows workspace worker for Mia.gent (Python stdlib only).

Security model:
- Outbound polling only: zero inbound ports opened on the Mac or Windows machine.
- Authenticated with Bearer token + per-request HMAC-SHA256 signature & timestamp anti-replay.
- Strictly confined to ONE user-chosen root folder (symlinks escaping root & secret files blocked).
- Commands run without shell=True, allowlisted binaries only, sanitized env, and macOS sandbox-exec
  Seatbelt isolation (writes restricted to root + private temp dir, network denied).
- Separate local checkpoints (manual & automatic) stored outside the project in ~/.mia-bridge/checkpoints/.
"""
import argparse
import base64
import difflib
import functools
import getpass
import hashlib
import hmac
import http.server
import io
import json
import os
import platform
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

ALLOW_WINDOWS_EXEC = False

CONFIG = Path.home() / ".mia-bridge.json"
CHECKPOINTS_ROOT = Path.home() / ".mia-bridge" / "checkpoints"
MAX_FILE_BYTES = 160_000
MAX_AUTO_CHECKPOINTS = 10
MAX_MANUAL_CHECKPOINTS = 20

FORBIDDEN_NAMES = {
    ".env", ".env.local", ".env.production", ".env.development",
    "id_rsa", "id_ed25519", "id_ecdsa", ".npmrc", ".pypirc", ".netrc",
}
FORBIDDEN_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".kdbx"}
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist", "build", ".mia-bridge"}


def is_sensitive_path(rel: str) -> bool:
    parts = Path(rel).parts
    if any(p in {".ssh", ".gnupg", ".aws"} for p in parts):
        return True
    if len(parts) >= 2 and parts[0] == ".git" and parts[1] == "config":
        return True
    name = parts[-1].lower() if parts else ""
    if name in FORBIDDEN_NAMES or name.startswith(".env."):
        return True
    if Path(name).suffix.lower() in FORBIDDEN_SUFFIXES:
        return True
    return False


def safe_path(root: Path, rel: str) -> Path:
    if not isinstance(rel, str) or not rel.strip() or rel.startswith("/") or rel.startswith("\\"):
        raise ValueError("chemin relatif invalide")
    if is_sensitive_path(rel):
        raise ValueError(f"accès refusé au fichier sensible : {rel}")
    resolved_root = root.resolve()
    candidate = (resolved_root / rel).resolve()
    try:
        candidate.relative_to(resolved_root)
    except ValueError:
        raise ValueError("chemin hors du dossier autorisé") from None
    return candidate


def list_workspace_files(root: Path) -> list[str]:
    out = []
    resolved_root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            full = Path(dirpath) / fname
            if full.is_symlink():
                continue
            rel = str(full.relative_to(resolved_root)).replace("\\", "/")
            if is_sensitive_path(rel):
                continue
            out.append(rel)
            if len(out) >= 1500:
                return out
    return out


def _cp_dir(root: Path) -> Path:
    key = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]
    d = CHECKPOINTS_ROOT / key
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load_cp_index(root: Path) -> list[dict]:
    idx = _cp_dir(root) / "index.json"
    if not idx.is_file():
        return []
    try:
        return json.loads(idx.read_text(encoding="utf-8"))
    except ValueError:
        return []


def _save_cp_index(root: Path, entries: list[dict]):
    idx = _cp_dir(root) / "index.json"
    idx.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")


def create_checkpoint(root: Path, label: str, auto: bool = True, source_dir: Path | None = None) -> dict:
    cp_id = uuid.uuid4().hex[:12]
    now = time.time()
    dest = _cp_dir(root) / cp_id
    src = source_dir if source_dir is not None else root
    files_copied = 0
    for rel in list_workspace_files(src):
        sp = src / rel
        if sp.is_file() and sp.stat().st_size <= MAX_FILE_BYTES * 4:
            tp = dest / rel
            tp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sp, tp)
            files_copied += 1
    entry = {"id": cp_id, "label": (label or "checkpoint")[:120], "auto": bool(auto), "created": now, "files_count": files_copied}
    entries = _load_cp_index(root)
    entries.insert(0, entry)
    # Keep manual and auto retention pools strictly separate
    limit = MAX_AUTO_CHECKPOINTS if auto else MAX_MANUAL_CHECKPOINTS
    same = [e for e in entries if bool(e.get("auto")) == bool(auto)]
    if len(same) > limit:
        drop_ids = {e["id"] for e in same[limit:]}
        entries = [e for e in entries if e["id"] not in drop_ids]
        for old_id in drop_ids:
            shutil.rmtree(_cp_dir(root) / old_id, ignore_errors=True)
    _save_cp_index(root, entries)
    return entry


def restore_checkpoint(root: Path, cp_id: str) -> dict:
    entries = _load_cp_index(root)
    match = next((e for e in entries if e["id"] == cp_id), None)
    if not match:
        raise ValueError("checkpoint introuvable")
    src = _cp_dir(root) / cp_id
    if not src.is_dir():
        raise ValueError("données du checkpoint introuvables")
    # Snapshot current state as safety checkpoint before restoring
    create_checkpoint(root, f"avant restauration ({match['label'][:40]})", auto=True)
    restored = []
    for p in src.rglob("*"):
        if p.is_file() and not p.is_symlink():
            rel = str(p.relative_to(src)).replace("\\", "/")
            target = safe_path(root, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)
            restored.append(rel)
    return {"restored": cp_id, "label": match["label"], "files_count": len(restored)}


def _esc_sb(p: Path) -> str:
    return str(p.resolve()).replace("\\", "\\\\").replace('"', '\\"')


def _sandbox_cmd_macos(argv: list[str], root: Path, tmp_dir: Path) -> list[str]:
    """Wrap command in macOS Seatbelt sandbox-exec:
    - Denies reading sensitive user directories/files outside the authorized root (~/.ssh, Keychains,
      ~/.aws, ~/.gnupg, ~/Documents, ~/Desktop, ~/Downloads, ~/.mia-bridge.json, shell histories, etc.)
    - Explicitly re-allows reading & writing inside the authorized root + private temp dir.
    - Blocks all network access.
    """
    if not shutil.which("sandbox-exec"):
        return argv
    home = Path.home().resolve()
    r_esc = _esc_sb(root)
    t_esc = _esc_sb(tmp_dir)
    deny_subpaths = [
        home / ".ssh", home / ".gnupg", home / ".aws", home / ".kube", home / ".config",
        home / ".mia-bridge",
        home / "Library" / "Keychains", home / "Library" / "Cookies",
        home / "Library" / "Mail", home / "Library" / "Messages",
        home / "Documents", home / "Desktop", home / "Downloads",
    ]
    deny_literals = [
        home / ".mia-bridge.json", home / ".mia-blender.json",
        home / ".netrc", home / ".npmrc", home / ".pypirc",
        home / ".zsh_history", home / ".bash_history",
    ]
    deny_rules = "\n".join(
        [f'(deny file-read* (subpath "{_esc_sb(d)}"))' for d in deny_subpaths]
        + [f'(deny file-read* (literal "{_esc_sb(f)}"))' for f in deny_literals]
    )
    bin_allow = ""
    if argv:
        bp = Path(argv[0])
        if bp.is_absolute():
            # Allow reading the runtime binary/venv prefix (e.g. if python3 is inside a venv under ~/Documents)
            prefix = bp.parent.parent if bp.parent.name == "bin" else bp.parent
            bin_allow = f'\n(allow file-read* (subpath "{_esc_sb(prefix)}"))'
    profile = (
        "(version 1)\n"
        "(deny default)\n"
        "(allow process-exec process-fork sysctl-read mach-lookup)\n"
        "(allow file-read*)\n"
        f"{deny_rules}\n"
        f'(allow file-read* (subpath "{r_esc}") (subpath "{t_esc}")){bin_allow}\n'
        f'(allow file-write* (subpath "{r_esc}") (subpath "{t_esc}") (literal "/dev/null") (literal "/dev/tty"))\n'
        "(deny network*)\n"
    )
    return ["sandbox-exec", "-p", profile, *argv]


def run_isolated_command(root: Path, command: str, allowed_bins: list[str], timeout_s: int = 30) -> dict:
    if os.name == "nt" and not ALLOW_WINDOWS_EXEC:
        raise ValueError("Exécution de commandes désactivée par défaut sur Windows (faute de sandbox OS ; relancer avec --allow-windows-exec pour activer).")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("commande vide")
    if len(command) > 2000:
        raise ValueError("commande trop longue")
    timeout_s = max(1, min(120, int(timeout_s)))
    argv = shlex.split(command, posix=(os.name != "nt"))
    if not argv:
        raise ValueError("commande vide")
    bin_name = Path(argv[0]).name.lower()
    allowed = {b.lower() for b in allowed_bins}
    if bin_name not in allowed:
        raise ValueError(f"exécutable non autorisé : {bin_name} (autorisés : {', '.join(sorted(allowed))})")

    resolved_bin = shutil.which(argv[0])
    if not resolved_bin and bin_name in {"python", "python3"}:
        resolved_bin = shutil.which("python3") or sys.executable
    if not resolved_bin and bin_name == "blender" and Path("/Applications/Blender.app/Contents/MacOS/Blender").is_file():
        resolved_bin = "/Applications/Blender.app/Contents/MacOS/Blender"
    if not resolved_bin:
        raise ValueError(f"exécutable introuvable sur cette machine : {argv[0]}")
    argv[0] = resolved_bin

    # Snapshot before running to detect real changes & save retrospective checkpoint
    before_files = {}
    for rel in list_workspace_files(root):
        p = root / rel
        try:
            if p.stat().st_size <= MAX_FILE_BYTES * 4:
                before_files[rel] = p.read_bytes()
        except OSError:
            pass

    with tempfile.TemporaryDirectory(prefix="mia-bridge-cmd-") as tmp:
        tmp_path = Path(tmp)
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        if os.name == "nt":
            env["USERPROFILE"] = str(tmp_path)
            env["SystemRoot"] = os.environ.get("SystemRoot", r"C:\Windows")
        final_argv = _sandbox_cmd_macos(argv, root, tmp_path) if sys.platform == "darwin" else argv
        try:
            proc = subprocess.run(
                final_argv,
                cwd=str(root.resolve()),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "exit_code": -1, "error": f"Commande interrompue après {timeout_s} s.", "stdout": "", "stderr": ""}

        changed = []
        for rel in list_workspace_files(root):
            p = root / rel
            try:
                if p.stat().st_size <= MAX_FILE_BYTES * 4 and p.read_bytes() != before_files.get(rel):
                    changed.append(rel)
            except OSError:
                pass
        if changed:
            snap = tmp_path / "pre"
            snap.mkdir()
            for rel, data in before_files.items():
                tp = snap / rel
                tp.parent.mkdir(parents=True, exist_ok=True)
                tp.write_bytes(data)
            create_checkpoint(root, f"avant commande ({command[:40]})", auto=True, source_dir=snap)

        return {
            "available": True,
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": proc.stdout.decode(errors="replace")[:12000],
            "stderr": proc.stderr.decode(errors="replace")[:12000],
            "changed_files": changed[:40],
            "sandboxed": sys.platform == "darwin" and bool(shutil.which("sandbox-exec")),
        }


def _find_chrome_bin() -> str:
    candidates = [
        shutil.which("chromium"),
        shutil.which("google-chrome"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    return next((c for c in candidates if c and Path(c).is_file()), "")


def run_browser_check(root: Path, payload: dict) -> dict:
    """Offload capture_screenshot / run_checks to the local Mac/PC browser (Playwright or headless Chrome)."""
    viewports = payload.get("viewports") or ["ordinateur"]
    vp_sizes = {"ordinateur": (1280, 800), "mobile": (390, 844)}
    with tempfile.TemporaryDirectory(prefix="mia-bridge-web-") as tmp:
        site_dir = Path(tmp) / "site"
        if payload.get("use_root"):
            site_dir = root.resolve()
        else:
            zip_b64 = payload.get("site_zip_b64")
            if not zip_b64:
                return {"available": False, "passed": False, "error": "archive du site manquante"}
            site_dir.mkdir()
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(zip_b64)), "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    rel = Path(info.filename)
                    if rel.is_absolute() or ".." in rel.parts:
                        continue
                    target = (site_dir / rel).resolve()
                    target.relative_to(site_dir.resolve())
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(info))

        if not (site_dir / "index.html").is_file():
            return {"available": True, "passed": False, "results": [{"name": "ouverture", "pass": False, "error": "index.html introuvable"}]}

        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(site_dir)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{srv.server_port}"
        try:
            # Prefer Playwright if installed on the Mac/PC for full steps + JS error capture
            try:
                from playwright.sync_api import sync_playwright, expect  # type: ignore
                results, screenshots = [], {}
                with sync_playwright() as p:
                    browser = p.chromium.launch()
                    for label in viewports:
                        w, h = vp_sizes.get(label, (1280, 800))
                        ctx = browser.new_context(viewport={"width": w, "height": h}, service_workers="block")
                        errs = []
                        page = ctx.new_page()
                        page.on("pageerror", lambda e, errs=errs: errs.append(str(e)[:400]))
                        page.goto(origin + "/index.html", wait_until="load", timeout=10000)
                        page.wait_for_timeout(350)
                        results.append({"name": f"{label} : ouverture (Mac/PC)", "pass": True})
                        for i, st in enumerate((payload.get("steps") or [])[:12]):
                            try:
                                op, sel, val = st.get("action"), str(st.get("selector", "")), str(st.get("value", ""))
                                loc = page.locator(sel) if sel else None
                                if op == "click": loc.click(timeout=2500)
                                elif op == "fill": loc.fill(val, timeout=2500)
                                elif op == "press": loc.press(val, timeout=2500)
                                elif op == "wait": page.wait_for_timeout(min(3000, max(50, int(val or "400"))))
                                elif op == "expect_visible": expect(loc).to_be_visible(timeout=2500)
                                elif op == "expect_text": expect(loc).to_contain_text(val, timeout=2500)
                                results.append({"name": f"{label} : {st.get('name') or f'étape {i+1}'}", "pass": True})
                            except Exception as exc:
                                results.append({"name": f"{label} : {st.get('name') or f'étape {i+1}'}", "pass": False, "error": str(exc)[:400]})
                        results.append({"name": f"{label} : JavaScript", "pass": not errs, **({"error": "\n".join(errs)} if errs else {})})
                        raw = page.screenshot(type="jpeg", quality=68, full_page=bool(payload.get("full_page")), timeout=8000)
                        screenshots[label] = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
                        ctx.close()
                    browser.close()
                return {"available": True, "passed": all(r["pass"] for r in results), "results": results, "screenshots": screenshots, "via": "bridge-playwright"}
            except ImportError:
                pass

            # Fallback: system headless Chrome / Brave / Edge (no extra Python deps needed)
            chrome = _find_chrome_bin()
            if not chrome:
                return {"available": False, "passed": False, "error": "Aucun navigateur headless trouvé sur le Mac/PC (bascule automatique sur PS5)."}
            results, screenshots = [], {}
            for label in viewports:
                w, h = vp_sizes.get(label, (1280, 800))
                shot_file = Path(tmp) / f"shot-{label}.png"
                cmd = [
                    chrome, "--headless=new", "--disable-gpu-sandbox", "--no-first-run",
                    "--disable-default-apps", f"--window-size={w},{h}",
                    f"--screenshot={shot_file}", f"{origin}/index.html",
                ]
                proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=20)
                if proc.returncode == 0 and shot_file.is_file():
                    screenshots[label] = "data:image/png;base64," + base64.b64encode(shot_file.read_bytes()).decode("ascii")
                    results.append({"name": f"{label} : rendu navigateur (Mac/PC)", "pass": True})
                else:
                    results.append({"name": f"{label} : rendu navigateur (Mac/PC)", "pass": False, "error": proc.stderr.decode(errors="replace")[:300]})
            return {"available": True, "passed": all(r["pass"] for r in results), "results": results, "screenshots": screenshots, "via": "bridge-chrome"}
        finally:
            srv.shutdown()


def execute_action(root: Path, action: str, payload: dict) -> dict:
    if action == "list_files":
        return {"files": list_workspace_files(root)}
    if action == "read_file":
        p = safe_path(root, payload["path"])
        if not p.is_file():
            return {"error": f"fichier introuvable : {payload['path']}", "available_files": list_workspace_files(root)[:80]}
        text = p.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        start = max(0, int(payload.get("start", 1)) - 1)
        part = "\n".join(lines[start:start + 120])
        return {"path": payload["path"], "start": start + 1, "total_lines": len(lines),
                "content": part[:24000], "truncated": len(part) > 24000}
    if action == "search_code":
        query = str(payload.get("query") or "")
        if not query.strip():
            raise ValueError("query requis")
        flags = re.IGNORECASE
        pat = re.compile(query if payload.get("regex") else re.escape(query), flags)
        pf = str(payload.get("path") or "")
        matches = []
        for rel in list_workspace_files(root):
            if pf and not (rel == pf or rel.startswith(pf.rstrip("/") + "/")):
                continue
            try:
                lines = (root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for idx, line in enumerate(lines, 1):
                if pat.search(line):
                    matches.append({"path": rel, "line": idx, "text": line[:240]})
                    if len(matches) >= 50:
                        return {"matches": matches, "truncated": True}
        return {"matches": matches, "truncated": False}
    if action in {"write_file", "replace_text"}:
        p = safe_path(root, payload["path"])
        before = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
        if action == "write_file":
            after = str(payload.get("content", ""))
            if len(after.encode("utf-8")) > MAX_FILE_BYTES:
                raise ValueError("fichier trop volumineux (max 160 ko)")
        else:
            old = str(payload.get("old", ""))
            new = str(payload.get("new", ""))
            cnt = before.count(old) if old else 0
            if not old or cnt != 1:
                return {"error": f"ancien texte {'absent' if cnt == 0 else f'non unique ({cnt} occurrences)'}"}
            after = before.replace(old, new, 1)
        if before and before != after and len(before.encode("utf-8")) >= 400:
            create_checkpoint(root, f"avant modification de {payload['path']}", auto=True)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(after, encoding="utf-8")
        bl, al = before.splitlines(), after.splitlines()
        diff = list(difflib.unified_diff(bl, al, fromfile=payload["path"], tofile=payload["path"], lineterm=""))
        changes = difflib.SequenceMatcher(a=bl, b=al).get_opcodes()
        added = sum(j2 - j1 for k, i1, i2, j1, j2 in changes if k in {"insert", "replace"})
        removed = sum(i2 - i1 for k, i1, i2, j1, j2 in changes if k in {"delete", "replace"})
        return {"saved": payload["path"], "added": added, "removed": removed, "diff": "\n".join(diff)[:8000]}
    if action == "create_checkpoint":
        return {"checkpoint": create_checkpoint(root, str(payload.get("label") or "point manuel"), auto=False)}
    if action == "list_checkpoints":
        return {"checkpoints": _load_cp_index(root)}
    if action == "restore_checkpoint":
        return restore_checkpoint(root, str(payload.get("checkpoint_id") or ""))
    if action == "run_command":
        return run_isolated_command(
            root,
            str(payload.get("command") or ""),
            list(payload.get("_allowed_bins") or ["node", "python3", "git"]),
            timeout_s=int(payload.get("timeout_s", 30)),
        )
    if action == "browser_check":
        return run_browser_check(root, payload)
    raise ValueError(f"action Mia.bridge inconnue : {action}")


def sign_request(secret: str, ts: str, method: str, path: str, body_bytes: bytes) -> str:
    body_hash = hashlib.sha256(body_bytes).hexdigest()
    msg = f"{ts}\n{method.upper()}\n{path}\n{body_hash}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api_call(config: dict, route: str, body=None):
    path = "/api/agent/bridge/worker/" + route
    data = json.dumps(body).encode("utf-8") if body is not None else b""
    ts = f"{time.time():.3f}"
    sig = sign_request(config["secret"], ts, "POST", path, data)
    req = urllib.request.Request(
        config["url"] + path,
        data=data,
        method="POST",
        headers={
            "Authorization": "Bearer " + config["token"],
            "X-Mia": "1",
            "X-Mia-Bridge-Ts": ts,
            "X-Mia-Bridge-Sig": sig,
            "Content-Type": "application/json",
        },
    )
    opener = urllib.request.build_opener(NoRedirect())
    with opener.open(req, timeout=35) as resp:
        raw = resp.read(4 * 1024 * 1024).decode("utf-8")
        return json.loads(raw) if raw.strip() else None


def pick_folder_interactive() -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        chosen = filedialog.askdirectory(title="Choisis le dossier autorisé pour Mia.bridge")
        root.destroy()
        if chosen:
            return chosen
    except Exception:
        pass
    return input("Chemin du dossier local autorisé : ").strip().strip('"')


def configure(args) -> dict:
    if not args.pair:
        if not CONFIG.is_file():
            raise SystemExit("Jumelle d'abord cet appareil avec --pair.")
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
        if args.root:
            cfg["root"] = str(Path(args.root).expanduser().resolve())
        return cfg

    url = (args.url or input("Adresse de Mia (ex. https://mia.example.org ou http://mia.local:3000) : ")).strip().rstrip("/")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in {"https", "http"} or not parts.hostname:
        raise SystemExit("Adresse invalide.")
    if parts.scheme == "http" and not args.allow_http:
        raise SystemExit("Utilise HTTPS ou ajoute --allow-http sur ton réseau local de confiance.")
    token = getpass.getpass("Jeton Mia.bridge (43 car.) : ").strip()
    secret = getpass.getpass("Clé HMAC Mia.bridge : ").strip()
    if len(token) != 43 or len(secret) < 20:
        raise SystemExit("Jeton ou clé HMAC invalide.")
    root_raw = args.root or pick_folder_interactive()
    root_path = Path(root_raw).expanduser().resolve()
    if not root_path.is_dir():
        raise SystemExit(f"Dossier introuvable : {root_path}")
    cfg = {"url": url, "token": token, "secret": secret, "root": str(root_path)}
    fd = os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
    return cfg


def main():
    parser = argparse.ArgumentParser(description="Mia.bridge — worker local Mac/Windows pour Mia.gent")
    parser.add_argument("--pair", action="store_true", help="Jumeler cet appareil avec Mia")
    parser.add_argument("--url", help="Adresse de Mia")
    parser.add_argument("--root", help="Dossier local autorisé")
    parser.add_argument("--allow-http", action="store_true", help="Autoriser HTTP sur le réseau local")
    parser.add_argument("--allow-windows-exec", action="store_true", help="Autoriser l'exécution de commandes sur Windows (désactivé par défaut)")
    args = parser.parse_args()
    global ALLOW_WINDOWS_EXEC
    ALLOW_WINDOWS_EXEC = bool(args.allow_windows_exec)
    cfg = configure(args)
    root = Path(cfg["root"]).resolve()
    if not root.is_dir():
        raise SystemExit(f"Dossier autorisé introuvable : {root}")

    caps = [b for b in ("node", "npm", "python3", "python", "git", "blender") if shutil.which(b)]
    if sys.platform == "darwin" and Path("/Applications/Blender.app/Contents/MacOS/Blender").is_file() and "blender" not in caps:
        caps.append("blender")

    api_call(cfg, "hello", {
        "device_name": socket.gethostname()[:60],
        "os_name": f"{platform.system()} {platform.machine()}"[:40],
        "root_label": root.name[:120],
        "capabilities": caps,
    })
    print(f"Mia.bridge connecté sur {cfg['url']} — dossier autorisé : {root}", flush=True)
    while True:
        try:
            job = api_call(cfg, "next")
            if job:
                print(f"→ [{job['action']}] {job['id'][:8]}", flush=True)
                try:
                    res = execute_action(root, job["action"], job.get("payload") or {})
                    api_call(cfg, f"{job['id']}/result", res)
                except Exception as exc:
                    print(f"  erreur : {exc}", flush=True)
                    api_call(cfg, f"{job['id']}/failure", {"error": str(exc)[:500]})
                continue
        except urllib.error.HTTPError as err:
            if err.code in {401, 403}:
                raise SystemExit("Accès refusé. Refais le jumelage avec --pair.") from None
            print("Mia a répondu", err.code, flush=True)
        except (OSError, ValueError) as err:
            print("Connexion interrompue :", err, flush=True)
        time.sleep(1.5)


if __name__ == "__main__":
    main()
