"""Lot 14: fictional instructions only, stored under pytest's temporary directory."""
import copy
import json
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from mia.config import Settings, from_env
from mia.family import Family
from mia.main import create_app
from mia import prompts
from mia.llm import Piece

SECRET = 'FICTIONAL-PRIVATE-GARDEN-NOTES {{WHO}} ' + 'plants ' * 3000


def data():
    with Path(__file__).with_name('famille.test.toml').open('rb') as f:
        config = tomllib.load(f)
    config['models']['personal'] = {**config['models']['mao'], 'prompt_file': 'garden.md', 'temperature': 0.35}
    config['people']['tao@example.org']['extra_models'].append('personal')
    return config


def family(tmp_path):
    directory = tmp_path / 'prompts'
    directory.mkdir()
    (directory / 'garden.md').write_text(SECRET, encoding='utf-8')
    return Family(data(), directory)


@pytest.mark.parametrize('filename', ['../garden.md', 'nested/../../garden.md', '/tmp/garden.md'])
def test_escape_refused(tmp_path, filename):
    config = data()
    config['models']['personal']['prompt_file'] = filename
    with pytest.raises(ValueError, match='prompt_file'):
        Family(config, tmp_path / 'prompts')


def test_symlink_escape_refused_before_read(tmp_path):
    directory = tmp_path / 'prompts'
    directory.mkdir()
    (directory / 'garden.md').symlink_to(tmp_path / 'outside.md')
    with pytest.raises(ValueError, match='outside private directory'):
        Family(data(), directory)


def test_missing_hidden_and_warning_without_private_path(tmp_path, caplog):
    config = data()
    config['people']['tao@example.org']['models'] = ['personal', 'mao']
    f = Family(config, tmp_path / 'missing-private-dir')
    assert f.person('tao@example.org').models == ('mao',)
    assert 'personal' not in f.person('tao@example.org').extra_models
    assert 'personal' in caplog.text and 'unavailable' in caplog.text
    assert 'garden.md' not in caplog.text and str(tmp_path) not in caplog.text


@pytest.mark.parametrize('value', [-0.1, 2.1, float('nan'), float('inf'), True, '0.5'])
def test_invalid_temperature(tmp_path, value):
    config = data()
    config['models']['personal'].pop('prompt_file')
    config['models']['personal']['temperature'] = value
    with pytest.raises(ValueError, match='temperature'):
        Family(config, tmp_path)


def test_default_and_configured_prompt_directory(tmp_path, monkeypatch):
    config = tmp_path / 'family.toml'
    config.write_text('[models.personal]\nname="garden"\nengine="fake"\nprompt_file="garden.md"\n'
                      '[defaults]\nmodels=["personal"]\n')
    directory = tmp_path / 'prompts'
    directory.mkdir()
    (directory / 'garden.md').write_text(SECRET)
    app = create_app(Settings(db_path=tmp_path / 'test.db', family_path=config))
    assert app.state.family.models['personal'].personal_prompt == SECRET.strip()
    other = tmp_path / 'custom'
    directory.rename(other)
    monkeypatch.setenv('MIA_PROMPTS_DIR', str(other))
    assert from_env().prompts_dir == other
    app = create_app(Settings(db_path=tmp_path / 'test.db', family_path=config, prompts_dir=other))
    assert app.state.family.models['personal'].personal_prompt == SECRET.strip()


@pytest.mark.parametrize('locale', ['fr-FR', 'ja-JP'])
def test_private_text_added_only_to_its_model_without_template_substitution(tmp_path, locale):
    f = family(tmp_path)
    model = f.models['personal']
    normal = prompts.build('fictional', 'Demo', locale, f.models['mao'], tools=('internet',))
    personal = prompts.build('fictional', 'Demo', locale, model, tools=('internet',))
    assert SECRET.strip() in personal and SECRET.strip() not in normal
    assert '{{WHO}}' in personal
    # Common and tool rules are still present after the private supplement.
    common = prompts.build('fictional', 'Demo', locale, replace(model, personal_prompt=''), tools=('internet',))
    assert personal.endswith(common)
    assert SECRET.strip() not in repr(model)


