"""
سینک بات → سایت (Memeland Hub). بعد از تأیید (دستی یا خودکار) یه سیگنال، یا
ثبت/آپدیت نتیجه‌ش، این ماژول همون رویداد رو به دیتابیس سایت منعکس می‌کنه.

بات و سایت هم‌محل‌ان (یه پروسه، دو SQLite جدا)، پس این‌جا فراخوانی مستقیم
تابع پایتونیه (signal_bot.site.signals)، نه HTTP. عمداً fire-and-forget به این
معنی که هیچ‌وقت raise نمی‌کنه (جریان اصلی بات نباید بترکه) — ولی برخلاف قبل،
دیگه کاملاً بی‌صدا نیست: خروجی True/False برمی‌گردونه تا فراخوان (مثلاً
admin.py) بتونه به کاربر واقعی نشون بده که سینک شکست خورده، نه این‌که فقط تو
لاگ گم بشه. همچنین برای خطاهای گذرا (مثلاً "database is locked" زیر بار
هم‌زمان) یه retry کوتاه داره.
"""
import asyncio
import logging
import sqlite3

from signal_bot.site import signals as site_signals

logger = logging.getLogger(__name__)

# نگاشت enum نتیجه‌ی بات (RESULT_LABEL تو config/settings.py) → (رشته‌ی نمایشی
# سایت, outcome_status سایت).
RESULT_TO_SITE = {
    "win_10x": ("🚀 بالای ۱۰ایکس", "win"),
    "win_5x":  ("💎 ۵ تا ۱۰ایکس", "win"),
    "win_2x":  ("✅ ۲ تا ۵ایکس", "win"),
    "win_sl":  ("🎯 SL/TP عالی", "win"),
    "loss":    ("❌ ضرر", "loss"),
}

_RETRY_ATTEMPTS = 3
_RETRY_DELAY_SECONDS = 0.4


