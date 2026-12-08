"""Drawing with FLUX: the « images » model of the menu sends the message to ps5-image-server (port 7861,
src/llm/server/ps5-image-server) instead of a text model.

- A new drawing: the message is the prompt (the server picks the shape from words like « 16:9 » or « portrait »
  and cuts out a white background when « transparent » is asked).
- Retouching a photo: the photos sent with the message are the starting point.
- Changing the last drawing (« plus sombre », « en 16:9 »): its prompt is kept, the request is added, and the
  last image is the starting point.
The image server frees the GPU itself (it unloads the text models). This app keeps its GPU slot for the whole
drawing, even if the person stops or the connection is lost: each drawing has a task id, and the slot is only
released once the end of THAT drawing is certain — the image server's answer, or, after a lost connection,
the server confirming the task was cancelled before starting (it then never starts) or is done/failed.
There is no time limit on that confirmation; only the person's answer stops waiting (RESPONSE_PATIENCE).
"""
import asyncio
import base64
import io
import logging
import re
import time
from dataclasses import dataclass

import httpx
from PIL import Image, ImageOps

TIMEOUT = 900  # seconds: FLUX.2 klein 9B takes 1 to 2 min, more when a text answer must end first
MAX_REFS = 3  # the image server reads 3 starting images at most
RESPONSE_PATIENCE = TIMEOUT + 120  # the answer on screen waits this long; the GPU stays reserved beyond, if needed
SETTLE_POLL = 2.0  # first wait between questions to the image server after a lost connection
SETTLE_MAX_POLL = 30.0  # then up to this
FINISHED = {"cancelled", "done", "failed"}
log = logging.getLogger("mia")

RETOUCH = ("Edit this photo: {asked}. Use the provided reference image. "
           "Unless the request explicitly changes them, preserve the exact number of people, their identities, "
           "ages, facial features, expressions, poses, positions, hair and clothing. "
           "Preserve the original location, background, objects, composition and framing. "
           "For a style change, redraw this same scene in that style; do not replace its setting with a stereotypical scene, "
           "rejuvenate the people, or invent new people or objects.")
CHANGE = "{previous} Modification demandée : {asked}"


class DrawError(Exception):
    def __init__(self, message: str, code: str = "image_failed"):
        super().__init__(message)
        self.code = code


ERRORS = {
    "image_unavailable": ("le modèle d’images est indisponible. réessaie dans un instant.", "画像モデルに接続できません。少し待ってからもう一度試してね。"),
    "server_busy": ("le serveur d’images est occupé. réessaie dans un instant.", "画像サーバーは使用中です。少し待ってからもう一度試してね。"),
    "image_timeout": ("le dessin prend trop de temps. mia attend sa fin avant de libérer le serveur.", "描画に時間がかかっています。完了を確認するまでサーバーを確保しています。"),
    "image_failed": ("le modèle d’images n’a pas pu terminer ce dessin. réessaie ; si cela continue, montre le journal à tao.", "画像モデルが描画を完了できませんでした。もう一度試して、続く場合は tao にログを見てもらってね。"),
}


def error_message(code: str, lang: str) -> str:
    return ERRORS.get(code, ERRORS["image_failed"])[lang == "ja"]


