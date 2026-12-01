"""
صف ارسال اعلان (outbox) — تنها راه فرستادن پیام انبوه.

اصل طراحی: هندلرها *هرگز* مستقیم به کاربران انبوه پیام نمی‌فرستند؛ فقط ردیف به
صف اضافه می‌کنند و سریع برمی‌گردند. یک جاب تکرارشونده (`outbox_job`) هر ثانیه
حداکثر `BATCH_SIZE` ردیف برمی‌دارد و می‌فرستد. نتایج:
  • بات در طول ارسال برای بقیه‌ی کاربران پاسخ‌گو می‌ماند (هندلر معطل نمی‌شود)
  • نرخ ارسال ≈ BATCH_SIZE در ثانیه، نصفِ سقف نرم تلگرام (~۳۰)
  • کلید یکتای (kind, ref_id, chat_id) ⇒ از ایجاد چند ردیف صف برای یک اعلان جلوگیری می‌کند
  • تحویل Telegram و ثبت محلی یک تراکنش مشترک نیست: معنای تحویل «حداقل یک‌بار» است
  • اگر Telegram پیام را پذیرفته باشد و فرایند پیش از ثبت sent متوقف شود، بازیابی می‌تواند پیام را تکرار کند؛ این مورد ثبت و محدود می‌شود
"""
import asyncio
import json
import time
from datetime import datetime, timezone

from telegram import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError

from signal_bot.db import notify_db, notify_repo
from signal_bot.logger import logger
from signal_bot.services.notify_render import MAX_CAPTION, MAX_TEXT, plain_text, truncate
from signal_bot.utils import is_quiet_hours

BATCH_SIZE = 15                 # ≈ ۱۵ پیام در ثانیه (نصف سقف نرم ۳۰ تلگرام)
MAX_ATTEMPTS = 5
STUCK_AFTER_SEC = 120           # «در حال ارسال»ِ ماندهٔ بیش از این ⇒ برگرد به صف
QUIET_KINDS = ("article", "digest")   # این نوع‌ها در ساعت سکوت نمی‌روند؛ سیگنال می‌رود
_PER_SEND_DELAY = 0.05

_paused_until = 0.0             # RetryAfter سراسری (فقط حافظه؛ بعد از ری‌استارت دوباره یاد می‌گیرد)

_BLOCKED_HINTS = ("chat not found", "user is deactivated", "bot was blocked",
                  "have no rights to send", "peer_id_invalid")


# ══════════════════════════ ساخت دکمه‌ها ══════════════════════════════════
def build_markup(rows):
    """دکمه‌های JSON‌پذیر → InlineKeyboardMarkup. دکمه‌ی نامعتبر رد می‌شود، نه کرش."""
    out = []
    for row in rows or []:
        built = []
        for b in row:
            try:
                text = str(b["text"])[:64]
                if "url" in b:
                    built.append(InlineKeyboardButton(text, url=str(b["url"])))
                elif "web_app" in b:
                    built.append(InlineKeyboardButton(text, web_app=WebAppInfo(url=str(b["web_app"]))))
                elif "callback_data" in b:
                    built.append(InlineKeyboardButton(text, callback_data=str(b["callback_data"])[:64]))
                elif "copy_text" in b:
                    built.append(InlineKeyboardButton(text, copy_text=CopyTextButton(text=str(b["copy_text"])[:256])))
            except Exception as e:      # noqa: BLE001 — یک دکمه‌ی خراب نباید پیام را بکُشد
                logger.warning(f"outbox: دکمه‌ی نامعتبر رد شد: {e}")
        if built:
            out.append(built)
    return InlineKeyboardMarkup(out) if out else None


# ══════════════════════════ صف: افزودن ═══════════════════════════════════
def _norm_chat(c):
    """شناسه‌ی عددی (کاربر/کانال -100…) یا رشته‌ی @name (CHANNEL_ID می‌تواند هر دو باشد)."""
    try:
        return int(c)
    except (TypeError, ValueError):
        return str(c).strip()


def _admin_ids():
    from signal_bot.config import settings
    return [int(x) for x in getattr(settings, "ADMIN_IDS", [])]


