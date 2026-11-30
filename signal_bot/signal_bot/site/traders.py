"""
ماژول تحلیل داده‌ها و پرونده عمومی تریدرها (Trader Dossier Engine)
"""

import logging
from typing import Any, Dict, Optional

from signal_bot.site import auth
from signal_bot.site.db import get_db
from signal_bot.site.signals import _iso_utc
from signal_bot.db import users_repo

logger = logging.getLogger(__name__)


def is_public_participant(telegram_id: int) -> bool:
    """S5: پرونده‌ی عمومی فقط برای کسانی که در فضای عمومی فعالیت دارند.

    فعالیت = هر کدام از: سیگنال در سایت؛ سیگنال تأییدشده در بات (لیدربورد «سیگنال‌دهندگان» از همین می‌آید، حتی با
    امتیاز صفر)؛ رتبه‌ی ثبت‌شده برای او (لیدربورد «برترین کالرها»)؛ یا امتیاز بیشتر از صفر.
    یعنی دقیقاً کسانی که روی یک لیدربورد عمومی دیده می‌شوند، پرونده دارند.
    کسی که هیچ‌کدام را ندارد (از جمله ادمینِ بی‌فعالیت) با حدس زدن آیدی دیده نمی‌شود، و نقش
    یا is_admin او هم فاش نمی‌شود.
    """
    telegram_id = int(telegram_id)
    try:
        if (users_repo.get_total_pts(telegram_id) or 0) > 0:
            return True
    except Exception:  # noqa: BLE001 — خطای خواندن امتیاز = فقط به سیگنال‌ها نگاه کن
        pass
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT 1 FROM signals WHERE owner_telegram_id = ? LIMIT 1", (telegram_id,))
        if c.fetchone() is not None:
            return True
        c.execute("SELECT 1 FROM caller_ratings WHERE caller_telegram_id = ? LIMIT 1", (telegram_id,))
        if c.fetchone() is not None:
            return True
    finally:
        conn.close()
    try:
        from signal_bot.db import signals_repo
        bot = signals_repo.get_db()
        try:
            return bot.cursor().execute(
                "SELECT 1 FROM signals WHERE user_id = ? AND status = 'approved' LIMIT 1", (telegram_id,)
            ).fetchone() is not None
        finally:
            bot.close()
    except Exception:  # noqa: BLE001 — خطای دیتابیس بات = فقط بر اساس سایت تصمیم بگیر
        return False


def get_trader_dossier(telegram_id: int, viewer=None) -> Optional[Dict[str, Any]]:
    """آمار عمومی تریدر؛ سیگنال VIP فقط برای عضو فعال VIP یا ادمین محاسبه می‌شود."""
    telegram_id = int(telegram_id)
    can_view_vip = bool(
        viewer and not viewer.get("unverified") and (
            viewer.get("is_vip") is True
            or viewer.get("is_admin") is True
            or viewer.get("is_super_admin") is True
        )
    )
    vip_filter = "" if can_view_vip else " AND COALESCE(tier, 'free') != 'vip'"
    if not is_public_participant(telegram_id):
        return None
    quota_info = auth.get_user_role_and_quota(telegram_id)
    profile = auth.get_profile(telegram_id)

    conn = get_db()
    try:
        c = conn.cursor()

        # ⚠️ فیکس: قبلاً این‌جا دنبال جدول «users» تو site.db می‌گشت که اصلاً
        # اونجا وجود نداره (جدول users فقط تو دیتابیس بات، signals.db، هست) —
        # یعنی username/first_name همیشه خالی می‌موند و پرونده‌ی تریدر همیشه
        # به‌جای @username واقعی، فقط "ID: ..." نشون می‌داد. الان مستقیم از
        # دیتابیس بات (users_repo) خونده می‌شه.
        username = None
        first_name = None
        user_row = users_repo.find_by_id(telegram_id)
        if user_row:
            _, full_name, uname, _, _, _ = user_row
            username, first_name = uname, full_name

        # آمار کل سیگنال‌ها
        c.execute(
            """
            SELECT 
                COUNT(*) as total,
                SUM(CASE WHEN outcome_status = 'win' THEN 1 ELSE 0 END) as wins,
                SUM(CASE WHEN outcome_status = 'loss' THEN 1 ELSE 0 END) as losses,
                SUM(CASE WHEN outcome_status = 'open' THEN 1 ELSE 0 END) as opens
            FROM signals 
            WHERE owner_telegram_id = ?{vip_filter}
            """.format(vip_filter=vip_filter),
            (telegram_id,),
        )
        stats = c.fetchone()
        total_signals = stats[0] or 0
        wins = stats[1] or 0
        losses = stats[2] or 0
        opens = stats[3] or 0

        # محاسبه نرخ برد (Win Rate)
        closed_trades = wins + losses
        win_rate = round((wins / closed_trades * 100), 1) if closed_trades > 0 else 0.0

        # بهترین نتیجه ثبت‌شده
        c.execute(
            """
            SELECT coin, result FROM signals 
            WHERE owner_telegram_id = ? AND outcome_status = 'win' AND result IS NOT NULL{vip_filter}
            ORDER BY id DESC LIMIT 1
            """.format(vip_filter=vip_filter),
            (telegram_id,),
        )
        best_call_row = c.fetchone()
        best_call = f"{best_call_row[0]} ({best_call_row[1]})" if best_call_row else "—"

        # ۵ سیگنال اخیر این تریدر
        c.execute(
            """
            SELECT id, coin, channel, result, outcome_status, created_at 
            FROM signals 
            WHERE owner_telegram_id = ?{vip_filter}
            ORDER BY id DESC LIMIT 5
            """.format(vip_filter=vip_filter),
            (telegram_id,),
        )
        recent_signals = [
            {
                "id": r[0],
                "coin": r[1],
                "channel": r[2],
                "result": r[3],
                "outcome_status": r[4],
                # ⚠️ همون فیکس _iso_utc که get_feed گرفت: changed_at/created_at
                # بدون نشانگر منطقه‌ی زمانی ذخیره می‌شن. الان بی‌ضرره چون
                # dossier.js فعلاً created_at رو نمایش نمی‌ده، ولی برای
                # سازگاری و جلوگیری از یه غافلگیری بعدی (اگه یه‌روز زمان
                # نسبی «۳ ساعت پیش» به این کارت اضافه بشه)، همینجا هم اصلاح شد.
                "created_at": _iso_utc(r[5]),
            }
            for r in c.fetchall()
        ]

    except Exception as e:
        logger.error("Error generating dossier for %s: %s", telegram_id, e)
        return None
    finally:
        conn.close()

    display_name = profile.get("display_name") or first_name or (f"@{username}" if username else f"Trader_{telegram_id}")

    return {
        "telegram_id": telegram_id,
        "display_name": display_name,
        "username": username,
        "role_key": quota_info["role_key"],
        "display_role": quota_info["display_role"],
        "is_admin": quota_info["is_admin"],
        "total_signals": total_signals,
        "wins": wins,
        "losses": losses,
        "opens": opens,
        "win_rate": win_rate,
        "best_call": best_call,
        "recent_signals": recent_signals,
    }