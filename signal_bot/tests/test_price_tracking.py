"""ردیابی قیمت توکن — طبق PRICE_TRACKING_DESIGN.md (تصمیم «ترکیبی»):
قیمت ورود async هنگام ثبت/ویرایش، آپدیت دوره‌ای، انقضا بعد از ۷ روز یا
بسته‌شدن نتیجه (هرکدام زودتر)، و VIP-gating فیلدهای جدید."""
import os, sys, json, hmac, hashlib, time, asyncio, tempfile, shutil
from urllib.parse import urlencode
from datetime import datetime, timedelta

TMP = tempfile.mkdtemp()
BOT_TOKEN = "123456:TEST-TOKEN"
ADMIN_ID = 2088114041
VIEWER_ID = 900000111

os.environ["BOT_TOKEN"] = BOT_TOKEN
os.environ["ADMIN_IDS"] = str(ADMIN_ID)
os.environ["SITE_DB_FILE"] = os.path.join(TMP, "site.db")
os.environ["DB_FILE"] = os.path.join(TMP, "signals.db")
sys.path.insert(0, ".")

from signal_bot.config import settings
settings.setup_logging()
from signal_bot.db import connection as bot_db, users_repo
from signal_bot.site import db as site_db, signals as site_signals, routes as site_routes
import signal_bot.services.price_feed as price_feed_module
import signal_bot.jobs.scheduled as scheduled_module
from signal_bot.services import entry_price_queue
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient

bot_db.init_db(); site_db.init_db()


