#!/usr/bin/env python3
"""Build the apps site: site.json + apps/*/app.json + templates/page.html + assets/ -> dist/.

    python3 build.py

Python standard library only. Output layout:

    dist/index.html                index of apps
    dist/<app>/index.html          main page of one app (plus that app's images and favicons)
    dist/404.html  dist/CNAME  dist/.nojekyll  dist/robots.txt  dist/sitemap.xml
    dist/assets/                   products.css, logo, favicons, icons/, badge (copied from assets/)

Images, icons and the stylesheet get a ?v=<sha256 prefix> query so a changed file is a new URL.
Icons, screenshots and favicons come from tools/assets.py, which this script runs when they are
missing. Content schema: see README.md.
"""

from __future__ import annotations

import datetime
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APPS_DIR = ROOT / "apps"
ASSETS_DIR = ROOT / "assets"
DIST_DIR = ROOT / "dist"
TEMPLATE = ROOT / "templates" / "page.html"
SITE_FILE = ROOT / "site.json"

DOMAIN = "apps.anlivio.com"
SITE = f"https://{DOMAIN}"
LEGAL = "https://legal.anlivio.com"
REQUIRED_APPS = ("atlume", "backtalk", "greekverse", "oops", "rondo")
SECTION_TYPES = ("facts", "features", "steps", "gallery", "band", "callouts", "closing")
MEDIA_KINDS = ("framed", "render", "icon")
STATUSES = ("live", "coming_soon")
CURRENT = ' aria-current="page"'
HIDDEN_FEATURES_TITLE = "Features"

SVG_OPEN = ('<svg class="glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">')
GLYPHS = {
    "privacy": '<path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6z"/>',
    "terms": '<path d="M7 3h7l4 4v14H7z"/><path d="M14 3v4h4M9.5 12h5M9.5 16h5"/>',
    "arrow": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "mail": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/>',
    "apple": '<path d="M12 7c-1-2-3-2.5-4.5-1.5C5.5 7 5 10 6.5 13c1 2 2.2 4 4 4 .8 0 1-.5 1.5-.5s.7.5 1.5.5c1.8 0 3-2 4-4"/>'
             '<path d="M12 7c0-2 1-3.5 2.5-4"/>',
}


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def rich(text: str) -> str:
    """Escaped text in which only the inline <em> element survives."""
    return esc(text).replace("&lt;em&gt;", "<em>").replace("&lt;/em&gt;", "</em>")


def fill(template: str, values: dict[str, str]) -> str:
    """Replace {{key}} placeholders in a single pass (so inserted text is never re-scanned)."""
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], template)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def glyph(name: str) -> str:
    return f"{SVG_OPEN}{GLYPHS[name]}</svg>"


# --- versioned asset URLs ------------------------------------------------------------------------

@lru_cache(maxsize=None)
def _digest(rel: str) -> str:
    source = ROOT / rel if rel.startswith("assets/") else APPS_DIR / rel
    if not source.is_file():
        raise SystemExit(f"missing file: {source.relative_to(ROOT)} (run tools/assets.py)")
    return hashlib.sha256(source.read_bytes()).hexdigest()[:8]


def url(rel: str, root: str) -> str:
    """URL of a file, relative to the site root (assets/... or <slug>/...), with its ?v= digest."""
    return f"{root}{rel}?v={_digest(rel)}"


# --- content -------------------------------------------------------------------------------------

def need(ok: object, message: str) -> None:
    if not ok:
        raise SystemExit(f"content error: {message}")


SAFE_HREF = re.compile(r"(?:https://|#|mailto:)[^\s\x00-\x1f\x7f]*")
SAFE_PATH = re.compile(r"[A-Za-z0-9_./-]+")
ACTION_KINDS = ("link", "button")
COLUMNS = (3, 4)


def need_href(href: object, where: str) -> None:
    """Only https://, a #anchor or mailto:, with no whitespace or control characters."""
    need(isinstance(href, str) and SAFE_HREF.fullmatch(href),
         f"{where}: href {href!r} must start with https://, # or mailto: and contain no whitespace")


def need_path(path: object, where: str) -> None:
    """A relative file name inside the app folder: letters, digits, _ . / - and no '..'."""
    need(isinstance(path, str) and SAFE_PATH.fullmatch(path) and ".." not in path,
         f"{where}: {path!r} must be a plain relative file path (letters, digits, _ . / -)")


