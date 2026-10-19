"""بررسی بصری واقعی وب‌اپ در Chromium با viewport موبایل لمسی.
اسکرین‌شات حالت‌ها + اندازه‌ی واقعی دکمه/ورودی + زوم. نیاز به یک مرورگر Chromium و
سرور استاتیک روی پورت PORT دارد (پیش‌فرض ۸۷۶۵، ریشه: memeland_site/).
اجرا:  python3 tests/visual_check.py /path/to/chrome  /path/to/shots"""
import json, sys, os, asyncio
from playwright.async_api import async_playwright

PORT = int(os.environ.get("PORT", "8765"))
CHROME = sys.argv[1] if len(sys.argv) > 1 else None
SHOTS = sys.argv[2] if len(sys.argv) > 2 else "/tmp/shots"
os.makedirs(SHOTS, exist_ok=True)
SUPER = {"telegram_id": 2088114041, "is_admin": True, "is_super_admin": True, "role": "admin", "token": "t"}
SIG = {"id": 1, "coin": "$PEPE", "outcome_status": "open", "channel": "dex", "risk_level": "low",
       "created_at": "2026-10-09T10:00:00Z", "caller_name": "Mehdi", "owner_telegram_id": 2088114041}

INIT_OLD = """
window.Telegram = { WebApp: {
  initData: 'query_id=AAA&user=%7B%22id%22%3A2088114041%7D&hash=x',
  initDataUnsafe: { user: { id: 2088114041, first_name: 'Mehdi', username: 'mehdi' } },
  ready(){}, expand(){}, close(){}, setHeaderColor(){}, setBackgroundColor(){},
  HapticFeedback: { impactOccurred(){}, notificationOccurred(){}, selectionChanged(){} },
  showAlert(m, cb){ if(cb) cb(); }, showConfirm(m, cb){ cb && cb(true); }, openLink(){}, openTelegramLink(){},
  onEvent(){}, offEvent(){},
  MainButton:{ show(){}, hide(){}, setText(){}, onClick(){}, offClick(){}, enable(){}, disable(){}, showProgress(){}, hideProgress(){}, isVisible:false },
  BackButton:{ show(){}, hide(){}, onClick(){}, offClick(){}, isVisible:false },
  themeParams:{}, colorScheme:'dark', platform:'android', version:'7.0' }};
"""

INIT = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "tg_stub.js"), encoding="utf-8").read()

async def run(p, scenario, route_signals, route_content, route_lb, shot, after=None):
    browser = await p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"]) if CHROME else await p.chromium.launch(args=["--no-sandbox"])
    ctx = await browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                    is_mobile=True, has_touch=True)
    page = await ctx.new_page()
    await page.add_init_script(INIT)
    async def api(route):
        url = route.request.url
        if "/site/auth" in url: return await route.fulfill(json=SUPER)
        if "/site/session" in url: return await route.fulfill(json=SUPER)
        if "/site/signals" in url: return await route_signals(route)
        if "/site/content/" in url: return await route_content(route)
        if "/site/leaderboard" in url: return await route_lb(route)
        if "/site/client-log" in url: return await route.fulfill(json={"ok": True})
        return await route.fulfill(json={})
    await page.route("**/site/**", api)
    await page.route(lambda u: not u.startswith(f"http://localhost:{PORT}"), lambda r: r.abort())
    await page.goto(f"http://localhost:{PORT}/index.html", wait_until="domcontentloaded")
    await page.wait_for_timeout(2600)   # splash ~۲ثانیه
    info_after = None
    if after:
        info_after = await page.evaluate(after)
        await page.wait_for_timeout(900)
    await page.screenshot(path=f"{SHOTS}/{shot}.png")
    info = await page.evaluate("""() => {
      const btn = [...document.querySelectorAll('.btn')].find(b => b.offsetParent !== null);
      const inp = [...document.querySelectorAll('input:not([type=checkbox]):not([type=file]):not([type=hidden])')].find(i => i.offsetParent !== null);
      const meta = document.querySelector('meta[name=viewport]').content;
      return { btnHeight: btn ? Math.round(btn.getBoundingClientRect().height) : null,
               inputFontPx: inp ? parseFloat(getComputedStyle(inp).fontSize) : null,
               coarse: matchMedia('(pointer: coarse)').matches,
               zoomLocked: /user-scalable\\s*=\\s*no|maximum-scale/.test(meta),
               listText: [...document.querySelectorAll('#signalsFeedList,#academyFeedList,#leaderboardFeedList')].filter(e => e.offsetParent !== null).map(e => e.innerText).join(' ') };
    }""")
    if info_after is not None:
        info["after"] = info_after
    await browser.close()
    return info

async def main():
    async with async_playwright() as p:
        ok = lambda body: (lambda route: route.fulfill(json=body))
        fail = lambda route: route.abort()
        scenarios = [
          ("01_signals_ok", dict(route_signals=ok([SIG]), route_content=ok([]), route_lb=ok({"callers": [], "signal_givers": []}), after=None)),
          ("02_signals_network_error", dict(route_signals=fail, route_content=ok([]), route_lb=ok({"callers": [], "signal_givers": []}), after=None)),
          ("03_articles_network_error", dict(route_signals=ok([SIG]), route_content=fail, route_lb=ok({"callers": [], "signal_givers": []}), after="App.switchTab('academy')")),
          ("04_leaderboard_network_error", dict(route_signals=ok([SIG]), route_content=ok([]), route_lb=fail, after="App.switchTab('leaderboard')")),
          ("05_signal_form_network_error", dict(route_signals=lambda r: r.abort() if r.request.method == "POST" else r.fulfill(json=[SIG]), route_content=ok([]), route_lb=ok({"callers": [], "signal_givers": []}),
            after="(async()=>{Modals.openAddSignalModal(); document.getElementById('newCoin').value='$OFFLINE'; await Modals.submitNewSignal(); return {msg: document.getElementById('sigFormMsg').textContent, coinKept: document.getElementById('newCoin').value, btnBack: document.getElementById('btnSubmitSignal').disabled === false};})()")),
        ]
        results = {}
        for shot, kw in scenarios:
            info = await run(p, shot, kw["route_signals"], kw["route_content"], kw["route_lb"], shot, after=kw["after"])
            results[shot] = info
            print(f"== {shot} ==")
            print("  ", json.dumps({k: v for k, v in info.items() if k != "listText"}, ensure_ascii=False))
            print("   متن:", info["listText"][:150].replace("\n", " | "))
        json.dump(results, open(f"{SHOTS}/measurements.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

if __name__ == "__main__":
    asyncio.run(main())
