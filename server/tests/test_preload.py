"""Lot 10: real ASGI requests, one event loop, deterministic GPU gates; no PS5 or network."""
import asyncio
from contextlib import asynccontextmanager

from test_loading import client as signed_client, make_app, until
from mia.chat import _drawing_job
from mia.llm import wait_out


@asynccontextmanager
async def client(app, login):
    c = await signed_client(app, login)
    try:
        yield c
    finally:
        await c.aclose()


def test_auth_model_rights_body_and_no_image_load(tmp_path):
    app = make_app(tmp_path)

    async def run():
        import httpx
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://mia") as anon:
            assert (await anon.post("/api/models/mao/load", headers={"X-Mia": "1"})).status_code == 401
        async with client(app, "aina") as c:
            assert (await c.post("/api/models/ministral/load")).status_code == 404
            assert (await c.post("/api/models/not-an-engine/load")).status_code == 404
            assert (await c.post("/api/models/mao/load", json={"prompt": "hello"})).status_code == 422
            assert (await c.post("/api/models/mao/load", headers={"X-Mia": "0"})).status_code == 403
            image = next(m.id for m in app.state.family.models.values() if m.kind == "image")
            assert (await c.post(f"/api/models/{image}/load")).json() == {"state": "asleep"}
            assert app.state.backend.loads == 0 and not app.state.tasks
    asyncio.run(run())


def test_latest_intention_only_and_per_person_limit(tmp_path):
    app = make_app(tmp_path)

    async def run():
        async with client(app, "aina") as c, client(app, "tao") as tao:
            await app.state.slot.acquire("answer")
            for model in ["mao", "mia-ou", "mao", "mia-ou", "mao", "mia-ou"]:
                assert (await c.post(f"/api/models/{model}/load")).status_code == 200
            assert len(app.state.tasks) == 1
            assert app.state.preloads.pending[1].id == "mia-ou"
            assert app.state.backend.loads == 0
            assert (await c.post("/api/models/mao/load")).status_code == 429
            # A different person can still choose; it replaces the single pending intention.
            assert (await tao.post("/api/models/mao/load")).status_code == 200
            app.state.slot.release()
            await until(c, "mao", "ready")
            assert app.state.backend.loads == 1
            await asyncio.gather(*app.state.tasks)
    asyncio.run(run())


def test_choices_during_load_do_not_cancel_it_and_keep_only_latest(tmp_path):
    app = make_app(tmp_path)
    backend = app.state.backend
    original = backend.load
    entered, finish = None, None
    calls = []

    async def load(engine):
        calls.append(engine)
        entered.set()
        await finish.wait()
        await original(engine)
    backend.load = load

    async def run():
        nonlocal entered, finish
        entered, finish = asyncio.Event(), asyncio.Event()
        async with client(app, "tao") as c:
            await c.post("/api/models/mao/load")
            await entered.wait()
            for model in ["mia-ou", "mao", "mia-ou"]:
                await c.post(f"/api/models/{model}/load")
            assert len(app.state.tasks) == 1 and len(calls) == 1
            finish.set()
            await until(c, "mia-ou", "ready")
            assert calls == [app.state.family.models[m].engine for m in ("mao", "mia-ou")]
            await asyncio.gather(*app.state.tasks)
    asyncio.run(run())


def test_drawing_retains_gpu_even_after_its_reader_stops(tmp_path):
    app = make_app(tmp_path)

    async def run():
        started, finish = asyncio.Event(), asyncio.Event()
        class Painter:
            async def draw(self, *args, **kwargs):
                started.set()
                await finish.wait()
                return b"png"
        app.state.painter = Painter()
        async with client(app, "aina") as c:
            await app.state.slot.acquire("drawing")
            drawing = asyncio.create_task(_drawing_job(app.state, "chat", []))
            await started.wait()
            assert (await c.post("/api/models/mao/load")).json() == {"state": "waiting"}
            await asyncio.sleep(.15)
            assert app.state.backend.loads == 0 and app.state.slot.busy
            finish.set()
            await drawing
            await until(c, "mao", "ready")
            await asyncio.gather(*app.state.tasks)
    asyncio.run(run())


def test_preload_cancellation_keeps_slot_through_repeated_cancellation(tmp_path):
    app = make_app(tmp_path)

    async def run():
        entered, cleaning, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()
        async def load(engine):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaning.set()
                await finish.wait()
        app.state.backend.load = load
        async with client(app, "aina") as c:
            await c.post("/api/models/mao/load")
            await entered.wait()
            task = app.state.preloads.task
            task.cancel()
            await cleaning.wait()
            task.cancel()
            await asyncio.sleep(0)
            assert app.state.slot.busy
            assert not await app.state.slot.take_if_free()
            finish.set()
            await wait_out(task)
            assert task.cancelled() and not app.state.slot.busy
    asyncio.run(run())


def test_pending_choice_rechecked_after_settings_change_and_expires(tmp_path, monkeypatch):
    from mia import preload
    app = make_app(tmp_path)

    async def run():
        async with client(app, "tao") as c:
            settings = (await c.get("/api/settings")).json()
            extra = settings["extra_models"][0]["id"]
            await app.state.slot.acquire()
            await c.post(f"/api/models/{extra}/load")
            await c.put("/api/settings", json={"extra_models": {extra: False}})
            app.state.slot.release()
            await asyncio.gather(*app.state.tasks)
            assert app.state.backend.loads == 0
            monkeypatch.setattr(preload, "MAX_AGE", -.1)
            await c.post("/api/models/mao/load")
            await asyncio.gather(*app.state.tasks)
            assert app.state.backend.loads == 0
    asyncio.run(run())


def test_image_choice_withdraws_pending_text_and_ready_model_does_not_reload(tmp_path):
    app = make_app(tmp_path)

    async def run():
        async with client(app, "aina") as c:
            await c.post("/api/models/mao/load")
            await until(c, "mao", "ready")
            await asyncio.gather(*app.state.tasks)
            await c.post("/api/models/mao/load")
            await asyncio.gather(*app.state.tasks)
            assert app.state.backend.loads == 1
            await app.state.slot.acquire("answer")
            await c.post("/api/models/mia-ou/load")
            image = next(m.id for m in app.state.family.models.values() if m.kind == "image")
            await c.post(f"/api/models/{image}/load")
            await asyncio.gather(*app.state.tasks)
            assert app.state.preloads.pending is None
            assert app.state.backend.loads == 1
            app.state.slot.release()
    asyncio.run(run())
