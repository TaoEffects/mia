# Changelog

All notable changes to **Mia** are documented in this file.

## [2.0.0] — 2026-12-08

Mia 2.0 is a major release transforming Mia from a single-surface family chat app into a complete local-first AI platform combining a redesigned conversational interface, a modular agentic harness, per-user persistent memory, an adaptive verifier, **Mia.gent** (autonomous development workspace), interactive browser automation, **Mia.bridge v2.1** (macOS & Windows local desktop worker), and centralized Codex-style permissions.

### Added

#### Redesigned Interface & UX
- **Liquid-glass desktop & mobile UI redesign**: single-line frameless conversation sidebar, ~720 px reading column, unified top bar (`BarName` with Newsreader metrics), keyboard shortcuts (`WorkspaceShortcuts`, `KeyboardHelp`), resizable side panels (`ResizeHandle`), and ephemeral conversations.
- **Live thinking visibility**: clickable expandable reasoning blocks (`thinking` deltas) streamed live in both Chat and Mia.gent without polluting model history.
- **Mid-generation steering**: send a clarification while Mia is still answering (stops cleanly and continues with your additional instruction).
- **Deep research mode**: multi-step chained web searches reading up to 6 pages with structured synthesis, grouped site favicons (`favicons.py`), and clickable source badges.
- **Inline previews & mobile ergonomics**: built-in crisp PDF viewer with zoom/share (`PdfPreview`), lightbox image zoom (`ImagePreview`), clipboard/drag-and-drop file uploads, and iOS standalone PWA keyboard/viewport handling.

#### Modular Conversational Harness
- **Refactored runtime architecture**: split conversational orchestration into dedicated modules (`working_state.py`, `context.py`, `runtime.py`, `responses.py`) with KV-cache prefix preservation (append-only prompt construction) and safe streaming reconnection after tab backgrounding or network drops.
- **Priority & preemptive GPU scheduling**: refactored `Slot` queue (`llm.py`) so interactive user chats preempt background tasks cleanly, paired with live system & memory telemetry (`telemetry.py`, PSI/zram/swap gauges).

#### Individual Persistent Memory
- **Per-user private memory (`memory.py`, `tools/memoire.py`)**: opt-in persistent memories per account (preferences, habits, projects, corrections) with strict per-user isolation, sensitive-data filtering (rejects passwords, API keys, IBANs, SIRET/SIREN), KV-cache snapshot stability, explicit search/forget tools, deferred background extraction, and a dedicated **MemorySettings** UI.

#### Smart Adaptive Verifier
- **Deterministic + risk-proportioned LLM verification (`verifier.py`)**: automatically audits sensitive outputs (documents, quotes/invoices, mail drafts, structured actions) with deterministic guards first and an independent LLM verification pass when risk warrants it, displaying a live `verifying` status.

#### Mia.gent — Autonomous Development Workspace
- **Private per-user projects (`agent.py`, `agent_store.py`, `agent_runner.py`, `agent_tools.py`)**: create, iterate, preview, checkpoint, restore, and export standalone web apps and interactive visualizations (`HTML/CSS/JS/SVG`, 3D scenes, charts, maps) with bundled offline libraries (`server/mia/agent_libs/`).
- **Chronological agent timeline (`AgentWorkspace.svelte`, `AgentTurn.svelte`, `agent-timeline.ts`)**: deduplicated chronological view of thoughts, messages, grouped tool calls, diffs, live preview iframe (strict CSP sandbox), fullscreen portal, and paginated history loading for long-running tasks.
- **Autonomous verification & checkpoints**: Podman rootless browser checks (`server/agent-browser/`, `deploy/agent-sandbox/`), visual screenshot inspection, smart checkpoints/rollbacks, loop detection, graceful resume after server restart, and `/help`, `/usage`, `/compact`, `/files`, `/stop` commands.
- **Optional Blender worker (`blender.py`, `blender_worker/`)**: outbound-only pairing for local 3D Blender scene rendering.

#### Interactive Web Navigation
- **Real browser control (`browser_manager.py`, `browser_worker.py`, `tools/navigateur.py`)**: structured tools to open URLs, inspect compact accessibility/interactive trees, click, type, select options, scroll, manage tabs, wait for elements, capture screenshots for visual analysis, and handle controlled downloads/uploads.
- **Resilience & safety**: automatic recovery from Chromium page crashes, explicit `reset`/`restart` actions, SSRF protection blocking private/loopback/metadata addresses, anti-bot detection with web-search fallback, and a draggable/resizable/fullscreen **BrowserPanel** mounted via document portal.