def need_size(value: object, where: str) -> None:
    need(isinstance(value, int) and not isinstance(value, bool) and value > 0,
         f"{where} must be a positive whole number")


def need_texts(value: object, where: str) -> None:
    need(isinstance(value, list) and value and all(isinstance(t, str) and t.strip() for t in value),
         f"{where} must be a non-empty list of non-empty strings")


def validate_section(slug: str, sec: dict) -> None:
    kind = sec["type"]
    where = f"{slug}: {kind} section"
    if kind == "gallery":
        need(isinstance(sec.get("items"), list) and sec["items"], f"{where} needs items")
        for item in sec["items"]:
            for key in ("src", "alt", "caption", "width", "height"):
                need(item.get(key), f"{slug}: gallery item needs {key}")
            need_path(item["src"], f"{slug}: gallery item src")
            if item.get("dark"):
                need_path(item["dark"], f"{slug}: gallery item dark")
            need_size(item["width"], f"{slug}: gallery item width")
            need_size(item["height"], f"{slug}: gallery item height")
    elif kind == "facts":
        need(sec.get("style") in ("stat", "spec"), f"{slug}: facts style must be stat or spec")
    elif kind == "features":
        need(sec.get("columns") in COLUMNS, f"{where}: columns must be one of {COLUMNS}")
    elif kind == "steps":
        need(str(sec.get("title", "")).strip(), f"{where} needs a title")
        need_texts(sec.get("items"), f"{where} items")
    elif kind == "band":
        need(str(sec.get("title", "")).strip(), f"{where} needs a title")
        for action in sec.get("actions", []):
            need(action.get("kind") in ACTION_KINDS, f"{where}: action kind must be one of {ACTION_KINDS}")
            need(str(action.get("label", "")).strip(), f"{where}: action needs a label")
            need_href(action.get("href"), f"{where} action")


def validate(app: dict, folder: str) -> None:
    slug = app.get("slug", "?")
    need(slug == folder, f"{folder}/app.json: slug {slug!r} must equal the folder name")
    for key in ("name", "order", "status", "meta", "index", "hero", "support"):
        need(key in app, f"{slug}: field {key!r} is missing")
    need(app["status"] in STATUSES, f"{slug}: status must be one of {STATUSES}")
    if app["status"] == "live":
        need(str(app.get("app_store_url", "")).startswith("https://apps.apple.com/"),
             f"{slug}: a live app needs app_store_url")
    for key in ("title", "description"):
        need(str(app["meta"].get(key, "")).strip(), f"{slug}: meta.{key} is missing")
    need(str(app["index"].get("description", "")).strip(), f"{slug}: index.description is missing")
    hero = app["hero"]
    need(str(hero.get("title", "")).strip(), f"{slug}: hero needs a title")
    need_texts(hero.get("lede"), f"{slug}: hero.lede")
    if hero.get("secondary"):
        need_href(hero["secondary"].get("href"), f"{slug}: hero.secondary")
    media = hero.get("media", {})
    need(media.get("kind") in MEDIA_KINDS, f"{slug}: hero.media.kind must be one of {MEDIA_KINDS}")
    if media["kind"] in ("framed", "render"):
        for key in ("src", "alt", "width", "height"):
            need(media.get(key), f"{slug}: hero.media.{key} is missing")
        need_size(media["width"], f"{slug}: hero.media.width")
        need_size(media["height"], f"{slug}: hero.media.height")
    for key in ("src", "dark"):
        if media.get(key):
            need_path(media[key], f"{slug}: hero.media.{key}")
    need(str(app["support"].get("email", "")).strip(), f"{slug}: support.email is missing")
    for sec in app.get("sections", []):
        need(sec.get("type") in SECTION_TYPES, f"{slug}: unknown section type {sec.get('type')!r}")
        validate_section(slug, sec)


def load_apps() -> list[dict]:
    apps = []
    for folder in sorted(p for p in APPS_DIR.iterdir() if (p / "app.json").is_file()):
        app = json.loads((folder / "app.json").read_text(encoding="utf-8"))
        validate(app, folder.name)
        apps.append(app)
    missing = [s for s in REQUIRED_APPS if s not in {a["slug"] for a in apps}]
    need(not missing, f"apps/ is missing {missing}")
    return sorted(apps, key=lambda a: a["order"])


