# Migration Guide — Mia 1.x to Mia 2.0 (`v2.0.0`)

This guide explains how to upgrade an existing Mia 1.x installation (initial public snapshot `1e668f4`) to **Mia 2.0** without losing accounts, conversations, private papers, or settings.

## 1. Back Up Everything First

Before upgrading, create a verified online SQLite backup (never copy an active WAL file directly with `cp`):

```bash
python3 tools/backup-app.py --app /path/to/your/mia-app --label pre-v2
```

Verify that `STATE.txt` inside the created backup folder reports `COMPLETE`.

## 2. Check Runtime Prerequisites

- **Python 3.14+** with `uv` (backend adds `xlsxwriter>=3.3.1` for `.xlsx` generation).
- **Node.js 20+ & npm** to rebuild the Svelte 5 frontend (`web/dist`).
- **Optional (for Mia.gent browser checks & interactive browser)**: rootless **Podman** and Chromium/Playwright container image built from `deploy/agent-browser/Containerfile` (or `server/agent-browser/Containerfile`).

## 3. Update Code & Rebuild

```bash
# Backend dependencies
cd server && uv sync --frozen

# Frontend production build
cd ../web && npm ci && npm run build
```

## 4. Database & Storage Compatibility

- **Automatic schema migrations**: On first startup, Mia 2.0 automatically creates the new tables it needs inside your existing `mia.db` (persistent memories, Mia.bridge device registrations, centralized pending approvals, browser state) without altering or deleting existing users, chats, messages, mail drafts, or papers.
- **Mia.gent isolated storage**: Mia.gent stores projects, versions, and its own SQLite log in a separate directory named `agent-<db-stem>/` next to `MIA_DB`, keeping your main `mia.db` untouched.
- **User settings**: Existing JSON preferences remain valid. New preferences default safely:
  - Permission level defaults to **`ask`** (*Demander l'approbation*).
  - **Mia.gent** is opt-in per user (enable in **Settings → Mia**).
  - **Persistent memory** is isolated per account and can be toggled or cleared anytime in **Settings → Memory**.

## 5. Review `server/famille.toml`

Your existing private `server/famille.toml` continues to work. Compare it with the updated `server/famille.exemple.toml` if you want to:

- Point `[models.mia-ou]` to a larger-context multimodal/reasoning preset (e.g., 128k context for deep research and Mia.gent).
- Add optional backup models under `extra_models`.
- Note: if you use `MIA_LLM=router`, verify that `MIA_ROUTER_URL` and `MIA_QUEUE_URL` match your inference server, and optionally add `MIA_SECURE_COOKIES=1` when serving behind HTTPS (see `deploy/https-duckdns/README.md`).

## 6. Upgrade Mia.bridge (Optional)

If you tested early script-based workers (`mia_bridge.py`), Mia 2.0 introduces **Mia.bridge v2.1**:

1. Open **Settings → Mia.bridge** in the new Mia 2.0 web UI.
2. Download the native **macOS** (`MiaBridge-macOS.zip`) or **Windows** (`MiaBridge-Windows.zip`) package.
3. Click **Generate code** and pair using the 6-character temporary code (or `miabridge://` link). Old tokens can be revoked directly from the same screen.

## 7. Refresh the PWA Cache

Mia 2.0 updates the service worker asset list (`web/dist/sw.js`). On mobile or desktop browsers where Mia was installed as a PWA:

- Accept the **Update available** banner when it appears, or perform a hard reload once after restarting the server.

## 8. Verify Health

```bash
curl -fsS http://127.0.0.1:3000/api/health
```

Confirm you can sign in, open an existing conversation, toggle the permission selector in the composer, and (if enabled) open **Mia.gent**.
