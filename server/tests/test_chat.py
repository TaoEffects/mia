import asyncio
import json

from mia.chat import answer
from mia.llm import Piece


def mia_ou(app):
    return app.state.family.models["mia-ou"], {}


def events(response) -> list[dict]:
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def send(client, chat_id, content, parent_id=None):
    r = client.post(f"/api/chats/{chat_id}/messages", json={"content": content, "parent_id": parent_id})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    return events(r)


def test_conversation_is_streamed_saved_and_reopened(zaza):
    chat = zaza.post("/api/chats", json={}).json()
    ev = send(zaza, chat["id"], "Bonjour Mia")
    assert ev[0]["type"] == "start" and ev[-1]["type"] == "done"
    text = "".join(e["text"] for e in ev if e["type"] == "delta")
    assert text == "Réponse simulée (le Mia.ou, internet) : Bonjour Mia"

    send(zaza, chat["id"], "Et ensuite ?")
    opened = zaza.get(f"/api/chats/{chat['id']}").json()
    assert opened["title"] == "Bonjour Mia"
    msgs = opened["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[0]["parent_id"] is None
    assert all(msgs[i]["parent_id"] == msgs[i - 1]["id"] for i in range(1, 4))  # one chain
    assert opened["current_id"] == msgs[-1]["id"]
    assert zaza.get("/api/chats").json()[0]["id"] == chat["id"]


def test_model_sees_the_whole_branch(app, zaza):
    seen = []
    real = app.state.backend.stream

    def spy(messages, model, options):
        assert messages[0]["role"] == "system" and "Zaza" in messages[0]["content"]  # her instructions first
        seen.append([m["content"] for m in messages[1:]])
        return real(messages, model, options)

    app.state.backend.stream = spy
    chat = zaza.post("/api/chats", json={}).json()
    send(zaza, chat["id"], "un")
    send(zaza, chat["id"], "deux")
    assert seen[-1] == ["un", "Réponse simulée (le Mia.ou, internet) : un", "deux"]


def test_editing_an_old_message_makes_a_branch(zaza):
    chat = zaza.post("/api/chats", json={}).json()
    first = send(zaza, chat["id"], "un")[0]
    send(zaza, chat["id"], "deux")
    # new question from the first answer: a sibling of « deux », the old branch stays
    send(zaza, chat["id"], "deux bis", parent_id=first["assistant_message_id"])
    msgs = zaza.get(f"/api/chats/{chat['id']}").json()["messages"]
    children = [m["content"] for m in msgs if m["parent_id"] == first["assistant_message_id"]]
    assert children == ["deux", "deux bis"]


def test_nobody_reads_or_writes_another_persons_chat(zaza, aina):
    chat = zaza.post("/api/chats", json={}).json()
    send(zaza, chat["id"], "secret")
    assert aina.get(f"/api/chats/{chat['id']}").status_code == 404
    assert aina.post(f"/api/chats/{chat['id']}/messages", json={"content": "x"}).status_code == 404
    assert aina.delete(f"/api/chats/{chat['id']}").status_code == 404
    assert aina.get("/api/chats").json() == []
    assert zaza.get(f"/api/chats/{chat['id']}").status_code == 200


def test_parent_must_be_in_the_same_chat(zaza):
    a = zaza.post("/api/chats", json={}).json()
    b = zaza.post("/api/chats", json={}).json()
    other = send(zaza, a["id"], "ici")[0]["user_message_id"]
    r = zaza.post(f"/api/chats/{b['id']}/messages", json={"content": "x", "parent_id": other})
    assert r.status_code == 400


def test_stopped_answer_is_kept_as_partial(app, zaza):
    chat = zaza.post("/api/chats", json={}).json()
    store = app.state.store
    user_id = "m-user"
    store.add_message(chat["id"], id=user_id, parent_id=None, role="user", content="une longue question")

    async def stop_after_first_piece():
        gen = answer(app.state, chat["id"], user_id, *mia_ou(app))
        assert json.loads((await anext(gen))[6:])["type"] == "start"
        assert json.loads((await anext(gen))[6:]) == {"type": "status", "code": "waking"}  # nothing loaded yet
        assert json.loads((await anext(gen))[6:])["type"] == "delta"
        await gen.aclose()  # what happens when the page is closed or « stop » is pressed

    asyncio.run(stop_after_first_piece())
    last = store.messages_of(chat["id"])[-1]
    assert last["role"] == "assistant" and last["status"] == "partial" and last["content"] == "Réponse"


def test_backend_error_is_reported_and_saved(app, zaza):
    async def broken(messages, model, options):
        yield Piece("text", "début")
        raise RuntimeError("le modèle ne répond pas")

    app.state.backend.stream = broken
    chat = zaza.post("/api/chats", json={}).json()
    ev = send(zaza, chat["id"], "x")
    assert ev[-1] == {"type": "error", "message": "le modèle ne répond pas"}
    last = zaza.get(f"/api/chats/{chat['id']}").json()["messages"][-1]
    assert last["status"] == "error" and last["content"] == "début"


def test_second_request_waits_for_the_slot(app):
    async def run():
        async with app.state.slot.hold():
            store = app.state.store
            chat = store.create_chat("u-zaza", "t")
            store.add_message(chat["id"], id="q", parent_id=None, role="user", content="x")
            gen = answer(app.state, chat["id"], "q", *mia_ou(app))
            await anext(gen)  # start
            assert json.loads((await anext(gen))[6:]) == {"type": "status", "code": "waiting"}
            await gen.aclose()

    asyncio.run(run())


def test_delete_chat(zaza):
    chat = zaza.post("/api/chats", json={}).json()
    send(zaza, chat["id"], "x")
    assert zaza.delete(f"/api/chats/{chat['id']}").status_code == 200
    assert zaza.get(f"/api/chats/{chat['id']}").status_code == 404


# ---------------------------------------------------------------- lot 1 review (R3, R4)

def _start(app, chat_id, content="question"):
    store = app.state.store
    store.add_message(chat_id, id="q-" + content, parent_id=None, role="user", content=content)
    return answer(app.state, chat_id, "q-" + content, *mia_ou(app))


def test_answer_closed_right_after_start_is_saved_and_usable(app, zaza):
    """R4: the announced answer id exists even if the page closes before the first word."""
    chat = zaza.post("/api/chats", json={}).json()

    async def close_after_start():
        gen = _start(app, chat["id"])
        start = json.loads((await anext(gen))[6:])
        await gen.aclose()
        return start

    start = asyncio.run(close_after_start())
    msgs = {m["id"]: m for m in app.state.store.messages_of(chat["id"])}
    saved = msgs[start["assistant_message_id"]]
    assert saved["status"] == "partial" and saved["content"] == "" and saved["parent_id"] == "q-question"
    r = zaza.post(f"/api/chats/{chat['id']}/messages", json={"content": "suite", "parent_id": start["assistant_message_id"]})
    assert r.status_code == 200


def test_chat_deleted_while_the_answer_is_written(app, zaza):
    """R3: deleting the chat (another tab) during an answer: no error, nothing recreated."""
    chat = zaza.post("/api/chats", json={}).json()

    async def run():
        gen = _start(app, chat["id"])
        await anext(gen)  # start
        await anext(gen)  # first delta
        assert zaza.delete(f"/api/chats/{chat['id']}").status_code == 200
        await gen.aclose()  # finishing must not fail on the deleted chat

    asyncio.run(run())
    assert zaza.get(f"/api/chats/{chat['id']}").status_code == 404
    with app.state.store.connect() as db:
        assert db.execute("select count(*) from messages").fetchone()[0] == 0


def test_chat_deleted_while_waiting_for_the_slot(app, zaza):
    """R3: an answer waiting in line for a deleted chat stops without calling the model."""
    chat = zaza.post("/api/chats", json={}).json()
    calls = []
    real = app.state.backend.stream
    app.state.backend.stream = lambda m, model, o: calls.append(1) or real(m, model, o)

    async def run():
        gen = _start(app, chat["id"])
        async with app.state.slot.hold():
            assert json.loads((await anext(gen))[6:])["type"] == "start"
            assert json.loads((await anext(gen))[6:]) == {"type": "status", "code": "waiting"}
            app.state.store.delete_chat("u-zaza", chat["id"])
            pending = asyncio.ensure_future(anext(gen))  # waits for the slot
            await asyncio.sleep(0)
        assert json.loads((await pending)[6:]) == {"type": "error", "message": "chat deleted"}
        assert [e async for e in gen] == []

    asyncio.run(run())
    assert calls == []


def test_chat_deleted_before_the_answer_starts(app, zaza):
    chat = zaza.post("/api/chats", json={}).json()
    gen = _start(app, chat["id"])
    app.state.store.delete_chat("u-zaza", chat["id"])

    async def run():
        return [json.loads(e[6:]) async for e in gen]

    assert asyncio.run(run()) == [{"type": "error", "message": "chat deleted"}]
