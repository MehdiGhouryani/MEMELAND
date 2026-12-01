"""S1-C: durable NOWPayments event processing and notification recovery tests."""
import os
import sys
import time
import tempfile
import shutil
import asyncio
import sqlite3

TMP = tempfile.mkdtemp(prefix="memeland-payment-reliability-")
os.environ.update(
    BOT_TOKEN="123456:PAYMENT-TEST",
    ADMIN_IDS="2088114041",
    DB_FILE=os.path.join(TMP, "signals.db"),
    SITE_DB_FILE=os.path.join(TMP, "site.db"),
    NOWPAYMENTS_IPN_ENABLED="0",
    NOWPAYMENTS_IPN_SECRET="payment-test-secret",
)
sys.path.insert(0, ".")

from signal_bot.config import settings
from signal_bot.db import connection, prize_repo, caller_donations_repo
from signal_bot.services import payment_ipn

connection.init_db()

RESULTS = []


def check(name, condition, detail=""):
    ok = bool(condition)
    RESULTS.append((name, ok))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f" [{detail}]" if detail else ""))


def reset():
    conn = connection.get_db()
    for table in (
        "payment_notification_outbox",
        "payment_ipn_events",
        "prize_pool",
        "caller_donations",
    ):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    conn.close()


def pool_payment(order_id, user_id=7001, amount=10.0, payment_id=None):
    donate_id = prize_repo.insert_donation(user_id, amount, order_id, "invoice-"+order_id, "https://pay.invalid")
    if payment_id:
        prize_repo.set_payment_id(donate_id, payment_id)
    return donate_id


def support_payment(order_id, donor_id=7002, recipient_id=7003, amount=2.5):
    return caller_donations_repo.insert_donation(
        donor_id, recipient_id, amount, order_id,
        "invoice-"+order_id, "https://pay.invalid",
    )


def payment_status(table, donate_id):
    conn = connection.get_db()
    row = conn.execute(f"SELECT status, payment_id FROM {table} WHERE id=?", (donate_id,)).fetchone()
    conn.close()
    return row


def outbox_rows():
    conn = connection.get_db()
    rows = conn.execute(
        """SELECT notification_key, event_key, chat_id, role, status, attempts,
                  next_try_at, lease_until, last_error
           FROM payment_notification_outbox ORDER BY id"""
    ).fetchall()
    conn.close()
    return rows


def event_rows():
    conn = connection.get_db()
    rows = conn.execute(
        "SELECT event_key, raw_status, outcome FROM payment_ipn_events ORDER BY received_at, event_key"
    ).fetchall()
    conn.close()
    return rows


def make_ipn(order_id, status, payment_id="pay-1", **extra):
    return {
        "order_id": order_id,
        "payment_id": payment_id,
        "payment_status": status,
        "price_amount": 10,
        "price_currency": "usd",
        **extra,
    }


class FakeBot:
    def __init__(self):
        self.sent = []
        self.fail_once = set()

    async def send_message(self, chat_id, text, parse_mode=None):
        if chat_id in self.fail_once:
            self.fail_once.remove(chat_id)
            raise RuntimeError("temporary Telegram failure")
        self.sent.append((chat_id, text, parse_mode))
        return True


def schema_checks():
    print("\n=== ۱) Schema و مهاجرت تکرارپذیر ===")
    conn = connection.get_db()
    tables = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    conn.close()
    check("دفتر رویداد IPN ایجاد شده", "payment_ipn_events" in tables)
    check("Outbox اعلان پرداخت ایجاد شده", "payment_notification_outbox" in tables)
    connection.init_db()
    check("اجرای دوباره init_db بدون خطا", True)


def status_checks():
    print("\n=== ۲) معنای وضعیت‌های NOWPayments ===")
    check("finished تنها وضعیت paid است", payment_ipn.normalize_status("finished") == "paid")
    check("confirmed غیرنهایی است", payment_ipn.normalize_status("confirmed") == "pending")
    check("sending غیرنهایی است", payment_ipn.normalize_status("sending") == "pending")
    check("partially_paid غیرنهایی است", payment_ipn.normalize_status("partially_paid") == "pending")
    check("failed به failed تبدیل می‌شود", payment_ipn.normalize_status("failed") == "failed")
    check("expired به failed تبدیل می‌شود", payment_ipn.normalize_status("expired") == "failed")
    check("refunded مجزا ثبت می‌شود", payment_ipn.normalize_status("refunded") == "refunded")
    check("وضعیت ناشناخته موفق تلقی نمی‌شود", payment_ipn.normalize_status("future_state") == "unknown")


