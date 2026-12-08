"""Tests for Mia.gent improvements: offline libraries, safe CDN download, vision screenshots,
loop detection, structured compaction, full autonomy, resume/recovery, and independent verification."""
import asyncio
import io
import json
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from mia.agent_libs import available_preinstalled, install_library, validate_cdn_url
from mia.agent_runner import (
    LoopDetector,
    build_resume_prompt,
    compact,
    estimate,
    parse_verdict,
    repair_history,
    strip_images,
    wants_permission_to_continue,
)
from mia.agent_store import AgentStore
from mia.agent_tools import execute
from mia.fetch import Reader
from mia.llm import FakeBackend, Piece
from mia.router import Interrupted


class Scripted(FakeBackend):
    def __init__(self, script):
        super().__init__(delay=0)
        self.script = iter(script)
        self.requests = []
        self.options = []

    async def stream(self, messages, model, options):
        self.requests.append([dict(m) for m in messages])
        self.options.append(dict(options))
        response = next(self.script)
        if isinstance(response, Exception):
            raise response
        if isinstance(response, list):
            yield Piece("tool", json.dumps(response))
        else:
            yield Piece("text", response)
        yield Piece("metrics", json.dumps({"usage": {"prompt_tokens": 300, "completion_tokens": 50}}))


def call(name, args):
    return {"id": name, "name": name, "arguments": json.dumps(args)}


def enable(client):
    assert client.put("/api/settings", json={"agent_enabled": True}).status_code == 200


# 1. Preinstalled libraries + safe CDN download + offline ZIP export
def test_preinstalled_libraries_and_offline_export(app, tao):
    enable(tao)
    p = tao.post("/api/agent/projects", json={"name": "Scene 3D"}).json()
    store = app.state.agent_store

    libs = available_preinstalled()
    names = {lib["name"] for lib in libs}
    assert {"three", "chart.js", "lucide", "marked"} <= names

    res = asyncio.run(execute(store, p["id"], "install_library", {"name": "three"}))
    assert "vendor/three.min.js" in res["installed"]
    assert "vendor/three.module.min.js" in res["installed"]
    assert res["source"] == "preinstalled"

    # Preview serves vendor files cleanly under strict CSP
    anon = TestClient(app)
    r = anon.get(p["preview_url"].replace("index.html", "vendor/three.min.js"))
    assert r.status_code == 200
    assert len(r.content) > 100_000

    # Export ZIP bundles vendor files for 100% offline use
    store.write(p["id"], "index.html", '<script src="vendor/three.min.js"></script>')
    z = tao.get(f"/api/agent/projects/{p['id']}/export")
    assert z.status_code == 200
    with zipfile.ZipFile(io.BytesIO(z.content)) as arc:
        assert "vendor/three.min.js" in arc.namelist()
        assert "index.html" in arc.namelist()

    # /libs command lists preinstalled libraries
    cmd = tao.post(f"/api/agent/projects/{p['id']}/commands", json={"command": "/libs"})
    assert cmd.status_code == 200
    assert "three" in cmd.json()["text"]


def test_cdn_download_security_and_mock_download(tmp_path):
    store = AgentStore(tmp_path / "agent")
    p = store.create("owner", "cdn-test")

    # Non-allowlisted or non-https hosts are rejected
    for bad in [
        "http://cdn.jsdelivr.net/npm/foo/index.js",
        "https://evil.example.com/lib.js",
        "https://127.0.0.1/secret.js",
        "https://localhost:8080/v1/models",
    ]:
        with pytest.raises(ValueError):
            validate_cdn_url(bad)

    # Allowlisted CDN download using mocked httpx transport (no real network)
    def handler(request: httpx.Request):
        return httpx.Response(200, headers={"content-type": "application/javascript"}, content=b"window.MYLIB=42;")

    reader = Reader(transport=httpx.MockTransport(handler))
    res = asyncio.run(install_library(
        store, p["id"],
        url="https://cdn.jsdelivr.net/npm/mylib@1.0.0/dist/mylib.min.js",
        reader=reader,
    ))
    assert res["source"] == "cdn"
    assert res["installed"] == ["vendor/mylib.min.js"]
    assert store.read(p["id"], "vendor/mylib.min.js") == "window.MYLIB=42;"


