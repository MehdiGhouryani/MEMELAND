"""Durable queue for resolving a signal's initial token entry price.

The signal row and this job are enqueued in the same SQLite transaction by
site.signals. Telegram/API request handlers never launch fire-and-forget tasks.
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone

from signal_bot.logger import logger
from signal_bot.site.db import get_db

BATCH_SIZE = 10
MAX_ATTEMPTS = 8
LEASE_SECONDS = 120
BASE_BACKOFF_SECONDS = 15
MAX_BACKOFF_SECONDS = 900


def _address(value) -> str:
    return str(value or "").strip()


def _retry_delay(attempt: int) -> int:
    return min(MAX_BACKOFF_SECONDS, BASE_BACKOFF_SECONDS * (2 ** max(0, attempt - 1)))


def _error_text(error) -> str:
    return str(error).replace("\n", " ")[:350] or type(error).__name__


def _finish_retry(signal_id: int, contract_address: str, attempts: int,
                  error: str, now: float) -> str:
    """Return a claimed job to pending or mark it dead after the retry budget."""
    status = "dead" if attempts >= MAX_ATTEMPTS else "pending"
    next_try = now + _retry_delay(attempts) if status == "pending" else now
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        changed = conn.execute(
            """UPDATE entry_price_jobs
               SET status=?, next_try_at=?, lease_until=NULL, updated_at=?, last_error=?
               WHERE signal_id=? AND status='processing' AND lower(contract_address)=lower(?)""",
            (status, next_try, now, error, signal_id, contract_address),
        ).rowcount
        conn.commit()
        return status if changed else "superseded"
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _finish_success(signal_id: int, contract_address: str, chain: str,
                    price: float, now: float) -> str:
    """Atomically store the first price and complete the matching job.

    A result for an old contract address must never overwrite a newer edit or
    a manually supplied entry price.
    """
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute(
            "SELECT status, contract_address FROM entry_price_jobs WHERE signal_id=?",
            (signal_id,),
        ).fetchone()
        if (
            job is None
            or job[0] != "processing"
            or _address(job[1]).lower() != _address(contract_address).lower()
        ):
            conn.commit()
            return "superseded"

        current = conn.execute(
            "SELECT contract_address, entry_price FROM signals WHERE id=?",
            (signal_id,),
        ).fetchone()
        result = "skipped"
        note = "signal missing or contract changed before price lookup completed"
        if (
            current is not None
            and _address(current[0]).lower() == _address(contract_address).lower()
            and current[1] is None
        ):
            stamp = datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None).isoformat()
            changed = conn.execute(
                """UPDATE signals
                   SET chain=?, entry_price=?, current_price=?, price_updated_at=?
                   WHERE id=? AND lower(contract_address)=lower(?) AND entry_price IS NULL""",
                (chain, price, price, stamp, signal_id, contract_address),
            ).rowcount
            if changed:
                result = "completed"
                note = None
            else:
                note = "entry price was set by another operation before completion"

        conn.execute(
            """UPDATE entry_price_jobs
               SET status='done', lease_until=NULL, updated_at=?, completed_at=?,
                   last_error=?
               WHERE signal_id=? AND status='processing'
                 AND lower(contract_address)=lower(?)""",
            (now, datetime.fromtimestamp(now, timezone.utc).isoformat(),
             note, signal_id, contract_address),
        )
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _claim_batch(now: float, batch_size: int) -> tuple[list[dict], dict]:
    """Recover expired leases and claim due jobs under one write lock."""
    stats = {"picked": 0, "recovered": 0, "dead": 0}
    claimed = []
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        expired = conn.execute(
            """SELECT signal_id, contract_address, attempts
               FROM entry_price_jobs
               WHERE status='processing' AND (lease_until IS NULL OR lease_until<=?)
               ORDER BY COALESCE(lease_until, 0) LIMIT ?""",
            (now, batch_size * 4),
        ).fetchall()
        for signal_id, contract_address, attempts in expired:
            attempts = int(attempts or 0)
            note = (
                "worker lease expired; previous lookup result was not committed; "
                "safe to retry price lookup"
            )
            if attempts >= MAX_ATTEMPTS:
                status = "dead"
                stats["dead"] += 1
            else:
                status = "pending"
                stats["recovered"] += 1
            conn.execute(
                """UPDATE entry_price_jobs
                   SET status=?, next_try_at=?, lease_until=NULL, updated_at=?,
                       recovery_count=recovery_count+1, last_recovered_at=?, last_error=?
                   WHERE signal_id=? AND status='processing'""",
                (status, now, now, now, note, signal_id),
            )

        rows = conn.execute(
            """SELECT signal_id, contract_address, attempts
               FROM entry_price_jobs
               WHERE status='pending' AND next_try_at<=?
               ORDER BY created_at, signal_id LIMIT ?""",
            (now, batch_size),
        ).fetchall()
        for signal_id, contract_address, attempts in rows:
            next_attempt = int(attempts or 0) + 1
            changed = conn.execute(
                """UPDATE entry_price_jobs
                   SET status='processing', attempts=?, lease_until=?,
                       last_attempt_at=?, updated_at=?
                   WHERE signal_id=? AND status='pending' AND next_try_at<=?""",
                (next_attempt, now + LEASE_SECONDS, now, now, signal_id, now),
            ).rowcount
            if changed:
                claimed.append({
                    "signal_id": signal_id,
                    "contract_address": contract_address,
                    "attempts": next_attempt,
                })
        conn.commit()
        stats["picked"] = len(claimed)
        return claimed, stats
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


async def process_batch(*, now: float | None = None, batch_size: int = BATCH_SIZE,
                        detector=None) -> dict:
    """Process a bounded batch; network errors and missing prices are retried."""
    t = time.time() if now is None else float(now)
    stats = {
        "picked": 0, "completed": 0, "skipped": 0, "retry": 0,
        "dead": 0, "recovered": 0,
    }
    claimed, claim_stats = _claim_batch(t, max(1, int(batch_size)))
    stats.update(claim_stats)

    if detector is None:
        from signal_bot.services.price_feed import detect_chain_and_price
        detector = detect_chain_and_price

    for job in claimed:
        signal_id = int(job["signal_id"])
        contract_address = _address(job["contract_address"])
        attempts = int(job["attempts"])
        try:
            chain, raw_price = await detector(contract_address)
            try:
                price = float(raw_price)
            except (TypeError, ValueError, OverflowError):
                price = float("nan")
            chain_value = str(chain or "").strip()
            if not chain_value or not math.isfinite(price) or price <= 0:
                status = _finish_retry(
                    signal_id, contract_address, attempts,
                    "price or supported chain was not returned by provider", t,
                )
            else:
                result = _finish_success(
                    signal_id, contract_address, chain_value, price, t,
                )
                if result == "completed":
                    stats["completed"] += 1
                    logger.info(
                        f"EntryPriceSet: sid={signal_id} chain={chain} price={price}"
                    )
                elif result == "skipped":
                    stats["skipped"] += 1
                continue
        except Exception as error:
            status = _finish_retry(
                signal_id, contract_address, attempts,
                f"{type(error).__name__}: {_error_text(error)}", t,
            )
            logger.warning(
                f"EntryPriceFetchRetry: sid={signal_id} attempt={attempts} "
                f"status={status} error={_error_text(error)}"
            )

        if status == "pending":
            stats["retry"] += 1
        elif status == "dead":
            stats["dead"] += 1
            logger.error(
                f"EntryPriceFetchDead: sid={signal_id} attempts={attempts} "
                f"error=retry_budget_exhausted"
            )

    return stats


def stats(now: float | None = None) -> dict:
    """Small operational snapshot for /diag."""
    t = time.time() if now is None else float(now)
    conn = get_db()
    try:
        counts = dict(conn.execute(
            "SELECT status, COUNT(*) FROM entry_price_jobs GROUP BY status"
        ).fetchall())
        recovery = conn.execute(
            """SELECT COALESCE(SUM(recovery_count), 0),
                      COALESCE(SUM(CASE WHEN last_recovered_at>=? THEN 1 ELSE 0 END), 0)
               FROM entry_price_jobs""",
            (t - 86400,),
        ).fetchone()
        oldest = conn.execute(
            "SELECT MIN(created_at) FROM entry_price_jobs WHERE status IN ('pending','processing')"
        ).fetchone()[0]
        last_error = conn.execute(
            "SELECT last_error FROM entry_price_jobs WHERE last_error IS NOT NULL "
            "ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    return {
        "pending": counts.get("pending", 0),
        "processing": counts.get("processing", 0),
        "done": counts.get("done", 0),
        "dead": counts.get("dead", 0),
        "recovered_total": int(recovery[0] or 0),
        "recovered_24h": int(recovery[1] or 0),
        "oldest_active_age_sec": max(0, int(t - oldest)) if oldest is not None else 0,
        "last_error": last_error[0] if last_error else None,
    }


async def entry_price_job(context) -> None:
    """Periodic application-job wrapper."""
    try:
        result = await process_batch()
        if any(result.get(key) for key in ("picked", "recovered", "dead")):
            logger.info(f"EntryPriceQueue: {result}")
    except Exception as error:
        logger.error(f"EntryPriceQueueJobErr: {type(error).__name__}: {error}")