def pool_success_and_dedup_checks():
    print("\n=== ۳) تکمیل پرداخت، ثبت اتمیک و Webhook تکراری ===")
    reset()
    donate_id = pool_payment("pool_success")
    payload = make_ipn("pool_success", "finished", payment_id="pay-success")
    result = payment_ipn.record_ipn_event(payload, now=1000)
    status = payment_status("prize_pool", donate_id)
    queued = outbox_rows()
    check("رویداد finished وضعیت پرداخت را paid می‌کند",
          result["outcome"] == "applied_paid" and status == ("paid", "pay-success"),
          str((result, status)))
    check("اعلان کاربر و ادمین همان‌جا در Outbox ثبت شده",
          len(queued) == len(settings.ADMIN_IDS) + 1
          and all(row[4] == "pending" for row in queued),
          str([(r[2], r[3], r[4]) for r in queued]))

    duplicate = payment_ipn.record_ipn_event(payload, now=1001)
    check("Webhook تکراری با کلید همان پرداخت deduplicate می‌شود",
          duplicate["outcome"] == "duplicate"
          and len(outbox_rows()) == len(queued)
          and len(event_rows()) == 1,
          str(duplicate))

    bot = FakeBot()
    delivered = asyncio.run(payment_ipn.process_notification_batch(bot, now=1002))
    delivered_again = asyncio.run(payment_ipn.process_notification_batch(bot, now=1003))
    check("Worker اعلان‌ها را ارسال و sent ثبت می‌کند",
          delivered["sent"] == len(queued)
          and delivered_again["picked"] == 0
          and len(bot.sent) == len(queued),
          str((delivered, delivered_again)))


def non_final_and_terminal_checks():
    print("\n=== ۴) وضعیت‌های میانی و جلوگیری از بازگشت وضعیت نهایی ===")
    reset()
    donate_id = pool_payment("pool_progress")
    outcomes = [
        payment_ipn.record_ipn_event(make_ipn("pool_progress", status, "pay-progress"), now=2000+i)
        for i, status in enumerate(("waiting", "confirming", "confirmed", "sending", "partially_paid"))
    ]
    check("وضعیت‌های میانی پرداخت را paid نمی‌کنند",
          all(item["outcome"] == "non_final" for item in outcomes)
          and payment_status("prize_pool", donate_id)[0] == "pending"
          and not outbox_rows(),
          str((outcomes, payment_status("prize_pool", donate_id))))

    final = payment_ipn.record_ipn_event(
        make_ipn("pool_progress", "finished", "pay-progress"), now=2010
    )
    stale = payment_ipn.record_ipn_event(
        make_ipn("pool_progress", "expired", "pay-progress"), now=2020
    )
    check("finished پس از وضعیت‌های میانی paid می‌کند",
          final["outcome"] == "applied_paid"
          and payment_status("prize_pool", donate_id)[0] == "paid")
    check("Webhook قدیمی expired پرداخت paid را برنمی‌گرداند",
          stale["outcome"] == "terminal_unchanged"
          and payment_status("prize_pool", donate_id)[0] == "paid",
          str((stale, payment_status("prize_pool", donate_id))))


