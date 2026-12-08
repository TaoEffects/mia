"""Comprehensive tests for centralized permissions, persistent approvals, non-terminating confirmations,
visible Chrome mode / manual takeover, and strict Mia.bridge routing (no silent PS5 fallback)."""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from mia import permissions as perm
from mia.llm import FakeBackend, Piece


# ---------------------------------------------------------------- 1. Centralized Policy Engine


def test_permissions_matrix_all_levels_and_scopes():
    # Browser: read_only allows browsing & pure links, denies form fill/submit/payment
    assert perm.evaluate("read_only", "browser", "open").decision == "allow"
    assert perm.evaluate("read_only", "browser", "scroll").decision == "allow"
    assert perm.evaluate("read_only", "browser", "click", element_info={"tag": "a", "label": "Voir l'annonce"}).decision == "allow"
    assert perm.evaluate("read_only", "browser", "fill", element_info={"tag": "input", "type": "text", "label": "Nom"}).decision == "deny"
    assert perm.evaluate("read_only", "browser", "click", element_info={"tag": "button", "type": "submit", "label": "Envoyer"}).decision == "deny"

    # Browser: ask allows normal fill, confirms password & submit & upload & payment
    assert perm.evaluate("ask", "browser", "fill", element_info={"tag": "input", "type": "text", "label": "Nom"}).decision == "allow"
    pwd_ask = perm.evaluate("ask", "browser", "fill", element_info={"tag": "input", "type": "password", "label": "パスワード"})
    assert pwd_ask.decision == "confirm" and pwd_ask.hard_confirm is False
    sub_ask = perm.evaluate("ask", "browser", "click", element_info={"tag": "button", "type": "submit", "label": "Soumettre"})
    assert sub_ask.decision == "confirm" and sub_ask.hard_confirm is False
    pay_ask = perm.evaluate("ask", "browser", "click", element_info={"tag": "button", "label": "Payer 149 €"})
    assert pay_ask.decision == "confirm" and pay_ask.hard_confirm is True

    # Browser: full_auto allows password fill without repetitive prompts, BUT KEEPS hard guardrails for payment / security / account deletion!
    assert perm.evaluate("full_auto", "browser", "fill", element_info={"tag": "input", "type": "password", "label": "パスワード"}).decision == "allow"
    pay_auto = perm.evaluate("full_auto", "browser", "click", element_info={"tag": "button", "label": "Payer maintenant"})
    assert pay_auto.decision == "confirm" and pay_auto.hard_confirm is True
    jp_pay = perm.evaluate("full_auto", "browser", "click", element_info={"tag": "button", "label": "決済を確定"})
    assert jp_pay.decision == "confirm" and jp_pay.hard_confirm is True
    del_acc = perm.evaluate("full_auto", "browser", "click", element_info={"tag": "button", "label": "Supprimer le compte"})
    assert del_acc.decision == "confirm" and del_acc.hard_confirm is True

    # Bridge: read_only denies writes/commands; ask confirms commands; full_auto allows commands unless explicitly denied by device perms
    perms_default = {"allow_write": "auto", "allow_exec": "ask", "allow_delete": "ask"}
    perms_win = {"allow_write": "auto", "allow_exec": "deny", "allow_delete": "deny"}
    assert perm.evaluate("read_only", "bridge", "read_file", bridge_perms=perms_default).decision == "allow"
    assert perm.evaluate("read_only", "bridge", "write_file", bridge_perms=perms_default).decision == "deny"
    assert perm.evaluate("ask", "bridge", "run_command", bridge_perms=perms_default).decision == "confirm"
    assert perm.evaluate("full_auto", "bridge", "run_command", bridge_perms=perms_default).decision == "allow"
    assert perm.evaluate("full_auto", "bridge", "run_command", bridge_perms=perms_win).decision == "deny"
    assert perm.evaluate("full_auto", "bridge", "delete_file", bridge_perms=perms_win).decision == "deny"

    # Future MCP & subagent scopes
    assert perm.evaluate("read_only", "mcp", "list_issues").decision == "allow"
    assert perm.evaluate("read_only", "mcp", "create_issue").decision == "deny"
    assert perm.evaluate("ask", "mcp", "create_issue").decision == "confirm"
    assert perm.evaluate("full_auto", "mcp", "create_issue").decision == "allow"
    assert perm.evaluate("full_auto", "mcp", "delete_repo", irreversible=True).decision == "confirm"
    assert perm.evaluate("read_only", "subagent", "inspect_code").decision == "allow"
    assert perm.evaluate("ask", "subagent", "run_refactor").decision == "confirm"


