"""Reads the letters of the red frame's label off Pixeloid Sans, on the font's own grid, and writes them into the add-on.

    python vendor/pixeloid/letters.py <Pixeloid.Sans.ttf>

The font is v1.0.0 of github.com/ChewKeanHo/visuals-fonts-pixeloid. Needs Pillow. Nothing of this runs in the add-on.
"""
import pathlib, struct, sys
from PIL import Image, ImageDraw, ImageFont

WORDS = 'BLOODBLENDER VIEW: ACTIVE'
font, home = sys.argv[1], pathlib.Path(__file__).resolve().parents[2]
data = pathlib.Path(font).read_bytes()
tables = {data[12 + 16 * i:16 + 16 * i]: struct.unpack('>II', data[20 + 16 * i:28 + 16 * i]) for i in range(struct.unpack('>H', data[4:6])[0])}
em = struct.unpack('>H', data[tables[b'head'][0] + 18:tables[b'head'][0] + 20])[0]


def drawn(c, f, room):
    i = Image.new('L', (room, room)); ImageDraw.Draw(i).text((room // 4, room // 2), c, 255, font=f, anchor='ls'); return i


# The size at which every edge of every letter falls between two pixels: drawn with soft edges it has none.
for size in range(5, 65):
    f = ImageFont.truetype(font, size, layout_engine=ImageFont.Layout.BASIC)
    if all(set(drawn(c, f, 4 * size).getdata()) <= {0, 255} for c in set(WORDS)) and all(f.getlength(c) % 1 == 0 for c in set(WORDS)): break
else: sys.exit('the font has no grid that fits')
room = 4 * size
boxes = [drawn(c, f, room).getbbox() for c in set(WORDS) - {' '}]
top, foot = min(b[1] for b in boxes), max(b[3] for b in boxes)
if foot > room // 2: sys.exit('a letter hangs below the line')
lines = []
for c in sorted(set(WORDS)):
    i, wide = drawn(c, f, room), int(f.getlength(c))
    rows = [sum(1 << (wide - 1 - x) for x in range(wide) if i.getpixel((room // 4 + x, y))) for y in range(top, foot)]
    b = i.getbbox()
    if b and (b[0] < room // 4 or b[2] > room // 4 + wide): sys.exit(f'{c} is wider than its place')
    lines.append(f'    "{c}": ({wide}, {", ".join(map(str, rows))}),')
pairs = [(a, b, f.getlength(a + b) - f.getlength(a) - f.getlength(b)) for a, b in zip(WORDS, WORDS[1:])]
print('em', em, 'size', size, 'rows', foot - top, 'kerned', [p for p in pairs if p[2]], 'width', sum(int(f.getlength(c)) for c in WORDS))
p = home / 'blender/bloodblender/__init__.py'; t = p.read_bytes().decode('utf-8'); nl = '\r\n' if '\r\n' in t else '\n'; t = t.replace('\r\n', '\n')
a = t.index('LETTERS = {\n'); z = t.index('\n}\n', a)
p.write_bytes((t[:a] + 'LETTERS = {\n' + '\n'.join(lines) + t[z:]).replace('\n', nl).encode('utf-8'))