async def push_signal_created(bot_signal_id: int, owner_telegram_id: int, coin: str,
                               direction, signal_type: str, note: str = "",
                               channel: str = "alt", tier: str = "free",
                               photo_url=None, caller_name: str = None,
                               risk_level: str = "low", created_at: str = None) -> bool:
    """بعد از تأیید (دستی یا خودکار) یه سیگنال، این رو صدا بزن. هیچ‌وقت raise
    نمی‌کنه؛ ولی True/False برمی‌گردونه تا فراخوان بفهمه سینک واقعاً موفق بوده
    یا نه (قبلاً همیشه None بود و شکست کاملاً بی‌صدا می‌موند).
    caller_name رو صداکننده از users_repo می‌گیره و پاس می‌ده. signal_type
    استفاده نمی‌شه — مدل داده‌ی سایت اصلاً معادلی نداره.
    risk_level: فیچر جدید (خواسته‌ی شریک) — پیش‌فرض کم‌ریسک."""
    from signal_bot.db import signals_repo
    for attempt in range(1, _RETRY_ATTEMPTS + 1):
        try:
            site_id = site_signals.create_signal(
                owner_telegram_id=owner_telegram_id, caller_name=caller_name, channel=channel,
                coin=coin or "", direction=direction, tier=tier, note=note or "", before_img=photo_url,
                source="bot", bot_signal_id=bot_signal_id, risk_level=risk_level,
                # ⚠️ بک‌فیل/resync باید created_at *اصلی* را بدهند. بدون آن، ردیف سایت
                # «همین لحظه» ساخته می‌شد و سیگنال ماه‌های پیش مثل سیگنال تازه به نظر
                # می‌رسید ⇒ اعلام انبوه سیگنال‌های قدیمی به مشترکین. مسیر عادی (تأیید
                # لحظه‌ای) None می‌دهد و پیش‌فرض «همین لحظه» همان رفتار درست است.
                created_at=created_at,
            )
            # 🚨 فیکس: لینک معکوس (bot.signals.site_signal_id) اینجا هیچ‌وقت
            # ست نمی‌شد — فقط جهت رفت (site.signals.bot_signal_id) ست می‌شد.
            # نتیجه: برای سیگنال‌های *بومیِ ربات* (اکثریت قریب‌به‌اتفاق
            # سیگنال‌ها، چون از /fullsignal میان)، signals_repo.get_by_site_id
            # همیشه None برمی‌گردوند — یعنی delete_from_site و
            # push_result_from_site (که این تابع رو صدا می‌زنن) نمی‌تونستن
            # ردیف رباتی متناظر رو پیدا کنن. اثر عملی: حذف یه سیگنالِ
            # بومیِ ربات از وب‌اپ، ردیفش رو از سایت پاک می‌کرد ولی تو
            # دیتابیس ربات دست‌نخورده باقی می‌موند — یعنی همچنان تو
            # لیدربورد/سوابق ربات دیده می‌شد، درست همون چیزی که «حذف
            # نمی‌شن» توصیف می‌کنه، فقط این‌بار برای سیگنال‌های بومیِ ربات
            # به‌جای سیگنال‌های وب‌اپ.
            try:
                signals_repo.link_site_id(bot_signal_id, site_id)
            except Exception as e:
                logger.warning("site_sync: لینک معکوس bot#%s → site#%s ناموفق: %s",
                               bot_signal_id, site_id, e)
            logger.info("site_sync: سیگنال #%s به سایت منعکس شد (تلاش %s)", bot_signal_id, attempt)
            return True
        except sqlite3.IntegrityError:
            # bot_signal_id تو site.db یونیکه. اگه این خطا بگیریم، یعنی یه
            # فراخوانی هم‌زمان دیگری از قبل موفق سینک کرده؛ این خودش شکست
            # نیست، signal واقعاً تو سایت هست و reconcile در /sync_all شکاف‌های
            # باقی‌مانده را ترمیم می‌کند.
            logger.info("site_sync: سیگنال #%s ظاهراً هم‌زمان جای دیگه سینک شده (race)، نه شکست واقعی", bot_signal_id)
            return True
        except sqlite3.OperationalError as e:
            # این کلاس خطا (عمدتاً "database is locked") معمولاً گذراست —
            # ارزش یه retry کوتاه رو داره، برخلاف بقیه‌ی خطاها.
            logger.warning("site_sync: push_signal_created #%s تلاش %s شکست (%s)", bot_signal_id, attempt, e)
            if attempt < _RETRY_ATTEMPTS:
                await asyncio.sleep(_RETRY_DELAY_SECONDS * attempt)
        except Exception as e:
            logger.error("site_sync: push_signal_created #%s خطای غیرقابل‌تکرار: %s", bot_signal_id, e)
            return False
    logger.error("site_sync: push_signal_created #%s بعد از %s تلاش شکست خورد", bot_signal_id, _RETRY_ATTEMPTS)
    return False


async def push_signal_result(bot_signal_id: int, result_key: str, points: int) -> bool:
    """بعد از apply_result (خودگزارش‌دهی یا ادمین)، این رو صدا بزن. هیچ‌وقت raise
    نمی‌کنه؛ True/False برمی‌گردونه (نگاه کن به توضیح push_signal_created).
    points فقط برای سازگاری امضا نگه داشته شده — مدل داده‌ی سایت ستونی
    برای امتیاز نداره."""
    display, outcome = RESULT_TO_SITE.get(result_key, (result_key, "open"))
    for attempt in range(1, _RETRY_ATTEMPTS + 1):
        try:
            site_id = site_signals.get_id_by_bot_signal_id(bot_signal_id)
            if site_id is None:
                logger.warning("site_sync: سیگنال بات #%s رو تو سایت پیدا نکردم (هنوز سینک نشده؟)", bot_signal_id)
                return False
            site_signals.set_result(site_id, display, outcome)
            logger.info("site_sync: نتیجه‌ی سیگنال #%s به سایت منعکس شد (تلاش %s)", bot_signal_id, attempt)
            return True
        except sqlite3.OperationalError as e:
            logger.warning("site_sync: push_signal_result #%s تلاش %s شکست (%s)", bot_signal_id, attempt, e)
            if attempt < _RETRY_ATTEMPTS:
                await asyncio.sleep(_RETRY_DELAY_SECONDS * attempt)
        except Exception as e:
            logger.error("site_sync: push_signal_result #%s خطای غیرقابل‌تکرار: %s", bot_signal_id, e)
            return False
    logger.error("site_sync: push_signal_result #%s بعد از %s تلاش شکست خورد", bot_signal_id, _RETRY_ATTEMPTS)
    return False


