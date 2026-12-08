<p align="center">
  <img src="logo.svg" alt="Mia — Miaou Industries" width="88" height="88" />
</p>

<h1 align="center">Mia 2.0</h1>

<p align="center">
  <strong>Self-hosted, local-first AI assistant, autonomous web workspace, and desktop companion.</strong><br />
  <em>FastAPI · SQLite · Svelte 5 · llama.cpp · Podman · Mia.bridge v2.1</em>
</p>

<p align="center">
  <a href="LICENSE">Apache-2.0 License</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="docs/RELEASE_NOTES_v2.0.0.md">Release Notes (v2.0.0)</a> ·
  <a href="docs/MIGRATION.md">Migration Guide</a> ·
  <a href="THIRD_PARTY_LICENSES.md">Third-Party Licenses</a>
</p>

---

**Mia** (*Miaou Industries*) is a private, multi-user AI platform designed to run on your own Linux hardware — from a standard home server or workstation to a PlayStation 5 running Linux — with local inference, strict per-account isolation, and a refined desktop & mobile PWA interface (French and Japanese).

Mia 2.0 evolves beyond chat into an integrated local AI ecosystem:

- **Mia Chat**: Redesigned liquid-glass interface, modular conversational harness, live thinking blocks, mid-generation steering, deep web research, rich PDF & `.xlsx` generation, and per-user persistent memory.
- **Mia.gent**: Autonomous development workspace with a chronological agent timeline, CSP-sandboxed live previews, bundled offline libraries, checkpoints/rollbacks, and Podman rootless browser checks.
- **Interactive Web Navigation**: Real browser automation with compact accessibility snapshots, visual screenshot inspection, SSRF protection, automatic crash recovery, and a portal-mounted `BrowserPanel`.
- **Mia.bridge v2.1**: One-minute desktop pairing for macOS (native Swift `.app`) and Windows (PowerShell GUI), with zero open inbound ports, HMAC-SHA256 authentication, folder isolation, and optional visible Chrome CDP mode on macOS.
- **Centralized Permissions & Persistent Approvals**: Three Codex-style permission levels (`Read-only`, `Ask for approval`, `Full autonomy`) shared across Chat, Mia.gent, Browser, and Mia.bridge, with non-bypassable safety invariants.

---

## Interface Overview

> All screenshots below were captured from a clean isolated Mia 2.0 installation running with 100% synthetic example data (`server/famille.exemple.toml`).

<table>
  <tr>
    <td width="50%">
      <img src="docs/screenshots/chat-desktop.png" alt="Mia 2.0 Desktop Chat Interface" />
      <p align="center"><sub><strong>Mia 2.0 Chat</strong> — Liquid-glass sidebar, Newsreader reading column, web sources, and live permission selector.</sub></p>
    </td>
    <td width="50%">
      <img src="docs/screenshots/miagent-workspace.png" alt="Mia.gent Autonomous Workspace" />
      <p align="center"><sub><strong>Mia.gent Workspace</strong> — Chronological agent timeline, automated checks, checkpoints, and live sandboxed preview.</sub></p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/screenshots/mia-bridge-setup.png" alt="Mia.bridge v2.1 One-Click Pairing" />
      <p align="center"><sub><strong>Mia.bridge v2.1</strong> — Download native macOS/Windows apps directly from Settings and pair with a 6-character code.</sub></p>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/mobile-chat.png" alt="Mia 2.0 Mobile PWA Layout" width="230" />
      <p align="center"><sub><strong>Mobile PWA (390×844)</strong> — Zero horizontal overflow, inline composer, and permission control.</sub></p>
    </td>
  </tr>
</table>

---

## Ecosystem Modules

