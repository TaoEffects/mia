"""Files people send in a conversation: photos (shown to models that can see) and documents (PDF, text: read).

- Stored next to the database, in files/<person id>/<file id>; each file belongs to one person, and only that
  person can read it or attach it to a message (anyone else gets 404, as for chats).
- Checked on arrival: a photo must really be an image (Pillow opens it), a PDF must start like a PDF, a text
  must be UTF-8; 20 MB at most. The name is only a label, never used as a path.
- Sending one needs the matching feature switched on: « photos » for images, « files » for documents.
"""
import base64
import io
import json
import uuid
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError

from .auth import current_user
from .settings import enabled_features

MAX_BYTES = 20 * 1024 * 1024
UPLOAD_SECONDS = 60.0
PHOTOS = {"image/jpeg", "image/png", "image/webp", "image/gif"}
DOCUMENTS = {"application/pdf", "text/plain", "text/markdown", "text/csv"}
FEATURE = {"photo": "photos", "document": "files"}
IMAGE_SIDE = 1536  # photos are shrunk to this before a model sees them (enough for text and details)
DOCUMENT_CHARS = 60_000  # text read from a document, at most (the conversation's budget may cut more)

router = APIRouter(prefix="/api/files")


def kind_of(mime: str) -> str | None:
    return "photo" if mime in PHOTOS else "document" if mime in DOCUMENTS else None


