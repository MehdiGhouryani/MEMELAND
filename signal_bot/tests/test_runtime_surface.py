#!/usr/bin/env python3
"""Retired HTTP features cannot be reached in the running bot."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

with tempfile.TemporaryDirectory(prefix="memeland-runtime-") as tmp:
    os.environ.update(
        BOT_TOKEN="123456:LOCAL-RUNTIME",
        ADMIN_IDS="990001",
        NOWPAYMENTS_IPN_SECRET="test-secret",
        DB_FILE=str(Path(tmp) / "bot.db"),
        SITE_DB_FILE=str(Path(tmp) / "legacy.db"),
        NOTIFY_DB_FILE=str(Path(tmp) / "notify.db"),
    )
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from signal_bot.web.ipn_server import create_web_app

    assert "signal_bot.site.routes" not in sys.modules, "runtime must not import retired API"
    assert "signal_bot.site.content" not in sys.modules, "runtime must not import retired CMS"

    async def check():
        app = create_web_app(None)
        routes = {route.resource.canonical for route in app.router.routes()}
        assert routes == {"/", "/healthz", "/static/uploads/{filename}"}, routes
        async with TestClient(TestServer(app)) as client:
            response = await client.get("/")
            assert response.status == 410
            assert "no-store" in response.headers["Cache-Control"]
            for path in (
                "/site/leaderboard", "/site/content/articles",
                "/site/staff", "/site/vip", "/site/signals", "/site/session",
                "/academy", "/static/js/app.js", "/webapp-auth",
                "/nowpayments-ipn",
            ):
                assert (await client.get(path)).status == 404, path
                assert (await client.post(path, json={})).status == 404, path
        print("PASS: runtime serves only health, retirement response and transitional media")

    asyncio.run(check())
