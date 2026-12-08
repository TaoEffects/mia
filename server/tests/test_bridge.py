"""Independent tests for Mia.bridge (HMAC auth, confinement, checkpoints, command isolation, approvals)."""
import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

from mia import bridge
from mia.agent_store import AgentStore
from mia.bridge_worker import mia_bridge as worker


def test_hmac_signature_verification():
    ts = f"{time.time():.3f}"
    body = b'{"hello":true}'
    sig = bridge.sign_request("super-secret-key", ts, "POST", "/api/agent/bridge/worker/hello", body)
    assert sig == worker.sign_request("super-secret-key", ts, "POST", "/api/agent/bridge/worker/hello", body)
    # Tampered body produces a different signature
    assert sig != bridge.sign_request("super-secret-key", ts, "POST", "/api/agent/bridge/worker/hello", b"{}")


def test_worker_confinement_and_sensitive_files(tmp_path):
    root = tmp_path / "proj"
    outside = tmp_path / "outside.txt"
    root.mkdir()
    outside.write_text("secret")
    (root / "ok.txt").write_text("hello")
    (root / ".env").write_text("API_KEY=123")
    (root / "escape.txt").symlink_to(outside)

    assert worker.safe_path(root, "ok.txt") == (root / "ok.txt").resolve()
    with pytest.raises(ValueError):
        worker.safe_path(root, "../outside.txt")
    with pytest.raises(ValueError):
        worker.safe_path(root, "escape.txt")
    with pytest.raises(ValueError):
        worker.safe_path(root, ".env")
    with pytest.raises(ValueError):
        worker.safe_path(root, ".ssh/id_rsa")
    assert "ok.txt" in worker.list_workspace_files(root)
    assert ".env" not in worker.list_workspace_files(root)
    assert "escape.txt" not in worker.list_workspace_files(root)


def test_worker_write_diff_checkpoints_and_restore(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "CHECKPOINTS_ROOT", tmp_path / "cps")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "app.js").write_text("const VERSION = 'v1';\n" + "// pad\n" * 80)

    m = worker.execute_action(root, "create_checkpoint", {"label": "Manuel v1"})["checkpoint"]
    assert m["auto"] is False

    res = worker.execute_action(root, "replace_text", {
        "path": "app.js",
        "old": "const VERSION = 'v1';",
        "new": "const VERSION = 'v2';",
    })
    assert res["added"] >= 1
    assert "+const VERSION = 'v2';" in res["diff"]

    # Create 12 auto checkpoints -> manual checkpoint must never be evicted
    for i in range(12):
        worker.create_checkpoint(root, f"auto-{i}", auto=True)
    cps = worker.execute_action(root, "list_checkpoints", {})["checkpoints"]
    assert any(c["id"] == m["id"] and not c["auto"] for c in cps)
    assert sum(1 for c in cps if c["auto"]) == worker.MAX_AUTO_CHECKPOINTS

    # Restore manual checkpoint -> brings back v1
    worker.execute_action(root, "restore_checkpoint", {"checkpoint_id": m["id"]})
    assert "v2" not in (root / "app.js").read_text()


def test_worker_isolated_command_allowlist_and_exec(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "CHECKPOINTS_ROOT", tmp_path / "cps")
    root = tmp_path / "proj"
    root.mkdir()
    # Disallowed binary must be rejected
    with pytest.raises(ValueError):
        worker.run_isolated_command(root, "curl https://example.com", ["python3", "node"])
    # Allowed python3 command runs cleanly without shell=True
    py_bin = Path(sys.executable).name
    res = worker.run_isolated_command(root, f"{py_bin} -c \"print('bridge-ok')\"", [py_bin, "python3"])
    assert res["ok"] is True
    assert "bridge-ok" in res["stdout"]


