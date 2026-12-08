"""Unit & integration tests for Mia's intelligent persistent memory system."""
import asyncio
import json
from types import SimpleNamespace

from mia import memory
from mia.context import ContextBuilder
from mia.db import Store, now
from mia.family import Model
from mia.llm import Piece, Slot
from mia.tools import memoire


def _seed_users(store: Store):
    with store.connect() as c:
        for uid, email, name in (("u-lina", "lina@example.org", "Lina"), ("u-elio", "elio@example.org", "Elio")):
            c.execute(
                "insert into users (id, email, name, password_hash, role, locale, active, created_at) "
                "values (?, ?, ?, 'x', 'user', 'fr', 1, ?)",
                (uid, email, name, now()),
            )
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values ('c1', 'u-lina', 'C1', ?, ?)", (now(), now()))
        c.execute("insert into chats (id, user_id, title, created_at, updated_at) values ('c2', 'u-lina', 'C2', ?, ?)", (now(), now()))


def test_memory_isolation_and_sensitive_filter(tmp_path):
    store = Store(tmp_path / "mem.db")
    _seed_users(store)

    # Sensitive entries must be rejected
    assert memory.save_memory(store, "u-lina", "Mon mot de passe est Azerty123!") is None
    assert memory.save_memory(store, "u-lina", "IBAN FR7630006000011234567890189") is None
    assert memory.save_memory(store, "u-lina", "Clé API sk-proj-1234567890abcdef") is None

    # Valid durable memories stay strictly isolated per user
    m_z = memory.save_memory(store, "u-lina", "Préfère le thé vert au café", category="preference")
    m_t = memory.save_memory(store, "u-elio", "Développe un jeu rétro en Rust", category="project")
    assert m_z is not None and m_t is not None
    assert [m["content"] for m in memory.list_memories(store, "u-lina")] == ["Préfère le thé vert au café"]
    assert [m["content"] for m in memory.list_memories(store, "u-elio")] == ["Développe un jeu rétro en Rust"]

    # Cross-user update & delete must fail
    assert memory.update_memory(store, "u-lina", m_t["id"], "Piraté") is None
    assert memory.delete_memory(store, "u-lina", m_t["id"]) is False
    assert len(memory.list_memories(store, "u-elio")) == 1


def test_memory_supersede_dedup_and_forget(tmp_path):
    store = Store(tmp_path / "mem2.db")
    _seed_users(store)

    m1 = memory.save_memory(store, "u-lina", "Habite à Lyon", category="profile")
    # Duplicate is deduplicated in place
    m1_dup = memory.save_memory(store, "u-lina", "Habite à Lyon", category="profile")
    assert m1_dup["id"] == m1["id"]
    assert len(memory.list_memories(store, "u-lina")) == 1

    # Superseding obsolete info replaces the old memory cleanly
    m2 = memory.save_memory(store, "u-lina", "Habite désormais à Nantes", category="profile", replaces="Lyon")
    assert m2["id"] == m1["id"]
    rows = memory.list_memories(store, "u-lina")
    assert len(rows) == 1 and "Nantes" in rows[0]["content"] and "Lyon" not in rows[0]["content"]

    # Explicit forget removes matching memory
    ctx = SimpleNamespace(state=SimpleNamespace(store=store), user_id="u-lina", chat_id="c1", lang="fr")
    res = asyncio.run(memoire.oublier_souvenir(ctx, {"requete": "Nantes"}))
    assert "oublié" in res.text.lower()
    assert memory.list_memories(store, "u-lina") == []


