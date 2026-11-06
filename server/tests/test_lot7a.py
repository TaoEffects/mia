"""PWA HTTP headers and MIME types; synthetic static build, no socket and no PS5."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mia.config import Settings
from mia.main import create_app

PUBLIC = Path(__file__).resolve().parents[2] / 'web' / 'public'


@pytest.fixture
def web(tmp_path):
    directory = tmp_path / 'web'
    directory.mkdir()
    (directory / 'assets').mkdir()
    (directory / 'index.html').write_text('<!doctype html><title>Mia</title>')
    for name in ('index-Abc_1234.js', 'index-Abc-1234.css', 'font-Abcd1234.woff2', 'plain.js'):
        (directory / 'assets' / name).write_bytes(b'public build asset')
    (directory / 'sw.js').write_text('// public worker')
    for name in ('manifest.webmanifest', 'sw-policy.js', 'offline.html', 'offline.css'):
        (directory / name).write_bytes((PUBLIC / name).read_bytes())
    (directory / 'icons').mkdir()
    (directory / 'icons' / 'mia-180.png').write_bytes((PUBLIC / 'icons' / 'mia-180.png').read_bytes())
    return TestClient(create_app(Settings(family_path=Path(__file__).with_name("famille.test.toml"), login_domain="example.org", db_path=tmp_path / 'mia.db', web_dir=directory)))


def test_manifest_mime_and_installation(web):
    r = web.get('/manifest.webmanifest')
    assert r.status_code == 200
    assert r.headers['content-type'] == 'application/manifest+json'
    assert r.headers['cache-control'] == 'no-cache'
    assert r.json()['name'] == 'Mia'
    assert r.json()['display'] == 'standalone'
    assert any(icon['purpose'] == 'maskable' for icon in r.json()['icons'])


@pytest.mark.parametrize('path,mime', [('/sw.js', 'text/javascript'), ('/sw-policy.js', 'text/javascript'),
                                      ('/', 'text/html'), ('/index.html', 'text/html'),
                                      ('/offline.html', 'text/html'), ('/offline.css', 'text/css'),
                                      ('/icons/mia-180.png', 'image/png')])
def test_mutable_public_files_revalidate_and_keep_correct_mime(web, path, mime):
    r = web.get(path)
    assert r.status_code == 200
    assert r.headers['content-type'].split(';')[0] == mime
    assert r.headers['cache-control'] == 'no-cache'
    head = web.head(path)
    assert head.headers['cache-control'] == 'no-cache'
    assert head.headers['content-type'] == r.headers['content-type']
    assert not head.content
    conditional = web.get(path, headers={'If-None-Match': r.headers['etag']})
    assert conditional.status_code == 304
    assert conditional.headers['cache-control'] == 'no-cache'


@pytest.mark.parametrize('path', ['/assets/index-Abc_1234.js', '/assets/index-Abc-1234.css',
                                  '/assets/font-Abcd1234.woff2'])
def test_only_fingerprinted_build_assets_are_immutable(web, path):
    r = web.get(path)
    assert r.status_code == 200
    assert r.headers['cache-control'] == 'public, max-age=31536000, immutable'
    conditional = web.get(path, headers={'If-None-Match': r.headers['etag']})
    assert conditional.status_code == 304
    assert conditional.headers['cache-control'] == r.headers['cache-control']
    assert web.get('/assets/plain.js').headers['cache-control'] == 'no-cache'


def test_csp_only_adds_self_manifest_and_worker(web):
    for path in ['/', '/sw.js', '/manifest.webmanifest', '/api/health']:
        r = web.get(path)
        assert r.headers['content-security-policy'] == (
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "frame-ancestors 'none'; manifest-src 'self'; worker-src 'self'")
        assert r.headers['x-content-type-options'] == 'nosniff'
        assert r.headers['referrer-policy'] == 'same-origin'


def test_static_mount_does_not_serve_missing_private_or_api_paths(web):
    for path in ['/api/files/secret.pdf', '/api/chats', '/api/assets/private-Abcd1234.png',
                 '/missing-Abcd1234.png', '/assets/missing-Abcd1234.js']:
        r = web.get(path)
        assert r.status_code in (401, 404)
        assert 'immutable' not in r.headers.get('cache-control', '')
        assert not r.headers['content-type'].startswith('text/html')
    assert web.get('/api/health').json() == {'stop': 'waits'}
