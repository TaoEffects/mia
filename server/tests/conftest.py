from pathlib import Path
import bcrypt
import pytest
from fastapi.testclient import TestClient

from mia.config import Settings
from mia.main import create_app
from mia.web import Source


class FakePainter:
    """Tests never touch the GPU: draws a small PNG and keeps what it was asked."""

    def __init__(self):
        self.calls: list[tuple[str, int]] = []
        self.sizes: list[tuple[int, int] | None] = []  # the size asked of FLUX (None: the image server picks)

    async def draw(self, prompt: str, refs: list[str], task_id: str | None = None,
                   size: tuple[int, int] | None = None) -> bytes:
        import io

        from PIL import Image
        self.calls.append((prompt, len(refs)))
        self.sizes.append(size)
        out = io.BytesIO()
        Image.new("RGB", (64, 64), (90, 160, 220)).save(out, "PNG")
        return out.getvalue()


class FakeSearcher:
    """Tests never touch the network: two fixed results per search, and the queries are kept."""

    def __init__(self):
        self.queries: list[tuple[str, str]] = []
        self.image_queries: list[tuple[str, str]] = []

    async def images(self, query: str, language: str = "fr") -> list[dict]:
        self.image_queries.append((query, language))
        return [{"title": "Maison à Quimperlé", "url": "https://annonce.example/1",
                 "img_src": "https://annonce.example/photo.jpg"}]

    async def search(self, query: str, language: str = "fr") -> list[Source]:
        self.queries.append((query, language))
        return [Source("Météo Toulouse", "https://meteo.example/toulouse", "Demain : soleil, 18 °C."),
                Source("Prévisions", "https://previsions.example/31", "Ciel dégagé, vent faible.")]

# Test accounts only (generated here, never real passwords).
PEOPLE = {
    "rose": ("u-rose", "Rose", "user", "fr-FR", "mdp-de-test-rose"),
    "lina": ("u-lina", "Lina", "user", "ja-JP", "mdp-de-test-lina"),
    "tao": ("u-tao", "Tao", "admin", "fr-FR", "mdp-de-test-tao"),
}


@pytest.fixture
def app(tmp_path):
    app = create_app(Settings(family_path=Path(__file__).with_name("famille.test.toml"), login_domain="example.org", db_path=tmp_path / "mia.db", fake_delay=0))
    app.state.searcher = FakeSearcher()
    app.state.painter = FakePainter()
    for login, (id, name, role, locale, password) in PEOPLE.items():
        app.state.store.upsert_user(id=id, email=f"{login}@example.org", name=name, role=role, locale=locale,
                                    password_hash=bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode())
    return app


def signed_in(app, login: str) -> TestClient:
    client = TestClient(app, headers={"X-Mia": "1"})
    r = client.post("/api/login", json={"login": login, "password": PEOPLE[login][4]})
    assert r.status_code == 200, r.text
    return client


@pytest.fixture
def rose(app):
    return signed_in(app, "rose")


@pytest.fixture
def lina(app):
    return signed_in(app, "lina")


@pytest.fixture
def tao(app):
    return signed_in(app, "tao")
