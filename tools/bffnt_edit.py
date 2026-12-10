#!/usr/bin/env python3
"""Edit Cafe BFFNT fonts in-place: preserve original glyphs, replace/add CJK.

The texture format used by Splatoon 1 fonts is BC4_UNORM (TGLP format 0x0C)
stored as GX2 2D macro-tiled data (4 banks / 2 pipes, THIN1), with the image
flipped vertically.  This module decodes/encodes that layout exactly.

Strategy for GambitMain / GambitMsg:
  * keep every original non-kanji glyph and its glyph index (Latin, kana,
    symbols, including symbols absent from BlitzBold.otf)
  * remove kanji from the character map (unused texture slots are left alone
    so original glyph bitmaps are never recompressed)
  * append newly rendered Chinese glyphs on new sheets and extend CWDH/CMAP
  * keep the original KRNG block (indices of preserved glyphs are unchanged)

Strategy for GambitL:
  * fully subset: only glyphs used by GambitL planes are repacked into new
    sheets, with new indices and a new CWDH/CMAP (no KRNG).
"""
import os
import struct

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# Default font directory. The CLI always calls configure() with the directory
# passed via --fonts, so these defaults only matter when this module is run
# standalone. Override with SPLAT_FONTS_DIR or place the fonts in <repo>/fonts.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT_DIR = os.environ.get('SPLAT_FONTS_DIR') or os.path.join(_REPO_ROOT, 'fonts')


def _font(name):
    return os.path.join(FONT_DIR, name)

# ---------------------------------------------------------------- BC4 + GX2
def _pidx(x, y):
    b0 = x & 1
    b1 = y & 1
    b2 = (x & 2) >> 1
    b3 = (x & 4) >> 2
    b4 = (y & 2) >> 1
    b5 = (y & 4) >> 2
    return (b5 << 5) | (b4 << 4) | (b3 << 3) | (b2 << 2) | (b1 << 1) | b0