def check(content: bytes, mime: str) -> None:
    """Raises ValueError if the content is not what its type says."""
    if mime in PHOTOS:
        # verify() only reads the headers: a truncated JPEG passes it. load() decodes every pixel, as the
        # model's preparation will (Pillow also refuses « decompression bombs », absurdly large images).
        try:
            with Image.open(io.BytesIO(content)) as img:
                from .file_worker import MAX_PIXELS
                if img.width * img.height > MAX_PIXELS:
                    raise ValueError("too_many_pixels")
                if img.format != {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP", "image/gif": "GIF"}[mime]:
                    raise ValueError("file_invalid")
                img.load()
        except Image.DecompressionBombError as e:
            raise ValueError("too_many_pixels") from e
        except (UnidentifiedImageError, OSError, SyntaxError) as e:
            raise ValueError("not an image") from e
    elif mime == "application/pdf":
        if not content.startswith(b"%PDF-"):
            raise ValueError("not a PDF")
    else:
        content.decode("utf-8")  # UnicodeDecodeError is a ValueError


def folder(store) -> Path:
    return Path(store.path).parent / "files"


def path_of(store, row) -> Path:
    return folder(store) / row["user_id"] / row["id"]


@router.post("")
async def upload(request: Request, user=Depends(current_user)):
    state = request.app.state
    mime = request.headers.get("content-type", "").split(";")[0].strip().lower()
    kind = kind_of(mime)
    if kind is None:
        raise HTTPException(415, "file_type_refused")
    person, stored = state.family.for_user(user), state.store.get_settings(user["id"])
    if FEATURE[kind] not in enabled_features(person, stored):
        raise HTTPException(403, f"{FEATURE[kind]} not available")
    if not UPLOADS.acquire(blocking=False):
        raise HTTPException(429, "Mia reçoit déjà des fichiers. Réessaie dans un instant.")
    try:
        store = state.store
        file_id = str(uuid.uuid4())
        store.cleanup_uploads()
        store.reserve_upload(user["id"], file_id)
        target = folder(store) / user["id"] / file_id
        try:
            content = bytearray()
            try:
                async with asyncio.timeout(UPLOAD_SECONDS):
                    async for chunk in request.stream():
                        content += chunk
                        if len(content) > MAX_BYTES:
                            raise HTTPException(413, "file_too_large")
            except TimeoutError:
                raise HTTPException(408, "Le dépôt du fichier a pris trop de temps. Réessaie.") from None
            try:
                parsed = await asyncio.to_thread(parse_arrival, bytes(content), mime)
            except ValueError as exc:
                code = str(exc) if str(exc) in {"too_many_pixels", "file_invalid", "file_processing_limit"} else "file_processing_limit"
                raise HTTPException(400, code) from None
            name = unquote(request.headers.get("x-file-name", "")).strip()[:200] or ("photo" if kind == "photo" else "document")
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            target.parent.chmod(0o700)
            target.write_bytes(content)
            target.chmod(0o600)
            if kind == "document":
                target.with_suffix(".txt").write_text(parsed["text"], encoding="utf-8")
                if parsed["total"] > len(parsed["text"]):
                    target.with_suffix(".cut").write_text(str(parsed["total"]), encoding="utf-8")
            store.commit_upload(id=file_id, user_id=user["id"], name=name, kind=kind, mime=mime, size=len(content))
        except BaseException:
            for path in (target, target.with_suffix(".txt"), target.with_suffix(".cut")):
                path.unlink(missing_ok=True)
            raise
        finally:
            store.drop_upload_reservation(file_id)
        return {"id": file_id, "name": name, "kind": kind, "mime": mime, "size": len(content)}

    finally:
        UPLOADS.release()



@router.get("/drawings")
def drawings(request: Request, user=Depends(current_user)):
    """« Mes images »: what Mia drew for this person, newest first."""
    return request.app.state.store.drawings_of(user["id"])


@router.get("/{file_id}")
def download(file_id: str, request: Request, user=Depends(current_user)):
    store = request.app.state.store
    row = store.file_of(user["id"], file_id)
    if row is None:
        raise HTTPException(404, "no such file")
    # Photos are shown in the page; documents are always downloaded, never displayed as a page.
    disposition = "inline" if row["kind"] == "photo" else "attachment"
    return FileResponse(path_of(store, row), media_type=row["mime"], filename=row["name"],
                        content_disposition_type=disposition, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- what the model gets

def image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as img:
        return img.size[::-1] if img.getexif().get(274) in {5, 6, 7, 8} else img.size


def image_for_model(path: Path) -> str:
    """The photo as a data URI: turned upright, shrunk, re-encoded as JPEG (nothing else from the file is sent)."""
    with Image.open(path) as img:
        from PIL import ImageOps
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((IMAGE_SIDE, IMAGE_SIDE))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


def extract_text(path: Path, mime: str) -> tuple[str, int]:
    """The document's text (DOCUMENT_CHARS at most) and the length of the whole text."""
    if mime == "application/pdf":
        from pypdf import PdfReader
        try:
            reader = PdfReader(path)
            text = "\n\n".join((page.extract_text() or "").strip() for page in reader.pages)
        except Exception:  # noqa: BLE001 — a broken PDF is treated as unreadable
            text = ""
    else:
        text = path.read_bytes().decode("utf-8", errors="replace")
    return text[:DOCUMENT_CHARS], len(text)


NO_TEXT = {"fr": "(PDF sans texte lisible : sûrement un scan)",
           "ja": "（文字を読み取れないPDF：スキャンかもしれません）"}
LABELS = {"fr": ("Document « {} »", "Photo envoyée : {}", "fichier supprimé"),
          "ja": ("ドキュメント「{}」", "送られた写真：{}", "削除されたファイル")}
DRAWN = {"fr": "Image dessinée par Mia : {}", "ja": "Mia がかいた絵：{}"}
IMAGE_CHARS = 3000  # what one image counts for in the conversation's budget (about 1 000 tokens)


CUT_ON_ARRIVAL = {"fr": "[… extrait limité aux {shown} premiers caractères sur {total} ; la suite de ce document n'a pas été lue]",
                  "ja": "[…ここまで：全{total}文字のうち最初の{shown}文字だけ取り込みました。残りは読んでいません]"}
CUT = {"fr": "[… coupé ici : {shown} caractères lus sur {total} ; la suite de ce document n'a pas été lue]",
       "ja": "[…ここまで：全{total}文字のうち{shown}文字だけ読みました。残りは読んでいません]"}
UNREAD = {"fr": "[document non lu : avec les autres pièces jointes, c'est trop long pour ce modèle]",
          "ja": "[読んでいません：ほかの添付と合わせると、このモデルには長すぎます]"}


def for_model(store, history: list[dict], model, lang: str, budget: int | None = None) -> list[dict]:
    """The conversation as the model gets it: documents' text included where they were sent; the photos of the
    LAST message shown to a model that can see (older ones are named only, to keep the context small).

    `budget` (characters) caps what the last user message brings with its text, photos and documents together:
    documents are read in order until it is used up, and a cut one says so to the model (never a silent cut).
    Older messages are left to `fit`, which drops the oldest ones that do not fit."""
    last_user = max((i for i, m in enumerate(history) if m["role"] == "user"), default=-1)
    doc_label, photo_label, gone = LABELS[lang]
    out = []
    for i, m in enumerate(history):
        text, images = m["content"], []
        room = None
        if i == last_user and budget is not None:
            photos = sum(f["kind"] == "photo" for f in m.get("files", [])) if model.vision else 0
            room = max(0, budget - len(text) - photos * IMAGE_CHARS)
        for f in m.get("files", []):
            row = store.file_by_id(f["id"])
            if row is None:
                text += f"\n\n[{gone}]"
            elif f["kind"] == "document":
                stored = path_of(store, row)
                raw = stored.with_suffix(".txt").read_text(encoding="utf-8")
                body = raw.strip() or NO_TEXT[lang]
                cut_file = stored.with_suffix(".cut")
                total = int(cut_file.read_text()) if cut_file.exists() else len(body)  # the whole document's length
                if room is not None and room <= 0:
                    body = UNREAD[lang]
                elif room is not None and len(body) > room:
                    body = body[:room] + "\n" + CUT[lang].format(shown=room, total=total)
                    room = 0
                else:
                    if room is not None:
                        room -= len(body)
                    if total > len(body):  # cut on arrival: said every time, even when it fits the budget
                        body += "\n" + CUT_ON_ARRIVAL[lang].format(shown=len(raw), total=total)
                text += f"\n\n[{doc_label.format(row['name'])}]\n{body}"
            elif f.get("drawn"):  # a drawing in an earlier answer: its prompt says what it shows
                text += f"\n\n[{DRAWN[lang].format(m.get('prompt') or row['name'])}]"
            elif model.vision and i == last_user:
                images.append(image_for_model(path_of(store, row)))
            else:
                text += f"\n\n[{photo_label.format(row['name'])}]"
        if not text and not images:
            continue  # an empty (stopped) answer is not sent
        content = text if not images else [{"type": "text", "text": text}] + [
            {"type": "image_url", "image_url": {"url": url}} for url in images]
        out.append({"role": m["role"], "content": content})
    return out


def size_of(content) -> int:
    """Characters a message counts for in the budget (an image counts as IMAGE_CHARS)."""
    if isinstance(content, str):
        return len(content)
    return sum(len(p.get("text", "")) if p["type"] == "text" else IMAGE_CHARS for p in content)


def attachments(meta: str | None) -> list[dict]:
    return json.loads(meta or "{}").get("files", [])

# Arrival parsers cannot share the API process's memory or block its event loop.
import asyncio
import subprocess
import sys
import threading

PARSER_SECONDS = 12
PARSERS = threading.BoundedSemaphore(2)
UPLOADS = threading.BoundedSemaphore(4)  # includes bounded request buffering, before parsing


def parse_arrival(content: bytes, mime: str) -> dict:
    if not PARSERS.acquire(blocking=False):
        raise HTTPException(429, 'Mia traite déjà des fichiers. Réessaie dans un instant.')
    try:
        try:
            result = run_parser(content, mime)
        except subprocess.TimeoutExpired:
            raise ValueError('file processing timed out') from None
        if result.returncode:
            try:
                code = json.loads(result.stdout).get('error')
            except (ValueError, AttributeError):
                code = None
            raise ValueError(code if code in {'too_many_pixels', 'file_invalid', 'file_processing_limit'} else 'file_processing_limit')
        return json.loads(result.stdout)
    finally:
        PARSERS.release()


def run_parser(content, mime):
    process = subprocess.Popen([sys.executable, '-m', 'mia.file_worker', mime],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        stdout, stderr = process.communicate(content, timeout=PARSER_SECONDS)
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
