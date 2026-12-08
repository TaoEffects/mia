"""Lot 5a: files and photos in a conversation."""
import base64
import io
import json

from fastapi.testclient import TestClient
from PIL import Image

from mia import files


def png(width=40, height=30, color=(200, 30, 30)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), color).save(out, "PNG")
    return out.getvalue()


def pdf(text: str) -> bytes:
    stream = f"BT /F1 18 Tf 20 100 Td ({text}) Tj ET".encode()
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 144]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
               b"<</Length %d>>stream\n" % len(stream) + stream + b"\nendstream",
               b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    body, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj" % i + obj + b"endobj\n"
    xref = len(body)
    body += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return body + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % xref


def upload(client, content: bytes, mime: str, name="fichier"):
    return client.post("/api/files", content=content, headers={"Content-Type": mime, "X-File-Name": name})


def send(client, content, files_, model="mia-ou"):
    chat = client.post("/api/chats", json={}).json()
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": content, "model": model, "files": files_})
    return chat["id"], r


def spy(app):
    seen = []
    real = app.state.backend.stream
    app.state.backend.stream = lambda m, model, o: seen.append(m) or real(m, model, o)
    return seen


# ---------------------------------------------------------------- upload and download

def test_a_photo_belongs_to_its_sender(app, aina, zaza):
    r = upload(aina, png(), "image/png", "chat.png")
    assert r.status_code == 200 and r.json()["kind"] == "photo" and r.json()["name"] == "chat.png"
    file_id = r.json()["id"]
    got = aina.get(f"/api/files/{file_id}")
    assert got.status_code == 200 and got.headers["content-type"] == "image/png" and got.content == png()
    assert got.headers["content-disposition"].startswith("inline")
    assert zaza.get(f"/api/files/{file_id}").status_code == 404  # someone else's file
    assert TestClient(app).get(f"/api/files/{file_id}").status_code == 401  # not signed in


def test_uploads_need_the_x_mia_header(app, aina):
    from mia.auth import COOKIE
    bare = TestClient(app, cookies={COOKIE: aina.cookies[COOKIE]})
    assert bare.post("/api/files", content=png(), headers={"Content-Type": "image/png"}).status_code == 403


def test_content_must_match_its_type(aina):
    assert upload(aina, b"<script>alert(1)</script>", "image/png").status_code == 400  # not an image
    assert upload(aina, b"hello", "application/pdf").status_code == 400  # not a PDF
    assert upload(aina, b"\xff\xfe\x00bad", "text/plain").status_code == 400  # not UTF-8
    assert upload(aina, b"<html></html>", "text/html").status_code == 415  # type not accepted
    assert upload(aina, b"x" * (files.MAX_BYTES + 1), "image/png").status_code == 413


def test_documents_are_downloaded_never_displayed(aina):
    file_id = upload(aina, "bonjour".encode(), "text/plain", "note.txt").json()["id"]
    got = aina.get(f"/api/files/{file_id}")
    assert got.headers["content-disposition"].startswith("attachment") and got.text == "bonjour"


def test_a_file_name_is_only_a_label(app, aina):
    r = upload(aina, "x".encode(), "text/plain", "..%2F..%2Fetc%2Fpasswd")
    assert r.status_code == 200 and r.json()["name"] == "../../etc/passwd"
    stored = list((files.folder(app.state.store) / "u-aina").iterdir())
    assert {p.name for p in stored} == {r.json()["id"], r.json()["id"] + ".txt"}  # kept under its id


def test_switched_off_features_refuse_uploads(zaza):
    zaza.put("/api/settings", json={"features": {"photos": False}})
    assert upload(zaza, png(), "image/png").status_code == 403
    assert upload(zaza, "x".encode(), "text/plain").status_code == 200  # documents still on
    zaza.put("/api/settings", json={"features": {"files": False}})
    assert upload(zaza, "x".encode(), "text/plain").status_code == 403


# ---------------------------------------------------------------- what the model gets