# ══════════════════════════════════════════════════════════════════════════
#  جهت معکوس: سایت → ربات
#
#  🚨 تا این نسخه، سینک فقط یک‌طرفه بود (ربات → سایت). سیگنالی که از وب‌اپ
#  ثبت می‌شد هیچ‌وقت وارد دیتابیس ربات نمی‌شد، و چون تمام نماهای ربات از
#  جدول signals دیتابیس ربات می‌خونن، اون سیگنال‌ها در چت اصلاً وجود
#  نداشتن. این بخش اون شکاف رو می‌بنده.
# ══════════════════════════════════════════════════════════════════════════

import re

# ⚠️ مدل نتیجه‌ی دو طرف یکی نیست:
#   • سایت: یه متن آزاد ('+240%') + outcome_status از سه‌تایی open/win/loss
#   • ربات: یه کلید از مجموعه‌ی بسته (win_10x/win_5x/win_2x/win_sl/loss) که
#     مستقیم به جدول امتیاز (settings.POINT_TABLE) وصله
# برای سایت → ربات باید متن آزاد رو به یه کلید نگاشت کنیم. آستانه‌ها همون
# معنای ایکس‌محورِ برچسب‌های خودِ ربات‌ان (۲ایکس یعنی +۱۰۰٪، ۵ایکس یعنی
# +۴۰۰٪، ۱۰ایکس یعنی +۹۰۰٪). اگه هیچ عددی تو متن نبود، محافظه‌کارانه‌ترین
# حالتِ برد (win_sl، ۲ امتیاز) انتخاب می‌شه — نه بیشترین.
_X_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*[xX×]")
_PCT_PATTERN = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*%")


def site_result_to_bot_key(result_text: str, outcome_status: str) -> str:
    """('+240%', 'win') → 'win_2x'  ·  ('', 'loss') → 'loss'  ·  (…, 'open') → 'open'"""
    status = (outcome_status or "open").lower()
    if status == "loss":
        return "loss"
    if status != "win":
        return "open"

    text = str(result_text or "").strip()
    # برچسب‌های نمایشی‌ای که خود بات به سایت می‌فرستد باید دقیقاً قابل‌برگشت باشند؛
    # وگرنه ممیزی، نتیجه‌های bot-origin را اشتباهاً win_sl تشخیص می‌دهد.
    for result_key, (display_label, mapped_status) in RESULT_TO_SITE.items():
        if text == display_label and status == mapped_status:
            return result_key

    m = _X_PATTERN.search(text)
    if m:
        try:
            multiple = float(m.group(1))
        except ValueError:
            multiple = 0.0
    else:
        m = _PCT_PATTERN.search(text)
        try:
            multiple = 1.0 + (float(m.group(1)) / 100.0) if m else 0.0
        except ValueError:
            multiple = 0.0

    if multiple >= 10:
        return "win_10x"
    if multiple >= 5:
        return "win_5x"
    if multiple >= 2:
        return "win_2x"
    return "win_sl"