def ensure_assets() -> None:
    """Run tools/assets.py when the copied icons, logo, badge or screenshots are not there yet."""
    needed = [ASSETS_DIR / "anlivio-logo.png", ASSETS_DIR / "app-store-badge.svg",
              ASSETS_DIR / "favicon-32x32.png", ASSETS_DIR / "apple-touch-icon.png"]
    for slug in REQUIRED_APPS:
        needed += [ASSETS_DIR / "icons" / f"{slug}.webp", APPS_DIR / slug / "icon.png",
                   APPS_DIR / slug / "favicon-32.png", APPS_DIR / slug / "apple-touch-icon.png"]
    if all(p.is_file() for p in needed):
        return
    print("assets are incomplete: running tools/assets.py ...", flush=True)
    result = subprocess.run([sys.executable, str(ROOT / "tools" / "assets.py")], cwd=str(ROOT))
    if result.returncode != 0:
        raise SystemExit(f"tools/assets.py failed with exit code {result.returncode}")


# --- page frame ----------------------------------------------------------------------------------

def page(template: str, *, title: str, description: str, canonical: str, root: str, body: str,
         page_kind: str, year: int, appbar: str = "", footer_nav: str = "", current_home: str = "",
         robots: str = "index,follow", main_class: str = "page-main",
         favicon: str = "", touch_icon: str = "", app_store_id: str = "") -> str:
    return fill(template, {
        "title": esc(title),
        "description": esc(description),
        "canonical": esc(canonical),
        "robots": robots,
        "smart_banner": f'<meta name="apple-itunes-app" content="app-id={esc(app_store_id)}">\n' if app_store_id else "",
        "favicon": favicon or url("assets/favicon-32x32.png", root),
        "touch_icon": touch_icon or url("assets/apple-touch-icon.png", root),
        "css": url("assets/products.css", root),
        "logo": url("assets/anlivio-logo.png", root),
        "home": root or "./",
        "page_kind": page_kind,
        "appbar": appbar,
        "footer_nav": footer_nav,
        "current_home": current_home,
        "main_class": main_class,
        "year": str(year),
        "body": body,
    })


def icon_file(slug: str) -> str | None:
    for suffix in (".webp", ".png"):
        if (ASSETS_DIR / "icons" / f"{slug}{suffix}").is_file():
            return f"{slug}{suffix}"
    return None


def app_icon(app: dict, root: str) -> str:
    """The app's small icon, or a generated monogram when there is no icon file. Size: CSS --icon."""
    file = icon_file(app["slug"])
    if file is None:
        initial = esc((app["name"].strip() or "?")[0].upper())
        return f'<span class="app-icon app-icon-mono" aria-hidden="true">{initial}</span>'
    return f'<img class="app-icon" src="{url("assets/icons/" + file, root)}" alt="" width="256" height="256" decoding="async">'


def crumb_nav(items: list[tuple[str | None, str]]) -> str:
    parts = []
    for href, label in items:
        if href is None:
            parts.append(f'<li><span aria-current="page">{esc(label)}</span></li>')
        else:
            parts.append(f'<li><a href="{esc(href)}">{esc(label)}</a></li>')
    return f'<nav class="crumbs" aria-label="Breadcrumb"><ol>{"".join(parts)}</ol></nav>'


def footer_nav_html(home: str, app: dict | None = None, all_apps_current: bool = False) -> str:
    items = [f'<li><a href="{esc(home)}"{CURRENT if all_apps_current else ""}>All apps</a></li>']
    if app:
        slug = esc(app["slug"])
        items.append(f'<li><a href="{LEGAL}/{slug}/privacy/">Privacy Policy</a></li>')
        items.append(f'<li><a href="{LEGAL}/{slug}/terms/">Terms of Use</a></li>')
        email = esc(app["support"]["email"])
        items.append(f'<li><a href="mailto:{email}">{email}</a></li>')
    return f'<ul>{"".join(items)}</ul>'


# --- shared pieces -------------------------------------------------------------------------------

def store_cta(app: dict, root: str) -> str:
    """The App Store badge of a live app, or the coming-soon pill."""
    if app["status"] == "live":
        return (f'<a class="store-badge" href="{esc(app["app_store_url"])}" '
                f'aria-label="Download {esc(app["name"])} on the App Store">'
                f'<img src="{url("assets/app-store-badge.svg", root)}" alt="" height="52"></a>')
    return ('<p class="store-soon"><span class="store-soon-dot" aria-hidden="true"></span>'
            'Coming soon to the App Store</p>')