| Module | Location | Role |
| --- | --- | --- |
| **Conversational Harness** | `server/mia/{chat,runtime,context,working_state,responses}.py` | Append-only KV-cache prompt builder, streaming SSE with reconnect recovery, mid-generation steering, and preemptive GPU `Slot` scheduling. |
| **Persistent Memory** | `server/mia/memory.py`, `server/mia/tools/memoire.py` | Private per-user long-term memory with KV-cache snapshot stability, sensitive-data blocking (passwords, IBAN, API keys, SIRET), and Settings management UI. |
| **Adaptive Verifier** | `server/mia/verifier.py` | Deterministic safety checks combined with risk-proportioned independent LLM verification on sensitive outputs (quotes, documents, mail drafts). |
| **Mia.gent Workspace** | `server/mia/agent*.py`, `web/src/lib/Agent*.svelte` | Private versioned web projects (`agent-<db>/agent.sqlite`), chronological timeline, offline libraries (`server/mia/agent_libs/`), checkpoints, and Podman Playwright verification. |
| **Interactive Browser** | `server/mia/browser_{manager,worker}.py`, `server/mia/tools/navigateur.py`, `web/src/lib/BrowserPanel.svelte` | Structured browser actions (open, inspect, click, type, select, scroll, tabs, download/upload, screenshot), SSRF filtering, crash recovery, and draggable/fullscreen panel. |
| **Mia.bridge v2.1** | `server/mia/bridge.py`, `deploy/mia-bridge/{macos,windows}/`, `web/src/lib/BridgeSheet.svelte` | Outbound-only local desktop worker (macOS Swift `.app` + Windows PowerShell GUI) with LAN auto-discovery, 6-char pairing codes, HMAC-SHA256 signing, and visible Chrome CDP (macOS). |
| **Centralized Permissions** | `server/mia/permissions.py` | Unified policy engine (`read_only`, `ask`, `full_auto`) and persistent approval queue shared across Browser, Mia.bridge, and Mia.gent. |
| **Documents & Integrations** | `server/mia/tools/{mise_en_page,tableur,pdf,devis,mails,papiers,lecture,demarches,annonces,internet}.py` | Formatted PDFs & `.xlsx` spreadsheets, OCR document reading, private paper archive, SearXNG deep research, confirmation-gated IMAP/SMTP email, and optional Blender 3D worker (`server/mia/blender.py`). |

---

## Technical Architecture

```mermaid
flowchart LR
    subgraph Clients["Clients (Desktop & Mobile PWA)"]
        UI["Svelte 5 + TypeScript UI<br/>Chat · Mia.gent · BrowserPanel · Settings"]
        Bridge["Mia.bridge v2.1<br/>macOS (.app) / Windows (GUI)<br/>Outbound HTTPS/HTTP + HMAC-SHA256"]
    end

    subgraph Server["Mia 2.0 Server (Linux / FastAPI + SQLite)"]
        API["FastAPI + Auth + SSE<br/>mia/main.py"]
        Perm["Centralized Permissions<br/>read_only · ask · full_auto"]
        Harness["Chat Harness + Verifier<br/>WorkingState · ContextBuilder · Memory"]
        Agent["Mia.gent Runner<br/>Timeline · Checkpoints · Offline Libs"]
        Browser["BrowserManager<br/>Playwright / Chromium · SSRF Guard"]
        DB[("SQLite<br/>mia.db + agent-*.sqlite")]
    end

    subgraph Backends["Local Inference & Optional Services"]
        LLM["llama.cpp Router /<br/>OpenAI-Compatible API"]
        SearX["SearXNG<br/>(Web Search)"]
        Img["Image Server<br/>(Optional FLUX)"]
        Podman["Rootless Podman<br/>Playwright Sandbox"]
    end

    UI <-->|"HTTP/HTTPS + SSE"| API
    Bridge -->|"Outbound Poll + HMAC"| API
    API --> Perm
    API --> Harness
    API --> Agent
    API --> Browser
    Harness <--> DB
    Agent <--> DB
    Harness <--> LLM
    Agent <--> LLM
    Harness <--> SearX
    Harness <--> Img
    Agent <--> Podman
    Browser <--> Podman
```

---

## Quick Start (Generic Linux / Local Tryout)

### Prerequisites