def push_signal_from_site(site_signal_id: int, owner_telegram_id: int, coin: str,
                          direction=None, note: str = "", channel: str = "alt",
                          risk_level: str = "low", created_at: str = None,
                          display_name: str = None, username: str = None) -> bool:
    """
    یه سیگنالِ ثبت‌شده در وب‌اپ رو به دیتابیس ربات منعکس می‌کنه، و ردیف سایت
    رو هم به id جدید ربات لینک می‌کنه (لینک دوطرفه).

    ⚠️ نکته‌ی حیاتی: تقریباً همه‌ی کوئری‌های ربات
    `FROM signals s JOIN users u ON s.user_id=u.user_id` دارن. اگه کاربر
    ردیفی تو جدول users نداشته باشه (مثلاً هیچ‌وقت /start نزده و فقط از
    وب‌اپ استفاده کرده)، سیگنالش با JOIN حذف می‌شه و باز هم نامرئی می‌مونه —
    یعنی همون باگ، فقط یه لایه عمیق‌تر. پس اول وجود ردیف users تضمین می‌شه.
    """
    from signal_bot.db import signals_repo, users_repo
    from signal_bot.site import signals as site_signals

    if signals_repo.get_by_site_id(site_signal_id) is not None:
        return True  # از قبل سینک شده — idempotent

    try:
        users_repo.register_user(
            owner_telegram_id,
            username or "",
            display_name or f"User_{owner_telegram_id}",
        )
    except Exception as e:
        logger.warning("site_sync: ساخت ردیف users برای %s ناموفق: %s", owner_telegram_id, e)

    for attempt in range(1, _RETRY_ATTEMPTS + 1):
        try:
            bot_id = signals_repo.insert_from_site(
                site_signal_id=site_signal_id, user_id=owner_telegram_id, coin=coin or "",
                direction=direction, description=note or "", channel=channel or "alt",
                risk_level=risk_level or "low", created_at=created_at,
            )
            try:
                site_signals.set_bot_signal_id(site_signal_id, bot_id)
            except Exception as e:
                # لینک معکوس نتونست ست بشه (مثلاً تداخل UNIQUE). سیگنال خودش
                # سینک شده، پس این شکست کامل نیست — ولی باید دیده بشه.
                logger.warning("site_sync: لینک معکوس site#%s → bot#%s ناموفق: %s",
                               site_signal_id, bot_id, e)
            logger.info("site_sync: سیگنال سایت #%s → ربات #%s (تلاش %s)",
                        site_signal_id, bot_id, attempt)
            return True
        except sqlite3.OperationalError as e:
            logger.warning("site_sync: push_signal_from_site site#%s تلاش %s شکست (%s)",
                           site_signal_id, attempt, e)
            if attempt < _RETRY_ATTEMPTS:
                import time as _t
                _t.sleep(_RETRY_DELAY_SECONDS * attempt)
        except Exception as e:
            logger.error("site_sync: push_signal_from_site site#%s خطای غیرقابل‌تکرار: %s",
                         site_signal_id, e)
            return False
    logger.error("site_sync: push_signal_from_site site#%s بعد از %s تلاش شکست خورد",
                 site_signal_id, _RETRY_ATTEMPTS)
    return False


def push_signal_edits_from_site(site_signal_id: int, fields: dict) -> bool:
    """فیلدهای مشترکِ ویرایش‌شده در سایت را به سیگنال لینک‌شده‌ی ربات می‌فرستد."""
    from signal_bot.db import signals_repo

    for attempt in range(1, _RETRY_ATTEMPTS + 1):
        try:
            ok = signals_repo.update_from_site(site_signal_id, fields)
            if ok:
                logger.info(
                    "site_sync: ویرایش site#%s به ربات منعکس شد (تلاش %s، fields=%s)",
                    site_signal_id, attempt, sorted(fields),
                )
            return bool(ok)
        except sqlite3.OperationalError as error:
            logger.warning(
                "site_sync: push_signal_edits_from_site site#%s تلاش %s شکست (%s)",
                site_signal_id, attempt, error,
            )
            if attempt < _RETRY_ATTEMPTS:
                import time as _t
                _t.sleep(_RETRY_DELAY_SECONDS * attempt)
        except Exception as error:
            logger.error(
                "site_sync: push_signal_edits_from_site site#%s خطا: %s",
                site_signal_id, error,
            )
            return False
    return False


