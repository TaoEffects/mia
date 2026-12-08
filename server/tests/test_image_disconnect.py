"""A Safari page can disappear while FLUX continues: do not lose the finished image."""
import asyncio
import io
import json

import pytest
from PIL import Image

from mia.chat import draw_answer, limited_response
from mia.images import DrawError


@pytest.mark.parametrize('outcome', ['success', 'failure', 'deleted'])
def test_image_producer_survives_disconnect_and_saves_its_final_state(app, tao, outcome):
    store = app.state.store
    chat = store.create_chat('u-tao', 'fixture')
    store.add_message(chat['id'], id='question', parent_id=None, role='user', content='un jardin')
    png = io.BytesIO()
    Image.new('RGB', (24, 16), 'green').save(png, 'PNG')

    async def run():
        gate = asyncio.Event()
        async def draw(*args, **kwargs):
            await gate.wait()
            if outcome == 'failure':
                raise DrawError('fictional error', 'image_failed')
            return png.getvalue()
        app.state.painter.draw = draw
        app.state.admission.take('u-tao')
        remote = []
        source = draw_answer(app.state, chat['id'], 'question', app.state.family.models['images'], 'u-tao', remote)
        response = limited_response(app.state, source, 'u-tao', remote, keep_running=True)
        start = json.loads((await anext(response))[6:])
        await anext(response)  # drawing status
        await response.aclose()  # a closed/suspended Safari page
        assert app.state.slot.busy and app.state.admission.counts['u-tao'] == 1
        saved = tao.get(f'/api/chats/{chat["id"]}').json()['messages'][-1]
        assert saved['generating'] is True and saved['status'] == 'partial'
        if outcome == 'deleted':
            store.delete_chat('u-tao', chat['id'])
        gate.set()
        for _ in range(200):
            if not app.state.tasks:
                break
            await asyncio.sleep(.01)
        assert not app.state.tasks and not app.state.slot.busy
        assert not app.state.active_drawings and not app.state.admission.counts
        return start['assistant_message_id']

    answer = asyncio.run(run())
    if outcome == 'deleted':
        assert not store.message_exists(answer) and store.drawings_of('u-tao') == []
    else:
        saved = tao.get(f'/api/chats/{chat["id"]}').json()['messages'][-1]
        assert not saved.get('generating')
        assert saved['status'] == ('done' if outcome == 'success' else 'error')
        if outcome == 'success':
            ref = saved['files'][0]
            assert ref['drawn'] and store.drawings_of('u-tao')[0]['id'] == ref['id']
            assert tao.get('/api/files/' + ref['id']).content == png.getvalue()
        else:
            assert 'fictional error' not in saved['content'] and not saved.get('files')


def test_old_interrupted_image_is_explained_without_rewriting_the_database(app, tao):
    store = app.state.store
    chat = store.create_chat('u-tao', 'fixture')
    store.add_message(chat['id'], id='q', parent_id=None, role='user', content='un jardin')
    store.add_message(chat['id'], id='a', parent_id='q', role='assistant', model='images', content='', status='partial')
    shown = tao.get(f'/api/chats/{chat["id"]}').json()['messages'][-1]
    assert shown['status'] == 'error' and 'n’a pas été enregistré' in shown['content']
    original = store.messages_of(chat['id'])[-1]
    assert original['status'] == 'partial' and original['content'] == ''
