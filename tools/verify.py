#!/usr/bin/env python3
"""Verify the apps site (Python standard library only).

Works from any directory; every path is resolved from this file's location:

    python3 tools/verify.py [--build] [--parity] [--offline] [--public]

    --build       run build.py first (and tools/assets.py when assets are missing), then every check
    --parity      only the content-parity check: every text string in apps/*/app.json and site.json
                  must appear verbatim (whitespace, entities and inline <em> normalised) in the old
                  Home page sources of the Pantheon checkout ($PANTHEON_BACKEND, or
                  "pantheon_backend" next to this repository), except the short ALLOWED_STRINGS list
    --offline     only the offline / CSS check (no scripts, handlers, external requests, url(), @import)
    --public      only the public-safety check (no local paths, private identity, internal
                  infrastructure words or IP addresses in any text file of the repo or dist/; no
                  PNG with eXIf/tEXt/iTXt/zTXt/tIME chunks and no WebP with EXIF/XMP chunks
                  under assets/ and apps/)
    (no flag)     every check against the existing dist/

Without the Pantheon checkout the parity group is skipped in a full run (it is reported) and fails
when --parity is asked for explicitly. If dist/ is missing this runs build.py. Exit 0 = all passed.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(HERE))

import assets  # noqa: E402  (tools/assets.py: PNG chunk reader)
import build  # noqa: E402

DIST_DIR = build.DIST_DIR
SITE = build.SITE
SITE_HOST = urlsplit(SITE).netloc
LEGAL = build.LEGAL
PAGE_KINDS = {"is-index", "is-app", "is-notfound"}
PANTHEON = Path(os.environ.get("PANTHEON_BACKEND") or ROOT.parent / "pantheon_backend")

# New strings that are not in an old page: the index h1 (Producer decision D-3). The closing heading
# of an app without one is its name, which is added by build.py and is not stored in app.json.
ALLOWED_STRINGS = {"Apps by Anlivio"}
# app.json keys that hold no reader-visible text: identifiers, URLs, file names, enums, numbers.
NON_TEXT_KEYS = {
    "slug", "name", "order", "status", "app_store_url", "kind", "type", "style", "src", "dark", "href",
    "anchor", "width", "height", "sep", "email", "id", "columns", "span", "highlight", "code", "center",
    "graticule", "accent",
}

failures: list[str] = []


def fail(group: str, message: str) -> None:
    failures.append(f"[{group}] {message}")


# --- helpers --------------------------------------------------------------------------------------

class PageInfo(HTMLParser):
    """What the checks need to know about one HTML page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lang = ""
        self.title = ""
        self._in_title = False
        self.canonical = ""
        self.viewport = ""
        self.description = ""
        self.ids: set[str] = set()
        self.tags: set[str] = set()
        self.classes: set[str] = set()
        self.h1 = 0
        self.anchors: list[str] = []
        self.local_refs: list[str] = []
        self.resources: list[str] = []
        self.scripts = 0
        self.srcs: list[str] = []  # files that must exist in dist/ (img src, source srcset)
        self.card_links: list[str] = []  # h2 links of the index cards, in order

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = {k: (v or "") for k, v in attrs}
        self.tags.add(tag)
        if tag == "h1":
            self.h1 += 1
        if "src" in a:
            self.srcs.append(a["src"])
        if "srcset" in a:
            self.srcs += [part.split()[0] for part in a["srcset"].split(",") if part.strip()]
        if "id" in a:
            self.ids.add(a["id"])
        for cls in a.get("class", "").split():
            self.classes.add(cls)
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "title":
            self._in_title = True
        elif tag == "script":
            self.scripts += 1
        elif tag == "meta":
            name = a.get("name", "").lower()
            if name == "viewport":
                self.viewport = a.get("content", "")
            elif name == "description":
                self.description = a.get("content", "")
            if a.get("http-equiv", "").lower() == "refresh":
                self.resources.append(a.get("content", ""))
        elif tag == "link":
            if "canonical" in a.get("rel", "").lower().split():
                self.canonical = a.get("href", "")
            elif "href" in a:
                self.local_refs.append(a["href"])
        elif tag == "a" and "href" in a:
            self.anchors.append(a["href"])
        for attr in ("src", "srcset", "poster", "action", "data"):
            if attr in a:
                self.resources.append(a[attr])

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


_page_cache: dict[Path, PageInfo] = {}


