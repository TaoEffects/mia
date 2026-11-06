"""The application: API under /api, the built interface everywhere else.

Run (Mac or PS5):  MIA_DB=data/mia.db MIA_WEB_DIR=../web/dist uv run uvicorn mia.main:app --port 8765
"""
import asyncio
import contextlib
import logging
import os
import re
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import account, auth, chat, files, papers, settings as settings_api
from .security import Admission, BodyLimit, LoginLimits, private_tree
from .config import Settings, from_env
from .fetch import Reader
from .db import Store
from .family import Family
from .llm import Slot, make_backend
from .preload import Preloads
from .images import Painter
from .tools.fiches import Index
from .web import Searcher

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
log = logging.getLogger("mia")


class WebFiles(StaticFiles):
    """Only fingerprinted build assets are immutable; entry points must be revalidated."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if path == "manifest.webmanifest":
            response.headers["Content-Type"] = "application/manifest+json"
        if response.status_code in (200, 304):
            fingerprinted = re.fullmatch(r"assets/[^/]+-[A-Za-z0-9_-]{8,}\.[A-Za-z0-9]+", path)
            response.headers["Cache-Control"] = (
                "public, max-age=31536000, immutable" if fingerprinted else "no-cache")
        return response


def _logging() -> None:
    """MIA_LOG_LEVEL=DEBUG writes what searches gave the model (tests only); the default keeps warnings only."""
    level = os.environ.get("MIA_LOG_LEVEL", "WARNING").upper()
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log = logging.getLogger("mia")
    log.setLevel(level)
    if not log.handlers:
        log.addHandler(handler)


async def finish_background_work(app: FastAPI) -> None:
    """When the server stops (SIGTERM from deploy/relancer.sh): uvicorn has already stopped accepting requests
    and let the open answers end; this then waits for the background tasks — a drawing keeps its GPU slot until
    its end is confirmed by the image server, a preload until its model is loaded — so stopping never leaves
    work running on the GPU behind the app's back."""
    app.state.preloads.pending = None  # shutdown does not need to honour speculative intentions
    tasks = set(app.state.tasks)
    if tasks:
        log.warning("stopping: waiting for %d background task(s) (drawings, preloads) to end", len(tasks))
        await asyncio.wait(tasks)


def create_app(settings: Settings) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        async def clean():
            while True:
                await asyncio.to_thread(app.state.store.cleanup_uploads)
                await asyncio.sleep(300)
        cleaner = asyncio.create_task(clean())
        app.state.papers.stopping = asyncio.Event()
        paper_worker = asyncio.create_task(app.state.papers.run())
        try:
            yield
        finally:
            app.state.papers.stopping.set()
            await paper_worker
            cleaner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await cleaner
            await finish_background_work(app)

    app = FastAPI(title="Mia", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    os.umask(0o077)
    private_tree(settings.db_path.parent)
    if settings.llm == "router":
        Path(settings.llm_key_file).chmod(0o600)
    app.state.admission = Admission()
    app.state.login_limits = LoginLimits()
    app.state.settings = settings
    app.state.store = Store(settings.db_path)
    app.state.store.cleanup_uploads()
    app.state.family = Family.load(settings.family_path, settings.prompts_dir or settings.db_path.parent / "prompts")
    app.state.backend = make_backend(settings)
    app.state.slot = Slot()
    app.state.searcher = Searcher(settings.searx_url)
    app.state.painter = Painter(settings.image_url)
    app.state.reader = Reader(timeout=12)  # public web pages and APIs, for the tools (mia.fetch)
    app.state.fiches = Index(settings.fiches_json, settings.db_path.parent / "fiches.db")  # tool « demarches »
    app.state.tasks = set()  # background work: drawings whose answer stopped waiting, preloads
    app.state.preloading = None  # engine being preloaded (holds the slot)
    app.state.preloads = Preloads(app.state)
    app.state.papers = papers.PaperQueue(app.state)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Cross-site request protection, see auth.py.
        if request.method in UNSAFE and request.url.path.startswith("/api/") and request.headers.get("x-mia") != "1":
            return JSONResponse({"detail": "missing X-Mia header"}, status_code=403, headers={"Cache-Control": "no-store"})
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "frame-ancestors 'none'; manifest-src 'self'; worker-src 'self'")
        return response

    @app.get("/api/health")
    def health():
        """For deploy/relancer.sh, before it stops this instance: « waits » = on SIGTERM it waits for its drawings
        (finish_background_work). An instance that does not say so (older code) is not stopped by the script."""
        return {"stop": "waits"}

    app.add_middleware(BodyLimit)
    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # Pydantic includes offending input values by default, which can contain passwords.
        return JSONResponse({"detail": "Données invalides."}, status_code=422)

    app.include_router(auth.router)
    app.include_router(account.router)
    app.include_router(chat.router)
    app.include_router(settings_api.router)
    app.include_router(settings_api.models_router)
    app.include_router(files.router)
    app.include_router(papers.router)
    from .tools.mails import router as mails_router
    app.include_router(mails_router)
    if settings.web_dir and settings.web_dir.is_dir():
        app.mount("/", WebFiles(directory=settings.web_dir, html=True), name="web")
    return app


def __getattr__(name):  # `uvicorn mia.main:app` builds the app from the environment, imports alone do not
    if name == "app":
        _logging()
        return create_app(from_env())
    raise AttributeError(name)
