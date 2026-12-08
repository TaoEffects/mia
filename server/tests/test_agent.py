"""Synthetic projects only. No real accounts, data, network or GPU."""
import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mia.agent_runner import compact, repair_history
from mia.agent_store import AgentStore, checked_path
from mia.agent_tools import execute
from mia.llm import FakeBackend, Piece


def enable(client):
    r = client.put("/api/settings", json={"agent_enabled": True})
    assert r.status_code == 200
    return r.json()


def project(client):
    return client.post("/api/agent/projects", json={"name": "Projet de test"}).json()


def test_opt_in_and_locations(tao):
    assert tao.get("/api/settings").json()["agent_enabled"] is False
    assert tao.get("/api/agent/projects").status_code == 403
    assert tao.put("/api/settings", json={"workspace_mode": "agent"}).status_code == 403
    enable(tao)
    assert tao.put("/api/settings", json={"workspace_mode": "agent"}).json()["workspace_mode"] == "agent"
    assert tao.put("/api/settings", json={"shortcuts": {"images": "settings", "agent": "menu"}}).json()["shortcuts"]["images"] == "settings"
    assert tao.put("/api/settings", json={"shortcuts": {"secrets": "menu"}}).status_code == 400
    assert tao.put("/api/settings", json={"shortcuts": {"images": "somewhere"}}).status_code == 400
    assert tao.put("/api/settings", json={"agent_enabled": False}).json()["workspace_mode"] == "chat"


def test_ownership_preview_and_commands(app, tao, zaza):
    enable(tao)
    enable(zaza)
    p = project(tao)
    id = p["id"]
    app.state.agent_store.write(id, "index.html", "<title>Test</title><h1>Bonjour</h1>")
    assert zaza.get(f"/api/agent/projects/{id}").status_code == 404
    assert zaza.post(f"/api/agent/projects/{id}/commands", json={"command": "/files"}).status_code == 404
    assert zaza.get(f"/api/agent/projects/{id}/file", params={"path": "index.html"}).status_code == 404
    assert zaza.delete(f"/api/agent/projects/{id}").status_code == 404
    for command in ["/help", "/usage", "/compact", "/files"]:
        assert tao.post(f"/api/agent/projects/{id}/commands", json={"command": command}).status_code == 200
    assert tao.post(f"/api/agent/projects/{id}/commands", json={"command": "/shell rm"}).status_code == 400
    # a model that left the menu falls back to the default one (never one outside the menu)
    assert tao.post(f"/api/agent/projects/{id}/jobs", json={"prompt": "test", "model": "not-allowed"}).status_code == 202
    assert tao.post(f"/api/agent/projects/{id}/jobs", json={"prompt": "test", "reflection": "infinite"}).status_code == 400
    anonymous = TestClient(app)
    preview = anonymous.get(p["preview_url"])
    assert preview.status_code == 200
    policy = preview.headers["Content-Security-Policy"]
    assert "sandbox allow-scripts;" in policy
    assert "allow-same-origin" not in policy
    assert "connect-src 'none'" in policy
    assert "frame-ancestors 'self'" in policy
    assert preview.headers["Cache-Control"] == "no-store"
    assert anonymous.get(p["preview_url"].replace("index.html", ".env")).status_code == 404
    tao.put("/api/settings", json={"agent_enabled": False})
    assert anonymous.get(p["preview_url"]).status_code == 404


@pytest.mark.parametrize("name", ["../other.js", "/etc/passwd", "a/../../other.js", ".env", "a/.git/config.js",
                                      "bad\\path.js", "a.py", "a\x00.js", ""])
def test_paths(tmp_path, name):
    with pytest.raises(ValueError):
        checked_path(tmp_path, name)


