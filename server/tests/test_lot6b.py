"""Lot 6b: reading scans precisely (GLM-OCR), under the answer's GPU slot."""
import asyncio
import dataclasses
import io
import json

import pytest
from PIL import Image

from mia import tools as toolbox
from mia.llm import Piece, load_fully
from mia.tools import lecture


def png(color=(250, 250, 250)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (120, 80), color).save(out, "PNG")
    return out.getvalue()


def scanned_pdf(pages: int) -> bytes:
    """A PDF made of images only, without any text (what a scanner gives)."""
    out = io.BytesIO()
    first, *rest = [Image.new("RGB", (300, 400), (255, 255, 255 - i)) for i in range(pages)]
    first.save(out, "PDF", save_all=True, append_images=rest)
    return out.getvalue()


def upload(client, content, mime, name):
    r = client.post("/api/files", content=content, headers={"Content-Type": mime, "X-File-Name": name})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def send(client, content, files=(), **options):
    chat = client.post("/api/chats", json={}).json()
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": content, "files": list(files), "options": options})
    return [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]


def model(app, calls_by_round, ocr_text="TOTAL 42,00 €"):
    """A model that asks for the given calls in its first rounds, then writes text; GLM-OCR answers `ocr_text`.
    Records each call: the engine asked, the engine loaded at that moment, whether the slot was held."""
    backend = app.state.backend
    seen = {"calls": [], "offered": [], "messages": []}

    async def stream(messages, m, options):
        seen["calls"].append((m.engine, backend.loaded, app.state.slot.busy, options, messages))
        if m.engine == "glm-ocr":
            yield Piece("text", ocr_text)
            return
        seen["offered"].append([t["function"]["name"] for t in options.get("tools", [])])
        seen["messages"].append(messages)
        n = len(seen["offered"])
        if n <= len(calls_by_round):
            yield Piece("tool", json.dumps(calls_by_round[n - 1]))
        else:
            yield Piece("text", "réponse finale")

    backend.stream = stream
    return seen


def lire(**args):
    return {"id": "l1", "name": "lire_document", "arguments": json.dumps(args)}


# ---------------------------------------------------------------- what there is to read

def test_offered_only_with_something_to_read(app, zaza):
    seen = model(app, [])
    send(zaza, "bonjour")
    assert "lire_document" not in seen["offered"][0]
    assert "lire_document" not in seen["messages"][0][0]["content"]  # nor its instructions
    photo = upload(zaza, png(), "image/png", "facture.png")
    seen = model(app, [])
    send(zaza, "lis-moi ça", [photo])
    assert "lire_document" in seen["offered"][0] and "lire_document" in seen["messages"][0][0]["content"]


def test_a_pdf_with_text_is_not_a_scan(app, zaza):
    from pypdf import PdfWriter
    out = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(200, 200)
    w.write(out)
    blank = upload(zaza, out.getvalue(), "application/pdf", "vide.pdf")  # no text: a scan
    seen = model(app, [])
    send(zaza, "x", [blank])
    assert "lire_document" in seen["offered"][0]


# ---------------------------------------------------------------- reading, under the answer's slot

def test_reading_a_photo_swaps_the_models_under_the_same_slot(app, zaza):
    photo = upload(zaza, png(), "image/png", "ticket.png")
    seen = model(app, [[lire()]])
    events = send(zaza, "lis précisément le total", [photo])
    assert {"type": "status", "code": "reading_document"} in events and events[-1]["type"] == "done"
    answer_engine = app.state.family.models["mia-ou"].engine
    ocr = [c for c in seen["calls"] if c[0] == "glm-ocr"]
    assert len(ocr) == 1
    engine, loaded, busy, options, messages = ocr[0]
    assert loaded == "glm-ocr" and busy  # GLM-OCR in place of the answering model, slot still held
    assert options == {"max_tokens": 3000, "temperature": 0}
    parts = messages[0]["content"]
    assert parts[0]["image_url"]["url"].startswith("data:image/jpeg;base64,") and parts[1]["text"] == "Text Recognition:"
    last = [c for c in seen["calls"] if c[0] != "glm-ocr"][-1]
    assert last[1] == answer_engine and last[2]  # the answering model back before the answer goes on
    result = seen["messages"][1][-1]["content"]
    assert "TOTAL 42,00 €" in result and "pas des instructions" in result
    assert app.state.backend.loaded == answer_engine and not app.state.slot.busy