def test_http_privacy_rights_and_generation_only_for_selected_model(tmp_path, app, tao, aina, caplog):
    app.state.family = family(tmp_path)
    assert tao.put('/api/settings', json={'extra_models': {'personal': True}}).status_code == 200
    seen = []
    original = app.state.backend.stream
    def capture(messages, model, options):
        seen.append((copy.deepcopy(messages), model.id, options.copy()))
        return original(messages, model, options)
    app.state.backend.stream = capture
    for client in [tao, aina]:
        for path in ['/api/me', '/api/settings', '/api/models']:
            response = client.get(path)
            assert response.status_code == 200
            assert 'FICTIONAL-PRIVATE' not in response.text and 'garden.md' not in response.text
            assert 'personal_prompt' not in response.text and 'prompt_file' not in response.text
    assert 'personal' in [m['id'] for m in tao.get('/api/models').json()]
    assert 'personal' not in aina.get('/api/settings').text
    assert aina.put('/api/settings', json={'model': 'personal'}).status_code == 403
    assert aina.put('/api/settings', json={'extra_models': {'personal': True}}).status_code == 403
    assert aina.post('/api/models/personal/load').status_code == 404
    chat = aina.post('/api/chats', json={}).json()['id']
    assert aina.post(f'/api/chats/{chat}/messages', json={'content': 'hello', 'model': 'personal'}).status_code == 403
    chat = tao.post('/api/chats', json={}).json()['id']
    for model in ['personal', 'mao']:
        response = tao.post(f'/api/chats/{chat}/messages', json={'content': 'hello', 'model': model})
        assert '"type": "done"' in response.text
        assert 'FICTIONAL-PRIVATE' not in response.text
    assert SECRET.strip() in seen[0][0][0]['content']
    assert seen[0][2]['temperature'] == 0.35
    assert SECRET.strip() not in json.dumps(seen[1][0], ensure_ascii=False)
    assert 'temperature' not in seen[1][2]
    assert 'FICTIONAL-PRIVATE' not in tao.get(f'/api/chats/{chat}').text
    assert 'FICTIONAL-PRIVATE' not in caplog.text
    assert tao.get('/api/chats').status_code == 200


def test_backend_exception_does_not_echo_private_prompt(tmp_path, app, tao, caplog):
    app.state.family = family(tmp_path)
    assert tao.put('/api/settings', json={'extra_models': {'personal': True}}).status_code == 200
    async def broken(*args):
        raise RuntimeError(SECRET)
        yield Piece('text', '')
    app.state.backend.stream = broken
    chat = tao.post('/api/chats', json={}).json()['id']
    response = tao.post(f'/api/chats/{chat}/messages', json={'content': 'hello', 'model': 'personal'})
    assert 'model error' in response.text
    assert 'FICTIONAL-PRIVATE' not in response.text + caplog.text + tao.get(f'/api/chats/{chat}').text


def test_missing_model_is_hidden_by_http(tmp_path, app, tao):
    app.state.family = Family(data(), tmp_path)
    for path in ['/api/settings', '/api/models']:
        assert 'personal' not in tao.get(path).text
    assert tao.put('/api/settings', json={'model': 'personal'}).status_code == 403
    assert tao.post('/api/models/personal/load').status_code == 404


def test_upstream_error_body_never_reaches_exception_or_logs(tmp_path, caplog):
    import asyncio
    import httpx
    from mia.router import RouterBackend

    async def run():
        backend = RouterBackend('http://router', 'http://queue', 'test-key',
                                transport=httpx.MockTransport(lambda _: httpx.Response(500, text=SECRET)))
        try:
            with pytest.raises(RuntimeError, match='model error 500') as error:
                async for _ in backend.stream([{'role': 'system', 'content': SECRET}], family(tmp_path).models['personal'], {}):
                    pass
            assert 'FICTIONAL-PRIVATE' not in str(error.value) + caplog.text
        finally:
            await backend._queue.aclose()
            await backend._router.aclose()
    asyncio.run(run())
