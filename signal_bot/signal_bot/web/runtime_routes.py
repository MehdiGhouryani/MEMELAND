"""Runtime HTTP routes, independent of the retired Mini App API."""
import asyncio
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from aiohttp import web

from signal_bot.logger import logger
from signal_bot.services import image_upload

_SITE_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "memeland_site")
)
_STATIC_DIR = os.path.join(_SITE_DIR, "static")

def _resolve_local_upload_path(filename: str):
    """فقط فایل‌های تخت با نام امن را از Storage جدید یا مسیر قدیمی resolve می‌کند."""
    if (
        not isinstance(filename, str)
        or filename.startswith(".")
        or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\.(?:jpg|jpeg|png|webp)",
            filename,
            re.IGNORECASE,
        )
    ):
        return None

    roots = (
        image_upload._UPLOAD_DIR,
        os.path.join(_STATIC_DIR, "uploads"),  # fallback فقط‌خواندنی برای فایل‌های قدیمی
    )
    for root in roots:
        try:
            root_real = os.path.realpath(root)
            candidate = os.path.realpath(os.path.join(root_real, filename))
            if os.path.commonpath((root_real, candidate)) != root_real:
                continue
        except (OSError, ValueError):
            continue
        if os.path.isfile(candidate):
            return candidate
    return None


async def handle_local_upload(request: web.Request) -> web.Response:
    path = _resolve_local_upload_path(request.match_info.get("filename", ""))
    if path is None:
        raise web.HTTPNotFound()
    return web.FileResponse(
        path,
        headers={
            "Cache-Control": "public, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _json_error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


_CSP_POLICY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' https://telegram.org; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: blob: https:; "
    "connect-src 'self'; frame-ancestors 'self' https://*.telegram.org https://telegram.org; "
    "base-uri 'self'; form-action 'self'; object-src 'none'; report-uri /site/csp-report"
)
_CSP_REPORT_MAX = 8192


@web.middleware
async def _error_backstop_mw(request: web.Request, handler):
    """Map unexpected errors to a safe response; preserve cancellation."""
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except asyncio.CancelledError:
        raise
    except OverflowError:
        logger.warning(f"Backstop400: {request.method} {request.path} OverflowError")
        return _json_error(400, "مقدار عددی نامعتبر است")
    except Exception as e:  # noqa: BLE001
        logger.exception(f"Backstop500: {request.method} {request.path}: {type(e).__name__}: {e}")
        return _json_error(500, "خطای داخلی سرور")


@web.middleware
async def _security_headers_mw(request: web.Request, handler):
    """Apply shared baseline security headers."""
    try:
        resp = await handler(request)
    except web.HTTPException as ex:  # 404/405 از router به‌صورت استثنا می‌آیند
        _apply_security_headers(ex, request)
        raise
    _apply_security_headers(resp, request)
    return resp


def _apply_security_headers(resp, request) -> None:
    try:
        h = resp.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        h.setdefault("Referrer-Policy", "no-referrer")

        private_prefixes = ("/site/staff", "/site/settings", "/site/features", "/site/vip", "/site/operations")
        is_private = (
            request.path in {
                "/webapp-auth", "/site/auth", "/site/webapp-auth",
                "/site/session", "/site/diag",
            }
            or request.path.startswith(private_prefixes)
            or bool(request.headers.get("Authorization"))
            or bool(request.headers.get("X-Telegram-Init-Data"))
        )
        if is_private:
            h["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
            h["Pragma"] = "no-cache"

        if request.path == "/" and (resp.content_type or "") == "text/html":
            from signal_bot.config import settings
            name = ("Content-Security-Policy" if getattr(settings, "CSP_ENFORCE", False)
                    else "Content-Security-Policy-Report-Only")
            h.setdefault(name, _CSP_POLICY)
    except Exception:  # noqa: BLE001 — هدر نباید هیچ پاسخی را خراب کند
        pass


def _sqlite_read_check(database_path: str) -> bool:
    """Read-only readiness probe; never creates a missing database or exposes its path."""
    try:
        path = Path(database_path).expanduser().resolve()
        uri = path.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as conn:
            row = conn.execute("SELECT 1").fetchone()
        return row == (1,)
    except (OSError, ValueError, sqlite3.Error, TypeError, RuntimeError):
        return False


async def handle_healthz(_request: web.Request) -> web.Response:
    """Unauthenticated, minimal readiness endpoint for reverse proxies and monitoring."""
    from signal_bot.config import settings

    paths = {
        "bot_db": settings.DB_FILE,
        "site_db": settings.SITE_DB_FILE,
        "notify_db": settings.NOTIFY_DB_FILE,
    }
    results = await asyncio.gather(
        *(asyncio.to_thread(_sqlite_read_check, path) for path in paths.values())
    )
    checks = {
        name: ("ok" if healthy else "error")
        for name, healthy in zip(paths, results)
    }
    from signal_bot.services import worker_monitor
    worker_health = worker_monitor.health_snapshot()
    checks["workers"] = worker_health["status"]
    ready = all(results) and worker_health["status"] == "ok"
    return web.json_response(
        {"status": "ok" if ready else "unavailable", "checks": checks},
        status=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )


async def handle_retired_webapp(_request: web.Request) -> web.Response:
    return web.json_response(
        {"error": "Legacy Mini App retired"},
        status=410,
        headers={"Cache-Control": "no-store"},
    )


def register_runtime(app: web.Application):
    """Minimal bot runtime; legacy CMS/auth/payment routes are not exposed."""
    app.middlewares.append(_error_backstop_mw)
    app.middlewares.append(_security_headers_mw)
    app.router.add_get("/healthz", handle_healthz)
    app.router.add_get("/", handle_retired_webapp)
    # Temporary managed media route until website media integration.
    app.router.add_get("/static/uploads/{filename}", handle_local_upload, name="local_upload")


