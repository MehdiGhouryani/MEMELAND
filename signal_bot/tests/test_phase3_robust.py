"""
بازبینی سوم — باگ‌های پایداری: اتصال دیتابیس که روی خطا قفل نگه می‌داشت (۲۵ ثانیه یخ‌زدن حلقه‌ی رویداد)،
و ورودی بی‌معنی owner_telegram_id.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase3_robust.py
"""
import os, sys, json, hmac, hashlib, time, asyncio, tempfile, sqlite3
from urllib.parse import urlencode

TMP = tempfile.mkdtemp(prefix="p3_")
TOKEN = "123456:TEST-TOKEN-FOR-LOCAL-VERIFICATION"
os.environ.update(BOT_TOKEN=TOKEN, ADMIN_IDS="777", SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"))
sys.path.insert(0, ".")
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
from signal_bot.db import connection as bot_db, users_repo
from signal_bot.site import db as site_db, routes as site_routes
bot_db.init_db(); site_db.init_db()
PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"  PASS  {name}")
    else:
        FAIL += 1; print(f"  FAIL  {name}   [{detail}]")


def init_data(uid, first):
    user = json.dumps({"id": uid, "first_name": first}, separators=(",", ":"))
    f = {"auth_date": str(int(time.time())), "query_id": "AAA", "user": user}
    chk = "\n".join(f"{k}={f[k]}" for k in sorted(f))
    sec = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    f["hash"] = hmac.new(sec, chk.encode(), hashlib.sha256).hexdigest()
    return urlencode(f)


def _eligible(fn):
    """همان شکل خطرناک: conn = get_db() ... conn.close() ساده، بدون try/finally."""
    import ast
    if isinstance(fn, ast.AsyncFunctionDef):
        return False
    body = fn.body
    start = 1 if (isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant)) else 0
    stmts = body[start:]
    if not stmts:
        return False
    f = stmts[0]
    if not (isinstance(f, ast.Assign) and len(f.targets) == 1 and isinstance(f.targets[0], ast.Name) and f.targets[0].id == "conn"
            and isinstance(f.value, ast.Call) and getattr(f.value.func, "id", "") == "get_db"):
        return False
    if any(isinstance(x, (ast.Try, ast.With, ast.Yield, ast.YieldFrom)) for x in ast.walk(fn)):
        return False
    closes = [x for x in ast.walk(fn) if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr == "close"
              and isinstance(x.func.value, ast.Name) and x.func.value.id == "conn"]
    return len(closes) == 1


def unit_checks():
    import ast, glob
    from signal_bot.config import settings
    print("=== خطا در تابع مخزن قفل باقی نمی‌گذارد (قبلاً ۲۵ ثانیه یخ‌زدن حلقه‌ی رویداد)")

    def second_writer_free(path):
        c = sqlite3.connect(path, timeout=0.3)
        try:
            c.execute("BEGIN IMMEDIATE"); c.execute("ROLLBACK"); return True
        except sqlite3.OperationalError:
            return False
        finally:
            c.close()
    check("پایه: بدون خطا، نویسنده‌ی دوم آزاد است", second_writer_free(settings.DB_FILE))
    try:
        users_repo.register_user("x", "u", "U")                 # datatype mismatch روی ستون INTEGER PRIMARY KEY
        raised = False
    except Exception:
        raised = True
    check("register_user با شناسه‌ی متنی خطا می‌دهد (ورودی بی‌معنی)", raised)
    t = time.time(); free = second_writer_free(settings.DB_FILE); dt = time.time() - t
    check(f"بلافاصله بعد از خطا، نویسنده‌ی دوم قفل نیست ({dt:.2f}s، بدون gc.collect)", free, f"dt={dt:.2f}")
    users_repo.register_user(990001, "ok", "Ok")
    check("ثبت معتبر بعد از آن بدون تأخیر کار می‌کند", True)

    print("=== ساختار: هیچ تابع مخزن ساده‌ی بدون try/finally باقی نمانده")
    left = []
    files = sorted(glob.glob("signal_bot/db/*_repo.py")) + ["signal_bot/site/signals.py", "signal_bot/site/ratings.py", "signal_bot/site/kv.py"]
    for p in files:
        for n in ast.walk(ast.parse(open(p, encoding="utf-8").read())):
            if isinstance(n, ast.FunctionDef) and _eligible(n):
                left.append(f"{os.path.basename(p)}:{n.name}")
    check(f"توابع بدون محافظ: {len(left)}", not left, ", ".join(left[:6]))


async def http_checks():
    app = web.Application(client_max_size=10 * 1024 * 1024); site_routes.register(app)
    srv = TestServer(app); await srv.start_server(); cli = TestClient(srv); await cli.start_server()
    try:
        r = await cli.post("/site/auth", json={"init_data": init_data(777, "Admin")})
        A = {"Authorization": f"Bearer {(await r.json())['token']}"}
        print("=== owner_telegram_id بی‌معنی ⇒ ۴۰۰ سریع (قبلاً ۲۰۰ بعد از ۲۵ ثانیه و واگرایی دیتابیس)")
        for label, val in [("متن", "x"), ("منفی", -5), ("صفر", 0), ("اعشاری", 1.5), ("بولی", True), ("غول‌آسا", 10 ** 30)]:
            t = time.time(); r = await cli.post("/site/signals", json={"coin": "$R", "channel": "dex", "owner_telegram_id": val}, headers=A)
            dt = time.time() - t
            check(f"owner={label} ⇒ ۴۰۰ در {dt:.2f}ث", r.status == 400 and dt < 2.0, f"{r.status} {dt:.1f}s")
        t = time.time(); r = await cli.post("/site/signals", json={"coin": "$ROK", "channel": "dex", "owner_telegram_id": 4242}, headers=A)
        check("owner عدد معتبر (ادمین) ⇒ ۲۰۰ و سینک بات", r.status == 200 and (await r.json()).get("bot_synced") is True, f"{r.status}")

        print("=== حلقه‌ی رویداد در همگام‌سازی بلاک نمی‌شود")
        from signal_bot.services import site_sync
        real = site_sync.push_signal_from_site
        def slow_sync(**kw):
            time.sleep(0.4); return True
        site_sync.push_signal_from_site = slow_sync
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01); ticks += 1
        tk = asyncio.create_task(ticker())
        try:
            r = await cli.post("/site/signals", json={"coin": "$LOOP", "channel": "dex"}, headers=A)
        finally:
            site_sync.push_signal_from_site = real; tk.cancel()
        check(f"ایجاد سیگنال با همگام‌سازی کند: {ticks} تیک در ۰٫۴ث (حلقه آزاد)", r.status == 200 and ticks >= 20, f"{r.status} ticks={ticks}")
    finally:
        await cli.close(); await srv.close()


if __name__ == "__main__":
    unit_checks()
    asyncio.run(http_checks())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