def test_bridge_approval_workflow_and_project_workspace_mode(tmp_path):
    store = AgentStore(tmp_path)
    bridge.init(store)
    proj = store.create("u1", "Mon Projet Mac", workspace_mode="bridge")
    assert proj["workspace_mode"] == "bridge"
    proj2 = store.set_workspace_mode("u1", proj["id"], "ps5")
    assert proj2["workspace_mode"] == "ps5"

    # Simulate online paired device with allow_exec=ask
    with store.connect() as c:
        c.execute(
            "insert into bridge_devices(owner, token_hash, secret, device_name, os_name, root_label, permissions, seen) "
            "values(?,?,?,?,?,?,?,?)",
            ("u1", "hash123", "sec123", "MacBook", "Darwin", "mon-projet", json.dumps(bridge.DEFAULT_PERMISSIONS), time.time()),
        )

    async def scenario():
        task = asyncio.create_task(
            bridge.run_bridge_action(store, "u1", proj["id"], "run_command", {"command": "python3 -V"}, summary="python3 -V")
        )
        # Wait for pending_approval row
        for _ in range(20):
            st = bridge.device_status(store, "u1")
            if st["pending_approvals"]:
                break
            await asyncio.sleep(0.05)
        st = bridge.device_status(store, "u1")
        assert len(st["pending_approvals"]) == 1
        jid = st["pending_approvals"][0]["id"]
        # Deny it -> run_bridge_action returns denied cleanly
        with store.connect() as c:
            c.execute("update bridge_jobs set status='denied', error='Refusé' where id=?", (jid,))
        res = await task
        assert res.get("denied") is True

    asyncio.run(scenario())


def test_macos_seatbelt_blocks_reading_sensitive_files_outside_root(tmp_path, monkeypatch):
    if sys.platform != "darwin":
        pytest.skip("macOS sandbox-exec test")
    monkeypatch.setattr(worker, "CHECKPOINTS_ROOT", tmp_path / "cps")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "inside.txt").write_text("allowed-content")

    # Attempt to read ~/.ssh or ~/Documents outside root inside sandbox-exec
    py_bin = Path(sys.executable).name
    target_outside = Path.home() / ".ssh"
    if not target_outside.exists():
        target_outside = Path.home() / "Documents"
    cmd_outside = f"{py_bin} -c \"import os; os.listdir('{target_outside}')\""
    res_out = worker.run_isolated_command(root, cmd_outside, [py_bin, "python3"])
    assert res_out["sandboxed"] is True
    assert res_out["ok"] is False
    assert "Operation not permitted" in res_out["stderr"] or "PermissionError" in res_out["stderr"]

    # Reading inside root succeeds
    cmd_in = f"{py_bin} -c \"print(open('inside.txt').read())\""
    res_in = worker.run_isolated_command(root, cmd_in, [py_bin, "python3"])
    assert res_in["ok"] is True
    assert "allowed-content" in res_in["stdout"]


def test_windows_disables_exec_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(worker.os, "name", "nt")
    monkeypatch.setattr(worker, "ALLOW_WINDOWS_EXEC", False)
    with pytest.raises(ValueError, match="Windows"):
        worker.run_isolated_command(tmp_path, "python -V", ["python"])


