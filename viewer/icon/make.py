"""Draws icon.svg into icon.ico and icon.png. Needs Windows' Edge, and Pillow.

    python make.py [sheet.png]    also puts every size on one sheet, to look at
"""
import io, pathlib, struct, subprocess, sys, tempfile
from PIL import Image
here = pathlib.Path(__file__).resolve().parent
EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'


def draw(name, size):
    # Drawn eight times as large, then brought down, for clean edges at every size.
    n = min(size * 8, 2048)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        t = pathlib.Path(t)
        svg = (here / name).read_text(encoding='utf-8').replace('<svg ', f'<svg width="{n}" height="{n}" style="display:block" ', 1)
        (t / 'a.html').write_text(f'<body style="margin:0;background:transparent">{svg}', encoding='utf-8')
        subprocess.run([EDGE, '--headless', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=1', '--default-background-color=00000000', f'--user-data-dir={t / "p"}',
                        f'--window-size={n},{n}', f'--screenshot={t / "a.png"}', (t / 'a.html').as_uri()], capture_output=True, timeout=60)
        return Image.open(io.BytesIO((t / 'a.png').read_bytes())).convert('RGBA').crop((0, 0, n, n)).resize((size, size), Image.LANCZOS)


sizes = [16, 20, 24, 32, 48, 64, 128, 256]
pictures = [draw('icon.svg', s) for s in sizes]
data = []
for p in pictures:
    b = io.BytesIO(); p.save(b, 'PNG'); data.append(b.getvalue())
at = 6 + 16 * len(sizes); head = struct.pack('<HHH', 0, 1, len(sizes))
for s, d in zip(sizes, data):
    head += struct.pack('<BBBBHHII', s % 256, s % 256, 0, 0, 1, 32, len(d), at); at += len(d)
(here / 'icon.ico').write_bytes(head + b''.join(data))
large = draw('icon.svg', 512); large.save(here / 'icon.png')
if len(sys.argv) > 1:
    sheet = Image.new('RGBA', (1120, 560), (39, 39, 42, 255)); sheet.paste((244, 244, 245, 255), (560, 280, 1120, 560))
    sheet.alpha_composite(large, (24, 24)); x = 584
    for p in pictures[6::-1]:
        for y in (24, 304): sheet.alpha_composite(p, (x, y))
        x += p.width + 20
    sheet.convert('RGB').save(sys.argv[1])
print('sizes', *sizes)
