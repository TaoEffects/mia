"""Live response tasks and explicit Stop requests. A disconnected page is not a Stop."""
import asyncio
import time
from dataclasses import dataclass


@dataclass
class Response:
    owner: str
    chat: str
    request: str
    task: asyncio.Task


class Responses:
    def __init__(self):
        self.jobs: list[Response] = []
        self.cancelled: dict[tuple[str, str, str], float] = {}

    def _prune(self):
        cutoff = time.monotonic() - 120
        self.cancelled = {k: t for k, t in self.cancelled.items() if t > cutoff}

    def add(self, owner, chat, request, task):
        self._prune()
        job = Response(owner, chat, request, task)
        self.jobs.append(job)
        task.add_done_callback(lambda _: self.jobs.remove(job) if job in self.jobs else None)
        if (owner, chat, request) in self.cancelled:
            task.cancel()

    def stop(self, owner, chat, request=None):
        self._prune()
        if request:
            # Stop can arrive before the original POST, e.g. on a slow mobile connection.
            if len(self.cancelled) >= 4096:
                self.cancelled.pop(next(iter(self.cancelled)))
            self.cancelled[owner, chat, request] = time.monotonic()
        matched = 0
        for job in self.jobs:
            if job.owner == owner and job.chat == chat and (request is None or job.request == request):
                if not job.task.done() and not job.task.cancelling():
                    job.task.cancel()
                    matched += 1
        return matched