def test_end_to_end_bridge_workflow_and_ps5_offline_fallback(tmp_path, monkeypatch):
    """Full E2E on a temporary folder: read, write+diff, checkpoint+restore, approved command, denied command, and offline fallback."""
    monkeypatch.setattr(worker, "CHECKPOINTS_ROOT", tmp_path / "cps")
    local_root = tmp_path / "mac-folder"
    local_root.mkdir()
    (local_root / "index.html").write_text("<h1>Hello v1</h1>\n" + "<!-- pad -->\n" * 40)

    store = AgentStore(tmp_path / "store")
    bridge.init(store)
    proj = store.create("u1", "E2E Bridge", workspace_mode="bridge", tools_mode="bridge")
    pid = proj["id"]

    py_bin = Path(sys.executable).name
    perms = {**bridge.DEFAULT_PERMISSIONS, "allowed_bins": [py_bin, "python3", "node"]}
    with store.connect() as c:
        c.execute(
            "insert into bridge_devices(owner, token_hash, secret, device_name, os_name, root_label, permissions, seen) "
            "values(?,?,?,?,?,?,?,?)",
            ("u1", "h-e2e", "s-e2e", "Mac", "Darwin", "mac-folder", json.dumps(perms), time.time()),
        )

    async def worker_loop(stop_ev: asyncio.Event):
        while not stop_ev.is_set():
            with store.connect() as c:
                row = c.execute("select id, action, payload from bridge_jobs where owner='u1' and status='queued' limit 1").fetchone()
                if row:
                    c.execute("update bridge_jobs set status='running', updated=? where id=?", (time.time(), row["id"]))
            if row:
                try:
                    res = worker.execute_action(local_root, row["action"], json.loads(row["payload"]))
                    with store.connect() as c:
                        c.execute("update bridge_jobs set status='done', result=?, updated=? where id=?",
                                  (json.dumps(res, ensure_ascii=False), time.time(), row["id"]))
                except Exception as exc:
                    with store.connect() as c:
                        c.execute("update bridge_jobs set status='failed', error=?, updated=? where id=?",
                                  (str(exc), time.time(), row["id"]))
            await asyncio.sleep(0.05)

    async def scenario():
        from mia.agent_tools import execute
        stop_ev = asyncio.Event()
        bg = asyncio.create_task(worker_loop(stop_ev))
        try:
            # 1. Read
            listed = await execute(store, pid, "list_files", {}, owner="u1")
            assert "index.html" in listed["files"]
            rd = await execute(store, pid, "read_file", {"path": "index.html"}, owner="u1")
            assert "Hello v1" in rd["content"]

            # 2. Manual checkpoint + Write + Diff
            cp = await execute(store, pid, "create_checkpoint", {"label": "avant-modif"}, owner="u1")
            cp_id = cp["checkpoint"]["id"]
            wr = await execute(store, pid, "replace_text", {"path": "index.html", "old": "Hello v1", "new": "Hello v2"}, owner="u1")
            assert wr["added"] >= 1 and "+<h1>Hello v2</h1>" in wr["diff"]
            assert "Hello v2" in (local_root / "index.html").read_text()

            # 3. Command with explicit APPROVAL
            cmd_task = asyncio.create_task(
                execute(store, pid, "run_terminal", {"command": f"{py_bin} -c \"print('approved-run')\""}, owner="u1")
            )
            for _ in range(30):
                st = bridge.device_status(store, "u1")
                if st["pending_approvals"]:
                    jid = st["pending_approvals"][0]["id"]
                    with store.connect() as c:
                        c.execute("update bridge_jobs set status='queued', updated=? where id=?", (time.time(), jid))
                    break
                await asyncio.sleep(0.05)
            cmd_res = await cmd_task
            assert cmd_res["ok"] is True and "approved-run" in cmd_res["stdout"]

            # 4. Command with explicit DENIAL
            deny_task = asyncio.create_task(
                execute(store, pid, "run_terminal", {"command": f"{py_bin} -c \"print('nope')\""}, owner="u1")
            )
            for _ in range(30):
                st = bridge.device_status(store, "u1")
                if st["pending_approvals"]:
                    jid = st["pending_approvals"][0]["id"]
                    with store.connect() as c:
                        c.execute("update bridge_jobs set status='denied', error='Refusé', updated=? where id=?", (time.time(), jid))
                    break
                await asyncio.sleep(0.05)
            deny_res = await deny_task
            assert deny_res.get("denied") is True

            # 5. Restore checkpoint -> back to v1
            worker.restore_checkpoint(local_root, cp_id)
            assert "Hello v1" in (local_root / "index.html").read_text()

            # 6. Offline fallback: PS5 project with tools_mode=bridge falls back seamlessly to PS5 checker when Mac is offline!
            ps5_proj = store.create("u1", "PS5 + Mac Tools", workspace_mode="ps5", tools_mode="bridge")
            store.write(ps5_proj["id"], "index.html", "<h1>PS5</h1>")
            with store.connect() as c:
                c.execute("update bridge_devices set seen=0 where owner='u1'")  # Mac offline!

            called_ps5 = False
            async def fake_ps5_checker(work, steps):
                nonlocal called_ps5
                called_ps5 = True
                return {"available": True, "passed": True, "results": [{"name": "ps5-fallback", "pass": True}]}

            chk = await execute(store, ps5_proj["id"], "run_checks", {"steps": []}, checker=fake_ps5_checker, owner="u1")
            assert called_ps5 is True and chk["passed"] is True
        finally:
            stop_ev.set()
            await bg

    asyncio.run(scenario())
