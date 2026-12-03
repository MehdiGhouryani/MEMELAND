#!/usr/bin/env python3
"""Read-only operations dashboard: authorization, redaction, and degraded-state tests."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

TMP = tempfile.TemporaryDirectory(prefix="memeland-operations-health-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("BOT_TOKEN", "123456:OPERATIONS-HEALTH-TEST")
os.environ["ADMIN_IDS"] = "992000001"
os.environ["DB_FILE"] = str(Path(TMP.name) / "signals.db")
os.environ["SITE_DB_FILE"] = str(Path(TMP.name) / "site.db")
os.environ["NOTIFY_DB_FILE"] = str(Path(TMP.name) / "notify.db")
sys.path.insert(0, str(ROOT))

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from signal_bot.services import durable_sync, entry_price_queue, outbox, payment_ipn, worker_monitor
from signal_bot.site import routes


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


async def main_async() -> None:
    worker_monitor.reset_for_tests()
    worker_monitor.set_scheduler_available(True)
    for name in worker_monitor.REQUIRED_WORKERS:
        worker_monitor.register_worker(name, interval_sec=5, first_delay_sec=0)
        worker_monitor.record_started(name)
        worker_monitor.record_success(name)

    worker_monitor.register_worker(
        "vip_expiry", interval_sec=3600, first_delay_sec=60, required=False
    )
    worker_monitor.record_failure("vip_expiry", RuntimeError("PRIVATE_WORKER_ERROR"))
    app = web.Application()
    routes.register(app)
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        with patch.object(routes, "_require_admin", return_value=None):
            response = await client.get("/site/operations/health")
            check("anonymous request is rejected", response.status == 403)
        with patch.object(routes, "_require_admin", return_value={"is_super_admin": False}):
            response = await client.get("/site/operations/health")
            check("regular admin is rejected; endpoint is superadmin-only", response.status == 403)

        outbox_snapshot = {
            "pending": 2, "sending": 1, "dead": 0, "sent_24h": 9,
            "blocked_users": 1, "recovered_24h": 1, "recovered_total": 3,
            "retrying": 1, "oldest_active_age_sec": 12,
            "enabled": True, "dry_run": False, "last_error": "PRIVATE_QUEUE_ERROR",
        }
        entry_snapshot = {
            "pending": 3, "processing": 1, "done": 40, "dead": 0,
            "recovered_24h": 2, "recovered_total": 5,
            "oldest_active_age_sec": 21, "last_error": "PRIVATE_ENTRY_ERROR",
        }
        payment_snapshot = {
            "events": 10, "pending": 1, "sending": 0, "sent": 9, "dead": 0,
            "review": 0, "review_reasons": {"private_reason": 4},
            "oldest_active_age_sec": 5, "last_error": "PRIVATE_PAYMENT_ERROR",
        }
        durable_snapshot = {
            source: {
                "pending": 2, "processing": 1, "active": 3, "retrying": 1,
                "max_attempts": 2, "oldest_active_age_sec": 15,
                "last_error": "PRIVATE_SYNC_ERROR",
            }
            for source in ("bot", "site")
        }
        log_snapshot = {"size_kb": 12, "errors": 1, "warnings": 2}
        with (
            patch.object(routes, "_require_admin", return_value={"is_super_admin": True}),
            patch.object(routes, "_sqlite_read_check", return_value=True),
            patch.object(outbox, "stats", return_value=outbox_snapshot),
            patch.object(entry_price_queue, "stats", return_value=entry_snapshot),
            patch.object(payment_ipn, "stats", return_value=payment_snapshot),
            patch.object(durable_sync, "pending_health", return_value=durable_snapshot),
            patch("signal_bot.logger.log_stats", return_value=log_snapshot),
        ):
            response = await client.get("/site/operations/health")
            body = await response.json()
            serialized = json.dumps(body, ensure_ascii=False)
            check("verified superadmin receives HTTP 200", response.status == 200)
            cache_control = response.headers.get("Cache-Control", "").lower()
            check("response uses private no-store cache policy",
                  "no-store" in cache_control and "private" in cache_control
                  and "no-cache" in cache_control)
            check("all SQLite components are represented without file paths",
                  set(body.get("databases", {})) == {"bot_db", "site_db", "notify_db"}
                  and all(value == "ok" for value in body["databases"].values())
                  and TMP.name not in serialized)
            check("worker heartbeat is included but private error text is redacted",
                  any(row["name"] == "vip_expiry" and row["has_last_error"]
                      for row in body["workers"]["workers"])
                  and "PRIVATE_WORKER_ERROR" not in serialized)
            check("queue metrics are whitelisted and include all four subsystems",
                  set(body["queues"]) == {
                      "notification_outbox", "durable_sync", "entry_price", "payment_ipn"
                  }
                  and body["queues"]["notification_outbox"]["pending"] == 2
                  and body["queues"]["durable_sync"]["bot"]["retrying"] == 1
                  and "PRIVATE_QUEUE_ERROR" not in serialized
                  and "PRIVATE_SYNC_ERROR" not in serialized
                  and "review_reasons" not in serialized)
            check("log counts are present without log file details",
                  body["logs"]["errors"] == 1 and body["logs"]["warnings"] == 2
                  and "PRIVATE_PAYMENT_ERROR" not in serialized)
            check("backup automation gap is explicitly reported",
                  body["backups"]["schedule_status"] == "not_configured"
                  and body["backups"]["pre_release_backup"] is True)
            check("healthy core services produce an OK top-level snapshot",
                  body["status"] == "ok")

        with (
            patch.object(routes, "_require_admin", return_value={"is_super_admin": True}),
            patch.object(routes, "_sqlite_read_check", side_effect=[True, False, True]),
            patch.object(outbox, "stats", return_value=outbox_snapshot),
            patch.object(entry_price_queue, "stats", return_value=entry_snapshot),
            patch.object(payment_ipn, "stats", return_value=payment_snapshot),
            patch.object(durable_sync, "pending_health", return_value=durable_snapshot),
            patch("signal_bot.logger.log_stats", return_value=log_snapshot),
        ):
            response = await client.get("/site/operations/health")
            degraded = await response.json()
            check("a failed SQLite probe degrades the read-only dashboard",
                  response.status == 200 and degraded["status"] == "degraded"
                  and degraded["databases"]["site_db"] == "error")

        resources = [resource.canonical for resource in app.router.resources()]
        check("superadmin operations endpoint is registered",
              "/site/operations/health" in resources)
    finally:
        await client.close()
        worker_monitor.reset_for_tests()
        TMP.cleanup()


if __name__ == "__main__":
    asyncio.run(main_async())
