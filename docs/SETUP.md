# Setup and operations

## Hosting

- GitHub Pages, source "GitHub Actions" (workflow `.github/workflows/pages.yml`).
- Custom domain `apps.anlivio.com`: a CNAME record at the DNS provider pointing to the GitHub Pages
  host of the account, and the domain entered in the repository's Pages settings. `build.py` writes
  `dist/CNAME` so a deploy keeps the setting. Enable "Enforce HTTPS" once the certificate is issued.
- The workflow deploys only from `refs/heads/main`; pull requests only build and verify.

## Adding or changing an app

1. Create `apps/<slug>/app.json` (schema in `README.md`) and add the source files to `tools/assets.py`.
2. Add the slug to `REQUIRED_APPS` in `build.py` and the order key (`order`) to place it on the index.
3. Run `python3 tools/assets.py`, then `python3 tools/verify.py --build`.

A screenshot change is a new file content, so its `?v=` URL changes on its own.

## Not served from here

- `app-ads.txt` is not part of this site. The host that served it before must keep serving it at its
  root, whatever redirects replace that host's pages. A copy under this site would not count for
  the ad networks that look it up on the app's own domain.
- Redirects from the old per-app hosts to `https://apps.anlivio.com/<slug>/`, and updates of the
  marketing and support URLs in App Store Connect, are separate steps outside this repository.

## Images

Screenshots keep the format of their source files (webp for atlume, png for oops and rondo). The oops
and rondo images are large PNG files; converting them to webp is a size optimisation that needs an
image tool and is not done by `tools/assets.py`.

`tools/assets.py` does not resize anything. The logo (`assets/anlivio-logo.png`) is copied as it is,
at the size of its source file (printed with its byte size when the script runs). Every PNG is copied
chunk by chunk without its metadata chunks (eXIf, tEXt, iTXt, zTXt, tIME); all other chunks stay
byte for byte. A `.png` source that is not a valid PNG stops the script with exit code 1.
`python3 tools/verify.py --public` fails on any PNG under `assets/` or `apps/` that still has those
chunks and on any WebP there with EXIF or XMP chunks.
