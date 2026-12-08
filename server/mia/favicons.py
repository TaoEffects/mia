"""Site icons for the sources under an answer (the little icon before the site's name).

The browser never asks the sites (nor any icon service): it asks Mia, and Mia fetches the site's /favicon.ico once,
through the same public-only reader as the web search (mia.fetch: no private or local address, size and time
limits), without cookies or anything about the person. The icon is kept in `favicons/` next to the base; a site
without a usable icon is remembered for a week, and the interface then draws the site's first letter instead.
Only real raster images are kept and served (PNG, ICO, GIF, JPEG, WebP, checked by their first bytes, never SVG).
"""
import asyncio
import re
import time
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .auth import current_user

MAX_BYTES = 64 * 1024
RETRY_AFTER = 7 * 24 * 3600  # seconds before trying again a site that had no icon
HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\x00\x00\x01\x00", "image/x-icon"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"\xff\xd8\xff", "image/jpeg"),
)

router = APIRouter(prefix="/api")
_locks: dict[str, asyncio.Lock] = {}


def kind_of(body: bytes) -> str | None:
    for magic, kind in MAGIC:
        if body.startswith(magic):
            return kind
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    return None


def valid_host(host: str) -> bool:
    return bool(HOST.match(host)) and not host.endswith((".local", ".lan", ".home", ".internal", ".localhost"))


def _folder(request: Request) -> Path:
    folder = request.app.state.settings.db_path.parent / "favicons"
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


async def _fetch(request: Request, host: str) -> bytes | None:
    try:
        page = await request.app.state.reader.get(f"https://{host}/favicon.ico", MAX_BYTES, ("image/", "application/octet-stream"),
                                                   reject_oversize=True)
    except (httpx.HTTPError, TimeoutError, OSError):
        return None
    return page.body if page and kind_of(page.body) else None


@router.get("/favicon/{host}")
async def favicon(host: str, request: Request, user=Depends(current_user)):
    host = host.lower().removeprefix("www.")
    if not valid_host(host):
        raise HTTPException(404)
    folder = _folder(request)
    icon, none = folder / f"{host}.img", folder / f"{host}.none"
    async with _locks.setdefault(host, asyncio.Lock()):
        if not icon.exists() and not (none.exists() and time.time() - none.stat().st_mtime < RETRY_AFTER):
            body = await _fetch(request, host)
            if body:
                icon.write_bytes(body)
                none.unlink(missing_ok=True)
            else:
                none.touch()
    if not icon.exists():
        raise HTTPException(404)
    body = icon.read_bytes()
    kind = kind_of(body)
    if not kind:
        raise HTTPException(404)
    return Response(body, media_type=kind)
