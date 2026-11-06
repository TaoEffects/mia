"""The task protocol of the real ps5-image-server (src/llm/server/ps5-image-server), run here without the GPU:
sd-cli is replaced by a fake that writes a PNG when the test allows it."""
import io
import json
import pathlib
import threading
import types
import urllib.error
import urllib.request

import pytest
from PIL import Image

SCRIPT = pathlib.Path(__file__).resolve().parents[3] / "llm" / "server" / "ps5-image-server"
pytestmark = pytest.mark.skipif(not SCRIPT.exists(), reason="src/llm not next to src/mia-app")


@pytest.fixture
def server(tmp_path):
    source = SCRIPT.read_text().replace('KEY = open("/srv/llm/api-key").read().strip()', 'KEY = "test"')
    source = source.replace('ThreadingHTTPServer(("127.0.0.1", 7861), Handler).serve_forever()', "")
    mod = {"__name__": "image_server"}
    exec(compile(source, str(SCRIPT), "exec"), mod)
    gates: dict[str, threading.Event] = {}
    calls: list[str] = []

    def fake_run(cmd, **kw):  # sd-cli: waits for its gate, then writes the image
        prompt = cmd[cmd.index("-p") + 1]
        calls.append(prompt)
        gates.setdefault(prompt, threading.Event()).wait(5)
        out = io.BytesIO()
        Image.new("RGB", (16, 16)).save(out, "PNG")
        pathlib.Path(cmd[cmd.index("-o") + 1]).write_bytes(out.getvalue())

    mod["subprocess"] = types.SimpleNamespace(run=fake_run, DEVNULL=-3, PIPE=-1)
    mod["free_gpu"] = lambda: None
    mod["LOCK"], mod["LAST"] = str(tmp_path / "generating"), str(tmp_path / "last")
    httpd = mod["ThreadingHTTPServer"](("127.0.0.1", 0), mod["Handler"])
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(method, path, body=None):
        req = urllib.request.Request(base + path, json.dumps(body).encode() if body is not None else None,
                                     {"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    yield types.SimpleNamespace(call=call, gates=gates, calls=calls, mod=mod)
    for g in gates.values():
        g.set()
    httpd.shutdown()


def draw_in_background(server, prompt, task):
    out = {}
    t = threading.Thread(target=lambda: out.update(r=server.call("POST", "/sdapi/v1/txt2img", {"prompt": prompt, "task_id": task})))
    t.start()
    return t, out


def wait_for(cond, timeout=5):
    import time
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end
        time.sleep(0.01)


def test_cancelled_before_its_request_is_read_never_starts(server):
    """Complement B: the client cancels a task the server has not registered yet (request still unread)."""
    assert server.call("POST", "/mia/tasks/t1/cancel") == (200, {"state": "cancelled"})
    status, body = server.call("POST", "/sdapi/v1/txt2img", {"prompt": "late", "task_id": "t1"})
    assert (status, body) == (409, {"error": "cancelled"}) and server.calls == []  # sd-cli never ran
    assert server.call("GET", "/mia/tasks/t1") == (200, {"state": "cancelled"})


def test_cancelled_while_waiting_for_its_turn_never_starts(server):
    first, _ = draw_in_background(server, "first", "a")
    wait_for(lambda: server.calls == ["first"])  # « first » holds the GPU
    second, out = draw_in_background(server, "second", "b")
    wait_for(lambda: server.call("GET", "/mia/tasks/b")[1]["state"] == "queued")
    assert server.call("POST", "/mia/tasks/b/cancel") == (200, {"state": "cancelled"})
    server.gates.setdefault("first", threading.Event()).set()
    first.join(5), second.join(5)
    assert out["r"] == (409, {"error": "cancelled"}) and server.calls == ["first"]
    assert server.call("GET", "/mia/tasks/a")[1]["state"] == "done"


def test_a_running_drawing_cannot_be_cancelled_and_is_reported_until_done(server):
    t, out = draw_in_background(server, "busy", "r")
    wait_for(lambda: server.calls == ["busy"])
    assert server.call("POST", "/mia/tasks/r/cancel") == (200, {"state": "running"})
    assert server.call("GET", "/sdapi/v1/progress")[1]["state"]["job_count"] == 1
    server.gates.setdefault("busy", threading.Event()).set()
    t.join(5)
    assert out["r"][0] == 200 and server.call("GET", "/mia/tasks/r") == (200, {"state": "done"})


def test_unknown_and_bad_task_ids(server):
    assert server.call("GET", "/mia/tasks/inconnu") == (200, {"state": "unknown"})
    assert server.call("POST", "/sdapi/v1/txt2img", {"prompt": "x", "task_id": "../../etc"})[0] == 400
    assert server.call("POST", "/mia/tasks/..%2F/cancel")[0] == 400


def test_open_webui_requests_without_task_id_still_work(server):
    server.gates.setdefault("owui", threading.Event()).set()
    status, body = server.call("POST", "/sdapi/v1/txt2img", {"prompt": "owui"})
    assert status == 200 and body["images"]
