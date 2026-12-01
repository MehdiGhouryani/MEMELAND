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
from signal_bot.services import worker_monitor


async def main() -> int:
    worker_monitor.reset_for_tests()
    worker_monitor.set_scheduler_available(True)
    for worker_name in worker_monitor.REQUIRED_WORKERS:
        worker_monitor.register_worker(worker_name, interval_sec=1, first_delay_sec=0)
        worker_monitor.record_started(worker_name)
        worker_monitor.record_success(worker_name)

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
                  "checks": {"bot_db": "ok", "site_db": "ok", "notify_db": "ok", "workers": "ok"},
              })
        check("health response is not cached",
              response.headers.get("Cache-Control") == "no-store")

        for _ in range(3):
            worker_monitor.record_failure("durable_sync", RuntimeError("injected worker failure"))
        response = await client.get("/healthz")
        body = await response.json()
        check("repeated core-worker failures produce HTTP 503", response.status == 503)
        check("health response reports degraded worker state", body["checks"]["workers"] == "degraded")

        worker_monitor.record_started("durable_sync")
        worker_monitor.record_success("durable_sync")
        response = await client.get("/healthz")
        check("successful worker heartbeat restores readiness", response.status == 200)
        DB_PATHS["NOTIFY_DB_FILE"].unlink()
        response = await client.get("/healthz")
        body = await response.json()
        serialized = json.dumps(body, ensure_ascii=False)
        check("missing database produces HTTP 503", response.status == 503)
        check("failure identifies only the failed logical check",
              body == {
                  "status": "unavailable",
                  "checks": {"bot_db": "ok", "site_db": "ok", "notify_db": "error", "workers": "ok"},
              })
        check("failure response does not expose filesystem paths",
              str(DATA) not in serialized and "signals.db" not in serialized)
        check("read-only probe does not recreate the missing database",
              not DB_PATHS["NOTIFY_DB_FILE"].exists())
    finally:
        await client.close()
        TEMP.cleanup()
        worker_monitor.reset_for_tests()

    print(f"Health endpoint tests: {10 - len(failures)}/10 passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
