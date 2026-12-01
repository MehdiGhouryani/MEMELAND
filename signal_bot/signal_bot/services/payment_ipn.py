"""Durable, idempotent NOWPayments IPN handling and notification delivery.

Payment state changes and notification intents are committed atomically in the
bot SQLite database. Telegram delivery is a separate at-least-once operation.
"""
from __future__ import annotations

import hashlib
import html
import json
import time
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone

from signal_bot.db.connection import get_db
from signal_bot.logger import logger

# NOWPayments final states are deliberately conservative:
# only "finished" means the payment has reached the merchant wallet.
_FINAL_STATUS_MAP = {
    "finished": "paid",
    "failed": "failed",
    "expired": "failed",
    "refunded": "refunded",
}
_NON_FINAL_STATUSES = {
    "waiting", "confirming", "confirmed", "sending", "partially_paid",
}
MAX_NOTIFICATION_ATTEMPTS = 8
NOTIFICATION_BATCH_SIZE = 20
NOTIFICATION_LEASE_SECONDS = 120
NOTIFICATION_BASE_BACKOFF_SECONDS = 15
NOTIFICATION_MAX_BACKOFF_SECONDS = 900


def normalize_status(raw_status) -> str:
    """Return paid/failed/refunded/pending/unknown without treating progress as paid."""
    status = str(raw_status or "").strip().lower()
    if status in _FINAL_STATUS_MAP:
        return _FINAL_STATUS_MAP[status]
    if status in _NON_FINAL_STATUSES:
        return "pending"
    return "unknown"


def _event_key(order_id: str, payment_id: str | None, raw_status: str) -> str:
    # Provider callbacks do not expose a documented stable event UUID in the
    # payload shape used by this integration. Payment+order+status is stable
    # across duplicate deliveries and still distinguishes separate payments.
    value = "\0".join(("nowpayments", order_id, payment_id or "", raw_status))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _notification_key(event_key: str, chat_id: int, role: str) -> str:
    value = "\0".join((event_key, str(chat_id), role))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _price_amount_matches(expected_amount, payload: dict) -> bool:
    """Require the signed order price to match the amount stored locally."""
    if expected_amount is None or payload.get("price_amount") is None:
        return False
    try:
        expected = Decimal(str(expected_amount))
        received = Decimal(str(payload["price_amount"]))
        if not expected.is_finite() or not received.is_finite() or expected <= 0 or received <= 0:
            return False
        tolerance = max(Decimal("0.00000001"), abs(expected) * Decimal("0.000001"))
        return abs(expected - received) <= tolerance
    except (InvalidOperation, TypeError, ValueError):
        return False


def _amount_label(value) -> str:
    try:
        number = float(value)
        if number.is_integer():
            return html.escape(f"{int(number):,}")
        return html.escape(f"{number:,.4f}".rstrip("0").rstrip("."))
    except (TypeError, ValueError, OverflowError):
        return html.escape(str(value or "—"))


def _queue_notification(conn, event_key: str, chat_id: int, role: str, text: str, now: float) -> None:
    if chat_id is None:
        return
    conn.execute(
        """INSERT OR IGNORE INTO payment_notification_outbox
           (notification_key, event_key, chat_id, role, text, parse_mode,
            status, attempts, next_try_at, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 'HTML', 'pending', 0, ?, ?, ?)""",
        (_notification_key(event_key, int(chat_id), role), event_key, int(chat_id),
         role, text, now, now, now),
    )


