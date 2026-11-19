"""FastAPI application factory (`uvicorn --factory retroradar.web.app:create_app`)."""

from __future__ import annotations

import logging
import mimetypes
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from starlette.middleware.sessions import SessionMiddleware

from retroradar import __version__
from retroradar.config import Settings, get_settings
from retroradar.db import make_engine, make_session_factory, session_scope
from retroradar.pipeline.quirks import quirk
from retroradar.sources.registry import sync_sources
from retroradar.timeutil import format_local, humanize_age
from retroradar.web.appearance import Appearance, stylesheet_href
from retroradar.web.auth import LoginRequired, csrf_token
from retroradar.web.format import money, signed, state_meta
from retroradar.web.queries import DisplaySettings
from retroradar.web.routes import auth, broken, deals, pages
from retroradar.web.routes import settings as settings_routes

WEB_DIR = Path(__file__).parent
log = logging.getLogger(__name__)

# Windows can map .js to text/plain in the registry, which Python's mimetypes picks up; with nosniff
# the browser then refuses to run htmx at all.
mimetypes.add_type("text/javascript", ".js")


def asset(path: str) -> str:
    """Static URL that changes whenever the file does, so browsers never keep a stale copy.

    A 304 revalidation reuses the cached Content-Type, so a cache-busting URL is the only way past a bad cached one.
    """
    mtime = (WEB_DIR / "static" / path).stat().st_mtime_ns
    return f"/static/{path}?v={mtime:x}"


# Strict CSP: no inline scripts or styles. External listing images are allowed (https:) for thumbnails.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' https: data:; style-src 'self'; script-src 'self'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # Clicking out to a marketplace must not reveal RetroRadar's address.
    "Referrer-Policy": "no-referrer",
}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if len(settings.secret_key.get_secret_value()) < 32:
        raise RuntimeError("RETRORADAR_SECRET_KEY must be set (32+ characters). See .env.example.")
    if settings.auth_disabled_unsafely:
        raise RuntimeError("RETRORADAR_AUTH=0 is only allowed with RETRORADAR_HOST=127.0.0.1.")

    app = FastAPI(title="RetroRadar", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.engine = make_engine(settings)
    app.state.session_factory = make_session_factory(app.state.engine)

    templates = Jinja2Templates(directory=WEB_DIR / "templates")
    templates.env.globals.update(
        app_version=__version__,
        asset=asset,
        demo_mode=settings.demo,
        auth_enabled=settings.auth,
        csrf_token=csrf_token,
        config_problems=settings.problems(),
        has_pending=pages.has_pending,
        # The web is one process and only the Settings page changes this, so app.state is the source of truth.
        quirk=lambda title: quirk(title) if app.state.show_quirks else None,
        appearance_href=lambda: stylesheet_href(app.state.appearance_css),
        state_meta=state_meta,
    )
    templates.env.filters.update(age=humanize_age, local=format_local, money=money, signed=signed)
    app.state.templates = templates

    # Register/refresh the marketplace list so the Sources page is complete before the first sweep.
    try:
        with session_scope(app.state.session_factory) as session:
            sync_sources(session)
            app.state.show_quirks = DisplaySettings.load(session).show_quirks
            app.state.appearance_css = Appearance.load(session).stylesheet()
    except OperationalError:
        log.error("database is not initialised; run `retroradar migrate` first")
        raise

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for header, value in SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
        return response

    # Added after the header middleware so it wraps it: sessions are available everywhere.
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key.get_secret_value(),
        session_cookie="retroradar_session",
        max_age=30 * 24 * 3600,
        same_site="lax",
        https_only=False,
    )

    @app.exception_handler(LoginRequired)
    async def _login_redirect(request: Request, _exc: LoginRequired):
        if request.headers.get("hx-request") == "true":
            return JSONResponse({}, status_code=401, headers={"HX-Redirect": "/login"})
        return RedirectResponse("/login", status_code=303)

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        with app.state.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "version": __version__, "demo": settings.demo}

    # Public like /static: the login page wears the chosen colours and font too.
    @app.get("/appearance.css", include_in_schema=False)
    def appearance_css():
        return Response(
            app.state.appearance_css,
            media_type="text/css",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
    app.include_router(auth.router)
    app.include_router(pages.router)
    app.include_router(deals.router)
    app.include_router(broken.router)
    app.include_router(settings_routes.router)
    return app
