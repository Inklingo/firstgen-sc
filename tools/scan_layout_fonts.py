#!/usr/bin/env python3
"""Scan Layout.pack BFLYT panes and collect the characters each font renders.

Outputs work/layout_font_chars.json:
  {"GambitMain": "...", "GambitL": "...", "GambitMsg": "...",
   "GambitL_files": [...], "literal_by_font": {...}}
"""
import argparse
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import szs_tool

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PACK = os.path.join(REPO_ROOT, 'game', 'content', 'Pack', 'Layout.pack')
DEFAULT_WORK = os.path.join(REPO_ROOT, 'work', 'layout_pack')
DEFAULT_JSON = os.path.join(REPO_ROOT, 'work', 'layout_font_chars.json')


def fonts_of(bflyt):
    hs = struct.unpack_from('>H', bflyt, 6)[0]
    o = hs
    while o + 0x10 <= len(bflyt):
        magic = bflyt[o:o + 4]
        size = struct.unpack_from('>I', bflyt, o + 4)[0]
        if magic == b'fnl1':
            cnt = struct.unpack_from('>H', bflyt, o + 8)[0]
            base = o + 0xC
            names = []
            for i in range(cnt):
                off = struct.unpack_from('>I', bflyt, base + i * 4)[0]
                q = base + off
                e = bflyt.index(b'\0', q)
                names.append(bflyt[q:e].decode('utf-8', 'replace'))
            return names
        o += size
        if not size:
            break
    return []


def pane_texts(bflyt):
    fonts = fonts_of(bflyt)
    out = []
    hs = struct.unpack_from('>H', bflyt, 6)[0]
    o = hs
    while o + 0x10 <= len(bflyt):
        magic = bflyt[o:o + 4]
        size = struct.unpack_from('>I', bflyt, o + 4)[0]
        if magic == b'txt1':
            pane = o + 8
            if pane + 0x60 <= o + size:
                fi = struct.unpack_from('>H', bflyt, pane + 0x52)[0]
                to = struct.unpack_from('>I', bflyt, pane + 0x5C)[0]
                name = '?'
                if fi < len(fonts):
                    name = fonts[fi].replace('.bffnt', '')
                if to:
                    q = o + to
                    e = q
                    while e + 1 < len(bflyt) and bflyt[e:e + 2] != b'\0\0':
                        e += 2
                    txt = bflyt[q:e].decode('utf-16-be', 'replace')
                    out.append((name, txt))
        o += size
        if not size:
            break
    return out


def visible_chars(t):
    return [c for c in t if ord(c) >= 0x20 and ord(c) not in (0xFFFE, 0xFFFF, 0xFFFD)
            and not (0xD800 <= ord(c) <= 0xDFFF)]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--pack', default=DEFAULT_PACK,
                    help='Layout.pack path (default: %(default)s)')
    ap.add_argument('--work', default=DEFAULT_WORK,
                    help='directory for unpacked layouts (default: %(default)s)')
    ap.add_argument('--json', default=DEFAULT_JSON,
                    help='output JSON path (default: %(default)s)')
    args = ap.parse_args()

    os.makedirs(args.work, exist_ok=True)
    if not os.listdir(args.work):
        info = szs_tool.sarc_unpack(open(args.pack, 'rb').read())
        for n, x in info['files']:
            p = os.path.join(args.work, n.replace('/', os.sep))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, 'wb').write(x)
    literal = {}
    l_files = set()
    for dp, _, fs in os.walk(args.work):
        for f in fs:
            if not f.endswith('.szs'):
                continue
            p = os.path.join(dp, f)
            raw = open(p, 'rb').read()
            if raw[:4] == b'Yaz0':
                raw = szs_tool.yaz0_decompress(raw)
            try:
                outer = szs_tool.sarc_unpack(raw)
            except Exception:
                continue
            bflyts = []
            for n, x in outer['files']:
                if n.endswith('.bflyt'):
                    bflyts.append(x)
                elif n.endswith('.arc'):
                    try:
                        inner = szs_tool.sarc_unpack(x)
                        bflyts += [y for m, y in inner['files'] if m.endswith('.bflyt')]
                    except Exception:
                        pass
            for bf in bflyts:
                for font, txt in pane_texts(bf):
                    for c in visible_chars(txt):
                        literal.setdefault(font, set()).add(c)
                    if font == 'GambitL':
                        l_files.add(os.path.splitext(f)[0])
    out = {
        'literal_by_font': {k: ''.join(sorted(v)) for k, v in literal.items()},
        'GambitL_files': sorted(l_files),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
    with open(args.json, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    for k, v in literal.items():
        print(k, len(v))
    print('GambitL layouts:', len(l_files))


if __name__ == '__main__':
    main()
