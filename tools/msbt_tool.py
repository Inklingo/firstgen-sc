#!/usr/bin/env python3
"""MSBT (Message Studio Binary Text, Wii U / Cafe v3) parser and rebuilder.

Layout reverse-engineered from Splatoon 1 messages:
  Section header is 0x10 bytes: magic, data_size, 0, 0.
  Data follows at +0x10; next section = align16(offset + 0x10 + data_size).
  LBL1 data: u32 bucket_count; buckets {u32 label_count, u32 offset};
             label blob at data+offset: u8 len, name bytes, u32 text_index.
  TXT2 data: u32 string_count; u32 offsets[]; strings at data+offset
             (UTF-16BE when encoding byte is 1, null terminated).
  ATR1/TSY1 kept verbatim.

Usage:
  python msbt_tool.py info <file.msbt>
  python msbt_tool.py dump <file.msbt> <out.json>
  python msbt_tool.py build <in.json> <out.msbt>
  python msbt_tool.py validate <file-or-dir>
"""
import argparse
import json
import os
import struct
import sys

MAGIC = b'MsgStdBn'
SECTION_MAGICS = {b'LBL1', b'ATO1', b'ATR1', b'TXT2', b'TSY1', b'TSY2'}


def align(x, n):
    return (x + n - 1) // n * n


class Section:
    def __init__(self, magic, data, raw):
        self.magic = magic
        self.data = data
        self.raw = raw


def parse_msbt(data):
    if data[:8] != MAGIC:
        raise ValueError('not MSBT')
    bom = data[8:10]
    if bom == b'\xfe\xff':
        e = '>'
    elif bom == b'\xff\xfe':
        e = '<'
    else:
        raise ValueError('unsupported BOM %r' % bom)
    encoding = data[0x0C]
    version = data[0x0D]
    section_count = struct.unpack_from(e + 'H', data, 0x0E)[0]
    # Wii U MSBT stores the file size at 0x12.  (0x14 is where some other
    # revisions put it; keep that as a fallback for robustness.)
    file_size = struct.unpack_from(e + 'I', data, 0x12)[0]
    if file_size != len(data):
        alt = struct.unpack_from(e + 'I', data, 0x14)[0]
        if alt == len(data):
            file_size = alt
    sections = []
    off = 0x20
    for _ in range(section_count):
        if off + 0x10 > len(data):
            raise ValueError('section header out of bounds')
        magic = data[off:off + 4]
        size = struct.unpack_from(e + 'I', data, off + 4)[0]
        body = data[off + 0x10:off + 0x10 + size]
        sections.append(Section(magic, body, data[off:off + 0x10 + size]))
        off = align(off + 0x10 + size, 0x10)
    labels = []           # index -> name
    texts = []            # index -> str
    txt2_first_pass = None
    for sec in sections:
        if sec.magic == b'LBL1':
            labels = parse_lbl1(sec.data, e)
        elif sec.magic == b'TXT2':
            txt2_first_pass = parse_txt2(sec.data, encoding, e)
    if txt2_first_pass is None:
        raise ValueError('no TXT2 section')
    texts = txt2_first_pass
    # Map labels; some entries may be missing if label table is sparse.
    by_index = {}
    for name, idx in labels:
        if idx < len(texts) and idx not in by_index:
            by_index[idx] = name
    return {
        'encoding': encoding,
        'endian': e,
        'version': version,
        'file_size': file_size,
        'sections': sections,
        'labels': labels,
        'texts': texts,
        'order': [name for name, idx in labels],
        'label_by_index': by_index,
    }


def parse_lbl1(body, e='>'):
    if len(body) < 4:
        return []
    bucket_count = struct.unpack_from(e + 'I', body, 0)[0]
    out = []
    for i in range(bucket_count):
        p = 4 + i * 8
        if p + 8 > len(body):
            break
        count, offset = struct.unpack_from(e + 'II', body, p)
        q = offset
        for _ in range(count):
            if q >= len(body):
                break
            n = body[q]
            name = body[q + 1:q + 1 + n].decode('utf-8')
            idx = struct.unpack_from(e + 'I', body, q + 1 + n)[0]
            out.append((name, idx))
            q += 1 + n + 4
    return out


