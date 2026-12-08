# Third-Party Licenses & Notices

> **Important License Scope Notice**
> The **Apache License, Version 2.0** in [`LICENSE`](LICENSE) applies **solely to Mia's original source code and documentation**. It does **not** cover, supersede, or sublicense any third-party dependency, vendored library, font, or external runtime service listed below. Each third-party component remains governed strictly by its own license and copyright holders.

---

## Vendored Offline Libraries (`server/mia/agent_libs/`)

These libraries are bundled locally so Mia.gent previews can run completely offline inside sandboxed iframes without external CDN requests. **All vendored libraries redistributed in this repository use permissive OSI-approved licenses (MIT, ISC, or BSD-2-Clause):**

| File | Library & Version | License |
| --- | --- | --- |
| `alpine.min.js` | Alpine.js | MIT |
| `chart.umd.min.js` | Chart.js 4.4.7 | MIT |
| `confetti.browser.min.js` | canvas-confetti 1.9.3 | ISC |
| `d3.min.js` | D3.js 7.9.0 | ISC |
| `leaflet.min.js`, `leaflet.min.css` | Leaflet 1.9.4 | BSD-2-Clause |
| `lucide.min.js` | Lucide 0.469.0 | ISC |
| `marked.min.js` | marked 15.0.6 | MIT |
| `matter.min.js` | matter-js 0.20.0 | MIT |
| `three.min.js`, `three.module.min.js`, `OrbitControls.js`, `GLTFLoader.js` | Three.js | MIT |
| `tone.min.js` | Tone.js | MIT |

> **Note regarding GSAP**: `gsap.min.js` (distributed under Webflow's proprietary *GreenSock Standard License*, which is non-OSI and includes non-compete clauses for visual web/animation builders) is **intentionally excluded** from this repository and from release archives. Users who still wish to load third-party npm packages at runtime may do so at their own discretion and under those packages' respective licenses via Mia.gent's allowlisted CDN downloader.

---

## Backend Python Dependencies (`server/pyproject.toml`)

Declared as external package dependencies installed by the user via `uv`/`pip` (not vendored in this repository):

| Package | License | Compatibility Note |
| --- | --- | --- |
| **FastAPI** | MIT | Permissive, Apache-2.0 compatible |
| **Uvicorn** | BSD-3-Clause | Permissive, Apache-2.0 compatible |
| **bcrypt** | Apache-2.0 | Same license |
| **httpx** | BSD-3-Clause | Permissive, Apache-2.0 compatible |
| **Pillow** | MIT-CMU | Permissive, Apache-2.0 compatible |
| **pypdf** | BSD-3-Clause | Permissive, Apache-2.0 compatible |
| **pypdfium2** | Apache-2.0 / BSD-3-Clause (PDFium: BSD-3-Clause) | Permissive, Apache-2.0 compatible |
| **fpdf2** | LGPL-3.0-or-later | Dynamically imported external Python library (unmodified, user-replaceable); remains under LGPL-3.0-or-later |
| **cryptography** | Apache-2.0 OR BSD-3-Clause | Dual-licensed Apache-2.0 compatible |
| **XlsxWriter** | BSD-2-Clause | Permissive, Apache-2.0 compatible |

---

## Frontend Dependencies (`web/package.json`)

Installed by the user via `npm` (not vendored in this repository):

| Package | License |
| --- | --- |
| **Svelte 5** | MIT |
| **Vite** | MIT |
| **TypeScript** | Apache-2.0 |
| **marked** | MIT |
| **DOMPurify** | Apache-2.0 OR MPL-2.0 |
| **@fontsource-variable/newsreader** | SIL Open Font License 1.1 (OFL-1.1) |

---

## Optional External Runtime Services (Installed Separately)

These independent services communicate with Mia strictly over HTTP/process boundaries and are neither bundled nor linked into Mia:

- **llama.cpp** — MIT
- **Playwright & Chromium** — Apache-2.0 / BSD-3-Clause
- **Podman** — Apache-2.0
- **SearXNG** — AGPL-3.0 (separate local search service accessed over HTTP)
- **Caddy** — Apache-2.0