def enqueue(kind: str, ref_id, chat_ids, payload: dict, *, respect_cap: bool = False,
            now: float = None) -> dict:
    """
    ردیف‌ها را به صف اضافه می‌کند (INSERT OR IGNORE روی کلید یکتا).
    برمی‌گرداند: {"queued", "duplicates", "capped", "disabled", "dry_run"}.

    • کلید ایمنی خاموش ⇒ هیچ چیز اضافه نمی‌شود (جلوگیری از انباشت صفِ عظیم که
      با روشن‌شدن ناگهانی یک‌جا سرازیر شود).
    • dry-run ⇒ فقط برای ادمین‌ها، با برچسب «آزمایشی».
    • respect_cap ⇒ سقف روزانه‌ی هر کاربر (notify_prefs.daily_cap) رعایت می‌شود.
    """
    result = {"queued": 0, "duplicates": 0, "capped": 0, "disabled": False, "dry_run": False}
    if not notify_repo.broadcast_enabled():
        result["disabled"] = True
        logger.info(f"OutboxEnqueueSkip: kind={kind} ref={ref_id} reason=broadcast_disabled")
        return result

    t = time.time() if now is None else now
    ids = list(dict.fromkeys(_norm_chat(c) for c in chat_ids))     # یکتا، با حفظ ترتیب
    body = dict(payload)
    if notify_repo.dry_run():
        result["dry_run"] = True
        ids = [a for a in _admin_ids()]
        for k in ("text", "caption"):
            if body.get(k):
                body[k] = "🧪 [آزمایشی]\n" + body[k]
    payload_json = json.dumps(body, ensure_ascii=False)

    conn = notify_db.get_db()
    try:
        allowed = ids
        if respect_cap and ids:
            allowed = []
            day_start = _iran_day_start_ts(t)
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                marks = ",".join("?" * len(chunk))
                caps = dict(conn.execute(
                    f"SELECT user_id, daily_cap FROM notify_prefs WHERE user_id IN ({marks})", chunk).fetchall())
                used = dict(conn.execute(
                    f"""SELECT chat_id, COUNT(*) FROM notification_outbox
                        WHERE kind=? AND created_ts>=? AND status IN ('pending','sending','sent')
                          AND chat_id IN ({marks}) GROUP BY chat_id""", (kind, day_start, *chunk)).fetchall())
                for cid in chunk:
                    if used.get(cid, 0) >= caps.get(cid, notify_repo.DEFAULT_PREFS["daily_cap"]):
                        result["capped"] += 1
                    else:
                        allowed.append(cid)
        before = conn.total_changes
        conn.executemany(
            """INSERT OR IGNORE INTO notification_outbox
               (kind, ref_id, chat_id, payload, status, next_try_at, updated_at, created_ts)
               VALUES (?, ?, ?, ?, 'pending', 0, ?, ?)""",
            [(kind, str(ref_id), cid, payload_json, t, t) for cid in allowed])
        conn.commit()
        result["queued"] = conn.total_changes - before
        result["duplicates"] = len(allowed) - result["queued"]
    finally:
        conn.close()
    logger.info(f"OutboxEnqueue: kind={kind} ref={ref_id} queued={result['queued']} "
                f"dup={result['duplicates']} capped={result['capped']} dry={result['dry_run']}")
    return result


def _iran_day_start_ts(t: float) -> float:
    from signal_bot.utils import to_iran
    local = to_iran(datetime.fromtimestamp(t, timezone.utc))
    return local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


# ══════════════════════════ ارسال یک آیتم ═════════════════════════════════
async def _send_one(bot, chat_id: int, payload: dict):
    """یک پیام می‌فرستد؛ خطای تلگرام را بالا می‌دهد تا process_batch طبقه‌بندی کند.
    fallback های محلی: HTML خراب ⇒ متن ساده؛ عکس نامعتبر ⇒ فقط متن."""
    markup = build_markup(payload.get("buttons"))
    text = truncate(payload.get("text") or "", MAX_TEXT) or "—"
    parse_mode = payload.get("parse_mode")
    photo = payload.get("photo")

    async def _text(pm, body):
        return await bot.send_message(chat_id=chat_id, text=body, parse_mode=pm, reply_markup=markup,
                                      disable_web_page_preview=True)

    if photo:
        caption = payload.get("caption") or text
        try:
            return await bot.send_photo(chat_id=chat_id, photo=photo,
                                        caption=truncate(caption, MAX_CAPTION),
                                        parse_mode=parse_mode, reply_markup=markup)
        except BadRequest as e:
            if any(h in str(e).lower() for h in _BLOCKED_HINTS):
                raise
            logger.info(f"outbox: عکس رد شد ({e}) — ارسال بدون عکس")
    try:
        return await _text(parse_mode, text)
    except BadRequest as e:
        msg = str(e).lower()
        if any(h in msg for h in _BLOCKED_HINTS) or not parse_mode:
            raise
        logger.info(f"outbox: HTML رد شد ({e}) — ارسال متن ساده")
        return await _text(None, plain_text(text))


