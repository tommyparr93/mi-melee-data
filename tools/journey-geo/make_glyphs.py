"""Make MapLibre glyph files (SDF fonts) from a local font, for the Protomaps basemap.

The Protomaps style asks for glyphs at MAP_FILES_URL + 'fonts/{fontstack}/{range}.pbf'
with fontstacks "Noto Sans Regular", "Noto Sans Medium" and "Noto Sans Italic".
The official files come from protomaps/basemaps-assets. Until those are downloaded,
this script renders equivalent ones from the Noto Sans fonts installed on this machine:

  * fontTools reads which characters the font has,
  * headless Chromium (Playwright) rasterises each character with @mapbox/tiny-sdf,
    the same SDF code MapLibre uses for its own locally drawn glyphs,
  * the glyphs are written as the standard glyph protobuf, one file per 256 code points.

Usage (system python3, which has playwright and fontTools):

  python3 tools/journey-geo/make_glyphs.py \
      --tiny-sdf <node_modules>/@mapbox/tiny-sdf/index.js \
      --regular "/usr/local/share/google-fonts/NotoSans[wdth,wght].ttf" \
      --italic "/usr/local/share/google-fonts/NotoSans-Italic[wdth,wght].ttf" \
      --out media/maps/fonts

Drop the real basemaps-assets fonts/ folder in the same place to replace these.
"""
import argparse
import base64
import json
import os
import sys

# (fontstack name, which font file, CSS weight, CSS style)
STACKS = [
    ('Noto Sans Regular', 'regular', 400, 'normal'),
    ('Noto Sans Medium', 'regular', 500, 'normal'),
    ('Noto Sans Italic', 'italic', 400, 'italic'),
]
MAX_CODEPOINT = 0x2FFF   # Latin, Greek, Cyrillic, punctuation, symbols; CJK is out of scope

# Same settings MapLibre uses for glyph PBFs: 24px, 3px buffer, radius 8, cutoff 0.25.
RENDER_JS = r"""
async ({sdfSource, faces, stacks, codepoints}) => {
    const TinySDF = (new Function(sdfSource.replace('export default class', 'return class')))();
    for (const [family, b64, style] of faces) {
        const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
        const face = new FontFace(family, bytes, {weight: '100 900', style});
        document.fonts.add(await face.load());
    }
    const out = {};
    for (const [name, family, weight, style] of stacks) {
        const sdf = new TinySDF({fontSize: 24, buffer: 3, radius: 8, cutoff: 0.25,
                                 fontFamily: `"${family}"`, fontWeight: String(weight), fontStyle: style});
        const glyphs = [];
        for (const cp of codepoints[family]) {
            const g = sdf.draw(String.fromCodePoint(cp));
            let bin = '';
            for (let i = 0; i < g.data.length; i++) bin += String.fromCharCode(g.data[i]);
            glyphs.push([cp, btoa(bin), g.glyphWidth, g.glyphHeight, g.glyphLeft, g.glyphTop,
                         Math.round(g.glyphAdvance)]);
        }
        out[name] = glyphs;
    }
    return out;
}
"""


# --- minimal protobuf writer (glyphs.proto: glyphs > fontstack > glyph) ----------
def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _zigzag(n):
    n = int(n)
    return (n << 1) ^ (n >> 63)


def _field_varint(num, value):
    return _varint(num << 3) + _varint(value)


def _field_bytes(num, data):
    return _varint((num << 3) | 2) + _varint(len(data)) + data


def encode_range(stack_name, start, glyphs):
    body = _field_bytes(1, stack_name.encode()) + _field_bytes(2, f'{start}-{start + 255}'.encode())
    for cp, bitmap, w, h, left, top, advance in glyphs:
        cp, w, h, left, top, advance = (int(v) for v in (cp, w, h, left, top, advance))
        g = (_field_varint(1, cp) + _field_bytes(2, bitmap) + _field_varint(3, w) + _field_varint(4, h)
             + _field_varint(5, _zigzag(left)) + _field_varint(6, _zigzag(top - 27)) + _field_varint(7, advance))
        body += _field_bytes(3, g)
    return _field_bytes(1, body)


def font_codepoints(path):
    from fontTools.ttLib import TTFont
    cmap = TTFont(path, lazy=True).getBestCmap()
    return sorted(cp for cp in cmap if 0x20 <= cp <= MAX_CODEPOINT)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tiny-sdf', required=True, help='path to @mapbox/tiny-sdf/index.js')
    ap.add_argument('--regular', required=True, help='upright Noto Sans (variable weight) .ttf')
    ap.add_argument('--italic', required=True, help='italic Noto Sans .ttf')
    ap.add_argument('--out', required=True, help='output folder, e.g. media/maps/fonts')
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    files = {'regular': (args.regular, 'normal'), 'italic': (args.italic, 'italic')}
    faces, codepoints = [], {}
    for key, (path, style) in files.items():
        family = f'GlyphGen{key.title()}'
        with open(path, 'rb') as fh:
            faces.append([family, base64.b64encode(fh.read()).decode(), style])
        codepoints[family] = font_codepoints(path)
    stacks = [[name, f'GlyphGen{key.title()}', weight, style] for name, key, weight, style in STACKS]
    with open(args.tiny_sdf, encoding='utf-8') as fh:
        sdf_source = fh.read()

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content('<html><body></body></html>')
        result = page.evaluate(RENDER_JS, {'sdfSource': sdf_source, 'faces': faces,
                                           'stacks': stacks, 'codepoints': codepoints})
        browser.close()

    total = 0
    for name, glyphs in result.items():
        by_range = {}
        for cp, b64, *rest in glyphs:
            by_range.setdefault(cp // 256 * 256, []).append((cp, base64.b64decode(b64), *rest))
        folder = os.path.join(args.out, name)
        os.makedirs(folder, exist_ok=True)
        for start, items in sorted(by_range.items()):
            with open(os.path.join(folder, f'{start}-{start + 255}.pbf'), 'wb') as fh:
                fh.write(encode_range(name, start, items))
            total += 1
        print(f'{name}: {len(glyphs)} glyphs in {len(by_range)} ranges')
    print(json.dumps({'files': total, 'out': args.out}))


if __name__ == '__main__':
    sys.exit(main())