def test_files_limits_symlinks_and_restore(tmp_path):
    store = AgentStore(tmp_path/"agent")
    p = store.create("owner", "projet")
    store.write(p["id"], "index.html", "avant")
    job = store.start("owner", p["id"], "modifier", "mao", "balanced")
    with pytest.raises(ValueError):
        store.start("owner", p["id"], "doublon", "mao", "balanced")
    with pytest.raises(ValueError):
        store.restore("owner", p["id"], job["id"])
    store.write(p["id"], "index.html", "après")
    store.update_job(job["id"], state="done")
    store.restore("owner", p["id"], job["id"])
    assert store.read(p["id"], "index.html") == "avant"
    assert (store.work(p["id"]).with_name("restored-from")/"index.html").read_text() == "après"
    with pytest.raises(ValueError):
        store.write(p["id"], "big.js", "界"*40000)
    outside = tmp_path/"outside.js"
    outside.write_text("secret")
    (store.work(p["id"])/"link.js").symlink_to(outside)
    with pytest.raises(ValueError):
        store.write(p["id"], "link.js", "modifié")
    assert outside.read_text() == "secret"


class Scripted(FakeBackend):
    def __init__(self, script):
        super().__init__(delay=0)
        self.script = iter(script)
        self.requests = []

    async def stream(self, messages, model, options):
        self.requests.append(messages)
        response = next(self.script)
        if isinstance(response, list):
            yield Piece("tool", json.dumps(response))
        else:
            yield Piece("text", response)
        yield Piece("thinking", "un raisonnement")
        yield Piece("metrics", json.dumps({"usage": {"prompt_tokens": 400, "completion_tokens": 100,
            "prompt_tokens_details": {"cached_tokens": 80},
            "completion_tokens_details": {"reasoning_tokens": 10}},
            "timings": {"predicted_n": 100, "predicted_ms": 4000}}))


def call(name, args):
    return {"id": name, "name": name, "arguments": json.dumps(args)}


def test_pending_instructions_survive_restart_and_are_consumed_once(tmp_path):
    store = AgentStore(tmp_path / 'agent')
    p = store.create('owner', 'projet')
    job = store.start('owner', p['id'], 'Crée un site', 'mao', 'balanced')
    assert store.enqueue('owner', p['id'], 'Utilise du violet') == job['id']
    with pytest.raises(KeyError):
        store.enqueue('other', p['id'], 'Interdit')
    recovered = AgentStore(store.root)
    assert recovered.job(job['id'])['state'] == 'interrupted'
    messages = [{'role': 'user', 'content': 'Crée un site'}]
    assert recovered.consume(p['id'], messages) == ['Utilise du violet']
    assert recovered.pending(p['id']) == []
    assert recovered.history(p['id'])[-1]['content'] == 'Utilise du violet'
    assert recovered.consume(p['id'], messages) == []


def test_pending_bound_and_stop_discard(app, tao):
    enable(tao)
    p = project(tao)
    store = app.state.agent_store
    job = store.start('u-tao', p['id'], 'Crée le site', 'mao', 'balanced')
    for i in range(8):
        response = tao.post(f"/api/agent/projects/{p['id']}/jobs", json={'prompt': f'Précision {i}', 'model': 'mao'})
        assert response.status_code == 202
        assert response.json()['id'] == job['id']
    assert len(tao.get(f"/api/agent/projects/{p['id']}").json()['pending']) == 8
    assert tao.post(f"/api/agent/projects/{p['id']}/jobs", json={'prompt': 'Trop', 'model': 'mao'}).status_code == 409
    tao.post(f"/api/agent/projects/{p['id']}/stop")
    assert store.pending(p['id']) == []
    store.update_job(job['id'], state='stopping')
    with pytest.raises(ValueError, match='arrêt en cours'):
        store.enqueue('u-tao', p['id'], 'Trop tard')
    store.update_job(job['id'], state='stopped')
    assert tao.delete(f"/api/agent/projects/{p['id']}").status_code == 200


@pytest.mark.parametrize('arrival', ['stream', 'checks'])
def test_instruction_during_thinking_or_checks_gets_next_model_call(app, arrival):
    store = app.state.agent_store
    p = store.create('u-tao', 'test')
    seen = []
    class Steering(Scripted):
        async def stream(self, messages, model, options):
            seen.append([dict(m) for m in messages])
            if len(seen) == 1 and arrival == 'stream':
                store.enqueue('u-tao', p['id'], 'Ajoute du violet')
            yield Piece('text', 'Je vérifie le résultat.')
    app.state.backend = Steering([])
    checks = []
    async def checker(work, steps):
        checks.append(1)
        if len(checks) == 1 and arrival == 'checks':
            store.enqueue('u-tao', p['id'], 'Ajoute du violet')
        return {'available': True, 'passed': True, 'results': []}
    app.state.agent_runner.checker = checker
    job = store.start('u-tao', p['id'], 'Crée le site', 'mao', 'balanced')
    asyncio.run(app.state.agent_runner.run(job, 'u-tao', app.state.family.models['mao']))
    assert len(seen) == 2
    assert any(m.get('content') == 'Ajoute du violet' for m in seen[1])
    assert store.job(job['id'])['state'] == 'done'
    assert sum(e['name'] == 'direction' for e in store.job(job['id'])['events']) == 1
    assert store.pending(p['id']) == []