# ══════════════════════════ کارگر ═════════════════════════════════════════
async def process_batch(bot, *, batch_size: int = BATCH_SIZE, now: float = None,
                        sleep=asyncio.sleep, quiet: bool = None, max_attempts: int = MAX_ATTEMPTS) -> dict:
    """یک «تیک» کارگر. هرگز raise نمی‌کند؛ آمار برمی‌گرداند."""
    global _paused_until
    stats = {"picked": 0, "sent": 0, "dead": 0, "blocked": 0, "retry": 0, "reverted": 0,
             "recovered_uncertain": 0, "skipped": None}
    if not notify_repo.broadcast_enabled():
        stats["skipped"] = "disabled"
        return stats
    t = time.time() if now is None else now
    if t < _paused_until:
        stats["skipped"] = "paused"
        return stats
    if quiet is None:
        quiet = is_quiet_hours(datetime.fromtimestamp(t, timezone.utc))

    conn = notify_db.get_db()
    try:
        # نتیجه‌ی ارسال ردیف stale نامعلوم است: Telegram ممکن است پیام را پذیرفته باشد.
        # بازیابی را ثبت می‌کنیم؛ پس از سقف تلاش‌ها دیگر کورکورانه ارسال نمی‌کنیم.
        stale_rows = conn.execute(
            "SELECT id, send_attempts FROM notification_outbox "
            "WHERE status='sending' AND updated_at < ?",
            (t - STUCK_AFTER_SEC,),
        ).fetchall()
        for stale_id, send_attempts in stale_rows:
            note = ("delivery outcome unknown after worker interruption; "
                    "retry may duplicate a Telegram message")
            if int(send_attempts or 0) >= max_attempts:
                recovered = conn.execute(
                    """UPDATE notification_outbox
                       SET status='dead', updated_at=?, last_recovered_at=?,
                           recovery_count=recovery_count+1, last_error=?
                       WHERE id=? AND status='sending'""",
                    (t, t, note, stale_id),
                )
                if recovered.rowcount:
                    stats["dead"] += 1
            else:
                recovered = conn.execute(
                    """UPDATE notification_outbox
                       SET status='pending', updated_at=?, next_try_at=?,
                           last_recovered_at=?, recovery_count=recovery_count+1,
                           last_error=?
                       WHERE id=? AND status='sending'""",
                    (t, t, t, note, stale_id),
                )
                if recovered.rowcount:
                    stats["reverted"] += 1
                    stats["recovered_uncertain"] += 1
        if stats["recovered_uncertain"]:
            logger.warning(
                f"OutboxDeliveryUncertain: recovered={stats['recovered_uncertain']} "
                "retry may duplicate a message already accepted by Telegram"
            )
        q = ("SELECT id, kind, chat_id, payload, attempts FROM notification_outbox "
             "WHERE status='pending' AND next_try_at<=?")
        params = [t]
        if quiet:
            q += f" AND kind NOT IN ({','.join('?' * len(QUIET_KINDS))})"
            params += list(QUIET_KINDS)
        rows = conn.execute(q + " ORDER BY id LIMIT ?", (*params, batch_size)).fetchall()
        picked = []
        for r in rows:      # علامت‌گذاری اتمیک؛ اگر دیگری قبلاً برداشته، رد می‌شود
            got = conn.execute(
                """UPDATE notification_outbox
                   SET status='sending', updated_at=?, send_attempts=send_attempts+1,
                       last_attempt_at=?
                   WHERE id=? AND status='pending'""",
                (t, t, r[0]),
            )
            if got.rowcount:
                picked.append(r)
        conn.commit()
    finally:
        conn.close()
    stats["picked"] = len(picked)

    blocked_now = set()      # کاربرانی که در همین دسته بلاک‌بودنشان کشف شد
    for idx, (oid, kind, chat_id, payload_json, attempts) in enumerate(picked):
        if chat_id in blocked_now:
            # _block_chat همه‌ی آیتم‌های این کاربر را dead کرده؛ نه درخواست بیهوده بفرست،
            # نه وضعیت dead را با نتیجه‌ی دیگری بازنویسی کن.
            continue
        try:
            payload = json.loads(payload_json)
        except (TypeError, ValueError):
            _finish(oid, "dead", error="payload خراب", t=t)
            stats["dead"] += 1
            continue
        try:
            await _send_one(bot, chat_id, payload)
            _finish(oid, "sent", t=t)
            stats["sent"] += 1
        except RetryAfter as e:
            ra = e.retry_after          # PTB: int یا timedelta بسته به نسخه
            wait = float(ra.total_seconds() if hasattr(ra, "total_seconds") else ra) + 1
            _paused_until = t + wait
            _finish(oid, "pending", t=t, next_try=t + wait, error=f"RetryAfter {wait:.0f}s")
            stats["retry"] += 1
            rest = [p[0] for p in picked[idx + 1:]]      # بقیه‌ی برداشته‌شده‌ها ⇒ برگردند
            _revert(rest, t)
            stats["reverted"] += len(rest)
            logger.warning(f"OutboxRateLimited: pause={wait:.0f}s")
            break
        except Forbidden as e:
            _block_chat(chat_id, str(e), t)
            blocked_now.add(chat_id)
            stats["blocked"] += 1
            stats["dead"] += 1
        except BadRequest as e:
            if any(h in str(e).lower() for h in _BLOCKED_HINTS):
                _block_chat(chat_id, str(e), t)
                blocked_now.add(chat_id)
                stats["blocked"] += 1
            else:
                _finish(oid, "dead", t=t, error=f"BadRequest: {str(e)[:150]}")
                logger.warning(f"OutboxDead: chat={chat_id} kind={kind} err={e}")
            stats["dead"] += 1
        except (NetworkError, TelegramError, Exception) as e:   # noqa: BLE001
            n = attempts + 1
            if n >= max_attempts:
                _finish(oid, "dead", t=t, attempts=n, error=f"{type(e).__name__}: {str(e)[:150]}")
                stats["dead"] += 1
                logger.error(f"OutboxDead: chat={chat_id} kind={kind} after={n} err={e}")
            else:
                _finish(oid, "pending", t=t, attempts=n, next_try=t + min(300, (2 ** n) * 5),
                        error=f"{type(e).__name__}: {str(e)[:150]}")
                stats["retry"] += 1
        await sleep(_PER_SEND_DELAY)
    return stats