# 2. Browser screenshots + Qwen4 vision injection (without bloating SQLite)
def test_screenshot_vision_injection_and_sqlite_stripping(app):
    store = app.state.agent_store
    p = store.create("u-tao", "vision-test")
    fake_jpg = "data:image/jpeg;base64," + "A" * 2000

    backend = Scripted([
        [call("capture_screenshot", {"viewport": "ordinateur"})],
        "L'écran affiche bien la scène 3D.",
    ])
    app.state.backend = backend

    async def checker(work, steps, capture_screenshots=True, viewports=None, full_page=False):
        return {
            "available": True,
            "passed": True,
            "results": [{"name": "ordinateur : contenu", "pass": True}],
            "screenshots": {"ordinateur": fake_jpg},
        }

    app.state.agent_runner.checker = checker
    model = app.state.family.models["mao"]
    model_with_vision = type(model)(**{**model.__dict__, "vision": True})
    job = store.start("u-tao", p["id"], "Vérifie le rendu", model.id, "balanced")
    asyncio.run(app.state.agent_runner.run(job, "u-tao", model_with_vision))

    # Second LLM call must receive the multimodal image_url message
    second_req = backend.requests[1]
    assert any(
        isinstance(m.get("content"), list)
        and any(part.get("type") == "image_url" and part["image_url"]["url"] == fake_jpg for part in m["content"])
        for m in second_req
    )
    # Persisted SQLite history and events must NOT contain raw base64 screenshots
    raw_history = json.dumps(store.history(p["id"]))
    assert "data:image/jpeg;base64," not in raw_history
    raw_events = json.dumps(store.job(job["id"])["events"])
    assert "data:image/jpeg;base64," not in raw_events


# 3. Loop detection (cycles + repeated failing checks)
def test_loop_detector_catches_cycles_and_failing_checks():
    det = LoopDetector()
    # Period-2 cycle: A, B, A, B, A, B
    seq = ["A", "B", "A", "B", "A", "B"]
    reasons = [det.record(s)[0] for s in seq]
    assert reasons[-1] is not None and "cycle" in reasons[-1]

    # Repeated identical failing checks across different edits
    det2 = LoopDetector()
    for i in range(4):
        reason, _ = det2.record(f"edit-{i}", check_fail_sig="page vide")
    assert reason is not None and "échec" in reason


def test_loop_detector_forces_strategy_change_and_stops(app):
    store = app.state.agent_store
    p = store.create("u-tao", "loop-test")
    # Alternate A, B, A, B, A, B, A, B, A, B -> should warn then stop well before 200 turns
    script = []
    for _ in range(12):
        script.append([call("list_files", {})])
        script.append([call("read_file", {"path": "missing.js"})])
    backend = Scripted(script)
    app.state.backend = backend
    job = store.start("u-tao", p["id"], "corrige", "mao", "balanced")
    asyncio.run(app.state.agent_runner.run(job, "u-tao", app.state.family.models["mao"]))
    final = store.job(job["id"])
    assert final["state"] == "failed"
    assert "boucle" in final["error"]
    assert final["usage"]["calls"] < 20
    assert any(e["name"] == "loop" for e in final["events"])


