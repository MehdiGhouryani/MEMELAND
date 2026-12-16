"""
بازبینی سوم — فازینگ دائمی API: هیچ ورودی بد نباید ۵۰۰ یا درخواست کند بسازد.

باگ‌هایی که این فازینگ پیدا کرد: بدنه‌ی JSON غیرشیء (`[]`، `"s"`، `5`) روی auth/ایجاد/ویرایش/مقاله ⇒ AttributeError؛
عدد بیش از INTEGER در SQLite (user_id بدنه، شناسه‌ی مسیر) ⇒ OverflowError (حتی برای کاربر ناشناس)؛
مقدار لیست/دیکشنری برای فیلدهای enum ⇒ TypeError (unhashable)؛ و یک ثبت که ۲۵ ثانیه حلقه‌ی رویداد را می‌بست.
اجرا (از پوشه‌ی signal_bot):  python3 tests/test_phase3_fuzz.py
"""
import os, sys, json, hmac, hashlib, time, asyncio, tempfile, re
from urllib.parse import urlencode

TMP = tempfile.mkdtemp(prefix="p3fz_")
TOKEN = "123456:TEST-TOKEN-FOR-LOCAL-VERIFICATION"
os.environ.update(BOT_TOKEN=TOKEN, ADMIN_IDS="777", NOWPAYMENTS_IPN_SECRET="fuzz-secret-0123456789",
                  SITE_DB_FILE=os.path.join(TMP, "site.db"), DB_FILE=os.path.join(TMP, "signals.db"),
                  NOTIFY_DB_FILE=os.path.join(TMP, "notify.db"))
sys.path.insert(0, ".")
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
from signal_bot.db import connection as bot_db, users_repo, notify_db
from signal_bot.site import db as site_db, signals, content, validation as V, auth as site_auth, vip as site_vip, routes as site_routes
from signal_bot.services import image_upload, worker_monitor
bot_db.init_db(); site_db.init_db(); notify_db.init_db(); site_vip.init_db()
image_upload._UPLOAD_DIR = tempfile.mkdtemp(prefix="p3fz_up_")
for uid, n in [(555, "rookie"), (556, "guard")]:
    users_repo.register_user(uid, n, n.title())
users_repo.set_role(556, "guardian")
signals.create_signal(owner_telegram_id=556, caller_name="Guard", channel="dex", coin="$S0", direction="long", note="n")
content.add_item("articles", "عنوان", "متن", None)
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


IDS = ["1", "abc", "-1", "0", "99999999999999999999999", "1.5", "%00"]
BODIES = [None, {}, [], "s", 5, {"coin": 123}, {"coin": ["a"]}, {"coin": "$A", "channel": 5}, {"coin": "$A", "channel": "dex", "tier": []},
          {"coin": "$A", "channel": {"a": 1}, "risk_level": []}, {"result": 5, "outcome_status": None}, {"result": "+5%", "outcome_status": []},
          {"user_id": 10 ** 30, "role": "admin"}, {"user_id": True, "role": 5}, {"title": 5, "body": [], "image": {}}, {"coin": "$A", "owner_telegram_id": "x"}]
RAW = [b"", b"{", b"\xff\xfe\x00", b"[" * 3000 + b"]" * 3000]