class Painter:
    """Client of ps5-image-server (AUTOMATIC1111 txt2img subset)."""

    def __init__(self, url: str, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(base_url=url, timeout=httpx.Timeout(30, read=TIMEOUT), transport=transport)

    async def cancel(self, task_id: str) -> str:
        response = await self._client.post(f"/mia/tasks/{task_id}/cancel", timeout=10)
        response.raise_for_status()
        return response.json()["state"]

    async def draw(self, prompt: str, refs: list[str], task_id: str, size: tuple[int, int] | None = None) -> bytes:
        """The drawing. If the connection is lost once the request may have reached the server, the drawing may
        start or still run on the GPU: this settles the task (see settle) before raising, so whoever holds the
        GPU slot hands it over only when that drawing is certainly over or will never start."""
        try:
            r = await self._client.post("/sdapi/v1/txt2img", json={
                "prompt": prompt, "width": (size or (1024, 1024))[0], "height": (size or (1024, 1024))[1],
                "ref_images": refs[:MAX_REFS], "task_id": task_id})
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:  # never reached the server: nothing started
            raise DrawError(f"image server unreachable: {e}", "image_unavailable") from e
        except httpx.TransportError as e:  # lost after sending: the result is unknown
            state = await self.settle(task_id)
            raise DrawError(f"connection lost while drawing (task {state}): {e!r}") from e
        if r.status_code == 409:
            raise DrawError("drawing cancelled")
        try:
            data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            if not isinstance(data, dict):
                data = {}
        except ValueError:
            data = {}
        if r.status_code != 200 or not data.get("images"):
            code = "server_busy" if r.status_code in {429, 503} else "image_unavailable" if r.status_code in {404, 502, 504} else "image_failed"
            raise DrawError(str(data.get("error") or f"image server answered {r.status_code}"), code)
        png = base64.b64decode(data["images"][0])
        with Image.open(io.BytesIO(png)) as img:  # a real image, or an error
            img.load()
        return png

    async def settle(self, task_id: str) -> str:
        """After a lost connection: asks the server to cancel the task (atomic on its side: a task not started,
        even one whose request it has not read yet, is marked cancelled and will never start), then, if it was
        already running, waits until it is done or failed. Returns that final state.
        No time limit: while the server cannot be asked, keep asking (a restarted server has forgotten the task,
        and its old drawing died with it: asking to cancel again then confirms « cancelled »)."""
        delay, cancel_asked, began = SETTLE_POLL, False, time.monotonic()
        warned = 0
        while True:
            try:
                if not cancel_asked:
                    r = await self._client.post(f"/mia/tasks/{task_id}/cancel", timeout=10)
                else:
                    r = await self._client.get(f"/mia/tasks/{task_id}", timeout=10)
                state = r.json()["state"]
                if state in FINISHED:
                    return state
                cancel_asked = state != "unknown"  # unknown: the server restarted after our cancel; ask again
            except (httpx.HTTPError, KeyError, TypeError, ValueError):
                pass
            waited = time.monotonic() - began
            if waited > 600 * (warned + 1):
                warned += 1
                log.warning("drawing %s: no confirmation from the image server after %d s; the GPU stays reserved",
                            task_id, waited)
            await asyncio.sleep(delay)
            delay = min(delay * 2, SETTLE_MAX_POLL)


def plan(asked: str, photos: list[str], previous: dict | None) -> tuple[str, list[str], str]:
    """(prompt, starting images, status code) for a drawing request.
    `photos`: data URLs of the photos sent with the message; `previous`: {"prompt", "image"} of the last drawing."""
    if photos:
        return RETOUCH.format(asked=asked or "improve it"), photos, "retouching"
    if previous:
        return CHANGE.format(previous=previous["prompt"], asked=asked), [previous["image"]], "retouching"
    return asked, [], "drawing"


# ---------------------------------------------------------------- the size asked (« en 1920x1080 », « 1080p », « 16:9 »)
# Without one, a retouch keeps its source's shape and dimensions (within 4K); a new drawing's shape is picked
# by the image server. FLUX draws about one megapixel in that shape (~1 to 2 min on the PS5), then the file is
# brought to the exact size asked (resized, and cropped to fill if the shape differs a little).
MEGAPIXEL = 1024 * 1024
DRAWN_SIDE = 1536  # ps5-image-server's limit
MAX_SIDE, MAX_AREA = 3840, 3840 * 2160  # the file at most: 4K
PIXELS = re.compile(r"\b(\d{3,4})\s*[x×*]\s*(\d{3,4})\b")
LINES = re.compile(r"\b(720|1080|1440|2160)\s*p\b")
FOUR_K = re.compile(r"\b4\s*k\b|\buhd\b")
# A shape counts only when said as a format (Sol's counter-review of f50aa6e: « une rayure verticale », « une ligne
# horizontale », « un square » describe the picture, not its format): after a word about the picture itself.
FORMAT = r"\b(?:format|en|mode|orientation|image|photo|dessin|affiche|fond d['’]écran|wallpaper)\s+"
VERTICAL = re.compile(r"\b9\s*[:/]\s*16\b|" + FORMAT + r"(?:portrait|verticale?)\b|\b(?:en|format)\s+story\b"
                      r"|(?:\dp|\b4\s*k)\s+(?:en\s+)?(?:portrait|verticale?)\b")
RATIOS = [  # only explicit words: « un paysage de montagne » or « 100 mètres carrés » are not a format
    (re.compile(r"\b16\s*[:/]\s*9\b|" + FORMAT + r"(?:paysage|horizontale?)\b"), (16, 9)),
    (VERTICAL, (9, 16)),
    (re.compile(r"\b4\s*[:/]\s*3\b"), (4, 3)),
    (re.compile(r"\b3\s*[:/]\s*4\b"), (3, 4)),
    (re.compile(r"\b1\s*[:/]\s*1\b|" + FORMAT + r"carr[ée]e?\b"), (1, 1)),
]


@dataclass(frozen=True)
class Size:
    drawn: tuple[int, int]  # what FLUX draws: about one megapixel in that shape, multiples of 16
    final: tuple[int, int]  # the file given to the person


def _drawn(w: float, h: float) -> tuple[int, int]:
    scale = (MEGAPIXEL / (w * h)) ** 0.5
    w, h = w * scale, h * scale
    fit = min(1.0, DRAWN_SIDE / max(w, h))
    return max(256, round(w * fit / 16) * 16), max(256, round(h * fit / 16) * 16)


def size_of(w: int, h: int) -> Size | None:
    """A size of w × h pixels (made smaller to fit 4K), or None for an odd one (too thin, too small)."""
    if min(w, h) < 64 or not 1 / 3 <= w / h <= 3:
        return None
    fit = min(1.0, MAX_SIDE / max(w, h), (MAX_AREA / (w * h)) ** 0.5)
    return Size(_drawn(w, h), (round(w * fit), round(h * fit)))


def size_asked(text: str, source: tuple[int, int] | None = None) -> Size | None:
    t = text.lower()
    if m := PIXELS.search(t):
        return size_of(int(m[1]), int(m[2]))
    lines = LINES.search(t)
    if lines or FOUR_K.search(t):
        h = int(lines[1]) if lines else 2160
        w = h * 16 // 9
        portrait = bool(VERTICAL.search(t)) or bool(source and source[1] > source[0] and not RATIOS[0][0].search(t))
        return size_of(h, w) if portrait else size_of(w, h)
    for words, (a, b) in RATIOS:
        if words.search(t):
            drawn = _drawn(a, b)
            return Size(drawn, drawn)
    return None


def to_size(png: bytes, final: tuple[int, int]) -> bytes:
    """The drawing at exactly `final` pixels (resized, cropped to fill if its shape differs a little)."""
    with Image.open(io.BytesIO(png)) as img:
        img.load()
        if img.size == final:
            return png
        out = io.BytesIO()
        ImageOps.fit(img, final, Image.Resampling.LANCZOS).save(out, "PNG")
        return out.getvalue()