def parse_page(path: Path) -> PageInfo:
    if path not in _page_cache:
        info = PageInfo()
        info.feed(path.read_text(encoding="utf-8"))
        info.close()
        _page_cache[path] = info
    return _page_cache[path]


def html_files() -> list[Path]:
    return sorted(DIST_DIR.rglob("*.html"))


def url_of(path: Path) -> str:
    rel = path.relative_to(DIST_DIR).as_posix()
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        return "/" + rel[: -len("index.html")]
    return "/" + rel


def dist_target(url_path: str) -> Path | None:
    """The file in dist/ that serves a URL path, or None when there is none."""
    rel = url_path.lstrip("/")
    candidate = DIST_DIR / rel
    if url_path.endswith("/") or rel == "":
        candidate = candidate / "index.html"
        return candidate if candidate.is_file() else None
    if candidate.is_file():
        return candidate
    if (candidate / "index.html").is_file():
        return candidate / "index.html"
    return None


def run_script(script: Path) -> None:
    print(f"running {script.relative_to(ROOT)} ...", flush=True)
    result = subprocess.run([sys.executable, str(script)], cwd=str(ROOT))
    if result.returncode != 0:
        raise SystemExit(f"{script.name} failed with exit code {result.returncode}")


def ensure_ready(force_build: bool) -> None:
    if force_build:
        build.ensure_assets()  # runs tools/assets.py only when something is missing
    if force_build or not (DIST_DIR / "index.html").is_file():
        run_script(ROOT / "build.py")


# --- checks ---------------------------------------------------------------------------------------

def check_structure(apps: list[dict]) -> None:
    group = "structure"
    slugs = [app["slug"] for app in apps]
    for name in ("index.html", "404.html", "CNAME", ".nojekyll", "robots.txt", "sitemap.xml",
                 "assets/products.css", "assets/anlivio-logo.png", "assets/favicon-32x32.png",
                 "assets/apple-touch-icon.png", "assets/app-store-badge.svg"):
        if not (DIST_DIR / name).is_file():
            fail(group, f"dist/{name} is missing")
    for slug in slugs:
        if not (DIST_DIR / slug / "index.html").is_file():
            fail(group, f"dist/{slug}/index.html is missing")
        if (DIST_DIR / slug / "app.json").exists():
            fail(group, f"dist/{slug}/app.json must not be published")

    cname = DIST_DIR / "CNAME"
    if cname.is_file() and cname.read_text(encoding="utf-8").strip() != SITE_HOST:
        fail(group, f"dist/CNAME must contain exactly {SITE_HOST}")

    robots = DIST_DIR / "robots.txt"
    if robots.is_file() and f"Sitemap: {SITE}/sitemap.xml" not in robots.read_text(encoding="utf-8"):
        fail(group, "robots.txt does not point at the sitemap")

    sitemap = DIST_DIR / "sitemap.xml"
    if sitemap.is_file():
        try:
            tree = ET.parse(sitemap)
            listed = {(el.text or "").strip() for el in tree.iter() if el.tag.endswith("loc")}
        except ET.ParseError as err:
            fail(group, f"sitemap.xml is not valid XML: {err}")
            listed = set()
        expected = {f"{SITE}/"} | {f"{SITE}/{slug}/" for slug in slugs}
        for missing in sorted(expected - listed):
            fail(group, f"sitemap.xml does not list {missing}")
        for extra in sorted(listed - expected):
            fail(group, f"sitemap.xml lists {extra}, which is not a page of this site")

    for path in html_files():
        info = parse_page(path)
        url = url_of(path)
        if not info.lang.strip():
            fail(group, f"{url}: <html> has no lang attribute")
        if not info.title.strip():
            fail(group, f"{url}: no <title>")
        if not info.canonical:
            fail(group, f"{url}: no canonical link")
        elif url != "/404.html" and info.canonical != f"{SITE}{url}":
            fail(group, f"{url}: canonical is {info.canonical}, expected {SITE}{url}")
        if not info.description.strip():
            fail(group, f"{url}: no meta description")
        for tag in ("header", "main", "footer"):
            if tag not in info.tags:
                fail(group, f"{url}: no <{tag}> landmark")
        if info.h1 != 1:
            fail(group, f"{url}: expected exactly one <h1>, found {info.h1}")
        if "skip-link" not in info.classes:
            fail(group, f"{url}: no skip link")
        if not info.classes & PAGE_KINDS:
            fail(group, f"{url}: <body> has no page-kind class ({', '.join(sorted(PAGE_KINDS))})")
        if "nav" not in info.tags or "site-nav" not in info.classes or "footer-nav" not in info.classes:
            fail(group, f"{url}: header or footer navigation is missing")

    for app in apps:
        slug = app["slug"]
        page = DIST_DIR / slug / "index.html"
        if not page.is_file():
            continue
        info = parse_page(page)
        for needed in ("crumbs", "app-hero", "closing", "support", "stage"):
            if needed not in info.classes:
                fail(group, f"/{slug}/: page has no .{needed}")
        live = app["status"] == "live"
        if live and "store-badge" not in info.classes:
            fail(group, f"/{slug}/: a live app needs its App Store badge")
        if not live and ("store-badge" in info.classes or "store-soon" not in info.classes):
            fail(group, f"/{slug}/: a coming-soon app shows the coming-soon pill and no badge")
        if live and app["app_store_url"] not in info.anchors:
            fail(group, f"/{slug}/: no link to {app['app_store_url']}")
        for doc in ("privacy", "terms"):
            legal_url = f"{build.LEGAL}/{slug}/{doc}/"
            if legal_url not in info.anchors:
                fail(group, f"/{slug}/: no link to {legal_url}")
        if app["support"]["email"] and f"mailto:{app['support']['email']}" not in info.anchors:
            fail(group, f"/{slug}/: no mailto link for {app['support']['email']}")

    index = DIST_DIR / "index.html"
    if index.is_file():
        info = parse_page(index)
        for app in apps:
            if f"{app['slug']}/" not in info.anchors:
                fail(group, f"/: no card link to {app['slug']}/")
        if "app-grid" not in info.classes:
            fail(group, "/: no .app-grid")


