#!/usr/bin/env python3
"""SZS (Yaz0 + SARC) pack/unpack tool for Wii U / Switch assets.

Usage:
  python szs_tool.py list   <file.szs>
  python szs_tool.py unpack <file.szs> <out_dir>
  python szs_tool.py pack   <in_dir> <out.szs> [--align 0x80] [--no-compress]
"""
import argparse
import os
import struct
from collections import defaultdict


# ---------------- Yaz0 ----------------
def is_yaz0(data):
    return data[:4] == b'Yaz0'


def yaz0_decompress(data):
    if not is_yaz0(data):
        raise ValueError('not Yaz0')
    size = struct.unpack_from('>I', data, 4)[0]
    out = bytearray()
    src = 16
    code = 0
    bits = 0
    while len(out) < size:
        if bits == 0:
            code = data[src]
            src += 1
            bits = 8
        if code & 0x80:
            out.append(data[src])
            src += 1
        else:
            b1 = data[src]
            b2 = data[src + 1]
            src += 2
            dist = ((b1 & 0x0F) << 8) | b2
            cnt = b1 >> 4
            if cnt == 0:
                cnt = data[src] + 0x12
                src += 1
            else:
                cnt += 2
            start = len(out) - (dist + 1)
            if start < 0:
                raise ValueError('bad Yaz0 backref')
            for i in range(cnt):
                out.append(out[start + i])
        code = (code << 1) & 0xFF
        bits -= 1
    if len(out) != size:
        raise ValueError('Yaz0 size mismatch')
    return bytes(out)


def yaz0_compress(data, max_chain=64, align=0):
    """Greedy LZ77 compressor producing a valid Yaz0 stream."""
    n = len(data)
    out = bytearray(b'Yaz0' + struct.pack('>I', n) + struct.pack('>I', align) + b'\0' * 4)
    if n == 0:
        return bytes(out)

    ops = []
    chains = defaultdict(list)
    pos = 0
    max_match = 0x111
    window = 0x1000

    def add(p):
        if p + 2 < n:
            c = chains[data[p:p + 3]]
            c.append(p)
            if len(c) > max_chain:
                del c[0:len(c) - max_chain]

    while pos < n:
        best_len = 0
        best_dist = 0
        if pos + 2 < n:
            cands = chains.get(data[pos:pos + 3])
            if cands:
                limit = pos - window
                maxlen = min(max_match, n - pos)
                for cp in reversed(cands):
                    if cp < limit:
                        break
                    l = 3
                    while l < maxlen and data[cp + l] == data[pos + l]:
                        l += 1
                    if l > best_len:
                        best_len = l
                        best_dist = pos - cp - 1
                        if l == maxlen:
                            break
        if best_len >= 3:
            ops.append((False, best_dist, best_len))
            end = pos + best_len
            for p in range(pos, end):
                add(p)
            pos = end
        else:
            ops.append((True, data[pos], 0))
            add(pos)
            pos += 1

    i = 0
    while i < len(ops):
        code = 0
        body = bytearray()
        for j in range(8):
            if i + j >= len(ops):
                code |= (0x80 >> j)
                continue
            is_lit, a, cnt = ops[i + j]
            if is_lit:
                code |= (0x80 >> j)
                body.append(a)
            else:
                dist = a
                if cnt >= 0x12:
                    body += bytes([(dist >> 8) & 0x0F, dist & 0xFF, cnt - 0x12])
                else:
                    body += bytes([(((cnt - 2) & 0x0F) << 4) | ((dist >> 8) & 0x0F), dist & 0xFF])
        out.append(code)
        out += body
        i += 8
    return bytes(out)


# ---------------- SARC ----------------
def sarc_unpack(data):
    if data[:4] != b'SARC':
        raise ValueError('not SARC')
    bom = data[6:8]
    e = '>' if bom == b'\xfe\xff' else '<'
    file_size, data_off, version = struct.unpack_from(e + 'IIH', data, 8)
    if data[0x14:0x18] != b'SFAT':
        raise ValueError('SFAT missing')
    node_count = struct.unpack_from(e + 'H', data, 0x1A)[0]
    hash_key = struct.unpack_from(e + 'I', data, 0x1C)[0]
    nodes = []
    p = 0x20
    for _ in range(node_count):
        h, attr, start, end = struct.unpack_from(e + 'IIII', data, p)
        nodes.append((h, attr, start, end))
        p += 16
    if data[p:p + 4] != b'SFNT':
        raise ValueError('SFNT missing')
    name_base = p + 8
    files = []
    for (h, attr, start, end) in nodes:
        # Wii U SARC: low 24 bits = name offset / 4; bit 24 = has-data flag.
        name_off = (attr & 0x00FFFFFF) * 4
        q = name_base + name_off
        z = data.index(b'\0', q)
        name = data[q:z].decode('utf-8')
        files.append((name, data[data_off + start:data_off + end]))
    starts = [n[2] for n in nodes]
    import math
    from functools import reduce
    file_align = reduce(math.gcd, starts) if starts else 0x80
    if file_align == 0:
        file_align = 0x80
    return {
        'endian': e, 'version': version, 'data_off': data_off,
        'files': files, 'hash_key': hash_key, 'file_size': file_size,
        'file_align': file_align,
    }