async def main():
    worker_monitor.reset_for_tests()
    worker_monitor.set_scheduler_available(True)
    for worker_name in worker_monitor.REQUIRED_WORKERS:
        worker_monitor.register_worker(worker_name, interval_sec=1, first_delay_sec=0)
        worker_monitor.record_started(worker_name)
        worker_monitor.record_success(worker_name)
    # Exercise the legacy adapter in isolation, never expose it in production.
    app = web.Application(client_max_size=10 * 1024 * 1024)
    site_routes.register(app)
    srv = TestServer(app); await srv.start_server(); cli = TestClient(srv); await cli.start_server()
    try:
        H = {"anon": {}}
        for name, uid in [("rookie", 555), ("guard", 556), ("admin", 777)]:
            r = await cli.post("/site/auth", json={"init_data": init_data(uid, name.title())})
            H[name] = {"Authorization": f"Bearer {(await r.json())['token']}"}
        routes = []
        for rt in app.router.routes():
            info = rt.resource.get_info() if rt.resource else {}
            path = info.get("formatter") or info.get("path")
            if path and rt.method not in ("HEAD", "*") and not path.startswith("/static"):
                routes.append((rt.method, path))
        bad, slow, n = [], [], 0

        async def hit(m, p, role, label, json_body=None, raw=None):
            nonlocal n
            n += 1; hdr = dict(H[role]); kw = {}; t = time.time()
            if raw is not None:
                kw["data"] = raw; hdr["Content-Type"] = "application/json"
            elif json_body is not None:
                kw["json"] = json_body
            try:
                r = await asyncio.wait_for(cli.request(m, p, headers=hdr, **kw), 15); st = r.status; await r.read()
            except asyncio.TimeoutError:
                st = "TIMEOUT"
            if time.time() - t > 1.5:
                slow.append((m, p[:40], role, label))
            if st == "TIMEOUT" or (isinstance(st, int) and st >= 500):
                bad.append((m, p[:44], role, label, st))

        print("=== فازینگ همه‌ی مسیرها: نقش‌های ناشناس/عضو/Guardian/ادمین")
        for m, tmpl in routes:
            if m == "POST" and "ipn" in tmpl.lower():
                continue
            paths = [re.sub(r"\{[^}]+\}", v, tmpl) for v in IDS] if "{" in tmpl else [tmpl]
            for role in H:
                for p in paths:
                    if m == "GET":
                        for q in ("", "?limit=abc", "?limit=99999999999999999999", "?offset=-5", "?q=%25%5F", "?status=%00"):
                            await hit(m, p + q, role, "q" + q[:12])
                    else:
                        for b in BODIES:
                            await hit(m, p, role, repr(b)[:20], json_body=b)
                        for b in RAW:
                            await hit(m, p, role, "raw", raw=b)
        print(f"  ({n} درخواست، {len(routes)} مسیر)")
        check("هیچ پاسخ ۵xx یا درخواست معلق", not bad, "; ".join(f"{b[0]} {b[1]} {b[2]} {b[3]} -> {b[4]}" for b in bad[:4]))
        check("هیچ درخواست کندتر از ۱٫۵ ثانیه", not slow, str(slow[:3]))

        print("=== اعتبارسنج و تنظیم نقش با انواع مقدار بد")
        crashes = []
        hostile = [[], {}, ["a"], {"a": 1}, 0, 1.5, True, "", None]
        fields = ["coin", "caller_name", "note", "thesis", "hashtag", "hold_period", "dex_type", "chain", "direction", "tier", "channel",
                  "risk_level", "contract_address", "buy_link", "before_img", "entry_price", "created_at", "owner_telegram_id", "outcome_status"]
        for f in fields:
            for v in hostile:
                for adm in (True, False):
                    for partial in (True, False):
                        try:
                            V.validate_signal_payload({"coin": "$X", f: v}, is_admin=adm, partial=partial)
                        except V.SignalValidationError:
                            pass
                        except Exception as e:  # noqa: BLE001
                            crashes.append((f, repr(v)[:10], type(e).__name__))
        for r_ in hostile:
            for s_ in hostile:
                try:
                    V.validate_result(r_, s_)
                except V.SignalValidationError:
                    pass
                except Exception as e:  # noqa: BLE001
                    crashes.append(("result", repr(r_)[:8], type(e).__name__))
        for role in hostile:
            try:
                site_auth.add_or_update_staff(5, role)
            except Exception as e:  # noqa: BLE001
                crashes.append(("staff-role", repr(role)[:10], type(e).__name__))
        check("اعتبارسنج، نتیجه و نقش staff با هیچ نوع بدی استثنا نمی‌دهند", not crashes, str(crashes[:3]))

        print("=== پاسخ‌های هدفمند")
        # درخواست‌های فازینگ عمدی سقف auth را مصرف می‌کنند؛ این آزمون‌ها
        # رفتار مستقل endpoint را می‌سنجند، نه پاسخ 429 بعد از حمله‌ی مصنوعی را.
        site_routes._REQUEST_RATE_BUCKETS.clear()
        r = await cli.post("/site/auth", json=[]); check("بدنه‌ی لیست روی auth ⇒ ۴۰۰ (ناشناس)", r.status == 400, str(r.status))
        r = await cli.patch("/site/signals/1", json={"user_id": 10 ** 30}, headers={})
        check("user_id غول‌آسا برای ناشناس ⇒ ۴xx (نه ۵۰۰)", 400 <= r.status < 500, str(r.status))
        r = await cli.get("/site/traders/99999999999999999999999"); check("شناسه‌ی غول‌آسا در مسیر ⇒ ۴۰۰", r.status == 400, str(r.status))
        r = await cli.post("/site/signals", json=[], headers=H["admin"]); check("ایجاد سیگنال با بدنه‌ی لیست ⇒ ۴۰۰", r.status == 400, str(r.status))
        r = await cli.post("/site/content/articles", json=[], headers=H["admin"]); check("ایجاد مقاله با بدنه‌ی لیست ⇒ ۴۰۰", r.status == 400, str(r.status))
        r = await cli.post("/site/signals", json={"coin": "$T", "channel": "dex", "tier": []}, headers=H["admin"])
        check("tier لیست ⇒ ۴۰۰ (قبلاً TypeError)", r.status == 400, str(r.status))
    finally:
        await cli.close(); await srv.close()
        worker_monitor.reset_for_tests()


if __name__ == "__main__":
    asyncio.run(main())
    print(f"\nمجموع: {PASS + FAIL}  |  موفق: {PASS}  |  ناموفق: {FAIL}")
    sys.exit(1 if FAIL else 0)