# 4. Compaction preserves initial requirements, decisions, and remaining tasks
def test_compaction_preserves_requirements_decisions_and_tasks():
    history = [
        {"role": "user", "content": "EXIGENCE INITIALE : créer un jeu 3D Three.js avec score et son."},
    ]
    for i in range(12):
        history.append({"role": "user", "content": f"Message intermédiaire {i}"})
        history.append({"role": "assistant", "content": f"Avancement {i}"})
    notes = "Exigences : jeu 3D.\nDécisions : Three.js local vendor/three.min.js.\nTravail restant : ajouter audio."
    reduced = compact(history, keep=3, notes=notes, files=["index.html", "vendor/three.min.js"])
    summary = reduced[0]["content"]
    assert "EXIGENCE INITIALE" in summary
    assert "Three.js local vendor/three.min.js" in summary
    assert "ajouter audio" in summary
    assert "vendor/three.min.js" in summary


# 5. Full autonomy between phases
def test_autonomy_guard_continues_without_asking_permission(app):
    store = app.state.agent_store
    p = store.create("u-tao", "autonomy-test")
    backend = Scripted([
        "La phase 1 est terminée. Souhaitez-vous que je continue la phase 2 ?",
        [call("write_file", {"path": "index.html", "content": "<title>OK</title><h1>Complet</h1>"})],
        "Toutes les phases sont terminées et vérifiées.",
    ])
    app.state.backend = backend

    async def checker(work, steps):
        return {"available": True, "passed": True, "results": []}

    app.state.agent_runner.checker = checker
    job = store.start("u-tao", p["id"], "Réalise toutes les phases de A à Z en autonomie complète.", "mao", "balanced")
    asyncio.run(app.state.agent_runner.run(job, "u-tao", app.state.family.models["mao"]))
    final = store.job(job["id"])
    assert final["state"] == "done"
    assert any(e["name"] == "autonomy_continue" for e in final["events"])
    assert len(backend.requests) == 3
    assert wants_permission_to_continue("Souhaitez-vous que je continue ?")


# 6. Resume after interruption & recovery after transient stream / tool failure
def test_resume_endpoint_and_stream_retry_recovery(app, tao):
    import time
    store = app.state.agent_store
    backend = Scripted([
        Interrupted("connection cut"),
        "Travail repris et terminé.",
    ])
    app.state.backend = backend

    async def checker(work, steps):
        return {"available": True, "passed": True, "results": []}

    app.state.agent_runner.checker = checker

    with TestClient(app, headers={"X-Mia": "1"}) as client:
        client.cookies.update(tao.cookies)
        enable(client)
        p = client.post("/api/agent/projects", json={"name": "Resume Test"}).json()
        store.write(p["id"], "index.html", "<title>Partiel</title><h1>En cours</h1>")
        store.notes(p["id"], "Exigences : finir la page. Travail restant : bouton.")
        job = store.start("u-tao", p["id"], "Crée la page complète", "mao", "balanced")
        store.update_job(job["id"], state="interrupted", error="Mia a redémarré.")

        r = client.post(f"/api/agent/projects/{p['id']}/resume")
        assert r.status_code == 202
        resumed_id = r.json()["id"]
        assert "Reprends" in r.json()["prompt"]

        for _ in range(100):
            state = store.job(resumed_id)["state"]
            if state == "done":
                break
            time.sleep(0.05)
        final = store.job(resumed_id)
        assert final["state"] == "done"
        assert any(e["name"] == "retry_model" for e in final["events"])


def test_tool_failure_returns_actionable_recovery_hint(tmp_path):
    store = AgentStore(tmp_path / "agent")
    p = store.create("owner", "hints")
    store.write(p["id"], "app.js", "const a = 1;\nconst b = 2;\n")
    res_missing = asyncio.run(execute(store, p["id"], "read_file", {"path": "nope.js"}))
    assert "error" in res_missing and "app.js" in res_missing["available_files"]
    res_replace = asyncio.run(execute(store, p["id"], "replace_text", {"path": "app.js", "old": "const b = 99;", "new": "const b = 3;"}))
    assert "error" in res_replace and "recovery_hint" in res_replace


