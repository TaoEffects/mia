"""Lot 2 review (L2-R1, L2-R2): settings changed at the same time, and model loads coordinated with answers.

These tests run the app in ONE event loop (httpx.AsyncClient + ASGITransport), like uvicorn does, so a
background preload keeps running between requests, and a real answer can be in progress meanwhile."""
from pathlib import Path
import asyncio
import json
import threading
import time

import bcrypt
import httpx

from mia import settings as settings_module
from mia.chat import answer
from mia.config import Settings
from mia.main import create_app


def make_app(tmp_path, load_delay=0.0, delay=0.0):
    app = create_app(Settings(family_path=Path(__file__).with_name("famille.test.toml"), login_domain="example.org", db_path=tmp_path / "mia.db", fake_delay=delay, fake_load_delay=load_delay))
    from conftest import FakeSearcher
    app.state.searcher = FakeSearcher()
    for login in ("aina", "tao"):
        app.state.store.upsert_user(id=f"u-{login}", email=f"{login}@example.org", name=login, role="user",
                                    password_hash=bcrypt.hashpw(b"x", bcrypt.gensalt(4)).decode())
    return app


async def client(app, login):
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://mia", headers={"X-Mia": "1"})
    assert (await c.post("/api/login", json={"login": login, "password": "x"})).status_code == 200
    return c


async def states(c):
    return {m["id"]: m["state"] for m in (await c.get("/api/models")).json()}


async def until(c, model, state, timeout=2.0):
    end = time.monotonic() + timeout
    while (await states(c))[model] != state:
        assert time.monotonic() < end, f"{model} never became {state}"
        await asyncio.sleep(0.01)


# ---------------------------------------------------------------- L2-R1: two settings changed at the same time

def test_store_applies_concurrent_changes_one_after_the_other(tmp_path):
    store = make_app(tmp_path).state.store

    def slow(key):
        def change(stored):
            time.sleep(0.1)  # both would read the old version without the lock
            return {**stored, key: True}
        return lambda: store.update_settings("u-aina", change)

    threads = [threading.Thread(target=slow(k)) for k in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert store.get_settings("u-aina") == {"a": True, "b": True}


def test_two_switches_at_the_same_time_are_both_kept(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    real_apply = settings_module.apply

    def slow_apply(*args):
        time.sleep(0.1)
        return real_apply(*args)

    monkeypatch.setattr(settings_module, "apply", slow_apply)

    async def run():
        c = await client(app, "aina")
        r1, r2 = await asyncio.gather(c.put("/api/settings", json={"features": {"web": False}}),
                                      c.put("/api/settings", json={"features": {"images": False}}))
        assert r1.status_code == r2.status_code == 200
        features = (await c.get("/api/settings")).json()["features"]
        assert features["web"] is False and features["images"] is False
        # a refused change writes nothing, even mixed with an allowed one
        r = await c.put("/api/settings", json={"features": {"reflexion": False}, "extra_models": {"ministral": True}})
        assert r.status_code == 403
        assert (await c.get("/api/settings")).json()["features"]["reflexion"] is True

    asyncio.run(run())


# ---------------------------------------------------------------- L2-R2: loads and answers share one slot

def test_two_quick_choices_never_load_two_models_at_once(tmp_path):
    app = make_app(tmp_path, load_delay=0.15)
    backend = app.state.backend

    async def run():
        c = await client(app, "aina")
        assert (await c.post("/api/models/mia-ou/load")).json() == {"state": "loading"}
        assert (await c.post("/api/models/mao/load")).json() == {"state": "waiting"}  # the GPU is busy
        s = await states(c)
        assert s["mia-ou"] == "loading" and s["mao"] == "waiting"
        # No browser retry: the last intention starts by itself once the first load ends.
        await until(c, "mao", "ready")
        s = await states(c)
        assert s["mia-ou"] == "asleep" and list(s.values()).count("ready") == 1
        assert backend.loads == 2  # never two loads at once (FakeBackend.load asserts it too)

    asyncio.run(run())


def test_no_preload_while_an_answer_is_being_written(tmp_path):
    """A real answer in progress (not a faked lock): preloading waits, the answer is not disturbed."""
    app = make_app(tmp_path, delay=0.05)
    store, family = app.state.store, app.state.family

    async def run():
        c = await client(app, "tao")  # another person must never interrupt Aina's response
        chat = store.create_chat("u-aina", "t")
        store.add_message(chat["id"], id="q", parent_id=None, role="user", content="un deux trois quatre")
        gen = answer(app.state, chat["id"], "q", family.models["mia-ou"], {})
        kinds = [json.loads((await anext(gen))[6:])["type"] for _ in range(3)]  # start, waking, first word
        assert kinds == ["start", "status", "delta"]
        assert (await c.post("/api/models/mao/load")).json() == {"state": "waiting"}
        assert (await states(c))["mia-ou"] == "ready"  # still the answer's model
        rest = [json.loads(e[6:])["type"] async for e in gen]
        assert rest[-1] == "done"
        await until(c, "mao", "ready")

    asyncio.run(run())


def test_preload_then_a_message_with_another_model(tmp_path):
    """The message waits for the preload to end, then wakes its own model: never both at once."""
    app = make_app(tmp_path, load_delay=0.15)

    async def run():
        c = await client(app, "aina")
        chat = (await c.post("/api/chats", json={})).json()
        assert (await c.post("/api/models/mao/load")).json() == {"state": "loading"}
        r = await c.post(f"/api/chats/{chat['id']}/messages", json={"content": "x", "model": "mia-ou"})
        events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
        codes = [e.get("code") for e in events if e["type"] == "status"]
        assert codes == ["waiting", "waking"] and events[-1]["type"] == "done"
        s = await states(c)
        assert s["mia-ou"] == "ready" and s["mao"] == "asleep"
        assert app.state.backend.loads == 2

    asyncio.run(run())


def test_a_failed_preload_frees_the_slot(tmp_path):
    app = make_app(tmp_path)

    async def broken(engine):
        raise RuntimeError("le modèle ne charge pas")

    app.state.backend.load = broken

    async def run():
        c = await client(app, "aina")
        await c.post("/api/models/mao/load")
        for _ in range(100):
            if not app.state.slot.busy:
                break
            await asyncio.sleep(0.01)
        assert not app.state.slot.busy

    asyncio.run(run())


def test_preload_shows_waiting_then_loading(tmp_path):
    """Preloading while another service holds the GPU: the menu shows « waiting », then « loading », then ready."""
    app = make_app(tmp_path, load_delay=0.3)
    app.state.backend.busy_elsewhere = 0.3

    async def run():
        c = await client(app, "aina")
        assert (await c.post("/api/models/mao/load")).json() == {"state": "loading"}
        seen = []
        for _ in range(200):
            s = (await states(c))["mao"]
            if not seen or seen[-1] != s:
                seen.append(s)
            if s == "ready":
                break
            await asyncio.sleep(0.01)
        return seen

    assert asyncio.run(run()) == ["waiting", "loading", "ready"]