# ---------------------------------------------------------------- 2. Per-Account Persistence & Mid-Conversation Switch


def test_permission_level_persisted_per_account_and_modifiable(app, aina, tao):
    # Default is 'ask' for both accounts
    assert aina.get("/api/settings").json()["permission_level"] == "ask"
    assert tao.get("/api/settings").json()["permission_level"] == "ask"

    # Aina switches to full_auto via /api/permissions; Tao stays on ask
    r = aina.put("/api/permissions", json={"permission_level": "full_auto"})
    assert r.status_code == 200 and r.json()["permission_level"] == "full_auto"
    assert aina.get("/api/settings").json()["permission_level"] == "full_auto"
    assert tao.get("/api/settings").json()["permission_level"] == "ask"

    # Switch to read_only via /api/settings
    r2 = aina.put("/api/settings", json={"permission_level": "read_only"})
    assert r2.status_code == 200 and r2.json()["permission_level"] == "read_only"

    # Invalid level rejected
    assert aina.put("/api/settings", json={"permission_level": "god_mode"}).status_code == 400


# ---------------------------------------------------------------- 3. Non-Terminating Confirmation Lifecycle + Resume / Deny Adaptation


class _MockFormBrowserBackend(FakeBackend):
    """Simulates Qwen4 filling a form: password triggers confirmation in 'ask', agent continues
    independent fields (name) first, pauses in awaiting_approval, then resumes after approval."""

    def __init__(self):
        super().__init__([])
        self.turn = 0
        self.seen_messages: list[list[dict]] = []

    async def stream(self, messages, model, options):
        self.turn += 1
        self.seen_messages.append(list(messages))
        if self.turn == 1:
            # Open form page
            calls = [{"name": "naviguer_web", "arguments": json.dumps({"action": "open", "url": "https://example.org/register"})}]
            yield Piece("tool", json.dumps(calls))
        elif self.turn == 2:
            # Attempt password fill (triggers confirmation) AND independent name fill
            calls = [
                {"name": "naviguer_web", "arguments": json.dumps({"action": "fill", "element": "e1", "texte": "TestPass123!"})},
                {"name": "naviguer_web", "arguments": json.dumps({"action": "fill", "element": "e2", "texte": "Taro Yamada"})},
            ]
            yield Piece("tool", json.dumps(calls))
        elif self.turn == 3:
            # No more independent actions; model summarizes progress while approval is pending -> job MUST enter awaiting_approval, NOT done!
            yield Piece("text", "J'ai rempli le nom (Taro Yamada). J'attends ta validation pour le mot de passe.")
        else:
            # Resumed after user approval (or refusal)!
            last_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
            if "AUTORISÉE" in str(last_user):
                yield Piece("text", "Mot de passe saisi après approbation ; tous les champs sont prêts sans soumission.")
            else:
                yield Piece("text", "Compris, mot de passe ignoré suite à ton refus ; les autres champs restent remplis.")
        yield Piece("metrics", json.dumps({"usage": {"prompt_tokens": 120, "completion_tokens": 30}}))