# 7. Independent verification mode (fresh context reviewer before delivery)
def test_independent_verification_catches_issue_then_passes(app):
    store = app.state.agent_store
    p = store.create("u-tao", "verify-test")
    backend = Scripted([
        # Main agent writes initial file and finishes
        [call("write_file", {"path": "index.html", "content": "<title>App</title><canvas id='c'></canvas>"})],
        "C'est prêt.",
        # Independent verifier (fresh context) inspects and FAILS it
        [call("list_files", {})],
        '```json\n{"verdict": "fail", "summary": "Le canvas est vide.", "issues": ["Le canvas ne dessine rien"]}\n```',
        # Main agent fixes the issue
        [call("write_file", {"path": "index.html", "content": "<title>App</title><h1>Rendu OK</h1>"})],
        "Corrigé.",
        # Independent verifier re-runs (fresh context) and PASSES
        '```json\n{"verdict": "pass", "summary": "Tout est fonctionnel et visible.", "issues": []}\n```',
    ])
    app.state.backend = backend

    async def checker(work, steps):
        return {"available": True, "passed": True, "results": []}

    app.state.agent_runner.checker = checker
    job = store.start("u-tao", p["id"], "Crée une app visuelle", "mao", "balanced", verify=True)
    asyncio.run(app.state.agent_runner.run(job, "u-tao", app.state.family.models["mao"]))

    final = store.job(job["id"])
    assert final["state"] == "done"
    verify_events = [e for e in final["events"] if e["name"] == "verify" and e.get("ok") is not None]
    assert len(verify_events) == 2
    assert verify_events[0]["ok"] is False
    assert verify_events[1]["ok"] is True

    # Confirm verifier ran in a fresh context with read-only tools only
    verifier_req_opts = backend.options[2]
    tool_names = {t["function"]["name"] for t in verifier_req_opts["tools"]}
    assert "write_file" not in tool_names
    assert "replace_text" not in tool_names
    assert {"list_files", "read_file", "search_code", "file_outline", "run_checks", "capture_screenshot"} == tool_names
    assert len(backend.requests[2]) == 2  # system + single fresh user prompt


# 8. Targeted code search & file outline
def test_code_search_and_file_outline(tmp_path):
    store = AgentStore(tmp_path / "agent")
    p = store.create("owner", "search-test")
    store.write(p["id"], "index.html", '<section id="hero"><canvas id="scene"></canvas></section>\n<script src="app.js"></script>\n')
    store.write(p["id"], "app.js", "export function initScene() {\n  const speed = 42;\n}\nclass Player {}\nconst renderLoop = () => {};\n")
    store.write(p["id"], "style.css", ":root {\n  --accent: #8b5cf6;\n}\n.hero {\n  display: grid;\n}\n")
    store.write_vendor(p["id"], "vendor/lib.js", b"function initScene() { /* vendor */ }")

    # search_code skips vendor/ by default
    res = asyncio.run(execute(store, p["id"], "search_code", {"query": "initScene"}))
    assert len(res["matches"]) == 1
    assert res["matches"][0]["path"] == "app.js"
    assert res["matches"][0]["line"] == 1

    # regex search with include_vendor=True
    res_v = asyncio.run(execute(store, p["id"], "search_code", {"query": "init[A-Z]\\w+", "regex": True, "include_vendor": True}))
    assert len(res_v["matches"]) == 2

    # file_outline extracts JS, HTML, and CSS symbols with line numbers
    out_js = asyncio.run(execute(store, p["id"], "file_outline", {"path": "app.js"}))
    syms = [s["symbol"] for s in out_js["symbols"]]
    assert any("initScene" in s for s in syms)
    assert any("class Player" in s for s in syms)
    assert any("renderLoop" in s for s in syms)

    out_html = asyncio.run(execute(store, p["id"], "file_outline", {"path": "index.html"}))
    assert any("hero" in s["symbol"] for s in out_html["symbols"])

    out_css = asyncio.run(execute(store, p["id"], "file_outline", {"path": "style.css"}))
    assert any("--accent" in s["symbol"] for s in out_css["symbols"])