#### Mia.bridge v2.1 — Local Desktop Companion (macOS & Windows)
- **One-minute setup (`bridge.py`, `BridgeSheet.svelte`, `deploy/mia-bridge/`)**: native macOS `.app` bundle (Swift/Cocoa/CryptoKit, zero Python or terminal required) and Windows PowerShell/GUI launcher downloadable directly from Mia Settings.
- **Simple & secure pairing**: automatic LAN server discovery, 6-character temporary pairing code or `miabridge://` deep link, 43-char Bearer token (SHA-256 stored server-side) + per-request HMAC-SHA256 signature with anti-replay timestamps, zero open inbound ports on the user's computer, automatic reconnection, folder isolation, binary allowlist, and built-in diagnostics.
- **Visible local browser mode (macOS Chrome CDP)**: optionally run interactive browser tasks inside a visible local Chrome session on the paired Mac so the user can observe or take over authentication steps.

#### Centralized Permissions & Persistent Approvals
- **Three Codex-style permission levels (`permissions.py`)**: `read_only` (consultation only), `ask` (default — asks before sensitive/mutating actions), and `full_auto` (autonomous within authorized scope), stored per account and switchable live from the conversation composer.
- **Non-bypassable safety invariants**: even in `full_auto`, folder isolation, SSRF rules, account boundaries, and mandatory confirmations for payments, security changes, and irreversible actions remain enforced.
- **Persistent approval workflow**: pending approvals survive refreshes and reconnects (`pending_approvals`), with approve/deny controls synced across Chat, Mia.gent, Browser, and Mia.bridge.

#### Rich Document Generation & Integrations
- **Formatted PDF & Excel exports (`tools/mise_en_page.py`, `tools/tableur.py`)**: rich multi-section PDFs (cover pages, calculated tables, callouts, embedded charts/images) and formatted `.xlsx` spreadsheets with auto-sized columns and formulas.
- **Improved mail integration (`tools/mails.py`, `tools/mail_transport.py`)**: read mail attachments, edit existing drafts cleanly (`modifier_brouillon_mail`), supersede stale drafts, and automatically append sent messages to the IMAP Sent folder.
- **Local HTTPS guide (`deploy/https-duckdns/`)**: Caddy + DuckDNS Let's Encrypt DNS-01 setup for zero-exposed-port TLS on a home LAN.
- **Generic Linux deployment templates**: `.env.example`, `deploy/systemd/mia.service.example`, and `THIRD_PARTY_LICENSES.md`.

### Changed
- **Default model catalog (`server/famille.exemple.toml`)**: updated to reflect modern multimodal/reasoning presets (e.g., `qwen4-35b-a3b` 128k context + `gemma-4-26b-a4b` backup + `flux2-klein-9b` images) while remaining completely configurable for any llama.cpp / OpenAI-compatible server.
- **Web search & document limits**: expanded web reading budget (6 pages, 3,500 chars/page) and message size limits, with broken redirect URL filtering.
- **Package versions**: bumped `server/pyproject.toml` and `web/package.json` to `2.0.0` (`Mia.bridge` to `2.1.0`).

### Fixed
- Resolved conversation reopen crashes and payload bloat on very long agent/browser sessions via progressive timeline loading and compact media storage.
- Hardened Chromium crash recovery and prevented security filter false positives on internal blank-tab resets.
- Fixed `BrowserPanel` layering and overlap with the Mia.gent right sidebar by mounting through a document portal with responsive bounds.
- Fixed duplicate `browserCancel` property in `web/src/lib/api.ts` caught by strict `svelte-check`.
- Hardened mail draft recipient/attachment preservation, PDF generation verification, and streaming reconnect edge cases.

---

## [1.0.0] — 2026-11-07

Initial public snapshot (`1e668f4`):
- FastAPI + SQLite backend and Svelte 5 + TypeScript PWA frontend (French and Japanese).
- Multi-user accounts with per-person palette, greeting, model menu, and feature flags (`famille.toml`).
- llama.cpp router integration with GPU queue and model preloading.
- Core tools: SearXNG web search, document OCR, FLUX image generation, private papers archive, PDF/quotes, French administrative lookup, classifieds helper, and confirmation-gated IMAP/SMTP email.