def check_links() -> None:
    group = "links"
    for path in html_files():
        info = parse_page(path)
        page_url = url_of(path)
        refs = ([("a", h) for h in info.anchors] + [("link", h) for h in info.local_refs]
                + [("img", h) for h in info.srcs])
        for kind, href in refs:
            if href.startswith(("mailto:", "tel:")):
                continue
            full = urljoin(SITE + page_url, href)
            parts = urlsplit(full)
            if parts.netloc != SITE_HOST:
                if kind in ("link", "img"):
                    fail(group, f"{page_url}: <{kind}> {href!r} points outside the site")
                continue  # an outbound anchor (store, legal site): allowed
            target = dist_target(parts.path)
            if target is None:
                fail(group, f"{page_url}: link {href!r} does not resolve inside dist/")
                continue
            if parts.fragment and target.suffix == ".html":
                if parts.fragment not in parse_page(target).ids:
                    fail(group, f"{page_url}: link {href!r} points at a missing anchor")


# --- parity ---------------------------------------------------------------------------------------

TAG = re.compile(r"</?[A-Za-z][^<>]*>")
SPACES = re.compile(r"\s+")


def normalise(text: str) -> str:
    """Whitespace collapsed, entities decoded, JS escapes and inline tags removed."""
    text = TAG.sub("", text)
    text = html.unescape(text).replace("\\'", "'").replace("\u00a0", " ")
    return SPACES.sub(" ", text).strip()


def strings_of(value: object, key: str = "") -> list[str]:
    """Every reader-visible string of a content value."""
    if isinstance(value, str):
        return [] if key in NON_TEXT_KEYS else [value]
    if isinstance(value, list):
        return [s for item in value for s in strings_of(item, key)]
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in strings_of(v, k)]
    return []


# Reader-visible attribute values (alt text, accessible names, page description) live inside tags,
# which normalise() removes; they are collected first so the parity check can find them.
ATTRIBUTE = re.compile(r"""\b(?:alt|aria-label|content|title)\s*=\s*(?:"([^"]*)"|'([^']*)'|\{\s*"([^"]*)"\s*\})""")


def read_sources(*paths: Path) -> str:
    chunks = []
    for path in paths:
        if path.is_file():
            raw = path.read_text(encoding="utf-8")
            chunks.append(normalise(raw))
            for match in ATTRIBUTE.finditer(raw):
                chunks.append(normalise(next(g for g in match.groups() if g is not None)))
    return " ".join(chunks)


