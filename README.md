# Anlivio apps site

Static site for [apps.anlivio.com](https://apps.anlivio.com): the main (landing) page of each Anlivio
iOS app at `/<app>/`, an index of apps at `/`, and a 404 page. Plain HTML and CSS, no JavaScript, no
external requests. The same look as the legal site (legal.anlivio.com).

## Build

Python 3.9 or newer, standard library only.

```
python3 tools/assets.py        # copy icons, screenshots, favicons, badge into assets/ and apps/
python3 build.py               # site.json + apps/*/app.json + templates/ + assets/ -> dist/
python3 tools/verify.py --build   # build, then every check
```

`tools/assets.py` copies files from a checkout of the Pantheon repository (`$PANTHEON_BACKEND`, or a
`pantheon_backend` folder next to this one) without converting them. The copied files are committed,
so CI and `build.py` need no checkout. `build.py` runs `tools/assets.py` only when a file is missing.

Checks (`tools/verify.py`, exit code 0 = passed):

| Flag | What it checks |
|---|---|
| `--build` | builds first, then runs all groups below |
| (none) | structure, links, parity, offline, public against the existing `dist/` |
| `--parity` | every text string of `apps/*/app.json` and `site.json` appears verbatim in the old pages (needs the Pantheon checkout; skipped in a full run when it is absent) |
| `--offline` | no scripts, event handlers, inline styles, external requests, `url()` or `@import` |
| `--public` | no local paths, private identity, infrastructure words or IP addresses |

## Layout

```
site.json                 index heading and lede
apps/<slug>/app.json      all text of one app page (schema below)
apps/<slug>/              that app's images, favicons and large icon (published as /<slug>/...)
assets/products.css       the stylesheet; assets/icons/, logo, favicons, app-store-badge.svg
templates/page.html       page frame (header, footer)
build.py                  builds dist/
tools/assets.py, tools/verify.py
```

`dist/` also gets `CNAME` (apps.anlivio.com), `.nojekyll`, `404.html`, `robots.txt` and `sitemap.xml`.
Images and the stylesheet are linked with `?v=<sha256 prefix>`, so a changed file is a new URL.

## Content schema: `apps/<slug>/app.json`

```
slug, name, order, status: live | coming_soon, app_store_url (required when live)
smart_banner: true                        optional: Safari shows its App Store banner on the page
meta:   { title, description }              page <title> and meta description
index:  { description }                     the card text on the index
hero:   { eyebrow?, title, lede: [text], secondary?: {label, href},
          media: { kind: framed | render | icon, src?, dark?, alt?, width?, height?, anchor? },
          stage_note?, graticule? }
sections: ordered list of
  { type: facts, style: stat | spec, label?, items: [{value, label}] }
  { type: features, eyebrow?, title?, sub?, columns: 3 | 4,
    items: [{title, text?, marker?, span?, trail?: {label?, items, sep, code?},
             chips?: [{text, highlight?}], tags?: [text]}] }
  { type: steps, title, sub?, items: [text] }
  { type: gallery, label, note?, items: [{src, dark?, alt, caption, width, height, center?}] }
  { type: band, id?, eyebrow?, title, text?: [text], points?: [text],
    actions?: [{label, href, kind: link | button}] }
  { type: callouts, items: [{title, text}] }
  { type: closing, title?, text? }          added automatically (app name + store badge) when absent
support: { email, text? }                   privacy and terms links come from the slug
```

Text is plain; only `<em>` is allowed inside `hero.lede`. File names in `src` and `dark` are relative to
`apps/<slug>/`. A missing field or file fails the build.

## Deploy

GitHub Pages from `.github/workflows/pages.yml`: pull requests run `tools/verify.py --build`; a push to
`main` runs it again and deploys `dist/`. See `docs/SETUP.md`.