def sarc_pack(files, endian='>', align=0x80, version=0x0100, hash_key=0x65):
    """files: list of (name, bytes). SFAT nodes are sorted by hash."""
    files = sorted(files, key=lambda x: (_sarc_hash(x[0], hash_key), x[0]))
    names = b''
    name_offsets = []
    for name, _ in files:
        name_offsets.append(len(names))
        names += name.encode('utf-8') + b'\0'
        names += b'\0' * ((4 - len(names) % 4) % 4)
    names_padded = names
    sfnt = b'SFNT' + struct.pack(endian + 'HH', 8, 0) + names_padded
    sfat_size = 0x0C + 16 * len(files)
    header_size = 0x14
    sfat_off = header_size
    sfnt_off = sfat_off + sfat_size
    data_off = sfnt_off + len(sfnt)
    data_off = (data_off + align - 1) // align * align

    blobs = []
    cur = 0
    nodes = []
    for (name, d), noff in zip(files, name_offsets):
        start = cur
        blobs.append(d)
        cur += len(d)
        pad = (align - (cur % align)) % align
        if pad:
            blobs.append(b'\0' * pad)
            cur += pad
        nodes.append((_sarc_hash(name, hash_key), (noff // 4) | 0x01000000,
                      start, start + len(d)))

    sfat = b'SFAT' + struct.pack(endian + 'HHI', 0x0C, len(files), hash_key)
    for h, attr, s, e in nodes:
        sfat += struct.pack(endian + 'IIII', h, attr, s, e)

    body = b''.join(blobs)
    total = data_off + len(body)
    header = b'SARC' + struct.pack(endian + 'HHIIHH', header_size,
                                   0xFEFF if endian == '>' else 0xFFFE,
                                   total, data_off, version, 0)
    out = bytearray(header + sfat + sfnt)
    out += b'\0' * (data_off - len(out))
    out += body
    return bytes(out)


def _sarc_hash(name, key=0x65):
    h = 0
    for b in name.encode('utf-8'):
        h = (h * key + b) & 0xFFFFFFFF
    return h


# ---------------- CLI ----------------
def load_any(path):
    raw = open(path, 'rb').read()
    if is_yaz0(raw):
        return yaz0_decompress(raw), True
    return raw, False


def cmd_list(path):
    raw, compressed = load_any(path)
    info = sarc_unpack(raw)
    print(f'compressed={compressed} data_off=0x{info["data_off"]:X} files={len(info["files"])}')
    for name, d in info['files']:
        print(f'  {len(d):>10}  {name}')


def cmd_unpack(path, outdir):
    raw, compressed = load_any(path)
    info = sarc_unpack(raw)
    os.makedirs(outdir, exist_ok=True)
    for name, d in info['files']:
        dst = os.path.join(outdir, name.replace('/', os.sep))
        if os.path.dirname(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, 'wb').write(d)
    print(f'unpacked {len(info["files"])} files -> {outdir} '
          f'(compressed={compressed}, endian={info["endian"]})')


def cmd_pack(indir, outpath, align=0x80, compress=True, endian='>'):
    files = []
    for root, dirs, fs in os.walk(indir):
        dirs.sort()
        fs.sort()
        for f in fs:
            p = os.path.join(root, f)
            rel = os.path.relpath(p, indir).replace(os.sep, '/')
            files.append((rel, open(p, 'rb').read()))
    files.sort(key=lambda x: x[0])
    raw = sarc_pack(files, endian=endian, align=align)
    if compress:
        raw = yaz0_compress(raw, align=align)
    os.makedirs(os.path.dirname(os.path.abspath(outpath)), exist_ok=True)
    open(outpath, 'wb').write(raw)
    print(f'packed {len(files)} files -> {outpath} ({len(raw)} bytes, compress={compress})')


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('list')
    p.add_argument('file')
    p = sub.add_parser('unpack')
    p.add_argument('file')
    p.add_argument('outdir')
    p = sub.add_parser('pack')
    p.add_argument('indir')
    p.add_argument('out')
    p.add_argument('--align', default='0x80')
    p.add_argument('--no-compress', action='store_true')
    p.add_argument('--little', action='store_true')
    a = ap.parse_args()
    if a.cmd == 'list':
        cmd_list(a.file)
    elif a.cmd == 'unpack':
        cmd_unpack(a.file, a.outdir)
    else:
        cmd_pack(a.indir, a.out, int(a.align, 0), not a.no_compress,
                 '<' if a.little else '>')


if __name__ == '__main__':
    main()
