"""فاز A — زیرساخت ایمنی اعلان‌ها: زمان ایران، قالب‌ها (ورودی بدخواهانه)، ترجیحات و مخاطب،
صف ارسال (تزریق خطا، قطع و ادامه، یکتایی، بار، قفل دیتابیس)، ذخیره‌ی مقاله‌ها."""
import os, sys, re, json, time, hmac, hashlib, asyncio, tempfile, shutil, threading, sqlite3
from urllib.parse import urlencode
from datetime import datetime, timezone

TMP = tempfile.mkdtemp()
ADMIN_ID, ADMIN2 = 2088114041, 2088114042
BOT_TOKEN = "123456:TEST-TOKEN"
os.environ.update(BOT_TOKEN=BOT_TOKEN, ADMIN_IDS=f"{ADMIN_ID},{ADMIN2}",
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"),
                  NOTIFY_DB_FILE=os.path.join(TMP, "notify.db"))
sys.path.insert(0, ".")

from signal_bot.config import settings
settings.setup_logging()
from signal_bot.db import connection as bot_db, notify_db, notify_repo, users_repo
from signal_bot.site import db as site_db, routes as site_routes, content, kv
from signal_bot.services import outbox, notify_render as nr
from signal_bot.handlers import notifications as nh
from signal_bot import utils
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient

bot_db.init_db(); site_db.init_db(); notify_db.init_db()

R = []
def check(name, cond, detail=""):
    R.append((name, bool(cond)))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   [{detail}]" if detail else ""))

def reset():
    conn = notify_db.get_db()
    for t in ("notification_outbox", "notify_prefs", "caller_follows", "flags"):
        conn.execute(f"DELETE FROM {t}")
    conn.commit(); conn.close()
    outbox._paused_until = 0.0

def enable(on=True, dry=False):
    notify_repo.set_flag("broadcast_enabled", "1" if on else "0")
    notify_repo.set_flag("dry_run", "1" if dry else "0")

def rows(**where):
    conn = notify_db.get_db()
    q = "SELECT chat_id, kind, ref_id, status, attempts, last_error, next_try_at FROM notification_outbox"
    if where:
        q += " WHERE " + " AND ".join(f"{k}=?" for k in where)
    r = conn.execute(q, tuple(where.values())).fetchall(); conn.close(); return r


def delivery_state(chat_id):
    conn = notify_db.get_db()
    row = conn.execute(
        """SELECT status, send_attempts, recovery_count, last_attempt_at, last_recovered_at
           FROM notification_outbox WHERE chat_id=?""",
        (chat_id,),
    ).fetchone()
    conn.close()
    return row

class FakeBot:
    def __init__(self):
        self.sent = []                 # (chat_id, kind, text)
        self.script = {}               # chat_id -> [exceptions به‌ترتیب]
        self.always = {}               # chat_id -> exception همیشگی
        self.fail_html = False
        self.fail_photo = False
        self.too_long = False
    def _maybe_raise(self, chat_id):
        if self.script.get(chat_id):
            raise self.script[chat_id].pop(0)
        if chat_id in self.always:
            raise self.always[chat_id]
    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None, **kw):
        self._maybe_raise(chat_id)
        if self.fail_html and parse_mode:
            raise BadRequest("Can't parse entities: unsupported start tag")
        if self.too_long:
            raise BadRequest("Message is too long")
        self.sent.append((chat_id, "msg", text)); return True
    async def send_photo(self, chat_id, photo, caption=None, parse_mode=None, reply_markup=None, **kw):
        self._maybe_raise(chat_id)
        if self.fail_photo:
            raise BadRequest("Wrong file identifier/HTTP URL specified")
        self.sent.append((chat_id, "photo", caption)); return True

async def noop_sleep(_): return None

def init_data(uid):
    user = json.dumps({"id": uid, "first_name": "Mehdi", "username": "m"}, separators=(",", ":"))
    f = {"auth_date": str(int(time.time())), "query_id": "A", "user": user}
    chk = "\n".join(f"{k}={f[k]}" for k in sorted(f))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    f["hash"] = hmac.new(secret, chk.encode(), hashlib.sha256).hexdigest()
    return urlencode(f)

SIG = lambda **kw: {"id": 5, "coin": "$PEPE", "channel": "dex", "risk_level": "low", "caller_name": "Mehdi",
                    "caller_id": 77, "entry_price": 0.0000412, "contract_address": "0x" + "ab" * 20, **kw}


