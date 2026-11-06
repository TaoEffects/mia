"""Model backends and the single slot.

The PS5 holds one model at a time and the GPU is shared with image generation: one thing at a time uses it,
an answer or a model being loaded (`Slot`). The others wait in line and are told so. Loading always happens
while holding the slot: an answer never starts during a load, and two loads never overlap.
Backends: FakeBackend (simulated, for tests and the Mac) and router.RouterBackend (the PS5).
"""
import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import NamedTuple, Protocol

from .family import Model

READY, LOADING, ASLEEP = "ready", "loading", "asleep"
WAITING = "waiting"  # a load was asked but the GPU is busy with another service's answer (Open WebUI)


class Piece(NamedTuple):
    kind: str  # text (the answer), thinking (the model's reasoning, not shown) or tool (JSON list of tool calls)
    text: str


class Backend(Protocol):
    async def state(self, engine: str) -> str: ...  # ready, loading, waiting or asleep
    async def load(self, engine: str) -> None: ...  # returns once loaded; the caller holds the slot
    def stream(self, messages: list[dict], model: Model, options: dict) -> AsyncIterator[Piece]: ...


class FakeBackend:
    """Behaves like the PS5 router (one model loaded at a time, loading takes a while) and answers
    « Réponse simulée (<model>, <options>) : <last message> » word by word."""

    def __init__(self, delay: float = 0.02, load_delay: float = 0.0):
        self.delay, self.load_delay = delay, load_delay
        self.loaded: str | None = None
        self.loading: str | None = None
        self.waiting: str | None = None
        self.busy_elsewhere = 0.0  # for tests: seconds another service keeps the GPU (« model limit reached »)
        self.loads = 0  # for tests: how many loads were started

    async def state(self, engine: str) -> str:
        if self.waiting == engine:
            return WAITING
        if self.loading == engine:
            return LOADING
        return READY if self.loaded == engine else ASLEEP

    async def load(self, engine: str) -> None:
        if self.loaded == engine:
            return
        assert self.loading is None and self.waiting is None, "two loads at once: the caller must hold the slot"
        self.loads += 1
        try:
            if self.busy_elsewhere:
                self.waiting = engine
                await asyncio.sleep(self.busy_elsewhere)
                self.waiting, self.busy_elsewhere = None, 0.0
            self.loading, self.loaded = engine, None  # the previous model leaves memory first
            await asyncio.sleep(self.load_delay)
            self.loaded = engine
        finally:
            self.loading = self.waiting = None

    async def stream(self, messages: list[dict], model: Model, options: dict) -> AsyncIterator[Piece]:
        """With a search tool: calls it once when asked to (tool_choice « required ») or when the last message
        contains « cherche », then answers with the number of results it got."""
        if options.get("réflexion"):
            yield Piece("thinking", "je réfléchis…")
        searched = [m for m in messages if m["role"] == "tool"]
        question = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        if isinstance(question, list):  # text + photos
            photos = sum(p["type"] == "image_url" for p in question)
            question = next(p["text"] for p in question if p["type"] == "text") + f" [{photos} photo(s)]"
        if options.get("tools") and not searched and (
                options.get("tool_choice") == "required" or "cherche" in question.lower()):
            call = {"id": "appel-1", "name": "chercher_sur_internet", "arguments": json.dumps({"requete": question})}
            yield Piece("tool", json.dumps([call]))
            return
        tags = ", ".join([model.name] + [k for k in ("internet", "réflexion") if options.get(k)])
        found = f" [{len(searched)} recherche(s)]" if searched else ""
        words = f"Réponse simulée ({tags}){found} : {question}".split(" ")
        for i, word in enumerate(words):
            await asyncio.sleep(self.delay)
            yield Piece("text", word if i == 0 else " " + word)


def make_backend(settings) -> Backend:
    if settings.llm == "fake":
        return FakeBackend(settings.fake_delay, settings.fake_load_delay)
    if settings.llm == "router":
        from .router import RouterBackend
        key = Path(settings.llm_key_file).read_text().strip()
        return RouterBackend(settings.router_url, settings.queue_url, key)
    raise ValueError(f"unknown MIA_LLM backend: {settings.llm}")


class Slot:
    """One GPU job, queued by person in round-robin order. Cancellation removes its own waiter."""
    def __init__(self):
        self._busy = False
        self._waiters = []
        self._owner = None
        self._last = None

    @property
    def busy(self):
        return self._busy

    @asynccontextmanager
    async def hold(self, owner=None):
        await self.acquire(owner)
        try:
            yield
        finally:
            self.release()

    async def acquire(self, owner=None):
        if not self._busy:
            self._busy, self._owner = True, owner
            return
        future = asyncio.get_running_loop().create_future()
        entry = (owner, future)
        self._waiters.append(entry)
        try:
            await future
        except BaseException:
            if entry in self._waiters:
                self._waiters.remove(entry)
            elif future.done() and not future.cancelled():
                self.release()  # cancelled just after ownership was transferred
            raise

    async def take_if_free(self):
        if self._busy:
            return False
        await self.acquire()
        return True

    def release(self):
        self._last = self._owner
        self._waiters = [entry for entry in self._waiters if not entry[1].cancelled()]
        if self._waiters:
            # Move this person's queued work behind every other person already waiting.
            same = [entry for entry in self._waiters if entry[0] == self._last]
            others = [entry for entry in self._waiters if entry[0] != self._last]
            self._waiters = others + same
            owner, future = self._waiters.pop(0)
            self._owner = owner
            future.set_result(None)
        else:
            self._busy, self._owner = False, None


async def wait_out(task: asyncio.Task) -> None:
    """Waits until `task` has really ended, whatever stops the caller meanwhile (each further cancellation is
    absorbed while waiting; the caller is already being stopped and goes on stopping afterwards). anyio's shielded
    scope does not hold against a second plain task.cancel() (found by the test of lot 6b)."""
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError:
            continue


async def load_fully(backend, engine: str) -> None:
    """backend.load(engine), for a caller that holds the GPU slot: if it is stopped meanwhile (cancelled, even
    several times), the load is cancelled AND waited for until it has really ended before the stop goes on, so
    the slot is never let go while a load still runs (the same rule as chat._wake)."""
    loading = asyncio.create_task(backend.load(engine))
    try:
        await asyncio.shield(loading)
    finally:
        if not loading.done():
            loading.cancel()
            await wait_out(loading)

async def drain_stream(iterator):
    """Keep consuming a remote generation after its reader stops, until the remote stream really ends.

    The caller still owns the GPU slot while this generator closes. Dropping the browser response or
    expiring its deadline must not hand the GPU to the next person while inference is still running.
    """
    queue = asyncio.Queue()
    async def read():
        try:
            async for piece in iterator:
                queue.put_nowait(piece)
        finally:
            queue.put_nowait(None)
    reading = asyncio.create_task(read())
    try:
        while (piece := await queue.get()) is not None:
            yield piece
        reading.result()
    finally:
        await wait_out(reading)
        if not reading.cancelled():
            reading.exception()
