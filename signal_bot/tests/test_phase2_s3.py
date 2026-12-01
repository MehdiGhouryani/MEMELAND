"""
Phase 2 · S3 — اعتبارسنجی سمت سرور برای ثبت، ویرایش و نتیجه‌ی سیگنال.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase2_s3.py
"""
import os, sys, json, hmac, hashlib, time, asyncio, tempfile
from urllib.parse import urlencode

TMP = tempfile.mkdtemp(prefix="p2s3_")
TOKEN = "123456:TEST-TOKEN-FOR-LOCAL-VERIFICATION"
ADMIN, GUARD, ROOKIE = 777, 556, 555
os.environ.update(BOT_TOKEN=TOKEN, ADMIN_IDS=str(ADMIN),
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"))
sys.path.insert(0, ".")
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
from signal_bot.db import connection as bot_db, users_repo
from signal_bot.site import db as site_db, routes as site_routes, validation as V
bot_db.init_db(); site_db.init_db()
for uid, n in [(GUARD, "guard"), (ROOKIE, "rookie")]:
    users_repo.register_user(uid, n, n.title())
users_repo.set_role(GUARD, "guardian")
PASS = FAIL = 0
GOOD_ADDR = "0x" + "ab" * 20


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


def unit_checks():
    print("=== S3 واحد: قواعد")
    def bad(payload, admin=False, partial=False):
        try:
            V.validate_signal_payload(payload, is_admin=admin, partial=partial); return False
        except V.SignalValidationError:
            return True
    check("کوین ۵۰۰۰ نویسه‌ای رد", bad({"coin": "A" * 5000}))
    check("کوین خالی رد", bad({"coin": "   "}))
    check("کانال ناشناس رد", bad({"coin": "$X", "channel": "evil"}))
    check("جهت با کاراکتر غیرمجاز رد", bad({"coin": "$X", "direction": "LONG;DROP"}))
    check("لینک javascript: رد", bad({"coin": "$X", "buy_link": "javascript:alert(1)"}))
    check("لینک با فاصله رد", bad({"coin": "$X", "buy_link": "https://a.b/ x"}))
    check("آدرس قرارداد ۶ نویسه‌ای رد", bad({"coin": "$X", "contract_address": "0xCAFE"}))
    check("آدرس EVM معتبر پذیرفته", not bad({"coin": "$X", "contract_address": GOOD_ADDR}))
    check("تصویر خارجی http رد", bad({"coin": "$X", "before_img": "http://evil/x.png"}))
    check("تصویر آپلودشده پذیرفته", not bad({"coin": "$X", "before_img": "/static/uploads/web_ab12.jpg"}))
    check("کاراکتر کنترلی در توضیح رد", bad({"coin": "$X", "note": "a\x00b"}))
    check("توضیح با خط جدید پذیرفته", not bad({"coin": "$X", "note": "خط۱\nخط۲"}))
    check("VIP برای غیرادمین رد", bad({"coin": "$X", "tier": "vip"}))
    check("VIP برای ادمین پذیرفته", not bad({"coin": "$X", "tier": "vip"}, admin=True))
    check("ریسک ناشناس رد", bad({"coin": "$X", "risk_level": "medium"}))
    check("عدد قیمت منفی/NaN رد", bad({"coin": "$X", "entry_price": "nan"}, admin=True) and bad({"coin": "$X", "entry_price": -1}, admin=True))
    check("تاریخ آینده (+۳ روز) رد", bad({"coin": "$X", "created_at": "2099-01-01T00:00:00+00:00"}, admin=True))
    check("ویرایش جزئی: فیلد کوین خالی رد", bad({"coin": ""}, partial=True))
    out = V.validate_signal_payload({"coin": "$X", "entry_price": 0.5, "created_at": "2020-01-01T00:00:00"}, is_admin=False)
    check("غیرادمین: قیمت و زمان دستی کنار گذاشته می‌شوند (بدون خطا)", "entry_price" not in out and "created_at" not in out, str(out))
    out = V.validate_signal_payload({"coin": "$X", "note": ""}, is_admin=False)
    check("مقدار خالی توضیح همان '' می‌ماند (رفتار ذخیره‌سازی حفظ شد)", out["note"] == "", repr(out.get("note")))
    try:
        r_ = V.validate_result("", "open"); check("نتیجه‌ی خالی با open پذیرفته (بازکردن دوباره، رفتار baseline)", r_ == "")
    except V.SignalValidationError:
        check("نتیجه‌ی خالی با open پذیرفته (بازکردن دوباره، رفتار baseline)", False, "rejected")
    try:
        V.validate_result("x" * 61, "win"); check("نتیجه‌ی بیش از ۶۰ نویسه رد", False, "accepted")
    except V.SignalValidationError:
        check("نتیجه‌ی بیش از ۶۰ نویسه رد", True)
    try:
        V.validate_result("+10%", "maybe"); check("وضعیت نتیجه‌ی ناشناس رد", False)
    except V.SignalValidationError:
        check("وضعیت نتیجه‌ی ناشناس رد", True)


async def http_checks():
    app = web.Application(client_max_size=10 * 1024 * 1024); site_routes.register(app)
    srv = TestServer(app); await srv.start_server(); cli = TestClient(srv); await cli.start_server()
    try:
        H = {}
        for name, uid in [("admin", ADMIN), ("guard", GUARD), ("rookie", ROOKIE)]:
            r = await cli.post("/site/auth", json={"init_data": init_data(uid, name.title())})
            H[name] = {"Authorization": f"Bearer {(await r.json())['token']}"}

        print("=== S3 HTTP: ثبت از وب (Guardian)")
        cases = [
            ("کوین خیلی بلند ⇒ ۴۰۰", {"coin": "A" * 5000, "channel": "dex"}, 400),
            ("کانال ناشناس ⇒ ۴۰۰", {"coin": "$S3A", "channel": "evil"}, 400),
            ("لینک javascript ⇒ ۴۰۰", {"coin": "$S3B", "channel": "dex", "buy_link": "javascript:alert(1)"}, 400),
            ("آدرس قرارداد کوتاه ⇒ ۴۰۰", {"coin": "$S3C", "channel": "dex", "contract_address": "0xCAFE"}, 400),
            ("تصویر خارجی ⇒ ۴۰۰", {"coin": "$S3D", "channel": "dex", "before_img": "http://evil/x.png"}, 400),
            ("تصویر https خارجی برای غیرادمین ⇒ ۴۰۰ (فقط آپلود خود وب‌اپ)", {"coin": "$S3D2", "channel": "dex", "before_img": "https://evil.example/pixel.png"}, 400),
            ("تصویر آپلودشده‌ی محلی ⇒ ۲۰۰", {"coin": "$S3D3", "channel": "dex", "before_img": "/static/uploads/web_ab12.jpg"}, 200),
            ("VIP برای غیرادمین ⇒ ۴۰۰", {"coin": "$S3E", "channel": "dex", "tier": "vip"}, 400),
            ("ریسک ناشناس ⇒ ۴۰۰", {"coin": "$S3F", "channel": "dex", "risk_level": "medium"}, 400),
            ("سیگنال معتبر با لینک و آدرس ⇒ ۲۰۰", {"coin": "$S3OK", "channel": "dex", "direction": "LONG",
                                                  "buy_link": "https://gmgn.ai/x?ref=a&utm=b",
                                                  "contract_address": GOOD_ADDR, "note": "خط۱\nخط۲"}, 200),
        ]
        for name, body, want in cases:
            r = await cli.post("/site/signals", json=body, headers=H["guard"])
            check(name, r.status == want, f"{r.status} {(await r.text())[:100]}")

        print("=== S3 HTTP: قیمت و زمان دستی برای غیرادمین نادیده گرفته می‌شوند")
        r = await cli.post("/site/signals", json={"coin": "$S3PRICE", "channel": "dex",
                                                  "entry_price": 0.5, "created_at": "2020-01-01T00:00:00"}, headers=H["guard"])
        check("پذیرفته شد (بدون خطا)", r.status == 200, f"{r.status}")
        feed = await (await cli.get("/site/signals?limit=500", headers=H["admin"])).json()
        row = next((x for x in feed if x.get("coin") == "$S3PRICE"), {})
        check("entry_price دستی ذخیره نشد", row.get("entry_price") != 0.5, str(row.get("entry_price")))
        check("created_at دستی (۲۰۲۰) ذخیره نشد", not str(row.get("created_at", "")).startswith("2020"), str(row.get("created_at")))

        print("=== S3 HTTP: ادمین قیمت ورود دستی می‌دهد")
        r = await cli.post("/site/signals", json={"coin": "$S3ADM", "channel": "dex", "entry_price": 0.5}, headers=H["admin"])
        check("ادمین قیمت دستی ⇒ ۲۰۰", r.status == 200, str(r.status))
        r = await cli.post("/site/signals", json={"coin": "$S3FUT", "channel": "dex",
                                                  "created_at": "2099-01-01T00:00:00+00:00"}, headers=H["admin"])
        check("ادمین تاریخ آینده ⇒ ۴۰۰", r.status == 400, str(r.status))

        print("=== S3 HTTP: ویرایش (ادمین)")
        r = await cli.post("/site/signals", json={"coin": "$S3EDIT", "channel": "dex"}, headers=H["admin"])
        sid = (await r.json()).get("id") or (await r.json()).get("sid")
        feed = await (await cli.get("/site/signals?limit=500", headers=H["admin"])).json()
        sid = next(x["id"] for x in feed if x.get("coin") == "$S3EDIT")
        r = await cli.patch(f"/site/signals/{sid}", json={"channel": "evil"}, headers=H["admin"])
        check("ویرایش با کانال ناشناس ⇒ ۴۰۰", r.status == 400, str(r.status))
        r = await cli.patch(f"/site/signals/{sid}", json={"buy_link": "javascript:x"}, headers=H["admin"])
        check("ویرایش با لینک javascript ⇒ ۴۰۰", r.status == 400, str(r.status))
        r = await cli.patch(f"/site/signals/{sid}", json={"note": "یادداشت جدید"}, headers=H["admin"])
        check("ویرایش معتبر ⇒ ۲۰۰", r.status == 200, str(r.status))

        r = await cli.patch(f"/site/signals/{sid}", json={"risk_level": "high"}, headers=H["admin"])
        edit_body = await r.json()
        check("ویرایش سطح ریسک معتبر ⇒ ۲۰۰", r.status == 200, str(r.status))
        check("پاسخ ویرایش وضعیت سینک ربات را گزارش می‌کند", edit_body.get("bot_synced") is True, str(edit_body))
        site_conn = site_db.get_db()
        try:
            site_risk = site_conn.execute("SELECT risk_level FROM signals WHERE id=?", (sid,)).fetchone()
        finally:
            site_conn.close()
        bot_conn = bot_db.get_db()
        try:
            bot_risk = bot_conn.execute("SELECT risk_level FROM signals WHERE site_signal_id=?", (sid,)).fetchone()
        finally:
            bot_conn.close()
        check("ویرایش risk_level در site.db ذخیره شد", bool(site_risk and site_risk[0] == "high"), str(site_risk))
        check("ویرایش risk_level به signals.db هم رسید", bool(bot_risk and bot_risk[0] == "high"), str(bot_risk))
        r = await cli.patch(f"/site/signals/{sid}", json={"risk_level": "medium"}, headers=H["admin"])
        check("ویرایش سطح ریسک ناشناس همچنان رد می‌شود ⇒ ۴۰۰", r.status == 400, str(r.status))

        print("=== S3 HTTP: نتیجه")
        r = await cli.post(f"/site/signals/{sid}/result", json={"result": "x" * 61, "outcome_status": "win"}, headers=H["admin"])
        check("نتیجه‌ی بیش از ۶۰ نویسه ⇒ ۴۰۰", r.status == 400, str(r.status))
        r = await cli.post(f"/site/signals/{sid}/result", json={"result": "", "outcome_status": "open"}, headers=H["admin"])
        check("بازکردن دوباره با متن خالی ⇒ ۲۰۰ (مثل baseline)", r.status == 200, str(r.status))
        r = await cli.post(f"/site/signals/{sid}/result", json={"result": "+5%", "outcome_status": "maybe"}, headers=H["admin"])
        check("وضعیت ناشناس ⇒ ۴۰۰", r.status == 400, str(r.status))
        r = await cli.post(f"/site/signals/{sid}/result", json={"result": "+5%", "outcome_status": "win"}, headers=H["admin"])
        check("نتیجه‌ی معتبر ⇒ ۲۰۰", r.status == 200, str(r.status))
    finally:
        await cli.close(); await srv.close()


if __name__ == "__main__":
    unit_checks()
    asyncio.run(http_checks())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