def phone(slug: str, item: dict, root: str, eager: bool = False) -> str:
    """A screenshot in the CSS phone frame; the dark capture is swapped in by prefers-color-scheme."""
    light = esc(url(f"{slug}/{item['src']}", root))
    dark = ""
    if item.get("dark"):
        dark_url = esc(url(f"{slug}/{item['dark']}", root))
        dark = f'<source srcset="{dark_url}" media="(prefers-color-scheme: dark)">'
    loading = 'loading="eager" fetchpriority="high"' if eager else 'loading="lazy" decoding="async"'
    return (f'<div class="phone"><picture>{dark}<img src="{light}" alt="{esc(item["alt"])}" '
            f'width="{esc(str(item["width"]))}" height="{esc(str(item["height"]))}" {loading}></picture></div>')


def section_head(idx: int, eyebrow: str | None, title: str | None, sub: str | None,
                 hidden_title: str = "") -> str:
    parts = []
    if eyebrow:
        parts.append(f'<p class="label">{esc(eyebrow)}</p>')
    if title:
        parts.append(f'<h2 id="sec{idx}-title">{esc(title)}</h2>')
    elif hidden_title:
        parts.append(f'<h2 class="visually-hidden" id="sec{idx}-title">{esc(hidden_title)}</h2>')
    if sub:
        parts.append(f'<p class="sub">{esc(sub)}</p>')
    hidden_only = not (eyebrow or title or sub)
    cls = "section-head section-head-hidden" if hidden_only else "section-head"
    return f'<header class="{cls}">{"".join(parts)}</header>'


# --- sections ------------------------------------------------------------------------------------

def facts_section(app: dict, sec: dict, idx: int, root: str) -> str:
    style = sec["style"]
    rows = []
    for item in sec["items"]:
        value = f'<span class="fact-value">{esc(item["value"])}</span>'
        label = f'<span class="fact-label">{esc(item["label"])}</span>'
        rows.append(f"<li>{value + label if style == 'stat' else label + value}</li>")
    aria = f' aria-label="{esc(sec["label"])}"' if sec.get("label") else ""
    return (f'<section class="facts wrap"{aria}><ul class="facts-list facts-{style} n-{len(rows)}">'
            f'{"".join(rows)}</ul></section>')


def trail_html(trail: dict) -> str:
    items = "".join(
        f'<li data-sep="{esc(trail["sep"])}"><span class="trail-item">{esc(text)}</span></li>'
        for text in trail["items"]
    )
    code = " trail-code" if trail.get("code") else ""
    if trail.get("label"):
        return f'<ol class="trail{code}" aria-label="{esc(trail["label"])}">{items}</ol>'
    return f'<ol class="trail{code}" aria-hidden="true">{items}</ol>'


def feature_card(item: dict) -> str:
    wide = item.get("span") == 2
    parts = []
    if item.get("marker"):
        parts.append(f'<span class="card-marker" aria-hidden="true">{esc(item["marker"])}</span>')
    parts.append(f'<h3>{esc(item["title"])}</h3>')
    if item.get("text"):
        parts.append(f'<p>{esc(item["text"])}</p>')
    if item.get("trail"):
        parts.append(trail_html(item["trail"]))
    if item.get("chips"):
        chips = "".join(
            f'<span class="chip{" chip-hi" if chip.get("highlight") else ""}">{esc(chip["text"])}</span>'
            for chip in item["chips"]
        )
        parts.append(f'<div class="chips" aria-hidden="true">{chips}</div>')
    if item.get("tags"):
        tags = "".join(f"<li>{esc(tag)}</li>" for tag in item["tags"])
        parts.append(f'<ul class="tags">{tags}</ul>')
    return (f'<li class="{"span-2" if wide else ""}"><article class="card{" card-wide" if wide else ""}">'
            f'{"".join(parts)}</article></li>')


def features_section(app: dict, sec: dict, idx: int, root: str) -> str:
    head = section_head(idx, sec.get("eyebrow"), sec.get("title"), sec.get("sub"), HIDDEN_FEATURES_TITLE)
    cards = "".join(feature_card(item) for item in sec["items"])
    return (f'<section class="section wrap" aria-labelledby="sec{idx}-title">{head}'
            f'<ul class="card-grid cols-{esc(str(sec["columns"]))}">{cards}</ul></section>')