def test_real_file_loop_metrics_and_resume(app):
    store = app.state.agent_store
    p = store.create("u-tao", "test")
    backend = Scripted([
        [call("write_file", {"path": "index.html", "content": "<title>Projet</title><h1>Bonjour</h1>"}),
         call("save_notes", {"notes": "Objectif : site autonome. Conserver le titre."})],
        [call("run_checks", {"steps": [{"action": "expect_text", "selector": "h1", "value": "Bonjour"}]})],
        "Le site est prêt et vérifié.",
    ])
    app.state.backend = backend
    async def checker(work, steps):
        assert "Bonjour" in (work/"index.html").read_text()
        return {"available": True, "passed": True, "results": [{"name": "test synthétique", "pass": True}]}
    app.state.agent_runner.checker = checker
    job = store.start("u-tao", p["id"], "Crée le site", "mao", "balanced")
    asyncio.run(app.state.agent_runner.run(job, "u-tao", app.state.family.models["mao"]))
    final = store.job(job["id"])
    assert final["state"] == "done"
    assert final["usage"]["input_tokens"] == 1200
    assert final["usage"]["output_tokens"] == 300
    assert final["usage"]["cached_tokens"] == 240
    assert final["usage"]["reasoning_tokens"] == 30
    assert final["usage"]["decode_tokens_s"] == 25
    assert final["usage"]["estimated"] is False
    reopened = AgentStore(store.root)
    assert reopened.job(job["id"])["state"] == "done"
    assert reopened.project("u-tao", p["id"])["notes"].startswith("Objectif")
    assert not app.state.slot.busy


def test_failed_checks_cannot_be_reported_done(app):
    store = app.state.agent_store
    p = store.create("u-tao", "test")
    app.state.backend = Scripted(["terminé", "terminé", "terminé"])
    async def failed(work, steps):
        return {"available": True, "passed": False, "results": [{"name": "page", "pass": False}]}
    app.state.agent_runner.checker = failed
    job = store.start("u-tao", p["id"], "demande", "mao", "balanced")
    asyncio.run(app.state.agent_runner.run(job, "u-tao", app.state.family.models["mao"]))
    assert store.job(job["id"])["state"] == "review"
    assert "échouent" in store.job(job["id"])["answer"]


def test_invalid_check_arguments_force_retry_instead_of_fake_success(app):
    store = app.state.agent_store
    p = store.create("u-tao", "test")
    app.state.backend = Scripted([
        [call("run_checks", {"steps": [{"action": "reload"}]*13})],
        "Tout est testé.",
        [call("run_checks", {"steps": []})],
        "Vérifié.",
    ])
    checks = []
    async def checker(work, steps):
        checks.append(steps)
        return {"available": True, "passed": True, "results": []}
    app.state.agent_runner.checker = checker
    job = store.start("u-tao", p["id"], "test", "mao", "balanced")
    asyncio.run(app.state.agent_runner.run(job, "u-tao", app.state.family.models["mao"]))
    assert store.job(job["id"])["state"] == "done"
    assert checks == [[]]
    assert any("aucun test" in m.get("content", "") for m in app.state.backend.requests[2])


