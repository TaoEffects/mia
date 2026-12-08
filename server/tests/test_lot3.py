"""Lot 3: instructions per person, the real router backend (against a fake router), history that fits."""
from pathlib import Path
import asyncio
import json
from datetime import datetime

import anyio
import httpx
import pytest

from mia import prompts, router
from mia.chat import answer, fit
from mia.family import Family, Model
from mia.llm import Piece
from mia.router import LoadError, RouterBackend

FAMILY = Family.load(Path(__file__).with_name("famille.test.toml"))
NOW = datetime(2026, 11, 4, 15, 0, tzinfo=prompts.PARIS)
TOOL_WORDS = ("search_web", "create_automation", "creer_document_pdf", "ranger_papier", "lire_document",
              "envoyer_mail", "chercher_avec_photos", "demarche_officielle", "bouton Image", "Imageボタン")


# ---------------------------------------------------------------- instructions

@pytest.mark.parametrize("login,locale,model,expect", [
    ("zaza", "fr-FR", "mia-ou", ["Atelier Exemple", "mercredi 4 novembre 2026", "le Mia.ou (gemma-4-26b-a4b)"]),
    ("zaza", "fr-FR", "mao", ["« le Mao » de Zaza", "Atelier Exemple"]),
    ("tao", "fr-FR", "mao-code", ["« Mao code » de Tao", "style concis", "Mao code (qwen3.8-27b)"]),
    ("francois", "fr-FR", "mia-ou", ["Unreal Engine 5"]),
    ("aina", "ja-JP", "mao", ["Ainaさんの「le Mao（マオ）」", "日本語", "2026年11月4日（水）"]),
])
def test_each_person_gets_their_instructions(login, locale, model, expect, tmp_path):
    name = login.capitalize()
    import shutil
    for path in prompts.ROOT.glob("*.md"):
        shutil.copy(path, tmp_path / path.name)
    shutil.copytree(prompts.ROOT / "models", tmp_path / "models")
    (tmp_path / "people").mkdir()
    (tmp_path / "people" / f"{login}.md").write_text({
        "zaza": "Atelier Exemple", "tao": "style concis", "francois": "Unreal Engine 5", "aina": "日本語"
    }[login])
    text = prompts.build(login, name, locale, FAMILY.models[model], NOW, root=tmp_path)
    for part in expect:
        assert part in text, part
    assert "{{" not in text
    assert not [w for w in TOOL_WORDS if w in text]  # no tool before it exists (lots 4 to 6)


def test_unknown_person_gets_the_common_part_only():
    text = prompts.build("inconnu", "X", "fr-FR", FAMILY.models["mia-ou"], NOW)
    assert text.startswith("Nous sommes le mercredi 4 novembre 2026")


def test_messages_carry_the_instructions_of_the_sender(zaza, app):
    seen = []
    real = app.state.backend.stream
    app.state.backend.stream = lambda m, model, o: seen.append(m) or real(m, model, o)
    chat = zaza.post("/api/chats", json={}).json()
    zaza.post(f"/api/chats/{chat['id']}/messages", json={"content": "coucou", "model": "mao"})
    system = seen[0][0]
    assert system["role"] == "system" and "« le Mao » de Zaza" in system["content"]
    assert seen[0][1:] == [{"role": "user", "content": "coucou"}]


# ---------------------------------------------------------------- history that fits in the context

def test_history_keeps_the_latest_messages_that_fit():
    small = Model(id="m", name="m", engine="e", context=100)  # budget: 100 * 0.6 * 3 = 180 characters
    history = [{"role": "user", "content": "a" * 100}, {"role": "assistant", "content": "b" * 100},
               {"role": "user", "content": "c" * 50}]
    assert [m["content"][0] for m in fit(history, small)] == ["b", "c"]
    huge = [{"role": "user", "content": "x" * 10_000}]
    assert fit(huge, small) == huge  # the newest message is always sent