# 9. Persistent planner survives compaction and resume
def test_persistent_planner_survives_compaction_and_resume(app, tao):
    enable(tao)
    p = tao.post("/api/agent/projects", json={"name": "Plan Test"}).json()
    store = app.state.agent_store

    tasks = [
        {"id": "1", "title": "Installer Three.js", "status": "done"},
        {"id": "2", "title": "Créer la scène 3D", "status": "in_progress", "note": "ajouter éclairage"},
        {"id": "3", "title": "Ajouter le son", "status": "pending"},
    ]
    res = asyncio.run(execute(store, p["id"], "update_plan", {"tasks": tasks}))
    assert res["done"] == 1 and res["total"] == 3

    # Exposed in public project API
    proj = tao.get(f"/api/agent/projects/{p['id']}").json()
    assert len(proj["plan"]) == 3
    assert proj["plan"][0]["status"] == "done"

    # Preserved across compaction
    history = [{"role": "user", "content": "Crée un jeu 3D"}] + [
        {"role": "assistant", "content": f"tour {i}"} for i in range(12)
    ]
    reduced = compact(history, keep=2, plan=store.plan(p["id"]))
    summary = reduced[0]["content"]
    assert "[x] (1) Installer Three.js" in summary
    assert "[~] (2) Créer la scène 3D" in summary
    assert "[ ] (3) Ajouter le son" in summary

    # Preserved in resume prompt
    rp = build_resume_prompt(store.project("u-tao", p["id"]), store.files(p["id"]), None, plan=store.plan(p["id"]))
    assert "Ajouter le son" in rp


# 10. Automatic checkpoints before major changes + easy restore
def test_automatic_and_manual_checkpoints_and_restore(app, tao):
    enable(tao)
    p = tao.post("/api/agent/projects", json={"name": "Checkpoint Test"}).json()
    store = app.state.agent_store
    original = "<!-- version 1 -->\n" + ("<p>contenu initial</p>\n" * 30)
    store.write(p["id"], "index.html", original)

    # Agent overwrites existing >= 400B file -> automatic checkpoint is created first
    backend = Scripted([
        [call("write_file", {"path": "index.html", "content": "<title>V2</title><h1>Nouvelle version</h1>"})],
        "Modifié.",
    ])
    app.state.backend = backend

    async def checker(work, steps):
        return {"available": True, "passed": True, "results": []}

    app.state.agent_runner.checker = checker
    job = store.start("u-tao", p["id"], "Refais la page", "mao", "balanced")
    asyncio.run(app.state.agent_runner.run(job, "u-tao", app.state.family.models["mao"]))

    cps = store.checkpoints(p["id"])
    assert len(cps) >= 1
    auto_cp = cps[0]
    assert auto_cp["auto"] is True
    assert "index.html" in auto_cp["label"]

    # Manual checkpoint via API
    r_cp = tao.post(f"/api/agent/projects/{p['id']}/checkpoints", json={"label": "avant test"})
    assert r_cp.status_code == 201
    assert len(r_cp.json()["checkpoints"]) >= 2

    # One-click restore to auto checkpoint brings back original content
    r_rest = tao.post(f"/api/agent/projects/{p['id']}/checkpoints/{auto_cp['id']}/restore")
    assert r_rest.status_code == 200
    assert store.read(p["id"], "index.html") == original