def parse_txt2(body, encoding, e='>'):
    if len(body) < 4:
        return []
    count = struct.unpack_from(e + 'I', body, 0)[0]
    offsets = list(struct.unpack_from(e + 'I' * count, body, 4))
    strings = []
    for i, o in enumerate(offsets):
        start = o
        end = offsets[i + 1] if i + 1 < count else len(body)
        if start >= len(body):
            strings.append('')
            continue
        # String length is defined by the offset table; embedded 0x0000 bytes
        # are control-code parameters, not terminators.
        raw = body[start:end]
        raw = raw.rstrip(b'\xab')
        if encoding == 0:
            if raw.endswith(b'\x00'):
                raw = raw[:-1]
            s = raw.decode('utf-8', 'replace')
        else:
            if len(raw) % 2:
                raw = raw[:-1]
            s = raw.decode('utf-16-be' if e == '>' else 'utf-16-le', 'replace')
            # Remove exactly one string terminator.  Do NOT rstrip all NULs:
            # control-tag parameters may legitimately end in 0x0000.
            if s.endswith('\x00'):
                s = s[:-1]
        strings.append(s)
    return strings


def build_lbl1(labels):
    # Keep the exact label table layout: buckets are (count, offset) with
    # consecutive label blobs. We rebuild a single bucket per unique offset
    # grouping if the source JSON provides the original raw LBL1 instead.
    raise NotImplementedError


def pack_txt2(strings, encoding, e='>'):
    count = len(strings)
    header_len = 4 + 4 * count
    blobs = []
    offsets = []
    cur = header_len
    for s in strings:
        offsets.append(cur)
        if encoding == 0:
            b = s.encode('utf-8') + b'\x00'
        else:
            b = s.encode('utf-16-be') + b'\x00\x00'
        blobs.append(b)
        cur += len(b)
    out = bytearray()
    out += struct.pack(e + 'I', count)
    for o in offsets:
        out += struct.pack(e + 'I', o)
    for b in blobs:
        out += b
    # pad data to 0x10 (section header rounds up anyway; keep 4 align)
    while len(out) % 4:
        out.append(0xAB)
    return bytes(out)


def build_msbt(orig, texts):
    """Rebuild an MSBT changing only the TXT2 strings (by index)."""
    if len(texts) != len(orig['texts']):
        raise ValueError('text count mismatch: %d != %d' % (len(texts), len(orig['texts'])))
    encoding = orig['encoding']
    header = bytearray(orig['sections'] and b'' or b'')
    # Reassemble sections in original order.
    new_sections = []
    for sec in orig['sections']:
        if sec.magic == b'TXT2':
            body = pack_txt2(texts, encoding)
            new_sections.append((b'TXT2', body))
        else:
            new_sections.append((sec.magic, sec.data))
    out = bytearray(0x20)
    out[0:0x20] = b'\x00' * 0x20
    out[0:8] = MAGIC
    out[8:10] = b'\xfe\xff'
    out[0x0A] = 0
    out[0x0B] = 0
    out[0x0C] = encoding
    out[0x0D] = orig['version']
    out[0x0E:0x10] = struct.pack('>H', len(new_sections))
    # 0x10..0x13 unknown zero
    while len(out) < 0x20:
        out.append(0)
    for magic, body in new_sections:
        off = len(out)
        out += magic
        out += struct.pack('>I', len(body))
        out += b'\x00' * 8
        out += body
        pad = align(len(out), 0x10) - len(out)
        out += b'\xab' * pad
    # Wii U MSBT: file size lives at 0x12 (0x10..0x11 stay reserved).
    struct.pack_into('>I', out, 0x12, len(out))
    return bytes(out)