def test_stopped_empty_answers_are_not_sent(app, zaza):
    seen = []
    real = app.state.backend.stream
    app.state.backend.stream = lambda m, model, o: seen.append(m) or real(m, model, o)
    chat = zaza.post("/api/chats", json={}).json()
    store = app.state.store
    store.add_message(chat["id"], id="u1", parent_id=None, role="user", content="un")
    store.add_message(chat["id"], id="a1", parent_id="u1", role="assistant", content="", status="partial")
    zaza.post(f"/api/chats/{chat['id']}/messages", json={"content": "deux", "parent_id": "a1"})
    assert [m["content"] for m in seen[0][1:]] == ["un", "deux"]


# ---------------------------------------------------------------- Réflexion: reasoning is announced, not shown

def test_thinking_is_a_status_not_text(aina):
    chat = aina.post("/api/chats", json={}).json()
    r = aina.post(f"/api/chats/{chat['id']}/messages", json={"content": "x", "options": {"reflexion": True}})
    events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
    assert [e.get("code") for e in events if e["type"] == "status"] == ["waking", "thinking"]
    text = "".join(e["text"] for e in events if e["type"] == "delta")
    assert text == "Réponse simulée (le Mia.ou, réflexion) : x" and "réfléchis" not in text


# ---------------------------------------------------------------- the real backend, against a fake router