def _queue_transition_notifications(conn, event_key: str, order_id: str,
                                    payment_type: str, state: str,
                                    payment_row: dict, now: float) -> int:
    """Create notification intents inside the same transaction as the payment transition."""
    from signal_bot.config import settings

    queued = 0
    amount = _amount_label(payment_row.get("amount"))
    order = html.escape(order_id)
    if payment_type == "pool":
        user_id = int(payment_row["user_id"])
        if state == "paid":
            user_text = (
                "✅  <b>پرداخت شما به استخر جایزه تأیید شد!</b>\n\n"
                "ممنون از حمایتت 🙏"
            )
            admin_text = (
                "💰  <b>پرداخت استخر جایزه تکمیل شد.</b>\n"
                f"👤 {user_id}\nسفارش: <code>{order}</code>\nمبلغ: {amount}"
            )
        elif state == "failed":
            user_text = (
                "⚠️ <b>پرداخت استخر جایزه تکمیل نشد.</b>\n"
                "وضعیت پرداخت ناموفق یا منقضی شده است. در صورت کسر وجه، با پشتیبانی تماس بگیرید."
            )
            admin_text = (
                "⚠️ <b>پرداخت استخر ناموفق/منقضی شد.</b>\n"
                f"👤 {user_id}\nسفارش: <code>{order}</code>"
            )
        else:
            user_text = (
                "↩️ <b>بازپرداخت پرداخت استخر ثبت شد.</b>\n"
                "برای بررسی جزئیات با پشتیبانی تماس بگیرید."
            )
            admin_text = (
                "↩️ <b>بازپرداخت استخر ثبت شد.</b>\n"
                f"👤 {user_id}\nسفارش: <code>{order}</code>"
            )
        intents = [(user_id, "payer", user_text)]
        intents.extend((int(admin_id), f"admin:{admin_id}", admin_text)
                       for admin_id in settings.ADMIN_IDS)
    else:
        donor_id = int(payment_row["donor_user_id"])
        recipient_id = int(payment_row["recipient_user_id"])
        if state == "paid":
            intents = [
                (donor_id, "donor", f"✅  <b>حمایت {amount}$ شما تأیید شد!</b>\n\nممنون 🙏"),
                (recipient_id, "recipient",
                 f"💝  <b>یه نفر ازت حمایت کرد!</b>\n💵 {amount}$\n\nهمینطوری ادامه بده! 🚀"),
            ]
            admin_text = (
                "💝  <b>حمایت مستقیم تکمیل شد.</b>\n"
                f"سفارش: <code>{order}</code>\nمبلغ: {amount}"
            )
        elif state == "failed":
            intents = [
                (donor_id, "donor",
                 "⚠️ <b>پرداخت حمایت تکمیل نشد.</b>\n"
                 "وضعیت پرداخت ناموفق یا منقضی شده است. در صورت کسر وجه، با پشتیبانی تماس بگیرید.")
            ]
            admin_text = (
                "⚠️ <b>پرداخت حمایت ناموفق/منقضی شد.</b>\n"
                f"سفارش: <code>{order}</code>"
            )
        else:
            intents = [
                (donor_id, "donor",
                 "↩️ <b>بازپرداخت حمایت ثبت شد.</b>\nبرای بررسی جزئیات با پشتیبانی تماس بگیرید.")
            ]
            admin_text = (
                "↩️ <b>بازپرداخت حمایت مستقیم ثبت شد.</b>\n"
                f"سفارش: <code>{order}</code>"
            )
        intents.extend((int(admin_id), f"admin:{admin_id}", admin_text)
                       for admin_id in settings.ADMIN_IDS)

    for chat_id, role, text in intents:
        _queue_notification(conn, event_key, chat_id, role, text, now)
        queued += 1
    return queued