def _finish(oid, status, *, t, attempts=None, next_try=None, error=None):
    conn = notify_db.get_db()
    try:
        sets = ["status=?", "updated_at=?", "last_error=?"]
        vals = [status, t, error]
        if attempts is not None:
            sets.append("attempts=?"); vals.append(attempts)
        if next_try is not None:
            sets.append("next_try_at=?"); vals.append(next_try)
        if status == "sent":
            sets.append("sent_at=?"); vals.append(datetime.fromtimestamp(t, timezone.utc).isoformat())
        conn.execute(f"UPDATE notification_outbox SET {', '.join(sets)} WHERE id=?", (*vals, oid))
        conn.commit()
    finally:
        conn.close()


def _revert(ids, t):
    if not ids:
        return
    conn = notify_db.get_db()
    try:
        conn.executemany("UPDATE notification_outbox SET status='pending', updated_at=? "
                         "WHERE id=? AND status='sending'", [(t, i) for i in ids])
        conn.commit()
    finally:
        conn.close()


def _block_chat(chat_id, error, t):
    """کاربر بات را بلاک کرده: علامت بزن، و همه‌ی آیتم‌های در انتظارش را لغو کن."""
    if isinstance(chat_id, int) and chat_id > 0:
        notify_repo.mark_bot_blocked(chat_id, True)       # فقط شناسه‌ی کاربر، نه کانال/@name
    else:
        # ⚠️ بات از کانال حذف شده یا ادمین نیست — دیگر پست کانال نمی‌رود. صدا بلند لاگ شود.
        logger.error(f"OutboxChannelForbidden: chat={chat_id} err={error[:100]} — بات را ادمین کانال کنید")
    conn = notify_db.get_db()
    try:
        conn.execute("UPDATE notification_outbox SET status='dead', updated_at=?, last_error='blocked' "
                     "WHERE chat_id=? AND status IN ('pending','sending')", (t, chat_id))
        conn.commit()
    finally:
        conn.close()