def test_confirmation_continues_independent_fields_pauses_and_auto_resumes(app, aina, monkeypatch):
    import httpx
    from mia import web

    async def allow_all(url):
        return url.startswith("https://example.org")

    monkeypatch.setattr(web, "allowed", allow_all)
    aina.put("/api/settings", json={"agent_enabled": True, "permission_level": "ask"})
    cookies = dict(aina.cookies)

    form_snap = {
        "url": "https://example.org/register",
        "title": "Inscription",
        "http_status": 200,
        "elements": [
            {"ref": "e1", "role": "input", "tag": "input", "type": "password", "label": "Mot de passe", "value": ""},
            {"ref": "e2", "role": "input", "tag": "input", "type": "text", "label": "Nom complet", "value": ""},
        ],
        "text": "Formulaire test",
        "tabs": [{"index": 0, "url": "https://example.org/register", "title": "Inscription", "active": True}],
        "downloads": [],
    }
    executed_actions = []

    async def fake_send_ps5(st, payload):
        executed_actions.append(dict(payload))
        snap = dict(form_snap)
        if payload.get("action") == "fill" and payload.get("element") == "e2":
            snap["text"] = "Nom rempli: Taro Yamada"
        elif payload.get("action") == "fill" and payload.get("element") == "e1":
            snap["text"] = "Mot de passe rempli + Nom rempli"
        return {"ok": True, "snapshot": snap}

    monkeypatch.setattr(app.state.browser, "_send_ps5", fake_send_ps5)
    app.state.backend = _MockFormBrowserBackend()

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", cookies=cookies, headers={"X-Mia": "1"}) as ac:
            proj = (await ac.post("/api/agent/projects", json={"name": "Form test"})).json()
            await ac.post(f"/api/agent/projects/{proj['id']}/jobs", json={"prompt": "Remplis le formulaire sans soumettre"})

            # Wait until job enters awaiting_approval (MUST NOT be 'done'!)
            cur = None
            for _ in range(100):
                p = (await ac.get(f"/api/agent/projects/{proj['id']}")).json()
                cur = p["jobs"][-1]
                if cur["state"] == "awaiting_approval":
                    break
                await asyncio.sleep(0.03)
            assert cur is not None and cur["state"] == "awaiting_approval"
            # Independent field e2 WAS already filled while e1 waited for confirmation!
            assert any(a.get("action") == "fill" and a.get("element") == "e2" for a in executed_actions)
            assert not any(a.get("action") == "fill" and a.get("element") == "e1" for a in executed_actions)

            # Approval persists in SQLite & is visible across refresh/device switch
            p_refreshed = (await ac.get(f"/api/agent/projects/{proj['id']}")).json()
            assert len(p_refreshed["pending_approvals"]) == 1
            aid = p_refreshed["pending_approvals"][0]["id"]
            assert p_refreshed["pending_approvals"][0]["scope"] == "browser"

            # Approve via centralized endpoint -> executes e1 & resumes the job automatically to 'done'!
            ap = await ac.post(f"/api/permissions/approvals/{aid}/approve")
            assert ap.status_code == 200 and ap.json()["ok"] is True

            for _ in range(100):
                p = (await ac.get(f"/api/agent/projects/{proj['id']}")).json()
                cur = p["jobs"][-1]
                if cur["state"] == "done":
                    break
                await asyncio.sleep(0.03)
            return cur

    cur = asyncio.run(scenario())
    assert cur["state"] == "done"
    assert any(a.get("action") == "fill" and a.get("element") == "e1" for a in executed_actions)
    assert "approuvé" in cur["answer"].lower() or "approbation" in cur["answer"].lower()


def test_confirmation_denial_adapts_strategy_without_crashing(app, aina, monkeypatch):
    import httpx
    from mia import web

    async def allow_all(url):
        return url.startswith("https://example.org")

    monkeypatch.setattr(web, "allowed", allow_all)
    aina.put("/api/settings", json={"agent_enabled": True, "permission_level": "ask"})
    cookies = dict(aina.cookies)

    form_snap = {
        "url": "https://example.org/register",
        "title": "Inscription",
        "http_status": 200,
        "elements": [
            {"ref": "e1", "role": "input", "tag": "input", "type": "password", "label": "Mot de passe", "value": ""},
            {"ref": "e2", "role": "input", "tag": "input", "type": "text", "label": "Nom complet", "value": ""},
        ],
        "text": "Formulaire test",
        "tabs": [{"index": 0, "url": "https://example.org/register", "title": "Inscription", "active": True}],
        "downloads": [],
    }
    executed_actions = []

    async def fake_send_ps5(st, payload):
        executed_actions.append(dict(payload))
        return {"ok": True, "snapshot": dict(form_snap)}

    monkeypatch.setattr(app.state.browser, "_send_ps5", fake_send_ps5)
    app.state.backend = _MockFormBrowserBackend()

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", cookies=cookies, headers={"X-Mia": "1"}) as ac:
            proj = (await ac.post("/api/agent/projects", json={"name": "Form deny test"})).json()
            await ac.post(f"/api/agent/projects/{proj['id']}/jobs", json={"prompt": "Remplis le formulaire sans soumettre"})

            aid = None
            for _ in range(100):
                p = (await ac.get(f"/api/agent/projects/{proj['id']}")).json()
                if p["jobs"][-1]["state"] == "awaiting_approval" and p["pending_approvals"]:
                    aid = p["pending_approvals"][0]["id"]
                    break
                await asyncio.sleep(0.03)
            assert aid is not None
            dn = await ac.post(f"/api/permissions/approvals/{aid}/deny")
            assert dn.status_code == 200 and dn.json()["status"] == "denied"

            cur = None
            for _ in range(100):
                p = (await ac.get(f"/api/agent/projects/{proj['id']}")).json()
                cur = p["jobs"][-1]
                if cur["state"] == "done":
                    break
                await asyncio.sleep(0.03)
            return cur

    cur = asyncio.run(scenario())
    assert cur is not None and cur["state"] == "done"
    assert not any(a.get("action") == "fill" and a.get("element") == "e1" for a in executed_actions)
    assert "refus" in cur["answer"].lower()


