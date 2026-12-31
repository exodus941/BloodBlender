"""Writes icon.svg. The jar with its lid and handle is one outline with two holes, the base is another, and every
corner of them, inside and out, has the same radius."""
import math, pathlib
R = 0.55


def rounded(points, r=R):
    out, n = [], len(points)
    for i in range(n):
        (ax, ay), (x, y), (bx, by) = points[i - 1], points[i], points[(i + 1) % n]
        a, b = math.hypot(ax - x, ay - y), math.hypot(bx - x, by - y)
        u, v = ((ax - x) / a, (ay - y) / a), ((bx - x) / b, (by - y) / b)
        half = math.acos(max(-1, min(1, u[0] * v[0] + u[1] * v[1]))) / 2
        t = min(r / math.tan(half), a / 2, b / 2)
        turn = 1 if u[0] * v[1] - u[1] * v[0] < 0 else 0
        q = t * math.tan(half)
        out.append(f"{'L' if out else 'M'}{x + u[0] * t:.3f} {y + u[1] * t:.3f}A{q:.3f} {q:.3f} 0 0 {turn} {x + v[0] * t:.3f} {y + v[1] * t:.3f}")
    return ''.join(out) + 'Z'


jar = [(7.45, 6.6), (8.28, 4), (12, 4), (12, 3), (17.5, 3), (17.5, 4), (21.22, 4), (22.05, 6.6), (21.88, 8), (25.54, 8), (24.05, 19), (20.41, 19), (19.88, 23), (9.62, 23)]
inside = rounded([(9.64, 8), (19.86, 8), (18.12, 21), (11.38, 21)])
grip = rounded([(21.61, 10), (23.26, 10), (22.32, 17), (20.68, 17)])
base = rounded([(9.76, 24), (19.74, 24), (22.07, 29), (7.43, 29)])
(pathlib.Path(__file__).resolve().parent / 'icon.svg').write_text(f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">
  <!-- Made by shape.py. Every corner of the blender, inside and out, has a radius of {R:g}. -->
  <clipPath id="inside"><path d="{inside}"/></clipPath>
  <rect width="32" height="32" rx="7" fill="#1b1b1f"/>
  <path clip-path="url(#inside)" d="M8 15.5C9.6 13.9 11.6 14.6 12.5 12.6C13.1 10.6 15.2 10.6 15.7 12.6C16.1 14.4 17 14.1 21 14.1V22H8Z" fill="#e0232c"/>
  <path d="{rounded(jar)}{inside}{grip}{base}" fill="#fff" fill-rule="evenodd"/>
</svg>
''', encoding='utf-8', newline='\n')
print('written')
