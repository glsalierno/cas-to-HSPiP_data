"""Browser smoke tests for the GitHub Pages site (Playwright, Chromium only).

Catches broken pages before a visitor does:
  * every page reachable from the landing page loads (HTTP 200)
  * no console errors, uncaught JavaScript errors, or failed/404 requests
  * <title> and <h1> are present on the landing page
  * images, logos, favicons and the og:image load
  * internal links and #anchors resolve
  * copy buttons put the code block on the clipboard
  * at 390 px wide (phone) no page scrolls sideways
  * no "TURI . UMass Lowell" affiliation line, and the footer links to GitHub

Local mode (default): SITE_DIR points at the folder that is published
(for example _site after "python site/build_site.py"). It is served on
127.0.0.1 by a small static server.
Live mode: set SITE_BASE_URL=https://glsalierno.github.io/<repo>/ to test the
deployed site instead.

Known bugs: SITE_SMOKE_KNOWN_BROKEN lists comma-separated page paths (relative
to the site root) with a known, reported bug. Failures found only on those
pages are reported as xfail, so the bug stays visible without hiding others.

Run:  SITE_DIR=_site python -m pytest browser_smoke -v
"""

from __future__ import annotations

import functools
import os
import re
import threading
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urldefrag, urljoin, urlparse

import pytest

SITE_DIR = os.environ.get("SITE_DIR", "_site")
SITE_BASE_URL = os.environ.get("SITE_BASE_URL", "").strip()
KNOWN_BROKEN = {p.strip().lstrip("/") for p in os.environ.get("SITE_SMOKE_KNOWN_BROKEN", "").split(",") if p.strip()}
KNOWN_BROKEN_REASON = os.environ.get("SITE_SMOKE_KNOWN_BROKEN_REASON", "known bug, reported separately")
MOBILE_WIDTH = 390
MAX_PAGES = 40
AFFILIATION = re.compile("TURI\\s*(?:\u00b7|\u2022|&middot;|&#183;|&#x0*b7;)\\s*UMass", re.IGNORECASE)
SKIP_SCHEMES = ("mailto:", "tel:", "javascript:", "data:", "blob:")


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="session")
def base_url():
    if SITE_BASE_URL:
        yield SITE_BASE_URL if SITE_BASE_URL.endswith("/") else SITE_BASE_URL + "/"
        return
    root = Path(SITE_DIR).resolve()
    if not (root / "index.html").is_file():
        pytest.fail(f"SITE_DIR {SITE_DIR!r} has no index.html; build the site first")
    handler = functools.partial(_QuietHandler, directory=str(root))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {**browser_context_args, "viewport": {"width": 1280, "height": 900}}


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, _tag, attrs):
        a = dict(attrs)
        for key in ("href", "src"):
            if a.get(key):
                self.links.append(a[key])
        if a.get("srcset"):
            for part in a["srcset"].split(","):
                url = part.strip().split(" ")[0]
                if url:
                    self.links.append(url)


def _same_site(url: str, base: str) -> bool:
    p, b = urlparse(url), urlparse(base)
    return p.scheme in ("http", "https") and p.netloc == b.netloc and p.path.startswith(b.path)


def _rel(url: str, base: str) -> str:
    path = urlparse(url).path[len(urlparse(base).path) :]
    return unquote(path) or "index.html"


def _known(url: str, base: str) -> bool:
    return _rel(url, base) in KNOWN_BROKEN


def _fetch(request, url: str):
    try:
        return request.get(url, timeout=30000)
    except Exception as exc:  # noqa: BLE001 - network error
        return exc


@pytest.fixture(scope="session")
def crawl(base_url, playwright):
    """Collect every HTML page linked from the landing page (same site only)."""
    request = playwright.request.new_context()
    pages: dict[str, dict] = {}
    assets: dict[str, str] = {}
    queue = [base_url]
    seen = {base_url}
    while queue and len(pages) < MAX_PAGES:
        url = queue.pop(0)
        resp = _fetch(request, url)
        if isinstance(resp, Exception):
            pages[url] = {"status": str(resp), "links": []}
            continue
        ctype = resp.headers.get("content-type", "")
        if resp.status != 200 or "html" not in ctype:
            pages[url] = {"status": resp.status, "links": []}
            continue
        parser = _LinkParser()
        parser.feed(resp.text())
        links = []
        for raw in parser.links:
            raw = raw.strip()
            if not raw or raw.startswith(SKIP_SCHEMES):
                continue
            if raw.startswith("#"):
                links.append(("anchor", raw[1:], url))
                continue
            target, frag = urldefrag(urljoin(url, raw))
            if not _same_site(target, base_url):
                continue
            links.append(("url", frag, target))
            path = urlparse(target).path
            # The hub is served at the domain root, so other project sites share
            # its origin. Only follow pages that belong to this site itself;
            # links into other project sites are still checked for HTTP 200.
            own = True
            if urlparse(base_url).path == "/":
                own = "/" not in path.strip("/")
            if path.endswith(("/", ".html")) and own:
                if target not in seen:
                    seen.add(target)
                    queue.append(target)
            else:
                assets[target] = url
        pages[url] = {"status": 200, "links": links}
    request.dispose()
    return {"pages": pages, "assets": assets}