def failed_refund_and_mismatch_checks():
    print("\n=== ۵) شکست، بازپرداخت و تطبیق Payment ID ===")
    reset()
    failed_id = pool_payment("pool_failed")
    failed = payment_ipn.record_ipn_event(make_ipn("pool_failed", "expired"), now=3000)
    late_paid = payment_ipn.record_ipn_event(make_ipn("pool_failed", "finished"), now=3001)
    check("expired به failed تبدیل می‌شود",
          failed["outcome"] == "applied_failed"
          and payment_status("prize_pool", failed_id)[0] == "failed")
    check("finished دیررس وضعیت failed را خودکار تغییر نمی‌دهد",
          late_paid["outcome"] == "terminal_unchanged"
          and payment_status("prize_pool", failed_id)[0] == "failed")

    premature_refund_id = pool_payment("pool_premature_refund")
    premature_refund = payment_ipn.record_ipn_event(
        make_ipn("pool_premature_refund", "refunded", "pay-premature-refund"),
        now=3050,
    )
    check("refunded پیش از paid پذیرفته نمی‌شود",
          premature_refund["outcome"] == "terminal_unchanged"
          and payment_status("prize_pool", premature_refund_id)[0] == "pending",
          str((premature_refund, payment_status("prize_pool", premature_refund_id))))

    refund_id = pool_payment("pool_refund")
    paid = payment_ipn.record_ipn_event(make_ipn("pool_refund", "finished", "pay-refund"), now=3100)
    refunded = payment_ipn.record_ipn_event(make_ipn("pool_refund", "refunded", "pay-refund"), now=3101)
    check("پرداخت تکمیل و سپس refunded به وضعیت مجزا تبدیل می‌شود",
          paid["outcome"] == "applied_paid" and refunded["outcome"] == "applied_refunded"
          and payment_status("prize_pool", refund_id)[0] == "refunded")

    mismatch_id = pool_payment("pool_mismatch", payment_id="expected-payment")
    mismatch = payment_ipn.record_ipn_event(
        make_ipn("pool_mismatch", "finished", "different-payment"), now=3200
    )
    check("Payment ID ناسازگار قرنطینه می‌شود و پرداخت را تغییر نمی‌دهد",
          mismatch["outcome"] == "payment_id_mismatch"
          and payment_status("prize_pool", mismatch_id) == ("pending", "expected-payment"),
          str((mismatch, payment_status("prize_pool", mismatch_id))))


def amount_mismatch_checks():
    print("\n=== ۶) کنترل مبلغ مورد انتظار سفارش ===")
    reset()
    mismatch_id = pool_payment("pool_amount_mismatch", amount=25.0)
    mismatch = payment_ipn.record_ipn_event(
        make_ipn("pool_amount_mismatch", "finished", "pay-amount", price_amount=24.99),
        now=3500,
    )
    mismatch_status = payment_status("prize_pool", mismatch_id)
    check("مبلغ متفاوت باعث paid نمی‌شود و برای بررسی ثبت می‌شود",
          mismatch["outcome"] == "price_amount_mismatch"
          and mismatch_status[0] == "pending" and not outbox_rows(),
          str((mismatch, mismatch_status)))

    no_payment_id_id = pool_payment("pool_no_payment_id", amount=10.0)
    no_payment_id = payment_ipn.record_ipn_event(
        make_ipn("pool_no_payment_id", "finished", payment_id=""), now=3500
    )
    check("Webhook نهایی بدون Payment ID تأیید نمی‌شود",
          no_payment_id["outcome"] == "missing_payment_id"
          and payment_status("prize_pool", no_payment_id_id)[0] == "pending",
          str((no_payment_id, payment_status("prize_pool", no_payment_id_id))))

    missing_id = pool_payment("pool_amount_missing", amount=10.0)
    payload = make_ipn("pool_amount_missing", "finished", "pay-no-amount")
    payload.pop("price_amount")
    missing = payment_ipn.record_ipn_event(payload, now=3501)
    check("Webhook نهایی بدون price_amount تأیید نمی‌شود",
          missing["outcome"] == "missing_price_amount"
          and payment_status("prize_pool", missing_id)[0] == "pending",
          str((missing, payment_status("prize_pool", missing_id))))


def support_notifications_checks():
    print("\n=== ۶) پرداخت حمایت مستقیم و اعلان تمام گیرندگان ===")
    reset()
    donation_id = support_payment("support_success")
    result = payment_ipn.record_ipn_event(
        make_ipn("support_success", "finished", "support-pay", price_amount=2.5), now=4000
    )
    queued = outbox_rows()
    recipients = {row[2] for row in queued}
    check("پرداخت حمایت مستقیم paid می‌شود",
          result["outcome"] == "applied_paid"
          and payment_status("caller_donations", donation_id) == ("paid", "support-pay"))
    check("اعلان حامی، دریافت‌کننده و ادمین ساخته شده",
          recipients == {7002, 7003, *settings.ADMIN_IDS}
          and len(queued) == 2 + len(settings.ADMIN_IDS),
          str(recipients))


