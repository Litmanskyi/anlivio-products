#!/usr/bin/env python3
"""Copy the logo, icons, favicons, badge and screenshots from the Pantheon checkout into this repo.

    python3 tools/assets.py

Python standard library only; works from any directory (paths come from this file's location).
The Pantheon checkout is $PANTHEON_BACKEND, or "pantheon_backend" next to this repository.

Files are copied as they are (no format conversion, no resizing), so running it again rewrites the
same bytes. The one change: a PNG is copied chunk by chunk without its metadata chunks (eXIf, tEXt,
iTXt, zTXt, tIME); every other chunk, pHYs included, is kept whole and in order. The wordmark is
therefore copied at the size of its source. Every file is printed with its byte size. Exits 1 when
the checkout or any source file is missing, or when a .png is not a valid PNG.

    assets/anlivio-logo.png  favicon-32x32.png  apple-touch-icon.png  app-store-badge.svg
    assets/icons/<slug>.webp                      small app icons (256 px)
    apps/<slug>/favicon-32.png  apple-touch-icon.png  icon.png    per-app favicons, large icon
    apps/atlume/img/*.webp, apps/rondo/img/home.png, apps/oops/img/preview.png
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PANTHEON = Path(os.environ.get("PANTHEON_BACKEND") or ROOT.parent / "pantheon_backend")

SLUGS = ("atlume", "backtalk", "greekverse", "oops", "rondo")
BADGE_SOURCES = ("atlume", "backtalk", "oops", "rondo")  # greekverse has no badge file
ATLUME_SCREENS = tuple(
    f"{name}-{mode}.webp" for name in ("map", "history-trips", "map-countries") for mode in ("light", "dark")
)

BRAND = "anlivio/resources"
# (source relative to the Pantheon checkout, destination relative to this repository)
COPIES: list[tuple[str, str]] = [
    (f"{BRAND}/logo-white.png", "assets/anlivio-logo.png"),
    (f"{BRAND}/favicon/favicon-32x32.png", "assets/favicon-32x32.png"),
    (f"{BRAND}/favicon/apple-touch-icon.png", "assets/apple-touch-icon.png"),
    ("atlume/web/public/app-store-badge.svg", "assets/app-store-badge.svg"),
]
for _slug in SLUGS:
    COPIES += [
        (f"anlivio/ui/public/icons/{_slug}.webp", f"assets/icons/{_slug}.webp"),
        (f"{_slug}/web/public/favicon-32.png", f"apps/{_slug}/favicon-32.png"),
        (f"{_slug}/web/public/apple-touch-icon.png", f"apps/{_slug}/apple-touch-icon.png"),
        (f"{_slug}/web/public/app-icon.png", f"apps/{_slug}/icon.png"),
    ]
COPIES += [(f"atlume/web/src/assets/{n}", f"apps/atlume/img/{n}") for n in ATLUME_SCREENS]
COPIES += [
    ("rondo/web/public/app-preview.png", "apps/rondo/img/home.png"),
    ("oops/web/src/assets/app-preview.png", "apps/oops/img/preview.png"),
]


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Ancillary chunks that can carry camera, location or editing metadata. pHYs (pixel density) and
# every chunk that affects how the image looks (IHDR, PLTE, IDAT, tRNS, gAMA, cHRM, sRGB, iCCP, ...) stay.
PNG_METADATA_CHUNKS = frozenset({b"eXIf", b"tEXt", b"iTXt", b"zTXt", b"tIME"})


def png_chunks(data: bytes):
    """Yield (type, whole chunk bytes) for each chunk of a PNG; ValueError when it is not valid."""
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("not a PNG (bad signature)")
    pos = len(PNG_SIGNATURE)
    while pos < len(data):
        if pos + 12 > len(data):
            raise ValueError("truncated PNG chunk header")
        length = int.from_bytes(data[pos:pos + 4], "big")
        end = pos + 12 + length  # length, type, data, crc
        if end > len(data):
            raise ValueError("truncated PNG chunk")
        kind = data[pos + 4:pos + 8]
        yield kind, data[pos:end]
        pos = end
        if kind == b"IEND":
            return
    raise ValueError("PNG has no IEND chunk")


def strip_png_metadata(data: bytes) -> bytes:
    """The PNG without its metadata chunks; every other chunk is copied whole, in order."""
    return PNG_SIGNATURE + b"".join(
        chunk for kind, chunk in png_chunks(data) if kind not in PNG_METADATA_CHUNKS)


def copy_file(source: Path, dest: Path) -> None:
    """Copy a file byte for byte; a PNG goes through strip_png_metadata (ValueError if invalid)."""
    if source.suffix.lower() == ".png":
        dest.write_bytes(strip_png_metadata(source.read_bytes()))
    else:
        shutil.copyfile(source, dest)


def check_badges() -> None:
    """The App Store badge is one file for the whole site: report when the app copies differ."""
    digests = {}
    for slug in BADGE_SOURCES:
        source = PANTHEON / slug / "web" / "public" / "app-store-badge.svg"
        if source.is_file():
            digests[slug] = source.read_bytes()
    if len(set(digests.values())) > 1:
        print("note: the app-store-badge.svg files differ between apps; atlume's copy is used")
    else:
        print(f"badge: {len(digests)} source files are identical")


def main() -> int:
    if not PANTHEON.is_dir():
        print(f"error: Pantheon checkout not found at {PANTHEON} (set PANTHEON_BACKEND)")
        return 1
    missing = [rel for rel, _ in COPIES if not (PANTHEON / rel).is_file()]
    if missing:
        for rel in missing:
            print(f"error: source file missing: {rel}")
        return 1

    for rel, dest_rel in COPIES:
        dest = ROOT / dest_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            copy_file(PANTHEON / rel, dest)
        except ValueError as err:
            print(f"error: {rel}: {err}")
            return 1
        print(f"{dest_rel}: {dest.stat().st_size} bytes")
    check_badges()
    print(f"copied {len(COPIES)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