def test_a_photo_is_shown_to_a_model_that_can_see(app, aina):
    seen = spy(app)
    file_id = upload(aina, png(3000, 2000), "image/png", "grand.png").json()["id"]
    chat_id, r = send(aina, "c'est quoi ?", [file_id])
    assert r.status_code == 200
    last = seen[0][-1]["content"]
    assert last[0] == {"type": "text", "text": "c'est quoi ?"}
    url = last[1]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    img = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    assert img.format == "JPEG" and max(img.size) == files.IMAGE_SIDE  # shrunk
    events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
    assert "[1 photo(s)]" in "".join(e.get("text", "") for e in events)
    saved = aina.get(f"/api/chats/{chat_id}").json()["messages"]
    assert saved[0]["files"] == [{"id": file_id, "name": "grand.png", "kind": "photo", "mime": "image/png"}]
    # next message: the old photo is only named (the context stays small)
    aina.post(f"/api/chats/{chat_id}/messages", json={"content": "et sinon ?", "model": "mia-ou"})
    assert seen[1][1]["content"] == "c'est quoi ?\n\n[送られた写真：grand.png]"


def test_documents_are_read_for_the_model(app, aina):
    seen = spy(app)
    pdf_id = upload(aina, pdf("Facture 42 euros"), "application/pdf", "facture.pdf").json()["id"]
    txt_id = upload(aina, "Liste : pain, lait".encode(), "text/plain", "courses.txt").json()["id"]
    _, r = send(aina, "résume", [pdf_id, txt_id])
    assert r.status_code == 200
    text = seen[0][-1]["content"]
    assert "[ドキュメント「facture.pdf」]\nFacture 42 euros" in text
    assert "[ドキュメント「courses.txt」]\nListe : pain, lait" in text


def test_a_scan_without_text_is_said_unreadable(app, tao):
    seen = spy(app)
    blank = pdf("")
    file_id = upload(tao, blank, "application/pdf", "scan.pdf").json()["id"]
    send(tao, "lis ça", [file_id])
    assert "PDF sans texte lisible" in seen[0][-1]["content"]


def test_photos_are_refused_to_a_model_that_cannot_see(aina):
    file_id = upload(aina, png(), "image/png").json()["id"]
    _, r = send(aina, "x", [file_id], model="mao-code")
    assert r.status_code == 400


def test_nobody_attaches_someone_elses_file(aina, zaza):
    file_id = upload(aina, png(), "image/png").json()["id"]
    _, r = send(zaza, "x", [file_id])
    assert r.status_code == 404


def test_attaching_needs_the_feature_on_at_send_time(aina):
    file_id = upload(aina, png(), "image/png").json()["id"]
    aina.put("/api/settings", json={"features": {"photos": False}})
    _, r = send(aina, "x", [file_id])
    assert r.status_code == 403


def test_photo_orientation_and_metadata(tmp_path):
    img = Image.new("RGB", (40, 20), (0, 0, 255))
    exif = Image.Exif()
    exif[0x0112] = 6  # « rotate 90° »: a phone held upright
    exif[0x010F] = "Appareil secret"
    path = tmp_path / "p.jpg"
    img.save(path, "JPEG", exif=exif.tobytes())
    out = Image.open(io.BytesIO(base64.b64decode(files.image_for_model(path).split(",", 1)[1])))
    assert out.size == (20, 40)  # turned upright
    assert not out.getexif()  # nothing else from the file is sent


def test_a_photo_alone_can_be_sent_but_not_an_empty_message(app, aina):
    seen = spy(app)
    file_id = upload(aina, png(), "image/png", "vacances.png").json()["id"]
    chat_id, r = send(aina, "", [file_id])
    assert r.status_code == 200 and seen[0][-1]["content"][0] == {"type": "text", "text": ""}
    assert aina.get(f"/api/chats/{chat_id}").json()["title"] == "vacances.png"
    _, r = send(aina, "   ", [])
    assert r.status_code == 422


# ---------------------------------------------------------------- L5a-R1: undecodable photos, files broken after upload

