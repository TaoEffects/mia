# Mia 2.0 (`v2.0.0`)

**Mia 2.0** is a major milestone for Miaou Industries' self-hosted, local-first AI platform. Built on **FastAPI + SQLite** and **Svelte 5 + TypeScript**, Mia 2.0 brings a completely redesigned interface, a modular agentic harness, per-user persistent memory, an adaptive verifier, the **Mia.gent** autonomous workspace, interactive web browser control, **Mia.bridge v2.1** desktop apps, and centralized Codex-style permissions — running locally on standard Linux servers (with optional PlayStation 5 Linux tuning notes).

---

## Highlights

- **Redesigned Liquid-Glass UI**: Frameless single-line sidebar, ~720 px reading column, resizable side panels, keyboard shortcuts, ephemeral chats, expandable live thinking blocks, mid-generation steering, inline PDF/image viewers, and responsive mobile PWA layout.
- **Modular Conversational Harness**: Clean separation into `WorkingState`, `ContextBuilder`, `ChatRuntime`, and `ResponseStore`, preserving KV-cache prefixes across turns, handling streaming reconnections seamlessly, and prioritizing interactive chats over background work on shared GPUs.
- **Individual Persistent Memory**: Private per-account long-term memory with automatic sensitive-data filtering (passwords, API keys, IBANs, SIRET/SIREN blocked), KV-cache snapshot stability, search/forget tools, deferred extraction, and full user control in Settings.
- **Smart Adaptive Verifier**: Deterministic safety checks combined with risk-proportioned independent LLM verification for sensitive outputs (documents, quotes, email drafts, structured actions).
- **Mia.gent Autonomous Workspace**: Private per-user coding & creative projects with chronological timeline UI, live CSP-sandboxed previews, bundled offline JS libraries (Three.js, Chart.js, D3, Leaflet, Lucide, etc.), checkpoints & rollbacks, Podman rootless browser checks, visual screenshot review, and ZIP export.
- **Interactive Web Navigation**: Structured real-browser control (accessibility/interactive tree snapshots, click/type/select/scroll, tabs, controlled downloads/uploads, visual screenshots), SSRF protection, anti-bot fallback to web search, automatic Chromium crash recovery, and a draggable/resizable/fullscreen **BrowserPanel**.
- **Mia.bridge v2.1 (macOS & Windows)**: One-minute desktop pairing downloadable directly from Mia Settings — native Swift macOS app (`Mia Bridge.app`) and Windows PowerShell GUI launcher, LAN auto-discovery, 6-character pairing codes / `miabridge://` deep links, HMAC-SHA256 authenticated requests with zero open inbound ports, folder isolation, binary allowlist, and visible Chrome CDP mode on macOS.
- **Centralized Permissions & Persistent Approvals**: Three per-account Codex-style modes (`Read-only`, `Ask for approval`, `Full autonomy`) switchable directly from the composer, backed by persistent approvals and non-bypassable invariants for folder isolation, SSRF, payments, security changes, and irreversible actions.
- **Rich Documents & Integrations**: Multi-section formatted PDF generation, `.xlsx` spreadsheets with formulas, IMAP Sent folder archiving, draft editing, and optional Blender 3D worker pairing.

---

## Portability & Tested Platforms

- **Generic Linux + OpenAI-compatible / `llama.cpp` router**: Mia 2.0 is designed to run on any Linux server (x86_64 or ARM64) with Python 3.14+ and Node.js 20+, alongside `llama.cpp` (`llama-server` router) or any OpenAI-compatible inference server. PS5-specific tuning scripts are clearly separated under `deploy/ps5-tuning/`.
- **Validated**:
  - Clean isolated installation on macOS (Python 3.14, Node.js, full backend `pytest` suite, `svelte-check`, frontend `node --test`, Vite production build, and live UI verification).
  - Production & real-world benchmarks on Linux (PS5 Linux x86_64) and **Mia.bridge v2.1 macOS** (`Mia Bridge.app` native Swift build).
- **Known Limitations / Not Yet Validated on Native Hardware**:
  - **Mia.bridge Windows (`MiaBridge-Windows.zip`)**: Packaged and audited, with command execution disabled by default (`--allow-windows-exec` opt-in), but **not yet validated end-to-end on a live Windows machine**.
  - **MCP (Model Context Protocol) & Subagents**: Not implemented in v2.0.0 — the centralized permission layer is designed to support them in a future release (see Roadmap in `README.md`).

---

## License

Mia's original source code is licensed under the **Apache License 2.0** (`LICENSE`). Third-party dependencies, vendored offline libraries (all OSI-permissive MIT/ISC/BSD-2-Clause; proprietary GSAP excluded from redistribution), fonts, and optional companion services are **not** covered by Mia's Apache-2.0 license and retain their respective licenses (see [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md)).

## Upgrade & Migration

Existing Mia 1.x installations upgrade smoothly with automatic SQLite migrations. See [`docs/MIGRATION.md`](docs/MIGRATION.md) and [`CHANGELOG.md`](CHANGELOG.md) for full details.

## Release Artifacts

- `mia-v2.0.0-source.tar.gz` — Clean sanitized source distribution (no personal data, secrets, or build caches)
- `MiaBridge-v2.1.0-macOS.zip` — Native macOS companion app (`Mia Bridge.app`, ad-hoc signed)
- `MiaBridge-v2.1.0-Windows.zip` — Windows GUI launcher package (`MiaBridge.cmd` + `MiaBridge.ps1`)
- `SHA256SUMS.txt` — SHA-256 checksums for all release archives
