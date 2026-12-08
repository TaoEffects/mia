"""Export without private configuration; no service or real account is used."""
import json
from pathlib import Path

import bcrypt
from fastapi.testclient import TestClient

from mia import config
from mia.config import Settings
from mia.family import Family
from mia.main import create_app
from mia.tools.devis import FOOTER, footer_lines

EXAMPLE = Path(__file__).parents[1] / 'famille.exemple.toml'


def test_example_startup_and_short_login(tmp_path):
    app = create_app(Settings(db_path=tmp_path / 'demo.db', family_path=EXAMPLE))
    app.state.store.upsert_user(id='demo', email='elio@example.org', name='Elio', role='admin',
                               password_hash=bcrypt.hashpw(b'test-only', bcrypt.gensalt(4)).decode())
    with TestClient(app, headers={'X-Mia': '1'}) as client:
        response = client.post('/api/login', json={'login': 'elio', 'password': 'test-only'})
        assert response.status_code == 200
        assert response.json()['hello'] == ['bonjour']
        assert client.get('/api/settings').json()['menu'][0]['id'] == 'mia-ou'


def test_private_family_preferred_then_example_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(config, '__file__', str(tmp_path / 'mia' / 'config.py'))
    assert config.default_family() == tmp_path / 'famille.exemple.toml'
    (tmp_path / 'famille.toml').touch()
    assert config.default_family() == tmp_path / 'famille.toml'
    monkeypatch.setenv('MIA_FAMILY', str(EXAMPLE))
    monkeypatch.setenv('MIA_LOGIN_DOMAIN', 'example.org')
    monkeypatch.setenv('MIA_PDF_FOOTER_FILE', str(tmp_path / 'issuer.json'))
    settings = config.from_env()
    assert settings.family_path == EXAMPLE
    assert settings.login_domain == 'example.org'
    assert settings.pdf_footer_file == tmp_path / 'issuer.json'


def test_private_invoice_footer_is_explicit_and_validated(tmp_path):
    import pytest

    assert footer_lines(None) == FOOTER
    path = tmp_path / 'issuer.json'
    path.write_text(json.dumps(['Entreprise Exemple', 'contact@example.org']))
    assert footer_lines(path) == ['Entreprise Exemple', 'contact@example.org']
    for value in ({'contact': 'example.org'}, [], [42]):
        path.write_text(json.dumps(value))
        with pytest.raises(ValueError):
            footer_lines(path)


def test_example_family_loads_all_presets():
    family = Family.load(EXAMPLE)
    assert len(family.models) == 6
    assert len(family._people) == 4
    assert all(email.endswith('@example.org') for email in family._people)