def steps_section(app: dict, sec: dict, idx: int, root: str) -> str:
    head = section_head(idx, None, sec["title"], sec.get("sub"))
    steps = "".join(f"<li><p>{esc(text)}</p></li>" for text in sec["items"])
    return f'<section class="section wrap" aria-labelledby="sec{idx}-title">{head}<ol class="steps">{steps}</ol></section>'


def gallery_section(app: dict, sec: dict, idx: int, root: str) -> str:
    figures = []
    for item in sec["items"]:
        cls = "gallery-fig gallery-center" if item.get("center") else "gallery-fig"
        figures.append(f'<figure class="{cls}">{phone(app["slug"], item, root)}'
                       f'<figcaption>{esc(item["caption"])}</figcaption></figure>')
    note = f'<p class="gallery-note wrap">{esc(sec["note"])}</p>' if sec.get("note") else ""
    return (f'<section class="gallery"><div class="gallery-row wrap" tabindex="0" role="region" '
            f'aria-label="{esc(sec["label"])}">{"".join(figures)}</div>{note}</section>')


def band_section(app: dict, sec: dict, idx: int, root: str) -> str:
    left = []
    if sec.get("eyebrow"):
        left.append(f'<p class="label">{esc(sec["eyebrow"])}</p>')
    left.append(f'<h2 id="sec{idx}-title">{esc(sec["title"])}</h2>')
    right = [f"<p>{esc(text)}</p>" for text in sec.get("text", [])]
    if sec.get("points"):
        points = "".join(f"<li>{esc(point)}</li>" for point in sec["points"])
        right.append(f'<ul class="band-points">{points}</ul>')
    actions = []
    for action in sec.get("actions", []):
        cls = "band-button" if action["kind"] == "button" else "band-link"
        actions.append(f'<a class="{cls}" href="{esc(action["href"])}">{esc(action["label"])}</a>')
    if actions:
        right.append(f'<div class="band-actions">{"".join(actions)}</div>')
    ident = f' id="{esc(sec["id"])}"' if sec.get("id") else ""
    return (f'<section class="band-section wrap"{ident} aria-labelledby="sec{idx}-title"><div class="band">'
            f'<div class="band-left">{"".join(left)}</div><div class="band-right">{"".join(right)}</div>'
            f'</div></section>')


def callouts_section(app: dict, sec: dict, idx: int, root: str) -> str:
    cards = "".join(
        f'<article class="card callout"><h3>{esc(item["title"])}</h3><p>{esc(item["text"])}</p></article>'
        for item in sec["items"]
    )
    return f'<section class="section wrap"><div class="callouts">{cards}</div></section>'


def closing_section(app: dict, sec: dict, idx: int, root: str) -> str:
    title = sec.get("title") or app["name"]
    text = f'<p class="closing-text">{esc(sec["text"])}</p>' if sec.get("text") else ""
    return (f'<section class="closing" aria-labelledby="sec{idx}-title">{app_icon(app, root)}'
            f'<h2 id="sec{idx}-title">{esc(title)}</h2>{text}{store_cta(app, root)}</section>')


SECTION_RENDERERS = {
    "facts": facts_section, "features": features_section, "steps": steps_section,
    "gallery": gallery_section, "band": band_section, "callouts": callouts_section,
    "closing": closing_section,
}


def support_section(app: dict) -> str:
    slug, email = esc(app["slug"]), esc(app["support"]["email"])
    text = f'<p class="support-text">{esc(app["support"]["text"])}</p>' if app["support"].get("text") else ""
    cards = [
        ("mail", "Contact", email, f"mailto:{email}"),
        ("privacy", "Privacy Policy", "", f"{LEGAL}/{slug}/privacy/"),
        ("terms", "Terms of Use", "", f"{LEGAL}/{slug}/terms/"),
    ]
    rows = []
    for name, title, sub, href in cards:
        subtitle = f'<span class="doc-card-sub">{sub}</span>' if sub else ""
        rows.append(
            f'<li><a class="doc-card" href="{href}"><span class="doc-glyph">{glyph(name)}</span>'
            f'<span class="doc-card-text"><span class="doc-card-title">{title}</span>{subtitle}</span>'
            f'<span class="doc-arrow">{glyph("arrow")}</span></a></li>'
        )
    return (f'<section class="support wrap" aria-labelledby="support-title"><h2 id="support-title">'
            f'Support and legal</h2>{text}<ul class="support-cards">{"".join(rows)}</ul></section>')


