#!/usr/bin/env python3
"""Server-side tests for public web feature snapshots and navigation API gates."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

TMP = tempfile.TemporaryDirectory(prefix="memeland-web-feature-gates-")
ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("BOT_TOKEN", "123456:WEB-FEATURE-GATE-TEST")
os.environ["ADMIN_IDS"] = "992000001"
os.environ["SITE_DB_FILE"] = str(Path(TMP.name) / "site.db")
os.environ["DB_FILE"] = str(Path(TMP.name) / "signals.db")
sys.path.insert(0, str(ROOT))

from aiohttp import web
from signal_bot.site import db as site_db
from signal_bot.site import feature_controls
from signal_bot.site import routes


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


async def main_async() -> None:
    original_get_feature_state = feature_controls.get_feature_state
    try:
        site_db.init_db()

        public = await routes.handle_features_public(SimpleNamespace())
        public_body = json.loads(public.text)
        public_features = public_body.get("features") or {}
        expected = {
            "web.nav.signals",
            "web.nav.leaderboard",
            "web.nav.academy",
            "web.nav.profile",
        }
        check("snapshot عمومی فقط چهار کلید ناوبری وب را منتشر می‌کند",
              set(public_features) == expected)
        check("snapshot عمومی هیچ کلید بات/ادمین را افشا نمی‌کند",
              not any(key.startswith(("bot.", "web.admin.")) for key in public_features))
        check("snapshot عمومی وضعیت نمایش و اجرا را جداگانه می‌دهد",
              all(
                  set(value) == {"visible", "enabled"}
                  and isinstance(value["visible"], bool)
                  and isinstance(value["enabled"], bool)
                  for value in public_features.values()
              ))
        check("snapshot عمومی با Cache-Control no-store پاسخ می‌دهد",
              public.headers.get("Cache-Control") == "no-store")

        feature_controls.update_feature_control(
            "web.nav.signals", visible=False,
            updated_by=992000001, expected_version=0,
        )
        hidden_but_enabled = routes._feature_gate_response("web.nav.signals")
        check("مخفی‌بودن تب به‌تنهایی API را مسدود نمی‌کند",
              hidden_but_enabled is None)

        # Disabled feature: all public read entrypoints must stop before touching data.
        feature_controls.update_feature_control(
            "web.nav.signals", enabled=False,
            updated_by=992000001, expected_version=1,
        )
        feature_controls.update_feature_control(
            "web.nav.leaderboard", enabled=False,
            updated_by=992000001, expected_version=0,
        )
        feature_controls.update_feature_control(
            "web.nav.academy", enabled=False,
            updated_by=992000001, expected_version=0,
        )

        disabled_getters = (
            ("signals feed", lambda: routes.handle_signals_get(SimpleNamespace())),
            ("leaderboard", lambda: routes.handle_leaderboard(SimpleNamespace())),
            ("academy content", lambda: routes.handle_content_get(
                SimpleNamespace(match_info={"key": "articles"})
            )),
        )
        for name, call in disabled_getters:
            response = await call()
            check(f"درخواست مستقیم {name} هنگام غیرفعال‌بودن رد می‌شود",
                  response.status == 404)

        previous_state_reader = feature_controls.get_feature_state
        previous_list_reader = feature_controls.list_features
        def unavailable(_key, _audience="all"):
            raise feature_controls.FeatureControlUnavailable("offline")
        def unavailable_list(_audience="all"):
            raise feature_controls.FeatureControlUnavailable("offline")
        feature_controls.get_feature_state = unavailable
        feature_controls.list_features = unavailable_list
        try:
            blocked = routes._feature_gate_response("web.nav.signals")
            check("اختلال دیتابیس به‌جای بازکردن دسترسی، پاسخ ۵۰۳ می‌دهد",
                  blocked is not None and blocked.status == 503)
            public_unavailable = await routes.handle_features_public(SimpleNamespace())
            check("snapshot عمومی هنگام اختلال دیتابیس fail-closed است",
                  public_unavailable.status == 503)
        finally:
            feature_controls.get_feature_state = previous_state_reader
            feature_controls.list_features = previous_list_reader

        # Route registration: the public snapshot must be reachable at its exact path.
        app = web.Application()
        routes.register(app)
        resources = [resource.canonical for resource in app.router.resources()]
        check("مسیر GET عمومی snapshot در aiohttp ثبت شده است",
              "/site/features/public" in resources)
    finally:
        feature_controls.get_feature_state = original_get_feature_state
        TMP.cleanup()


def main() -> None:
    import asyncio
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
