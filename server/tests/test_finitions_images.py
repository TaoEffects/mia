"""Local regressions: real upload parser, fake FLUX, complete API request and saved answer."""
import asyncio
import io
import json

import httpx
import pytest
from PIL import Image

from mia import files, images
from mia.images import Painter, DrawError


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]


@pytest.mark.parametrize('shape,orientation,asked,expected', [
    ((120, 240), None, 'retouche cette photo en 1080p', (1080, 1920)),
    ((240, 120), None, 'retouche cette photo en 1080p', (1920, 1080)),
    ((240, 120), 6, 'retouche cette photo en 1080p', (1080, 1920)),
    ((120, 240), None, 'retouche cette photo en 1080p en paysage', (1920, 1080)),
    ((240, 120), None, 'retouche cette photo en 1080p vertical', (1080, 1920)),
    ((120, 240), None, 'retouche cette photo', (120, 240)),
])
def test_photo_shape_through_upload_and_drawing(app, tao, shape, orientation, asked, expected):
    out = io.BytesIO()
    exif = Image.Exif()
    if orientation:
        exif[274] = orientation
    Image.new('RGB', shape).save(out, 'JPEG', exif=exif)
    photo = tao.post('/api/files', content=out.getvalue(), headers={'Content-Type': 'image/jpeg'}).json()
    cid = tao.post('/api/chats', json={}).json()['id']
    result = events(tao.post(f'/api/chats/{cid}/messages', json={
        'model': 'images', 'content': asked, 'files': [photo['id']]}))
    assert result[-1]['type'] == 'done'
    assert result[1]['code'] == 'retouching'
    assert app.state.painter.calls[-1][1] == 1
    fid = next(e for e in result if e['type'] == 'files')['items'][0]['id']
    with Image.open(io.BytesIO(tao.get(f'/api/files/{fid}').content)) as img:
        assert img.size == expected


@pytest.mark.parametrize('status,code', [(429, 'server_busy'), (503, 'server_busy'), (502, 'image_unavailable'), (500, 'image_failed')])
def test_image_server_failure_codes(status, code):
    painter = Painter('http://images', transport=httpx.MockTransport(lambda _: httpx.Response(status, json={'error': 'private trace'})))
    with pytest.raises(DrawError) as exc:
        asyncio.run(painter.draw('x', [], 'task'))
    assert exc.value.code == code


def test_connection_failure_is_unavailable():
    def offline(request):
        raise httpx.ConnectError('offline', request=request)
    painter = Painter('http://images', transport=httpx.MockTransport(offline))
    with pytest.raises(DrawError) as exc:
        asyncio.run(painter.draw('x', [], 'task'))
    assert exc.value.code == 'image_unavailable'


@pytest.mark.parametrize('login,lang', [('tao', 'fr'), ('aina', 'ja')])
def test_localized_image_failure_is_saved(app, tao, aina, login, lang):
    async def broken(*args, **kwargs):
        raise DrawError('private technical error', 'image_unavailable')
    app.state.painter.draw = broken
    client = tao if login == 'tao' else aina
    cid = client.post('/api/chats', json={}).json()['id']
    result = events(client.post(f'/api/chats/{cid}/messages', json={'model': 'images', 'content': 'un chat'}))
    assert result[-1] == {'type': 'error', 'code': 'image_unavailable', 'message': images.error_message('image_unavailable', lang)}
    saved = client.get(f'/api/chats/{cid}').json()['messages'][-1]
    assert saved['content'] == result[-1]['message'] and saved['status'] == 'error'
    assert 'private technical' not in saved['content'] and not app.state.slot.busy


@pytest.mark.parametrize('route,method', [('/api/files', 'POST'), ('/api/settings/photo', 'PUT')])
def test_parser_reports_pixel_limit_without_decoding(tao, route, method):
    # A PNG header with >50 Mpx: checked before decoding its very small compressed body.
    import struct
    import zlib
    out = io.BytesIO()
    Image.new('RGB', (1, 1)).save(out, 'PNG')
    data = bytearray(out.getvalue())
    data[16:24] = struct.pack('>II', 10000, 6000)
    data[29:33] = struct.pack('>I', zlib.crc32(data[12:29]))
    r = tao.request(method, route, content=bytes(data), headers={'Content-Type': 'image/png'})
    assert r.status_code == 400 and r.json()['detail'] == 'too_many_pixels'


def test_invalid_file_and_refused_type_are_distinct(tao):
    r = tao.post('/api/files', content=b'broken', headers={'Content-Type': 'image/jpeg'})
    assert r.status_code == 400 and r.json()['detail'] == 'file_invalid'
    r = tao.post('/api/files', content=b'heic', headers={'Content-Type': 'image/heic'})
    assert r.status_code == 415 and r.json()['detail'] == 'file_type_refused'


def test_real_48_megapixel_jpeg_is_accepted(tao):
    out = io.BytesIO()
    with Image.new('RGB', (8000, 6000)) as img:
        img.save(out, 'JPEG')
    r = tao.post('/api/files', content=out.getvalue(), headers={'Content-Type': 'image/jpeg'})
    assert r.status_code == 200 and r.json()['kind'] == 'photo'


@pytest.mark.parametrize('route,method', [('/api/files', 'POST'), ('/api/settings/photo', 'PUT')])
def test_iphone_mpf_jpeg_is_a_valid_photo(tao, route, method):
    out = io.BytesIO()
    Image.new('RGB', (120, 80), 'blue').save(
        out, 'MPO', save_all=True, append_images=[Image.new('RGB', (60, 40), 'gray')])
    data = out.getvalue()
    with Image.open(io.BytesIO(data)) as photo:
        assert photo.format == 'MPO' and photo.n_frames == 2
    response = tao.request(method, route, content=data, headers={'Content-Type': 'image/jpeg'})
    assert response.status_code == 200
    # Allowing MPO as JPEG must not admit a PNG pretending to be JPEG.
    png = io.BytesIO()
    Image.new('RGB', (12, 8)).save(png, 'PNG')
    assert tao.request(method, route, content=png.getvalue(), headers={'Content-Type': 'image/jpeg'}).status_code == 400
