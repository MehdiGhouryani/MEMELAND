"""
اعلام سیگنال (فاز B) — فقط به صف اضافه می‌کند، هرگز مستقیم نمی‌فرستد.

چرا «جاروکن» (sweeper) و نه هوک در هر مسیر ساخت: سه مسیر ساخت سیگنال داریم
(تأیید دستی ادمین، انتشار خودکار Guardian+، ثبت از وب‌اپ) و همه‌شان در نهایت یک
ردیف در site.db می‌سازند. جاروکن همان ردیف‌ها را می‌خواند، پس:
  • مسیر چهارمی که روزی اضافه شود، خودکار پوشش داده می‌شود (هوک را فراموش نمی‌کنیم)
  • ری‌استارت وسط کار چیزی را گم نمی‌کند (وضعیت در دیتابیس است، نه در حافظه)
  • ترتیب «اول enqueue، بعد علامت‌زدن»: اگر وسطش بمیریم، دور بعد دوباره enqueue
    می‌شود و کلید یکتای صف جلوی پیام تکراری را می‌گیرد.

قانون اعتماد (جواب یافته‌ی «وب‌اپ مرحله‌ی تأیید ندارد»): سیگنال فقط وقتی اعلام می‌شود
که یکی از این‌ها برقرار باشد — دقیقاً همان قانونی که بات برای انتشار خودکار دارد:
  ۱. از مسیر بات آمده (ردیف سایت فقط بعد از تأیید ادمین/انتشار خودکار ساخته می‌شود)؛
  ۲. سازنده ادمین یا VIP Helper است؛
  ۳. رول سازنده در AUTO_PUBLISH_ROLES است (guardian/alpha/og).
و `tier='vip'` هرگز اعلام نمی‌شود (تصمیم ۳، تا سیستم اشتراک VIP ساخته شود).
"""
from datetime import datetime, timedelta

from signal_bot.config import settings
from signal_bot.db import notify_repo, users_repo
from signal_bot.logger import logger
from signal_bot.services import access, outbox
from signal_bot.services.notify_render import render_article_message, render_signal_message
from signal_bot.site import auth as site_auth
from signal_bot.site import content as site_content
from signal_bot.site import signals as site_signals

ANNOUNCE_WINDOW_SEC = 1800       # سیگنال قدیمی‌تر از این هرگز اعلام نمی‌شود (جلوی اعلام انبوهِ قدیمی‌ها)
ENTRY_PRICE_WAIT_SEC = 20        # برای قیمت ورودِ async حداکثر این‌قدر صبر؛ بعد بدون قیمت می‌رود

_skipped_logged = set()          # فقط برای جلوگیری از اسپم لاگ؛ منطق به آن وابسته نیست


def trust_reason(row: dict):
    """(دلیل اعتماد | None، علت رد). تابع خالص نسبت به تلگرام."""
    if str(row.get("tier") or "free").lower() == "vip":
        return None, "vip"
    if row.get("source") == "bot":
        return "bot-approved", None
    owner = row.get("owner_telegram_id")
    if owner is None:
        return None, "no-owner"
    try:
        owner = int(owner)
        if site_auth._is_admin(owner) or access.can_review_signals(owner):
            return "staff", None
        if access.is_auto_publish_role(users_repo.get_role(owner)):
            return "auto-publish-role", None
    except Exception as e:      # noqa: BLE001 — خطای تشخیص = اعتماد نکن (fail-closed)
        logger.warning(f"AnnounceTrustErr: sid={row.get('id')} err={e}")
        return None, "trust-check-error"
    return None, "untrusted-role"


def _age_sec(row: dict, now: datetime) -> float:
    try:
        created = datetime.fromisoformat(str(row["created_at"]).rstrip("Z"))
    except (KeyError, TypeError, ValueError):
        return 10 ** 9           # نامعتبر ⇒ «قدیمی» (هرگز اعلام نمی‌شود)
    return (now - created).total_seconds()


def _channel_target():
    cid = (getattr(settings, "CHANNEL_ID", "") or "").strip()
    return cid or None


