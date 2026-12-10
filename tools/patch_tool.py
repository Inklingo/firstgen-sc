#!/usr/bin/env python3
"""Reproducible Splatoon 1 Chinese patch builder.

Usage:
  python tools/patch_tool.py apply --game <game/content> --patch patch \
      --fonts fonts --out dist
  python tools/patch_tool.py verify --out dist

The patch project contains only translations, font settings and text rules.
It does not contain any original game data or font binaries.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bffnt_edit
import build_version
import msbt_tool
import szs_tool
from scan_layout_fonts import pane_texts


# ---------------------------------------------------------------- text patch
NL = chr(10)  # actual newline character in MSBT and JSON strings
NBSP = ' '


def no_wrap_spaces(text):
    """Turn breakable spaces into non-breaking ones.

    The game re-wraps a line that is wider than its layout pane, regardless
    of our own line breaks.  Marked entries keep their explicit newlines as
    the only break points by replacing ASCII and ideographic spaces with
    U+00A0, which the text renderer does not break at.
    """
    return text.replace(' ', NBSP).replace('　', NBSP)


def tokenize_typed(text):
    """Return display text, source tokens and typed placeholder labels.

    Labels:
      {{TAG:g.i.n}} / {{/TAG:g.i.n}}  format tag (0x0E / 0x0F)
      {{ICON:E1A3.n}}                 PUA picture-font icon
      {{CTRL:000A.n}}                 other control character
      a literal newline               line break
    """
    tokens, labels, out, buf = [], [], [], []
    counts = {}
    i = 0

    def flush():
        if buf:
            out.append(''.join(buf))
            buf.clear()

    def label(kind, key):
        n = counts.get((kind, key), 0)
        counts[(kind, key)] = n + 1
        return '{{%s:%s.%d}}' % (kind, key, n)

    while i < len(text):
        ch = text[i]
        o = ord(ch)
        if o == 0x0E:
            flush()
            total = min(4 + (ord(text[i + 3]) // 2), len(text) - i)
            tok = text[i:i + total]
            g, idx = ord(tok[1]), ord(tok[2])
            # S1 closes a region with a 0x0E tag whose last parameter is 0xFFFF.
            kind = '/TAG' if tok.endswith('￿') else 'TAG'
            lab = label(kind, '%d.%d' % (g, idx))
            tokens.append(tok); labels.append(lab); out.append(lab)
            i += total
        elif o == 0x0F:
            flush()
            total = min(3, len(text) - i)
            tok = text[i:i + total]
            g = ord(tok[1]) if len(tok) > 1 else 0
            idx = ord(tok[2]) if len(tok) > 2 else 0
            lab = label('/TAG', '%d.%d' % (g, idx))
            tokens.append(tok); labels.append(lab); out.append(lab)
            i += total
        elif 0xE000 <= o <= 0xF8FF:
            flush()
            lab = label('ICON', '%04X' % o)
            tokens.append(ch); labels.append(lab); out.append(lab)
            i += 1
        elif o == 0x0A:
            flush()
            tokens.append(chr(10)); labels.append(chr(10)); out.append(chr(10))
            i += 1
        elif o < 0x20:
            flush()
            lab = label('CTRL', '%04X' % o)
            tokens.append(ch); labels.append(lab); out.append(lab)
            i += 1
        else:
            buf.append(ch); i += 1
    flush()
    return ''.join(out), tokens, labels


def restore_typed(text, tokens, labels):
    import re
    allowed = {lab: tok for lab, tok in zip(labels, tokens) if lab != chr(10)}
    found = re.findall(r'\{\{[^{}]+\}\}', text)
    unknown = [x for x in found if x not in allowed]
    if unknown:
        raise ValueError('unknown placeholder: ' + ', '.join(unknown[:4]))
    missing = [lab for lab in allowed if found.count(lab) != 1]
    if missing:
        raise ValueError('placeholder count: ' + ', '.join(missing[:4]))
    # Splatoon 1 format tags are often self-contained commands; /TAG marks
    # explicit 0x0F closers.  Do not require every tag to be closed.
    return re.sub(r'\{\{[^{}]+\}\}', lambda m: allowed[m.group(0)], text)


def strip_tags(s):
    out = []
    i = 0
    while i < len(s):
        o = ord(s[i])
        if o == 0x0E and i + 4 <= len(s):
            i += 4 + ord(s[i + 3]) // 2
        elif o == 0x0F:
            i += 3
        elif o < 0x20:
            i += 1
        else:
            out.append(s[i])
            i += 1
    return ''.join(out)


def max_line_chars(orig):
    return max((len(strip_tags(x)) for x in orig.split('\n')), default=0)


def _visible_len(s):
    import re
    return len(re.sub(r'\{\{[^{}]+\}\}', '', s))


def max_line_chars_src(src):
    return max((_visible_len(x) for x in src.split(NL)), default=0)


# Pure number/format strings (HP, percentages, timers, scores, version
# numbers) must never be re-wrapped: a break after a decimal point makes the
# game render e.g. "0.\n0%".  These strings are driven entirely by format
# tags at runtime, so restore them verbatim.
_FORMAT_CHARS = set('0123456789０１２３４５６７８９.,，．:：/／%％+＋-－−–—×xX ')


def is_format_only(src):
    import re
    vis = re.sub(r'\{\{[^{}]+\}\}', '', src).replace(NL, '')
    return bool(vis) and all(c in _FORMAT_CHARS for c in vis)


def _no_break_between(prev, nxt):
    """True when a line break here would split a number, word or date."""
    if not prev or not nxt:
        return True
    if prev in '.．' or nxt in '.．':
        return False
    if prev in ',，' and nxt.isdigit():
        return False
    if prev.isdigit() and nxt.isdigit():
        return False
    if prev.isdigit() and nxt in ':：/／～〜':
        return False
    if prev in ':：/／～〜' and nxt.isdigit():
        return False
    # Never split an ASCII word (e.g. "Miiverse", "Lv.0").
    if prev.isascii() and nxt.isascii() and prev.isalnum() and nxt.isalnum():
        return False
    return True


def _good_break(visible, x):
    """Prefer breaking after punctuation or before a list/date item."""
    if x <= 0 or x >= len(visible):
        return False
    prev, nxt = visible[x - 1], visible[x]
    tail = ''.join(visible[x:x + 5])
    # A date item ("5/9", "5/10") may directly follow the previous time in
    # the flattened translation; breaking before it is still correct.
    if nxt.isdigit() and any(c in tail for c in '/／'):
        return True
    if not _no_break_between(prev, nxt):
        return False
    if prev in '，。！？、；：」』）】…':
        return True
    if prev in ' 　' and nxt not in '-－—':
        return True
    if prev in '-－—':
        return True
    if nxt in '■・※':
        return True
    if prev in '）】」』':
        return True
    if nxt.isdigit() and any(c in tail for c in ':：'):
        return True
    return False


class TextRules:
    def __init__(self, path):
        d = json.load(open(path, encoding='utf-8'))
        self.protected = set(d.get('protected_terms', []))
        self.bullet = d.get('bullet_prefix', '・')

    def adjust_cut(self, s, cut):
        for left in range(1, 4):
            for right in range(1, 5 - left):
                frag = s[max(0, cut - left):cut] + s[cut:cut + right]
                if frag in self.protected:
                    return max(0, cut - left)
        for start in range(max(0, cut - 3), cut):
            frag = s[start:cut + 1]
            if len(frag) >= 2 and any(t.startswith(frag) and len(t) > len(frag)
                                      for t in self.protected):
                return start
        return cut

    def reflow(self, text, width):
        if width <= 0:
            return text
        if '\n' in text:
            return '\n'.join(self.reflow(p, width) for p in text.split('\n') if p)
        units = []
        i = 0
        while i < len(text):
            o = ord(text[i])
            if o == 0x0E and i + 4 <= len(text):
                n = 4 + ord(text[i + 3]) // 2
                units.append((text[i:i + n], 0))
                i += n
            elif o == 0x0F:
                units.append((text[i:i + 3], 0))
                i += 3
            elif o < 0x20:
                units.append((text[i], 0))
                i += 1
            else:
                units.append((text[i], 1))
                i += 1
        out, line, visible = [], [], 0
        for unit, w in units:
            if w:
                prev = ''
                for u, ww in reversed(line):
                    if ww:
                        prev = u
                        break
                if (visible >= width and unit not in '，。！？、；：」』）】…'
                        and _no_break_between(prev, unit)):
                    cut = -1
                    for k in range(len(line) - 1, max(-1, len(line) - 7), -1):
                        if line[k][1] and line[k][0] in '，。！？、；：」』）】…':
                            cut = k
                            break
                    if cut >= 0:
                        out.append(''.join(x[0] for x in line[:cut + 1]))
                        line = line[cut + 1:]
                    else:
                        vis = ''.join(x[0] for x in line if x[1])
                        cutv = self.adjust_cut(vis + unit, len(vis))
                        if 0 < cutv < len(vis):
                            cnt = 0
                            idx = len(line)
                            for j, (_u, ww) in enumerate(line):
                                if ww:
                                    if cnt >= cutv:
                                        idx = j
                                        break
                                    cnt += 1
                            out.append(''.join(x[0] for x in line[:idx]))
                            line = line[idx:]
                        else:
                            out.append(''.join(x[0] for x in line))
                            line = []
                    visible = sum(x[1] for x in line)
                line.append((unit, 1))
                visible += 1
            else:
                line.append((unit, 0))
        if line:
            out.append(''.join(x[0] for x in line))
        return '\n'.join(out)


def wrap_to_lengths(text, lengths):
    """Wrap a UI translation to the source line structure (1:1 line count).

    The source line lengths are used as weights, not absolute character
    limits: Chinese is usually shorter than Japanese, so a plain threshold
    would drop the source line break entirely and let the game re-wrap the
    text at an arbitrary place.  Explicit newlines in the translation are
    never touched here (the caller skips this function in that case).
    """
    lengths = [max(0, x) for x in lengths]
    nlines = len(lengths)
    if nlines <= 1:
        return text
    units = []
    i = 0
    while i < len(text):
        o = ord(text[i])
        if text[i:i + 2] == '{{':
            end = text.find('}}', i + 2)
            if end >= 0:
                units.append((text[i:end + 2], 0))
                i = end + 2
                continue
        if o == 0x0E and i + 4 <= len(text):
            n = 4 + ord(text[i + 3]) // 2
            units.append((text[i:i + n], 0)); i += n
        elif o == 0x0F:
            units.append((text[i:i + 3], 0)); i += 3
        elif o < 0x20:
            units.append((text[i], 0)); i += 1
        else:
            units.append((text[i], 1)); i += 1

    vis_units = [k for k, (_u, w) in enumerate(units) if w]
    visible = [units[k][0] for k in vis_units]
    total = len(vis_units)
    if total <= nlines - 1:
        return text

    src_total = sum(lengths)
    if src_total <= 0:
        return text

    # Proportional break positions, then nudge to the nearest punctuation.
    punct = '，。！？、；：」』）】…'
    bounds, prev, cum = [], 0, 0
    for i, ln in enumerate(lengths[:-1]):
        cum += ln
        raw = int(round(total * cum / src_total))
        remaining_after = nlines - 1 - i
        step = 2 if total - prev >= 2 + remaining_after else 1
        lo = prev + step
        hi = total - remaining_after
        raw = max(lo, min(hi, raw))
        best = None
        for d in range(0, 6):
            for x in ([raw] if d == 0 else [raw - d, raw + d]):
                if lo <= x <= hi and _good_break(visible, x):
                    best = x
                    break
            if best is not None:
                break
        if best is None:
            best = raw
            for d in range(0, 4):
                done = False
                for x in (raw - d, raw + d):
                    if lo <= x <= hi:
                        p = visible[x - 1]
                        n = visible[x] if x < total else ''
                        if _no_break_between(p, n):
                            best = x
                            done = True
                            break
                if done:
                    break
        bounds.append(best)
        prev = best

    breaks = {vis_units[b] for b in bounds}
    out, cur = [], []
    for k, (u, _w) in enumerate(units):
        if k in breaks:
            out.append(''.join(cur)); cur = []
        cur.append(u)
    if cur:
        out.append(''.join(cur))
    return NL.join(out)


def apply_one_msbt(data, translations, rules, file_name='', build=None,
                   no_wrap=()):
    m = msbt_tool.parse_msbt(data)
    changed = 0
    for i, orig in enumerate(m['texts']):
        key = m['label_by_index'].get(i) or f'#{i}'
        tr = translations.get(key)
        if tr is None:
            continue
        if build is not None:
            tr = build.substitute(tr)
        nowrap = key in no_wrap
        if nowrap:
            tr = no_wrap_spaces(tr)
        try:
            _src, toks, labels = tokenize_typed(orig)
            if nowrap:
                # Explicit \n stays the only break; never auto-wrap.
                t = restore_typed(tr, toks, labels)
            elif '⟦' in tr:
                t = restore(tr, toks)
            elif is_format_only(_src):
                # Numbers, percentages, timers and version strings are
                # runtime format tags; keep them exactly as the game expects.
                t = restore_typed(tr, toks, labels)
            elif file_name.startswith(('Talk/', 'Narration/')):
                t = restore_typed(tr, toks, labels)
            elif file_name.startswith(('Gear/GearSkillExplain', 'Weapon/WeaponExplain')):
                t = restore_typed(tr, toks, labels)
                # No explicit \n means "let the builder auto-wrap"; explicit
                # breaks are manual layout decisions and are kept as written.
                if NL not in tr:
                    t = rules.reflow(t, max_line_chars_src(_src))
            else:
                # An explicit newline in the patch is authoritative UI layout:
                # keep it exactly as written.  Previously it was silently
                # re-wrapped, moving or deleting correct breaks.
                if NL in tr:
                    t = restore_typed(tr, toks, labels)
                else:
                    t = restore_typed(tr, toks, labels)
                    # If the translation is exactly the source text with line
                    # breaks removed (credits, fixed-layout UI), restoring the
                    # original breaks is the only way to keep 1:1 layout.
                    if NL in _src and t.replace(NL, '') == orig.replace(NL, ''):
                        t = orig
                    elif NL in _src:
                        src_lines = _src.split(NL)
                        bullets = [x for x in src_lines if x.startswith(rules.bullet)]
                        if len(bullets) >= 2 and rules.bullet in t:
                            t = t.replace(rules.bullet, NL + rules.bullet).lstrip(NL)
                            t = rules.reflow(t, max_line_chars_src(_src))
                        else:
                            # Weighted to the original line lengths so the
                            # line count is 1:1 even when Chinese is shorter.
                            lengths = [_visible_len(x) for x in src_lines]
                            t = wrap_to_lengths(t, lengths)
            m['texts'][i] = t
            changed += 1
        except Exception as e:
            print(f'  WARN {key}: {e}')
    return msbt_tool.build_msbt(m, m['texts']), changed, m


def sarc_read(path):
    raw = open(path, 'rb').read()
    if raw[:4] == b'Yaz0':
        raw = szs_tool.yaz0_decompress(raw)
    return szs_tool.sarc_unpack(raw)


def sarc_write(files, path, align):
    raw = szs_tool.sarc_pack(files, align=align)
    open(path, 'wb').write(szs_tool.yaz0_compress(raw, align=align))


def load_patch_translations(patch_dir, kind):
    root = os.path.join(patch_dir, 'messages', kind)
    out = {}
    for dp, _, fs in os.walk(root):
        for fn in fs:
            if not fn.endswith('.json'):
                continue
            p = os.path.join(dp, fn)
            rel = os.path.relpath(p, root)[:-5].replace(os.sep, '/')
            d = json.load(open(p, encoding='utf-8'))
            out[rel] = {
                'translations': d.get('translations', d),
                'no_wrap': set(d.get('no_wrap', [])),
            }
    return out


def apply_messages(game, patch_dir, out_dir, rules, build):
    results = {}
    for kind, arc in [('Common', 'CommonMsg_JPja.szs'),
                      ('Layout', 'LayoutMsg_JPja.szs')]:
        src = os.path.join(game, 'Message', arc)
        info = sarc_read(src)
        patched = load_patch_translations(patch_dir, kind)
        files = []
        corpus = []
        for name, data in info['files']:
            if name in patched:
                job = patched[name]
                new, n, m = apply_one_msbt(
                    data, job['translations'], rules, name, build,
                    no_wrap=job['no_wrap'])
                corpus.extend(m['texts'])
                files.append((name, new))
                print(f'  {kind}/{name}: {n} strings')
            else:
                files.append((name, data))
                try:
                    corpus.extend(msbt_tool.parse_msbt(data)['texts'])
                except Exception:
                    pass
        dst = os.path.join(out_dir, 'content', 'Message', arc)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        sarc_write(files, dst, 0x100)
        results[kind] = corpus
        print(f'packed {len(files)} files -> {dst}')
    return results


# ---------------------------------------------------------------- layout scan
def scan_layout(game):
    pack_path = os.path.join(game, 'Pack', 'Layout.pack')
    pack = sarc_read(pack_path)
    literal = {}
    l_files = set()
    for name, data in pack['files']:
        if not name.endswith('.szs'):
            continue
        try:
            raw = szs_tool.yaz0_decompress(data) if data[:4] == b'Yaz0' else data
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
        stem = os.path.splitext(os.path.basename(name))[0]
        for bf in bflyts:
            for font, txt in pane_texts(bf):
                for c in txt:
                    if ord(c) >= 0x20:
                        literal.setdefault(font.replace('.bffnt', ''), set()).add(c)
                if font == 'GambitL':
                    l_files.add(stem)
    return {k: ''.join(sorted(v)) for k, v in literal.items()}, l_files


def collect_chars(texts):
    chars = set()
    for t in texts:
        for c in strip_tags(t):
            if ord(c) >= 0x20:
                chars.add(c)
    return chars


def message_source_chars(out_dir, spec):
    """Characters from a *translated* MSBT that a BFLYT pane renders.

    `spec` is "Common/<rel>.msbt" or "Layout/<rel>.msbt".  Read from the
    just-written output archive, so newly translated Chinese is collected
    instead of the original Japanese.
    """
    kind, rel = spec.split('/', 1)
    arc = 'CommonMsg_JPja.szs' if kind == 'Common' else 'LayoutMsg_JPja.szs'
    path = os.path.join(out_dir, 'content', 'Message', arc)
    data = dict(sarc_read(path)['files']).get(rel)
    if data is None:
        print(f'  WARN message_sources: missing {spec}')
        return set()
    return collect_chars(msbt_tool.parse_msbt(data)['texts'])


# ---------------------------------------------------------------- font build
def build_fonts(game, patch_dir, fonts_dir, out_dir, corpus, literal, l_files):
    cfg = json.load(open(os.path.join(patch_dir, 'fonts', 'fonts.json'), encoding='utf-8'))
    fonts = cfg['fonts']
    specs, metrics, latin = {}, {}, {}
    for plane, p in cfg['planes'].items():
        specs[plane] = dict(
            font=os.path.join(fonts_dir, fonts[p['font']]),
            size=p['size'], stroke=p['stroke'])
        if p.get('fallback'):
            specs[plane]['fallback'] = os.path.join(fonts_dir, fonts[p['fallback']])
        metrics[plane] = dict(baseline=p['baseline'], x0=p['x0'],
                              gw=p['gw'], cw=p['cw'],
                              cjk_mode=p.get('cjk_mode', 'fixed'),
                              cjk_offset=p.get('cjk_offset', 0),
                              cjk_anchor=p.get('cjk_anchor', p['x0']))
        latin[plane] = dict(
            font=os.path.join(fonts_dir, fonts[p['latin_font']]),
            size=p['latin_size'], baseline=p['latin_baseline'],
            x0=p['x0'], cw=None, stroke=p['latin_stroke'])
    replace_latin = [p for p, v in cfg['planes'].items() if v.get('replace_latin')]
    bffnt_edit.configure(specs, metrics, latin, replace_latin)
    ov_path = os.path.join(patch_dir, 'fonts', cfg.get('glyph_overrides', 'glyph_overrides.json'))
    ov = {}
    if os.path.exists(ov_path):
        ov = json.load(open(ov_path, encoding='utf-8')).get('planes', {})

    main_chars = collect_chars(corpus['Common']) | collect_chars(corpus['Layout'])
    main_chars |= set(literal.get('GambitMain', ''))
    msg_chars = collect_chars(corpus['Common']) | collect_chars(corpus['Layout']) | set(literal.get('GambitMsg', ''))
    l_chars = set(literal.get('GambitL', ''))
    # Runtime numbers (turf %, points, counts) can use any digit even when the
    # BFLYT placeholder happens to show only a few of them.  Keep both digit
    # sets complete so a percentage like 69.5% never loses a glyph.
    l_chars |= set('0123456789０１２３４５６７８９')
    # All Latin letters are re-rendered from BlitzBold in GambitL; keep the
    # full set so dynamic text (names, mode labels) never hits a blank cell.
    l_chars |= set('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz')
    # Read the just-written Layout SZS for the GambitL subset.
    info = sarc_read(os.path.join(out_dir, 'content', 'Message', 'LayoutMsg_JPja.szs'))
    for name, data in info['files']:
        stem = os.path.splitext(os.path.basename(name))[0]
        if stem in l_files:
            try:
                l_chars |= collect_chars(msbt_tool.parse_msbt(data)['texts'])
            except Exception:
                pass
    extra = os.path.join(patch_dir, 'fonts', 'charset_extra')
    source_cache = {}
    for plane, target in [('GambitMain', main_chars), ('GambitMsg', msg_chars),
                          ('GambitL', l_chars)]:
        p = os.path.join(extra, plane + '.txt')
        if os.path.exists(p):
            target |= set(open(p, encoding='utf-8').read())
        # Explicitly declared MSBT sources whose text is rendered by this
        # BFLYT plane.  This is how dynamic strings (mode/stage/rule names)
        # reach GambitL even though they are stored in CommonMsg, not in a
        # Layout MSBT matching the BFLYT filename.
        for spec in cfg['planes'].get(plane, {}).get('message_sources', []):
            if spec not in source_cache:
                source_cache[spec] = message_source_chars(out_dir, spec)
            target |= source_cache[spec]

    # original font pack
    src = os.path.join(game, 'Font', 'BmpFont_JP.szs')
    orig = sarc_read(src)
    orig_map = dict(orig['files'])
    # Keep temporary font files on the output drive.  The system temp
    # directory may be full (or on a small volume) even when the workspace
    # has plenty of room.
    tmp = tempfile.mkdtemp(prefix='.splatfont_', dir=os.path.abspath(out_dir))
    try:
        built = {}
        for plane, chars, keep in [
                ('GambitMain', main_chars, True),
                ('GambitMsg', msg_chars, True),
                ('GambitL', l_chars, False)]:
            bffnt_edit.set_glyph_overrides(ov.get(plane, {}))
            op = os.path.join(tmp, plane + '.bffnt')
            open(op, 'wb').write(orig_map[plane + '.bffnt'])
            outp = os.path.join(tmp, plane + '.new.bffnt')
            if keep:
                r = bffnt_edit.build_preserving(op, ''.join(sorted(chars)), outp, plane)
            else:
                r = bffnt_edit.build_subset(op, ''.join(sorted(chars)), outp, plane)
            print(f'  {plane}: {r}, clipped={len(bffnt_edit.CLIPPED_GLYPHS)} {bffnt_edit.CLIPPED_GLYPHS[:12]}')
            built[plane + '.bffnt'] = open(outp, 'rb').read()
        # Verify every explicitly declared dynamic source is covered.
        for plane in ['GambitMain', 'GambitMsg', 'GambitL']:
            specs = cfg['planes'].get(plane, {}).get('message_sources', [])
            if not specs:
                continue
            cmap = bffnt_edit.Bffnt(built[plane + '.bffnt']).charmap
            miss = set()
            for spec in specs:
                miss |= {c for c in source_cache.get(spec, set())
                         if ord(c) not in cmap}
            if miss:
                print(f'  WARN {plane} message_sources missing glyphs: '
                      f'{"".join(sorted(miss))}')
            else:
                print(f'  {plane} message_sources coverage OK')
        files = []
        for name, data in orig['files']:
            files.append((name, built.get(name, data)))
        dst = os.path.join(out_dir, 'content', 'Font', 'BmpFont_JP.szs')
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        sarc_write(files, dst, 0x2000)
        print(f'packed {len(files)} files -> {dst}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- commands
def cmd_apply(args):
    rules = TextRules(os.path.join(args.patch, 'text', 'rules.json'))
    build = build_version.load(
        args.version_file, channel=args.channel, label=args.build_label,
        version=args.version, language=args.language, year=args.build_year)
    print(f'version: {build.label} (channel={build.channel}, year={build.year})')
    os.makedirs(args.out, exist_ok=True)
    print('applying messages...')
    corpus = apply_messages(args.game, args.patch, args.out, rules, build)
    print('scanning layout literals...')
    literal, l_files = scan_layout(args.game)
    print('building fonts...')
    build_fonts(args.game, args.patch, args.fonts, args.out, corpus, literal, l_files)
    print('done ->', args.out)


def cmd_verify(args):
    for arc in ['CommonMsg_JPja.szs', 'LayoutMsg_JPja.szs', 'BmpFont_JP.szs']:
        p = os.path.join(args.out, 'content', 'Message' if 'Msg' in arc else 'Font', arc)
        info = sarc_read(p)
        print(f'{arc}: {len(info["files"])} files, {os.path.getsize(p)} bytes')


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('apply')
    a.add_argument('--game', required=True, help='original game content/ directory')
    a.add_argument('--patch', required=True)
    a.add_argument('--fonts', required=True)
    a.add_argument('--out', required=True)
    a.add_argument('--version-file', default=build_version.DEFAULT_CONFIG,
                   help='version/template config (default: %(default)s)')
    a.add_argument('--channel', default='auto',
                   choices=['auto', 'release', 'snapshot', 'modified'],
                   help='version channel (default: %(default)s)')
    a.add_argument('--build-label', default=None,
                   help='explicit version label; overrides --channel')
    a.add_argument('--version', default=None,
                   help='override version.json "version"')
    a.add_argument('--language', default=None,
                   help='override language marker, e.g. S or T')
    a.add_argument('--build-year', type=int, default=None,
                   help='override the build year injected into copyright lines')
    a.set_defaults(func=cmd_apply)
    v = sub.add_parser('verify')
    v.add_argument('--out', required=True)
    v.set_defaults(func=cmd_verify)
    args = ap.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