def test_kv_cache_snapshot_stays_byte_identical_across_turns_and_updates_on_new_chat(tmp_path):
    store = Store(tmp_path / "mem3.db")
    _seed_users(store)
    memory.save_memory(store, "u-lina", "Préfère les réponses courtes sans emojis", category="preference")

    # Turn 1 of chat c1 pins the snapshot
    snap_t1 = memory.prompt_block_for_chat(store, "u-lina", "c1", "Bonjour Mia", "fr")
    assert "réponses courtes" in snap_t1

    # Even if a brand-new memory is saved mid-chat, c1 keeps the EXACT same pinned snapshot (KV-cache safe!)
    memory.save_memory(store, "u-lina", "Prépare un menu de Noël vegan", category="project")
    snap_t2 = memory.prompt_block_for_chat(store, "u-lina", "c1", "Parle-moi de Noël", "fr")
    assert snap_t2 == snap_t1

    # A NEW conversation (c2) gets a fresh snapshot containing the new memory!
    snap_c2 = memory.prompt_block_for_chat(store, "u-lina", "c2", "Idées pour mon menu de Noël", "fr")
    assert "menu de Noël vegan" in snap_c2

    # Disabling memory immediately returns empty string and clears snapshots
    memory.set_memory_enabled(store, "u-lina", False)
    assert memory.prompt_block_for_chat(store, "u-lina", "c1", "Test", "fr") == ""
    assert memory.prompt_block_for_chat(store, "u-lina", "c2", "Test", "fr") == ""


def test_consolidator_yields_when_gpu_busy_and_extracts_when_idle(tmp_path):
    store = Store(tmp_path / "mem4.db")
    _seed_users(store)

    class FakeBackend:
        calls = 0
        async def stream(self, messages, model, options):
            self.calls += 1
            payload = {"actions": [
                {"op": "add", "category": "preference", "content": "Préfère les factures en format simple"},
                {"op": "add", "category": "profile", "content": "Mot de passe secret123"},  # must be filtered out!
            ]}
            yield Piece("text", json.dumps(payload, ensure_ascii=False))

    slot = Slot()
    state = SimpleNamespace(store=store, backend=FakeBackend(), slot=slot, active_answers={}, active_drawings=set(), tasks=set())
    consolidator = memory.MemoryConsolidator(state, idle_delay=0.0)
    model = Model(id="q", name="Qwen", engine="qwen4")
    recent = [{"role": "user", "content": "Je préfère toujours les factures en format simple."}]

    # 1) When an active answer is running, consolidator MUST yield (0 LLM calls!)
    state.active_answers["a1"] = object()
    assert asyncio.run(consolidator.extract_now("u-lina", "c1", model, recent)) == 0
    assert state.backend.calls == 0

    # 2) When GPU is idle, consolidator runs and filters sensitive entries automatically
    state.active_answers.clear()
    applied = asyncio.run(consolidator.extract_now("u-lina", "c1", model, recent))
    assert applied == 1
    rows = memory.list_memories(store, "u-lina")
    assert len(rows) == 1 and "format simple" in rows[0]["content"]


def test_memory_rest_api_crud_and_isolation(app, zaza, tao):
    # Initially enabled and empty
    r0 = zaza.get("/api/memories")
    assert r0.status_code == 200 and r0.json() == {"enabled": True, "items": []}

    # Add valid memory, reject sensitive memory
    r_bad = zaza.post("/api/memories", json={"content": "Mon mot de passe est toto1234", "category": "profile"})
    assert r_bad.status_code == 400
    r_add = zaza.post("/api/memories", json={"content": "Aime les recettes végétariennes", "category": "preference"})
    assert r_add.status_code == 200
    mid = r_add.json()["id"]

    # Tao cannot see, edit or delete Zaza's memory
    assert tao.get("/api/memories").json()["items"] == []
    assert tao.patch(f"/api/memories/{mid}", json={"content": "hack"}).status_code == 404
    assert tao.delete(f"/api/memories/{mid}").status_code == 404

    # Zaza can edit, toggle off/on, and clear all
    r_edit = zaza.patch(f"/api/memories/{mid}", json={"content": "Aime les recettes vegan", "category": "preference"})
    assert r_edit.status_code == 200 and r_edit.json()["content"] == "Aime les recettes vegan"
    assert zaza.put("/api/memories/toggle", json={"enabled": False}).json() == {"enabled": False}
    assert zaza.get("/api/memories").json()["enabled"] is False
    assert zaza.put("/api/memories/toggle", json={"enabled": True}).json() == {"enabled": True}
    assert zaza.delete("/api/memories").json()["removed"] == 1
    assert zaza.get("/api/memories").json()["items"] == []



