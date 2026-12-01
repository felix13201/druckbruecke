"""FastAPI-Anwendung: API, Oberfläche, Fehlerbehandlung, Sicherheits-Header."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.requests import ClientDisconnect

from . import APP_NAME, __version__
from .api import ApiError, activity, admin, drivers, printers, session, sites, tls as tls_api
from .auth import AuthError
from .builder import BuildError
from .config import Settings, load_settings
from .core import Conflict, Core, NotFound
from .iserv import HostKeyMismatch, HostKeyUnknown, IServError
from .library import LibraryError
from .tls import TlsError, TlsManager

WEB_DIR = Path(__file__).resolve().parent / "web"
log = logging.getLogger("druckbruecke")

CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; "
       "font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

FIELD_NAMES = {"siteId": "Standort", "name": "Name", "address": "Adresse", "portNumber": "Portnummer",
               "hosts": "Rechner", "password": "Passwort", "username": "Benutzername"}


def _error(status: int, message: str, **extra) -> JSONResponse:
    return JSONResponse({"error": message, **extra}, status_code=status)


class BodyLimitMiddleware:
    """Begrenzt die Größe von Anfragen (ASGI): Schutz vor Speicherüberlauf durch übergroße Anfragen.

    Treiber-Uploads dürfen groß sein (DRUCKBRUECKE_MAX_UPLOAD_MB), alle anderen Anfragen höchstens 1 MiB.
    """

    UPLOAD_PATH = "/api/drivers/upload"

    def __init__(self, app, default_limit: int, upload_limit: int):
        self.app = app
        self.default_limit = default_limit
        self.upload_limit = upload_limit

    async def _reject(self, send, limit: int) -> None:
        body = JSONResponse({"error": f"Die Anfrage ist zu groß (höchstens {limit // (1024 * 1024)} MB).",
                             "code": "too_large"}, status_code=413).body
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = self.upload_limit if scope["path"] == self.UPLOAD_PATH else self.default_limit
        for key, value in scope.get("headers", []):
            if key == b"content-length" and value.isdigit() and int(value) > limit:
                return await self._reject(send, limit)
        received = 0
        started = False
        rejected = False

        async def limited_receive():
            nonlocal received, rejected
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # Antwort sofort selbst senden; der Anwendung einen Abbruch melden
                    if not started and not rejected:
                        rejected = True
                        await self._reject(send, limit)
                    return {"type": "http.disconnect"}
            return message

        async def tracking_send(message):
            nonlocal started
            if rejected:
                return  # 413 wurde bereits gesendet
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        await self.app(scope, limited_receive, tracking_send)


def create_app(settings: Settings | None = None, tls: TlsManager | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.core = Core(settings)
        log.info("%s %s gestartet, Daten: %s", APP_NAME, __version__, settings.data_dir)
        try:
            yield
        finally:
            app.state.core.close()

    app = FastAPI(title=APP_NAME, version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.tls = tls
    app.add_middleware(BodyLimitMiddleware, default_limit=1024 * 1024,
                       upload_limit=settings.max_upload_mb * 1024 * 1024)

    # ------------------------------------------------------------------ Fehler
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return _error(exc.status, str(exc), code=exc.code, fields=exc.fields)

    @app.exception_handler(AuthError)
    async def _auth_error(request: Request, exc: AuthError):
        return _error(exc.status, str(exc), code=exc.code)

    @app.exception_handler(NotFound)
    async def _not_found(request: Request, exc: NotFound):
        return _error(404, str(exc), code="not_found")

    @app.exception_handler(Conflict)
    async def _conflict(request: Request, exc: Conflict):
        return _error(409, str(exc), code=exc.code, **exc.extra)

    @app.exception_handler(HostKeyUnknown)
    async def _hostkey_unknown(request: Request, exc: HostKeyUnknown):
        return _error(409, str(exc), code="host_key_unknown",
                      fields={"keyLine": exc.key_line, "fingerprint": exc.fingerprint})

    @app.exception_handler(HostKeyMismatch)
    async def _hostkey_mismatch(request: Request, exc: HostKeyMismatch):
        return _error(409, str(exc), code="host_key_mismatch")

    @app.exception_handler(IServError)
    async def _iserv_error(request: Request, exc: IServError):
        return _error(502, str(exc), code="iserv")

    @app.exception_handler(LibraryError)
    async def _library_error(request: Request, exc: LibraryError):
        return _error(400, str(exc), code="driver")

    @app.exception_handler(TlsError)
    async def _tls_error(request: Request, exc: TlsError):
        return _error(400, str(exc), code="tls")

    @app.exception_handler(BuildError)
    async def _build_error(request: Request, exc: BuildError):
        return _error(400, str(exc), code="build")

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        fields = {}
        for err in exc.errors():
            loc = [str(x) for x in err.get("loc", []) if x not in ("body", "query", "path")]
            key = loc[0] if loc else "eingabe"
            fields[key] = "Ungültiger Wert."
        names = ", ".join(FIELD_NAMES.get(k, k) for k in fields)
        return _error(422, f"Ungültige Eingabe: {names}.", code="validation", fields=fields)

    @app.exception_handler(ClientDisconnect)
    async def _disconnect(request: Request, exc: ClientDisconnect):
        return _error(400, "Verbindung während der Anfrage abgebrochen.", code="disconnect")

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        log.exception("Unerwarteter Fehler bei %s %s", request.method, request.url.path)
        return _error(500, "Interner Fehler. Details stehen im Server-Protokoll.", code="internal")

    # ------------------------------------------------------------------ Sicherheits-Header
    @app.middleware("http")
    async def _headers(request: Request, call_next):
        response = await call_next(request)
        h = response.headers
        h.setdefault("Content-Security-Policy", CSP)
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), interest-cohort=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if request.url.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        elif request.url.path.startswith("/assets/"):
            # Immer neu validieren (ETag/Last-Modified): nach einem Update keine veraltete Oberfläche
            h["Cache-Control"] = "no-cache"
        if request.url.scheme == "https":
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    # ------------------------------------------------------------------ Routen
    for module in (session, admin, sites, drivers, printers, activity, tls_api):
        app.include_router(module.router, prefix="/api")

    @app.get("/healthz", include_in_schema=False)
    def healthz(request: Request):
        request.app.state.core.db.scalar("SELECT 1")
        return {"status": "ok", "version": __version__}

    app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")

    # Versionsnummer an CSS/JS hängen: Nach einem Update lädt jeder Browser garantiert die neuen Dateien.
    asset_version = f"{__version__}-{int(max(p.stat().st_mtime for p in WEB_DIR.rglob('*') if p.is_file()))}"
    index_html = (WEB_DIR / "index.html").read_text(encoding="utf-8").replace("__ASSET_VERSION__", asset_version)

    @app.get("/", include_in_schema=False)
    def index():
        return HTMLResponse(index_html, headers={"Cache-Control": "no-cache"})

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def api_not_found(rest: str):
        return _error(404, "Unbekannte API-Adresse.", code="not_found")

    return app