def test_stop_and_restart_recovery(app):
    async def scenario():
        store = app.state.agent_store
        p = store.create("u-tao", "test")
        app.state.backend = Scripted(["prêt"])
        entered = asyncio.Event()
        async def blocked(work, steps):
            entered.set()
            await asyncio.sleep(100)
        app.state.agent_runner.checker = blocked
        job = store.start("u-tao", p["id"], "test", "mao", "balanced")
        app.state.agent_runner.launch(job, "u-tao", app.state.family.models["mao"])
        await asyncio.wait_for(entered.wait(), 3)
        app.state.agent_runner.stop(job)
        await asyncio.gather(*app.state.tasks)
        assert store.job(job["id"])["state"] == "stopped"
        assert not app.state.slot.busy
        interrupted = store.start("u-tao", p["id"], "test", "mao", "balanced")
        assert AgentStore(store.root).job(interrupted["id"])["state"] == "interrupted"
    asyncio.run(scenario())


def test_history_compaction_and_partial_calls():
    history = [{"role": "user", "content": "objectif"}]
    for i in range(10):
        history += [{"role": "assistant", "content": "", "tool_calls": [
            {"id": str(i), "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": str(i), "content": "fichier "*3000}]
    reduced = compact(history, keep=3)
    assert len(json.dumps(reduced)) < len(json.dumps(history))
    assert "objectif" in reduced[0]["content"]
    repaired = repair_history(history[:-1])
    assert any(m.get("tool_call_id") == "9" for m in repaired)
    short = [{"role": "assistant", "content": "", "tool_calls": [
        {"id": "large", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "large", "content": json.dumps({"path": "x.js", "content": "x"*50000})}]
    result = compact(short)
    assert result[1]["tool_call_id"] == "large"
    assert json.loads(result[1]["content"])["compacted"]
    assert len(json.dumps(result)) < 2000


def test_import_export_and_active_project_guards(app, tao, zaza):
    import io
    import zipfile
    enable(tao)
    enable(zaza)
    p = project(tao)
    path = "/api/agent/projects/" + p["id"]
    assert tao.post(path+"/files", json={"path": "../secret.js", "content": "no"}).status_code == 400
    assert zaza.post(path+"/files", json={"path": "index.html", "content": "no"}).status_code == 404
    assert tao.post(path+"/files", json={"path": "index.html", "content": "<title>Test</title>"}).status_code == 200
    data = tao.get(path+"/export")
    assert data.status_code == 200
    with zipfile.ZipFile(io.BytesIO(data.content)) as archive:
        assert archive.namelist() == ["index.html"]
        assert archive.read("index.html") == b"<title>Test</title>"
    job = app.state.agent_store.start("u-tao", p["id"], "test", "mao", "balanced")
    assert tao.post(path+"/files", json={"path": "x.js", "content": "no"}).status_code == 409
    assert tao.get(path+"/export").status_code == 409
    assert tao.delete(path).status_code == 409
    app.state.agent_store.update_job(job["id"], state="stopped")
    assert tao.get("/api/agent/preview/"+p["id"]+"/日本/index.html").status_code == 404
    assert tao.delete(path).status_code == 200
    assert tao.get(path).status_code == 404


def test_http_job_survives_its_post_response(app, tao):
    import time
    app.state.backend = Scripted(["Fichiers prêts."])
    async def checker(work, steps):
        await asyncio.sleep(.15)
        return {"available": True, "passed": True, "results": []}
    app.state.agent_runner.checker = checker
    with TestClient(app, headers={"X-Mia": "1"}) as client:
        client.cookies.update(tao.cookies)
        enable(client)
        p = project(client)
        path = "/api/agent/projects/" + p["id"]
        response = client.post(path+"/jobs", json={"prompt": "test"})
        assert response.status_code == 202
        for _ in range(50):
            value = client.get(path).json()
            if value["jobs"][-1]["state"] == "done":
                break
            time.sleep(.02)
        assert value["jobs"][-1]["state"] == "done"
        assert value["jobs"][-1]["usage"]["calls"] == 1


def test_stop_before_producer_starts(app):
    async def scenario():
        p = app.state.agent_store.create("u-tao", "queued stop")
        job = app.state.agent_store.start("u-tao", p["id"], "test", "mao", "balanced")
        app.state.agent_runner.launch(job, "u-tao", app.state.family.models["mao"])
        tasks = list(app.state.tasks)
        app.state.agent_runner.stop(job)
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.sleep(0)
        assert app.state.agent_store.job(job["id"])["state"] == "stopped"
        assert not app.state.slot.busy
    asyncio.run(scenario())