def check_parity(apps: list[dict], required: bool) -> bool:
    """Returns False when the Pantheon checkout is missing and the check was skipped."""
    group = "parity"
    if not PANTHEON.is_dir():
        if required:
            fail(group, f"Pantheon checkout not found at {PANTHEON} (set PANTHEON_BACKEND)")
        return False
    products = read_sources(PANTHEON / "anlivio" / "ui" / "src" / "products.ts")
    i18n = read_sources(PANTHEON / "anlivio" / "ui" / "src" / "i18n.ts")
    for app in apps:
        slug = app["slug"]
        web = PANTHEON / slug / "web"
        files = [web / "src" / "pages" / "Home.tsx", web / "index.html"]
        files += sorted((web / "src" / "components").glob("*.tsx"))
        if not files[0].is_file():
            fail(group, f"{slug}: old source {files[0].name} not found under {web}")
            continue
        home = read_sources(*files)
        for key, value in app.items():
            source = products if key == "index" else home
            for text in strings_of(value, key):
                needle = normalise(text)
                if needle and needle not in source:
                    fail(group, f"{slug}.{key}: not found in the old source: {needle!r}")
    site = json.loads(build.SITE_FILE.read_text(encoding="utf-8"))
    for key in ("title", "lede"):
        text = site[key]
        if text in ALLOWED_STRINGS:
            continue
        if normalise(text) not in i18n:
            fail(group, f"site.json {key}: not found in the anlivio.com copy (i18n.ts): {text!r}")
    return True


# --- offline --------------------------------------------------------------------------------------

EXTERNAL = re.compile(r"^\s*(https?:)?//", re.IGNORECASE)
FIXED_WIDTH = re.compile(r"(?<![\w-])width\s*:\s*([\d.]+)\s*(px|vw|%)?", re.IGNORECASE)
HANDLER = re.compile(r"<[^>]*\son[a-z]+\s*=", re.IGNORECASE)
STYLE_ATTR = re.compile(r"<[^>]*\sstyle\s*=", re.IGNORECASE)


def check_offline() -> None:
    group = "offline"
    for path in html_files():
        info = parse_page(path)
        url = url_of(path)
        raw = path.read_text(encoding="utf-8")
        for value in info.resources + info.local_refs:
            if EXTERNAL.match(value):
                fail(group, f"{url}: external request {value!r}")
        if info.scripts:
            fail(group, f"{url}: contains a <script> (the site needs no JavaScript)")
        if HANDLER.search(raw):
            fail(group, f"{url}: contains an inline event handler")
        if STYLE_ATTR.search(raw) or "<style" in raw.lower():
            fail(group, f"{url}: contains inline style")
        if "javascript:" in raw.lower():
            fail(group, f"{url}: contains a javascript: URL")
        if "width=device-width" not in info.viewport:
            fail(group, f"{url}: viewport meta tag with width=device-width is missing")

    css_file = DIST_DIR / "assets" / "products.css"
    if not css_file.is_file():
        fail(group, "dist/assets/products.css is missing")
        return
    css = css_file.read_text(encoding="utf-8")
    if re.search(r"@import|url\(|https?:|//", css.replace("/*", "").replace("*/", "")):
        fail(group, "products.css makes or mentions an external request (@import, url(), http:, //)")
    for match in FIXED_WIDTH.finditer(css):
        number, unit = float(match.group(1)), (match.group(2) or "").lower()
        if unit == "px":
            fail(group, f"products.css has a fixed width: {match.group(0).strip()}")
        elif unit in ("%", "vw") and number > 100:
            fail(group, f"products.css has a width over 100%: {match.group(0).strip()}")
    for needle, why in (
        ("prefers-color-scheme: dark", "dark mode"),
        ("@media print", "print styles"),
        ("@media (min-width", "responsive breakpoints"),
        (".skip-link", "skip link"),
        ("prefers-reduced-motion", "reduced-motion rules"),
        (":focus-visible", "visible focus style"),
    ):
        if needle not in css:
            fail(group, f"products.css has no {why} ({needle})")


# --- public safety --------------------------------------------------------------------------------

def _join(*parts: str) -> str:
    """Build a pattern from pieces so this file does not contain the forbidden words itself."""
    return "".join(parts)


