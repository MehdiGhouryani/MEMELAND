"""فاز B — اعلام سیگنال: قانون اعتماد، جاروکن، یکتایی، قطع و ادامه، انتظار برای قیمت ورود،
پنجره‌ی زمانی، سقف روزانه، دنبال‌کردن کالر، dry-run، کانال، و محافظت در برابر بک‌فیل."""
import os, sys, json, asyncio, tempfile, shutil
from datetime import datetime, timedelta

TMP = tempfile.mkdtemp()
ADMIN_ID = 2088114041
os.environ.update(BOT_TOKEN="123456:TEST", ADMIN_IDS=str(ADMIN_ID),
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"),
                  NOTIFY_DB_FILE=os.path.join(TMP, "notify.db"))
sys.path.insert(0, ".")

from signal_bot.config import settings
settings.setup_logging()
settings.SITE_URL = "https://x.y"
settings.CHANNEL_ID = "-1001234567890"
from signal_bot.db import connection as bot_db, notify_db, notify_repo, users_repo, staff_repo, signals_repo
from signal_bot.site import db as site_db, signals as site_signals, auth as site_auth
from signal_bot.services import announce, outbox, site_sync
from signal_bot.services import notify_render as nr
from telegram.error import Forbidden

bot_db.init_db(); site_db.init_db(); notify_db.init_db()

R = []
def check(name, cond, detail=""):
    R.append((name, bool(cond)))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   [{detail}]" if detail else ""))

def sql(db, q, *a):
    conn = db.get_db(); conn.execute(q, a); conn.commit(); conn.close()

def reset():
    for t in ("notification_outbox", "notify_prefs", "caller_follows", "flags"):
        sql(notify_db, f"DELETE FROM {t}")
    sql(site_db, "DELETE FROM signals")
    announce._skipped_logged.clear(); outbox._paused_until = 0.0
    notify_repo.set_flag("broadcast_enabled", "1")

def outbox_rows(kind=None):
    conn = notify_db.get_db()
    q = "SELECT chat_id, kind, ref_id, status, payload FROM notification_outbox"
    r = conn.execute(q + (" WHERE kind=?" if kind else ""), (kind,) if kind else ()).fetchall(); conn.close(); return r

def announced_at(sid):
    conn = site_db.get_db(); r = conn.execute("SELECT announced_at FROM signals WHERE id=?", (sid,)).fetchone(); conn.close()
    return r[0] if r else None

def mk(owner=502, coin="$AAA", **kw):
    return site_signals.create_signal(owner_telegram_id=owner, coin=coin, caller_name=f"C{owner}",
                                      channel="dex", risk_level="low", **kw)

class FakeBot:
    def __init__(self): self.sent, self.script = [], {}
    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None, **kw):
        if self.script.get(chat_id): raise self.script[chat_id].pop(0)
        self.sent.append((chat_id, text)); return True
    async def send_photo(self, chat_id, photo, caption=None, **kw):
        self.sent.append((chat_id, caption)); return True

async def noop(_): return None


