#!/usr/bin/env python3
"""Download the binary inputs required by the build.

The fonts and original game archives are not part of this repository. They
are hosted separately (OSS) and described by assets/manifest.json:

  python tools/fetch_assets.py --dest .
  ASSETS_BASE_URL=https://example.com/splat-assets \
      python tools/fetch_assets.py --dest .

Every file is verified against its SHA-256 before it is moved into place.
An existing file that already matches is skipped, so repeated CI runs and
local rebuilds do not download anything twice.

URL resolution:
  * an entry with an absolute "url" uses it as-is;
  * otherwise the file is fetched from "<base-url>/<path>".
The base URL comes from --base-url, then ASSETS_BASE_URL. A plain local
directory also works; files are copied from it instead of downloaded.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.parse
import urllib.request

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MANIFEST = os.path.join(REPO_ROOT, 'assets', 'manifest.json')
CHUNK = 1 << 20
USER_AGENT = 'splatoon1-sc-patch-builder/1.0'


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(CHUNK), b''):
            h.update(chunk)
    return h.hexdigest()


def is_local_base(base):
    """A plain directory (no URL scheme) is treated as a local asset root."""
    return bool(base) and '://' not in base


def resolve_url(entry, base):
    if entry.get('url'):
        return entry['url']
    if not base:
        raise SystemExit(
            'missing base URL: set ASSETS_BASE_URL or pass --base-url '
            f'(needed for {entry["path"]})')
    return base.rstrip('/') + '/' + urllib.parse.quote(entry['path'])


def verify(path, entry):
    size = entry.get('size')
    if size is not None and os.path.getsize(path) != size:
        return False
    want = entry.get('sha256')
    return not want or sha256_file(path) == want


def install_local(src, dst, entry):
    if not os.path.exists(src):
        raise SystemExit(f'missing local asset: {src}')
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    tmp = dst + '.part'
    shutil.copyfile(src, tmp)
    if not verify(tmp, entry):
        os.remove(tmp)
        raise SystemExit(f'checksum or size mismatch for local asset: {src}')
    os.replace(tmp, dst)


def download(url, dst, entry, retries=3):
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    tmp = dst + '.part'
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as src, \
                    open(tmp, 'wb') as out:
                shutil.copyfileobj(src, out, CHUNK)
            if not verify(tmp, entry):
                raise ValueError('checksum or size mismatch')
            os.replace(tmp, dst)
            return
        except Exception as exc:  # network errors, HTTP errors, bad payload
            if os.path.exists(tmp):
                os.remove(tmp)
            if attempt == retries:
                raise SystemExit(f'failed to fetch {url}: {exc}')
            print(f'  retry {attempt}/{retries - 1} for {entry["path"]}: {exc}',
                  file=sys.stderr)
            time.sleep(2 * attempt)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--manifest', default=DEFAULT_MANIFEST)
    ap.add_argument('--dest', default='.',
                    help='destination root (default: repository root)')
    ap.add_argument('--base-url',
                    default=os.environ.get('ASSETS_BASE_URL', ''),
                    help='asset base URL; defaults to $ASSETS_BASE_URL')
    ap.add_argument('--force', action='store_true',
                    help='download again even if the local file is valid')
    ap.add_argument('--check', action='store_true',
                    help='only verify local files; do not download')
    args = ap.parse_args()

    with open(args.manifest, encoding='utf-8') as f:
        manifest = json.load(f)
    entries = manifest.get('files', [])
    if not entries:
        raise SystemExit(f'no files listed in {args.manifest}')

    base = args.base_url.rstrip('/')
    local = is_local_base(base)
    missing, bad = [], []
    for entry in entries:
        dst = os.path.join(args.dest, entry['path'])
        if os.path.exists(dst) and not args.force:
            if verify(dst, entry):
                print(f'  ok      {entry["path"]}')
                continue
            print(f'  bad     {entry["path"]} (checksum mismatch, re-downloading)',
                  file=sys.stderr)
            if args.check:
                bad.append(entry['path'])
                continue
        elif args.check:
            missing.append(entry['path'])
            continue

        if entry.get('url') or not local:
            print(f'  fetch   {entry["path"]}')
            download(resolve_url(entry, base), dst, entry)
        else:
            print(f'  copy    {entry["path"]}')
            install_local(os.path.join(base, entry['path']), dst, entry)

    if args.check and (missing or bad):
        for p in missing:
            print(f'  missing {p}', file=sys.stderr)
        for p in bad:
            print(f'  corrupt {p}', file=sys.stderr)
        raise SystemExit(1)
    print('assets ready')


if __name__ == '__main__':
    main()
