"""Preinstalled offline web libraries and safe allowlisted CDN downloader for mia.gent.

Libraries are copied into the project's `vendor/` directory so previews (strict CSP, connect-src 'none'),
isolated browser checks (--network=none), and exported ZIP archives all work 100% offline.
"""
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
import re

from .agent_store import AgentStore, VENDOR_FILE_LIMIT
from .fetch import Reader

LIBS_DIR = Path(__file__).parent / "agent_libs"

ALLOWED_CDN_HOSTS = frozenset({
    "cdn.jsdelivr.net",
    "unpkg.com",
    "cdnjs.cloudflare.com",
})

ALLOWED_CONTENT_TYPES = (
    "application/javascript",
    "text/javascript",
    "application/x-javascript",
    "text/css",
    "application/json",
    "image/svg+xml",
    "text/plain",
    "application/octet-stream",
)


@dataclass(frozen=True)
class PreinstalledLib:
    id: str
    files: tuple[str, ...]
    description: str
    usage: str


CATALOG: dict[str, PreinstalledLib] = {
    "three": PreinstalledLib(
        id="three",
        files=("three.min.js", "three.module.min.js", "OrbitControls.js", "GLTFLoader.js"),
        description="Three.js (3D WebGL) — version classique (THREE global) + module ES + OrbitControls + GLTFLoader",
        usage='<script src="vendor/three.min.js"></script> OU <script type="importmap">{"imports":{"three":"./vendor/three.module.min.js"}}</script>',
    ),
    "chart.js": PreinstalledLib(
        id="chart.js",
        files=("chart.umd.min.js",),
        description="Chart.js 4 (graphiques interactifs)",
        usage='<script src="vendor/chart.umd.min.js"></script>',
    ),
    "lucide": PreinstalledLib(
        id="lucide",
        files=("lucide.min.js",),
        description="Lucide Icons (icônes SVG)",
        usage='<script src="vendor/lucide.min.js"></script>',
    ),
    "marked": PreinstalledLib(
        id="marked",
        files=("marked.min.js",),
        description="Marked (parseur Markdown)",
        usage='<script src="vendor/marked.min.js"></script>',
    ),
    "canvas-confetti": PreinstalledLib(
        id="canvas-confetti",
        files=("confetti.browser.min.js",),
        description="Canvas Confetti (effets confettis)",
        usage='<script src="vendor/confetti.browser.min.js"></script>',
    ),
    "matter-js": PreinstalledLib(
        id="matter-js",
        files=("matter.min.js",),
        description="Matter.js (moteur physique 2D)",
        usage='<script src="vendor/matter.min.js"></script>',
    ),
    "d3": PreinstalledLib(
        id="d3",
        files=("d3.min.js",),
        description="D3.js 7 (visualisation de données)",
        usage='<script src="vendor/d3.min.js"></script>',
    ),
    "alpinejs": PreinstalledLib(
        id="alpinejs",
        files=("alpine.min.js",),
        description="Alpine.js 3 (réactivité légère dans le HTML)",
        usage='<script defer src="vendor/alpine.min.js"></script>',
    ),
    "leaflet": PreinstalledLib(
        id="leaflet",
        files=("leaflet.min.js", "leaflet.min.css"),
        description="Leaflet 1.9 (cartes interactives)",
        usage='<link rel="stylesheet" href="vendor/leaflet.min.css"><script src="vendor/leaflet.min.js"></script>',
    ),
    "tone": PreinstalledLib(
        id="tone",
        files=("tone.min.js",),
        description="Tone.js (synthétiseur et audio Web Audio)",
        usage='<script src="vendor/tone.min.js"></script>',
    ),
}

ALIASES = {
    "threejs": "three",
    "three.js": "three",
    "chart": "chart.js",
    "chartjs": "chart.js",
    "confetti": "canvas-confetti",
    "matter": "matter-js",
    "matterjs": "matter-js",
    "alpine": "alpinejs",
    "tonejs": "tone",
    "tone.js": "tone",
    "d3js": "d3",
    "d3.js": "d3",
}


def available_preinstalled(libs_dir: Path = LIBS_DIR) -> list[dict]:
    out = []
    for lib in CATALOG.values():
        if all((libs_dir / f).is_file() for f in lib.files):
            out.append({
                "name": lib.id,
                "files": [f"vendor/{f}" for f in lib.files],
                "description": lib.description,
                "usage": lib.usage,
            })
    return out


