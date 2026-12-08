import asyncio
import json

import httpx

from mia.chat import answer, draw_answer, limited_response
from mia.images import DrawError
from mia.llm import Piece


def test_text_continues_after_disconnect_with_visible_prefix_then_completes(app, tao, aina):
    store = app.state.store
    chat = store.create_chat('u-tao', 'fixture')
    store.add_message(chat['id'], id='question', parent_id=None, role='user', content='question')
    async def run():
        gate = asyncio.Event()
        async def stream(*args):
            yield Piece('text', 'bonjour ')
            await gate.wait()
            yield Piece('text', 'le monde')
        app.state.backend.stream = stream
        app.state.admission.take('u-tao')
        source = answer(app.state, chat['id'], 'question', app.state.family.models['mia-ou'], {})
        response = limited_response(app.state, source, 'u-tao', keep_running=True, chat_id=chat['id'], request_id='request')
        while json.loads((await anext(response))[6:])['type'] != 'delta': pass
        await response.aclose()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver', cookies=dict(tao.cookies), headers={'X-Mia':'1'}) as client:
            shown = (await client.get('/api/chats/' + chat['id'])).json()['messages'][-1]
            assert shown['generating'] and shown['generation_kind'] == 'text' and shown['content'] == 'bonjour '
            forbidden = await client.post('/api/chats/' + chat['id'] + '/stop', json={}, cookies=dict(aina.cookies))
            assert forbidden.status_code == 404 and app.state.slot.busy
            gate.set()
            for _ in range(200):
                if not app.state.tasks: break
                await asyncio.sleep(.01)
            final = (await client.get('/api/chats/' + chat['id'])).json()['messages'][-1]
            assert final['status'] == 'done' and final['content'] == 'bonjour le monde' and not final.get('generating')
        assert not app.state.slot.busy and not app.state.admission.counts
        assert not app.state.responses.jobs and not app.state.answer_views
    asyncio.run(run())


def test_explicit_stop_cancels_text_and_keeps_its_partial_answer(app, tao):
    store = app.state.store
    chat = store.create_chat('u-tao', 'fixture')
    store.add_message(chat['id'], id='question', parent_id=None, role='user', content='question')
    async def run():
        stopped = asyncio.Event()
        async def stream(*args):
            try:
                yield Piece('text', 'début de réponse')
                await asyncio.Event().wait()
            finally: stopped.set()
        app.state.backend.stream = stream
        app.state.admission.take('u-tao')
        source = answer(app.state, chat['id'], 'question', app.state.family.models['mia-ou'], {})
        response = limited_response(app.state, source, 'u-tao', keep_running=True, chat_id=chat['id'], request_id='request')
        while json.loads((await anext(response))[6:])['type'] != 'delta': pass
        await response.aclose()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver', cookies=dict(tao.cookies), headers={'X-Mia':'1'}) as client:
            assert (await client.post('/api/chats/' + chat['id'] + '/stop', json={})).status_code == 200
            await asyncio.wait_for(stopped.wait(), 2)
            await asyncio.sleep(.01)
            shown = (await client.get('/api/chats/' + chat['id'])).json()['messages'][-1]
            assert shown['status'] == 'partial' and shown['content'] == 'début de réponse' and not shown.get('generating')
        assert not app.state.tasks and not app.state.slot.busy and not app.state.admission.counts
    asyncio.run(run())


def test_stop_can_arrive_before_the_request_is_registered(app, tao):
    store = app.state.store
    chat = store.create_chat('u-tao', 'fixture')
    store.add_message(chat['id'], id='question', parent_id=None, role='user', content='question')
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver', cookies=dict(tao.cookies), headers={'X-Mia':'1'}) as client:
            assert (await client.post('/api/chats/' + chat['id'] + '/stop', json={'request_id':'early'})).status_code == 200
        app.state.admission.take('u-tao')
        async def source():
            raise AssertionError('a stopped request must not begin')
            yield ''
        response = limited_response(app.state, source(), 'u-tao', keep_running=True, chat_id=chat['id'], request_id='early')
        assert [event async for event in response] == []
        assert not app.state.admission.counts and not app.state.responses.jobs
    asyncio.run(run())


def test_explicit_image_stop_targets_its_task_and_keeps_gpu_reserved_until_exit(app, tao):
    store = app.state.store
    chat = store.create_chat('u-tao', 'fixture')
    store.add_message(chat['id'], id='question', parent_id=None, role='user', content='un jardin')
    async def run():
        exited, cancelled = asyncio.Event(), asyncio.Event()
        seen = {}
        class Painter:
            async def draw(self, prompt, refs, task_id, **kwargs):
                seen['drawing'] = task_id
                await exited.wait()
                raise DrawError('cancelled')
            async def cancel(self, task_id):
                seen['cancelled'] = task_id;cancelled.set();return 'cancelling'
        app.state.painter = Painter()
        app.state.admission.take('u-tao')
        remote=[]
        source=draw_answer(app.state,chat['id'],'question',app.state.family.models['images'],'u-tao',remote)
        response=limited_response(app.state,source,'u-tao',remote,keep_running=True,chat_id=chat['id'],request_id='image')
        await anext(response);await anext(response);await response.aclose()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver',cookies=dict(tao.cookies),headers={'X-Mia':'1'}) as client:
            assert (await client.post('/api/chats/'+chat['id']+'/stop',json={})).status_code==200
            await asyncio.wait_for(cancelled.wait(),2)
            assert seen['drawing']==seen['cancelled']
            assert app.state.slot.busy and app.state.admission.counts['u-tao']==1
            exited.set()
            for _ in range(200):
                if not app.state.tasks:break
                await asyncio.sleep(.01)
        assert not app.state.tasks and not app.state.slot.busy and not app.state.admission.counts
        assert store.drawings_of('u-tao')==[]
    asyncio.run(run())
