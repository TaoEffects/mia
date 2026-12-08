"""Tests for priority-tiered GPU Slot, active preemption of running background tasks, and telemetry."""
import asyncio
from types import SimpleNamespace

from mia import memory
from mia.db import Store, now
from mia.family import Model
from mia.llm import PRIORITY_AGENT, PRIORITY_BACKGROUND, PRIORITY_INTERACTIVE, Piece, Slot
from mia.telemetry import Telemetry


def test_slot_priority_orders_interactive_ahead_of_agent_and_background():
    async def run():
        slot = Slot()
        order = []
        await slot.acquire("holder", priority=PRIORITY_INTERACTIVE)

        async def worker(name, prio):
            async with slot.hold(name, priority=prio):
                order.append(name)

        t_bg = asyncio.create_task(worker("bg", PRIORITY_BACKGROUND))
        t_ag = asyncio.create_task(worker("agent", PRIORITY_AGENT))
        t_int = asyncio.create_task(worker("interactive", PRIORITY_INTERACTIVE))
        await asyncio.sleep(0.02)
        slot.release()
        await asyncio.gather(t_bg, t_ag, t_int)
        assert order == ["interactive", "agent", "bg"]

    asyncio.run(run())


def test_running_background_memory_extraction_is_preempted_immediately_by_interactive_chat(tmp_path):
    """When MemoryConsolidator is actively holding the GPU slot and streaming tokens, an arriving
    PRIORITY_INTERACTIVE request must preempt it immediately instead of waiting for it to finish."""
    store = Store(tmp_path / "preempt.db")
    with store.connect() as c:
        c.execute("insert into users (id, email, name, password_hash, role, locale, active, created_at) values ('u1', 'u1@m.fr', 'U1', 'x', 'user', 'fr', 1, ?)", (now(),))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values ('c1', 'u1', 'C1', ?, ?)", (now(), now()))

    started = asyncio.Event()

    class SlowBackend:
        async def stream(self, messages, model, options):
            started.set()
            for _ in range(20):
                await asyncio.sleep(0.2)
                yield Piece("text", "{}")

    slot = Slot()
    tel = Telemetry()
    state = SimpleNamespace(store=store, backend=SlowBackend(), slot=slot, telemetry=tel,
                            active_answers={}, active_drawings=set(), tasks=set())
    cons = memory.MemoryConsolidator(state, idle_delay=0.0)
    model = Model(id="q", name="Qwen", engine="qwen4")

    async def scenario():
        bg_task = asyncio.create_task(cons.extract_now("u1", "c1", model, [{"role": "user", "content": "Je préfère le thé."}]))
        await asyncio.wait_for(started.wait(), timeout=2.0)
        assert slot.busy and slot.stats()["priority"] == PRIORITY_BACKGROUND

        t0 = asyncio.get_running_loop().time()
        async with slot.hold("u1", priority=PRIORITY_INTERACTIVE):
            wait_s = asyncio.get_running_loop().time() - t0
            assert wait_s < 0.25  # Preempted immediately, did NOT wait 4s for slow stream!
        res = await bg_task
        assert res == 0
        assert slot.preemptions == 1
        assert tel.counters["preemptions"] == 1

    asyncio.run(scenario())


def test_admin_telemetry_endpoint_and_turn_metrics(app, tao, zaza):
    # Non-admin (zaza) is forbidden; admin (tao) receives full structured telemetry
    assert zaza.get("/api/admin/telemetry").status_code == 403
    r = tao.get("/api/admin/telemetry")
    assert r.status_code == 200
    body = r.json()
    assert "counters" in body and "slot" in body and "recent_turns" in body
