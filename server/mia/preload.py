"""Best-effort intentions: one load, one replaceable next choice, never queued ahead of answers.

A started load finishes under the Slot (including cancellation cleanup). New intentions only replace
the next choice; they never cancel GPU work. Pending intentions expire instead of waking Mia much later.
"""
import asyncio
import logging
import time

from fastapi import HTTPException

from .llm import READY, load_fully

POLL = 0.1
MAX_AGE = 60.0
WINDOW = 10.0
BURST = 6
log = logging.getLogger("mia.preload")


class Preloads:
    def __init__(self, state):
        self.state = state
        self.pending = None  # (user, model, expiry), globally latest intention only
        self.task = None
        self.limits = {}

    async def ask(self, user, model):
        now = time.monotonic()
        self.limits = {k: v for k, v in self.limits.items() if now - v[0] < WINDOW}
        start, count = self.limits.get(user["id"], (now, 0))
        if count >= BURST:
            raise HTTPException(429, "preload limit", headers={"Retry-After": "10"})
        self.limits[user["id"]] = (start, count + 1)
        # An image selection also withdraws an obsolete text intention, but never loads FLUX.
        self.pending = (user, model, now + MAX_AGE) if model.kind == "text" else None
        if self.task is None and self.pending:
            self.task = asyncio.create_task(self._run())
            self.state.tasks.add(self.task)
            self.task.add_done_callback(self.state.tasks.discard)

    async def _run(self):
        from .settings import menu
        state = self.state
        acquired = False
        try:
            while self.pending:
                if self.pending[2] <= time.monotonic():
                    self.pending = None
                    break
                if not acquired:
                    acquired = await state.slot.take_if_free()
                    if not acquired:
                        await asyncio.sleep(POLL)
                        continue
                user, model, expires = self.pending
                self.pending = None
                state.preloading = model.engine
                try:
                    # Settings may have changed while an answer or a drawing held the Slot.
                    allowed = menu(state.family, state.family.for_user(user), state.store.get_settings(user["id"]))
                    if time.monotonic() < expires and model in allowed:
                        if await state.backend.state(model.engine) != READY:
                            await load_fully(state.backend, model.engine)
                except Exception:
                    log.warning("preload failed; the next message can retry", exc_info=True)
                finally:
                    state.preloading = None
                    state.slot.release()
                    acquired = False
                # Give queued answers their turn before considering the next intention.
                await asyncio.sleep(0)
        finally:
            if acquired:
                state.preloading = None
                state.slot.release()
            self.task = None

    def waiting(self, engine):
        return bool(self.pending and self.pending[1].engine == engine and self.pending[2] > time.monotonic())