def truncated_jpeg() -> bytes:
    out = io.BytesIO()
    Image.effect_noise((100, 100), 64).convert("RGB").save(out, "JPEG")
    return out.getvalue()[:-100]


def events_of(r):
    return [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]


def test_a_truncated_jpeg_is_refused_on_arrival(aina):
    assert upload(aina, truncated_jpeg(), "image/jpeg", "abimee.jpg").status_code == 400


def test_a_file_broken_after_upload_ends_in_an_error_answer(app, aina):
    file_id = upload(aina, png(), "image/png", "ok.png").json()["id"]
    (files.folder(app.state.store) / "u-aina" / file_id).write_bytes(b"plus une image")  # disk damage, etc.
    chat_id, r = send(aina, "regarde", [file_id])
    events = events_of(r)
    assert [e["type"] for e in events][0] == "start" and events[-1]["type"] == "error"
    saved = aina.get(f"/api/chats/{chat_id}").json()["messages"]
    assert saved[-1]["role"] == "assistant" and saved[-1]["status"] == "error"  # not an empty « partial »
    assert not app.state.slot.busy


# ---------------------------------------------------------------- L5a-R2: one budget for the last message's documents

def test_many_long_documents_are_cut_and_the_model_is_told(app, aina):
    seen = spy(app)
    ids = [upload(aina, (f"doc{i} " + "abc " * 15000)[:60000].encode(), "text/plain", f"d{i}.txt").json()["id"]
           for i in range(10)]
    _, r = send(aina, "Résume ces documents", ids)
    assert events_of(r)[-1]["type"] == "done"
    sent = seen[0][-1]["content"]
    budget = int(app.state.family.models["mia-ou"].context * 0.6 * 3)
    assert len(sent) <= budget + 2000  # labels and notes only on top of the budget (was 600 330)
    assert "文字だけ読みました。残りは読んでいません" in sent  # the cut document says so (Aina: Japanese)
    assert sent.count("このモデルには長すぎます") >= 8  # the next ones are named, not read
    assert "[ドキュメント「d0.txt」]\ndoc0 abc" in sent
    assert len(aina.get(f"/api/files/{ids[9]}").content) == 60000  # the original is kept whole


def test_small_documents_are_untouched_by_the_budget(app, tao):
    seen = spy(app)
    ids = [upload(tao, f"court {i}".encode(), "text/plain", f"c{i}.txt").json()["id"] for i in range(3)]
    send(tao, "lis", ids)
    sent = seen[0][-1]["content"]
    assert "coupé" not in sent and "non lu" not in sent and all(f"court {i}" in sent for i in range(3))


def test_a_document_cut_on_arrival_is_always_said_to_be_incomplete(app, tao, aina):
    """Complement to L5a-R2: a document longer than DOCUMENT_CHARS, sent alone to the Mao (big budget)."""
    seen = spy(app)
    original = ("abc " * 24995 + "FIN-DOCUMENT-ORIGINAL").encode()  # 100 001 characters
    file_id = upload(tao, original, "text/plain", "long.txt").json()["id"]
    _, r = send(tao, "Résume ce document", [file_id], model="mao")
    assert events_of(r)[-1]["type"] == "done"
    sent = seen[0][-1]["content"]
    assert "FIN-DOCUMENT-ORIGINAL" not in sent and len(sent) < files.DOCUMENT_CHARS + 500  # bounded
    assert f"[… extrait limité aux {files.DOCUMENT_CHARS} premiers caractères sur 100001 ; la suite" in sent
    assert tao.get(f"/api/files/{file_id}").content == original  # original intact
    # in Japanese too
    from urllib.parse import quote
    jid = upload(aina, original, "text/plain", quote("長い.txt")).json()["id"]  # encoded, as the interface does
    send(aina, "要約して", [jid], model="mao")
    assert f"全100001文字のうち最初の{files.DOCUMENT_CHARS}文字だけ取り込みました" in seen[-1][-1]["content"]