def cmd_info(path):
    d = open(path, 'rb').read()
    m = parse_msbt(d)
    print(f'{path}: encoding={m["encoding"]} version={m["version"]} '
          f'sections={[s.magic.decode() for s in m["sections"]]} '
          f'labels={len(m["labels"])} texts={len(m["texts"])}')
    if m['labels']:
        print(' first labels:', m['labels'][:5])
    for i, t in enumerate(m['texts'][:3]):
        print(f'  [{i}] {t!r}')


def dump_json(path, out):
    d = open(path, 'rb').read()
    m = parse_msbt(d)
    obj = {
        'source': path,
        'encoding': m['encoding'],
        'endian': m['endian'],
        'version': m['version'],
        'labels': [{'name': n, 'index': i} for n, i in m['labels']],
        'texts': m['texts'],
        # raw non-TXT2 sections, so build can be lossless
        'raw_sections': [
            {'magic': s.magic.decode(), 'data': s.data.hex()}
            for s in m['sections'] if s.magic != b'TXT2'
        ],
        'section_order': [s.magic.decode() for s in m['sections']],
    }
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    print(f'dumped {len(m["texts"])} texts -> {out}')


def build_json(inp, out):
    obj = json.load(open(inp, encoding='utf-8'))
    out_bytes = bytearray(0x20)
    out_bytes[0:8] = MAGIC
    out_bytes[8:10] = b'\xfe\xff'
    out_bytes[0x0C] = obj['encoding']
    out_bytes[0x0D] = obj['version']
    sections = []
    for magic in obj['section_order']:
        if magic == 'TXT2':
            body = pack_txt2(obj['texts'], obj['encoding'], e)
        else:
            raw = next(r for r in obj['raw_sections'] if r['magic'] == magic)
            body = bytes.fromhex(raw['data'])
        sections.append((magic.encode(), body))
    struct.pack_into(e + 'H', out_bytes, 0x0E, len(sections))
    for magic, body in sections:
        out_bytes += magic + struct.pack('>I', len(body)) + b'\x00' * 8 + body
        pad = align(len(out_bytes), 0x10) - len(out_bytes)
        out_bytes += b'\xab' * pad
    struct.pack_into(e + 'I', out_bytes, 0x14, len(out_bytes))
    open(out, 'wb').write(bytes(out_bytes))
    print(f'built -> {out} ({len(out_bytes)} bytes)')


def cmd_validate(path):
    files = []
    if os.path.isdir(path):
        for root, _, fs in os.walk(path):
            for f in fs:
                if f.lower().endswith('.msbt'):
                    files.append(os.path.join(root, f))
    else:
        files = [path]
    bad = 0
    total_texts = 0
    for f in sorted(files):
        try:
            m = parse_msbt(open(f, 'rb').read())
            idxs = [i for _, i in m['labels']]
            if idxs and (min(idxs) != 0 or max(idxs) >= len(m['texts'])):
                raise ValueError('bad label index range %d..%d / %d texts' %
                                 (min(idxs), max(idxs), len(m['texts'])))
            # rebuild and reparse to ensure round trip
            b = build_msbt(m, m['texts'])
            m2 = parse_msbt(b)
            assert m2['texts'] == m['texts']
            total_texts += len(m['texts'])
        except Exception as e:
            bad += 1
            print(f'FAIL {f}: {e}')
    print(f'validated {len(files)} files, {total_texts} texts, {bad} failures')


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('info'); p.add_argument('file')
    p = sub.add_parser('dump'); p.add_argument('file'); p.add_argument('out')
    p = sub.add_parser('build'); p.add_argument('json'); p.add_argument('out')
    p = sub.add_parser('validate'); p.add_argument('path')
    a = ap.parse_args()
    if a.cmd == 'info': cmd_info(a.file)
    elif a.cmd == 'dump': dump_json(a.file, a.out)
    elif a.cmd == 'build': build_json(a.json, a.out)
    else: cmd_validate(a.path)


if __name__ == '__main__':
    main()