def test_snapshot_invalidation_on_delete_forget_update_and_mid_chat_search(tmp_path):
    """Deleting, forgetting, or updating a memory MUST invalidate snapshots referencing it,
    while chercher_memoire enables complementary topic-shift recall without mutating snapshots."""
    store = Store(tmp_path / "mem5.db")
    _seed_users(store)

    m1 = memory.save_memory(store, "u-lina", "Préfère le thé matcha sans sucre", category="preference")
    m2 = memory.save_memory(store, "u-lina", "Aime cuisiner des plats réunionnais", category="habit")

    # Pin snapshot in c1 (includes m1 and m2)
    snap1 = memory.prompt_block_for_chat(store, "u-lina", "c1", "Bonjour", "fr")
    assert "matcha" in snap1 and "réunionnais" in snap1

    # Deleting m1 invalidates c1's snapshot so deleted info is NEVER recalled again
    assert memory.delete_memory(store, "u-lina", m1["id"]) is True
    snap2 = memory.prompt_block_for_chat(store, "u-lina", "c1", "Bonjour", "fr")
    assert "matcha" not in snap2 and "réunionnais" in snap2

    # Updating m2 invalidates c1's snapshot so fresh value is served
    memory.update_memory(store, "u-lina", m2["id"], "Aime cuisiner des plats végétariens", "habit")
    snap3 = memory.prompt_block_for_chat(store, "u-lina", "c1", "Bonjour", "fr")
    assert "végétariens" in snap3 and "réunionnais" not in snap3

    # Adding a new topic memory mid-chat does NOT invalidate c1's snapshot (KV-cache preserved),
    # and chercher_memoire retrieves it cleanly on demand!
    memory.save_memory(store, "u-lina", "Projet de potager en permaculture", category="project")
    snap4 = memory.prompt_block_for_chat(store, "u-lina", "c1", "Parle-moi du potager", "fr")
    assert snap4 == snap3  # KV-cache prefix 100% preserved!
    ctx = SimpleNamespace(state=SimpleNamespace(store=store), user_id="u-lina", chat_id="c1", lang="fr")
    found = asyncio.run(memoire.chercher_memoire(ctx, {"requete": "potager permaculture"}))
    assert "permaculture" in found.text


def test_consolidator_preempts_and_skips_mails_invoices_and_documents(tmp_path):
    """Deferred extraction must be preemptable immediately and never auto-save mail/invoice/doc data."""
    store = Store(tmp_path / "mem6.db")
    _seed_users(store)

    # Auto-extraction rejects invoice numbers, Chorus Pro, and client emails
    assert memory.save_memory(store, "u-lina", "Facture F2026-010 pour client@mairie.fr", source="auto") is None
    assert memory.save_memory(store, "u-lina", "Bon de commande E2987168 Chorus Pro", source="auto") is None

    state = SimpleNamespace(store=store, backend=None, slot=Slot(), active_answers={}, active_drawings=set(), tasks=set())
    cons = memory.MemoryConsolidator(state, idle_delay=10.0)
    model = Model(id="q", name="Qwen", engine="qwen4")

    # 1) Chat with a PDF document attached -> schedule() skips extraction
    branch_doc = [
        {"role": "user", "content": "Je préfère toujours ce format de facture", "files": [{"id": "f1", "kind": "document"}]},
        {"role": "assistant", "content": "ok"},
    ]
    cons.schedule("u-lina", "c1", model, branch_doc, "fr")
    assert "c1" not in cons._pending

    # 2) Chat with mail_reads -> schedule() skips extraction
    with store.connect() as c:
        c.execute("insert or ignore into mail_reads values ('c2')")
    branch_mail = [
        {"role": "user", "content": "Je préfère toujours recevoir mes mails le matin"},
        {"role": "assistant", "content": "ok"},
    ]
    cons.schedule("u-lina", "c2", model, branch_mail, "fr")
    assert "c2" not in cons._pending

    # 3) Normal chat schedules deferred task, and preempt() cancels it immediately!
    async def check_preempt():
        branch_ok = [{"role": "user", "content": "Je préfère toujours les réponses très courtes et claires."}]
        cons.schedule("u-lina", "c1", model, branch_ok, "fr")
        assert "c1" in cons._pending
        task = cons._pending["c1"]
        cons.preempt()
        assert cons._pending == {}
        await asyncio.sleep(0)
        assert task.cancelled()

    asyncio.run(check_preempt())
