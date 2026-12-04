#!/usr/bin/env python3
"""CMS draft/publish lifecycle, immutable revisions, and API authorization tests."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

TMP = tempfile.TemporaryDirectory(prefix="memeland-cms-lifecycle-")
ADMIN_ID = 993000001
os.environ.setdefault("BOT_TOKEN", "123456:CMS-LIFECYCLE-TEST")
os.environ["ADMIN_IDS"] = str(ADMIN_ID)
os.environ["DB_FILE"] = str(Path(TMP.name) / "signals.db")
os.environ["SITE_DB_FILE"] = str(Path(TMP.name) / "site.db")
os.environ["NOTIFY_DB_FILE"] = str(Path(TMP.name) / "notify.db")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from signal_bot.site import content, db as site_db, routes
from signal_bot.services import announce


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


async def main_async() -> None:
    site_db.init_db()
    app = web.Application()
    routes.register(app)
    client = TestClient(TestServer(app))
    admin = {"is_admin": True, "is_super_admin": True, "telegram_id": ADMIN_ID}
    await client.start_server()
    try:
        with (
            patch.object(routes, "_feature_gate_response", return_value=None),
            patch.object(routes, "_require_admin", side_effect=lambda *args, **kwargs: admin
                         if args and args[0].headers.get("Authorization") == "Bearer cms-admin"
                         else None),
        ):
            admin_headers = {"Authorization": "Bearer cms-admin"}
            guest_headers = {}

            draft_resp = await client.post(
                "/site/content/articles",
                json={"title": "پیش‌نویس اول", "body": "متن اولیه", "status": "draft"},
                headers=admin_headers,
            )
            check("admin can create a draft", draft_resp.status == 200)
            draft = (await draft_resp.json())["item"]
            check("draft starts at version 1 and remains unpublished",
                  draft["status"] == "draft" and draft["version"] == 1 and not draft["published_at"])
            check("drafts cannot enter the article broadcast queue",
                  announce.announce_article(draft["id"])["status"] == "not-published")
            check("drafts cannot be marked as announced",
                  content.mark_announced(draft["id"]) is False)

            guest_create = await client.post(
                "/site/content/articles",
                json={"title": "غیرمجاز", "body": "نباید ذخیره شود", "status": "draft"},
                headers=guest_headers,
            )
            check("anonymous users cannot create drafts", guest_create.status == 403)

            public = await client.get("/site/content/articles", headers=guest_headers)
            public_items = await public.json()
            check("public list never exposes drafts", all(x["id"] != draft["id"] for x in public_items))

            admin_list = await client.get("/site/content/articles", headers=admin_headers)
            admin_items = await admin_list.json()
            check("admins can inspect drafts", any(x["id"] == draft["id"] for x in admin_items))
            check("admin content response cannot be cached",
                  "no-store" in admin_list.headers.get("Cache-Control", "").lower())

            stale = await client.patch(
                f"/site/content/articles/{draft['id']}",
                json={"title": "متن قدیمی", "body": "بدنه", "image": None, "expected_version": 0},
                headers=admin_headers,
            )
            check("invalid optimistic version is rejected", stale.status == 400)

            update = await client.patch(
                f"/site/content/articles/{draft['id']}",
                json={"title": "نسخه دوم", "body": "متن ویرایش‌شده", "image": None,
                      "expected_version": 1, "status": "draft"},
                headers=admin_headers,
            )
            updated = (await update.json())["item"]
            check("successful edit increments version", update.status == 200 and updated["version"] == 2)
            check("edit keeps draft unpublished", updated["status"] == "draft" and not updated["published_at"])

            conflict = await client.patch(
                f"/site/content/articles/{draft['id']}",
                json={"title": "ویرایش موازی", "body": "نباید بنویسد", "image": None,
                      "expected_version": 1},
                headers=admin_headers,
            )
            check("stale editor receives HTTP 409 without overwriting newer content",
                  conflict.status == 409 and content.get_item("articles", draft["id"])["title"] == "نسخه دوم")

            versions_resp = await client.get(
                f"/site/content/articles/{draft['id']}/versions", headers=admin_headers
            )
            versions = (await versions_resp.json())["items"]
            check("version history preserves both immutable snapshots",
                  versions_resp.status == 200 and [x["version"] for x in versions] == [2, 1]
                  and versions[1]["title"] == "پیش‌نویس اول")
            check("version history is never cached",
                  "no-store" in versions_resp.headers.get("Cache-Control", "").lower())
            guest_versions = await client.get(f"/site/content/articles/{draft['id']}/versions")
            check("version history is admin-only", guest_versions.status == 403)

            publish = await client.post(
                f"/site/content/articles/{draft['id']}/publish",
                json={"expected_version": 2},
                headers=admin_headers,
            )
            published = (await publish.json())["item"]
            check("explicit publish creates a new revision", publish.status == 200
                  and published["status"] == "published" and published["version"] == 3
                  and bool(published["published_at"]))
            public_after = await client.get("/site/content/articles")
            exposed = await public_after.json()
            check("published content becomes publicly visible", any(x["id"] == draft["id"] for x in exposed))

            check("legacy create calls still publish by default",
                  content.add_item("articles", "سازگاری", "متن")["status"] == "published")

            bad_status = await client.post(
                "/site/content/articles",
                json={"title": "نامعتبر", "body": "متن", "status": "hidden"},
                headers=admin_headers,
            )
            check("unknown lifecycle values are rejected", bad_status.status == 400)

            unknown = await client.patch(
                "/site/content/articles/999999",
                json={"title": "گم‌شده", "body": "متن", "expected_version": 1},
                headers=admin_headers,
            )
            check("updates do not create missing records", unknown.status == 404)

            integrity = site_db.get_db()
            try:
                result = integrity.execute("PRAGMA integrity_check").fetchone()[0]
                version_count = integrity.execute(
                    "SELECT COUNT(*) FROM content_versions WHERE content_id=?", (draft["id"],)
                ).fetchone()[0]
            finally:
                integrity.close()
            check("SQLite integrity and revision FK remain valid", result == "ok" and version_count == 3)
            content.init_table()
            repeated = content.list_versions("articles", draft["id"])
            check("schema upgrade is idempotent and does not duplicate revisions",
                  len(repeated) == 3)

        resources = [resource.canonical for resource in app.router.resources()]
        check("all lifecycle endpoints are registered",
              "/site/content/{key}/{item_id}" in resources
              and "/site/content/{key}/{item_id}/versions" in resources
              and "/site/content/{key}/{item_id}/publish" in resources)
    finally:
        await client.close()
        TMP.cleanup()


if __name__ == "__main__":
    asyncio.run(main_async())