class FakeRouter:
    """Answers like llama.cpp's router (/models, /models/load) and the queue (/v1/chat/completions)."""

    def __init__(self, load_after=2, chunks=None, load_status=200, raw: str | None = None):
        self.states = {"gemma-4-26b-a4b": "loaded", "gemma-4-12b-xl": "unloaded"}
        self.load_after, self.load_status = load_after, load_status
        self.chunks = chunks or []
        self.raw = raw  # exact body of the answer stream, when a test needs a broken one
        self.requests: list[tuple[str, str, dict | None]] = []
        self._polls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, request.url.path, body))
        assert request.headers["authorization"] == "Bearer test-key"
        if request.url.path == "/models":
            if any(s == "loading" for s in self.states.values()):
                self._polls += 1
                if self._polls >= self.load_after:
                    for m in self.states:
                        self.states[m] = "loaded" if self.states[m] == "loading" else "unloaded"
            return httpx.Response(200, json={"data": [{"id": m, "status": {"value": s}} for m, s in self.states.items()]})
        if request.url.path == "/models/load":
            if self.load_status != 200:
                return httpx.Response(self.load_status, text="no such model")
            self.states[body["model"]] = "loading"
            return httpx.Response(200, json={"success": True})
        if request.url.path == "/v1/chat/completions":
            lines = self.raw if self.raw is not None else \
                "".join(f"data: {json.dumps(c)}\n\n" for c in self.chunks) + "data: [DONE]\n\n"
            return httpx.Response(200, content=lines.encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(404)


def backend(fake: FakeRouter) -> RouterBackend:
    return RouterBackend("http://router", "http://queue", "test-key", transport=httpx.MockTransport(fake.handler))


def test_router_states(monkeypatch):
    fake = FakeRouter()
    b = backend(fake)
    assert asyncio.run(b.state("gemma-4-26b-a4b")) == "ready"
    assert asyncio.run(b.state("gemma-4-12b-xl")) == "asleep"
    assert asyncio.run(b.state("inconnu")) == "asleep"


def test_router_load_waits_until_loaded(monkeypatch):
    monkeypatch.setattr(router, "POLL", 0)
    fake = FakeRouter(load_after=3)
    asyncio.run(backend(fake).load("gemma-4-12b-xl"))
    assert fake.states == {"gemma-4-26b-a4b": "unloaded", "gemma-4-12b-xl": "loaded"}  # one model at a time
    assert [r for r in fake.requests if r[1] == "/models/load"] == [("POST", "/models/load", {"model": "gemma-4-12b-xl"})]


def test_router_load_errors(monkeypatch):
    monkeypatch.setattr(router, "POLL", 0)
    with pytest.raises(LoadError):
        asyncio.run(backend(FakeRouter(load_status=400)).load("gemma-4-12b-xl"))
    monkeypatch.setattr(router, "LOAD_TIMEOUT", 0)
    with pytest.raises(LoadError):
        asyncio.run(backend(FakeRouter(load_after=10**9)).load("gemma-4-12b-xl"))


def test_router_stream_text_thinking_and_request():
    chunks = [{"choices": [{"delta": {"reasoning_content": "hmm"}}]},
              {"choices": [{"delta": {"content": "Bon"}}]},
              {"choices": [{"delta": {"content": "jour"}}]},
              {"choices": [{"delta": {}, "finish_reason": "stop"}]}]
    fake = FakeRouter(chunks=chunks)
    model = FAMILY.models["mao"]

    async def run(options):
        return [p async for p in backend(fake).stream([{"role": "user", "content": "x"}], model, options)]

    assert asyncio.run(run({"réflexion": True})) == [Piece("thinking", "hmm"), Piece("text", "Bon"), Piece("text", "jour")]
    _, path, body = fake.requests[-1]
    assert path == "/v1/chat/completions"
    assert body["model"] == "gemma-4-12b-xl" and body["stream"] is True and body["temperature"] == 0.6
    assert body["chat_template_kwargs"] == {"enable_thinking": True}
    asyncio.run(run({}))
    assert fake.requests[-1][2]["chat_template_kwargs"] == {"enable_thinking": False}


def test_router_stream_errors():
    model = FAMILY.models["mia-ou"]

    async def run(fake):
        return [p async for p in backend(fake).stream([{"role": "user", "content": "x"}], model, {})]

    with pytest.raises(RuntimeError, match="trop long"):
        asyncio.run(run(FakeRouter(chunks=[{"error": {"message": "trop long"}}])))

    class Down(FakeRouter):
        def handler(self, request):
            if request.url.path == "/v1/chat/completions":
                return httpx.Response(500, text="model limit reached")
            return super().handler(request)

    with pytest.raises(RuntimeError, match="500"):
        asyncio.run(run(Down()))


def test_router_unreachable_means_asleep():
    def down(request):
        raise httpx.ConnectError("refused")

    b = RouterBackend("http://router", "http://queue", "k", transport=httpx.MockTransport(down))
    assert asyncio.run(b.state("gemma-4-26b-a4b")) == "asleep"


# ---------------------------------------------------------------- L3-R1: an answer cut between the model and the server

def sse(*chunks, done=False):
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + ("data: [DONE]\n\n" if done else "")


WORD = {"choices": [{"delta": {"content": "début de réponse"}}]}
STOP = {"choices": [{"delta": {}, "finish_reason": "stop"}]}


@pytest.fixture
def routed(app, aina):
    """Aina's client, with the app on the real RouterBackend in front of a fake router."""
    def use(fake):
        app.state.backend = backend(fake)
        chat = aina.post("/api/chats", json={}).json()
        r = aina.post(f"/api/chats/{chat['id']}/messages", json={"content": "x"})
        events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
        saved = aina.get(f"/api/chats/{chat['id']}").json()["messages"][-1]
        return [e["type"] for e in events], saved
    return use


@pytest.mark.parametrize("body,events,status,text", [
    ("", ["start", "error"], "error", ""),  # empty 200 body
    (sse(WORD), ["start", "delta", "error"], "error", "début de réponse"),  # cut after a word
    (sse(WORD, STOP), ["start", "delta", "done"], "done", "début de réponse"),  # finish_reason, no [DONE]
    (sse(WORD, done=True), ["start", "delta", "done"], "done", "début de réponse"),  # [DONE], no finish_reason
    (sse(WORD, STOP, done=True), ["start", "delta", "done"], "done", "début de réponse"),  # both (llama.cpp)
])
def test_an_answer_is_complete_only_when_the_model_says_so(routed, body, events, status, text):
    got_events, saved = routed(FakeRouter(raw=body))
    assert got_events == events
    assert saved["status"] == status and saved["content"] == text


def test_router_error_through_the_route(routed):
    class Down(FakeRouter):
        def handler(self, request):
            if request.url.path == "/v1/chat/completions":
                return httpx.Response(500, text="boom")
            return super().handler(request)

    got_events, saved = routed(Down())
    assert got_events == ["start", "error"] and saved["status"] == "error"


def test_stopping_a_real_backend_answer_keeps_it_partial(app):
    app.state.backend = backend(FakeRouter(raw=sse(WORD, {"choices": [{"delta": {"content": " et la suite"}}]}, STOP, done=True)))
    store = app.state.store
    chat = store.create_chat("u-aina", "t")
    store.add_message(chat["id"], id="q", parent_id=None, role="user", content="x")

    async def stop_after_first_word():
        gen = answer(app.state, chat["id"], "q", FAMILY.models["mia-ou"], {})
        assert json.loads((await anext(gen))[6:])["type"] == "start"
        assert json.loads((await anext(gen))[6:]) == {"type": "delta", "text": "début de réponse"}
        await gen.aclose()

    asyncio.run(stop_after_first_word())
    last = store.messages_of(chat["id"])[-1]
    assert last["status"] == "partial" and last["content"] == "début de réponse"


# ---------------------------------------------------------------- after the PS5 tests: the model knows the real menu

def menu_of(app, login):
    from mia.settings import menu
    person = app.state.family.person(f"{login}@example.org")
    return menu(app.state.family, person, app.state.store.get_settings(f"u-{login}"))


def test_the_menu_told_to_the_model_is_the_persons_real_menu(app, zaza, tao):
    z = prompts.build("zaza", "Zaza", "fr-FR", FAMILY.models["mia-ou"], NOW, menu=menu_of(app, "zaza"))
    assert "- le Mia.ou : rapide, pour le quotidien (lit environ 32 768 tokens ; environ 76 tokens/s mesurés" in z
    assert "à titre indicatif" in z and "- le Mao : " in z
    assert "Mao code" not in z and "FLUX" not in z and "Ministral" not in z  # her menu has 2 models
    tao.put("/api/settings", json={"extra_models": {"ministral": True, "qwen-9b": True}})
    t = prompts.build("tao", "Tao", "fr-FR", FAMILY.models["mia-ou"], NOW, menu=menu_of(app, "tao"))
    assert "Mao code" in t and "Ministral 14B" in t and "FLUX" not in t  # no drawing promised before lot 5
    tao.put("/api/settings", json={"extra_models": {"ministral": False}})
    t = prompts.build("tao", "Tao", "fr-FR", FAMILY.models["mia-ou"], NOW, menu=menu_of(app, "tao"))
    assert "Ministral" not in t and "Qwen 9B" in t


def test_the_menu_in_japanese(app, aina):
    a = prompts.build("aina", "Aina", "ja-JP", FAMILY.models["mao"], NOW, menu=menu_of(app, "aina"))
    assert "- le Mia.ou：速い・ふだん使い（約32,768トークンまで読める、PS5での目安：約76トークン/秒）" in a
    assert "FLUX" not in a and "{{" not in a


def test_the_menu_reaches_the_model(app, zaza):
    seen = []
    real = app.state.backend.stream
    app.state.backend.stream = lambda m, model, o: seen.append(m) or real(m, model, o)
    chat = zaza.post("/api/chats", json={}).json()
    zaza.post(f"/api/chats/{chat['id']}/messages", json={"content": "x"})
    system = seen[0][0]["content"]
    assert "- le Mia.ou : " in system and "- le Mao : " in system and "Mao code" not in system


# ---------------------------------------------------------------- after the PS5 tests: « waiting » is not « waking »

class LimitedRouter(FakeRouter):
    """Refuses loads with « model limit reached » `refusals` times (another service's answer), then accepts."""

    def __init__(self, refusals, **kw):
        super().__init__(**kw)
        self.refusals = refusals

    def handler(self, request):
        if request.url.path == "/models/load" and self.refusals:
            self.refusals -= 1
            self.requests.append(("POST", "/models/load", None))
            return httpx.Response(500, json={"error": {"code": 500, "message": "model limit reached, try again later"}})
        return super().handler(request)


def test_router_reports_waiting_while_the_gpu_is_busy_elsewhere(monkeypatch):
    monkeypatch.setattr(router, "POLL", 0.01)
    fake = LimitedRouter(refusals=3, load_after=2)
    b = backend(fake)

    async def run():
        seen = []
        task = asyncio.create_task(b.load("gemma-4-12b-xl"))
        while not task.done():
            seen.append(await b.state("gemma-4-12b-xl"))
            await asyncio.sleep(0.005)
        await task
        return seen

    seen = asyncio.run(run())
    assert "waiting" in seen and seen[-1] in ("loading", "ready")
    assert seen.index("waiting") < max(i for i, s in enumerate(seen) if s != "waiting")  # then it moved on
    assert asyncio.run(b.state("gemma-4-12b-xl")) == "ready"  # waiting is cleared once loaded


def test_answer_announces_waiting_then_waking(app, aina):
    app.state.backend.busy_elsewhere = 1.2  # another service keeps the GPU 1.2 s, then the model loads
    app.state.backend.load_delay = 0.6
    chat = aina.post("/api/chats", json={}).json()
    r = aina.post(f"/api/chats/{chat['id']}/messages", json={"content": "x"})
    events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
    assert [e.get("code") for e in events if e["type"] == "status"] == ["waking", "waiting", "waking"]
    assert events[-1]["type"] == "done"


def test_stopping_while_waiting_cancels_the_load(app):
    app.state.backend.busy_elsewhere = 5
    store = app.state.store
    chat = store.create_chat("u-aina", "t")
    store.add_message(chat["id"], id="q", parent_id=None, role="user", content="x")

    async def run():
        gen = answer(app.state, chat["id"], "q", FAMILY.models["mao"], {})
        assert json.loads((await anext(gen))[6:])["type"] == "start"
        assert json.loads((await anext(gen))[6:]) == {"type": "status", "code": "waking"}
        assert json.loads((await anext(gen))[6:]) == {"type": "status", "code": "waiting"}
        await gen.aclose()  # the person stops while the GPU is busy elsewhere
        await asyncio.sleep(0.05)
        return app.state.slot.busy, await app.state.backend.state("gemma-4-12b-xl")

    busy, state = asyncio.run(run())
    assert busy is False and state == "asleep"  # slot freed, load abandoned, nothing left « waiting »
    assert store.messages_of(chat["id"])[-1]["status"] == "partial"


# ---------------------------------------------------------------- L3-R2: the slot stays taken until a stopped load has ended

def slow_cleanup(app):
    """The model load waits for another service (« waiting »), and once stopped its cleanup stays blocked
    until `release` is set: like a router that takes a moment to give the GPU back."""
    backend = app.state.backend
    real_load = backend.load
    backend.busy_elsewhere = 30
    gate = {}

    async def load(engine):
        try:
            await real_load(engine)
        finally:
            await gate["release"].wait()

    backend.load = load
    return gate


async def started_answer(app, gate):
    gate["release"] = asyncio.Event()
    store = app.state.store
    chat = store.create_chat("u-aina", "t")
    store.add_message(chat["id"], id="q", parent_id=None, role="user", content="x")
    gen = answer(app.state, chat["id"], "q", FAMILY.models["mao"], {})
    kinds = [json.loads((await anext(gen))[6:]).get("code") or "start" for _ in range(3)]
    assert kinds == ["start", "waking", "waiting"]
    return gen, chat["id"]


def test_closing_an_answer_waits_for_the_stopped_load(app):
    gate = slow_cleanup(app)

    async def run():
        gen, chat_id = await started_answer(app, gate)
        closing = asyncio.create_task(gen.aclose())  # the person stops while the GPU is busy elsewhere
        await asyncio.sleep(0.1)
        assert not closing.done() and app.state.slot.busy  # the load is still cleaning up: slot kept
        assert await app.state.slot.take_if_free() is False  # nobody else gets it meanwhile
        gate["release"].set()
        await closing
        assert not app.state.slot.busy
        return chat_id

    chat_id = asyncio.run(run())
    assert app.state.store.messages_of(chat_id)[-1]["status"] == "partial"


def test_cancelling_the_request_waits_for_the_stopped_load(app):
    """Page closed: Starlette cancels the request's task (anyio). The shielded wait still holds the slot."""
    gate = slow_cleanup(app)

    async def run():
        gen, chat_id = await started_answer(app, gate)

        async def consume():
            async for _ in gen:
                pass

        async def request():
            async with anyio.create_task_group() as tg:
                tg.start_soon(consume)
                await asyncio.sleep(0.05)
                tg.cancel_scope.cancel()

        req = asyncio.create_task(request())
        await asyncio.sleep(0.2)
        assert not req.done() and app.state.slot.busy  # cancelled, but the stopped load has not ended yet
        gate["release"].set()
        await req
        assert not app.state.slot.busy
        return chat_id

    chat_id = asyncio.run(run())
    assert app.state.store.messages_of(chat_id)[-1]["status"] == "partial"