def push_result_from_site(site_signal_id: int, result_text: str, outcome_status: str) -> bool:
    """
    نتیجه‌ای که از وب‌اپ ثبت شده رو به ربات منعکس می‌کنه — از طریق همون
    services/results.apply_result که مسیر خودِ ربات هم استفاده می‌کنه، تا
    امتیاز/استریک/سطح دقیقاً یکسان حساب بشن و دو مسیر از هم جدا نیفتن.
    """
    from signal_bot.db import signals_repo
    from signal_bot.services import results

    bot_id = signals_repo.get_by_site_id(site_signal_id)

    if bot_id is None:
        # 🚨 خودترمیمی: به‌جای فقط لاگ‌کردن و متوقف شدن، همین الان تلاش
        # می‌کنیم لینک رو بسازیم — دقیقاً همون کاری که reconcile() انجام
        # می‌ده، ولی به‌جای اینکه منتظر بمونیم ادمین یادش بیفته /sync_all
        # بزنه. این دقیقاً برای سیگنال‌های سایت-محورِ قدیمی (قبل از دیپلوی
        # سینک دوطرفه) اتفاق می‌افته و بدون این، ثبت نتیجه‌شون تا ابد فقط
        # تو سایت می‌مونه و امتیاز/لیدربورد ربات هیچ‌وقت به‌روز نمی‌شه.
        from signal_bot.site import signals as site_signals
        row = site_signals.get_by_id_full(site_signal_id)
        if row and row.get("owner_telegram_id"):
            healed = push_signal_from_site(
                site_signal_id=row["id"], owner_telegram_id=row["owner_telegram_id"],
                coin=row["coin"], direction=row["direction"], note=row["note"] or "",
                channel=row["channel"] or "alt", risk_level=row["risk_level"] or "low",
                created_at=row["created_at"], display_name=row.get("caller_name"),
            )
            if healed:
                bot_id = signals_repo.get_by_site_id(site_signal_id)
                logger.info("site_sync: خودترمیمی site#%s → bot#%s قبل از ثبت نتیجه",
                           site_signal_id, bot_id)

    if bot_id is None:
        logger.warning("site_sync: سیگنال سایت #%s بعد از تلاش خودترمیمی هم معادل رباتی پیدا نکرد",
                       site_signal_id)
        return False

    key = site_result_to_bot_key(result_text, outcome_status)
    if key == "open":
        return True  # چیزی برای امتیازدهی نیست

    try:
        outcome = results.apply_result(bot_id, key, set_by_user_id=0)
        if not outcome.get("ok"):
            logger.warning("site_sync: apply_result برای ربات #%s رد شد: %s",
                           bot_id, outcome.get("error"))
            return False
        logger.info("site_sync: نتیجه‌ی سایت #%s → ربات #%s key=%s pts=%s",
                    site_signal_id, bot_id, key, outcome.get("new_points"))
        return True
    except Exception as e:
        logger.error("site_sync: push_result_from_site site#%s خطا: %s", site_signal_id, e)
        return False


def delete_from_site(site_signal_id: int) -> bool:
    """وقتی یه سیگنال از وب‌اپ حذف می‌شه، ردیف متناظرش تو ربات هم باید بره،
    وگرنه دو طرف از هم جدا می‌افتن (همون واگرایی که داشت پیش می‌اومد)."""
    from signal_bot.db import signals_repo
    from signal_bot.db.connection import get_db

    bot_id = signals_repo.get_by_site_id(site_signal_id)
    if bot_id is None:
        return True
    conn = None
    try:
        conn = get_db()
        conn.execute("DELETE FROM signals WHERE id=?", (bot_id,))
        conn.commit()
        logger.info("site_sync: سیگنال ربات #%s همراه سایت #%s حذف شد", bot_id, site_signal_id)
        return True
    except Exception as e:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.error("site_sync: حذف ربات #%s ناموفق: %s", bot_id, e)
        return False
    finally:
        if conn is not None:
            conn.close()