async def main():
    # ═══ ۰) مهاجرت ایمن Schema صف اعلان ═══
    print("\n=== ۰) مهاجرت Schema صف اعلان ===")
    legacy_path = os.path.join(TMP, "notify-legacy.db")
    legacy = sqlite3.connect(legacy_path)
    legacy.execute("""CREATE TABLE notification_outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL, ref_id TEXT NOT NULL, chat_id INTEGER NOT NULL,
        payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0, next_try_at REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0, created_ts REAL NOT NULL DEFAULT 0,
        last_error TEXT, sent_at TEXT, UNIQUE(kind,ref_id,chat_id)
    )""")
    legacy.execute(
        "INSERT INTO notification_outbox (kind,ref_id,chat_id,payload,status) "
        "VALUES ('signal','legacy',9901,'{}','pending')"
    )
    legacy.commit()
    legacy.close()
    previous_notify_path = os.environ.get("NOTIFY_DB_FILE")
    try:
        os.environ["NOTIFY_DB_FILE"] = legacy_path
        notify_db.init_db()
        legacy = sqlite3.connect(legacy_path)
        columns = {r[1] for r in legacy.execute("PRAGMA table_info(notification_outbox)")}
        migrated = legacy.execute(
            "SELECT send_attempts,recovery_count,last_attempt_at,last_recovered_at "
            "FROM notification_outbox WHERE chat_id=9901"
        ).fetchone()
        legacy.close()
        check("مهاجرت ستون‌های Delivery بدون حذف داده‌ی قدیمی",
              {"send_attempts","recovery_count","last_attempt_at","last_recovered_at"} <= columns
              and migrated == (0,0,None,None), str(migrated))
        notify_db.init_db()
        check("مهاجرت دوباره idempotent است", True)
    finally:
        if previous_notify_path is None:
            os.environ.pop("NOTIFY_DB_FILE", None)
        else:
            os.environ["NOTIFY_DB_FILE"] = previous_notify_path

    # ═══ ۱) زمان ایران ═══
    print("\n=== ۱) زمان ایران و ساعت سکوت ===")
    d = datetime(2026, 9, 30, 20, 30)
    check("۲۰:۳۰ UTC = ۰۰:۰۰ ایران", utils.to_iran(d).strftime("%H:%M") == "00:00")
    q = lambda h, m: utils.is_quiet_hours(datetime(2026, 9, 30, h, m))
    check("۲۲:۵۹ ایران سکوت نیست", not q(19, 29))
    check("۲۳:۰۰ ایران سکوت است", q(19, 30))
    check("۰۷:۵۹ ایران سکوت است", q(4, 29))
    check("۰۸:۰۰ ایران سکوت نیست", not q(4, 30))
    check("ورودی آگاه از منطقه هم درست", utils.to_iran(datetime(2026, 9, 30, 20, 30, tzinfo=timezone.utc)).hour == 0)

    # ═══ ۲) قالب‌ها با ورودی بدخواهانه ═══
    print("\n=== ۲) قالب‌ها ===")
    vis = lambda p: nr.plain_text(p["text"])
    ok_html = lambda t: "<" not in re.sub(r"</?(b|code|i)>", "", t) and ">" not in re.sub(r"</?(b|code|i)>", "", t)
    evil = SIG(coin="<script>alert(1)</script> & x", caller_name="A\u202eB\x00C", channel="<i>")
    p = nr.render_signal_message(evil, "https://x.y")
    check("تگ HTML کاربر escape می‌شود", "<script" not in p["text"] and "&lt;script" in p["text"])
    check("bidi-override و کنترلی حذف شد", "\u202e" not in p["text"] and "\x00" not in p["text"])
    check("خروجی HTML معتبر (فقط تگ‌های خودمان)", ok_html(p["text"]), p["text"][:80])
    fa = nr.render_signal_message(SIG(caller_name="می‌روم"), "https://x.y")
    check("نیم‌فاصله‌ی فارسی (ZWNJ) حفظ می‌شود", "می‌روم" in fa["text"])
    huge = nr.render_signal_message(SIG(coin="C" * 10000, caller_name="N" * 10000), "https://x.y")
    check("ورودی ۱۰هزارکاراکتری: طول امن", len(vis(huge)) < 400, str(len(vis(huge))))
    empty = nr.render_signal_message({}, "")
    check("دیکشنری خالی بدون کرش", "سیگنال" in empty["text"] and empty["buttons"])
    badaddr = nr.render_signal_message(SIG(contract_address="0x<b>evil</b>"), "https://x.y")
    check("آدرس مشکوک هرگز در پیام نمی‌آید", "evil" not in badaddr["text"])
    flat = [b for r in p["buttons"] for b in r]
    check("دکمه‌ی کپی آدرس", any("copy_text" in b for b in flat))
    check("دکمه‌ی دنبال‌کردن و خاموش", any(b.get("callback_data") == "notif_follow_77" for b in flat)
          and any(b.get("callback_data") == "notif_off_signals" for b in flat))
    check("web_app با https و پارامتر", any(b.get("web_app") == "https://x.y/?open=signal_5" for b in flat))
    nohttps = nr.render_signal_message(SIG(), "http://x.y")
    check("با SITE_URL غیر-https دکمه‌ی WebApp حذف می‌شود",
          not any("web_app" in b for r in nohttps["buttons"] for b in r))
    check("قیمت", nr.fmt_price(0.0000412) == "$0.0000412" and nr.fmt_price(1234.5) == "$1234.50"
          and nr.fmt_price(None) is None and nr.fmt_price("abc") is None and nr.fmt_price(-1) is None
          and nr.fmt_price(float("nan")) is None)
    check("عکس data: حذف، نسبی کامل، https نگه‌داشته می‌شود",
          nr._photo_url("data:image/png;base64,AAA", "https://x.y") is None
          and nr._photo_url("/static/a.jpg", "https://x.y") == "https://x.y/static/a.jpg"
          and nr._photo_url("https://c/d.jpg", "") == "https://c/d.jpg"
          and nr._photo_url("//evil.com/a.jpg", "https://x.y") is None)

    art = nr.render_article_message({"id": 9, "title": "T" * 5000, "body": "<b>x</b> " + "کلمه " * 2000,
                                     "image": "/static/c.jpg"}, "https://x.y")
    check("مقاله با عکس: کپشن ≤۱۰۲۴ (قابل‌مشاهده)", art["photo"] and len(nr.plain_text(art["caption"])) <= 1024,
          str(len(nr.plain_text(art["caption"]))))
    check("خروجی مقاله HTML معتبر", ok_html(art["text"]))
    art2 = nr.render_article_message({"id": 1, "title": "", "body": ""}, "https://x.y")
    check("مقاله‌ی خالی بدون کرش", "بدون عنوان" in art2["text"])
    check("deep link مقاله", any(b.get("web_app") == "https://x.y/?open=article_9" for r in art["buttons"] for b in r))
    mk = outbox.build_markup([[{"text": "ok", "callback_data": "x" * 200}, {"nope": 1}, {"text": "c", "copy_text": "abc"}]])
    check("build_markup: دکمه‌ی خراب رد، بقیه می‌مانند، callback_data بریده", mk and len(mk.inline_keyboard[0]) == 2
          and len(mk.inline_keyboard[0][0].callback_data) == 64)

    # ═══ ۳) ترجیحات و مخاطب ═══
    print("\n=== ۳) ترجیحات و انتخاب مخاطب ===")
    reset()
    for uid in range(100, 108):
        users_repo.register_user(uid, f"u{uid}", f"User {uid}")
    p0 = notify_repo.get_prefs(100)
    check("پیش‌فرض: سیگنال خاموش (opt-in)، مقاله روشن", p0["signals"] == 0 and p0["articles"] == 1)
    users_repo.set_blocked(107, True)           # بن ادمین
    notify_repo.mark_bot_blocked(106, True)     # بات را بلاک کرده
    notify_repo.set_articles(105, False)        # خودش خاموش کرده
    aud = notify_repo.audience_article_all()
    check("«همه» = همه جز بن‌شده/بلاک‌کرده/خاموش‌کرده", set(range(100, 105)) <= set(aud)
          and not ({105, 106, 107} & set(aud)), str(sorted(set(aud) & set(range(100, 108)))))
    notify_repo.set_signals(100, True); notify_repo.set_signals(101, True)
    notify_repo.set_signals(107, True)          # opt-in ولی بن ادمین
    sub = notify_repo.audience_signal_subscribers(caller_id=900)
    check("مشترک سیگنال فقط opt-in و غیر-بن", set(sub) == {100, 101}, str(sub))
    notify_repo.set_mode(101, "followed")
    check("حالت followed بدون دنبال‌کردن حذف می‌شود", set(notify_repo.audience_signal_subscribers(900)) == {100})
    notify_repo.follow(101, 900)
    check("با دنبال‌کردن برمی‌گردد", set(notify_repo.audience_signal_subscribers(900)) == {100, 101})
    check("دنبال‌کردن خود رد می‌شود", notify_repo.follow(5, 5) is False)
    try:
        notify_repo.set_mode(100, "bogus"); bad = False
    except ValueError:
        bad = True
    check("mode نامعتبر رد می‌شود", bad)

    # ═══ ۴) صف: افزودن ═══
    print("\n=== ۴) صف — افزودن، یکتایی، dry-run، سقف ===")
    reset()
    pay = nr.render_signal_message(SIG(), "https://x.y")
    r0 = outbox.enqueue("signal", 1, [1, 2, 3], pay)
    check("کلید ایمنی خاموش ⇒ هیچ چیز اضافه نمی‌شود (پیش‌فرض fail-safe)", r0["disabled"] and not rows())
    enable()
    r1 = outbox.enqueue("signal", 1, [1, 2, 2, 3], pay)
    check("تکراری‌های ورودی یکی می‌شوند", r1["queued"] == 3, str(r1))
    r2 = outbox.enqueue("signal", 1, [1, 2, 3, 4], pay)
    check("اعلان مجدد همان مرجع: فقط گیرنده‌ی تازه", r2["queued"] == 1 and r2["duplicates"] == 3, str(r2))
    reset(); enable(dry=True)
    outbox.enqueue("signal", 2, [11, 12, 13], pay)
    rr = rows()
    check("dry-run: فقط ادمین‌ها", {r[0] for r in rr} == {ADMIN_ID, ADMIN2}, str(rr))
    conn = notify_db.get_db(); body = conn.execute("SELECT payload FROM notification_outbox").fetchone()[0]; conn.close()
    check("dry-run: برچسب آزمایشی", "آزمایشی" in json.loads(body)["text"])
    reset(); enable()
    conn = notify_db.get_db(); conn.execute("INSERT INTO notify_prefs (user_id, daily_cap) VALUES (50, 2)"); conn.commit(); conn.close()
    outbox.enqueue("signal", "a", [50], pay, respect_cap=True)
    outbox.enqueue("signal", "b", [50], pay, respect_cap=True)
    r3 = outbox.enqueue("signal", "c", [50], pay, respect_cap=True)
    check("سقف روزانه‌ی هر کاربر", r3["capped"] == 1 and r3["queued"] == 0, str(r3))

    # ═══ ۵) کارگر: مسیر عادی، نرخ، بار ═══
    print("\n=== ۵) کارگر — نرخ و بار ۵٬۰۰۰ گیرنده ===")
    reset(); enable()
    bot = FakeBot()
    N = 5000
    outbox.enqueue("article", "load", list(range(1000, 1000 + N)), nr.render_article_message(
        {"id": 1, "title": "t", "body": "b"}, "https://x.y"))
    ticks, per_tick, t0 = 0, [], time.time()
    now = 1_000_000.0
    while True:
        st = await outbox.process_batch(bot, now=now, sleep=noop_sleep, quiet=False)
        if st["picked"] == 0:
            break
        per_tick.append(st["picked"]); ticks += 1; now += 1
    elapsed = time.time() - t0
    check("همه‌ی ۵٬۰۰۰ ارسال شد", len(bot.sent) == N, str(len(bot.sent)))
    check("هیچ تیکی بیش از ۱۵ نفرستاد (نرخ کنترل‌شده)", max(per_tick) <= outbox.BATCH_SIZE, str(max(per_tick)))
    check("تعداد تیک = ceil(N/15)", ticks == -(-N // outbox.BATCH_SIZE), str(ticks))
    check("هر گیرنده دقیقاً یک پیام", len({c for c, _, _ in bot.sent}) == N)
    check("زمان پردازش محلی معقول", elapsed < 90, f"{elapsed:.1f}s")
    print(f"        (۵۰۰۰ ارسال در {ticks} تیک؛ با ۱ تیک/ثانیه ≈ {ticks/60:.1f} دقیقه)")

    reset(); enable(); bot = FakeBot()
    outbox.enqueue("article", "resp", list(range(2000, 2600)), pay)
    done_at = {}
    async def user_cmd():                    # یک «دستور کاربر» هم‌زمان با ارسال
        for _ in range(5):
            await asyncio.sleep(0)
        done_at["sent"] = len(bot.sent)
    async def spy_sleep(_):                  # هر ارسال یک نقطه‌ی تعویض به event loop می‌دهد
        await asyncio.sleep(0)
    async def drain():
        n = 1.0
        while (await outbox.process_batch(bot, now=n, sleep=spy_sleep, quiet=False))["picked"]:
            n += 1
    await asyncio.gather(drain(), user_cmd())
    check("بات در طول ارسال پاسخ‌گو می‌ماند (دستور کاربر پیش از پایان ارسال تمام شد)",
          done_at["sent"] < 600, str(done_at))

    # ═══ ۶) تزریق خطا ═══
    print("\n=== ۶) تزریق خطا ===")
    reset(); enable(); bot = FakeBot()
    for ref in ("a", "b", "c"):
        outbox.enqueue("signal", ref, [20], pay)
    outbox.enqueue("signal", "a", [21], pay)
    bot.script[20] = [Forbidden("Forbidden: bot was blocked by the user")]
    st = await outbox.process_batch(bot, now=100.0, sleep=noop_sleep, quiet=False)
    check("Forbidden: کاربر علامت بلاک خورد", notify_repo.get_prefs(20)["bot_blocked"] == 1)
    check("Forbidden: همه‌ی آیتم‌های در انتظارش لغو شد", all(r[3] == "dead" for r in rows(chat_id=20)))
    check("Forbidden: بقیه‌ی کاربران بی‌تأثیر", any(c == 21 for c, _, _ in bot.sent))
    audience = notify_repo.audience_signal_subscribers()
    notify_repo.set_signals(20, True)
    check("کاربر بلاک‌کرده دیگر مخاطب نیست", 20 not in notify_repo.audience_signal_subscribers())

    reset(); enable(); bot = FakeBot()
    for c in (30, 31, 32):
        outbox.enqueue("signal", "r", [c], pay)
    bot.script[31] = [RetryAfter(3)]
    s1 = await outbox.process_batch(bot, now=1000.0, sleep=noop_sleep, quiet=False)
    check("RetryAfter: ارسال متوقف، نفر قبل رفته", [c for c, _, _ in bot.sent] == [30], str([c for c, _, _ in bot.sent]))
    check("RetryAfter: بقیه‌ی برداشته‌شده‌ها به صف برگشتند (گم نشدند)",
          {r[0]: r[3] for r in rows()} == {30: "sent", 31: "pending", 32: "pending"}, str(rows()))
    s2 = await outbox.process_batch(bot, now=1001.0, sleep=noop_sleep, quiet=False)
    check("RetryAfter: در دوره‌ی مکث ارسال نمی‌شود", s2["skipped"] == "paused" and len(bot.sent) == 1)
    await outbox.process_batch(bot, now=1010.0, sleep=noop_sleep, quiet=False)
    check("RetryAfter: بعد از مکث، همه ارسال می‌شوند، هرکدام یک‌بار",
          sorted(c for c, _, _ in bot.sent) == [30, 31, 32], str(bot.sent))

    reset(); enable(); bot = FakeBot(); bot.fail_html = True
    outbox.enqueue("signal", "h", [40], pay)
    await outbox.process_batch(bot, now=1.0, sleep=noop_sleep, quiet=False)
    check("HTML خراب ⇒ نسخه‌ی متن ساده ارسال شد (یک‌بار)",
          len(bot.sent) == 1 and "<b>" not in bot.sent[0][2] and rows()[0][3] == "sent", str(bot.sent))

    reset(); enable(); bot = FakeBot(); bot.fail_photo = True
    outbox.enqueue("article", "p", [41], nr.render_article_message(
        {"id": 2, "title": "t", "body": "b", "image": "/static/x.jpg"}, "https://x.y"))
    await outbox.process_batch(bot, now=1.0, sleep=noop_sleep, quiet=False)
    check("عکس نامعتبر ⇒ ارسال فقط متن", bot.sent and bot.sent[0][1] == "msg" and rows()[0][3] == "sent")

    reset(); enable(); bot = FakeBot(); bot.too_long = True
    outbox.enqueue("signal", "tl", [42], pay)
    await outbox.process_batch(bot, now=1.0, sleep=noop_sleep, quiet=False)
    r = rows()[0]
    check("BadRequest عمومی: صف مرده با علت، بدون تکرار", r[3] == "dead" and "too long" in (r[5] or "").lower() and r[4] == 0)

    reset(); enable(); bot = FakeBot()
    bot.always[43] = BadRequest("Chat not found")
    outbox.enqueue("signal", "cn", [43], pay)
    await outbox.process_batch(bot, now=1.0, sleep=noop_sleep, quiet=False)
    check("«chat not found» ⇒ مثل بلاک", notify_repo.get_prefs(43)["bot_blocked"] == 1 and rows()[0][3] == "dead")

    reset(); enable(); bot = FakeBot(); bot.always[44] = NetworkError("boom")
    outbox.enqueue("signal", "net", [44], pay)
    t = 5000.0
    await outbox.process_batch(bot, now=t, sleep=noop_sleep, quiet=False)
    r = rows()[0]
    check("NetworkError: تلاش مجدد با backoff", r[3] == "pending" and r[4] == 1 and r[6] > t, str(r))
    s_early = await outbox.process_batch(bot, now=t + 1, sleep=noop_sleep, quiet=False)
    check("قبل از زمان تلاش بعدی، دوباره نمی‌فرستد", s_early["picked"] == 0)
    for _ in range(6):
        t += 400
        await outbox.process_batch(bot, now=t, sleep=noop_sleep, quiet=False)
    r = rows()[0]
    check("بعد از ۵ شکست: dead و دیگر تلاش نمی‌شود", r[3] == "dead" and r[4] == 5, str(r))

    reset(); enable(); bot = FakeBot(); bot.always[45] = RuntimeError("unexpected")
    outbox.enqueue("signal", "rt", [45], pay)
    try:
        st = await outbox.process_batch(bot, now=1.0, sleep=noop_sleep, quiet=False); crashed = False
    except Exception:
        crashed = True
    check("خطای ناشناخته کارگر را نمی‌کُشد", not crashed and rows()[0][3] == "pending")

    reset(); enable(); bot = FakeBot()
    conn = notify_db.get_db()
    conn.execute("INSERT INTO notification_outbox (kind,ref_id,chat_id,payload,status,created_ts) "
                 "VALUES ('signal','bad',46,'{not json','pending',1)"); conn.commit(); conn.close()
    await outbox.process_batch(bot, now=1.0, sleep=noop_sleep, quiet=False)
    check("payload خراب ⇒ dead، بدون کرش", rows()[0][3] == "dead")

    # ═══ ۷) قطع و ادامه ═══
    print("\n=== ۷) قطع و ادامه (کرش وسط ارسال) ===")
    reset(); enable(); bot = FakeBot()
    outbox.enqueue("signal", "cr", [60, 61, 62], pay)
    conn = notify_db.get_db()     # شبیه‌سازی: کارگر ۶۰ را برداشت و مُرد؛ ۶۱ تازه برداشته شده؛ ۶۲ در صف
    conn.execute("UPDATE notification_outbox SET status='sending', updated_at=? WHERE chat_id=60", (100.0,))
    conn.execute("UPDATE notification_outbox SET status='sending', updated_at=? WHERE chat_id=61", (9990.0,))
    conn.commit(); conn.close()
    await outbox.process_batch(bot, now=10_000.0, sleep=noop_sleep, quiet=False)
    got = sorted(c for c, _, _ in bot.sent)
    check("آیتم قدیمیِ گیرکرده بازیابی و ارسال شد", 60 in got)
    check("آیتمِ تازه‌برداشته‌شده دزدیده نشد (جلوگیری از ارسال دوباره)", 61 not in got)
    check("آیتم عادی ارسال شد", 62 in got)
    await outbox.process_batch(bot, now=10_500.0, sleep=noop_sleep, quiet=False)
    got2 = sorted(c for c, _, _ in bot.sent)
    check("بعد از مهلت، ۶۱ هم یک‌بار، و بقیه تکرار نشدند", got2 == [60, 61, 62], str(got2))
    outbox.enqueue("signal", "cr", [60, 61, 62], pay)
    await outbox.process_batch(bot, now=11_000.0, sleep=noop_sleep, quiet=False)
    check("اعلان مجدد پس از ارسال: صفر پیام تکراری", len(bot.sent) == 3)

    # ═══ ۷.۱) نتیجه‌ی مبهم ارسال خارجی ═══
    print("\n=== ۷.۱) نتیجه‌ی مبهم ارسال خارجی ===")
    class AcceptedThenInterruptedBot(FakeBot):
        def __init__(self):
            super().__init__()
            self.interrupt_next = True
        async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None, **kw):
            self.sent.append((chat_id, "msg", text))  # شبیه‌سازی پذیرش پیام توسط Telegram
            if self.interrupt_next:
                self.interrupt_next = False
                raise KeyboardInterrupt("simulated process death after remote acceptance")
            return True

    reset(); enable(); uncertain_bot = AcceptedThenInterruptedBot()
    outbox.enqueue("signal", "ambiguous-ack", [73], pay)
    interrupted = False
    try:
        await outbox.process_batch(uncertain_bot, now=20_000.0, sleep=noop_sleep, quiet=False)
    except KeyboardInterrupt:
        interrupted = True
    state_before = delivery_state(73)
    check("قطع پس از پذیرش Telegram، وضعیت sending و تلاش ثبت‌شده باقی می‌ماند",
          interrupted and state_before[0] == "sending" and state_before[1] == 1
          and state_before[2] == 0, str(state_before))
    recovered_stats = await outbox.process_batch(
        uncertain_bot, now=20_000.0 + outbox.STUCK_AFTER_SEC + 1,
        sleep=noop_sleep, quiet=False
    )
    state_after = delivery_state(73)
    audit_stats = outbox.stats(now=20_000.0 + outbox.STUCK_AFTER_SEC + 1)
    check("بازیابی نتیجه‌ی مبهم را ثبت می‌کند و امکان تکرار را آشکار می‌سازد",
          recovered_stats["recovered_uncertain"] == 1 and len(uncertain_bot.sent) == 2
          and state_after[0] == "sent" and state_after[1] == 2 and state_after[2] == 1
          and audit_stats["recovered_total"] == 1 and audit_stats["recovered_24h"] == 1,
          str((recovered_stats, state_after, audit_stats)))

    # ═══ ۷.۲) سقف بازیابی پس از توقف‌های مبهم ═══
    print("\n=== ۷.۲) سقف بازیابی پس از توقف‌های مبهم ===")
    class AlwaysInterruptedAfterAcceptBot(FakeBot):
        async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None, **kw):
            self.sent.append((chat_id, "msg", text))
            raise KeyboardInterrupt("simulated process death after remote acceptance")
    reset(); enable(); crash_bot = AlwaysInterruptedAfterAcceptBot()
    outbox.enqueue("signal", "ambiguous-exhausted", [74], pay)
    crash_time = 30_000.0
    for attempt in range(outbox.MAX_ATTEMPTS):
        try:
            await outbox.process_batch(crash_bot, now=crash_time, sleep=noop_sleep, quiet=False)
        except KeyboardInterrupt:
            pass
        crash_time += outbox.STUCK_AFTER_SEC + 1
    exhausted_stats = await outbox.process_batch(
        crash_bot, now=crash_time, sleep=noop_sleep, quiet=False
    )
    exhausted_state = delivery_state(74)
    check("توقف‌های مبهم نامحدود نمی‌شوند؛ پس از سقف تلاش dead می‌شوند",
          exhausted_state[0] == "dead" and exhausted_state[1] == outbox.MAX_ATTEMPTS
          and exhausted_state[2] == outbox.MAX_ATTEMPTS
          and len(crash_bot.sent) == outbox.MAX_ATTEMPTS and exhausted_stats["dead"] == 1,
          str((exhausted_state, len(crash_bot.sent), exhausted_stats)))

    # ═══ ۸) ساعت سکوت و کلید ایمنی ═══
    print("\n=== ۸) ساعت سکوت و کلید ایمنی ===")
    reset(); enable(); bot = FakeBot()
    outbox.enqueue("signal", "q", [70], pay)
    outbox.enqueue("article", "q", [70], pay)
    await outbox.process_batch(bot, now=1.0, sleep=noop_sleep, quiet=True)
    check("در سکوت: سیگنال می‌رود، مقاله نمی‌رود",
          {r[1]: r[3] for r in rows()} == {"signal": "sent", "article": "pending"}, str(rows()))
    await outbox.process_batch(bot, now=2.0, sleep=noop_sleep, quiet=False)
    check("بعد از سکوت: مقاله می‌رود", all(r[3] == "sent" for r in rows()))
    reset(); enable(); bot = FakeBot()
    outbox.enqueue("article", "k", [71, 72], pay)
    enable(False)
    s = await outbox.process_batch(bot, now=1.0, sleep=noop_sleep, quiet=False)
    check("کلید خاموش: هیچ ارسالی، صف دست‌نخورده", s["skipped"] == "disabled" and not bot.sent
          and all(r[3] == "pending" for r in rows()))

    # ═══ ۹) قفل دیتابیس ═══
    print("\n=== ۹) نوشتن هم‌زمان (قفل دیتابیس) ===")
    reset(); enable(); bot = FakeBot(); errors = []
    def writer(base):
        try:
            for i in range(120):
                users_repo.register_user(base + i, f"w{base+i}", "W")
                outbox.enqueue("signal", f"w{base}-{i}", [base + i], pay)
        except Exception as e:     # noqa: BLE001
            errors.append(repr(e))
    ths = [threading.Thread(target=writer, args=(10_000 * (k + 1),)) for k in range(4)]
    [t.start() for t in ths]
    n = 0.0
    while any(t.is_alive() for t in ths) or any(r[3] == "pending" for r in rows()):
        n += 1
        await outbox.process_batch(bot, now=n, sleep=noop_sleep, quiet=False)
        await asyncio.sleep(0)
    [t.join() for t in ths]
    check("بدون خطای «database is locked» در نویسنده‌ها", not errors, str(errors[:2]))
    check("هر ۴۸۰ ردیف دقیقاً یک‌بار ارسال شد", len(bot.sent) == 480 and len({c for c, _, _ in bot.sent}) == 480,
          str(len(bot.sent)))

    # ═══ ۱۰) آمار و هشدار خودکار ═══
    print("\n=== ۱۰) آمار و هشدار ===")
    reset(); enable(); bot = FakeBot()
    conn = notify_db.get_db()
    for i in range(12):
        conn.execute("INSERT INTO notification_outbox (kind,ref_id,chat_id,payload,status,updated_at,last_error,created_ts) "
                     "VALUES ('signal',?,?, '{}','dead',9990,'BadRequest: x',1)", (f"d{i}", 800 + i))
    for i in range(5):
        conn.execute("INSERT INTO notification_outbox (kind,ref_id,chat_id,payload,status,updated_at,created_ts) "
                     "VALUES ('signal',?,?, '{}','sent',9990,1)", (f"s{i}", 900 + i))
    conn.commit(); conn.close()
    conn = notify_db.get_db()
    conn.execute(
        "INSERT INTO notification_outbox (kind,ref_id,chat_id,payload,status,updated_at,created_ts,attempts) "
        "VALUES ('signal','active-pending',950,'{}','pending',9990,9500,2)"
    )
    conn.execute(
        "INSERT INTO notification_outbox (kind,ref_id,chat_id,payload,status,updated_at,created_ts,attempts) "
        "VALUES ('signal','active-sending',951,'{}','sending',9990,9800,1)"
    )
    conn.commit(); conn.close()
    st = outbox.stats(now=10_000.0)
    check("stats درست", st["dead"] == 12 and st["sent"] == 5 and st["enabled"])
    check("سن قدیمی‌ترین کار فعال و Retryها محاسبه می‌شوند",
          st["oldest_active_age_sec"] == 500 and st["retrying"] == 2,
          str((st["oldest_active_age_sec"], st["retrying"])))
    a1 = await outbox._maybe_alert_admins(bot, now=10_000.0)
    check("نرخ خطای بالا ⇒ هشدار به هر دو ادمین", a1 and {c for c, _, _ in bot.sent} == {ADMIN_ID, ADMIN2})
    a2 = await outbox._maybe_alert_admins(bot, now=10_100.0)
    check("هشدار حداکثر ساعتی یک‌بار", a2 is False)

    # ═══ ۱۱) هندلر اعلان‌ها (منطق) ═══
    print("\n=== ۱۱) دکمه‌ی اعلان‌ها ===")
    reset()
    users_repo.register_user(300, "caller", "Caller"); users_repo.register_user(301, "fan", "Fan")
    txt, kb = nh.build_panel(notify_repo.get_prefs(301), 0)
    check("پنل: پیش‌فرض سیگنال خاموش", "❌ خاموش" in txt.split("مقاله")[0])
    toast, redraw = nh.apply_action(301, "notif_toggle_signals")
    check("دکمه‌ی روشن‌کن کار می‌کند", notify_repo.get_prefs(301)["signals"] == 1 and redraw)
    nh.apply_action(301, "notif_toggle_signals")
    check("و خاموش‌کن", notify_repo.get_prefs(301)["signals"] == 0)
    nh.apply_action(301, "notif_follow_300")
    check("دنبال‌کردن، اعلان سیگنال را هم روشن می‌کند", notify_repo.is_following(301, 300)
          and notify_repo.get_prefs(301)["signals"] == 1)
    check("دنبال‌کردن خود رد", "خودتان" in nh.apply_action(301, "notif_follow_301")[0])
    check("کالر ناموجود", "پیدا نشد" in nh.apply_action(301, "notif_follow_99999999")[0])
    check("شناسه‌ی خراب", nh.apply_action(301, "notif_follow_abc")[0] == "درخواست نامعتبر")
    nh.apply_action(301, "notif_unfollow_300")
    check("لغو دنبال‌کردن", not notify_repo.is_following(301, 300))
    nh.apply_action(301, "notif_mode")
    check("تغییر حالت", notify_repo.get_prefs(301)["mode"] == "followed")
    nh.apply_action(301, "notif_off_articles"); nh.apply_action(301, "notif_off_signals")
    p = notify_repo.get_prefs(301)
    check("دکمه‌ی «خاموش» داخل پیام‌ها", p["articles"] == 0 and p["signals"] == 0)
    check("اکشن ناشناخته بی‌اثر و بدون کرش", nh.apply_action(301, "notif_wat") == (None, False))
    notify_repo.mark_bot_blocked(301, True)
    nh.apply_action(301, "noop")
    check("تعامل کاربر، پرچم بلاک را پاک می‌کند", notify_repo.get_prefs(301)["bot_blocked"] == 0)

    # ═══ ۱۲) مقاله‌ها ═══
    print("\n=== ۱۲) ذخیره‌ی مقاله‌ها ===")
    app = web.Application(client_max_size=10 * 1024 * 1024)
    site_routes.register(app)
    srv = TestServer(app); await srv.start_server(); cli = TestClient(srv); await cli.start_server()
    tok = (await (await cli.post("/site/auth", json={"init_data": init_data(ADMIN_ID)})).json())["token"]
    H = {"Authorization": f"Bearer {tok}"}

    conn = site_db.get_db(); conn.execute("DELETE FROM content_items"); conn.commit(); conn.close()
    kv.kv_delete("content_migrated:articles")
    kv.kv_set("articles", json.dumps([
        {"id": 300, "title": "سه", "body": "b3", "created_at": "2026-01-03 10:00"},
        {"id": 200, "title": "دو", "body": "b2", "created_at": "2026-01-02 10:00"},
        {"id": 200, "title": "دو-تکراری", "body": "bx", "created_at": "2026-01-02 10:00"},   # باگ ثانیه‌ای
        {"id": 100, "title": "یک", "body": "b1", "image": "/static/a.jpg", "created_at": "2026-01-01 10:00"},
        "garbage", {"title": "", "body": ""},
    ], ensure_ascii=False))
    mig = content.migrate_legacy_kv()
    items = content.list_items("articles")
    check("مهاجرت: ۴ مقاله‌ی معتبر (آشغال رد شد)", mig.get("articles") == 4 and len(items) == 4, str(mig))
    check("شناسه‌ی تکراری قدیمی، شناسه‌ی تازه گرفت (هیچ مقاله‌ای گم نشد)",
          len({i["id"] for i in items}) == 4)
    check("برچسب زمان قدیمی حفظ شد", any(i["created_at"] == "2026-01-03 10:00" for i in items))
    check("مقدار kv قدیمی دست‌نخورده (برگشت‌پذیر)", kv.kv_get("articles") is not None)
    again = content.migrate_legacy_kv()
    check("مهاجرت دوباره: چیزی تکثیر نمی‌شود", not again and len(content.list_items("articles")) == 4)
    for i in content.list_items("articles"):
        content.delete_item("articles", i["id"])
    content.migrate_legacy_kv()
    check("پاک‌کردن همه + مهاجرت: مقاله‌های حذف‌شده زنده نمی‌شوند", content.list_items("articles") == [])
    kv.kv_delete("content_migrated:strategies"); kv.kv_set("strategies", "{not json")
    try:
        content.migrate_legacy_kv(); crashed = False
    except Exception:
        crashed = True
    check("JSON خراب قدیمی: کرش نمی‌کند، لیست خالی", not crashed and content.list_items("strategies") == [])
    r = await cli.get("/site/content/strategies")
    check("GET روی کلید با داده‌ی خراب = ۲۰۰ (قبلاً ۵۰۰)", r.status == 200 and await r.json() == [])

    results = await asyncio.gather(*[
        cli.post("/site/content/articles", json={"title": f"مقاله {i}", "body": "متن"}, headers=H) for i in range(25)])
    check("۲۵ انتشار هم‌زمان: همه ۲۰۰", all(x.status == 200 for x in results))
    listing = await (await cli.get("/site/content/articles")).json()
    check("هر ۲۵ مقاله ذخیره شد (باگ lost-update قدیمی)", len(listing) == 25, str(len(listing)))
    check("شناسه‌ها یکتا", len({i["id"] for i in listing}) == 25)
    check("قالب created_at برای فرانت‌اند حفظ شد", all(re.match(r"^\d{4}-\d\d-\d\d \d\d:\d\d$", i["created_at"]) for i in listing))
    check("فیلدهای قدیمی پاسخ موجود", all({"id", "title", "body", "desc", "image", "created_at"} <= set(i) for i in listing))
    victim = listing[3]["id"]
    d = await cli.delete(f"/site/content/articles/{victim}", headers=H)
    after = await (await cli.get("/site/content/articles")).json()
    check("حذف فقط همان یک مقاله", d.status == 200 and len(after) == 24 and victim not in {i["id"] for i in after})
    d2 = await cli.delete(f"/site/content/articles/{victim}", headers=H)
    check("حذف دوباره = ۴۰۴", d2.status == 404)
    odd = await cli.post("/site/content/articles", json={"title": "t", "body": "b", "image": {"x": 1}}, headers=H)
    check("image با نوع غیرمنتظره: ۵۰۰ نمی‌شود", odd.status == 200, str(odd.status))
    anon = await cli.post("/site/content/articles", json={"title": "t", "body": "b"})
    check("انتشار بدون ادمین = ۴۰۳", anon.status == 403)
    first = content.mark_announced(listing[0]["id"]); second = content.mark_announced(listing[0]["id"])
    check("mark_announced اتمیک: فقط یک‌بار True", first is True and second is False)
    await cli.close(); await srv.close()

    failed = [n for n, ok in R if not ok]
    print("\n" + "=" * 60)
    print(f"مجموع: {len(R)}  |  موفق: {len(R)-len(failed)}  |  ناموفق: {len(failed)}")
    for f in failed:
        print("   ✗", f)
    print("=" * 60)
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if failed else 0


sys.exit(asyncio.run(main()))