def _macro_addr(bx, by, swizzle=0, pitch_blocks=256):
    pi = _pidx(bx, by)
    pipe = ((by >> 3) ^ (bx >> 3)) & 1
    bn = (by >> 4) & 3
    bn = ((bn >> 1) | (bn << 1)) & 3
    bn ^= (bx >> 3)
    bank = bn & 3
    bp = ((pipe + 2 * bank) ^ swizzle) % 8
    pipe = bp % 2
    bank = bp // 2
    macro_tile_bytes = 4096
    mt = ((bx // 32) + (pitch_blocks // 32) * (by // 16)) * macro_tile_bytes
    mso = (mt >> 3) + 8 * pi
    return (((mso & ~255) << 3) | (mso & 255)) | (pipe << 8) | (bank << 9)


def decode_sheet(data, w=1024, h=1024, flip=True, slice_index=0):
    img = np.zeros((h, w), np.uint8)
    bw, bh = w // 4, h // 4
    sw = ((slice_index * 2) & 7)
    for by in range(bh):
        for bx in range(bw):
            off = _macro_addr(bx, by, sw)
            block = data[off:off + 8]
            img[by * 4:by * 4 + 4, bx * 4:bx * 4 + 4] = _bc4_decode(block)
    if flip:
        img = img[::-1]
    return img


def encode_sheet(img, flip=True, slice_index=0):
    if flip:
        img = img[::-1]
    h, w = img.shape
    out = bytearray(w * h // 2)
    bw, bh = w // 4, h // 4
    sw = ((slice_index * 2) & 7)
    for by in range(bh):
        for bx in range(bw):
            block = _bc4_encode(img[by * 4:by * 4 + 4, bx * 4:bx * 4 + 4])
            off = _macro_addr(bx, by, sw)
            out[off:off + 8] = block
    return bytes(out)


def _bc4_decode(block):
    a0, a1 = block[0], block[1]
    if a0 > a1:
        pal = [a0, a1] + [int(((7 - i) * a0 + i * a1) / 7) for i in range(1, 7)]
    else:
        pal = [a0, a1] + [int(((5 - i) * a0 + i * a1) / 5) for i in range(1, 5)] + [0, 255]
    bits = int.from_bytes(block[2:8], 'little')
    out = np.zeros((4, 4), np.uint8)
    for y in range(4):
        for x in range(4):
            out[y, x] = pal[(bits >> (3 * (y * 4 + x))) & 7]
    return out


def _bc4_encode(block):
    vals = block.astype(np.int32).flatten()
    lo, hi = int(vals.min()), int(vals.max())
    if hi == lo:
        return bytes([hi, hi, 0, 0, 0, 0, 0, 0])
    best = None
    for a0, a1 in ((hi, lo), (lo, hi)):
        if a0 > a1:
            pal = [a0, a1] + [int(((7 - i) * a0 + i * a1) / 7) for i in range(1, 7)]
        else:
            pal = [a0, a1] + [int(((5 - i) * a0 + i * a1) / 5) for i in range(1, 5)] + [0, 255]
        idx = [min(range(8), key=lambda k: abs(pal[k] - v)) for v in vals]
        err = sum(abs(pal[k] - v) for k, v in zip(idx, vals))
        if best is None or err < best[0]:
            best = (err, a0, a1, idx)
    _, a0, a1, idx = best
    bits = 0
    for i, k in enumerate(idx):
        bits |= k << (3 * i)
    return bytes([a0, a1]) + bits.to_bytes(6, 'little')


# ---------------------------------------------------------------- BFFNT parse
class Bffnt:
    def __init__(self, data):
        self.d = data
        assert data[:4] == b'FFNT'
        self.e = '>' if data[4:6] == b'\xfe\xff' else '<'
        self.header_size = self.u16(6)
        self.version = self.u32(8)
        self.file_size = self.u32(0x0C)
        self.block_count = self.u16(0x10)
        self.blocks = {}
        off = self.header_size
        for _ in range(self.block_count):
            magic = data[off:off + 4]
            size = self.u32(off + 4)
            self.blocks[magic] = (off, size)
            off += size
        self._parse_finf()
        self._parse_tglp()
        self._parse_cwdh()
        self._parse_cmap()

    def u16(self, o):
        return struct.unpack_from(self.e + 'H', self.d, o)[0]

    def u32(self, o):
        return struct.unpack_from(self.e + 'I', self.d, o)[0]

    def _parse_finf(self):
        o, size = self.blocks[b'FINF']
        self.finf_size = size
        self.font_type = self.d[o + 8]
        self.height = self.d[o + 9]
        self.width = self.d[o + 10]
        self.ascent = self.d[o + 11]
        self.linefeed = self.u16(o + 12)
        self.alter_index = self.u16(o + 14)
        self.default_left = self.d[o + 16]
        self.default_glyph_width = self.d[o + 17]
        self.default_char_width = self.d[o + 18]
        self.encoding = self.d[o + 19]
        self.tglp_off = self.u32(o + 0x14) - 8
        self.cwdh_off = self.u32(o + 0x18) - 8
        self.cmap_off = self.u32(o + 0x1C) - 8

    def _parse_tglp(self):
        o, size = self.blocks[b'TGLP']
        self.cell_w = self.d[o + 8]
        self.cell_h = self.d[o + 9]
        self.sheet_count = self.d[o + 10]
        self.max_char_width = self.d[o + 11]
        self.sheet_size = self.u32(o + 12)
        self.baseline = self.u16(o + 16)
        self.format = self.u16(o + 18)
        self.grid_cols = self.u16(o + 20)   # number of columns
        self.grid_rows = self.u16(o + 22)   # number of rows
        self.sheet_w = self.u16(o + 24)
        self.sheet_h = self.u16(o + 26)
        self.sheet_off = self.u32(o + 28)
        # Each cell occupies cell_w/cell_h pixels plus a one-pixel gutter on
        # the right/bottom.  This was verified empirically against all
        # original sheets (glyph ink never crosses cell+1 boundaries).
        self.stride_x = self.cell_w + 1
        self.stride_y = self.cell_h + 1
        self.sheets = [self.d[self.sheet_off + i * self.sheet_size:
                              self.sheet_off + (i + 1) * self.sheet_size]
                       for i in range(self.sheet_count)]

    def _parse_cwdh(self):
        o, size = self.blocks[b'CWDH']
        self.cwdh_start = self.u16(o + 8)
        self.cwdh_end = self.u16(o + 10)
        self.cwdh_size = size
        self.widths = []
        p = o + 0x10
        for _ in range(self.cwdh_end - self.cwdh_start + 1):
            left = struct.unpack_from('b', self.d, p)[0]
            self.widths.append((left, self.d[p + 1], self.d[p + 2]))
            p += 3
        self.cwdh_next = self.u32(o + 12)

    def _parse_cmap(self):
        self.charmap = {}
        o = self.cmap_off
        while True:
            begin = self.u16(o + 8)
            end = self.u16(o + 10)
            method = self.u16(o + 12)
            nxt = self.u32(o + 16)
            p = o + 0x14
            if method == 0:
                offset = self.u16(p)
                for c in range(begin, end + 1):
                    self.charmap[c] = c - begin + offset
            elif method == 1:
                for i, c in enumerate(range(begin, end + 1)):
                    idx = struct.unpack_from(self.e + 'h', self.d, p + 2 * i)[0]
                    if idx != -1:
                        self.charmap[c] = idx
            elif method == 2:
                n = self.u16(p)
                p += 2
                for _ in range(n):
                    c = self.u16(p)
                    idx = struct.unpack_from(self.e + 'h', self.d, p + 2)[0]
                    p += 4
                    if idx != -1:
                        self.charmap[c] = idx
            if nxt == 0:
                break
            o = nxt - 8

    # -- geometry
    def cell_xy(self, index):
        per = self.grid_cols * self.grid_rows
        sheet = index // per
        rem = index % per
        col = rem % self.grid_cols
        row = rem // self.grid_cols
        sx = col * self.stride_x
        sy = row * self.stride_y
        return sheet, sx, sy


def is_kanji(cp):
    return (0x3400 <= cp <= 0x4DBF or 0x4E00 <= cp <= 0x9FFF or
            0xF900 <= cp <= 0xFAFF or 0x20000 <= cp <= 0x2FA1F)


# Fullwidth sentence punctuation in the Chinese art style is condensed: the
# blank space to the right of the ink is removed from the advance.  The
# middle dot (U+00B7) is deliberately excluded.
CROP_PUNCT = set('，、。！？；：…')
# Punctuation whose ink should be optically centred inside the condensed
# advance.  Commas/full stops keep their original left-aligned art style.
CENTER_PUNCT = set('！？：；')


def _crop_punct_metrics(cp, canvas, left, gw, cw):
    """Condense fullwidth punctuation and keep its ink visually centred.

    The original fullwidth glyphs carry a large blank on BOTH sides.  Merely
    cropping the right side leaves the ink stuck to the right edge of the
    condensed advance (e.g. ! : ;), so the character looks too far away from
    the preceding text.  Measure the actual visible ink box and, when the
    left blank clearly exceeds the right one, shift the whole glyph left by
    half the difference.  The advance itself is unchanged, so the spacing
    between consecutive characters stays consistent.
    """
    if chr(cp) not in CROP_PUNCT:
        return left, cw
    ys, xs = np.nonzero(canvas)
    if len(xs) == 0:
        return left, max(1, min(cw, left + gw))
    x0, x1 = int(xs.min()), int(xs.max())
    # Only the pixels inside glyph_width are actually sampled by the game.
    x0 = max(0, x0)
    x1 = min(gw - 1, x1)
    new_cw = max(1, min(cw, left + gw))
    vis_left = left + x0
    vis_right = left + x1
    lb = vis_left
    rb = new_cw - 1 - vis_right
    if chr(cp) in CENTER_PUNCT and lb - rb >= 4:
        left -= (lb - rb) // 2
    return left, new_cw


def render_glyph(ch, font_path, size, stroke, ascent, cell_w, cell_h, fallback_path=None):
    """Render one glyph into a cell canvas. Returns (canvas, left, ink_w)."""
    out = _render_one(ch, font_path, size, stroke, ascent, cell_w, cell_h)
    if out[2] == 0 and fallback_path:
        out = _render_one(ch, fallback_path, size, stroke, ascent, cell_w, cell_h)
    return out


def _render_one(ch, font_path, size, stroke, ascent, cell_w, cell_h):
    while size > 8:
        font = ImageFont.truetype(font_path, size)
        bb = font.getbbox(ch, stroke_width=stroke, anchor='ls')
        shift = max(0, -bb[0])
        if bb[2] - bb[0] <= cell_w and bb[3] - bb[1] <= cell_h and shift + bb[2] <= cell_w:
            break
        size -= 1
    canvas = Image.new('L', (cell_w, cell_h), 0)
    draw = ImageDraw.Draw(canvas)
    draw.text((shift, ascent), ch, font=font, fill=255,
              stroke_width=stroke, stroke_fill=128, anchor='ls')
    a = np.array(canvas)
    nz = np.nonzero(a)
    if len(nz[0]) == 0:
        return a, 0, 0
    x0, x1 = int(nz[1].min()), int(nz[1].max())
    y0, y1 = int(nz[0].min()), int(nz[0].max())
    # keep it inside the cell
    crop = np.zeros_like(a)
    crop[max(0, y0):min(cell_h, y1 + 1), max(0, x0):min(cell_w, x1 + 1)] = \
        a[max(0, y0):min(cell_h, y1 + 1), max(0, x0):min(cell_w, x1 + 1)]
    return crop, max(0, x0), max(0, x1 - x0 + 1)


SPECS = {
    # Render slightly taller than the target ink box, then fit the ink box
    # exactly to the original metrics (see TARGET_METRICS).
    'GambitMain': dict(font=_font('DFZongyi-SC-Otf-W9.otf'),
                       fallback=_font('SourceHanSansSC-Heavy.otf'),
                       size=44, stroke=2),
    'GambitL': dict(font=_font('DFZongyi-SC-Otf-W9.otf'),
                    fallback=_font('SourceHanSansSC-Heavy.otf'),
                    size=98, stroke=6),
    'GambitMsg': dict(font=_font('SourceHanSansSC-Heavy.otf'),
                      size=24, stroke=2),
}


# For Latin/kana that the translation introduces into a subset (especially
# GambitL), use the same font sample as the Switch game rather than the
# Chinese art font.  Sizes/metrics are taken from the original Latin cells.
LATIN_SPECS = {
    'GambitMain': dict(font=_font('BlitzBold.otf'),
                       size=48, baseline=54, x0=-1, cw=None, stroke=2),
    'GambitMsg': dict(font=_font('BlitzBold.otf'),
                      size=30, baseline=32, x0=-1, cw=None, stroke=2),
    'GambitL': dict(font=_font('BlitzBold.otf'),
                    size=104, baseline=119, x0=-4, cw=None, stroke=6),
}


def _align(x, n):
    return (x + n - 1) // n * n


def _build_cmap(mapping):
    codes = sorted(mapping)
    n = len(codes)
    body = struct.pack('>H', n)
    for c in codes:
        body += struct.pack('>Hh', c, mapping[c])
    size = _align(0x14 + len(body), 4)
    out = bytearray(b'CMAP' + struct.pack('>I', size))
    out += struct.pack('>HHHH', 0, 0xFFFF, 2, 0)
    out += struct.pack('>I', 0)
    out += body
    out += b'\xab' * (size - len(out))
    return bytes(out)


def _build_cwdh(entries):
    body = bytearray()
    for left, gw, cw in entries:
        body += struct.pack('bBB', left, gw, cw)
    size = _align(0x10 + len(body), 4)
    out = bytearray(b'CWDH' + struct.pack('>I', size))
    out += struct.pack('>HHI', 0, len(entries) - 1, 0)
    out += body
    out += b'\xab' * (size - len(out))
    return bytes(out)


# Metrics of the original kanji glyphs, measured from the untouched original
# atlases (cell ink box + CWDH left/advance).  New Chinese glyphs are aligned
# to these values so mixed Chinese/Latin text shares one baseline and one
# advance width.
TARGET_METRICS = {
    # baseline: the original Latin baseline (bottom of A/a), measured from
    # the untouched fonts.  CJK glyphs are drawn on this same baseline; do
    # not shift every glyph's ink bottom to one common line (that made 一
    # sit far too low).
    # x0 / gw / cw: median CWDH left bearing, glyph width, advance.
    'GambitMain': dict(baseline=50, x0=0, gw=42, cw=41),
    'GambitMsg':  dict(baseline=30, x0=-2, gw=28, cw=25),
    'GambitL':    dict(baseline=115, x0=-3, gw=100, cw=97),
}


def _extract_original_glyphs(b):
    """Decode every original glyph cell with the real (cell+1) pitch.

    Returns {codepoint: (canvas, left, glyph_width, char_width)}.
    Original kanji are deliberately *not* filtered here; callers decide.
    """
    decoded = [decode_sheet(s, slice_index=i) for i, s in enumerate(b.sheets)]
    out = {}
    for cp, idx in b.charmap.items():
        if idx < b.cwdh_start or idx > b.cwdh_end:
            continue
        sheet, x, y = b.cell_xy(idx)
        if not (0 <= sheet < len(decoded)):
            continue
        canvas = decoded[sheet][y:y + b.cell_h, x:x + b.cell_w].copy()
        left, gw, cw = b.widths[idx - b.cwdh_start]
        out[cp] = (canvas, left, gw, cw)
    return out


def _shift_glyph(canvas, target_bottom):
    """Move a rendered glyph so its ink bottom lands on target_bottom."""
    ys, xs = np.nonzero(canvas)
    if len(ys) == 0:
        return None
    y0, y1 = int(ys.min()), int(ys.max())
    dy = int(target_bottom) - y1
    h, w = canvas.shape
    if y0 + dy < 0 or y1 + dy >= h:
        return None
    out = np.zeros_like(canvas)
    src_y0, src_y1 = y0, y1 + 1
    out[src_y0 + dy:src_y1 + dy, :] = canvas[src_y0:src_y1, :]
    return out


def _render_aligned(ch, spec, cell_w, cell_h, target_bottom):
    """Render an anti-aliased glyph with the requested font and align it.

    Tries progressively smaller sizes until the whole ink box fits and the
    bottom margin matches the original font.
    """
    fallbacks = [spec['font']]
    if spec.get('fallback'):
        fallbacks.append(spec['fallback'])
    for font_path in fallbacks:
        size = spec['size']
        while size > 8:
            # A baseline near the bottom captures the whole CJK body; the
            # exact baseline is fixed afterwards by _shift_glyph.
            canvas, left, ink_w = _render_one(
                ch, font_path, size, spec['stroke'], cell_h - 2, cell_w, cell_h)
            if ink_w:
                shifted = _shift_glyph(canvas, target_bottom)
                if shifted is not None:
                    return shifted, left, ink_w
            size -= 1
    return None


# Glyphs that had to be reduced to fit a cell (normally empty).
CLIPPED_GLYPHS = []
GLYPH_OVERRIDES = {}
REPLACE_LATIN_PLANES = set()


def set_glyph_overrides(d):
    GLYPH_OVERRIDES.clear()
    GLYPH_OVERRIDES.update(d or {})


def _pack_ink(canvas, left, gw, cw):
    """Place ink using the vector font's natural horizontal bearing.

    Positive bearings are kept exactly (e.g. 自 sits at its designed x=1..23
    inside the 24px em).  Negative bearings are clamped to the pen origin so
    the stroke cannot run underneath the preceding digit.  The cell always
    starts at the pen origin (CWDH left = 0), and glyph_width covers the
    leading bearing plus the complete ink, so nothing on the right is
    clipped.
    """
    ys, xs = np.nonzero(canvas)
    if len(xs) == 0:
        return canvas, 0, gw, cw
    x0, x1 = int(xs.min()), int(xs.max())
    w = x1 - x0 + 1
    target = max(0, x0)
    if target + w > canvas.shape[1]:
        w = max(0, canvas.shape[1] - target)
    out = np.zeros_like(canvas)
    out[:, target:target + w] = canvas[:, x0:x0 + w]
    return out, 0, target + w, cw

def _apply_override(ch, canvas, left, gw, cw):
    o = GLYPH_OVERRIDES.get(ch)
    if not o:
        return canvas, left, gw, cw
    if o.get('skip'):
        return None
    dx, dy = int(o.get('dx', 0)), int(o.get('dy', 0))
    if dx or dy:
        out = np.zeros_like(canvas)
        h, w = canvas.shape
        xs0, xs1 = max(0, -dx), min(w, w - dx)
        ys0, ys1 = max(0, -dy), min(h, h - dy)
        if xs1 > xs0 and ys1 > ys0:
            out[ys0 + dy:ys1 + dy, xs0 + dx:xs1 + dx] = canvas[ys0:ys1, xs0:xs1]
        canvas = out
    return canvas, left, gw, cw


def _render_on_baseline(ch, font_path, size, stroke, cell_w, cell_h, baseline,
                        x_offset=0):
    """Render a glyph at its natural horizontal position on a fixed baseline.

    The pen origin is cell x=0.  Positive ink bearings are preserved as
    transparent leading columns (so 自 sits where Source Han designed it),
    while negative bearings are clamped to x=0 so the stroke does not run
    underneath the preceding digit.  `glyph_width` covers the leading
    bearing plus the full ink; CWDH left is always 0.
    """
    pad = size + 8
    W, H = cell_w + pad * 2, cell_h + pad * 2
    img = Image.new('L', (W, H), 0)
    draw = ImageDraw.Draw(img)
    draw.text((pad, pad + baseline), ch, font=ImageFont.truetype(font_path, size),
              fill=255, stroke_width=stroke, stroke_fill=128, anchor='ls')
    a = np.array(img)
    ys, xs = np.nonzero(a)
    if len(ys) == 0:
        return None
    y0, y1 = int(ys.min()), int(ys.max())
    x0, x1 = int(xs.min()), int(xs.max())
    nat_left = x0 - pad
    # Apply one global per-plane offset to every CJK glyph.  This preserves
    # the font's relative bearings instead of clamping each glyph separately.
    left = max(0, nat_left + x_offset)
    top = y0 - pad
    dy = max(0, -top)
    y_dest = top + dy
    h = y1 - y0 + 1
    w = x1 - x0 + 1
    gw = left + w
    if gw > cell_w:
        w = max(0, cell_w - left)
        gw = left + w
        CLIPPED_GLYPHS.append((ch, font_path, ('right', gw)))
    if y_dest + h > cell_h:
        h = max(0, cell_h - y_dest)
        CLIPPED_GLYPHS.append((ch, font_path, ('bottom', y_dest + h)))
    out = np.zeros((cell_h, cell_w), np.uint8)
    out[y_dest:y_dest + h, left:left + w] = a[y0:y0 + h, x0:x0 + w]
    return out, gw, 0

def _render_fitted(ch, spec, cell_w, cell_h, metrics, ref=None):
    """Render a CJK glyph at its natural size on the shared baseline.

    If the original font contains the same character, use its ink box as the
    vertical/horizontal anchor (this is why 一 sits at the correct height
    instead of being forced onto the baseline like 中).
    """
    fallbacks = [spec['font']]
    if spec.get('fallback'):
        fallbacks.append(spec['fallback'])
    natural = metrics.get('cjk_mode', 'fixed') == 'natural'
    for font_path in fallbacks:
        r = _render_on_baseline(ch, font_path, spec['size'], spec['stroke'],
                                cell_w, cell_h, metrics['baseline'],
                                x_offset=metrics.get('cjk_offset', 0) if natural else 0)
        if r is None:
            continue
        canvas, gw, left = r
        if natural:
            # Preserve the vector font's own positive side bearing and use
            # one global per-plane offset (fixes GambitMsg 自/digit mixing).
            return _apply_override(ch, canvas, left, gw, metrics['cw'])
        # Legacy fixed-anchor mode for GambitMain/GambitL: shift the whole
        # Chinese group by one constant, keeping relative positions intact.
        ys, xs = np.nonzero(canvas)
        if len(xs) == 0:
            continue
        x0, x1 = int(xs.min()), int(xs.max())
        w = x1 - x0 + 1
        out = np.zeros_like(canvas)
        out[:, :w] = canvas[:, x0:x1 + 1]
        return _apply_override(ch, out, int(metrics.get('cjk_anchor', metrics['x0'])),
                               w, metrics['cw'])
    return None


def _render_latin(ch, spec_name, cell_w, cell_h, stroke=None):
    """Render a newly-introduced Latin/kana glyph with BlitzBold."""
    info = LATIN_SPECS.get(spec_name)
    if not info:
        return None
    r = _render_on_baseline(ch, info['font'], info['size'],
                            info['stroke'] if stroke is None else stroke,
                            cell_w, cell_h, info['baseline'])
    if r is None:
        return None
    canvas, gw, left = r
    font = ImageFont.truetype(info['font'], info['size'])
    cw = info.get('cw')
    if cw is None:
        cw = max(1, min(cell_w, int(round(font.getlength(ch)))))
    return _apply_override(ch, canvas, left, gw, cw)


def is_latin_or_kana(cp):
    return (0x41 <= cp <= 0x5A or 0x61 <= cp <= 0x7A or
            0x3040 <= cp <= 0x30FF or 0x00C0 <= cp <= 0x024F)


def _render_symbol(ch, spec, cell_w, cell_h, metrics):
    """Render fullwidth/CJK punctuation with the plane's art font."""
    fallbacks = [spec['font']]
    if spec.get('fallback'):
        fallbacks.append(spec['fallback'])
    for font_path in fallbacks:
        r = _render_on_baseline(ch, font_path, spec['size'], spec['stroke'],
                                cell_w, cell_h, metrics['baseline'])
        if r is None:
            continue
        canvas, gw, left = r
        font = ImageFont.truetype(font_path, spec['size'])
        cw = max(1, min(cell_w, int(round(font.getlength(ch)))))
        return _apply_override(ch, canvas, left, gw, cw)
    return None


def _blank_glyph(ch, spec, cell_w, cell_h, metrics):
    if ch == '　':
        cw = metrics['cw']
    else:
        font = ImageFont.truetype(spec['font'], spec['size'])
        cw = int(round(font.getlength(ch)))
        # NBSP is not present in every font and may measure as 0.  It must
        # occupy the same advance as an ordinary space, otherwise no_wrap
        # text loses its word spacing.
        if ch in (' ', ' ') or cw <= 0:
            cw = int(round(font.getlength(' ')))
        cw = max(1, min(cell_w, cw))
    return np.zeros((cell_h, cell_w), np.uint8), 0, 0, cw


def is_latin_letter(cp):
    return 0x41 <= cp <= 0x5A or 0x61 <= cp <= 0x7A


def _rebuild_font(orig_path, chars, out_path, spec_name, keep_all_nonkanji):
    """Rebuild a BFFNT from extracted original glyphs plus new Chinese.

    - Original kanji pixels are discarded.
    - Non-kanji glyphs (Latin, kana, symbols, PUA picture-font icons) are
      copied pixel-exactly.
    - The atlas is packed with the game's real cell pitch (cell_w+1,
      cell_h+1), which is what the console uses when slicing the sheet.
    - KRNG is omitted: its glyph indices would no longer be valid after the
      atlas is compacted, and GambitPic/GambitRuby already ship without it.
    """
    data = open(orig_path, 'rb').read()
    b = Bffnt(data)
    spec = SPECS[spec_name]
    metrics = TARGET_METRICS[spec_name]
    target_bottom = metrics['baseline']
    per_sheet = b.grid_cols * b.grid_rows
    original = _extract_original_glyphs(b)
    requested = {ord(ch) for ch in chars}

    entries = []   # (cp, canvas, left, gw, cw)
    used_cp = set()

    # 1) original non-kanji glyphs
    for cp, (canvas, left, gw, cw) in sorted(original.items()):
        if is_kanji(cp):
            continue
        if spec_name in REPLACE_LATIN_PLANES and is_latin_letter(cp):
            continue
        if keep_all_nonkanji or cp in requested:
            entries.append((cp, canvas, left, gw, cw))
            used_cp.add(cp)

    # 2) requested characters that are not already available
    rendered = 0
    for cp in sorted(requested):
        if cp in used_cp:
            continue
        ch = chr(cp)
        if GLYPH_OVERRIDES.get(ch, {}).get('skip'):
            continue
        if ch in ' 　 ' and cp not in original:
            entries.append((cp,) + _blank_glyph(ch, spec, b.cell_w, b.cell_h, metrics))
            used_cp.add(cp)
            continue
        if is_kanji(cp):
            fitted = _render_fitted(ch, spec, b.cell_w, b.cell_h, metrics,
                                    ref=original.get(cp))
            if fitted is not None:
                # Every newly rendered CJK glyph uses the same left bearing.
                # Do not inherit per-glyph bitmap offsets from the old font:
                # those vary by ±2px and would make spacing look uneven when
                # a character happens to exist in the Japanese source.
                entries.append((cp,) + fitted)
                used_cp.add(cp)
                rendered += 1
                continue
        else:
            if is_latin_or_kana(cp):
                latin = _render_latin(ch, spec_name, b.cell_w, b.cell_h, spec['stroke'])
                if latin is not None:
                    entries.append((cp,) + _pack_ink(*latin))
                    used_cp.add(cp)
                    rendered += 1
                    continue
            else:
                sym = _render_symbol(ch, spec, b.cell_w, b.cell_h, metrics)
                if sym is not None:
                    # Fullwidth symbols must be centred inside their advance.
                    entries.append((cp,) + _pack_ink(*sym))
                    used_cp.add(cp)
                    rendered += 1
                    continue
        glyph = _render_aligned(ch, spec, b.cell_w, b.cell_h, target_bottom)
        if glyph is None:
            # Fall back to the original glyph only if it is not a kanji.
            if cp in original and not is_kanji(cp):
                entries.append((cp,) + original[cp])
                used_cp.add(cp)
            continue
        canvas, cell_x0, ink_w = glyph
        cw = max(1, min(b.cell_w, int(round(ImageFont.truetype(
            spec['font'], spec['size']).getlength(ch)))))
        entries.append((cp,) + _pack_ink(canvas, cell_x0, ink_w, cw))
        used_cp.add(cp)
        rendered += 1

    # Condense fullwidth punctuation advances (Splatoon art style).
    cropped = []
    for (cp, canvas, left, gw, cw) in entries:
        nleft, ncw = _crop_punct_metrics(cp, canvas, left, gw, cw)
        cropped.append((cp, canvas, nleft, gw, ncw))
    entries = cropped

    # 3) pack compactly with the real pitch
    n_sheets = max(1, (len(entries) + per_sheet - 1) // per_sheet)
    sheets = []
    widths = []
    for s in range(n_sheets):
        tile = np.zeros((b.sheet_h, b.sheet_w), np.uint8)
        for loc in range(per_sheet):
            i = s * per_sheet + loc
            if i >= len(entries):
                break
            _, glyph, left, gw, cw = entries[i]
            col = loc % b.grid_cols
            row = loc // b.grid_cols
            x = col * b.stride_x
            y = row * b.stride_y
            if x + b.cell_w > b.sheet_w or y + b.cell_h > b.sheet_h:
                raise ValueError(f'{spec_name}: cell out of sheet at {col},{row}')
            tile[y:y + b.cell_h, x:x + b.cell_w] = glyph
            widths.append((left, gw, cw))
        sheets.append(encode_sheet(tile, slice_index=s))

    mapping = {cp: i for i, (cp, *_rest) in enumerate(entries)}
    cmap = _build_cmap(mapping)
    cwdh = _build_cwdh(widths)
    alter = mapping.get(ord('?'), 0)
    _write_font(b, sheets, cwdh, cmap, None, alter=alter, out_path=out_path)
    return len(entries) - rendered, rendered, len(sheets)


def build_preserving(orig_path, chinese_chars, out_path, spec_name):
    """Rebuild keeping every original non-kanji glyph, dropping kanji."""
    return _rebuild_font(orig_path, chinese_chars, out_path, spec_name, True)


def build_subset(orig_path, used_chars, out_path, spec_name):
    """Fully subset: keep only requested original glyphs plus new Chinese."""
    return _rebuild_font(orig_path, used_chars, out_path, spec_name, False)


def _write_font(b, sheets, cwdh_block, cmap_block, krng_raw, alter, out_path):
    # FINF
    finf = bytearray(b'FINF' + struct.pack('>I', 0x20))
    finf += bytes([2, b.height, b.width, b.ascent])
    finf += struct.pack('>HH', b.linefeed, alter)
    finf += bytes([b.default_left, b.default_glyph_width, b.default_char_width, b.encoding])
    finf += struct.pack('>III', 0, 0, 0)
    assert len(finf) == 0x20

    # TGLP
    tglp_off = 0x14 + 0x20
    sheet_off = 0x2000
    sheet_size = b.sheet_size
    tglp_size = sheet_off + len(sheets) * sheet_size - tglp_off
    tglp = bytearray(b'TGLP' + struct.pack('>I', tglp_size))
    tglp += bytes([b.cell_w, b.cell_h, len(sheets), b.max_char_width])
    tglp += struct.pack('>I', sheet_size)
    tglp += struct.pack('>HH', b.baseline, b.format)
    tglp += struct.pack('>HHHH', b.grid_cols, b.grid_rows, b.sheet_w, b.sheet_h)
    tglp += struct.pack('>I', sheet_off)
    tglp += b'\0' * (sheet_off - tglp_off - len(tglp))
    assert len(tglp) == sheet_off - tglp_off
    for s in sheets:
        assert len(s) == sheet_size, (len(s), sheet_size)
        tglp += s

    cwdh_off = tglp_off + len(tglp)
    cmap_off = cwdh_off + len(cwdh_block)
    finf[0x14:0x20] = struct.pack('>III', tglp_off + 8, cwdh_off + 8, cmap_off + 8)

    blocks = [bytes(finf), bytes(tglp), cwdh_block, cmap_block]
    if krng_raw:
        blocks.append(krng_raw)
    pos = 0x14
    offsets = []
    for blk in blocks:
        offsets.append(pos)
        pos += len(blk)
    total = pos
    header = bytearray(b'FFNT')
    header += b'\xfe\xff' + struct.pack('>H', 0x14) + struct.pack('>I', 0x03000000)
    header += struct.pack('>I', total) + struct.pack('>H', len(blocks)) + b'\0\0'
    assert len(header) == 0x14
    out = bytearray(header)
    for blk in blocks:
        out += blk
    assert len(out) == total
    open(out_path, 'wb').write(bytes(out))
    return total


if __name__ == '__main__':
    import sys
    src, dst, spec_name, mode, charset_file = sys.argv[1:6]
    chars = open(charset_file, encoding='utf-8').read()
    if mode == 'preserve':
        print(build_preserving(src, chars, dst, spec_name))
    else:
        print(build_subset(src, chars, dst, spec_name))


def configure(specs, metrics, latin, replace_latin=None):
    """Override global font specs (used by the patch build CLI)."""
    SPECS.clear()
    SPECS.update(specs)
    TARGET_METRICS.clear()
    TARGET_METRICS.update(metrics)
    LATIN_SPECS.clear()
    LATIN_SPECS.update(latin)
    REPLACE_LATIN_PLANES.clear()
    REPLACE_LATIN_PLANES.update(replace_latin or [])