# ══════════════════════════════════════════════════════════════════════════
#  آشتی‌دادن دو دیتابیس (backfill)
#
#  سینک لحظه‌ای فقط سیگنال‌های *جدید* رو درست می‌کنه. هرچی قبل از این پچ
#  ثبت شده، همچنان فقط یک طرف وجود داره — همون «سیگنال‌های ثبتی قبلی فقط
#  تو چت دیده می‌شن». این تابع هر دو جهت رو یک‌بار می‌سازه.
# ══════════════════════════════════════════════════════════════════════════

def _repair_reciprocal_links(dry_run: bool = False) -> dict:
    """فقط وقتی یک طرف دقیقاً به طرف دیگر اشاره می‌کند و فیلد مقابل خالی است، لینک را ترمیم می‌کند."""
    from signal_bot.db.connection import get_db as get_bot_db
    from signal_bot.site.db import get_db as get_site_db
    from signal_bot.db import signals_repo
    from signal_bot.site import signals as site_signals

    bot_conn = site_conn = None
    stats = {
        "link_repair_candidates": 0,
        "links_repaired": 0,
        "link_repair_failed": 0,
    }
    try:
        bot_conn = get_bot_db()
        site_conn = get_site_db()
        bot_rows = bot_conn.execute(
            "SELECT id, site_signal_id FROM signals"
        ).fetchall()
        site_rows = site_conn.execute(
            "SELECT id, bot_signal_id FROM signals"
        ).fetchall()

        site_by_bot = {}
        bot_by_site = {}
        for site_id, bot_id in site_rows:
            if bot_id is not None:
                site_by_bot.setdefault(bot_id, []).append(site_id)
        for bot_id, site_id in bot_rows:
            if site_id is not None:
                bot_by_site.setdefault(site_id, []).append(bot_id)

        candidates = []
        for bot_id, site_id in bot_rows:
            if site_id is None:
                matches = site_by_bot.get(bot_id, [])
                if len(matches) == 1:
                    candidates.append(("bot", bot_id, matches[0]))
        for site_id, bot_id in site_rows:
            if bot_id is None:
                matches = bot_by_site.get(site_id, [])
                if len(matches) == 1:
                    candidates.append(("site", site_id, matches[0]))

        stats["link_repair_candidates"] = len(candidates)
        if dry_run or not candidates:
            return stats

        # Close discovery readers before opening independent write transactions.
        bot_conn.close()
        bot_conn = None
        site_conn.close()
        site_conn = None

        for candidate in candidates:
            try:
                if candidate[0] == "bot":
                    _kind, bot_id, site_id = candidate
                    repaired = signals_repo.repair_site_signal_link(bot_id, site_id)
                else:
                    _kind, site_id, bot_id = candidate
                    repaired = site_signals.repair_bot_signal_link(site_id, bot_id)
                stats["links_repaired" if repaired else "link_repair_failed"] += 1
            except Exception:
                stats["link_repair_failed"] += 1
                logger.exception("site_sync: ترمیم لینک یک‌طرفه ناموفق بود: %s", candidate)
        return stats
    except Exception as error:
        stats["link_repair_failed"] += 1
        stats["link_repair_error"] = str(error)
        logger.exception("site_sync: کشف لینک‌های قابل‌ترمیم شکست خورد")
        return stats
    finally:
        if bot_conn is not None:
            bot_conn.close()
        if site_conn is not None:
            site_conn.close()