def notification_retry_and_recovery_checks():
    print("\n=== ۷) Retry اعلان و بازیابی Lease پس از Crash ===")
    reset()
    pool_payment("pool_notify_retry")
    payment_ipn.record_ipn_event(
        make_ipn("pool_notify_retry", "finished", "pay-notify"), now=5000
    )
    rows = outbox_rows()
    first_chat = rows[0][2]
    bot = FakeBot()
    bot.fail_once.add(first_chat)

    first = asyncio.run(payment_ipn.process_notification_batch(bot, now=5001, batch_size=1))
    after_fail = outbox_rows()[0]
    check("خطای موقت Telegram به pending و Backoff می‌رود",
          first["retry"] == 1 and after_fail[4] == "pending"
          and after_fail[5] == 1 and after_fail[6] > 5001,
          str((first, after_fail)))

    second = asyncio.run(payment_ipn.process_notification_batch(
        bot, now=after_fail[6], batch_size=1
    ))
    after_success = outbox_rows()[0]
    check("اعلان ناموفق در تلاش بعدی ارسال می‌شود",
          second["sent"] == 1 and after_success[4] == "sent"
          and len(bot.sent) == 1,
          str((second, after_success)))

    # Simulate a process crash after a notification was claimed but before
    # its result could be committed. The expired lease must be recoverable.
    conn = connection.get_db()
    target = conn.execute(
        "SELECT notification_key FROM payment_notification_outbox WHERE status='pending' ORDER BY id LIMIT 1"
    ).fetchone()
    if target:
        conn.execute(
            """UPDATE payment_notification_outbox
               SET status='sending', attempts=1, lease_until=?, last_attempt_at=?
               WHERE notification_key=?""",
            (5002, 4900, target[0]),
        )
        conn.commit()
    conn.close()
    recovered = asyncio.run(payment_ipn.process_notification_batch(bot, now=5200, batch_size=1))
    check("Lease منقضی‌شده بازیابی و اعلان ارسال می‌شود",
          target is not None and recovered["recovered"] == 1
          and recovered["sent"] == 1,
          str(recovered))


def review_and_http_off_checks():
    print("\n=== ۸) سفارش ناموجود، وضعیت ناشناخته و IPN خاموش ===")
    reset()
    unmatched = payment_ipn.record_ipn_event(make_ipn("pool_missing", "finished"), now=6000)
    unknown_id = pool_payment("pool_missing_2")
    unknown = payment_ipn.record_ipn_event(make_ipn("pool_missing_2", "future_state"), now=6001)
    unknown_status = payment_status("prize_pool", unknown_id)
    wrong_prefix = payment_ipn.record_ipn_event(make_ipn("other_1", "finished"), now=6002)
    review = payment_ipn.stats(now=6002)
    check("سفارش موجودنبودن در دفتر برای بررسی ثبت می‌شود",
          unmatched["outcome"] == "unmatched" and review["review"] == 2)
    check("وضعیت ناشناخته در دفتر ثبت می‌شود اما اعمال نمی‌شود",
          unknown["outcome"] == "unknown_status" and review["review"] == 2
          and unknown_status[0] == "pending",
          str((unknown, unknown_status, review)))
    check("پیشوند ناشناخته نادیده گرفته می‌شود",
          wrong_prefix["outcome"] == "unknown_order_prefix")
    check("Feature flag محصول همچنان خاموش است",
          settings.NOWPAYMENTS_IPN_ENABLED is False)


def main():
    schema_checks()
    status_checks()
    pool_success_and_dedup_checks()
    non_final_and_terminal_checks()
    failed_refund_and_mismatch_checks()
    amount_mismatch_checks()
    support_notifications_checks()
    notification_retry_and_recovery_checks()
    review_and_http_off_checks()
    failed = [name for name, ok in RESULTS if not ok]
    print("\n" + "=" * 68)
    print(f"مجموع: {len(RESULTS)} | موفق: {len(RESULTS)-len(failed)} | ناموفق: {len(failed)}")
    for name in failed:
        print("  FAIL:", name)
    print("=" * 68)
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