# --- hero ----------------------------------------------------------------------------------------

ORBIT_SVG = (
    '<svg class="orbit" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true" focusable="false">'
    '<ellipse cx="50" cy="50" rx="46" ry="23" vector-effect="non-scaling-stroke"/>'
    '<ellipse cx="50" cy="50" rx="66" ry="33" vector-effect="non-scaling-stroke"/>'
    '<ellipse cx="50" cy="50" rx="86" ry="43" vector-effect="non-scaling-stroke"/></svg>'
)
GRATICULE_SVG = (
    '<svg class="graticule" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true" focusable="false">'
    '<path d="M0 25H100M0 50H100M0 75H100M25 0V100M50 0V100M75 0V100" vector-effect="non-scaling-stroke"/>'
    '<ellipse cx="50" cy="50" rx="20" ry="50" vector-effect="non-scaling-stroke"/>'
    '<ellipse cx="50" cy="50" rx="38" ry="50" vector-effect="non-scaling-stroke"/></svg>'
)


def stage_html(app: dict, root: str) -> str:
    hero, slug = app["hero"], app["slug"]
    media = hero["media"]
    kind = media["kind"]
    bg = f'<div class="stage-bg" aria-hidden="true">{GRATICULE_SVG if hero.get("graticule") else ""}{ORBIT_SVG}' \
         '<span class="orbit-dot"></span></div>'
    if kind == "framed":
        inner = phone(slug, media, root, eager=True)
    elif kind == "render":
        src = esc(url(f"{slug}/{media['src']}", root))
        inner = (f'<img class="stage-render" src="{src}" alt="{esc(media["alt"])}" '
                 f'width="{esc(str(media["width"]))}" height="{esc(str(media["height"]))}" '
                 'loading="eager" fetchpriority="high">')
    else:
        src = esc(url(f"{slug}/{media.get('src', 'icon.png')}", root))
        inner = f'<img class="stage-icon-img" src="{src}" alt="" width="256" height="256" loading="eager" fetchpriority="high">'
    note = f'<p class="stage-note" aria-hidden="true">{esc(hero["stage_note"])}</p>' if hero.get("stage_note") else ""
    ident = f' id="{esc(media["anchor"])}"' if media.get("anchor") else ""
    return f'<div class="stage stage-{kind}"{ident}>{bg}{inner}{note}</div>'


def hero_html(app: dict, root: str) -> str:
    hero = app["hero"]
    copy = [f'<p class="identity">{app_icon(app, root)}<span>{esc(app["name"])}</span></p>']
    if hero.get("eyebrow"):
        copy.append(f'<p class="hero-badge"><span class="hero-dot" aria-hidden="true"></span>{esc(hero["eyebrow"])}</p>')
    copy.append(f'<h1>{esc(hero["title"])}</h1>')
    copy += [f'<p class="hero-lede">{rich(text)}</p>' for text in hero["lede"]]
    cta = [store_cta(app, root)]
    if hero.get("secondary"):
        sec = hero["secondary"]
        cta.append(f'<a class="pill" href="{esc(sec["href"])}">{esc(sec["label"])}</a>')
    copy.append(f'<div class="cta-row">{"".join(cta)}</div>')
    return (f'<section class="app-hero wrap"><div class="app-hero-copy">{"".join(copy)}</div>'
            f'{stage_html(app, root)}</section>')


# --- pages ---------------------------------------------------------------------------------------

def app_card(app: dict) -> str:
    slug, name = app["slug"], app["name"]
    if app["status"] == "live":
        extra = (f'<a class="doc-chip" href="{esc(app["app_store_url"])}" aria-label="{esc(name)} on the App Store">'
                 f'{glyph("apple")}App Store</a>')
    else:
        extra = '<span class="soon-pill"><span class="store-soon-dot" aria-hidden="true"></span>Coming soon</span>'
    return (
        f'<li class="app-card"><div class="app-card-head">{app_icon(app, "")}'
        f'<h2><a href="{esc(slug)}/">{esc(name)}</a></h2></div>'
        f'<p class="app-card-desc">{esc(app["index"]["description"])}</p>'
        f'<div class="app-card-foot"><span class="app-card-go" aria-hidden="true">View app{glyph("arrow")}</span>'
        f'{extra}</div></li>'
    )