# 11. Isolated terminal tool integration
def test_isolated_terminal_tool_and_auto_checkpoint(app):
    store = app.state.agent_store
    p = store.create("u-tao", "term-test")
    store.write(p["id"], "app.js", "console.log('ok');")

    called = []

    async def fake_terminal(st, proj, cmd, timeout_s=30):
        called.append((cmd, timeout_s))
        st.write(proj, "data.json", '{"generated": true}')
        return {"available": True, "ok": True, "exit_code": 0, "stdout": "done\n", "stderr": "", "changed_files": ["data.json"]}

    app.state.agent_runner.terminal = fake_terminal
    app.state.backend = Scripted([
        [call("run_terminal", {"command": "python3 -c 'print(1)'", "timeout_s": 15})],
        "Script exécuté.",
    ])

    async def checker(work, steps):
        return {"available": True, "passed": True, "results": []}

    app.state.agent_runner.checker = checker
    job = store.start("u-tao", p["id"], "Génère data.json", "mao", "balanced")
    asyncio.run(app.state.agent_runner.run(job, "u-tao", app.state.family.models["mao"]))

    assert called == [("python3 -c 'print(1)'", 15)]
    assert store.read(p["id"], "data.json") == '{"generated": true}'
    assert any(cp["auto"] and "terminal" in cp["label"] for cp in store.checkpoints(p["id"]))


# 12. FLUX and Blender asset generation tools (respecting permissions & offline assets/)
def test_flux_and_blender_assets_and_permissions(app, tao):
    from PIL import Image
    enable(tao)
    p = tao.post("/api/agent/projects", json={"name": "Assets Test"}).json()
    store = app.state.agent_store

    # Build a tiny valid PNG
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (139, 92, 246)).save(buf, format="PNG")
    tiny_png = buf.getvalue()

    class FakePainter:
        async def draw(self, prompt, refs, task_id, size=None):
            return tiny_png

    app.state.painter = FakePainter()

    # FLUX generates into assets/hero.png
    res = asyncio.run(execute(
        store, p["id"], "generate_image",
        {"prompt": "neon grid", "filename": "hero", "width": 512, "height": 512},
        state=app.state, owner="u-tao",
    ))
    assert res["saved"] == "assets/hero.png"
    assert store.read_bytes(p["id"], "assets/hero.png") == tiny_png

    # Permission respected: disabling images feature blocks FLUX
    tao.put("/api/settings", json={"features": {"images": False}})
    with pytest.raises(ValueError, match="FLUX"):
        asyncio.run(execute(
            store, p["id"], "generate_image",
            {"prompt": "blocked", "filename": "no"},
            state=app.state, owner="u-tao",
        ))
    tao.put("/api/settings", json={"features": {"images": True}})

    # Blender status & import_latest extracts objet.glb and apercu.png into assets/
    st_res = asyncio.run(execute(
        store, p["id"], "blender_asset", {"action": "status"},
        state=app.state, owner="u-tao", model=app.state.family.models["mao"],
    ))
    assert st_res["paired"] is False

    # Seed a completed Blender job archive in SQLite
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("objet.glb", b"glTF\x02\x00\x00\x00fakeglb")
        z.writestr("apercu.png", tiny_png)
        z.writestr("scene.blend", b"BLENDER")
    with store.connect() as c:
        c.execute(
            "insert into blender_jobs(owner,id,status,prompt,updated,result) values(?,?,?,?,?,?)",
            ("u-tao", "job-b1", "done", "radio", 1.0, zbuf.getvalue()),
        )

    imp = asyncio.run(execute(
        store, p["id"], "blender_asset", {"action": "import_latest", "filename": "radio"},
        state=app.state, owner="u-tao", model=app.state.family.models["mao"],
    ))
    assert "assets/radio.glb" in imp["saved"]
    assert "assets/radio-apercu.png" in imp["saved"]

    # Preview serves GLB with model/gltf-binary and same-project connect-src, and ZIP export bundles assets/
    anon = TestClient(app)
    r_glb = anon.get(p["preview_url"].replace("index.html", "assets/radio.glb"))
    assert r_glb.status_code == 200
    assert r_glb.headers["content-type"] == "model/gltf-binary"
    assert "/api/agent/preview/" in r_glb.headers["Content-Security-Policy"]

    z = tao.get(f"/api/agent/projects/{p['id']}/export")
    assert z.status_code == 200
    with zipfile.ZipFile(io.BytesIO(z.content)) as arc:
        assert "assets/hero.png" in arc.namelist()
        assert "assets/radio.glb" in arc.namelist()
