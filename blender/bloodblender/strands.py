"""Hair for the window: each strand as a thin tube with three sides."""
import struct

import numpy as np

# The most triangles for one head of hair. Past it some strands are left out, and the others are a little thicker.
MOST = 1_500_000
# Blender draws a strand this thick when nothing says how thick it is.
RADIUS = 0.005


def read(e):
    """Where the points of the evaluated hair are, how thick it is there, and where each strand starts."""
    g = e.evaluated_geometry() if hasattr(e, "evaluated_geometry") else None
    c = (g.curves if g else None) or e.data
    count, n = len(c.curves), len(c.points)
    if not count or not n:
        return None
    first, at, wide = np.empty(count + 1, np.int32), np.empty(n * 3, np.float32), np.full(n, RADIUS, np.float32)
    c.curve_offset_data.foreach_get("value", first)
    c.attributes["position"].data.foreach_get("vector", at)
    if "radius" in c.attributes:
        c.attributes["radius"].data.foreach_get("value", wide)
    return at.reshape(-1, 3), wide, first


def tubes(e, most=MOST):
    """Corners and triangles, and the one in how many strands that is shown."""
    got = read(e)
    if got is None:
        return np.empty((0, 3), np.float32), np.empty(0, np.int32), 1
    at, wide, first = got
    each = max(1, -(-((len(at) - len(first) + 1) * 6) // most))
    sizes = np.diff(first)
    use = np.flatnonzero(sizes > 1)[::each]
    if not len(use):
        return np.empty((0, 3), np.float32), np.empty(0, np.int32), 1
    sizes = sizes[use]
    start = np.concatenate([[0], np.cumsum(sizes)])
    point = np.repeat(first[use] - start[:-1], sizes) + np.arange(start[-1])
    at, wide = at[point], wide[point] * each ** 0.5
    n = len(at)
    root, tip = np.zeros(n, bool), np.zeros(n, bool)
    root[start[:-1]] = tip[start[1:] - 1] = True
    i = np.arange(n)
    way = at[np.where(tip, i, np.minimum(i + 1, n - 1))] - at[np.where(root, i, np.maximum(i - 1, 0))]
    way /= np.maximum(np.linalg.norm(way, axis=1, keepdims=True), 1e-12)
    # One strand has one side all along, so that it does not twist.
    begin = way[start[:-1]]
    side = np.cross(begin, np.eye(3, dtype=np.float32)[np.abs(begin).argmin(1)])
    side = np.repeat(side, sizes, 0)
    side -= way * (side * way).sum(1, keepdims=True)
    side /= np.maximum(np.linalg.norm(side, axis=1, keepdims=True), 1e-12)
    over = np.cross(way, side)
    # Three sides are as wide on average as the round strand they stand for.
    r = (wide * 1.21)[:, None]
    co = np.stack([at + r * (np.cos(a) * side + np.sin(a) * over) for a in (0.0, 2.0943951, 4.1887902)], 1).reshape(-1, 3)
    a = i[~tip][:, None] * 3 + np.arange(3)
    b = i[~tip][:, None] * 3 + np.array((1, 2, 0))
    return co.astype(np.float32), np.stack([a, b, b + 3, a, b + 3, a + 3], -1).reshape(-1).astype(np.int32), each


def bytes_of(e):
    """The same as `mesh_bytes` makes of a mesh, and the one in how many."""
    co, tris, each = tubes(e)
    if not len(tris):
        return None, 1
    n = len(tris) // 3
    middle = np.repeat(co.reshape(-1, 3, 3).mean(1), 3, 0)
    out = np.zeros((len(tris), 8), np.float32)
    normal = co - middle
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    out[:, 0:3], out[:, 3:6] = co[tris], normal[tris]
    return (struct.pack("<I", n), np.zeros(n, np.uint32).tobytes(), np.nan_to_num(out).tobytes()), each


def colour(n):
    """The colour of Blender's own hair shader, which can be told by its pigment."""
    if n.type != "BSDF_HAIR_PRINCIPLED" or n.parametrization == "COLOR":
        return list(n.inputs["Color"].default_value[:3])
    if n.parametrization == "ABSORPTION":
        stops = np.array(n.inputs["Absorption Coefficient"].default_value[:3])
    else:
        much, red = n.inputs["Melanin"].default_value, n.inputs["Melanin Redness"].default_value
        much = -np.log(max(1.0 - much, 0.0001))
        stops = much * (1 - red) * np.array((0.506, 0.841, 1.653)) + much * red * np.array((0.343, 0.733, 1.924))
    b = n.inputs["Radial Roughness"].default_value if "Radial Roughness" in n.inputs else 0.3
    k = 5.969 - 0.215 * b + 2.532 * b ** 2 - 10.73 * b ** 3 + 5.574 * b ** 4 + 0.245 * b ** 5
    return [float(v) for v in np.exp(-np.sqrt(np.maximum(stops, 0)) * k)]