# ══════════════════════════ آمار و جاب ════════════════════════════════════
def stats(now: float = None) -> dict:
    t = time.time() if now is None else float(now)
    conn = notify_db.get_db()
    try:
        by = dict(conn.execute("SELECT status, COUNT(*) FROM notification_outbox GROUP BY status").fetchall())
        sent24 = conn.execute("SELECT COUNT(*) FROM notification_outbox WHERE status='sent' AND updated_at>=?",
                              (t - 86400,)).fetchone()[0]
        blocked_users = conn.execute("SELECT COUNT(*) FROM notify_prefs WHERE bot_blocked=1").fetchone()[0]
        recovery = conn.execute(
            """SELECT COALESCE(SUM(recovery_count), 0),
                      SUM(CASE WHEN last_recovered_at>=? THEN 1 ELSE 0 END)
               FROM notification_outbox""",
            (t - 86400,),
        ).fetchone()
        last_err = conn.execute("SELECT last_error FROM notification_outbox WHERE last_error IS NOT NULL "
                                "AND last_error!='blocked' ORDER BY updated_at DESC LIMIT 1").fetchone()
        active = conn.execute(
            """SELECT COALESCE(SUM(CASE WHEN attempts>0 THEN 1 ELSE 0 END), 0),
                      MIN(NULLIF(created_ts, 0))
               FROM notification_outbox WHERE status IN ('pending','sending')"""
        ).fetchone()
    finally:
        conn.close()
    oldest_active = active[1]
    return {"pending": by.get("pending", 0), "sending": by.get("sending", 0), "sent": by.get("sent", 0),
            "dead": by.get("dead", 0), "sent_24h": sent24, "blocked_users": blocked_users,
            "last_error": last_err[0] if last_err else None,
            "recovered_total": int(recovery[0] or 0),
            "recovered_24h": int(recovery[1] or 0),
            "retrying": int(active[0] or 0),
            "oldest_active_age_sec": max(0, int(t - oldest_active)) if oldest_active is not None else 0,
            "enabled": notify_repo.broadcast_enabled(), "dry_run": notify_repo.dry_run()}


def error_rate(window_sec: int = 900, now: float = None) -> tuple:
    """(dead غیرِ بلاک، sent) در پنجره‌ی اخیر — برای هشدار خودکار به ادمین."""
    t = time.time() if now is None else now
    conn = notify_db.get_db()
    try:
        dead = conn.execute("SELECT COUNT(*) FROM notification_outbox WHERE status='dead' AND updated_at>=? "
                            "AND COALESCE(last_error,'')!='blocked'", (t - window_sec,)).fetchone()[0]
        sent = conn.execute("SELECT COUNT(*) FROM notification_outbox WHERE status='sent' AND updated_at>=?",
                            (t - window_sec,)).fetchone()[0]
    finally:
        conn.close()
    return dead, sent


async def outbox_job(context):
    """جاب تکرارشونده (هر ۱ ثانیه). هرگز نمی‌میرد؛ خطای غیرمنتظره فقط لاگ می‌شود."""
    try:
        batch_stats = await process_batch(context.bot)
        if batch_stats.get("recovered_uncertain"):
            logger.warning(
                f"OutboxRecoveryNotice: {batch_stats['recovered_uncertain']} delivery outcome(s) "
                "were unknown; inspect /diag because retry may have duplicated a Telegram message"
            )
        await _maybe_alert_admins(context.bot)
    except Exception as e:    # noqa: BLE001
        logger.error(f"OutboxJobErr: {type(e).__name__}: {e}")


async def _maybe_alert_admins(bot, now: float = None):
    """اگر نرخ خطا بالا رفت، حداکثر ساعتی یک‌بار به ادمین‌ها هشدار بده."""
    t = time.time() if now is None else now
    dead, sent = error_rate(now=t)
    if dead < 10 or dead / max(1, dead + sent) <= 0.3:
        return False
    try:
        last = float(notify_repo.get_flag("last_alert_ts", "0"))
    except ValueError:
        last = 0.0
    if t - last < 3600:
        return False
    notify_repo.set_flag("last_alert_ts", str(t))
    from signal_bot.services.notify import safe_send_message
    err = stats(t).get("last_error") or "—"
    for admin in _admin_ids():
        await safe_send_message(bot, chat_id=admin,
                                text=f"⚠️ نرخ خطای ارسال اعلان بالاست: {dead} شکست در برابر {sent} موفق "
                                     f"در ۱۵ دقیقه‌ی اخیر.\nآخرین خطا: {err[:120]}\nبررسی: /diag")
    return True