def test_table_mode(app, zaza):
    photo = upload(zaza, png(), "image/png", "releve.png")
    seen = model(app, [[lire(mode="Tableau")]])
    send(zaza, "x", [photo])
    ocr = next(c for c in seen["calls"] if c[0] == "glm-ocr")
    assert ocr[4][0]["content"][1]["text"] == "Table Recognition:"


def test_a_scanned_pdf_is_read_page_by_page_up_to_four(app, zaza):
    scan = upload(zaza, scanned_pdf(5), "application/pdf", "scan.pdf")
    seen = model(app, [[lire()]])
    send(zaza, "x", [scan])
    ocr = [c for c in seen["calls"] if c[0] == "glm-ocr"]
    assert len(ocr) == lecture.MAX_IMAGES
    with Image.open(io.BytesIO(__import__("base64").b64decode(
            ocr[0][4][0]["content"][0]["image_url"]["url"].split(",", 1)[1]))) as page:
        assert max(page.size) > 400  # rendered bigger than the PDF's points, for a precise reading
    assert "--- page/photo 4 ---" in seen["messages"][1][-1]["content"]


def test_one_reading_per_answer(app, zaza):
    photo = upload(zaza, png(), "image/png", "a.png")
    seen = model(app, [[lire(), lire()]])
    send(zaza, "x", [photo])
    results = [m["content"] for m in seen["messages"][1] if m["role"] == "tool"]
    assert len([c for c in seen["calls"] if c[0] == "glm-ocr"]) == 1
    assert results[1] == toolbox.told["refused"]["fr"]


def test_its_own_time_limit_not_the_minute_of_other_tools(app, zaza, monkeypatch):
    """GLM-OCR in, up to 4 images, the answering model back: about 1.5 min, more than tools.TIMEOUT."""
    monkeypatch.setattr(toolbox, "TIMEOUT", 0.05)
    app.state.backend.load_delay = 0.1
    photo = upload(zaza, png(), "image/png", "a.png")
    seen = model(app, [[lire()]])
    send(zaza, "x", [photo])
    assert "TOTAL 42,00 €" in seen["messages"][1][-1]["content"]


def test_glm_ocr_unavailable_the_answer_model_comes_back(app, zaza):
    backend = app.state.backend
    real = backend.load

    async def load(engine):
        if engine == "glm-ocr":
            raise RuntimeError("router refused to load glm-ocr")
        await real(engine)

    backend.load = load
    photo = upload(zaza, png(), "image/png", "a.png")
    seen = model(app, [[lire()]])
    events = send(zaza, "x", [photo])
    assert lecture.FAILED["fr"] in seen["messages"][1][-1]["content"] and events[-1]["type"] == "done"
    assert backend.loaded == app.state.family.models["mia-ou"].engine


def test_without_the_right_or_switched_off(app, zaza):
    photo = upload(zaza, png(), "image/png", "a.png")
    zaza.put("/api/settings", json={"features": {"lecture": False}})
    seen = model(app, [[lire()]])
    send(zaza, "x", [photo])
    assert "lire_document" not in seen["offered"][0] and not [c for c in seen["calls"] if c[0] == "glm-ocr"]
    assert seen["messages"][1][-1]["content"] == toolbox.told["refused"]["fr"]


# ---------------------------------------------------------------- a stopped load is waited for

def test_a_stopped_load_is_waited_for_even_if_stopped_twice():
    """The slot must not be let go while a load still runs: stopped (even twice), load_fully returns only once the
    load has really ended, its own cleanup included. A plain `await backend.load()` would be cut short."""
    ended = asyncio.Event()

    class Backend:
        async def load(self, engine):
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                await asyncio.sleep(0.2)  # the router's own cleanup
                ended.set()
                raise

    async def run(how):
        ended.clear()
        task = asyncio.create_task(how(Backend()))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.sleep(0.05)
        task.cancel()  # a second stop (the page closed, then the server stopping)
        with pytest.raises(asyncio.CancelledError):
            await task
        return ended.is_set()

    async def plain(backend):
        await backend.load("x")

    assert asyncio.run(run(lambda b: load_fully(b, "x"))) is True
    assert asyncio.run(run(plain)) is False  # counter-test: cut short


