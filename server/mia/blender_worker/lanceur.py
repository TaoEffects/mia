"""Mia Blender desktop worker. Python standard library only."""
import argparse
import base64
import getpass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

CONFIG = Path.home() / ".mia-blender.json"
SCRIPT = Path(__file__).with_name("construire.py")
FILES = ("scene.blend", "objet.glb", "apercu.png")


def blender_path():
    paths = [shutil.which("blender"), "/Applications/Blender.app/Contents/MacOS/Blender"]
    program_files = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    paths.extend(reversed(sorted((program_files / "Blender Foundation").glob("Blender */blender.exe"))))
    return next((str(path) for path in paths if path and Path(path).is_file()), "")


def configure(args):
    if not args.pair:
        if not CONFIG.is_file():
            raise SystemExit("Jumelle d’abord ce PC avec --pair.")
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    url = input("Adresse de Mia (ex. https://mia.example) : ").strip().rstrip("/")
    parts = urllib.parse.urlsplit(url)
    if (parts.scheme not in {"https", "http"} or not parts.hostname or parts.username
            or parts.path or parts.query or parts.fragment):
        raise SystemExit("Entre uniquement l’adresse de Mia, avec https:// ou http://.")
    if parts.scheme == "http" and not args.allow_http:
        raise SystemExit("Utilise HTTPS ou relance avec --allow-http sur un réseau local de confiance.")
    token = getpass.getpass("Jeton affiché dans Mia > Blender : ").strip()
    if len(token) != 43:
        raise SystemExit("Jeton invalide.")
    config = {"url": url, "token": token, "blender": args.blender or blender_path()}
    if not config["blender"]:
        config["blender"] = input("Chemin de Blender : ").strip().strip('"')
    if not Path(config["blender"]).is_file():
        raise SystemExit("Blender introuvable. Indique le chemin avec --blender.")
    fd = os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(config, handle)
    return config


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(config, route, method="POST", body=None):
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    req = urllib.request.Request(config["url"] + "/api/agent/blender/worker/" + route, data=data,
                                 method=method, headers={"Authorization": "Bearer " + config["token"],
                                                         "X-Mia": "1", "Content-Type": "application/zip" if method == "PUT" else "application/json"})
    opener = urllib.request.build_opener(NoRedirect())
    with opener.open(req, timeout=35) as response:
        return json.loads(response.read(8 * 1024 * 1024))


def render(config, job):
    with tempfile.TemporaryDirectory(prefix="mia-blender-") as tmp:
        folder = Path(tmp)
        (folder / "plan.json").write_text(json.dumps(job["plan"]), encoding="utf-8")
        if job.get("texture"):
            (folder / "texture.png").write_bytes(base64.b64decode(job["texture"], validate=True))
        command = [config["blender"], "--background", "--factory-startup", "--disable-autoexec",
                   "--python-exit-code", "1", "--python", str(SCRIPT), "--", tmp]
        with (folder / "blender.log").open("wb") as log:
            process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=280)
        if process.returncode:
            print((folder / "blender.log").read_text(errors="replace")[-2000:], flush=True)
            raise ValueError("Blender n’a pas pu rendre la scène. Consulte la fenêtre du lanceur.")
        if sum((folder / name).stat().st_size for name in FILES) > 24 * 1024 * 1024:
            raise ValueError("Les fichiers Blender dépassent 24 Mio.")
        with zipfile.ZipFile(folder / "result.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            for name in FILES:
                archive.write(folder / name, name)
        return (folder / "result.zip").read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", action="store_true")
    parser.add_argument("--allow-http", action="store_true")
    parser.add_argument("--blender")
    args = parser.parse_args()
    config = configure(args)
    print("Blender attend les tâches de Mia. Laisse cette fenêtre ouverte.", flush=True)
    while True:
        try:
            job = request(config, "next")
            if job:
                print("Rendu de", job["plan"]["title"], flush=True)
                try:
                    result = render(config, job)
                    request(config, job["id"], "PUT", result)
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    print(error, flush=True)
                    request(config, job["id"] + "/failure", body={"error": "Échec du rendu ou du transfert. Consulte le lanceur."})
        except urllib.error.HTTPError as error:
            if error.code in {401, 403}:
                raise SystemExit("Accès refusé. Vérifie le compte ou refais le jumelage avec --pair.") from None
            print("Mia a répondu", error.code, flush=True)
        except (OSError, ValueError) as error:
            print("Connexion à Mia interrompue :", error, flush=True)
        time.sleep(3)


if __name__ == "__main__":
    main()
