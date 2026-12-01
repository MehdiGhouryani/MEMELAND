#!/usr/bin/env python3
"""Regression tests for scheduled-worker heartbeats and readiness state."""
from __future__ import annotations

import asyncio
import sys
import time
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

    worker_monitor.reset_for_tests()
    failures = [name for name, passed in RESULTS if not passed]
    print(f"Worker monitor tests: {len(RESULTS) - len(failures)}/{len(RESULTS)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
