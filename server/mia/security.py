"""Resource limits shared by the API. No client-supplied proxy headers are trusted."""
import asyncio
import math
import os
import threading
import time
from collections import Counter
import re
from pathlib import Path

from fastapi import HTTPException
from starlette.responses import JSONResponse

MAX_JSON = 512 * 1024
MAX_LOGIN_JSON = 8192
MAX_RESPONSES = 16
RESPONSE_SECONDS = 900.0


def private_tree(root: Path):
    """Upgrade existing data too. Never follow symlinks out of the data tree."""
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    root.chmod(0o700)
    for base, dirs, names in os.walk(root, followlinks=False):
        for name in dirs + names:
            path = Path(base) / name
            if not path.is_symlink():
                try:
                    path.chmod(0o700 if path.is_dir() else 0o600)
                except FileNotFoundError:  # transient SQLite journals may disappear during the walk
                    pass


class Admission:
    def __init__(self):
        self.lock = threading.Lock()
        self.counts = Counter()
        self._leases: dict[str, list[float]] = {}

    def _reap_locked(self, now: float):
        """Drop any leaked admission slot older than RESPONSE_SECONDS + 120s."""
        import logging
        cutoff = now - (RESPONSE_SECONDS + 120.0)
        for owner in list(self._leases):
            kept = [ts for ts in self._leases[owner] if ts >= cutoff]
            reaped = len(self._leases[owner]) - len(kept)
            if reaped > 0:
                logging.getLogger("mia").warning("admission: reaped %d stale lease(s) for %s", reaped, owner)
            if kept:
                self._leases[owner] = kept
                self.counts[owner] = len(kept)
            else:
                self._leases.pop(owner, None)
                self.counts.pop(owner, None)

    def take(self, owner):
        import logging
        with self.lock:
            now = time.monotonic()
            self._reap_locked(now)
            if self.counts[owner] >= 2 or sum(self.counts.values()) >= MAX_RESPONSES:
                ages = [round(now - ts, 1) for ts in self._leases.get(owner, [])]
                logging.getLogger("mia").warning(
                    "admission 429 for %s: owner_count=%d total=%d ages_s=%s",
                    owner, self.counts[owner], sum(self.counts.values()), ages,
                )
                raise HTTPException(429, "Mia est occupée : une réponse en cours et une en attente au maximum par personne. Réessaie dans un instant.",
                                    headers={"Retry-After": "5"})
            self._leases.setdefault(owner, []).append(now)
            self.counts[owner] = len(self._leases[owner])

    def release(self, owner):
        with self.lock:
            leases = self._leases.get(owner)
            if leases:
                leases.pop(0)
                if leases:
                    self.counts[owner] = len(leases)
                else:
                    self._leases.pop(owner, None)
                    self.counts.pop(owner, None)
            elif owner in self.counts:
                self.counts[owner] -= 1
                if self.counts[owner] <= 0:
                    del self.counts[owner]


class LoginLimits:
    """Short, capped cooldowns; attempts during cooldown never extend it. Idle entries expire.

    Account+origin and account limits stop distributed guessing, origin limits stop account spraying.
    A hostile origin cannot extend a cooldown by merely sending rejected requests.
    """
    def __init__(self):
        self.lock = threading.Lock()
        self.entries = {}
        self.active = 0

    def begin(self, account, address):
        keys = [('account', account), ('address', address)]
        with self.lock:
            now = time.monotonic()
            self.entries = {k: v for k, v in self.entries.items() if now - v[2] < 300}
            delay = max((self.entries.get(k, (0, 0, 0))[1] - now for k in keys), default=0)
            if delay > 0 or self.active >= 4 or len(self.entries) >= 10000:
                raise HTTPException(429, "Trop de tentatives. Patiente quelques secondes avant de réessayer.",
                                    headers={"Retry-After": str(max(1, math.ceil(delay)))})
            self.active += 1
            # Reserve before bcrypt, so concurrent attempts cannot all bypass the account limit.
            for k in keys:
                n = self.entries.get(k, (0, 0, 0))[0]
                self.entries[k] = (n, now + (0.25 if n >= 6 else 0), now)
        return keys

    def end(self, keys, ok):
        with self.lock:
            self.active -= 1
            now = time.monotonic()
            for k in keys:
                n = self.entries.get(k, (0, 0, 0))[0] + 1
                self.entries[k] = (min(n, 14), now + (min(30, 0.5 * 2 ** min(n - 7, 6)) if n > 6 else 0), now)


class BodyLimit:
    """ASGI boundary: stop reading as soon as the limit is crossed, including chunked bodies.

    Buffer only bounded JSON, before FastAPI/Pydantic loads it; files have their own streaming limit.
    """
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not scope['path'].startswith('/api/'):
            return await self.app(scope, receive, send)
        if scope['method'] == 'PUT' and re.fullmatch(r'/api/agent/blender/worker/[0-9a-f]{32}', scope['path']):
            # The Blender endpoint authenticates first and caps its streamed ZIP itself.
            return await self.app(scope, receive, send)
        if scope['method'] in {'POST', 'PUT', 'PATCH'} and scope['path'] not in {'/api/files', '/api/settings/photo'}:
            limit = MAX_LOGIN_JSON if scope['path'] == '/api/login' else MAX_JSON
            headers = dict(scope['headers'])
            try:
                length = int(headers.get(b'content-length', b'0'))
            except ValueError:
                length = limit + 1
            data = bytearray()
            if length <= limit:
                while True:
                    message = await receive()
                    if message['type'] == 'http.disconnect':
                        return
                    data.extend(message.get('body', b''))
                    if len(data) > limit or not message.get('more_body'):
                        break
            if length > limit or len(data) > limit:
                response = JSONResponse({'detail': 'request body too large'}, 413,
                                        headers={'Cache-Control': 'no-store'})
                return await response(scope, receive, send)
            original = receive
            sent = False
            async def bounded_receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {'type': 'http.request', 'body': bytes(data), 'more_body': False}
                return await original()
            receive = bounded_receive
        await self.app(scope, receive, send)
