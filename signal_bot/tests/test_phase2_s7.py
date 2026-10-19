"""
Phase 2 · S7 — تأیید امضای IPN: سازگاری با JSON.stringify و رفتار خطاها.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase2_s7.py
"""
import os, sys, json, hmac, hashlib, asyncio, subprocess, random, sqlite3, tempfile
SECRET = "test-ipn-secret-0123456789"
TMP = tempfile.mkdtemp(prefix="p2s7_")
os.environ.update(BOT_TOKEN="123456:TEST", ADMIN_IDS="777", NOWPAYMENTS_IPN_SECRET=SECRET,
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"))
sys.path.insert(0, ".")
from aiohttp.test_utils import TestServer, TestClient
from signal_bot.config import settings
from signal_bot.services import ipn_signature as S
from signal_bot.web import ipn_server
from signal_bot.db import connection as bot_db
from signal_bot.site import db as site_db
bot_db.init_db(); site_db.init_db()
PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"  PASS  {name}")
    else:
        FAIL += 1; print(f"  FAIL  {name}   [{detail}]")


def sign_js(payload):
    return hmac.new(SECRET.encode(), S._canon(payload, False).encode(), hashlib.sha512).hexdigest()


def sign_legacy(payload):
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(SECRET.encode(), body, hashlib.sha512).hexdigest()


SAMPLE = {"payment_id": 5077, "payment_status": "finished", "order_id": "pool_42",
          "price_amount": 10.0, "price_currency": "usd", "pay_amount": 0.00001234,
          "actual_amount": 1e-7, "fee": {"currency": "trx", "depositFee": 0.5, "serviceFee": 1.0},
          "order_description": "اشتراک ماهانه — پرداخت تستی"}


def cross_check_with_node():
    """مقایسه‌ی بایت‌به‌بایت با JSON.stringify واقعی (اگر node باشد)."""
    if subprocess.run(["node", "-v"], capture_output=True).returncode != 0:
        return None
    rnd = random.Random(7)
    vals = [1e-7, 1.5e-7, 0.00001234, 10.0, 1e21, 1.2345678901234568e20, -2.5e-9, 0.1 + 0.2,
            123.456, 5e-324, 1.7976931348623157e308, 0.000001, 100.0]
    vals += [rnd.uniform(-1, 1) * 10 ** rnd.randint(-12, 22) for _ in range(300)]
    obj = {"v": vals, "s": "فارسی ✓ — \"q\" \\ \n\t\u0001 😀"}
    py = S._canon(obj, False)
    js_src = ("function s(v){if(Array.isArray(v))return v.map(s);if(v&&typeof v==='object'){const o={};"
              "for(const k of Object.keys(v).sort())o[k]=s(v[k]);return o;}return v;}"
              "const o=s(JSON.parse(require('fs').readFileSync(0,'utf8')));process.stdout.write(JSON.stringify(o))")
    js = subprocess.run(["node", "-e", js_src], input=json.dumps(obj), capture_output=True, text=True).stdout
    return py == js, len(vals)


def unit_checks():
    print("=== S7 واحد: قالب عدد مطابق JavaScript")
    for x, want in [(1e-7, "1e-7"), (0.00001234, "0.00001234"), (10.0, "10"), (1.5, "1.5"),
                    (1e21, "1e+21"), (-2.5e-9, "-2.5e-9"), (100.0, "100")]:
        check(f"js_number({x!r}) == {want}", S.js_number(x) == want, S.js_number(x))
    res = cross_check_with_node()
    if res is None:
        print("  (رد شد: node روی این سیستم نیست؛ مقایسه‌ی بایت‌به‌بایت انجام نشد)")
    else:
        check(f"مقایسه‌ی بایت‌به‌بایت با JSON.stringify واقعی ({res[1]} عدد + متن فارسی)", res[0])

    print("=== S7 واحد: تطبیق امضا")
    check("امضای JS پذیرفته، با نام js-sorted", S.matched_variant(SAMPLE, sign_js(SAMPLE), SECRET) == "js-sorted")
    check("امضای قدیمی پایتون هم پذیرفته (سازگاری)", S.matched_variant(SAMPLE, sign_legacy(SAMPLE), SECRET) == "legacy-py-sorted"
          or S.matched_variant(SAMPLE, sign_legacy(SAMPLE), SECRET) is not None)
    raw = json.dumps(SAMPLE).encode()
    check("بدنه‌ی خام امضاشده پذیرفته، با نام raw", S.matched_variant(SAMPLE, hmac.new(SECRET.encode(), raw, hashlib.sha512).hexdigest(), SECRET, raw) == "raw")
    tampered = dict(SAMPLE, pay_amount=0.00001235)
    check("بدنه‌ی دست‌کاری‌شده رد", S.matched_variant(tampered, sign_js(SAMPLE), SECRET) is None)
    check("راز اشتباه رد", S.matched_variant(SAMPLE, sign_js(SAMPLE), "wrong-secret") is None)
    check("امضای غیر-ASCII رد (بدون استثنا)", S.matched_variant(SAMPLE, "é" * 10, SECRET) is None)
    check("امضای خالی رد", S.matched_variant(SAMPLE, "", SECRET) is None)
    check("امضای ناقص (کوتاه) رد", S.matched_variant(SAMPLE, sign_js(SAMPLE)[:-2], SECRET) is None)


async def http_checks():
    app = ipn_server.create_web_app(bot=None)
    srv = TestServer(app); await srv.start_server(); cli = TestClient(srv); await cli.start_server()
    path = settings.IPN_WEBHOOK_PATH
    try:
        print("=== S7 HTTP: پاسخ‌ها")
        body = {"payment_id": 1, "payment_status": "waiting", "order_id": "other_1", "price_amount": 1e-7}
        raw = S._canon(body, False).encode()
        r = await cli.post(path, data=raw, headers={"x-nowpayments-sig": sign_js(body), "Content-Type": "application/json"})
        txt = await r.text()
        check("IPN با امضای JS ⇒ ۲۰۰ (امضا پذیرفته شد)", r.status == 200 and "ignored" in txt, f"{r.status} {txt}")
        r = await cli.post(path, data=raw, headers={"x-nowpayments-sig": "0" * 128})
        check("امضای نادرست ⇒ ۴۰۱", r.status == 401, str(r.status))
        r = await cli.post(path, data=raw)
        check("امضای غایب ⇒ ۴۰۱", r.status == 401, str(r.status))
        pool = {"payment_id": 2, "payment_status": "finished", "order_id": "pool_9", "price_amount": 1.0}
        pool_raw = S._canon(pool, False).encode()
        real = ipn_server._handle_pool_payment

        async def locked(*a, **k):
            raise sqlite3.OperationalError("database is locked")

        async def boom(*a, **k):
            raise RuntimeError("bug")
        try:
            ipn_server._handle_pool_payment = locked
            r = await cli.post(path, data=pool_raw, headers={"x-nowpayments-sig": sign_js(pool)})
            check("خطای موقت دیتابیس ⇒ ۵۰۰ تا NOWPayments دوباره بفرستد", r.status == 500, str(r.status))
            ipn_server._handle_pool_payment = boom
            r = await cli.post(path, data=pool_raw, headers={"x-nowpayments-sig": sign_js(pool)})
            check("خطای برنامه‌نویسی ⇒ ۲۰۰ (رفتار قبلی، بدون حلقه‌ی retry)", r.status == 200, str(r.status))
        finally:
            ipn_server._handle_pool_payment = real
    finally:
        await cli.close(); await srv.close()


if __name__ == "__main__":
    unit_checks()
    asyncio.run(http_checks())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
