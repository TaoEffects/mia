import io
import json
import time
import zipfile

from fastapi.testclient import TestClient

from mia.family import DEFAULT_ENGINE
from mia.blender import parse_plan
from mia.llm import FakeBackend, Piece


BASE = "/api/agent/blender"
PLAN = {
    "title": "Radio",
    "materials": {"bois": {"color": [.2, .1, .05]}},
    "parts": [{"kind": "box", "name": "boîtier", "at": [0, 0, 1], "size": [3, 1, 2], "material": "bois"}],
    "texture_material": "bois", "texture_prompt": "Flat walnut grain",
}


class SceneModel(FakeBackend):
    async def stream(self, messages, model, options):
        # DEFAULT_ENGINE (Qwen4) when the menu has it, otherwise the first text model of the menu.
        assert model.engine in (DEFAULT_ENGINE, "gemma-4-26b-a4b")
        yield Piece("text", json.dumps(PLAN))


def test_blender_pair_generate_claim_and_upload(app, tao, zaza):
    app.state.backend = SceneModel()
    assert tao.post(BASE + "/pair").status_code == 403
    for client in (tao, zaza):
        assert client.put("/api/settings", json={"agent_enabled": True}).status_code == 200
    assert tao.post(BASE + "/jobs", json={"prompt": "Radio"}).status_code == 409
    worker = TestClient(app, headers={"X-Mia": "1"})
    first = tao.post(BASE + "/pair").json()["token"]
    token = tao.post(BASE + "/pair").json()["token"]
    assert worker.post(BASE + "/worker/next", headers={"Authorization": "Bearer " + first}).status_code == 401
    worker.headers["Authorization"] = "Bearer " + token
    assert worker.post(BASE + "/worker/next").json() is None
    assert tao.get(BASE).json()["online"]
    assert not zaza.get(BASE).json()["online"]
    assert "construire.py" in zipfile.ZipFile(io.BytesIO(tao.get(BASE + "/launcher").content)).namelist()
    submitted = tao.post(BASE + "/jobs", json={"prompt": "Radio"})
    assert submitted.status_code == 202
    id = submitted.json()["id"]
    for _ in range(100):
        if tao.get(BASE).json()["job"]["status"] == "queued":
            break
        time.sleep(.01)
    assert tao.post(BASE + "/jobs", json={"prompt": "Doublon"}).status_code == 409
    job = worker.post(BASE + "/worker/next").json()
    assert job["id"] == id and job["plan"] == json.loads(parse_plan(json.dumps(PLAN)).model_dump_json())
    assert job["texture"] and app.state.painter.calls == [("Flat walnut grain", 0)]
    assert worker.post(BASE + "/worker/next").json() is None
    assert worker.put(BASE + f"/worker/{id}", content=b"oops").status_code == 400
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("scene.blend", b"BLENDER" + b"0" * 1_100_000)
        z.writestr("objet.glb", b"glTF")
        z.writestr("apercu.png", b"\x89PNG\r\n\x1a\n")
    assert worker.put(BASE + f"/worker/{id}", content=archive.getvalue()).status_code == 200
    assert tao.get(BASE + f"/jobs/{id}/objet.glb").content == b"glTF"
    assert zaza.get(BASE + f"/jobs/{id}/objet.glb").status_code == 404
    assert worker.get(BASE + f"/jobs/{id}/objet.glb").status_code == 401
