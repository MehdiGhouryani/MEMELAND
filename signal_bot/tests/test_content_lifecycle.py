#!/usr/bin/env python3
"""CMS draft/publish lifecycle, immutable revisions, and API authorization tests."""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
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
                json={"title": "پیش‌نویس اول", "body": "متن اولیه", "status": "draft",
                      "seo_description": "خلاصهٔ اولیه برای موتور جست‌وجو",
                      "image_alt": "تصویر نمودار مدیریت ریسک", "slug": "first-draft-article",
                      "author_name": "تیم تحریریه مم‌لند", "author_type": "Organization",
                      "sources": [{"label": "راهنمای ریسک", "url": "https://example.org/risk-guide"}],
                      "tags": ["مدیریت ریسک", "روان‌شناسی معامله‌گری"]},
                headers=admin_headers,
            )
            check("admin can create a draft", draft_resp.status == 200)
            draft = (await draft_resp.json())["item"]
            check("draft starts at version 1 and remains unpublished",
                  draft["status"] == "draft" and draft["version"] == 1 and not draft["published_at"])
            check("SEO description, image ALT and explicit slug are stored on new content",
                  draft["seo_description"] == "خلاصهٔ اولیه برای موتور جست‌وجو"
                  and draft["image_alt"] == "تصویر نمودار مدیریت ریسک"
                  and draft["slug"] == "first-draft-article"
                  and draft["author_name"] == "تیم تحریریه مم‌لند"
                  and draft["author_type"] == "Organization"
                  and draft["sources"] == [{"label": "راهنمای ریسک", "url": "https://example.org/risk-guide"}]
                  and draft["tags"] == ["مدیریت ریسک", "روان‌شناسی معامله‌گری"])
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

            rich_document = {
                "schema_version": 1,
                "blocks": [
                    {"type": "heading", "level": 2, "text": "اصول اولیه"},
                    {"type": "paragraph", "text": "متن آموزشی <script>alert('x')</script>"},
                    {"type": "quote", "text": "پیش از معامله برنامه داشته باش"},
                    {"type": "list", "ordered": False, "items": ["ریسک را محدود کن", "تصمیم‌ها را ثبت کن"]},
                    {"type": "faq", "question": "آیا حد ضرر ضروری است؟", "answer": "بله؛ ریسک هر معامله باید از قبل مشخص باشد."},
                ],
            }
            update = await client.patch(
                f"/site/content/articles/{draft['id']}",
                json={"title": "نسخه دوم", "body": "متن ویرایش‌شده", "document": rich_document,
                      "image": None, "expected_version": 1, "status": "draft",
                      "seo_description": "خلاصهٔ نسخهٔ دوم",
                      "image_alt": "نمودار به‌روزشدهٔ کنترل ریسک",
                      "slug": "revised-draft-article",
                      "author_name": "نویسندهٔ تأییدشده", "author_type": "Person",
                      "sources": [
                          {"label": "مقاله مرجع", "url": "https://example.net/reference"},
                          {"label": "مستند فنی", "url": "https://docs.example.com/spec"},
                      ],
                      "tags": ["مدیریت ریسک", "تحلیل تکنیکال"]},
                headers=admin_headers,
            )
            updated = (await update.json())["item"]
            check("successful edit increments version", update.status == 200 and updated["version"] == 2)
            check("structured document is normalized and projects to legacy plain text",
                  updated["document"] == rich_document and "ریسک را محدود کن" in updated["body"]
                  and "پرسش: آیا حد ضرر ضروری است؟" in updated["body"]
                  and "پاسخ: بله؛ ریسک هر معامله باید از قبل مشخص باشد." in updated["body"])
            check("editorial metadata and explicit slug are updated with the article revision",
                  updated["seo_description"] == "خلاصهٔ نسخهٔ دوم"
                  and updated["image_alt"] == "نمودار به‌روزشدهٔ کنترل ریسک"
                  and updated["slug"] == "revised-draft-article"
                  and updated["author_name"] == "نویسندهٔ تأییدشده"
                  and updated["author_type"] == "Person"
                  and len(updated["sources"]) == 2
                  and updated["tags"] == ["مدیریت ریسک", "تحلیل تکنیکال"])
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
            check("structured document including FAQ is retained in immutable version history",
                  versions[0]["document"] == rich_document and versions[0]["document"]["blocks"][-1] == {
                      "type": "faq", "question": "آیا حد ضرر ضروری است؟",
                      "answer": "بله؛ ریسک هر معامله باید از قبل مشخص باشد."
                  } and versions[1]["document"] is None)
            check("each immutable version retains its editorial metadata and slug",
                  versions[0]["seo_description"] == "خلاصهٔ نسخهٔ دوم"
                  and versions[0]["image_alt"] == "نمودار به‌روزشدهٔ کنترل ریسک"
                  and versions[0]["slug"] == "revised-draft-article"
                  and versions[1]["seo_description"] == "خلاصهٔ اولیه برای موتور جست‌وجو"
                  and versions[1]["image_alt"] == "تصویر نمودار مدیریت ریسک"
                  and versions[1]["slug"] == "first-draft-article"
                  and versions[0]["author_name"] == "نویسندهٔ تأییدشده"
                  and versions[0]["author_type"] == "Person"
                  and len(versions[0]["sources"]) == 2
                  and versions[1]["author_name"] == "تیم تحریریه مم‌لند"
                  and versions[1]["author_type"] == "Organization"
                  and versions[1]["sources"] == [{"label": "راهنمای ریسک", "url": "https://example.org/risk-guide"}]
                  and versions[0]["tags"] == ["مدیریت ریسک", "تحلیل تکنیکال"]
                  and versions[1]["tags"] == ["مدیریت ریسک", "روان‌شناسی معامله‌گری"])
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
            check("publishing keeps the structured document intact", published["document"] == rich_document)
            check("publishing preserves SEO metadata and the canonical slug",
                  published["seo_description"] == "خلاصهٔ نسخهٔ دوم"
                  and published["image_alt"] == "نمودار به‌روزشدهٔ کنترل ریسک"
                  and published["slug"] == "revised-draft-article"
                  and published["author_name"] == "نویسندهٔ تأییدشده"
                  and published["author_type"] == "Person"
                  and len(published["sources"]) == 2
                  and published["tags"] == ["مدیریت ریسک", "تحلیل تکنیکال"])
            public_after = await client.get("/site/content/articles")
            exposed = await public_after.json()
            check("published content becomes publicly visible", any(x["id"] == draft["id"] for x in exposed))

            legacy_created = content.add_item("articles", "سازگاری", "متن")
            check("legacy create calls still publish by default",
                  legacy_created["status"] == "published" and bool(legacy_created["slug"]))

            duplicate_one = content.add_item("articles", "عنوان مشابه", "متن اول", status="draft")
            duplicate_two = content.add_item("articles", "عنوان مشابه", "متن دوم", status="draft")
            check("duplicate titles receive unique deterministic slugs",
                  duplicate_one["slug"] == "عنوان-مشابه"
                  and duplicate_two["slug"] == "عنوان-مشابه-2")
            slug_conflict = await client.post(
                "/site/content/articles",
                json={"title": "تکرار نشانی", "body": "متن", "slug": "revised-draft-article"},
                headers=admin_headers,
            )
            check("explicit duplicate slugs are rejected",
                  slug_conflict.status == 400)
            slug_invalid = await client.post(
                "/site/content/articles",
                json={"title": "نشانی ناامن", "body": "متن", "slug": "../unsafe/path"},
                headers=admin_headers,
            )
            check("path separators in slugs are rejected",
                  slug_invalid.status == 400)

            legacy_metadata_item = content.add_item(
                "articles", "ویرایشگر قدیمی", "متن قبلی", status="draft",
                seo_description="توضیح باید حفظ شود", image_alt="ALT قبلی",
                author_name="نویسنده قبلی", author_type="Person",
                sources=[{"label": "مرجع قبلی", "url": "https://legacy.example/source"}],
                tags=["برچسب قبلی"],
            )
            legacy_patch = await client.patch(
                f"/site/content/articles/{legacy_metadata_item['id']}",
                json={"title": "ویرایشگر قدیمی", "body": "متن تازه",
                      "expected_version": 1, "status": "draft"},
                headers=admin_headers,
            )
            legacy_patch_item = (await legacy_patch.json())["item"]
            check("legacy PATCH requests preserve omitted SEO, ALT, author and source metadata",
                  legacy_patch.status == 200
                  and legacy_patch_item["seo_description"] == "توضیح باید حفظ شود"
                  and legacy_patch_item["image_alt"] == "ALT قبلی"
                  and legacy_patch_item["author_name"] == "نویسنده قبلی"
                  and legacy_patch_item["author_type"] == "Person"
                  and legacy_patch_item["sources"] == [
                      {"label": "مرجع قبلی", "url": "https://legacy.example/source"}
                  ]
                  and legacy_patch_item["tags"] == ["برچسب قبلی"])

            bad_status = await client.post(
                "/site/content/articles",
                json={"title": "نامعتبر", "body": "متن", "status": "hidden"},
                headers=admin_headers,
            )
            check("unknown lifecycle values are rejected", bad_status.status == 400)

            bad_document = await client.post(
                "/site/content/articles",
                json={"title": "سند نامعتبر", "document": {"schema_version": 1,
                      "blocks": [{"type": "raw_html", "html": "<script>alert(1)</script>"}]}},
                headers=admin_headers,
            )
            check("unknown or HTML-based document blocks are rejected", bad_document.status == 400)

            bad_faq = await client.post(
                "/site/content/articles",
                json={"title": "FAQ ناقص", "document": {"schema_version": 1,
                      "blocks": [{"type": "faq", "question": "پرسش بدون پاسخ", "answer": ""}]}},
                headers=admin_headers,
            )
            check("FAQ blocks without a non-empty answer are rejected", bad_faq.status == 400)

            empty_faq_question = await client.post(
                "/site/content/articles",
                json={"title": "FAQ بدون پرسش", "document": {"schema_version": 1,
                      "blocks": [{"type": "faq", "question": " ", "answer": "پاسخ معتبر"}]}},
                headers=admin_headers,
            )
            check("FAQ blocks without a non-empty question are rejected",
                  empty_faq_question.status == 400)

            oversized_faq_question = await client.post(
                "/site/content/articles",
                json={"title": "پرسش طولانی", "document": {"schema_version": 1,
                      "blocks": [{"type": "faq", "question": "پ" * 501, "answer": "پاسخ"}]}},
                headers=admin_headers,
            )
            check("FAQ questions above 500 characters are rejected",
                  oversized_faq_question.status == 400)

            bad_metadata = await client.post(
                "/site/content/articles",
                json={"title": "متادیتای طولانی", "body": "متن",
                      "seo_description": "x" * 301},
                headers=admin_headers,
            )
            check("SEO metadata above the 300-character limit is rejected",
                  bad_metadata.status == 400)

            bad_sources = await client.post(
                "/site/content/articles",
                json={"title": "منبع ناامن", "body": "متن",
                      "sources": [{"label": "مقصد ناامن", "url": "javascript:alert(1)"}]},
                headers=admin_headers,
            )
            check("non-HTTPS source URLs are rejected", bad_sources.status == 400)

            duplicate_normalized_sources = await client.post(
                "/site/content/articles",
                json={"title": "منابع تکراری", "body": "متن",
                      "sources": [
                          {"label": "مرجع اول", "url": "https://EXAMPLE.org"},
                          {"label": "مرجع دوم", "url": "https://example.org/"},
                      ]},
                headers=admin_headers,
            )
            check("URLs that normalize to the same HTTPS address are rejected",
                  duplicate_normalized_sources.status == 400)

            credential_source = await client.post(
                "/site/content/articles",
                json={"title": "منبع با اعتبارنامه", "body": "متن",
                      "sources": [{"label": "مرجع", "url": "https://user:pass@example.org/"}]},
                headers=admin_headers,
            )
            check("source URLs containing embedded credentials are rejected",
                  credential_source.status == 400)

            too_many_sources = await client.post(
                "/site/content/articles",
                json={"title": "منابع زیاد", "body": "متن",
                      "sources": [{"label": f"منبع {i}", "url": f"https://source-{i}.example"} for i in range(11)]},
                headers=admin_headers,
            )
            check("more than ten sources are rejected", too_many_sources.status == 400)

            bad_tags = await client.post(
                "/site/content/articles",
                json={"title": "برچسب نامعتبر", "body": "متن",
                      "tags": ["مدیریت ریسک", "../unsafe"]},
                headers=admin_headers,
            )
            check("unsafe tag punctuation is rejected", bad_tags.status == 400)

            duplicate_tags = await client.post(
                "/site/content/articles",
                json={"title": "برچسب تکراری", "body": "متن",
                      "tags": ["مدیریت ریسک", "مدیریت  ریسک"]},
                headers=admin_headers,
            )
            check("normalized duplicate tags are rejected", duplicate_tags.status == 400)

            too_many_tags = await client.post(
                "/site/content/articles",
                json={"title": "برچسب زیاد", "body": "متن",
                      "tags": [f"موضوع {i}" for i in range(9)]},
                headers=admin_headers,
            )
            check("more than eight tags are rejected", too_many_tags.status == 400)

            long_tag = await client.post(
                "/site/content/articles",
                json={"title": "برچسب طولانی", "body": "متن",
                      "tags": ["الف" * 41]},
                headers=admin_headers,
            )
            check("tags above 40 characters are rejected", long_tag.status == 400)

            invalid_author = await client.post(
                "/site/content/articles",
                json={"title": "نویسنده نامعتبر", "body": "متن",
                      "author_name": "نام", "author_type": "UnknownType"},
                headers=admin_headers,
            )
            check("unknown author schema types are rejected", invalid_author.status == 400)

            long_author = await client.post(
                "/site/content/articles",
                json={"title": "نام نویسنده طولانی", "body": "متن",
                      "author_name": "ن" * 121, "author_type": "Person"},
                headers=admin_headers,
            )
            check("author names above 120 characters are rejected", long_author.status == 400)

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
            check("legacy rows are assigned stable readable slugs during migration",
                  all(item.get("slug") for item in content.list_items("articles", include_unpublished=True)))

            legacy_conn = sqlite3.connect(":memory:")
            try:
                legacy_conn.execute("""CREATE TABLE content_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, title TEXT NOT NULL,
                    body TEXT NOT NULL, image TEXT, created_at TEXT NOT NULL, created_label TEXT,
                    announced_at TEXT, status TEXT NOT NULL DEFAULT 'published',
                    version INTEGER NOT NULL DEFAULT 1, updated_at TEXT, published_at TEXT
                )""")
                legacy_conn.execute("""CREATE TABLE content_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, content_id INTEGER NOT NULL,
                    content_key TEXT NOT NULL, version INTEGER NOT NULL, title TEXT NOT NULL,
                    body TEXT NOT NULL, image TEXT, status TEXT NOT NULL, changed_by INTEGER,
                    change_reason TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(content_id, version)
                )""")
                legacy_conn.execute(
                    "INSERT INTO content_items(key,title,body,image,created_at,created_label,announced_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    ("articles", "مقاله قدیمی برای مهاجرت", "متن قدیمی", None,
                     "2026-01-01T00:00:00+00:00", "۱۴۰۴/۱۰/۱۱", None),
                )
                content.init_table(legacy_conn)
                item_columns = {row[1] for row in legacy_conn.execute("PRAGMA table_info(content_items)")}
                version_columns = {row[1] for row in legacy_conn.execute("PRAGMA table_info(content_versions)")}
                check("existing databases gain document and editorial metadata columns without table recreation",
                      {"document_json", "seo_description", "image_alt", "slug",
                       "author_name", "author_type", "sources_json", "tags_json"}.issubset(item_columns)
                      and {"document_json", "seo_description", "image_alt", "slug",
                           "author_name", "author_type", "sources_json", "tags_json"}.issubset(version_columns))
                migrated_item = legacy_conn.execute(
                    "SELECT id, slug FROM content_items WHERE title=?",
                    ("مقاله قدیمی برای مهاجرت",),
                ).fetchone()
                migrated_version = legacy_conn.execute(
                    "SELECT slug, tags_json FROM content_versions WHERE content_id=? AND version=1",
                    (migrated_item[0],),
                ).fetchone()
                migrated_tags = legacy_conn.execute(
                    "SELECT tags_json FROM content_items WHERE id=?", (migrated_item[0],)
                ).fetchone()
                check("existing articles receive slugs and empty tag defaults in item and revision",
                      migrated_item[1] == "مقاله-قدیمی-برای-مهاجرت"
                      and migrated_version[0] == migrated_item[1]
                      and migrated_version[1] == "[]"
                      and migrated_tags[0] == "[]")
            finally:
                legacy_conn.close()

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