# (label, compiled pattern). Case-insensitive. The public contact address is not listed here.
PUBLIC_FORBIDDEN = (
    ("local path", re.compile(_join("/Us", "ers/"), re.IGNORECASE)),
    ("private identity", re.compile(_join("ali", "tmanskyi"), re.IGNORECASE)),
    ("private e-mail", re.compile(_join("litmanskyi", "@gm", "ail.com"), re.IGNORECASE)),
    ("IPv4 address", re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])")),
    ("internal infrastructure word", re.compile(_join("dop", "pler"), re.IGNORECASE)),
    ("internal infrastructure word", re.compile(_join("light", "sail"), re.IGNORECASE)),
)
PUBLIC_SKIP_DIRS = {".git", "node_modules", ".build", "__pycache__"}
# .svg: the copied badge is minified path data, which can look like an IPv4 address
PUBLIC_BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".svg", ".woff", ".woff2", ".ttf",
                          ".pdf", ".pyc", ".zip"}  # their metadata is checked by check_image_metadata


WEBP_METADATA_CHUNKS = (b"EXIF", b"XMP ")


def webp_chunk_types(data: bytes) -> list[bytes]:
    """The chunk types of a RIFF/WebP file; ValueError when it is not one."""
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("not a WebP (bad header)")
    kinds, pos = [], 12
    while pos + 8 <= len(data):
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        kinds.append(data[pos:pos + 4])
        pos += 8 + size + (size & 1)  # chunks are padded to an even size
    return kinds


def check_image_metadata() -> None:
    """No PNG with eXIf/tEXt/iTXt/zTXt/tIME and no WebP with EXIF/XMP chunks under assets/ and apps/."""
    group = "public"
    for folder in ("assets", "apps"):
        for path in sorted((ROOT / folder).rglob("*")):
            suffix = path.suffix.lower()
            if not path.is_file() or suffix not in (".png", ".webp"):
                continue
            rel = path.relative_to(ROOT).as_posix()
            try:
                if suffix == ".png":
                    kinds = [kind for kind, _ in assets.png_chunks(path.read_bytes())]
                    bad = [k for k in kinds if k in assets.PNG_METADATA_CHUNKS]
                else:
                    bad = [k for k in webp_chunk_types(path.read_bytes()) if k in WEBP_METADATA_CHUNKS]
            except ValueError as err:
                fail(group, f"{rel}: {err}")
                continue
            for kind in sorted(set(bad)):
                fail(group, f"{rel}: contains a {kind.decode('ascii').strip()} metadata chunk")


def check_public() -> None:
    """No private paths, identity, internal infrastructure words or IP addresses in the repo."""
    group = "public"
    check_image_metadata()
    for path in sorted(ROOT.rglob("*")):
        rel = path.relative_to(ROOT)
        if any(part in PUBLIC_SKIP_DIRS for part in rel.parts) or not path.is_file():
            continue
        if path.suffix.lower() in PUBLIC_BINARY_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # binary or unreadable: not a text file
        for number, line in enumerate(text.splitlines(), start=1):
            for label, pattern in PUBLIC_FORBIDDEN:
                if pattern.search(line):
                    fail(group, f"{rel.as_posix()}:{number}: {label}")


# --- main -----------------------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build", action="store_true", help="run build.py first, then every check")
    parser.add_argument("--parity", action="store_true", help="only the content-parity check")
    parser.add_argument("--offline", action="store_true", help="only the offline and CSS check")
    parser.add_argument("--public", action="store_true", help="only the public-safety check")
    args = parser.parse_args()

    only = args.parity or args.offline or args.public
    if args.public and not (args.build or args.parity or args.offline):
        check_public()
        if failures:
            print(f"FAILED: {len(failures)} problem(s)")
            for message in failures:
                print("  " + message)
            return 1
        print("OK: public")
        return 0

    run_all = args.build or not only
    if args.parity and not (args.build or args.offline or args.public):
        apps = build.load_apps()  # content only: no build needed
    else:
        ensure_ready(force_build=args.build)
        apps = build.load_apps()

    groups: list[str] = []
    skipped = ""
    if run_all:
        check_structure(apps)
        check_links()
        groups += ["structure", "links"]
    if run_all or args.parity:
        if check_parity(apps, required=args.parity):
            groups.append("parity")
        else:
            skipped = " (parity skipped: no Pantheon checkout)" if not failures else ""
    if run_all or args.offline:
        check_offline()
        groups.append("offline")
    if run_all or args.public:
        check_public()
        groups.append("public")

    if failures:
        print(f"FAILED: {len(failures)} problem(s)")
        for message in failures:
            print("  " + message)
        return 1
    print(f"OK: {', '.join(groups)}{skipped} ({len(apps)} apps, {len(html_files())} pages)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