def _safe_filename(raw: str) -> str:
    name = raw.strip().split("/")[-1].split("?")[0].split("#")[0]
    name = re.sub(r"[^A-Za-z0-9._-]", "-", name)
    name = name.lstrip(".")
    if not name or not Path(name).suffix.lower() in {".js", ".mjs", ".css", ".json", ".svg"}:
        name = (name or "lib") + ".js"
    return name[:120]


def validate_cdn_url(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme != "https":
        raise ValueError("seules les URLs https:// sont autorisées pour le téléchargement de bibliothèques")
    host = (parts.hostname or "").lower()
    if host not in ALLOWED_CDN_HOSTS:
        raise ValueError(f"hôte non autorisé ({host}) ; CDN autorisés : {', '.join(sorted(ALLOWED_CDN_HOSTS))}")
    if parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError("URL CDN invalide")
    return url.strip()


async def install_library(
    store: AgentStore,
    project: str,
    name: str | None = None,
    url: str | None = None,
    filename: str | None = None,
    *,
    reader: Reader | None = None,
    libs_dir: Path = LIBS_DIR,
) -> dict:
    """Install a preinstalled web library or safely download one from an allowlisted public CDN."""
    if name and not url:
        key = name.strip().lower()
        key = ALIASES.get(key, key)
        if key in CATALOG:
            lib = CATALOG[key]
            installed = []
            for fname in lib.files:
                src = libs_dir / fname
                if src.is_file():
                    data = src.read_bytes()
                    dest = f"vendor/{fname}"
                    store.write_vendor(project, dest, data)
                    installed.append({"path": dest, "bytes": len(data)})
            if installed:
                return {
                    "installed": [item["path"] for item in installed],
                    "files": installed,
                    "source": "preinstalled",
                    "usage": lib.usage,
                    "note": "Bibliothèque copiée dans vendor/ : fonctionne hors ligne dans l'aperçu, les tests et le ZIP exporté.",
                }
        # Not preinstalled: resolve cleanly to jsDelivr npm CDN if valid npm package spec
        pkg = name.strip()
        if not re.fullmatch(r"(@[a-z0-9._-]+/)?[a-z0-9._-]+(@[a-zA-Z0-9._-]+)?(/[a-zA-Z0-9._/@-]+)?", pkg):
            raise ValueError(
                f"nom de bibliothèque invalide : {pkg!r}. "
                f"Préinstallées : {', '.join(sorted(CATALOG))}"
            )
        url = f"https://cdn.jsdelivr.net/npm/{pkg}"
        if not filename:
            base = pkg.split("@")[0].split("/")[-1] if not pkg.startswith("@") else pkg.split("/")[-1].split("@")[0]
            filename = _safe_filename(base if "." in base else f"{base}.min.js")

    if not url:
        return {
            "preinstalled": available_preinstalled(libs_dir),
            "allowed_cdns": sorted(ALLOWED_CDN_HOSTS),
        }

    safe_url = validate_cdn_url(url)
    own_reader = reader is None
    client = reader or Reader(timeout=15.0)
    try:
        page = await client.get(safe_url, max_bytes=VENDOR_FILE_LIMIT, kinds=ALLOWED_CONTENT_TYPES, reject_oversize=True)
    finally:
        if own_reader:
            await client.client.aclose()

    if page is None or not page.body:
        raise ValueError(
            f"téléchargement impossible depuis {safe_url} (introuvable, trop volumineux > 2 Mo ou type non autorisé). "
            f"Bibliothèques préinstallées disponibles hors ligne : {', '.join(sorted(CATALOG))}"
        )

    # Check final redirected host is still allowlisted
    validate_cdn_url(page.url)
    fname = _safe_filename(filename or page.url)
    dest = f"vendor/{fname}"
    store.write_vendor(project, dest, page.body)
    tag = f'<link rel="stylesheet" href="{dest}">' if dest.endswith(".css") else f'<script src="{dest}"></script>'
    return {
        "installed": [dest],
        "files": [{"path": dest, "bytes": len(page.body)}],
        "source": "cdn",
        "url": page.url,
        "usage": tag,
        "note": "Dépendance téléchargée en sécurité dans vendor/ : fonctionne hors ligne dans l'aperçu, les tests et le ZIP exporté.",
    }
