#!/usr/bin/env python3
"""Regression tests for scheduled-worker heartbeats and readiness state."""
from __future__ import annotations

import asyncio
import sys
import time
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from signal_bot.services import worker_monitor

RESULTS = []


def check(name: str, condition: bool) -> None:
    RESULTS.append((name, bool(condition)))
    print(("PASS " if condition else "FAIL ") + name)


async def main() -> int:
    worker_monitor.reset_for_tests()
    check("scheduler is unconfigured before application startup",
          worker_monitor.health_snapshot()["status"] == "unconfigured")

    worker_monitor.set_scheduler_available(True)
    for name in worker_monitor.REQUIRED_WORKERS[:-1]:
        worker_monitor.register_worker(name, interval_sec=5, first_delay_sec=0)
    check("missing required worker is detected",
          worker_monitor.health_snapshot()["status"] == "unconfigured")

    worker_monitor.register_worker(
        worker_monitor.REQUIRED_WORKERS[-1], interval_sec=5, first_delay_sec=0
    )
    check("registered workers wait for their first successful run",
          worker_monitor.health_snapshot()["status"] == "starting")

    for name in worker_monitor.REQUIRED_WORKERS:
        worker_monitor.record_started(name)
        worker_monitor.record_success(name)
    healthy = worker_monitor.health_snapshot()
    check("all core workers reporting makes readiness healthy",
          healthy["status"] == "ok"
          and healthy["required_healthy"] == healthy["required_total"])


    worker_monitor.register_worker("vip_expiry", interval_sec=3600, first_delay_sec=60, required=False)
    worker_monitor.record_failure("vip_expiry", RuntimeError("optional job probe"))
    with_optional_failure = worker_monitor.health_snapshot()
    optional_worker = next(
        w for w in with_optional_failure["workers"] if w["name"] == "vip_expiry"
    )
    check("optional scheduled jobs are visible without weakening core readiness",
          with_optional_failure["status"] == "ok"
          and optional_worker["required"] is False
          and optional_worker["failure_count"] == 1)

    for _ in range(3):
        worker_monitor.record_failure("durable_sync", RuntimeError("simulated failure"))
    degraded = worker_monitor.health_snapshot()
    durable = next(w for w in degraded["workers"] if w["name"] == "durable_sync")
    check("three consecutive unhandled failures degrade readiness",
          degraded["status"] == "degraded" and durable["status"] == "degraded")

    worker_monitor.record_started("durable_sync")
    worker_monitor.record_success("durable_sync")
    check("successful run clears the consecutive-failure state",
          worker_monitor.health_snapshot()["status"] == "ok")

    stale = worker_monitor.health_snapshot(now=time.monotonic() + 61)
    check("stale worker heartbeat degrades readiness",
          stale["status"] == "degraded"
          and any(w["status"] == "stale" for w in stale["workers"] if w["required"]))

    worker_monitor.set_scheduler_available(False)
    check("missing scheduler is never reported as ready",
          worker_monitor.health_snapshot()["status"] == "unavailable")

    worker_monitor.reset_for_tests()
    worker_monitor.set_scheduler_available(True)
    worker_monitor.register_worker("wrapper_probe", interval_sec=5, required=False)

    async def broken_callback(_context):
        raise RuntimeError("wrapper test failure")

    wrapped = worker_monitor.wrap_job("wrapper_probe", broken_callback)
    try:
        await wrapped(None)
    except RuntimeError:
        pass
    worker = next(w for w in worker_monitor.health_snapshot()["workers"]
                  if w["name"] == "wrapper_probe")
    check("wrapper records callback failure and does not leave a running lease",
          worker["failure_count"] == 1
          and worker["consecutive_failures"] == 1
          and worker["running"] is False
          and "wrapper test failure" in worker["last_error"])

    async def healthy_callback(_context):
        return "ok"

    await worker_monitor.wrap_job("wrapper_probe", healthy_callback)(None)
    worker = next(w for w in worker_monitor.health_snapshot()["workers"]
                  if w["name"] == "wrapper_probe")
    check("wrapper records success and clears the error streak",
          worker["run_count"] == 2
          and worker["consecutive_failures"] == 0
          and worker["last_success_age_sec"] is not None)

    # Persisted, rate-limited alert/recovery transitions.
    worker_monitor.reset_for_tests()
    worker_monitor.set_scheduler_available(True)
    for name in worker_monitor.REQUIRED_WORKERS:
        worker_monitor.register_worker(name, interval_sec=5, first_delay_sec=0)
        worker_monitor.record_started(name)
        worker_monitor.record_success(name)

    for _ in range(3):
        worker_monitor.record_failure("durable_sync", RuntimeError("watchdog failure"))
    stored = {"value": "{}"}
    sent_messages = []

    def fake_get_flag(_key, _default="0"):
        return stored["value"]

    def fake_set_flag(_key, value):
        stored["value"] = value

    async def fake_send(_bot, *, chat_id, text, **_kwargs):
        sent_messages.append((chat_id, text))
        return True

    with patch("signal_bot.db.notify_repo.get_flag", side_effect=fake_get_flag), \
         patch("signal_bot.db.notify_repo.set_flag", side_effect=fake_set_flag):
        ctx = SimpleNamespace(bot=object())
        first_alert = await worker_monitor.watchdog_job(
            ctx, now=1000, admin_ids=(9001, 9002), send_message=fake_send
        )
        repeated = await worker_monitor.watchdog_job(
            ctx, now=1001, admin_ids=(9001, 9002), send_message=fake_send
        )
        check("watchdog هنگام افت سلامت یک هشدار برای مدیران می‌فرستد",
              first_alert["action"] == "alert" and first_alert["sent"]
              and len(sent_messages) == 2
              and all("/diag" in item[1] for item in sent_messages))
        check("هشدار تکراری تا پایان cooldown ارسال نمی‌شود",
              repeated["action"] == "throttled" and len(sent_messages) == 2)

        worker_monitor.record_started("durable_sync")
        worker_monitor.record_success("durable_sync")
        recovered = await worker_monitor.watchdog_job(
            ctx, now=1002, admin_ids=(9001, 9002), send_message=fake_send
        )
        healthy_again = await worker_monitor.watchdog_job(
            ctx, now=1003, admin_ids=(9001, 9002), send_message=fake_send
        )
        check("watchdog پس از بازیابی یک پیام recovery می‌فرستد",
              recovered["action"] == "recovery" and recovered["sent"]
              and len(sent_messages) == 4
              and "بازیابی شد" in sent_messages[-1][1])
        check("پس از recovery هشدار یا recovery تکراری ساخته نمی‌شود",
              healthy_again["action"] == "healthy" and len(sent_messages) == 4
              and stored["value"] == "{}")

    worker_monitor.reset_for_tests()
    failures = [name for name, passed in RESULTS if not passed]
    print(f"Worker monitor tests: {len(RESULTS) - len(failures)}/{len(RESULTS)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
