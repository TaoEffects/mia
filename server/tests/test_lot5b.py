"""Lot 5b: drawing with FLUX (ps5-image-server), retouching, « Mes images »."""
import asyncio
import base64
import io
import json

import httpx
import pytest
from PIL import Image

from mia import images
from mia.chat import draw_answer
from mia.images import DrawError, Painter


def png_bytes(color=(10, 200, 30)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(out, "PNG")
    return out.getvalue()


def events_of(r):
    return [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]


def draw(client, chat_id, content, files_=()):
    return client.post(f"/api/chats/{chat_id}/messages", json={"content": content, "model": "images", "files": list(files_)})


# ---------------------------------------------------------------- the image server client

def test_painter_request_and_answer():
    seen = {}

    def server(request):
        seen.update(path=request.url.path, body=json.loads(request.content))
        return httpx.Response(200, json={"images": [base64.b64encode(png_bytes()).decode()]})

    p = Painter("http://images", transport=httpx.MockTransport(server))
    png = asyncio.run(p.draw("un chat", ["data:a", "data:b", "data:c", "data:d"], "t1"))
    assert png == png_bytes() and seen["path"] == "/sdapi/v1/txt2img"
    assert seen["body"] == {"prompt": "un chat", "width": 1024, "height": 1024, "ref_images": ["data:a", "data:b", "data:c"], "task_id": "t1"}


@pytest.mark.parametrize("answer", [
    httpx.Response(500, json={"error": "sd-cli failed"}),
    httpx.Response(200, json={"images": []}),
    httpx.Response(200, json={"images": [base64.b64encode(b"pas une image").decode()]}),
    httpx.Response(502, text="bad gateway"),
])
def test_painter_errors(answer):
    p = Painter("http://images", transport=httpx.MockTransport(lambda r: answer))
    with pytest.raises((DrawError, OSError)):
        asyncio.run(p.draw("x", [], "t"))


def test_plan():
    assert images.plan("un chat", [], None) == ("un chat", [], "drawing")
    prompt, refs, code = images.plan("avec une perruque", ["data:photo"], None)
    assert prompt.startswith("Edit this photo: avec une perruque.") and refs == ["data:photo"] and code == "retouching"
    prompt, refs, code = images.plan("plus sombre", [], {"prompt": "un chat", "image": "data:last"})
    assert prompt == "un chat Modification demandée : plus sombre" and refs == ["data:last"] and code == "retouching"


# ---------------------------------------------------------------- drawing in a conversation

def test_a_drawing_is_kept_in_the_conversation_and_the_gallery(app, aina, tao):
    chat = aina.post("/api/chats", json={}).json()
    events = events_of(draw(aina, chat["id"], "un chat roux"))
    assert [e["type"] for e in events] == ["start", "status", "files", "done"]
    assert events[1] == {"type": "status", "code": "drawing"}
    drawn = events[2]["items"][0]
    assert drawn["drawn"] is True and drawn["mime"] == "image/png"
    saved = aina.get(f"/api/chats/{chat['id']}").json()["messages"][-1]
    assert saved["files"] == [drawn] and saved["prompt"] == "un chat roux" and saved["status"] == "done"
    img = Image.open(io.BytesIO(aina.get(f"/api/files/{drawn['id']}").content))
    assert img.size == (64, 64) and img.getpixel((0, 0)) == (90, 160, 220)  # the painter's image
    gallery = aina.get("/api/files/drawings").json()
    assert [g["id"] for g in gallery] == [drawn["id"]]
    assert tao.get("/api/files/drawings").json() == []  # each person their own
    assert tao.get(f"/api/files/{drawn['id']}").status_code == 404


def test_changing_the_last_drawing(app, aina):
    chat = aina.post("/api/chats", json={}).json()
    draw(aina, chat["id"], "un chat roux")
    events = events_of(draw(aina, chat["id"], "plus sombre"))
    assert {"type": "status", "code": "retouching"} in events
    assert app.state.painter.calls[-1] == ("un chat roux Modification demandée : plus sombre", 1)


def test_retouching_a_photo(app, aina):
    photo = aina.post("/api/files", content=png_bytes((200, 0, 0)), headers={"Content-Type": "image/png", "X-File-Name": "moi.png"}).json()
    chat = aina.post("/api/chats", json={}).json()
    events = events_of(draw(aina, chat["id"], "avec une perruque bleue", [photo["id"]]))
    assert {"type": "status", "code": "retouching"} in events and events[-1]["type"] == "done"
    prompt, refs = app.state.painter.calls[-1]
    assert prompt.startswith("Edit this photo: avec une perruque bleue.") and refs == 1


def test_who_may_draw_and_what(app, zaza, aina):
    zchat = zaza.post("/api/chats", json={}).json()
    assert draw(zaza, zchat["id"], "un chat").status_code == 403  # no images for Zaza
    doc = aina.post("/api/files", content=b"texte", headers={"Content-Type": "text/plain"}).json()
    chat = aina.post("/api/chats", json={}).json()
    assert draw(aina, chat["id"], "dessine ça", [doc["id"]]).status_code == 400  # documents are not drawn
    assert app.state.painter.calls == []


def test_a_failed_drawing_is_an_error_without_file(app, aina):
    async def broken(prompt, refs, task_id=None):
        raise DrawError("sd-cli failed")

    app.state.painter.draw = broken
    chat = aina.post("/api/chats", json={}).json()
    events = events_of(draw(aina, chat["id"], "un chat"))
    assert events[-1] == {"type": "error", "message": images.error_message("image_failed", "ja"), "code": "image_failed"}
    assert aina.get(f"/api/chats/{chat['id']}").json()["messages"][-1]["content"] == events[-1]["message"]
    assert aina.get(f"/api/chats/{chat['id']}").json()["messages"][-1]["status"] == "error"
    assert aina.get("/api/files/drawings").json() == []
    assert not app.state.slot.busy


def test_stopping_keeps_the_slot_until_the_image_server_is_done(app):
    gate = {}

    async def slow(prompt, refs, task_id=None):
        await gate["done"].wait()
        return png_bytes()

    app.state.painter.draw = slow
    store = app.state.store
    chat = store.create_chat("u-aina", "t")
    store.add_message(chat["id"], id="q", parent_id=None, role="user", content="un chat")

    async def run():
        gate["done"] = asyncio.Event()
        gen = draw_answer(app.state, chat["id"], "q", app.state.family.models["images"], "u-aina")
        assert json.loads((await anext(gen))[6:])["type"] == "start"
        assert json.loads((await anext(gen))[6:]) == {"type": "status", "code": "drawing"}
        pending = asyncio.ensure_future(anext(gen))  # waiting for the image server
        await asyncio.sleep(0.05)
        pending.cancel()  # the page is closed
        await asyncio.sleep(0.05)
        assert app.state.slot.busy  # FLUX is still drawing on the GPU: the slot stays taken
        gate["done"].set()
        await asyncio.gather(pending, return_exceptions=True)
        await gen.aclose()
        await asyncio.sleep(0.05)  # the drawing job releases the slot itself once the drawing is over
        return app.state.slot.busy

    assert asyncio.run(run()) is False
    assert store.messages_of(chat["id"])[-1]["status"] == "partial"
    assert store.drawings_of("u-aina") == []  # the stopped drawing is dropped


def test_a_drawing_is_named_by_its_prompt_in_a_text_conversation(app, aina):
    seen = []
    real = app.state.backend.stream
    app.state.backend.stream = lambda m, model, o: seen.append(m) or real(m, model, o)
    chat = aina.post("/api/chats", json={}).json()
    draw(aina, chat["id"], "un chat roux")
    aina.post(f"/api/chats/{chat['id']}/messages", json={"content": "c'est joli ?", "model": "mia-ou"})
    assert seen[0][-2] == {"role": "assistant", "content": "\n\n[Mia がかいた絵：un chat roux]"}


# ---------------------------------------------------------------- L5b-R1: the end of THIS drawing must be certain

class ImageServer:
    """A fake ps5-image-server speaking the task protocol (same rules as src/llm/server/ps5-image-server):
    the txt2img request is lost on the client side; what happens to the task on the server is set by the test."""

    def __init__(self, state="unknown", reachable=True):
        self.state = state  # what the server knows of the task: unknown, queued, running, done, failed, cancelled
        self.reachable = reachable
        self.asked: list[str] = []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/sdapi/v1/txt2img":
            raise httpx.ReadError("connection lost")
        self.asked.append(path)
        if not self.reachable:
            raise httpx.ConnectError("restarting")
        if path.endswith("/cancel"):
            if self.state in ("unknown", "queued"):
                self.state = "cancelled"  # atomic on the server: it will never start
            return httpx.Response(200, json={"state": self.state})
        return httpx.Response(200, json={"state": self.state})


def painter_for(server, monkeypatch):
    monkeypatch.setattr(images, "SETTLE_POLL", 0.01)
    monkeypatch.setattr(images, "SETTLE_MAX_POLL", 0.01)
    return Painter("http://images", transport=httpx.MockTransport(server.handler))


def test_lost_before_the_server_registered_it_is_cancelled_for_good(monkeypatch):
    """Complement B: the request is still unread on the server (not counted anywhere). Cancelling it is the
    confirmation: the server will refuse it when it gets to it (see the image server test)."""
    server = ImageServer(state="unknown")
    with pytest.raises(DrawError, match="task cancelled"):
        asyncio.run(painter_for(server, monkeypatch).draw("x", [], "t1"))
    assert server.asked == ["/mia/tasks/t1/cancel"] and server.state == "cancelled"


def test_lost_while_queued_it_is_cancelled_before_starting(monkeypatch):
    server = ImageServer(state="queued")
    with pytest.raises(DrawError, match="task cancelled"):
        asyncio.run(painter_for(server, monkeypatch).draw("x", [], "t1"))


def test_lost_while_running_waits_until_it_is_done(monkeypatch):
    server = ImageServer(state="running")
    painter = painter_for(server, monkeypatch)

    async def run():
        task = asyncio.create_task(painter.draw("x", [], "t1"))
        await asyncio.sleep(0.15)
        assert not task.done() and server.asked.count("/mia/tasks/t1") > 3  # still drawing: still waiting
        server.state = "done"
        with pytest.raises(DrawError, match="task done"):
            await task

    asyncio.run(run())


def test_no_time_limit_without_confirmation(app, monkeypatch):
    """Complement A: neither a silent server nor one still saying « running » frees the GPU, however long;
    the answer on screen ends (RESPONSE_PATIENCE) but the slot stays taken until the confirmation."""
    server = ImageServer(state="running", reachable=False)
    app.state.painter = painter_for(server, monkeypatch)
    monkeypatch.setattr(images, "RESPONSE_PATIENCE", 0.2)
    store = app.state.store
    chat = store.create_chat("u-aina", "t")
    store.add_message(chat["id"], id="q", parent_id=None, role="user", content="un chat")

    async def run():
        gen = draw_answer(app.state, chat["id"], "q", app.state.family.models["images"], "u-aina")
        events = [json.loads(e[6:]) async for e in gen]  # ends after RESPONSE_PATIENCE
        assert events[-1] == {"type": "error", "code": "image_timeout", "message": images.error_message("image_timeout", "fr")}
        await asyncio.sleep(0.2)
        assert app.state.slot.busy and await app.state.slot.take_if_free() is False  # no text, no preload
        server.reachable = True  # the server answers again, still drawing
        await asyncio.sleep(0.2)
        assert app.state.slot.busy
        server.state = "done"  # confirmed: only now
        for _ in range(100):
            if not app.state.slot.busy:
                break
            await asyncio.sleep(0.01)
        return app.state.slot.busy

    assert asyncio.run(run()) is False
    assert store.messages_of(chat["id"])[-1]["status"] == "error"
    assert store.drawings_of("u-aina") == []


def test_a_restarted_server_confirms_by_cancelling_again(monkeypatch):
    """The server forgot the task (restart: its old drawing died with it): asking to cancel again confirms."""
    server = ImageServer(state="running")
    painter = painter_for(server, monkeypatch)

    async def run():
        task = asyncio.create_task(painter.draw("x", [], "t1"))
        await asyncio.sleep(0.05)
        server.state = "unknown"  # restarted
        with pytest.raises(DrawError, match="task cancelled"):
            await task

    asyncio.run(run())
    assert server.asked.count("/mia/tasks/t1/cancel") == 2


def test_stopping_the_answer_leaves_the_slot_to_the_drawing(app, monkeypatch):
    """The person stops: the drawing job keeps the slot until the image server confirms the end."""
    server = ImageServer(state="running")
    app.state.painter = painter_for(server, monkeypatch)
    store = app.state.store
    chat = store.create_chat("u-aina", "t")
    store.add_message(chat["id"], id="q", parent_id=None, role="user", content="un chat")

    async def run():
        gen = draw_answer(app.state, chat["id"], "q", app.state.family.models["images"], "u-aina")
        await anext(gen)  # start
        await anext(gen)  # drawing
        pending = asyncio.ensure_future(anext(gen))
        await asyncio.sleep(0.05)
        pending.cancel()  # page closed
        await asyncio.gather(pending, return_exceptions=True)
        await gen.aclose()
        await asyncio.sleep(0.1)
        busy_while_drawing = app.state.slot.busy
        server.state = "done"
        for _ in range(100):
            if not app.state.slot.busy:
                break
            await asyncio.sleep(0.01)
        return busy_while_drawing, app.state.slot.busy

    assert asyncio.run(run()) == (True, False)


def test_server_never_reached_fails_at_once(monkeypatch):
    asked = []

    def handler(request):
        asked.append(request.url.path)
        raise httpx.ConnectError("refused")

    painter = Painter("http://images", transport=httpx.MockTransport(handler))
    with pytest.raises(DrawError, match="unreachable"):
        asyncio.run(painter.draw("x", [], "t1"))
    assert asked == ["/sdapi/v1/txt2img"]  # nothing started: no need to settle


# ---------------------------------------------------------------- stopping the server waits for the drawings (Sol, relancer.sh P2-2)

def test_stopping_the_server_waits_for_a_drawing_in_progress(app):
    """uvicorn stops on SIGTERM: no new request, open answers end, then the app's shutdown waits for its background
    tasks — a drawing that just started keeps the GPU until its confirmed end, even if relancer.sh checked
    « no drawing » a moment before."""
    from mia.main import finish_background_work

    async def run():
        gate = asyncio.Event()

        async def drawing():  # holds the slot like _drawing_job, releases it at its end
            try:
                await gate.wait()
            finally:
                app.state.slot.release()

        await app.state.slot.acquire()
        job = asyncio.create_task(drawing())
        app.state.tasks.add(job)
        job.add_done_callback(app.state.tasks.discard)
        stopping = asyncio.create_task(finish_background_work(app))
        await asyncio.sleep(0.1)
        assert not stopping.done() and app.state.slot.busy  # the server does not exit while FLUX draws
        gate.set()
        await stopping
        return app.state.slot.busy

    assert asyncio.run(run()) is False


def test_lifespan_waits_for_a_real_drawing_nobody_waits_for_any_more(app, monkeypatch):
    """The real lifespan, through the TestClient: a drawing started by a real request (draw_answer → _drawing_job),
    whose answer on screen has already ended (RESPONSE_PATIENCE), still keeps the server from finishing its
    shutdown until it ends. (Sol's counter-review of c5212e1: the previous version of this test waited for no task.)"""
    import threading

    from fastapi.testclient import TestClient

    from conftest import PEOPLE

    monkeypatch.setattr(images, "RESPONSE_PATIENCE", 0.2)
    gate, started, finished = threading.Event(), threading.Event(), threading.Event()

    class SlowPainter:  # FLUX drawing until the test lets it end
        async def draw(self, prompt, refs, task_id=None):
            started.set()
            while not gate.is_set():
                await asyncio.sleep(0.01)
            finished.set()
            return png_bytes()

    app.state.painter = SlowPainter()
    client = TestClient(app, headers={"X-Mia": "1"})
    client.__enter__()  # lifespan startup
    try:
        assert client.post("/api/login", json={"login": "aina", "password": PEOPLE["aina"][4]}).status_code == 200
        chat = client.post("/api/chats", json={}).json()
        r = draw(client, chat["id"], "un chat")  # ends after RESPONSE_PATIENCE, the drawing goes on
        assert started.is_set() and not finished.is_set() and events_of(r)[-1]["type"] == "error"
        stopping = threading.Thread(target=client.__exit__, args=(None, None, None))  # lifespan shutdown
        stopping.start()
        stopping.join(0.5)
        assert stopping.is_alive() and not finished.is_set()  # the server does not exit while FLUX draws
    finally:
        gate.set()
    stopping.join(5)
    assert not stopping.is_alive() and finished.is_set() and not app.state.slot.busy


def test_health_says_the_instance_waits_for_its_drawings(app):
    """deploy/relancer.sh only stops instances that answer this (older ones would not wait)."""
    from fastapi.testclient import TestClient
    assert TestClient(app).get("/api/health").json() == {"stop": "waits"}


# ---------------------------------------------------------------- the size asked (Tao, 05/11: « en 1920x1080 » came back
# in the photo's own shape: a retouch keeps the photo's shape, and the image server knew no « 1920x1080 » nor « 1080p »)

@pytest.mark.parametrize("text,drawn,final", [
    ("mets-la en 1920x1080", (1360, 768), (1920, 1080)),
    ("en 1080 x 1920 pour mon téléphone", (768, 1360), (1080, 1920)),
    ("un fond d'écran 1080p", (1360, 768), (1920, 1080)),
    ("un fond d'écran 1080p vertical", (768, 1360), (1080, 1920)),
    ("en 4K", (1360, 768), (3840, 2160)),
    ("8000x4500 s'il te plaît", (1360, 768), (3840, 2160)),  # at most 4K
    ("format 16:9", (1360, 768), (1360, 768)),
    ("en format portrait", (768, 1360), (768, 1360)),
    ("en 4:3", (1184, 880), (1184, 880)),
    ("une image carrée", (1024, 1024), (1024, 1024)),
    ("en paysage", (1360, 768), (1360, 768)),
    ("une affiche verticale", (768, 1360), (768, 1360)),
    ("un fond d'écran 4k portrait", (768, 1360), (2160, 3840)),
])
def test_sizes_asked(text, drawn, final):
    size = images.size_asked(text)
    assert size.drawn == drawn and size.final == final
    assert all(v % 16 == 0 and v <= images.DRAWN_SIDE for v in size.drawn)


@pytest.mark.parametrize("text", ["un paysage de montagne", "une maison de 100 mètres carrés", "le portrait de ma fille",
                                  "1000x100", "un chat",
                                  # Sol's counter-review of f50aa6e: what the picture shows is not its format
                                  "un chat avec une rayure verticale", "ajoute une ligne horizontale",
                                  "un square avec des arbres", "un plan carré", "une story de vacances"])
def test_no_size_without_explicit_words(text):
    assert images.size_asked(text) is None


def drawn_size(client, events) -> tuple[int, int]:
    file_id = next(e for e in events if e["type"] == "files")["items"][0]["id"]
    with Image.open(io.BytesIO(client.get(f"/api/files/{file_id}").content)) as img:
        return img.size


def test_a_retouch_in_1920x1080_comes_back_in_1920x1080(app, aina):
    """Tao's case: a photo retouched « en 1920x1080 »."""
    photo = aina.post("/api/files", content=png_bytes((200, 0, 0)), headers={"Content-Type": "image/png", "X-File-Name": "moi.png"}).json()
    chat = aina.post("/api/chats", json={}).json()
    events = events_of(draw(aina, chat["id"], "mets cette photo en style ghibli, en 1920x1080", [photo["id"]]))
    assert events[-1]["type"] == "done"
    assert app.state.painter.sizes == [(1360, 768)]  # FLUX draws one megapixel in 16:9, not the photo's shape
    assert drawn_size(aina, events) == (1920, 1080)


def test_without_a_size_nothing_changes(app, aina):
    chat = aina.post("/api/chats", json={}).json()
    events = events_of(draw(aina, chat["id"], "un chat roux"))
    assert app.state.painter.sizes == [None] and drawn_size(aina, events) == (64, 64)  # what the image server gave


def test_changing_a_drawing_keeps_its_size(app, aina):
    chat = aina.post("/api/chats", json={}).json()
    draw(aina, chat["id"], "un chat roux en 1920x1080")
    events = events_of(draw(aina, chat["id"], "plus sombre"))
    assert app.state.painter.sizes == [(1360, 768), (1360, 768)] and drawn_size(aina, events) == (1920, 1080)
    events = events_of(draw(aina, chat["id"], "ajoute une ligne horizontale"))  # what it shows, not a format
    assert app.state.painter.sizes[-1] == (1360, 768) and drawn_size(aina, events) == (1920, 1080)
    events = events_of(draw(aina, chat["id"], "maintenant en carré"))  # a new size wins
    assert app.state.painter.sizes[-1] == (1024, 1024) and drawn_size(aina, events) == (1024, 1024)


def test_the_painter_sends_the_size_asked():
    seen = {}

    def server(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"images": [base64.b64encode(png_bytes()).decode()]})

    p = Painter("http://images", transport=httpx.MockTransport(server))
    asyncio.run(p.draw("x", [], "t1", (1360, 768)))
    assert (seen["width"], seen["height"]) == (1360, 768)
    asyncio.run(p.draw("x", [], "t2"))
    assert (seen["width"], seen["height"]) == (1024, 1024)  # unchanged without a size


