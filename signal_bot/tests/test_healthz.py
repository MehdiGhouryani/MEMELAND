#!/usr/bin/env python3
"""Readiness endpoint: checks SQLite availability without creating files or leaking paths."""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMP = tempfile.TemporaryDirectory(prefix="memeland-healthz-")
DATA = Path(TEMP.name)
DB_PATHS = {
    "DB_FILE": DATA / "signals.db",
    "SITE_DB_FILE": DATA / "site.db",
    "NOTIFY_DB_FILE": DATA / "notify.db",
}

os.environ.update({
    "BOT_TOKEN": "123456:LOCAL-HEALTHZ-TEST-TOKEN",
    "ADMIN_IDS": "1",
    **{name: str(path) for name, path in DB_PATHS.items()},
})
sys.path.insert(0, str(ROOT))

for path in DB_PATHS.values():
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE health_probe (value INTEGER)")

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from signal_bot.site import routes


async def main() -> int:
    app = web.Application()
    routes.register(app)
    server = TestServer(app)
    client = TestClient(server)
    await client.start_server()
    failures = []

    def check(name: str, condition: bool) -> None:
        print(("PASS " if condition else "FAIL ") + name)
        if not condition:
            failures.append(name)

    try:
        response = await client.get("/healthz")
        body = await response.json()
        check("all three databases produce HTTP 200", response.status == 200)
        check("healthy response reports only named status checks",
              body == {
                  "status": "ok",
                  "checks": {"bot_db": "ok", "site_db": "ok", "notify_db": "ok"},
              })
        check("health response is not cached",
              response.headers.get("Cache-Control") == "no-store")

        DB_PATHS["NOTIFY_DB_FILE"].unlink()
        response = await client.get("/healthz")
        body = await response.json()
        serialized = json.dumps(body, ensure_ascii=False)
        check("missing database produces HTTP 503", response.status == 503)
        check("failure identifies only the failed logical check",
              body == {
                  "status": "unavailable",
                  "checks": {"bot_db": "ok", "site_db": "ok", "notify_db": "error"},
              })
        check("failure response does not expose filesystem paths",
              str(DATA) not in serialized and "signals.db" not in serialized)
        check("read-only probe does not recreate the missing database",
              not DB_PATHS["NOTIFY_DB_FILE"].exists())
    finally:
        await client.close()
        TEMP.cleanup()

    print(f"Health endpoint tests: {7 - len(failures)}/7 passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