async def reconcile(dry_run: bool = False) -> dict:
    """
    برمی‌گردونه dict با شمارش‌ها. هیچ‌وقت raise نمی‌کنه.
    dry_run=True فقط گزارش می‌ده و چیزی نمی‌نویسه.
    """
    from signal_bot.db import signals_repo, users_repo
    from signal_bot.site import signals as site_signals

    stats = {"bot_total": 0, "site_total": 0, "bot_to_site": 0, "site_to_bot": 0,
             "bot_failed": 0, "site_failed": 0, "already": 0}
    stats.update(_repair_reciprocal_links(dry_run=dry_run))

    # ── جهت ۱: سیگنال‌های approvedِ ربات که تو سایت نیستن ────────────────
    approved, _linked = signals_repo.get_sync_snapshot()
    stats["bot_total"] = len(approved)
    for sid in approved:
        if site_signals.get_id_by_bot_signal_id(sid) is not None:
            stats["already"] += 1
            continue
        row = signals_repo.get_signal_owner(sid)
        if not row:
            continue
        uid, coin, direction, _photo, signal_type, description, channel, risk_level = row
        if dry_run:
            stats["bot_to_site"] += 1
            continue
        # عکس عمداً منتقل نمی‌شه: آپلود دوباره‌ی صدها فایل از تلگرام، هم کنده
        # هم ریسک rate-limit داره. متن و متادیتا مهم‌ترن؛ عکس برای سیگنال‌های
        # جدید از مسیر عادی منتقل می‌شه.
        ok = await push_signal_created(
            bot_signal_id=sid, owner_telegram_id=uid, coin=coin, direction=direction,
            signal_type=signal_type, note=description or "", photo_url=None,
            channel=channel or "alt", caller_name=users_repo.get_full_name(uid),
            risk_level=risk_level or "low", created_at=signals_repo.get_created_at(sid),
        )
        stats["bot_to_site" if ok else "bot_failed"] += 1

    # ── جهت ۲: سیگنال‌های سایت که معادل رباتی ندارن ─────────────────────
    unlinked = site_signals.get_unlinked_rows()
    stats["site_total"] = site_signals.count_all()
    for row in unlinked:
        if dry_run:
            stats["site_to_bot"] += 1
            continue
        ok = push_signal_from_site(
            site_signal_id=row["id"], owner_telegram_id=row["owner_telegram_id"],
            coin=row["coin"], direction=row["direction"], note=row["note"] or "",
            channel=row["channel"] or "alt", risk_level=row["risk_level"] or "low",
            created_at=row["created_at"], display_name=row["caller_name"],
        )
        if ok and row.get("outcome_status") in ("win", "loss"):
            push_result_from_site(row["id"], row.get("result") or "", row["outcome_status"])
        stats["site_to_bot" if ok else "site_failed"] += 1

    logger.info(
        "site_sync reconcile%s: botTotal=%s siteTotal=%s bot→site=%s site→bot=%s "
        "already=%s failBot=%s failSite=%s",
        " (dry-run)" if dry_run else "", stats["bot_total"], stats["site_total"],
        stats["bot_to_site"], stats["site_to_bot"], stats["already"],
        stats["bot_failed"], stats["site_failed"],
    )
    return stats