# ---------------------------------------------------------------- 4. Visible Chrome Mode, Manual Takeover & Strict Bridge Routing


def test_visible_browser_mode_and_manual_takeover_and_no_silent_ps5_fallback(app, aina, monkeypatch):
    aina.put("/api/settings", json={"agent_enabled": True, "permission_level": "full_auto"})

    # Visible browser mode toggle persisted in settings & browser status
    st0 = aina.get("/api/browser/status").json()
    assert st0["browser_visible"] is False and st0["manual_control"] is False
    st1 = aina.put("/api/browser/mode", json={"visible": True}).json()
    assert st1["browser_visible"] is True
    assert aina.get("/api/settings").json()["browser_visible"] is True

    # Manual takeover activates and hands back cleanly
    st2 = aina.post("/api/browser/takeover", json={"active": True}).json()
    assert st2["manual_control"] is True
    st3 = aina.post("/api/browser/takeover", json={"active": False}).json()
    assert st3["manual_control"] is False

    # Strict bridge routing: when workspace_mode == 'bridge' and bridge is offline,
    # run_checks / write_file / run_terminal MUST NOT silently fall back to PS5!
    proj = aina.post("/api/agent/projects", json={"name": "Mac Only", "workspace_mode": "bridge", "tools_mode": "bridge"}).json()
    from mia.agent_tools import execute
    uid = aina.get("/api/me").json()["id"]

    res_w = asyncio.run(execute(app.state.agent_store, proj["id"], "write_file", {"path": "index.html", "content": "<h1>hi</h1>"}, state=app.state, owner=uid))
    assert "error" in res_w
    assert app.state.agent_store.files(proj["id"]) == []  # NOTHING written to PS5!

    res_c = asyncio.run(execute(app.state.agent_store, proj["id"], "run_checks", {"steps": []}, state=app.state, owner=uid))
    assert res_c.get("available") is False and res_c.get("executed_on") == "bridge"


def test_reset_or_close_blocked_while_browser_approval_pending(app, aina):
    aina.put("/api/settings", json={"agent_enabled": True, "permission_level": "ask"})
    uid = aina.get("/api/me").json()["id"]
    proj = aina.post("/api/agent/projects", json={"name": "Guard tab"}).json()
    job = app.state.agent_store.start(uid, proj["id"], "Form", "mock", reflection=False)
    app.state.agent_store.create_approval(
        owner=uid, project=proj["id"], job=job["id"], scope="browser", action="fill",
        summary="Mot de passe", payload={"url": "https://example.org/form"},
    )
    res_reset = asyncio.run(app.state.browser.execute_action(uid, {"action": "reset"}, project=proj["id"], job_id=job["id"]))
    assert res_reset["ok"] is False and "en attente" in res_reset["error"]
    res_close = asyncio.run(app.state.browser.execute_action(uid, {"action": "close"}, project=proj["id"], job_id=job["id"]))
    assert res_close["ok"] is False and "en attente" in res_close["error"]