def _load(page, url) -> list[str]:
    problems: list[str] = []
    origin = urlparse(url).netloc

    def on_console(msg):
        if msg.type == "error":
            problems.append(f"console error: {msg.text[:200]}")

    def on_pageerror(err):
        problems.append(f"uncaught JavaScript error: {str(err)[:200]}")

    def on_response(resp):
        if resp.status >= 400:
            problems.append(f"HTTP {resp.status}: {resp.url}")

    def on_failed(req):
        failure = req.failure or ""
        if "ERR_ABORTED" in failure and urlparse(req.url).netloc != origin:
            return
        problems.append(f"request failed: {req.url} ({failure})")

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    page.on("response", on_response)
    page.on("requestfailed", on_failed)
    resp = page.goto(url, wait_until="load", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:  # noqa: BLE001, S110 - networkidle is best effort
        pass
    if resp is None or resp.status != 200:
        problems.append(f"page status {resp.status if resp else 'no response'}")
    return problems


def _scroll_through(page):
    page.evaluate(
        """async () => {
            const step = Math.max(300, window.innerHeight * 0.8);
            for (let y = 0; y < document.body.scrollHeight; y += step) {
                window.scrollTo(0, y);
                await new Promise(r => setTimeout(r, 80));
            }
            window.scrollTo(0, 0);
        }"""
    )
    page.wait_for_timeout(500)


def _report(failures, expected):
    assert not failures, "\n".join(failures)
    if expected:
        pytest.xfail(f"{KNOWN_BROKEN_REASON}: " + " | ".join(expected)[:800])


def test_landing_page_loads_cleanly(page, base_url):
    problems = _load(page, base_url)
    h1 = page.locator("h1")
    if not page.title().strip():
        problems.append("missing <title>")
    if h1.count() == 0 or not (h1.first.text_content() or "").strip():
        problems.append("missing <h1>")
    assert not problems, "\n".join(problems)


def test_linked_pages_load_cleanly(page, base_url, crawl):
    failures, expected = [], []
    for url, info in crawl["pages"].items():
        if url == base_url:
            continue
        if info["status"] != 200:
            problems = [f"status {info['status']}"]
        else:
            problems = _load(page, url)
            if not page.title().strip():
                problems.append("missing <title>")
        if problems:
            line = f"{_rel(url, base_url)}: " + "; ".join(problems)
            (expected if _known(url, base_url) else failures).append(line)
    _report(failures, expected)


IMAGE_CHECK = """async () => {
    const out = [];
    for (const img of document.images) {
        const src = img.getAttribute('src') || '';
        if (!src || src.startsWith('data:')) continue;
        if (!(img.complete && img.naturalWidth > 0)) {
            // Lazy images far below the fold never load on their own; fetch instead.
            try {
                const r = await fetch(img.currentSrc || img.src);
                if (!r.ok) { out.push('image ' + src + ' -> HTTP ' + r.status); continue; }
                const blob = await r.blob();
                const im = new Image();
                im.src = URL.createObjectURL(blob);
                try { await im.decode(); } catch (e) { out.push('image ' + src + ' does not decode'); }
            } catch (e) {
                out.push('image ' + src + ' failed: ' + e);
            }
        }
    }
    const urls = [...document.querySelectorAll('link[rel~="icon"], link[rel="apple-touch-icon"]')]
        .map(l => l.href);
    const og = document.querySelector('meta[property="og:image"]');
    if (og && og.content) urls.push(og.content);
    for (const u of urls) {
        try {
            const r = await fetch(u);
            if (!r.ok) { out.push('icon/preview ' + u + ' -> HTTP ' + r.status); continue; }
            const blob = await r.blob();
            if (!blob.size) { out.push('icon/preview ' + u + ' is empty'); continue; }
            const im = new Image();
            im.src = URL.createObjectURL(blob);
            try { await im.decode(); } catch (e) { out.push('icon/preview ' + u + ' does not decode'); }
        } catch (e) {
            out.push('icon/preview ' + u + ' failed: ' + e);
        }
    }
    return out;
}"""


def test_images_logos_favicons_and_preview_load(page, base_url, crawl):
    failures, expected = [], []
    for url, info in crawl["pages"].items():
        if info["status"] != 200:
            continue
        _load(page, url)
        _scroll_through(page)
        bad = page.evaluate(IMAGE_CHECK)
        if bad:
            line = f"{_rel(url, base_url)}: " + "; ".join(bad)
            (expected if _known(url, base_url) else failures).append(line)
    _report(failures, expected)


def test_internal_links_and_anchors_resolve(playwright, base_url, crawl):
    request = playwright.request.new_context()
    failures, expected = [], []
    html_cache: dict[str, str] = {}

    def html_of(url):
        if url not in html_cache:
            resp = _fetch(request, url)
            html_cache[url] = "" if isinstance(resp, Exception) else resp.text()
        return html_cache[url]

    def has_anchor(url, frag):
        if not frag:
            return True
        frag = unquote(frag)
        doc = html_of(url)
        return bool(re.search(rf"""(?:id|name)\s*=\s*["']{re.escape(frag)}["']""", doc))

    for asset, source in crawl["assets"].items():
        resp = _fetch(request, asset)
        status = str(resp) if isinstance(resp, Exception) else resp.status
        if status != 200:
            line = f"{_rel(source, base_url)} links to {_rel(asset, base_url)} -> {status}"
            (expected if _known(source, base_url) else failures).append(line)
    for url, info in crawl["pages"].items():
        for kind, frag, target in info["links"]:
            bucket = expected if _known(url, base_url) else failures
            if kind == "anchor":
                if not has_anchor(url, frag):
                    bucket.append(f"{_rel(url, base_url)}: #{frag} has no matching id")
                continue
            page_info = crawl["pages"].get(target)
            if page_info is not None and page_info["status"] != 200:
                bucket.append(f"{_rel(url, base_url)} links to {_rel(target, base_url)} -> {page_info['status']}")
            elif frag and page_info is not None and not has_anchor(target, frag):
                bucket.append(f"{_rel(url, base_url)} links to {_rel(target, base_url)}#{frag}, no matching id")
    request.dispose()
    _report(failures, expected)


def test_copy_buttons_copy_the_code(browser, base_url):
    context = browser.new_context(
        viewport={"width": 1280, "height": 900},
        permissions=["clipboard-read", "clipboard-write"],
    )
    page = context.new_page()
    try:
        _load(page, base_url)
        buttons = page.locator("[data-copy]")
        count = buttons.count()
        if count == 0:
            pytest.skip("this site has no copy buttons")
        failures = []
        for i in range(count):
            btn = buttons.nth(i)
            # Copy buttons inside a closed <details> are enabled but not shown.
            btn.evaluate(
                """b => {
                    for (let d = b.closest('details'); d; d = d.parentElement && d.parentElement.closest('details')) {
                        d.open = true;
                    }
                }"""
            )
            if not btn.is_visible():
                failures.append(f"copy button {i} is hidden (site.js did not enable it)")
                continue
            expected_text = btn.evaluate(
                """b => {
                    const block = b.closest('.codeblock');
                    const pre = block && block.querySelector('pre');
                    return pre ? pre.textContent.replace(/\\n$/, '') : null;
                }"""
            )
            page.evaluate("navigator.clipboard.writeText('')")
            btn.scroll_into_view_if_needed()
            btn.click()
            page.wait_for_timeout(400)
            state = btn.get_attribute("data-state")
            clip = page.evaluate("navigator.clipboard.readText()")

            def norm(s):
                return s.replace("\r\n", "\n")

            if state != "copied":
                failures.append(f"copy button {i} state is {state!r}, expected 'copied'")
            elif expected_text is not None and norm(clip) != norm(expected_text):
                failures.append(f"copy button {i} put different text on the clipboard")
            elif not clip.strip():
                failures.append(f"copy button {i} left the clipboard empty")
        assert not failures, "\n".join(failures)
    finally:
        context.close()


def test_mobile_viewport_has_no_horizontal_overflow(browser, base_url, crawl):
    context = browser.new_context(viewport={"width": MOBILE_WIDTH, "height": 844})
    page = context.new_page()
    failures, expected = [], []
    try:
        for url, info in crawl["pages"].items():
            if info["status"] != 200:
                continue
            page.goto(url, wait_until="load", timeout=60000)
            page.wait_for_timeout(1500)
            size = page.evaluate(
                """() => ({sw: document.scrollingElement.scrollWidth,
                           cw: document.scrollingElement.clientWidth})"""
            )
            if size["sw"] > size["cw"] + 1:
                line = (
                    f"{_rel(url, base_url)}: page is {size['sw']} px wide at a "
                    f"{size['cw']} px viewport (sideways scroll)"
                )
                (expected if _known(url, base_url) else failures).append(line)
    finally:
        context.close()
    _report(failures, expected)


def test_no_affiliation_line_and_footer_has_github_contact(page, base_url, crawl):
    failures = []
    for url, info in crawl["pages"].items():
        if info["status"] != 200:
            continue
        page.goto(url, wait_until="load", timeout=60000)
        html = page.content()
        text = page.evaluate("document.body.innerText")
        if AFFILIATION.search(html) or AFFILIATION.search(text):
            failures.append(f"{_rel(url, base_url)}: shows the TURI / UMass Lowell affiliation line")
    page.goto(base_url, wait_until="load", timeout=60000)
    footer = page.locator("footer")
    if footer.count() == 0:
        failures.append("landing page has no <footer>")
    else:
        hrefs = footer.first.locator("a[href]").evaluate_all("els => els.map(e => e.href)")
        if not any(re.match(r"https://github\.com/glsalierno(/|$)", h) for h in hrefs):
            failures.append("footer has no GitHub contact link")
    assert not failures, "\n".join(failures)