def test_stopping_the_server_cancels_agent_jobs_as_interrupted(app):
    """Shutting down cancels running Mia.gent jobs promptly (marked interrupted), while still waiting for active drawings."""
    from mia.main import finish_background_work

    p = app.state.agent_store.create("aina", "Shutdown test")
    job = app.state.agent_store.start("aina", p["id"], "Long research", "mock", reflection=False)

    async def run():
        gate = asyncio.Event()
        agent_started = asyncio.Event()

        async def drawing():
            try:
                await gate.wait()
            finally:
                app.state.slot.release()

        async def slow_agent(job_arg, owner_arg, model_arg):
            agent_started.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                if job_arg["id"] in app.state.agent_runner._shutting_down:
                    app.state.agent_store.update_job(
                        job_arg["id"],
                        state="interrupted",
                        error="Serveur redémarré pendant la tâche. Les fichiers sont conservés.",
                    )
                raise

        app.state.agent_runner.run = slow_agent
        await app.state.slot.acquire()
        draw_task = asyncio.create_task(drawing())
        app.state.tasks.add(draw_task)
        draw_task.add_done_callback(app.state.tasks.discard)

        app.state.agent_runner.launch(job, "aina", object())
        await agent_started.wait()

        stopping = asyncio.create_task(finish_background_work(app))
        await asyncio.sleep(0.05)
        assert not stopping.done() and app.state.slot.busy  # still waits for active GPU drawing
        gate.set()
        await asyncio.wait_for(stopping, timeout=1.0)
        return app.state.agent_store.job(job["id"])

    saved = asyncio.run(run())
    assert saved["state"] == "interrupted"
    assert "Serveur redémarré" in (saved.get("error") or "")
    assert app.state.slot.busy is False
