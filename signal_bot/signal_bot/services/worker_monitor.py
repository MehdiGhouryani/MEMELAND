"""Process-local heartbeats for scheduled workers and deployment readiness."""
from __future__ import annotations

import asyncio
import inspect
import threading
import time
from functools import wraps

REQUIRED_WORKERS = (
    "notification_outbox",
    "durable_sync",
    "entry_price",
    "announce_sweep",
)
_MIN_STALE_SECONDS = 60.0
_MAX_ERROR_LENGTH = 240

_LOCK = threading.RLock()
_WORKERS: dict[str, dict] = {}
_SCHEDULER_AVAILABLE: bool | None = None


def set_scheduler_available(available: bool) -> None:
    global _SCHEDULER_AVAILABLE
    with _LOCK:
        _SCHEDULER_AVAILABLE = bool(available)


def register_worker(
    name: str,
    *,
    interval_sec: float,
    first_delay_sec: float = 0.0,
    required: bool | None = None,
    now: float | None = None,
) -> None:
    clean_name = str(name or "").strip()
    interval = float(interval_sec)
    first_delay = max(0.0, float(first_delay_sec))
    if not clean_name:
        raise ValueError("worker name is required")
    if interval <= 0:
        raise ValueError("worker interval must be positive")

    t = time.monotonic() if now is None else float(now)
    is_required = clean_name in REQUIRED_WORKERS if required is None else bool(required)
    _WORKERS[clean_name] = {
        "name": clean_name,
        "interval_sec": interval,
        "required": is_required,
        "registered_at": t,
        "startup_deadline": t + max(_MIN_STALE_SECONDS, first_delay + interval * 2.0 + 5.0),
        "stale_after_sec": max(_MIN_STALE_SECONDS, interval * 3.0),
        "last_started_at": None,
        "last_success_at": None,
        "last_failure_at": None,
        "run_count": 0,
        "failure_count": 0,
        "consecutive_failures": 0,
        "duration_ms": None,
        "last_error": None,
        "running": False,
    }
    with _LOCK:
        if clean_name in _WORKERS:
            raise ValueError(f"worker already registered: {clean_name}")
        _WORKERS[clean_name] = {
            "name": clean_name,
            "interval_sec": interval,
            "required": is_required,
            "registered_at": t,
            "startup_deadline": t + max(_MIN_STALE_SECONDS, first_delay + interval * 2.0 + 5.0),
            "stale_after_sec": max(_MIN_STALE_SECONDS, interval * 3.0),
            "last_started_at": None,
            "last_success_at": None,
            "last_failure_at": None,
            "run_count": 0,
            "failure_count": 0,
            "consecutive_failures": 0,
            "duration_ms": None,
            "last_error": None,
            "running": False,
        }


def record_started(name: str, now: float | None = None) -> None:
    t = time.monotonic() if now is None else float(now)
    with _LOCK:
        state = _WORKERS.get(name)
        if state is not None:
            state["last_started_at"] = t
            state["run_count"] += 1
            state["running"] = True


def record_success(name: str, now: float | None = None) -> None:
    t = time.monotonic() if now is None else float(now)
    with _LOCK:
        state = _WORKERS.get(name)
        if state is None:
            return
        started = state["last_started_at"]
        if started is not None:
            state["duration_ms"] = round(max(0.0, t - started) * 1000.0, 1)
        state["last_success_at"] = t
        state["running"] = False
        state["consecutive_failures"] = 0
        state["last_error"] = None


def record_failure(name: str, error: BaseException, now: float | None = None) -> None:
    t = time.monotonic() if now is None else float(now)
    description = f"{type(error).__name__}: {error}".replace("\n", " ").replace("\r", " ")
    with _LOCK:
        state = _WORKERS.get(name)
        if state is None:
            return
        started = state["last_started_at"]
        if started is not None:
            state["duration_ms"] = round(max(0.0, t - started) * 1000.0, 1)
        state["last_failure_at"] = t
        state["failure_count"] += 1
        state["consecutive_failures"] += 1
        state["last_error"] = description[:_MAX_ERROR_LENGTH]
        state["running"] = False


def record_cancelled(name: str) -> None:
    with _LOCK:
        state = _WORKERS.get(name)
        if state is not None:
            state["running"] = False


def wrap_job(name: str, callback):
    """Wrap a JobQueue callback and record start, success, failure and duration."""
    @wraps(callback)
    async def tracked(context):
        record_started(name)
        try:
            result = callback(context)
            if inspect.isawaitable(result):
                result = await result
        except asyncio.CancelledError:
            record_cancelled(name)
            raise
        except Exception as error:
            record_failure(name, error)
            raise
        record_success(name)
        return result

    tracked.__name__ = f"tracked_{name}"
    return tracked


def _age(now: float, timestamp: float | None) -> int | None:
    if timestamp is None:
        return None
    return max(0, int(now - timestamp))


def _worker_status(state: dict, now: float) -> str:
    last_success = state["last_success_at"]
    stale_after = state["stale_after_sec"]
    if last_success is None:
        return "starting" if now <= state["startup_deadline"] else "stale"
    started = state["last_started_at"]
    if state["running"] and started is not None and now - started > stale_after:
        return "stale"
    if now - last_success > stale_after:
        return "stale"
    if state["consecutive_failures"] >= 3:
        return "degraded"
    return "ok"


def health_snapshot(now: float | None = None) -> dict:
    t = time.monotonic() if now is None else float(now)
    with _LOCK:
        scheduler_available = _SCHEDULER_AVAILABLE
        states = [dict(value) for _, value in sorted(_WORKERS.items())]

    by_name = {state["name"]: state for state in states}
    missing = [name for name in REQUIRED_WORKERS if name not in by_name]
    required_states = {
        name: _worker_status(by_name[name], t)
        for name in REQUIRED_WORKERS
        if name in by_name
    }

    if scheduler_available is False:
        overall = "unavailable"
    elif scheduler_available is not True or missing:
        overall = "unconfigured"
    elif any(value in ("stale", "degraded") for value in required_states.values()):
        overall = "degraded"
    elif any(value == "starting" for value in required_states.values()):
        overall = "starting"
    else:
        overall = "ok"

    workers = []
    for state in states:
        workers.append({
            "name": state["name"],
            "required": state["required"],
            "status": _worker_status(state, t),
            "interval_sec": state["interval_sec"],
            "run_count": state["run_count"],
            "failure_count": state["failure_count"],
            "consecutive_failures": state["consecutive_failures"],
            "running": state["running"],
            "last_success_age_sec": _age(t, state["last_success_at"]),
            "last_started_age_sec": _age(t, state["last_started_at"]),
            "duration_ms": state["duration_ms"],
            "last_error": state["last_error"],
        })

    required_healthy = sum(value == "ok" for value in required_states.values())
    return {
        "status": overall,
        "scheduler_available": scheduler_available,
        "required_total": len(REQUIRED_WORKERS),
        "required_healthy": required_healthy,
        "missing_workers": missing,
        "workers": workers,
    }


def reset_for_tests() -> None:
    global _SCHEDULER_AVAILABLE
    with _LOCK:
        _WORKERS.clear()
        _SCHEDULER_AVAILABLE = None