def announce_signal(row: dict, now: datetime = None) -> dict:
    """یک سیگنال را (اگر مجاز و آماده است) به صف می‌فرستد. هرگز raise نمی‌کند."""
    now = now or datetime.utcnow()
    sid = row["id"]
    out = {"id": sid, "action": None, "reason": None, "queued": 0, "channel": 0}

    reason, why = trust_reason(row)
    if reason is None:
        out["action"], out["reason"] = "skipped", why
        if sid not in _skipped_logged:
            _skipped_logged.add(sid)
            logger.info(f"AnnounceSkip: sid={sid} reason={why}")
        return out

    age = _age_sec(row, now)
    if age > ANNOUNCE_WINDOW_SEC:
        out["action"], out["reason"] = "skipped", "too-old"
        return out
    if row.get("contract_address") and row.get("entry_price") is None and age < ENTRY_PRICE_WAIT_SEC:
        out["action"], out["reason"] = "waiting", "entry-price"
        return out

    owner = row.get("owner_telegram_id")
    caller_name = (row.get("caller_name") or "").strip()
    if not caller_name and owner is not None:
        caller_name = users_repo.get_full_name(owner) or ""
    sig = {"id": sid, "coin": row.get("coin"), "channel": row.get("channel"),
           "risk_level": row.get("risk_level"), "caller_name": caller_name,
           "caller_id": int(owner) if owner is not None else None,
           "entry_price": row.get("entry_price"), "contract_address": row.get("contract_address"),
           "photo": row.get("before_img")}

    audience = [u for u in notify_repo.audience_signal_subscribers(owner) if u != owner]
    res = outbox.enqueue("signal", sid, audience, render_signal_message(sig, settings.SITE_URL), respect_cap=True)
    if res["disabled"]:
        out["action"], out["reason"] = "disabled", "broadcast-off"
        return out                       # علامت نمی‌زنیم: وقتی روشن شد، اگر هنوز تازه بود می‌رود
    out["queued"] = res["queued"]

    channel = _channel_target()
    if channel:
        cres = outbox.enqueue("signal_channel", sid, [channel],
                              render_signal_message(sig, settings.SITE_URL, for_channel=True))
        out["channel"] = cres["queued"]

    site_signals.mark_announced(sid)     # بعد از enqueue (idempotent)، نه قبلش
    out["action"] = "announced"
    logger.info(f"AnnounceOK: sid={sid} via={reason} users={out['queued']} channel={out['channel']} "
                f"capped={res['capped']}")
    return out


def run_sweep(now: datetime = None) -> list:
    now = now or datetime.utcnow()
    since = (now - timedelta(seconds=ANNOUNCE_WINDOW_SEC)).isoformat()
    outcomes = []
    for row in site_signals.get_announce_candidates(since):
        try:
            outcomes.append(announce_signal(row, now))
        except Exception as e:      # noqa: BLE001 — یک سیگنال خراب نباید بقیه را متوقف کند
            logger.error(f"AnnounceErr: sid={row.get('id')} {type(e).__name__}: {e}")
    return outcomes


async def announce_sweep(context):
    """جاب تکرارشونده (هر ~۱۰ ثانیه). وقتی ارسال خاموش است اصلاً کاری نمی‌کند."""
    try:
        if not notify_repo.broadcast_enabled():
            return
        run_sweep()
    except Exception as e:          # noqa: BLE001
        logger.error(f"AnnounceSweepErr: {type(e).__name__}: {e}")


# ══════════════════════════════════════════════════════════════════════════
#  اعلام مقاله (فاز C) — تصمیم شما: تیکِ هر مقاله؛ اگر ادمین روشنش کرد، مقاله در پیام
#  خصوصی برای «همه» می‌رود (همه‌ی کاربران بات جز بن‌شده/بلاک‌کرده/خاموش‌کرده).
#  ارسال همیشه از صف، با ساعت سکوت ۲۳–۸ و نرخ کنترل‌شده.
# ══════════════════════════════════════════════════════════════════════════
def announce_article(item_id: int) -> dict:
    """
    مقاله را به صف اعلان اضافه می‌کند. هرگز raise نمی‌کند، هرگز مستقیم نمی‌فرستد.
    status: queued | already | disabled | not-found | error
    • «already»: هر مقاله فقط یک‌بار (announced_at اتمیک) — دکمه‌ی دوباره‌کلیک/retry پیام تکراری نمی‌سازد.
    • «disabled»: کلید ایمنی خاموش — علامت نمی‌خورد تا بعداً قابل ارسال باشد.
    """
    try:
        item = site_content.get_item("articles", item_id)
        if item is None:
            return {"status": "not-found", "queued": 0}
        if item.get("status", "published") != "published":
            return {"status": "not-published", "queued": 0}
        if item["announced"]:
            return {"status": "already", "queued": 0}
        audience = notify_repo.audience_article_all()
        res = outbox.enqueue("article", f"articles:{item_id}", audience,
                             render_article_message(item, settings.SITE_URL))
        if res["disabled"]:
            return {"status": "disabled", "queued": 0}
        site_content.mark_announced(item_id)          # بعد از enqueue (idempotent)
        logger.info(f"ArticleAnnounce: id={item_id} queued={res['queued']} dup={res['duplicates']} dry={res['dry_run']}")
        return {"status": "queued", "queued": res["queued"], "dry_run": res["dry_run"]}
    except Exception as e:      # noqa: BLE001 — شکست اعلام نباید انتشار مقاله را بشکند
        logger.error(f"ArticleAnnounceErr: id={item_id} {type(e).__name__}: {e}")
        return {"status": "error", "queued": 0}


def article_audience_preview() -> dict:
    """برای تأییدیه‌ی ادمین قبل از ارسال: چند نفر دریافت می‌کنند."""
    n = len(notify_repo.audience_article_all())
    dry = notify_repo.dry_run()
    return {"audience": n, "will_send_to": len(outbox._admin_ids()) if dry else n,
            "enabled": notify_repo.broadcast_enabled(), "dry_run": dry,
            "eta_minutes": round(n / outbox.BATCH_SIZE / 60, 1)}