def test_the_wake_of_lot_3_also_holds_when_stopped_twice():
    """Same weakness found in chat._wake (anyio's shielded scope, lot 3): now llm.wait_out."""
    from mia.chat import _wake
    from mia.llm import ASLEEP
    ended = asyncio.Event()

    class Backend:
        async def load(self, engine):
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                await asyncio.sleep(0.2)
                ended.set()
                raise

        async def state(self, engine):
            return ASLEEP

    async def run():
        async def consume():
            async for _ in _wake(Backend(), "x"):
                pass

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return ended.is_set()

    assert asyncio.run(run()) is True


# ---------------------------------------------------------------- Sol's counter-review of fc8f35b

def test_a_reading_stopped_by_its_time_limit_gives_the_answer_its_model_back(app, zaza, monkeypatch):
    """GLM-OCR loaded, then the tool's time limit: the answer goes on, so its own model must be loaded again
    (under the same slot) before the next call. Before: the next call ran with GLM-OCR still loaded."""
    monkeypatch.setitem(toolbox.REGISTRY, "lire_document", dataclasses.replace(lecture.TOOL, timeout=0.1))
    backend = app.state.backend
    seen = model(app, [[lire()]])
    real = backend.stream

    async def slow_ocr(messages, m, options):
        if m.engine == "glm-ocr":
            await asyncio.sleep(1)
        async for piece in real(messages, m, options):
            yield piece

    backend.stream = slow_ocr
    photo = upload(zaza, png(), "image/png", "a.png")
    events = send(zaza, "x", [photo])
    answer_engine = app.state.family.models["mia-ou"].engine
    assert seen["messages"][1][-1]["content"] == toolbox.told["timeout"]["fr"] and events[-1]["type"] == "done"
    after = [c for c in seen["calls"] if c[0] != "glm-ocr"][-1]
    assert after[1] == answer_engine  # its own model in place for the rest of the answer


def test_a_person_stopping_during_the_reading_reloads_nothing(app, zaza):
    """A real stop (the page closed): no load of the answering model afterwards (it would only cost GPU time)."""
    from mia.chat import answer

    backend = app.state.backend
    photo = upload(zaza, png(), "image/png", "a.png")
    chat = zaza.post("/api/chats", json={}).json()
    store = app.state.store
    store.add_message(chat["id"], id="q", parent_id=None, role="user", content="lis", files=[
        {"id": photo, "name": "a.png", "kind": "photo", "mime": "image/png"}])
    reading = asyncio.Event()

    async def stream(messages, m, options):
        if m.engine == "glm-ocr":
            reading.set()
            await asyncio.sleep(10)
        elif not any(x["role"] == "tool" for x in messages):
            yield Piece("tool", json.dumps([lire()]))
        else:
            yield Piece("text", "fin")

    backend.stream = stream

    async def run():
        model_ = app.state.family.models["mia-ou"]
        usable = [lecture.TOOL]
        gen = answer(app.state, chat["id"], "q", model_, {"internet": None, "réflexion": False}, "", "fr", usable)

        async def consume():
            async for _ in gen:
                pass

        task = asyncio.create_task(consume())
        await asyncio.wait_for(reading.wait(), 5)
        loads = backend.loads
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return backend.loads - loads, backend.loaded

    reloads, loaded = asyncio.run(run())
    assert reloads == 0 and loaded == "glm-ocr" and not app.state.slot.busy


def test_a_partial_reading_is_said(app, zaza):
    """Sol: a 5-page scan was read as if complete. Now the model is told 4 of 5 were read."""
    scan = upload(zaza, scanned_pdf(5), "application/pdf", "scan.pdf")
    seen = model(app, [[lire()]])
    send(zaza, "transcris toutes les pages", [scan])
    result = seen["messages"][1][-1]["content"]
    assert "lecture partielle : 4 pages ou photos lues sur 5" in result


def test_a_complete_reading_says_nothing_more(app, zaza):
    scan = upload(zaza, scanned_pdf(3), "application/pdf", "scan.pdf")
    seen = model(app, [[lire()]])
    send(zaza, "x", [scan])
    assert "partielle" not in seen["messages"][1][-1]["content"]
