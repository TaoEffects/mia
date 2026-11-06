"""Settings, read from MIA_* environment variables so the tests, the Mac and the PS5 run the same code."""
import os
from dataclasses import dataclass, field
from pathlib import Path


def default_family() -> Path:
    directory = Path(__file__).parent.parent
    private = directory / "famille.toml"
    return private if private.is_file() else directory / "famille.exemple.toml"


@dataclass(frozen=True)
class Settings:
    db_path: Path
    prompts_dir: Path | None = None  # None = prompts/ next to the database; private model instructions
    web_dir: Path | None = None  # built interface (web/dist); None = API only
    # Secure cookies only when every request arrives over HTTPS through a trusted proxy (Tailscale Serve).
    # On the home network Mia is plain HTTP, where a Secure cookie would never be sent back.
    secure_cookies: bool = False
    session_days: int = 365
    login_domain: str = ""  # empty: infer from the first configured family address
    family_path: Path = field(default_factory=default_family)
    llm: str = "fake"  # fake (simulated answers) or router (the PS5's models)
    router_url: str = "http://127.0.0.1:8080"  # llama.cpp router: model states and loading
    queue_url: str = "http://127.0.0.1:8081"  # waiting line in front of it: answers
    llm_key_file: str = "/srv/llm/api-key"
    searx_url: str = "http://127.0.0.1:8888"  # SearXNG on the PS5 (Internet search)
    image_url: str = "http://127.0.0.1:7861"  # ps5-image-server (FLUX drawings)
    # French paperwork (tool « demarches »): the official fiches (rebuilt weekly by ps5-fiches-sp) and the
    # demarches-skills cards, both kept on the PS5 by the old system; missing = the tool goes online instead.
    fiches_json: Path = Path("/srv/llm/open-webui/service-public/fiches.json")
    demarches_dir: Path = Path("/srv/llm/open-webui/demarches-skills/fr")
    companies_url: str = "https://recherche-entreprises.api.gouv.fr"  # official company directory (free, no key)
    ocr_engine: str = "glm-ocr"  # the router's preset that reads scans (tool « lire_document »)
    factures_registre: Path | None = None  # None = one per database: factures/<base>/registre.json next to it
    pdf_footer_file: Path | None = None  # private JSON list of footer lines; absent = fictional footer
    pdf_logo: Path = Path("/srv/mia-app/private/logo.jpg")
    pdf_font_dir: Path = Path("/usr/share/fonts/dejavu-sans-fonts")
    pdf_fallback_font: Path = Path("/usr/share/fonts/google-droid-sans-fonts/DroidSansFallbackFull.ttf")  # Japanese
    fake_delay: float = 0.02  # seconds between simulated words
    fake_load_delay: float = 0.0  # seconds to « load » a simulated model


def from_env() -> Settings:
    web = os.environ.get("MIA_WEB_DIR")
    return Settings(
        prompts_dir=Path(os.environ["MIA_PROMPTS_DIR"]) if "MIA_PROMPTS_DIR" in os.environ else None,
        login_domain=os.environ.get("MIA_LOGIN_DOMAIN", ""),
        pdf_footer_file=Path(os.environ.get("MIA_PDF_FOOTER_FILE", "/srv/mia-app/private/footer.json")),
        db_path=Path(os.environ.get("MIA_DB", "data/mia.db")),
        web_dir=Path(web) if web else None,
        factures_registre=Path(os.environ["MIA_FACTURES_REGISTRE"]) if "MIA_FACTURES_REGISTRE" in os.environ else None,
        pdf_logo=Path(os.environ.get("MIA_PDF_LOGO", "/srv/mia-app/private/logo.jpg")),
        pdf_font_dir=Path(os.environ.get("MIA_PDF_FONT_DIR", "/usr/share/fonts/dejavu-sans-fonts")),
        pdf_fallback_font=Path(os.environ.get("MIA_PDF_FALLBACK_FONT",
                                              "/usr/share/fonts/google-droid-sans-fonts/DroidSansFallbackFull.ttf")),
        secure_cookies=os.environ.get("MIA_SECURE_COOKIES") == "1",
        llm=os.environ.get("MIA_LLM", "fake"),
        fake_delay=float(os.environ.get("MIA_FAKE_DELAY", "0.02")),
        fake_load_delay=float(os.environ.get("MIA_FAKE_LOAD_DELAY", "0")),
        router_url=os.environ.get("MIA_ROUTER_URL", "http://127.0.0.1:8080"),
        queue_url=os.environ.get("MIA_QUEUE_URL", "http://127.0.0.1:8081"),
        llm_key_file=os.environ.get("MIA_LLM_KEY_FILE", "/srv/llm/api-key"),
        searx_url=os.environ.get("MIA_SEARX_URL", "http://127.0.0.1:8888"),
        image_url=os.environ.get("MIA_IMAGE_URL", "http://127.0.0.1:7861"),
        ocr_engine=os.environ.get("MIA_OCR_ENGINE", "glm-ocr"),
        fiches_json=Path(os.environ.get("MIA_FICHES_JSON", "/srv/llm/open-webui/service-public/fiches.json")),
        demarches_dir=Path(os.environ.get("MIA_DEMARCHES_DIR", "/srv/llm/open-webui/demarches-skills/fr")),
        **({"family_path": Path(os.environ["MIA_FAMILY"])} if "MIA_FAMILY" in os.environ else {}),
    )