def init_data(uid, name="Mehdi"):
    user = json.dumps({"id": uid, "first_name": name, "username": "mehdi"}, separators=(",", ":"))
    f = {"auth_date": str(int(time.time())), "query_id": "AAA", "user": user}
    check = "\n".join(f"{k}={f[k]}" for k in sorted(f))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    f["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(f)


R = []
def check(name, cond, detail=""):
    R.append((name, bool(cond)))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   [{detail}]" if detail else ""))


def entry_job(signal_id):
    conn = site_db.get_db()
    row = conn.execute(
        """SELECT status, attempts, recovery_count, next_try_at, lease_until,
                  contract_address, last_error
           FROM entry_price_jobs WHERE signal_id=?""",
        (signal_id,),
    ).fetchone()
    conn.close()
    return row


# ── جعل منابع قیمت (بدون تماس شبکه‌ی واقعی) ───────────────────────────────
_FAKE_PRICE = {"0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE": 0.00004120, "0xBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEF": 0.00005530}

async def fake_detect_chain_and_price(contract_address):
    price = _FAKE_PRICE.get(contract_address)
    if price is None:
        return None, None
    return "eth", price

async def fake_get_current_prices(signals_list):
    out = {}
    for s in signals_list:
        p = _FAKE_PRICE.get(s["contract_address"])
        if p is not None:
            out[(s["chain"], s["contract_address"].lower())] = p
    return out

# نصب جعل‌ها روی همون namespace هایی که واقعاً صداشون می‌زنن
price_feed_module.detect_chain_and_price = fake_detect_chain_and_price
scheduled_module.get_current_prices = fake_get_current_prices


async def main():
    app = web.Application(client_max_size=10 * 1024 * 1024)
    site_routes.register(app)
    srv = TestServer(app); await srv.start_server()
    cli = TestClient(srv); await cli.start_server()

    r = await cli.post("/site/auth", json={"init_data": init_data(ADMIN_ID)})
    tok = (await r.json())["token"]
    H = {"Authorization": f"Bearer {tok}"}

    print("\n=== ۱) گرفتن خودکار قیمت ورود هنگام ثبت سیگنال (async) ===")
    r = await cli.post("/site/signals", json={"coin": "$PRICED", "channel": "dex",
                                              "contract_address": "0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE"}, headers=H)
    body = await r.json()
    sid = body["id"]
    check("ساخت سیگنال = 200", r.status == 200, str(r.status))
    queued = entry_job(sid)
    check("Job قیمت در همان مسیر ثبت سیگنال پایدار شد",
          queued is not None and queued[0] == "pending" and queued[5] == "0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE",
          str(queued))
    await entry_price_queue.process_batch(now=time.time())

    row = site_signals.get_by_id_full(sid)
    check("entry_price خودکار پر شد", row["entry_price"] == _FAKE_PRICE["0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE"], str(row["entry_price"]))

    r2 = await cli.get(f"/site/signals?limit=10", headers=H)
    feed = await r2.json()
    item = next(x for x in feed if x["id"] == sid)
    check("chain هم ست شد", item["chain"] == "eth", item["chain"])
    check("current_price هم همون لحظه با entry برابر پر شد",
          item["current_price"] == _FAKE_PRICE["0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE"], str(item["current_price"]))
    check("price_updated_at با Z", str(item["price_updated_at"]).endswith("Z"), item["price_updated_at"])
    check("price_tracking_active=true برای سیگنال باز و تازه", item["price_tracking_active"] is True)

    print("\n=== ۲) وقتی entry_price دستی داده شده، خودکار override نمی‌شود ===")
    r = await cli.post("/site/signals", json={"coin": "$MANUAL", "contract_address": "0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE",
                                              "entry_price": 99.0}, headers=H)
    sid_manual = (await r.json())["id"]
    row_manual = site_signals.get_by_id_full(sid_manual)
    check("entry_price دستی دست‌نخورده ماند", row_manual["entry_price"] == 99.0, str(row_manual["entry_price"]))
    check("برای entry_price دستی Job ساخته نشد", entry_job(sid_manual) is None)

    print("\n=== ۳) CA پیدا نشد (توکن ناشناخته) ===")
    r = await cli.post("/site/signals", json={"coin": "$UNKNOWN", "contract_address": "0xDEADDEADDEADDEADDEADDEADDEADDEADDEADDEAD"}, headers=H)
    sid_unknown = (await r.json())["id"]
    unknown_stats = await entry_price_queue.process_batch(now=time.time())
    row_unknown = site_signals.get_by_id_full(sid_unknown)
    unknown_job = entry_job(sid_unknown)
    check("توکن ناشناخته با خطا تمام نمی‌شود و برای Retry صف می‌ماند",
          row_unknown["entry_price"] is None and unknown_job is not None
          and unknown_job[0] == "pending" and unknown_job[1] == 1
          and unknown_stats["retry"] >= 1, str((unknown_job, unknown_stats)))
    # این کار ناموفق را تا انتهای سناریوهای تست به تعویق می‌اندازیم تا
    # تست‌های مستقل Retry با آن تداخل زمانی پیدا نکنند.
    conn = site_db.get_db()
    conn.execute(
        "UPDATE entry_price_jobs SET next_try_at=? WHERE signal_id=?",
        (time.time() + 3600, sid_unknown),
    )
    conn.commit(); conn.close()

    print("\n=== ۴) اضافه‌کردن CA بعداً از طریق ویرایش ===")
    r = await cli.post("/site/signals", json={"coin": "$LATEREDIT"}, headers=H)
    sid_edit = (await r.json())["id"]
    r = await cli.patch(f"/site/signals/{sid_edit}", json={"contract_address": "0xBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEF"}, headers=H)
    check("ویرایش = 200", r.status == 200, str(r.status))
    check("تغییر CA، Job جدید را اتمیک ثبت کرد",
          entry_job(sid_edit) is not None and entry_job(sid_edit)[0] == "pending")
    await entry_price_queue.process_batch(now=time.time())
    row_edit = site_signals.get_by_id_full(sid_edit)
    check("entry_price بعد از ویرایش پر شد", row_edit["entry_price"] == _FAKE_PRICE["0xBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEF"],
          str(row_edit["entry_price"]))

    print("\n=== ۴.۱) Retry پایدار پس از خطای موقت Provider ===")
    transient_calls = {"count": 0}
    async def fail_once_then_recover(address):
        transient_calls["count"] += 1
        if transient_calls["count"] == 1:
            raise RuntimeError("temporary provider outage")
        return await fake_detect_chain_and_price(address)

    retry_sid = site_signals.create_signal(
        owner_telegram_id=ADMIN_ID, coin="$RETRY",
        caller_name="Mehdi", channel="alt",
        contract_address="0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE",
    )
    retry_time = time.time()
    retry_first = await entry_price_queue.process_batch(
        now=retry_time, detector=fail_once_then_recover
    )
    retry_job = entry_job(retry_sid)
    retry_early = await entry_price_queue.process_batch(
        now=retry_time + 1, detector=fail_once_then_recover
    )
    check("خطای موقت Provider به pending با backoff می‌رود",
          retry_job is not None and retry_job[0] == "pending"
          and retry_job[1] == 1 and retry_job[3] > retry_time
          and retry_first["retry"] >= 1,
          str((retry_job, retry_first)))
    check("پیش از next_try_at همین Job دوباره فراخوانی نمی‌شود",
          transient_calls["count"] == 1 and entry_job(retry_sid)[1] == 1,
          str((transient_calls, retry_early, entry_job(retry_sid))))
    retry_done = await entry_price_queue.process_batch(
        now=retry_job[3], detector=fail_once_then_recover
    )
    retry_row = site_signals.get_by_id_full(retry_sid)
    check("پس از backoff، تلاش بعدی قیمت را ثبت می‌کند",
          retry_row["entry_price"] == _FAKE_PRICE["0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE"]
          and entry_job(retry_sid)[0] == "done" and retry_done["completed"] >= 1,
          str((retry_row["entry_price"], entry_job(retry_sid), retry_done)))

    print("\n=== ۴.۲) بازیابی Lease منقضی‌شده پس از Restart ===")
    crash_sid = site_signals.create_signal(
        owner_telegram_id=ADMIN_ID, coin="$CRASHRECOVERY",
        caller_name="Mehdi", channel="alt",
        contract_address="0xBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEF",
    )
    crash_time = time.time()
    conn = site_db.get_db()
    conn.execute(
        """UPDATE entry_price_jobs
           SET status='processing', attempts=1, lease_until=?, last_attempt_at=?
           WHERE signal_id=?""",
        (crash_time - 1, crash_time - 150, crash_sid),
    )
    conn.commit(); conn.close()
    crash_stats = await entry_price_queue.process_batch(now=crash_time)
    crash_row = site_signals.get_by_id_full(crash_sid)
    crash_job = entry_job(crash_sid)
    check("Lease منقضی‌شده بازیابی و کار تکمیل می‌شود",
          crash_stats["recovered"] == 1 and crash_row["entry_price"] ==
          _FAKE_PRICE["0xBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEF"]
          and crash_job[0] == "done" and crash_job[1] == 2 and crash_job[2] == 1,
          str((crash_stats, crash_job)))

    print("\n=== ۴.۳) تغییر آدرس قرارداد و جلوگیری از ثبت قیمت کهنه ===")
    stale_sid = site_signals.create_signal(
        owner_telegram_id=ADMIN_ID, coin="$CHANGEDCA",
        caller_name="Mehdi", channel="alt",
        contract_address="0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE",
        chain="eth", entry_price=0.01,
    )
    site_signals.edit_signal(
        stale_sid,
        contract_address="0xBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEF",
    )
    stale_before = site_signals.get_by_id_full(stale_sid)
    stale_job = entry_job(stale_sid)
    check("تغییر CA قیمت/شبکه/قیمت نمایشی قبلی را پاک و Job جدید ایجاد می‌کند",
          stale_before["entry_price"] is None and stale_before["chain"] is None
          and stale_before["current_price"] is None and stale_job is not None
          and stale_job[0] == "pending"
          and stale_job[5] == "0xBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEF",
          str((stale_before, stale_job)))
    await entry_price_queue.process_batch(now=time.time())
    stale_after = site_signals.get_by_id_full(stale_sid)
    check("قیمت فقط از قرارداد جدید گرفته می‌شود",
          stale_after["entry_price"] ==
          _FAKE_PRICE["0xBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEF"],
          str(stale_after["entry_price"]))

    print("\n=== ۴.۴) قیمت ورود دستی بعد از صف، Job را لغو می‌کند ===")
    manual_override_sid = site_signals.create_signal(
        owner_telegram_id=ADMIN_ID, coin="$MANUALOVERRIDE",
        caller_name="Mehdi", channel="alt",
        contract_address="0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE",
    )
    check("Job اولیه برای قیمت خودکار وجود دارد", entry_job(manual_override_sid) is not None)
    site_signals.edit_signal(manual_override_sid, entry_price=77.0)
    manual_override_row = site_signals.get_by_id_full(manual_override_sid)
    check("قیمت دستی ذخیره و Job معلق حذف شد",
          manual_override_row["entry_price"] == 77.0
          and entry_job(manual_override_sid) is None,
          str((manual_override_row["entry_price"], entry_job(manual_override_sid))))

    print("\n=== ۵) جاب مشترک: آپدیت قیمت + آلارم ورود بدون دوبار زدن API ===")
    call_count = {"n": 0}
    orig_fake = scheduled_module.get_current_prices
    async def counting_fake(sig_list):
        call_count["n"] += 1
        return await orig_fake(sig_list)
    scheduled_module.get_current_prices = counting_fake

    settings.CHANNEL_ID = "-100999"
    await scheduled_module.update_signal_prices(type("Ctx", (), {"bot": None})())
    check("get_current_prices دقیقاً یک‌بار صدا زده شد (نه جدا برای آلارم و نمایش)",
          call_count["n"] == 1, str(call_count["n"]))
    scheduled_module.get_current_prices = orig_fake

    r = await cli.get(f"/site/signals?limit=10", headers=H)
    feed = await r.json()
    item2 = next(x for x in feed if x["id"] == sid)
    check("current_price بعد از اجرای جاب به‌روز ماند", item2["current_price"] == _FAKE_PRICE["0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE"],
          str(item2["current_price"]))

    print("\n=== ۶) انقضا: سیگنال بسته‌شده دیگر ردیابی نمی‌شود ===")
    await cli.post(f"/site/signals/{sid}/result", json={"result": "+34%", "outcome_status": "win"}, headers=H)
    r = await cli.get(f"/site/signals?limit=10", headers=H)
    feed = await r.json()
    closed_item = next(x for x in feed if x["id"] == sid)
    check("price_tracking_active=false بعد از بسته‌شدن نتیجه", closed_item["price_tracking_active"] is False)

    print("\n=== ۷) انقضا: سیگنالِ قدیمی‌تر از ۷ روز دیگر ردیابی نمی‌شود ===")
    old_sid = site_signals.create_signal(owner_telegram_id=ADMIN_ID, coin="$OLDTRACK",
                                         caller_name="Mehdi", channel="alt",
                                         contract_address="0xBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEF", chain="eth", entry_price=1.0)
    old_created = (datetime.utcnow() - timedelta(days=10)).isoformat()
    conn = site_db.get_db()
    conn.execute("UPDATE signals SET created_at=? WHERE id=?", (old_created, old_sid))
    conn.commit(); conn.close()
    tracked = site_signals.get_price_tracking_eligible_signals()
    check("سیگنال ۱۰روزه در فهرست ردیابیِ فعال نیست", old_sid not in [t["id"] for t in tracked],
          str([t["id"] for t in tracked]))

    fresh_sid = site_signals.create_signal(owner_telegram_id=ADMIN_ID, coin="$FRESHTRACK",
                                           caller_name="Mehdi", channel="alt",
                                           contract_address="0xBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEFBEEF", chain="eth", entry_price=1.0)
    tracked2 = site_signals.get_price_tracking_eligible_signals()
    check("سیگنال تازه در فهرست ردیابیِ فعال هست", fresh_sid in [t["id"] for t in tracked2],
          str([t["id"] for t in tracked2]))

    print("\n=== ۸) VIP-gating: فیلدهای قیمت هم قفل می‌شوند ===")
    vip_sid = site_signals.create_signal(owner_telegram_id=ADMIN_ID, coin="$VIPPRICED",
                                         caller_name="Mehdi", channel="alt", tier="vip",
                                         contract_address="0xCAFECAFECAFECAFECAFECAFECAFECAFECAFECAFE", entry_price=0.01)
    site_signals.update_signal_price(vip_sid, 0.02)
    r = await cli.get("/site/signals?limit=200")  # بدون هدر — بیننده‌ی مهمان
    feed_anon = await r.json()
    vip_item = next(x for x in feed_anon if x["id"] == vip_sid)
    check("سیگنال VIP قفل است", vip_item.get("locked") is True)
    check("current_price برای بیننده‌ی بدون دسترسی مخفی است", vip_item.get("current_price") is None)
    check("price_tracking_active برای بیننده‌ی بدون دسترسی False است",
          vip_item.get("price_tracking_active") is False)
    check("price_updated_at هم مخفی است", vip_item.get("price_updated_at") is None)

    r = await cli.get("/site/signals?limit=200", headers=H)  # ادمین — دسترسی کامل
    feed_admin = await r.json()
    vip_item_admin = next(x for x in feed_admin if x["id"] == vip_sid)
    check("همون سیگنال برای ادمین باز است", vip_item_admin.get("current_price") == 0.02,
          str(vip_item_admin.get("current_price")))

    print("\n=== ۹) بدون آدرس کانترکت — رفتار قبلی دست‌نخورده ===")
    r = await cli.post("/site/signals", json={"coin": "$NOCADEFAULT"}, headers=H)
    plain_sid = (await r.json())["id"]
    r = await cli.get("/site/signals?limit=200", headers=H)
    feed = await r.json()
    plain_item = next(x for x in feed if x["id"] == plain_sid)
    check("entry_price همچنان None", plain_item["entry_price"] is None)
    check("price_tracking_active=false بدون CA", plain_item["price_tracking_active"] is False)

    await cli.close(); await srv.close()
    failed = [n for n, ok_ in R if not ok_]
    print("\n" + "=" * 60)
    print(f"مجموع: {len(R)}  |  موفق: {len(R)-len(failed)}  |  ناموفق: {len(failed)}")
    for f in failed:
        print("   ✗", f)
    print("=" * 60)
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if failed else 0


sys.exit(asyncio.run(main()))