def sync_health() -> dict:
    """ممیزی فقط‌خواندنیِ دو دیتابیس؛ لینک، ارجاع یتیم و واگرایی فیلدها را می‌سنجد."""
    from signal_bot.db.connection import get_db as get_bot_db
    from signal_bot.site.db import get_db as get_site_db

    bot_conn = site_conn = None
    try:
        bot_conn = get_bot_db()
        site_conn = get_site_db()

        def rows_as_dicts(conn, query):
            cursor = conn.execute(query)
            names = [item[0] for item in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]

        bot_rows = rows_as_dicts(
            bot_conn,
            """SELECT id, status, site_signal_id, coin, direction, description,
                      channel, risk_level, result
               FROM signals""",
        )
        site_rows = rows_as_dicts(
            site_conn,
            """SELECT id, bot_signal_id, owner_telegram_id, coin, direction, note,
                      channel, risk_level, outcome_status, result
               FROM signals""",
        )

        bot_by_id = {row["id"]: row for row in bot_rows}
        site_by_id = {row["id"]: row for row in site_rows}
        pairs = set()
        dangling_bot_links = []
        dangling_site_links = []

        for bot in bot_rows:
            site_id = bot.get("site_signal_id")
            if site_id is None:
                continue
            if site_id not in site_by_id:
                dangling_bot_links.append({"bot_signal_id": bot["id"], "site_signal_id": site_id})
            else:
                pairs.add((bot["id"], site_id))

        for site in site_rows:
            bot_id = site.get("bot_signal_id")
            if bot_id is None:
                continue
            if bot_id not in bot_by_id:
                dangling_site_links.append({"site_signal_id": site["id"], "bot_signal_id": bot_id})
            else:
                pairs.add((bot_id, site["id"]))

        link_mismatches = []
        field_drift = {}
        mismatch_samples = []
        normalize = lambda value: "" if value is None else str(value).strip()

        for bot_id, site_id in sorted(pairs):
            bot = bot_by_id[bot_id]
            site = site_by_id[site_id]
            broken_sides = []
            if bot.get("site_signal_id") != site_id:
                broken_sides.append("bot.site_signal_id")
            if site.get("bot_signal_id") != bot_id:
                broken_sides.append("site.bot_signal_id")
            if broken_sides:
                link_mismatches.append({
                    "bot_signal_id": bot_id, "site_signal_id": site_id, "fields": broken_sides
                })

            drifted = []
            comparisons = {
                "coin": (bot.get("coin"), site.get("coin")),
                "direction": (bot.get("direction"), site.get("direction")),
                "channel": (bot.get("channel"), site.get("channel")),
                "risk_level": (bot.get("risk_level"), site.get("risk_level")),
                "description/note": (bot.get("description"), site.get("note")),
            }
            for field, (bot_value, site_value) in comparisons.items():
                if normalize(bot_value) != normalize(site_value):
                    field_drift[field] = field_drift.get(field, 0) + 1
                    drifted.append(field)

            expected_result = site_result_to_bot_key(
                site.get("result") or "", site.get("outcome_status") or "open"
            )
            if normalize(bot.get("result") or "open") != expected_result:
                field_drift["result"] = field_drift.get("result", 0) + 1
                drifted.append("result")

            if drifted and len(mismatch_samples) < 20:
                mismatch_samples.append({
                    "bot_signal_id": bot_id, "site_signal_id": site_id, "fields": drifted
                })

        paired_bot_ids = {bot_id for bot_id, _site_id in pairs}
        paired_site_ids = {site_id for _bot_id, site_id in pairs}
        approved_bot_ids = {row["id"] for row in bot_rows if row.get("status") == "approved"}
        eligible_site_ids = {
            row["id"] for row in site_rows if row.get("owner_telegram_id") is not None
        }

        bot_missing = sum(
            1 for signal_id in approved_bot_ids
            if signal_id not in paired_bot_ids and bot_by_id[signal_id].get("site_signal_id") is None
        )
        site_missing = sum(
            1 for signal_id in eligible_site_ids
            if signal_id not in paired_site_ids and site_by_id[signal_id].get("bot_signal_id") is None
        )
        site_total = len(site_rows)
        in_sync = not (
            bot_missing or site_missing or dangling_bot_links or dangling_site_links
            or link_mismatches or field_drift
        )

        return {
            "bot_approved": len(approved_bot_ids),
            "site_total": site_total,
            "site_eligible": len(eligible_site_ids),
            "bot_missing_in_site": bot_missing,
            "site_missing_in_bot": site_missing,
            "dangling_bot_links": len(dangling_bot_links),
            "dangling_site_links": len(dangling_site_links),
            "link_mismatches": len(link_mismatches),
            "field_drift": field_drift,
            "mismatch_samples": mismatch_samples[:20],
            "link_mismatch_samples": link_mismatches[:20],
            "dangling_bot_link_samples": dangling_bot_links[:20],
            "dangling_site_link_samples": dangling_site_links[:20],
            "in_sync": in_sync,
        }
    except Exception as e:
        logger.exception("site_sync: ممیزی یکپارچگی شکست خورد")
        return {"error": str(e), "in_sync": False}
    finally:
        if bot_conn is not None:
            bot_conn.close()
        if site_conn is not None:
            site_conn.close()
