#!/usr/bin/env python3
"""Public academy HTML, robots/sitemap, draft exclusion, and XSS tests."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

TMP = tempfile.TemporaryDirectory(prefix="memeland-public-seo-")
ADMIN_ID = 993000099
os.environ.setdefault("BOT_TOKEN", "123456:PUBLIC-SEO-TEST")
os.environ["ADMIN_IDS"] = str(ADMIN_ID)
os.environ["DB_FILE"] = str(Path(TMP.name) / "signals.db")
os.environ["SITE_DB_FILE"] = str(Path(TMP.name) / "site.db")
os.environ["NOTIFY_DB_FILE"] = str(Path(TMP.name) / "notify.db")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from signal_bot.config import settings
from signal_bot.site import content, db as site_db, routes


def check(name: str, condition: bool) -> None:
    if not condition:
        raise AssertionError(name)
    print(f"PASS: {name}")


async def main_async() -> None:
    site_db.init_db()
    content.init_table()
    article = content.add_item(
        "articles",
        "راهنمای مدیریت ریسک",
        "",
        image="https://cdn.example.test/articles/risk-cover.webp",
        seo_description="راهنمای عملی مدیریت ریسک برای معامله‌گران؛ شامل حد ضرر و اندازه موقعیت.",
        image_alt="نمودار نمونهٔ مدیریت ریسک و تعیین حد ضرر",
        slug="old-article-slug",
        tags=["مدیریت ریسک", "روان‌شناسی معامله‌گری"],
        author_name="تیم مم‌لند <script>alert('author')</script>",
        author_type="Organization",
        sources=[
            {"label": "راهنمای معتبر ریسک", "url": "https://example.org/risk"},
            {"label": "مقاله مرجع <img src=x onerror=alert(1)>", "url": "https://research.example.net/report"},
        ],
        document={
            "schema_version": 1,
            "blocks": [
                {"type": "heading", "level": 2, "text": "اصل اول"},
                {"type": "paragraph", "text": "متن امن <script>alert('x')</script>"},
                {"type": "quote", "text": "اول از سرمایه محافظت کن"},
                {"type": "list", "ordered": False, "items": ["حد ضرر مشخص", "اندازه موقعیت محدود"]},
                {"type": "faq", "question": "آیا تعیین حد ضرر ضروری است؟",
                 "answer": "بله؛ ریسک معامله باید قبل از ورود مشخص باشد <script>alert('faq')</script>."},
            ],
        },
    )
    article = content.update_item(
        "articles", article["id"], article["title"], article["body"], article["image"],
        expected_version=1, document=article["document"],
        seo_description=article["seo_description"], image_alt=article["image_alt"],
        slug="new-article-slug",
    )
    draft = content.add_item(
        "articles", "مقاله محرمانه", "این متن نباید عمومی شود", status="draft"
    )

    app = web.Application()
    routes.register(app)
    client = TestClient(TestServer(app))
    await client.start_server()
    try:
        with (
            patch.object(settings, "SITE_URL", "https://www.memeland.example"),
            patch("signal_bot.site.seo.feature_controls.is_enabled", return_value=True),
        ):
            root = await client.get("/")
            root_html = await root.text()
            check("app shell has a descriptive title and Persian description",
                  "MEMELAND Hub | سیگنال‌ها و آکادمی" in root_html
                  and 'name="description"' in root_html)
            check("app shell injects canonical URL and WebSite JSON-LD from SITE_URL",
                  '<link rel="canonical" href="https://www.memeland.example/">' in root_html
                  and '"@type":"WebSite"' in root_html
                  and "<!-- SEO_HEAD_TAGS -->" not in root_html)
            check("app shell advertises the public academy Atom feed",
                  'type="application/atom+xml"' in root_html
                  and 'href="https://www.memeland.example/academy/feed.xml"' in root_html)

            academy = await client.get("/academy")
            academy_html = await academy.text()
            check("academy listing returns indexable server-rendered HTML",
                  academy.status == 200 and '<html lang="fa" dir="rtl">' in academy_html)
            article_path = f"/academy/articles/{article['id']}/{quote(article['slug'], safe='-')}"
            check("academy listing exposes the readable canonical article URL",
                  f'href="{article_path}"' in academy_html)
            check("academy listing has a canonical URL",
                  '<link rel="canonical" href="https://www.memeland.example/academy">' in academy_html)
            check("academy page has CollectionPage structured data",
                  '"@type":"CollectionPage"' in academy_html)
            check("academy page advertises its Atom feed",
                  'type="application/atom+xml"' in academy_html
                  and 'href="/academy/feed.xml"' in academy_html)

            feed = await client.get("/academy/feed.xml")
            feed_text = await feed.text()
            atom = ET.fromstring(feed_text)
            atom_ns = {"atom": "http://www.w3.org/2005/Atom"}
            atom_entries = atom.findall("atom:entry", atom_ns)
            check("Atom endpoint returns well-formed Atom 1.0 XML",
                  feed.status == 200 and feed.content_type == "application/atom+xml"
                  and atom.tag == "{http://www.w3.org/2005/Atom}feed")
            check("Atom feed contains only the published article with canonical ID and URL",
                  len(atom_entries) == 1
                  and atom_entries[0].findtext("atom:id", namespaces=atom_ns)
                      == f"https://www.memeland.example{article_path}"
                  and atom_entries[0].find("atom:link", atom_ns).get("href")
                      == f"https://www.memeland.example{article_path}")
            check("Atom entry contains title, real timestamps, author, summary and topic categories",
                  atom_entries[0].findtext("atom:title", namespaces=atom_ns) == article["title"]
                  and atom_entries[0].findtext("atom:updated", namespaces=atom_ns)
                  and atom_entries[0].findtext("atom:published", namespaces=atom_ns)
                  and atom_entries[0].findtext("atom:author/atom:name", namespaces=atom_ns)
                      == article["author_name"]
                  and "مدیریت ریسک" in atom_entries[0].findtext("atom:summary", namespaces=atom_ns)
                  and {category.get("term") for category in atom_entries[0].findall("atom:category", atom_ns)}
                      == {"مدیریت ریسک", "روان‌شناسی معامله‌گری"})
            atom_content = atom_entries[0].findtext("atom:content", namespaces=atom_ns) or ""
            check("Atom HTML content retains visible FAQ and escaped user markup",
                  '<details class="article-faq">' in atom_content
                  and '&lt;script&gt;' in atom_content
                  and "<script>alert('x')</script>" not in atom_content)
            check("Atom feed does not include draft articles",
                  all(draft["title"] != entry.findtext("atom:title", namespaces=atom_ns)
                      for entry in atom_entries))

            related = content.add_item(
                "articles", "راهنمای تعیین حد ضرر", "چگونه حد ضرر تعیین کنیم؟",
                seo_description="روش‌های تعیین حد ضرر و مدیریت ریسک.",
                tags=["مدیریت ریسک"],
            )
            unrelated = content.add_item(
                "articles", "راهنمای بازارهای دیگر", "موضوعی مستقل",
                tags=["بازارهای دیگر"],
            )
            page = await client.get(article_path)
            page_html = await page.text()
            legacy_page = await client.get(
                f"/academy/articles/{article['id']}", allow_redirects=False
            )
            previous_slug = await client.get(
                f"/academy/articles/{article['id']}/old-article-slug", allow_redirects=False
            )
            check("published article is available at its readable URL",
                  page.status == 200 and f'<h1>{article["title"]}</h1>' in page_html)
            check("legacy numeric article URLs permanently redirect to the readable URL",
                  legacy_page.status == 301 and legacy_page.headers.get("Location") == article_path)
            check("an old slug permanently redirects to the current canonical slug",
                  previous_slug.status == 301 and previous_slug.headers.get("Location") == article_path)
            check("article contains canonical, Open Graph and Twitter metadata",
                  f'https://www.memeland.example{article_path}' in page_html
                  and 'property="og:title"' in page_html
                  and 'name="twitter:card"' in page_html)
            check("article topic tags are visible and included in BlogPosting keywords",
                  '<ul class="article-tags" aria-label="برچسب‌های موضوعی">' in page_html
                  and '<span class="article-tag">مدیریت ریسک</span>' in page_html
                  and '"keywords":["مدیریت ریسک","روان‌شناسی معامله‌گری"]' in page_html)
            related_path = f"/academy/articles/{related['id']}/{quote(related['slug'], safe='-')}"
            unrelated_path = f"/academy/articles/{unrelated['id']}/{quote(unrelated['slug'], safe='-')}"
            related_section_start = page_html.find('<section class="related-articles"')
            related_section_end = page_html.find("</section>", related_section_start)
            related_section = page_html[related_section_start:related_section_end] if related_section_start >= 0 else ""
            check("related articles are linked by shared tags and unrelated articles are excluded",
                  f'href="{related_path}"' in related_section
                  and related["title"] in related_section
                  and unrelated_path not in related_section
                  and unrelated["title"] not in related_section)
            check("custom SEO description is used instead of body excerpt",
                  'name="description" content="راهنمای عملی مدیریت ریسک برای معامله‌گران؛ شامل حد ضرر و اندازه موقعیت."' in page_html
                  and '"description":"راهنمای عملی مدیریت ریسک برای معامله‌گران؛ شامل حد ضرر و اندازه موقعیت."' in page_html)
            check("custom image ALT is used in social metadata and visible image",
                  'property="og:image:alt" content="نمودار نمونهٔ مدیریت ریسک و تعیین حد ضرر"' in page_html
                  and 'name="twitter:image:alt" content="نمودار نمونهٔ مدیریت ریسک و تعیین حد ضرر"' in page_html
                  and 'alt="نمودار نمونهٔ مدیریت ریسک و تعیین حد ضرر"' in page_html)
            check("article JSON-LD contains BlogPosting and publication dates",
                  '"@type":"BlogPosting"' in page_html
                  and '"datePublished":' in page_html
                  and '"dateModified":' in page_html)
            check("structured article blocks render as semantic HTML",
                  "<h2>اصل اول</h2>" in page_html
                  and "<blockquote>" in page_html
                  and "<ul>" in page_html)
            check("FAQ is visible as native disclosure content and safely escaped",
                  '<details class="article-faq">' in page_html
                  and "<summary>آیا تعیین حد ضرر ضروری است؟</summary>" in page_html
                  and "بله؛ ریسک معامله باید قبل از ورود مشخص باشد &lt;script&gt;" in page_html
                  and "<script>alert('faq')</script>" not in page_html)
            check("editorial FAQ does not emit FAQPage structured data",
                  '"@type":"FAQPage"' not in page_html and "FAQPage" not in page_html)
            check("article body text is escaped and cannot inject a script element",
                  "&lt;script&gt;" in page_html and "<script>alert('x')</script>" not in page_html)
            check("admin-provided author is visible and represented in BlogPosting schema",
                  'نویسنده: <span>تیم مم‌لند &lt;script&gt;alert(&#x27;author&#x27;)&lt;/script&gt;</span>' in page_html
                  and '"author":{"@type":"Organization","name":' in page_html
                  and r'\u003cscript\u003e' in page_html)
            check("HTTPS sources are visible and safely escaped in HTML and JSON-LD",
                  'href="https://example.org/risk"' in page_html
                  and 'راهنمای معتبر ریسک' in page_html
                  and 'مقاله مرجع &lt;img' in page_html
                  and '"citation":[' in page_html
                  and '"url":"https://research.example.net/report"' in page_html
                  and '<img src=x onerror=alert(1)>' not in page_html)
            check("article uses only an HTTPS image URL in social metadata",
                  'content="https://cdn.example.test/articles/risk-cover.webp"' in page_html)

            hidden_draft = await client.get(
                f"/academy/articles/{draft['id']}/{quote(draft['slug'], safe='-')}"
            )
            check("draft article returns HTTP 404", hidden_draft.status == 404)
            oversized_id = await client.get("/academy/articles/9223372036854775808")
            check("article IDs outside SQLite integer range return 404",
                  oversized_id.status == 404)

            sitemap = await client.get("/sitemap.xml")
            sitemap_xml = await sitemap.text()
            check("sitemap returns XML with absolute canonical URLs",
                  sitemap.status == 200 and "https://www.memeland.example/academy" in sitemap_xml)
            check("sitemap includes only the encoded canonical article URL",
                  f"https://www.memeland.example{article_path}" in sitemap_xml
                  and f"/academy/articles/{article['id']}</loc>" not in sitemap_xml
                  and f"/academy/articles/{draft['id']}" not in sitemap_xml)

            robots = await client.get("/robots.txt")
            robots_text = await robots.text()
            check("robots.txt disallows API surfaces and points to sitemap",
                  robots.status == 200 and "Disallow: /site/" in robots_text
                  and "Sitemap: https://www.memeland.example/sitemap.xml" in robots_text)

        with patch.object(settings, "SITE_URL", ""):
            no_host_sitemap = await client.get("/sitemap.xml")
            no_host_xml = await no_host_sitemap.text()
            check("sitemap stays healthy but emits no URLs when SITE_URL is absent",
                  no_host_sitemap.status == 200 and "<urlset" in no_host_xml
                  and "<loc>" not in no_host_xml
                  and no_host_sitemap.headers.get("X-Robots-Tag") == "noindex")
            no_host_feed = await client.get("/academy/feed.xml")
            no_host_atom = ET.fromstring(await no_host_feed.text())
            no_host_atom_text = await no_host_feed.text()
            check("Atom feed remains valid without SITE_URL and never derives a fake host",
                  no_host_feed.status == 200
                  and no_host_atom.findtext("atom:id", namespaces=atom_ns)
                      == "urn:memeland:feed:academy"
                  and "www.memeland.example" not in no_host_atom_text
                  and all(entry.find("atom:link", atom_ns) is None
                          for entry in no_host_atom.findall("atom:entry", atom_ns)))

        with patch("signal_bot.site.seo.feature_controls.is_enabled", return_value=False):
            disabled_page = await client.get(article_path)
            disabled_sitemap = await client.get("/sitemap.xml")
            disabled_listing = await client.get("/academy")
            disabled_feed = await client.get("/academy/feed.xml")
            sitemap_xml = await disabled_sitemap.text()
            check("disabled academy feature hides public article, listing and Atom feed",
                  disabled_page.status == 404 and disabled_listing.status == 404
                  and disabled_feed.status == 404)
            check("disabled academy does not publish academy URLs in sitemap",
                  disabled_sitemap.status == 200 and "/academy" not in sitemap_xml)
    finally:
        await client.close()
        TMP.cleanup()


if __name__ == "__main__":
    asyncio.run(main_async())