def build_index(apps: list[dict], site: dict, template: str, year: int) -> None:
    title = site["title"]
    accent = site.get("accent", "")
    if accent and title.endswith(accent):
        heading = f'{esc(title[: -len(accent)])}<span class="grad-text">{esc(accent)}</span>'
    else:
        heading = esc(title)
    body = (
        '<div class="page">\n<div class="hero">\n'
        f'<h1>{heading}</h1>\n<p class="hero-lede">{esc(site["lede"])}</p>\n</div>\n'
        f'<ul class="app-grid">\n{chr(10).join(app_card(app) for app in apps)}\n</ul>\n</div>'
    )
    write(DIST_DIR / "index.html", page(
        template, title=f"{title} | Anlivio Apps", description=site["lede"], canonical=f"{SITE}/",
        root="", body=body, page_kind="is-index", year=year, current_home=CURRENT,
        footer_nav=footer_nav_html("./", all_apps_current=True)))


def build_app(app: dict, template: str, year: int) -> None:
    slug, root = app["slug"], "../"
    sections = list(app.get("sections", []))
    if not any(sec["type"] == "closing" for sec in sections):
        sections.append({"type": "closing"})
    blocks = [hero_html(app, root)]
    for idx, sec in enumerate(sections, start=1):
        blocks.append(SECTION_RENDERERS[sec["type"]](app, sec, idx, root))
    blocks.append(support_section(app))
    appbar = (f'<div class="appbar appbar-plain"><div class="appbar-inner">'
              f'{crumb_nav([("../", "All apps"), (None, app["name"])])}</div></div>')
    write(DIST_DIR / slug / "index.html", page(
        template, title=f"{app['meta']['title']} | Anlivio Apps", description=app["meta"]["description"],
        canonical=f"{SITE}/{slug}/", root=root, body="\n".join(blocks), page_kind="is-app", year=year,
        appbar=appbar, footer_nav=footer_nav_html("../", app), main_class="app-main",
        favicon=url(f"{slug}/favicon-32.png", root), touch_icon=url(f"{slug}/apple-touch-icon.png", root),
        app_store_id=app.get("app_store_url", "").rpartition("/id")[2] if app.get("smart_banner") else ""))


def build_404(template: str, year: int) -> None:
    body = (
        '<div class="page notfound">\n<p class="nf-code" aria-hidden="true">404</p>\n<h1>Page not found</h1>\n'
        '<p>This page does not exist. Find the app you are looking for in the '
        '<a href="/">list of apps</a>.</p>\n<p><a class="btn" href="/">All apps</a></p>\n</div>'
    )
    write(DIST_DIR / "404.html", page(
        template, title="Page not found | Anlivio Apps", description="Page not found.",
        canonical=f"{SITE}/404.html", root="/", body=body, robots="noindex", page_kind="is-notfound",
        year=year, footer_nav=footer_nav_html("/")))


def write_static(apps: list[dict]) -> None:
    write(DIST_DIR / "CNAME", DOMAIN + "\n")
    write(DIST_DIR / ".nojekyll", "")
    write(DIST_DIR / "robots.txt", f"User-agent: *\nAllow: /\n\nSitemap: {SITE}/sitemap.xml\n")
    urls = ["/"] + [f"/{app['slug']}/" for app in apps]
    entries = "".join(f"  <url><loc>{SITE}{u}</loc></url>\n" for u in urls)
    write(DIST_DIR / "sitemap.xml",
          '<?xml version="1.0" encoding="UTF-8"?>\n'
          f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{entries}</urlset>\n')
    shutil.copytree(ASSETS_DIR, DIST_DIR / "assets", dirs_exist_ok=True)
    for app in apps:  # each app's images and favicons; the content file stays out of dist/
        shutil.copytree(APPS_DIR / app["slug"], DIST_DIR / app["slug"], dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("app.json"))


def main() -> int:
    ensure_assets()
    apps = load_apps()
    site = json.loads(SITE_FILE.read_text(encoding="utf-8"))
    template = TEMPLATE.read_text(encoding="utf-8")
    year = datetime.date.today().year
    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    build_index(apps, site, template, year)
    for app in apps:
        build_app(app, template, year)
    build_404(template, year)
    write_static(apps)
    print(f"built {len(apps)} apps, {len(apps) + 1} pages -> {DIST_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