async def main():
    # کاربران: ۵۰۰ مدیر، ۵۰۱ rookie، ۵۰۲ guardian، ۵۰۳ VIP Helper، ۵۰۴/۵۰۵ مشترک، ۵۰۶ غیرمشترک
    for uid in range(500, 510):
        users_repo.register_user(uid, f"u{uid}", f"User {uid}")
    sql(bot_db, "UPDATE users SET role='guardian' WHERE user_id=502")
    staff_repo.add_vip_helper(503, added_by=ADMIN_ID)

    # ═══ ۱) ماتریس قانون اعتماد ═══
    print("\n=== ۱) قانون اعتماد ===")
    T = lambda **kw: announce.trust_reason({"id": 1, "tier": "free", "source": "manual", **kw})
    check("rookie از وب‌اپ ⇒ اعلام نمی‌شود", T(owner_telegram_id=501) == (None, "untrusted-role"))
    check("Guardian ⇒ مجاز", T(owner_telegram_id=502)[0] == "auto-publish-role")
    check("ادمین ⇒ مجاز", T(owner_telegram_id=ADMIN_ID)[0] == "staff")
    check("VIP Helper ⇒ مجاز", T(owner_telegram_id=503)[0] == "staff")
    check("مسیر بات (تأییدشده) ⇒ مجاز حتی اگر سازنده rookie باشد", T(owner_telegram_id=501, source="bot")[0] == "bot-approved")
    check("tier=vip ⇒ هرگز (حتی Guardian)", T(owner_telegram_id=502, tier="vip") == (None, "vip"))
    check("tier=vip ⇒ هرگز (حتی مسیر بات)", T(owner_telegram_id=502, tier="vip", source="bot") == (None, "vip"))
    check("بدون سازنده ⇒ رد", T(owner_telegram_id=None) == (None, "no-owner"))
    check("سازنده‌ی ناشناس (ثبت‌نشده) ⇒ rookie ⇒ رد", T(owner_telegram_id=987654321)[0] is None)
    orig = site_auth._is_admin
    site_auth._is_admin = lambda uid: (_ for _ in ()).throw(RuntimeError("db down"))
    check("خطا در تشخیص ⇒ fail-closed (اعتماد نمی‌کند)", T(owner_telegram_id=502) == (None, "trust-check-error"))
    site_auth._is_admin = orig

    # ═══ ۲) کلید خاموش، مسیر عادی، مشترکین ═══
    print("\n=== ۲) جاروکن — کلید، مشترکین، کانال ===")
    reset(); notify_repo.set_flag("broadcast_enabled", "0")
    s1 = mk(502)
    await announce.announce_sweep(None)
    check("کلید خاموش ⇒ هیچ چیز در صف، علامت نخورد", not outbox_rows() and announced_at(s1) is None)
    notify_repo.set_flag("broadcast_enabled", "1")
    notify_repo.set_signals(504, True); notify_repo.set_signals(502, True)       # ۵۰۲ خودِ سازنده
    notify_repo.set_signals(505, True); notify_repo.set_mode(505, "followed")    # ۵۰۵ فقط دنبال‌شده‌ها
    await announce.announce_sweep(None)
    users = {r[0] for r in outbox_rows("signal")}
    check("فقط مشترک opt-in، بدون سازنده، بدون followed-بی‌دنبال‌کردن", users == {504}, str(users))
    ch = outbox_rows("signal_channel")
    check("پست کانال در صف", len(ch) == 1 and str(ch[0][0]) == "-1001234567890", str(ch))
    cp = json.loads(ch[0][4])
    flat = [b for r in cp["buttons"] for b in r]
    check("دکمه‌های کانال: بدون callback_data و بدون web_app", flat and not any("callback_data" in b or "web_app" in b for b in flat))
    check("دکمه‌ی کانال: url با deep-link", any(b.get("url") == f"https://x.y/?open=signal_{s1}" for b in flat))
    up = json.loads([r for r in outbox_rows("signal")][0][4])
    check("پیام کاربر: web_app + دنبال‌کردن کالر", any(b.get("web_app") for r in up["buttons"] for b in r)
          and any(b.get("callback_data") == "notif_follow_502" for r in up["buttons"] for b in r))
    check("signal علامت «اعلام‌شده» خورد", announced_at(s1) is not None)

    # ═══ ۳) یکتایی و قطع و ادامه ═══
    print("\n=== ۳) یکتایی و قطع و ادامه ===")
    n_before, t_before = len(outbox_rows()), announced_at(s1)
    await announce.announce_sweep(None); await announce.announce_sweep(None)
    check("جاروی مجدد: صفر ردیف جدید، علامت ثابت", len(outbox_rows()) == n_before and announced_at(s1) == t_before)
    s2 = mk(502, "$BBB")
    sig = nr.render_signal_message({"id": s2, "coin": "$BBB", "caller_id": 502, "caller_name": "C502"}, "https://x.y")
    outbox.enqueue("signal", s2, [504], sig)          # شبیه‌سازی: enqueue شد ولی قبل از علامت‌زدن مُردیم
    check("پیش‌شرط: enqueue شده ولی علامت نخورده", announced_at(s2) is None)
    c0 = len([r for r in outbox_rows("signal") if r[2] == str(s2)])
    await announce.announce_sweep(None)
    c1 = len([r for r in outbox_rows("signal") if r[2] == str(s2)])
    check("بعد از «کرش»: پیام تکراری نمی‌سازد، فقط علامت می‌زند", c0 == c1 == 1 and announced_at(s2) is not None, f"{c0}->{c1}")

    # ═══ ۴) رد شدن‌ها ═══
    print("\n=== ۴) سیگنال‌هایی که نباید اعلام شوند ===")
    reset()
    notify_repo.set_signals(504, True)
    rk = mk(501, "$ROOKIE"); vip = mk(502, "$VIP", tier="vip")
    closed = mk(502, "$CLOSED"); sql(site_db, "UPDATE signals SET outcome_status='win' WHERE id=?", closed)
    pend = mk(502, "$PEND"); sql(site_db, "UPDATE signals SET review_status='pending' WHERE id=?", pend)
    old = mk(502, "$OLD", created_at=(datetime.utcnow() - timedelta(hours=2)).isoformat())
    await announce.announce_sweep(None)
    check("rookie/vip/بسته‌شده/تأییدنشده/قدیمی: هیچ‌کدام اعلام نشد",
          not outbox_rows() and all(announced_at(i) is None for i in (rk, vip, closed, pend, old)))

    # ═══ ۵) انتظار برای قیمت ورود ═══
    print("\n=== ۵) انتظار برای قیمت ورود ===")
    reset(); notify_repo.set_signals(504, True)
    a = mk(502, "$WAIT", contract_address="0x" + "ab" * 20)
    r_early = announce.run_sweep(now=datetime.utcnow() + timedelta(seconds=3))
    check("سیگنال با CA و بدون قیمت، در ۳ ثانیه: منتظر می‌ماند", r_early[0]["action"] == "waiting" and not outbox_rows())
    r_late = announce.run_sweep(now=datetime.utcnow() + timedelta(seconds=30))
    pl = json.loads(outbox_rows("signal")[0][4])["text"]
    check("بعد از ۲۰ ثانیه: بدون قیمت اعلام می‌شود (هرگز معطل نمی‌ماند)",
          r_late[0]["action"] == "announced" and "قیمت ورود" not in pl)
    reset(); notify_repo.set_signals(504, True)
    b = mk(502, "$HASPRICE", contract_address="0x" + "cd" * 20, chain="eth", entry_price=0.0000412)
    r_now = announce.run_sweep(now=datetime.utcnow() + timedelta(seconds=1))
    pl2 = json.loads(outbox_rows("signal")[0][4])["text"]
    check("با قیمت ورود: فوری، و قیمت داخل پیام", r_now[0]["action"] == "announced" and "$0.0000412" in pl2)
    reset(); notify_repo.set_signals(504, True)
    mk(502, "$NOCA")
    check("بدون CA: انتظار ندارد", announce.run_sweep(now=datetime.utcnow() + timedelta(seconds=1))[0]["action"] == "announced")

    # ═══ ۶) سقف روزانه، دنبال‌کردن، dry-run ═══
    print("\n=== ۶) سقف، دنبال‌کردن، dry-run ===")
    reset(); notify_repo.set_signals(504, True)
    sql(notify_db, "UPDATE notify_prefs SET daily_cap=1 WHERE user_id=504")
    mk(502, "$C1"); await announce.announce_sweep(None)
    mk(502, "$C2"); await announce.announce_sweep(None)
    check("سقف روزانه‌ی ۱: سیگنال دوم برای آن کاربر نمی‌رود", len(outbox_rows("signal")) == 1, str(len(outbox_rows("signal"))))
    reset(); notify_repo.set_signals(505, True); notify_repo.set_mode(505, "followed"); notify_repo.follow(505, 502)
    mk(502, "$F1"); mk(503, "$F2")
    await announce.announce_sweep(None)
    got = {(r[0], r[2]) for r in outbox_rows("signal")}
    check("حالت followed: فقط سیگنال کالرِ دنبال‌شده", len(got) == 1 and list(got)[0][0] == 505, str(got))
    reset(); notify_repo.set_signals(504, True); notify_repo.set_flag("dry_run", "1")
    mk(502, "$DRY"); await announce.announce_sweep(None)
    rcpt = {r[0] for r in outbox_rows()}
    check("dry-run: فقط ادمین‌ها (نه مشترک، نه کانال واقعی)", rcpt == {ADMIN_ID}, str(rcpt))

    # ═══ ۷) کانال: @name و حذف بات از کانال ═══
    print("\n=== ۷) کانال ===")
    reset()
    settings.CHANNEL_ID = "@mychannel"
    mk(502, "$CH"); await announce.announce_sweep(None)
    chrow = outbox_rows("signal_channel")
    check("CHANNEL_ID به شکل @name پذیرفته می‌شود", len(chrow) == 1 and chrow[0][0] == "@mychannel", str(chrow))
    bot = FakeBot(); bot.script["@mychannel"] = [Forbidden("Forbidden: bot is not a member of the channel chat")]
    try:
        await outbox.process_batch(bot, now=1.0, sleep=noop, quiet=False); crashed = False
    except Exception:
        crashed = True
    check("بات از کانال حذف شد: کارگر نمی‌ترکد و آیتم dead می‌شود",
          not crashed and outbox_rows("signal_channel")[0][3] == "dead")
    settings.CHANNEL_ID = ""
    reset(); mk(502, "$NOCH"); await announce.announce_sweep(None)
    check("بدون CHANNEL_ID: پست کانال ساخته نمی‌شود", not outbox_rows("signal_channel"))
    settings.CHANNEL_ID = "-1001234567890"

    # ═══ ۸) محافظت در برابر بک‌فیل (اعلام انبوه قدیمی‌ها) ═══
    print("\n=== ۸) بک‌فیل ===")
    reset(); notify_repo.set_signals(504, True)
    old_ts = (datetime.utcnow() - timedelta(days=3)).isoformat()
    bid_old = signals_repo.insert_signal(502, "$BACKFILL", channel="alt"); signals_repo.set_signal_status(bid_old, "approved")
    sql(bot_db, "UPDATE signals SET created_at=? WHERE id=?", old_ts, bid_old)
    bid_new = signals_repo.insert_signal(502, "$FRESHBOT", channel="alt"); signals_repo.set_signal_status(bid_new, "approved")
    await site_sync.reconcile()
    conn = site_db.get_db()
    row_old = conn.execute("SELECT id, created_at FROM signals WHERE bot_signal_id=?", (bid_old,)).fetchone()
    conn.close()
    check("بک‌فیل created_at اصلی را حفظ می‌کند (۳ روز قبل، نه الان)",
          row_old and row_old[1][:10] == old_ts[:10], str(row_old))
    await announce.announce_sweep(None)
    names = [json.loads(r[4])["text"] for r in outbox_rows("signal")]
    check("سیگنال قدیمیِ بک‌فیل‌شده اعلام نمی‌شود", not any("BACKFILL" in t for t in names))
    check("سیگنال تازه‌ی ربات (تأییدشده) اعلام می‌شود", any("FRESHBOT" in t for t in names), str(len(names)))

    # ═══ ۹) سرتاسری: از اعلام تا رسیدن به کاربر و کانال ═══
    print("\n=== ۹) سرتاسری ===")
    reset(); notify_repo.set_signals(504, True)
    mk(502, "$E2E", contract_address="0x" + "ef" * 20, chain="eth", entry_price=0.5)
    await announce.announce_sweep(None)
    bot = FakeBot()
    now = 10.0
    while (await outbox.process_batch(bot, now=now, sleep=noop, quiet=False))["picked"]:
        now += 1
    dest = {str(c) for c, _ in bot.sent}
    check("کاربر مشترک و کانال هر دو پیام گرفتند", dest == {"504", "-1001234567890"}, str(dest))
    check("متن رسیده درست است", all("E2E" in t for _, t in bot.sent))
    await announce.announce_sweep(None)
    check("اعلام دوباره‌ی همان سیگنال: صفر پیام تازه", not (await outbox.process_batch(bot, now=now + 5, sleep=noop, quiet=False))["picked"])

    # ═══ ۱۰) قالب کانال به‌تنهایی ═══
    print("\n=== ۱۰) قالب کانال ===")
    ch1 = nr.render_signal_message({"id": 3, "coin": "$X", "caller_id": 9, "caller_name": "N",
                                    "contract_address": "0x" + "ab" * 20}, "http://insecure", for_channel=True)
    check("با SITE_URL غیر-https: دکمه‌ی url هم ساخته نمی‌شود، فقط copy_text",
          [b for r in ch1["buttons"] for b in r] == [{"text": "📋 کپی آدرس", "copy_text": "0x" + "ab" * 20}])

    failed = [n for n, ok in R if not ok]
    print("\n" + "=" * 60)
    print(f"مجموع: {len(R)}  |  موفق: {len(R)-len(failed)}  |  ناموفق: {len(failed)}")
    for f in failed: print("   ✗", f)
    print("=" * 60)
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if failed else 0

sys.exit(asyncio.run(main()))
