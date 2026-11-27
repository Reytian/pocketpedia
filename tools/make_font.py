"""Convert a TrueType font into an Adafruit GFX font header (ASCII 0x20-0x7E) for the reader.

Usage: make_font.py FONT.ttf SIZE NAME OUT.h
Example: make_font.py DejaVuSans.ttf 16 DejaVu16 ../firmware/src/fonts/DejaVu16.h

SIZE is the em size in pixels, as in M5GFX's own DejaVu9/12/18/24, which were made from the same
DejaVuSans.ttf; the output follows their conventions so that sizes can be mixed: glyphs rendered by
FreeType in monochrome mode (Pillow's mode "1") and cropped to the ink, the bottom row on the baseline,
the advance FreeType's hinted advance plus one pixel, the line advance SIZE + 1. At 12 px 83 of the 95
glyphs come out with the same size and placement as in M5GFX's DejaVu12. Needs Pillow and matplotlib
(for FreeType's hinted advances); DejaVu Sans is free (Bitstream Vera licence) and matplotlib ships it
(mpl-data/fonts/ttf/DejaVuSans.ttf).
"""
import os
import sys

from matplotlib import ft2font
from PIL import ImageFont


def convert(ttf, size, name):
    font = ImageFont.truetype(ttf, size)
    ascent, _ = font.getmetrics()
    hinted = ft2font.FT2Font(ttf)
    hinted.set_size(size, 72)
    bits, glyphs = [], []
    for code in range(0x20, 0x7F):
        ch = chr(code)
        advance = hinted.load_char(code, flags=ft2font.LoadFlags.TARGET_MONO).horiAdvance // 64 + 1
        mask, (ox, oy) = font.getmask2(ch, mode='1')
        ink = mask.getbbox() if mask.size[0] and mask.size[1] else None
        offset = len(bits) // 8
        if not ink:
            glyphs.append((offset, 0, 0, advance, 0, 1, ch))
            continue
        x0, y0, x1, y1 = ink
        for y in range(y0, y1):
            for x in range(x0, x1):
                bits.append(1 if mask.getpixel((x, y)) else 0)
        while len(bits) % 8:
            bits.append(0)
        glyphs.append((offset, x1 - x0, y1 - y0, advance, ox + x0, oy + y0 - ascent + 1, ch))
    data = bytes(int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))
    out = ['/* %s: %s at %d px, ASCII 0x20-0x7E, converted by tools/make_font.py.' % (
               name, os.path.basename(ttf), size),
           ' DejaVu fonts: https://dejavu-fonts.github.io/ (Bitstream Vera licence; DejaVu changes are public domain).',
           '*/',
           'const uint8_t %sBitmaps[] PROGMEM = {' % name]
    for i in range(0, len(data), 16):
        out.append(', '.join('0x%02x' % b for b in data[i:i + 16]) + ',')
    out += ['};', '', 'const GFXglyph %sGlyphs[] PROGMEM = {' % name]
    for off, w, h, adv, xo, yo, ch in glyphs:
        out.append(' { %5d, %3d, %3d, %3d, %3d, %3d },  // 0x%02x %s' % (
            off, w, h, adv, xo, yo, ord(ch), repr(ch) if ch != '\\' else "'\\\\'"))
    out += ['};', '',
            'const GFXfont %s PROGMEM = {' % name,
            '  (uint8_t*)%sBitmaps,' % name,
            '  (GFXglyph*)%sGlyphs,' % name,
            '  0x20, 0x7e, %d };' % (size + 1), '']
    return '\n'.join(out), glyphs


def main():
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    ttf, size, name, out = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
    text, glyphs = convert(ttf, size, name)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, 'w') as f:
        f.write(text)
    print('%s: %d glyphs, %d bytes of bitmap' % (out, len(glyphs), max(g[0] for g in glyphs) + 64))


if __name__ == '__main__':
    main()