def record_ipn_event(payload: dict, *, now: float | None = None) -> dict:
    """Atomically deduplicate, apply a safe state transition, and queue notifications."""
    if not isinstance(payload, dict):
        raise ValueError("IPN payload must be a JSON object")
    order_id = str(payload.get("order_id") or "").strip()
    payment_id = str(payload.get("payment_id") or "").strip() or None
    raw_status = str(payload.get("payment_status") or "").strip().lower()
    if not order_id or len(order_id) > 160 or not raw_status or len(raw_status) > 64:
        raise ValueError("IPN requires a valid order_id and payment_status")
    if payment_id and len(payment_id) > 160:
        raise ValueError("invalid payment_id")
    if not (order_id.startswith("pool_") or order_id.startswith("support_")):
        return {"outcome": "unknown_order_prefix", "event_key": None}

    t = time.time() if now is None else float(now)
    key = _event_key(order_id, payment_id, raw_status)
    normalized = normalize_status(raw_status)
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        inserted = conn.execute(
            """INSERT OR IGNORE INTO payment_ipn_events
               (event_key, order_id, payment_id, raw_status, normalized_status,
                payload_json, received_at, outcome)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'received')""",
            (key, order_id, payment_id, raw_status, normalized, payload_json, t),
        ).rowcount
        if not inserted:
            row = conn.execute(
                "SELECT outcome FROM payment_ipn_events WHERE event_key=?", (key,)
            ).fetchone()
            conn.commit()
            return {"outcome": "duplicate", "previous_outcome": row[0] if row else None,
                    "event_key": key, "notifications_queued": 0}

        payment_type = "pool" if order_id.startswith("pool_") else "support"
        if payment_type == "pool":
            rows = conn.execute(
                """SELECT id, user_id, amount, payment_id, status
                   FROM prize_pool WHERE order_id=? LIMIT 2""", (order_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT id, donor_user_id, recipient_user_id, amount, payment_id, status
                   FROM caller_donations WHERE order_id=? LIMIT 2""", (order_id,)
            ).fetchall()

        if not rows:
            outcome = "unmatched"
        elif len(rows) != 1:
            outcome = "ambiguous_order"
        else:
            row = rows[0]
            if payment_type == "pool":
                payment_row = {
                    "id": row[0], "user_id": row[1], "amount": row[2],
                    "payment_id": row[3], "status": str(row[4] or "pending").lower(),
                }
            else:
                payment_row = {
                    "id": row[0], "donor_user_id": row[1], "recipient_user_id": row[2],
                    "amount": row[3], "payment_id": row[4], "status": str(row[5] or "pending").lower(),
                }

            stored_payment_id = str(payment_row.get("payment_id") or "").strip()
            if stored_payment_id and payment_id and stored_payment_id != payment_id:
                outcome = "payment_id_mismatch"
            elif normalized == "unknown":
                outcome = "unknown_status"
            elif normalized in ("paid", "failed", "refunded") and not payment_id:
                outcome = "missing_payment_id"
            elif normalized == "pending":
                if payment_id and not stored_payment_id:
                    table = "prize_pool" if payment_type == "pool" else "caller_donations"
                    conn.execute(
                        f"UPDATE {table} SET payment_id=? WHERE id=? AND payment_id IS NULL",
                        (payment_id, payment_row["id"]),
                    )
                outcome = "non_final"
            elif normalized == "paid" and not _price_amount_matches(payment_row["amount"], payload):
                outcome = (
                    "missing_price_amount"
                    if payload.get("price_amount") is None
                    else "price_amount_mismatch"
                )
            else:
                current = payment_row["status"]
                target = normalized
                # Never let an old failure callback revoke a completed payment.
                # A refund is the only supported transition away from paid.
                allowed = (
                    (current == "pending" and target in ("paid", "failed"))
                    or (current == "paid" and target == "refunded")
                )
                if not allowed or current == target:
                    outcome = "terminal_unchanged"
                else:
                    table = "prize_pool" if payment_type == "pool" else "caller_donations"
                    set_parts = ["status=?"]
                    values = [target]
                    if payment_id and not stored_payment_id:
                        set_parts.append("payment_id=?")
                        values.append(payment_id)
                    values.extend([payment_row["id"], current])
                    changed = conn.execute(
                        f"UPDATE {table} SET {', '.join(set_parts)} WHERE id=? AND status=?",
                        tuple(values),
                    ).rowcount
                    if changed:
                        outcome = f"applied_{target}"
                        _queue_transition_notifications(
                            conn, key, order_id, payment_type, target, payment_row, t
                        )
                    else:
                        outcome = "terminal_unchanged"

        conn.execute(
            """UPDATE payment_ipn_events SET outcome=?, processed_at=?
               WHERE event_key=?""",
            (outcome, t, key),
        )
        conn.commit()
        if outcome in (
            "unmatched", "ambiguous_order", "payment_id_mismatch", "unknown_status",
            "missing_payment_id", "missing_price_amount", "price_amount_mismatch",
        ):
            logger.warning(f"PaymentIPNReview: order={order_id} status={raw_status} outcome={outcome}")
        return {"outcome": outcome, "event_key": key}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _retry_delay(attempt: int) -> int:
    return min(
        NOTIFICATION_MAX_BACKOFF_SECONDS,
        NOTIFICATION_BASE_BACKOFF_SECONDS * (2 ** max(0, attempt - 1)),
    )


def _claim_notifications(now: float, batch_size: int) -> tuple[list[dict], dict]:
    stats = {"picked": 0, "recovered": 0, "dead": 0}
    claimed = []
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        stale = conn.execute(
            """SELECT notification_key, attempts FROM payment_notification_outbox
               WHERE status='sending' AND (lease_until IS NULL OR lease_until<=?)
               ORDER BY COALESCE(lease_until, 0) LIMIT ?""",
            (now, batch_size * 4),
        ).fetchall()
        for notification_key, attempts in stale:
            if int(attempts or 0) >= MAX_NOTIFICATION_ATTEMPTS:
                status = "dead"
                stats["dead"] += 1
            else:
                status = "pending"
                stats["recovered"] += 1
            conn.execute(
                """UPDATE payment_notification_outbox
                   SET status=?, next_try_at=?, lease_until=NULL, updated_at=?,
                       last_error='worker lease expired; delivery outcome may be unknown'
                   WHERE notification_key=? AND status='sending'""",
                (status, now, now, notification_key),
            )

        rows = conn.execute(
            """SELECT notification_key, event_key, chat_id, role, text, parse_mode, attempts
               FROM payment_notification_outbox
               WHERE status='pending' AND next_try_at<=?
               ORDER BY id LIMIT ?""",
            (now, batch_size),
        ).fetchall()
        for row in rows:
            attempts = int(row[6] or 0) + 1
            changed = conn.execute(
                """UPDATE payment_notification_outbox
                   SET status='sending', attempts=?, lease_until=?, updated_at=?, last_attempt_at=?
                   WHERE notification_key=? AND status='pending' AND next_try_at<=?""",
                (attempts, now + NOTIFICATION_LEASE_SECONDS, now, now, row[0], now),
            ).rowcount
            if changed:
                claimed.append({
                    "notification_key": row[0], "event_key": row[1],
                    "chat_id": row[2], "role": row[3], "text": row[4],
                    "parse_mode": row[5], "attempts": attempts,
                })
        conn.commit()
        stats["picked"] = len(claimed)
        return claimed, stats
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _finish_notification(notification_key: str, *, success: bool, error: str | None,
                         attempts: int, now: float, fatal: bool = False) -> str:
    status = "sent" if success else (
        "dead" if fatal or attempts >= MAX_NOTIFICATION_ATTEMPTS else "pending"
    )
    next_try = now + _retry_delay(attempts) if status == "pending" else now
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        changed = conn.execute(
            """UPDATE payment_notification_outbox
               SET status=?, next_try_at=?, lease_until=NULL, updated_at=?,
                   sent_at=CASE WHEN ?='sent' THEN ? ELSE sent_at END,
                   last_error=?
               WHERE notification_key=? AND status='sending'""",
            (status, next_try, now, status, datetime.fromtimestamp(now, timezone.utc).isoformat(),
             error, notification_key),
        ).rowcount
        conn.commit()
        return status if changed else "superseded"
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


async def process_notification_batch(bot, *, now: float | None = None,
                                     batch_size: int = NOTIFICATION_BATCH_SIZE) -> dict:
    """Deliver committed payment notification intents with at-least-once semantics."""
    from telegram.error import BadRequest, Forbidden, RetryAfter

    t = time.time() if now is None else float(now)
    stats = {"picked": 0, "sent": 0, "retry": 0, "dead": 0, "recovered": 0}
    jobs, claim_stats = _claim_notifications(t, max(1, int(batch_size)))
    stats.update(claim_stats)
    for job in jobs:
        try:
            await bot.send_message(
                chat_id=int(job["chat_id"]),
                text=job["text"],
                parse_mode=job["parse_mode"] or "HTML",
            )
            result = _finish_notification(
                job["notification_key"], success=True, error=None,
                attempts=job["attempts"], now=t,
            )
        except RetryAfter as error:
            result = _finish_notification(
                job["notification_key"], success=False,
                error=f"RetryAfter: {error}",
                attempts=job["attempts"], now=t,
            )
            # Honor a provider's rate limit on the next attempt.
            if result == "pending":
                retry_after = error.retry_after
                if hasattr(retry_after, "total_seconds"):
                    retry_after = retry_after.total_seconds()
                try:
                    retry_after_seconds = max(0, float(retry_after))
                except (TypeError, ValueError, OverflowError):
                    retry_after_seconds = 0
                conn = get_db()
                try:
                    conn.execute(
                        "UPDATE payment_notification_outbox SET next_try_at=? WHERE notification_key=? AND status='pending'",
                        (t + max(_retry_delay(job["attempts"]), int(retry_after_seconds) + 1),
                         job["notification_key"]),
                    )
                    conn.commit()
                finally:
                    conn.close()
        except (Forbidden, BadRequest) as error:
            result = _finish_notification(
                job["notification_key"], success=False,
                error=f"{type(error).__name__}: {error}",
                attempts=job["attempts"], now=t, fatal=True,
            )
        except Exception as error:
            result = _finish_notification(
                job["notification_key"], success=False,
                error=f"{type(error).__name__}: {str(error).replace(chr(10), ' ')[:300]}",
                attempts=job["attempts"], now=t,
            )

        if result == "sent":
            stats["sent"] += 1
        elif result == "pending":
            stats["retry"] += 1
        elif result == "dead":
            stats["dead"] += 1
    return stats


def stats(now: float | None = None) -> dict:
    t = time.time() if now is None else float(now)
    conn = get_db()
    try:
        counts = dict(conn.execute(
            "SELECT status, COUNT(*) FROM payment_notification_outbox GROUP BY status"
        ).fetchall())
        review = conn.execute(
            """SELECT outcome, COUNT(*) FROM payment_ipn_events
               WHERE outcome IN ('unmatched','ambiguous_order','payment_id_mismatch','unknown_status',
                                 'missing_payment_id','missing_price_amount','price_amount_mismatch')
               GROUP BY outcome"""
        ).fetchall()
        review_counts = dict(review)
        old_active = conn.execute(
            """SELECT MIN(created_at) FROM payment_notification_outbox
               WHERE status IN ('pending','sending')"""
        ).fetchone()[0]
        last_error = conn.execute(
            """SELECT last_error FROM payment_notification_outbox
               WHERE last_error IS NOT NULL ORDER BY updated_at DESC LIMIT 1"""
        ).fetchone()
        event_total = conn.execute("SELECT COUNT(*) FROM payment_ipn_events").fetchone()[0]
    finally:
        conn.close()
    return {
        "events": int(event_total or 0),
        "pending": counts.get("pending", 0),
        "sending": counts.get("sending", 0),
        "sent": counts.get("sent", 0),
        "dead": counts.get("dead", 0),
        "review": sum(review_counts.values()),
        "review_reasons": review_counts,
        "oldest_active_age_sec": max(0, int(t - old_active)) if old_active is not None else 0,
        "last_error": last_error[0] if last_error else None,
    }


async def payment_notification_job(context) -> None:
    try:
        result = await process_notification_batch(context.bot)
        if any(result.get(key) for key in ("picked", "recovered", "dead")):
            logger.info(f"PaymentNotificationOutbox: {result}")
    except Exception as error:
        logger.error(f"PaymentNotificationOutboxErr: {type(error).__name__}: {error}")