- **Linux** (x86_64 or ARM64; macOS also works for local development/testing)
- **Python 3.14+** and **[uv](https://docs.astral.sh/uv/)**
- **Node.js 20+** and **npm**
- **Optional**:
  - A local **llama.cpp** server (`llama-server` router) or OpenAI-compatible inference backend (`MIA_LLM=router`)
  - **Rootless Podman** for Mia.gent browser checks and isolated interactive web navigation
  - **SearXNG** for private web search (`MIA_SEARX_URL`)
  - An Automatic1111/sdapi-compatible image server such as FLUX (`MIA_IMAGE_URL`)

### 1. Clone, Install, and Build

```bash
git clone https://github.com/TaoEffects/mia.git
cd mia

# Backend Python dependencies (locked)
(cd server && uv sync --frozen)

# Frontend Svelte 5 production bundle
(cd web && npm ci && npm run build)
```

### 2. Try Immediately Locally (No GPU Required)

Run Mia 2.0 with the built-in simulated model (`MIA_LLM=fake`) and the fictional family template (`server/famille.exemple.toml`):

```bash
cd server
export MIA_FAMILY="$PWD/famille.exemple.toml"
export MIA_LOGIN_DOMAIN=example.org
export MIA_DB=../data/dev.db

# Seed fictional accounts (credentials written to ../data/dev-credentials.txt, gitignored)
uv run --frozen python -m mia.dev_seed

# Start Mia on localhost:8765
MIA_WEB_DIR=../web/dist MIA_LLM=fake uv run --frozen uvicorn mia.main:app --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765` and sign in using one of the fictional accounts listed in `data/dev-credentials.txt` (the first account, `elio`, is admin; `mika` demonstrates the Japanese interface).

### 3. Production Setup on Standard Linux

1. Copy `.env.example` to `/etc/mia/mia.env` (mode `0600`) and edit `MIA_DB`, `MIA_WEB_DIR`, `MIA_FAMILY`, `MIA_ROUTER_URL`, `MIA_QUEUE_URL`, and optional companion URLs.
2. Copy `server/famille.exemple.toml` to `server/famille.toml` (gitignored) and customize your accounts, palettes, and model presets.
3. Optional personal instructions per user can be placed in `server/prompts/people/<login>.md` (see `server/prompts/people/example.md`).
4. Install the generic systemd unit from `deploy/systemd/mia.service.example`:

```bash
sudo cp deploy/systemd/mia.service.example /etc/systemd/system/mia.service
sudo systemctl daemon-reload
sudo systemctl enable --now mia
```

5. *(Recommended for LAN encryption & iOS PWA features)* Enable local HTTPS without exposing ports to the Internet using Caddy + DuckDNS DNS-01 (see [`deploy/https-duckdns/README.md`](deploy/https-duckdns/README.md)) and set `MIA_SECURE_COOKIES=1`.
6. *(Optional for Mia.gent & Interactive Browser)* Build the rootless Playwright container image under the Mia service user:

```bash
podman build -t localhost/mia-agent-browser:1.64.1 server/agent-browser
```

---

## Hardware & Model Compatibility

Mia itself (**FastAPI + SQLite + static Svelte UI**) is lightweight (~150–300 MiB RAM at rest). Resource requirements depend primarily on the local LLM and optional containers you run alongside it:

| Deployment Tier | Typical Hardware | Recommended Local Models | Capabilities |
| --- | --- | --- | --- |
| **Lightweight / CPU or 8 GB VRAM** | Mini-PC / Laptop / 16 GB RAM | 7B–14B Q4_K_M (e.g. Qwen3/Gemma 9B–14B, 16k–32k ctx) | Fast daily chat, web search, memory, documents, simple Mia.gent projects |
| **Recommended Local Server** | Linux box with 16–24 GB VRAM or unified memory (e.g. RTX 3090/4090, Radeon 7900, Apple Silicon, AMD APU) | 24B–35B MoE/dense multimodal (e.g. Qwen4 35B-A3B 128k ctx + Gemma 26B) | Full Mia 2.0 experience: deep research, adaptive verifier, complex Mia.gent projects, interactive browser |
| **Optional Companion Services** | +2–4 GB RAM (Podman Chromium + SearXNG), +12–16 GB VRAM/unified (FLUX images, queued) | `flux2-klein-9b`, `glm-ocr` | Image generation/editing, scanned PDF OCR, headless browser checks |

### Inference Server Compatibility

Mia connects to any server exposing OpenAI-compatible `/v1/chat/completions` and `/models` endpoints (`MIA_LLM=router`), with first-class support for **`llama.cpp` router mode** (`llama-server` managing multiple model presets on demand with automatic load/unload via `MIA_ROUTER_URL` and optional queue proxy via `MIA_QUEUE_URL`).

> **Note on PlayStation 5 Linux**: Mia was originally developed and benchmarked on a PlayStation 5 running Linux with Vulkan `llama.cpp`, but **PS5 hardware is NOT required**. Optional PS5-specific tuning scripts (zram writeback and SWA checkpoint settings) are kept strictly separate under `deploy/ps5-tuning/`.

---

## Mia.bridge v2.1 (macOS & Windows)

**Mia.bridge** lets Mia interact with a single explicitly authorized folder (and optionally a visible Chrome session on macOS) on your computer without opening any inbound port on your machine.

1. Open **Settings → Mia.bridge** in Mia.
2. Download **MiaBridge-macOS.zip** (`Mia Bridge.app`, native Swift/Cocoa/CryptoKit — zero terminal or Python required) or **MiaBridge-Windows.zip** (`MiaBridge.cmd` + `MiaBridge.ps1` GUI).
3. Launch the app: it automatically probes `mia.local` / `localhost` on your LAN (or lets you type your server URL).
4. Click **Generate pairing code** in Mia and enter the 6-character code (or open the `miabridge://` deep link).
5. Choose the single local folder you wish to share and configure per-device permissions (file writes, command allowlist, deletions).

**Security model of Mia.bridge**:
- Outbound-only polling from the desktop client to Mia (zero listening sockets on your Mac/PC).
- 43-character Bearer token stored as a SHA-256 hash server-side + per-request **HMAC-SHA256** signatures with 90-second anti-replay window.
- Strict root-folder containment (rejects path traversal and symlinks escaping the authorized folder).
- Built-in automatic reconnection, diagnostic logs, and one-click revocation from Mia Settings.

---

## Permissions & Security Model

Mia 2.0 centralizes action authorization in `server/mia/permissions.py` with three Codex-style levels stored per account and switchable live from the composer:

| Level | Label (FR) | Behavior |
| --- | --- | --- |
| `read_only` | *Lecture seule* | Consultation only; blocks file mutations, remote form submissions, and command execution. |
| `ask` *(default)* | *Approbation* | Prompts for explicit confirmation before sensitive, mutating, or external actions. |
| `full_auto` | *Autonomie* | Autonomous execution within the explicitly authorized scope without repetitive prompts. |

**Non-bypassable invariants (always enforced, even in `full_auto`)**:
- **Account & folder isolation**: Users can never access another user's chats, memories, files, Mia.gent projects, or Mia.bridge folders.
- **SSRF protection**: Web fetchers and the interactive browser block private/loopback/link-local/metadata IP ranges and unsafe schemes (`file://`, `about:config`, etc.).
- **Mandatory hard confirmations**: Payments/checkout, account deletions, security/password/2FA changes, and highly irreversible operations always require explicit human approval.
- **Persistent approvals**: Pending confirmations survive browser reloads and reconnects until approved or denied.
- **Private configuration hygiene**: Never commit `server/famille.toml`, `data/`, `private/`, personal prompts (`server/prompts/people/<login>.md`), API keys, or invoice footers. For real invoices, configure `MIA_PDF_FOOTER_FILE` and `MIA_PDF_LOGO` outside the repository (without them, Mia prints a clearly fictional footer).

---

## Known Limitations & Tested Platforms

- **Validated in v2.0.0**:
  - Clean isolated installation on **macOS** (Python 3.14, Node.js, full backend `pytest` suite, `svelte-check`, 101/101 frontend tests, Vite production build, live browser UI verification).
  - Real-world production & benchmark sessions on **Linux x86_64** (PS5 Linux) and **Mia.bridge v2.1 macOS** (`Mia Bridge.app`).
- **Known Limitations**:
  - **Mia.bridge Windows (`MiaBridge-Windows.zip`)**: Packaged and security-audited with command execution disabled by default (`--allow-windows-exec` opt-in), but **not yet tested end-to-end on a live Windows machine**.
  - **macOS Gatekeeper**: `Mia Bridge.app` is ad-hoc signed (`codesign -s -`). On first launch, macOS may require right-click → Open or allowing it in *Privacy & Security*.
  - **Anti-bot websites**: Strict anti-bot/CAPTCHA sites are detected and respected (Mia never bypasses CAPTCHAs and falls back to web search or asks the user to take over in visible browser mode).
  - **Offline libraries licensing**: All 10 vendored libraries in `server/mia/agent_libs/` use permissive OSI licenses (MIT, ISC, BSD-2-Clause). Proprietary `gsap.min.js` is intentionally not redistributed; see [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).

---

## Roadmap

Planned for upcoming releases (not implemented in Mia 2.0):

- **MCP (Model Context Protocol) integration**: Connect external and local MCP tool servers through Mia's centralized permission engine.
- **Multi-agent subagents**: Delegate parallel research, verification, and build subtasks with isolated budgets and approvals.
- **Native Windows validation & installer**: End-to-end testing on Windows 11 with a signed standalone installer and Chrome CDP support.
- **Containerized all-in-one deployment**: Optional Docker/Podman Compose bundle combining Mia, SearXNG, and Playwright browser workers.

---

## Running the Test Suite

```bash
# Backend tests (isolated, uses fictional fixtures only)
cd server && uv run --frozen pytest -q

# Frontend type-check, unit tests, and build
cd ../web && npm run check && npm test && npm run build
```

---

## License & Credits

Mia's original source code and documentation are licensed under the **Apache License, Version 2.0** — see [`LICENSE`](LICENSE).

> **Third-party notice**: The Apache-2.0 license applies exclusively to Mia's own code and does **not** cover third-party Python/npm dependencies, vendored offline libraries (`server/mia/agent_libs/`), fonts, or optional external services. Each third-party component retains its own license and copyright; see [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md) for the complete inventory and compatibility notes.

Created by **Tao** (*Miaou Industries*).
