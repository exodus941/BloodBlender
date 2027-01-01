"""Smoke and fire for the window: Blender's volumes as two bytes a cell, how thick and how hot, and what their material
makes of that. The program's side is `Cloud` in `wire.blood` and `gas` in `shader.blood`."""
import collections
import threading
import json
import math
import os
import struct

import bpy
import numpy as np

STEPS = 32
# The most cells of one volume, live and along a timeline.
MOST = 4_000_000
HOT = ("flame", "flames", "temperature", "heat", "fire")


def source(socket_):
    while socket_ and socket_.is_linked:
        node = socket_.links[0].from_node
        if node.type != "REROUTE":
            return node, socket_.links[0].from_socket
        socket_ = node.inputs[0]
    return None, None


def black_body(t):
    """The colour of something that hot, as light of strength 1."""
    t = np.clip(np.asarray(t, float), 500, 20000) / 100
    r = np.where(t <= 66, 1.0, 1.292936 * np.maximum(t - 60, 1) ** -0.1332047592)
    g = np.where(t <= 66, 0.3900815788 * np.log(t) - 0.6318414438, 1.129890861 * np.maximum(t - 60, 1) ** -0.0755148492)
    b = np.where(t >= 66, 1.0, np.where(t <= 19, 0.0, 0.5432067891 * np.log(np.maximum(t - 10, 1e-6)) - 1.1962540891))
    c = np.clip(np.stack([r, g, b], -1), 0, 1) ** 2.2
    return c / np.maximum(c @ np.array((0.2126, 0.7152, 0.0722)), 1e-6)[..., None]


class Reader:
    """Works a material's numbers out for 32 steps of heat. What it does not know keeps the number it shows."""

    def __init__(self, hot, most):
        self.hot, self.heat = hot, np.linspace(0, most, STEPS)

    def number(self, s):
        v = self.value(s)
        return v if v.ndim == 1 else v[:, :3] @ np.array((0.2126, 0.7152, 0.0722))

    def colour(self, s):
        v = self.value(s)
        return np.repeat(v[:, None], 3, 1) if v.ndim == 1 else v[:, :3]

    def value(self, s):
        node, out = source(s)
        v = self.node(node, out) if node else None
        if v is None:
            d = getattr(s, "default_value", 0.0)
            v = np.array([*d], float) if hasattr(d, "__len__") else float(d)
            v = np.broadcast_to(v, (STEPS, *np.shape(v)))
        return np.nan_to_num(np.asarray(v, float))

    def node(self, n, out):
        if n.type in {"ATTRIBUTE", "VOLUME_INFO"}:
            name = n.attribute_name if n.type == "ATTRIBUTE" else out.name.lower()
            return self.heat if name == self.hot else np.ones(STEPS) if name == "density" else np.zeros(STEPS)
        if n.type == "VALTORGB":
            return np.array([n.color_ramp.evaluate(float(x)) for x in self.number(n.inputs[0])])
        if n.type == "BLACKBODY":
            return black_body(self.number(n.inputs[0]))
        if n.type in {"VALUE", "RGB"}:
            d = n.outputs[0].default_value
            return np.broadcast_to(np.array([*d], float) if hasattr(d, "__len__") else float(d), (STEPS, *np.shape(d)))
        if n.type == "MAP_RANGE" and n.data_type == "FLOAT":
            x, a, b, c, d = (self.number(n.inputs[k]) for k in range(5))
            t = (x - a) / np.where(b == a, 1, b - a)
            return c + (np.clip(t, 0, 1) if n.clamp else t) * (d - c)
        if n.type == "MATH":
            a, b, c = (self.number(n.inputs[k]) for k in range(3))
            with np.errstate(all="ignore"):
                do = {"ADD": lambda: a + b, "SUBTRACT": lambda: a - b, "MULTIPLY": lambda: a * b, "DIVIDE": lambda: np.where(b == 0, 0, a / b), "MULTIPLY_ADD": lambda: a * b + c,
                      "POWER": lambda: np.power(a, b), "MINIMUM": lambda: np.minimum(a, b), "MAXIMUM": lambda: np.maximum(a, b), "SQRT": lambda: np.sqrt(np.maximum(a, 0)),
                      "GREATER_THAN": lambda: (a > b) * 1.0, "LESS_THAN": lambda: (a < b) * 1.0, "ABSOLUTE": lambda: np.abs(a)}.get(n.operation)
                v = do() if do else None
            return np.clip(v, 0, 1) if v is not None and n.use_clamp else v
        return None


def used_names(tree):
    return [n.attribute_name for n in tree.nodes if n.type == "ATTRIBUTE"] if tree else []


def look(m, hot, most):
    """How much its thickest smoke stops in a metre for a density of 1, what it scatters, and its glow in 32 steps."""
    dark = np.zeros((STEPS, 3))
    tree = m.node_tree if m else None
    top = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None) if tree else None
    n, _ = source(top.inputs["Volume"]) if top else (None, None)
    if n is None:
        # Blender shows nothing for a volume without a shader for it, but one without a material is grey.
        return (1.0, [0.5] * 3, dark) if m is None else (0.0, [0.5] * 3, dark)
    r = Reader(hot, most)
    if n.type == "EMISSION":
        return 0.0, [0.0] * 3, r.colour(n.inputs["Color"]) * r.number(n.inputs["Strength"])[:, None]
    thick = float(r.number(n.inputs["Density"])[0]) if "Density" in n.inputs else 1.0
    color = [float(min(max(v, 0.0), 1.0)) for v in r.colour(n.inputs["Color"])[0]] if "Color" in n.inputs else [0.5] * 3
    if n.type == "VOLUME_ABSORPTION":
        return thick * (1.0 - min(color)), [0.0] * 3, dark
    if n.type != "PRINCIPLED_VOLUME":
        return thick, color, dark
    glow = r.colour(n.inputs["Emission Color"]) * r.number(n.inputs["Emission Strength"])[:, None]
    hotter = r.number(n.inputs["Blackbody Intensity"])
    if hotter.max() > 0:
        t = r.number(n.inputs["Temperature"]) * (r.heat if hot == n.inputs["Temperature Attribute"].default_value else 1.0)
        power = 5.670373e-8 * 1e-6 / math.pi * t ** 4
        glow = glow + black_body(t) * (hotter * power)[:, None] * r.colour(n.inputs["Blackbody Tint"])
    return thick, color, np.maximum(glow, 0.0)


def lamp(dense, heat, thick, glow, to, cell):
    """What stands for all the flames: their middle, how far they reach from it, and the light that gets out of the smoke."""
    s = max(1, int(round((dense.size / 60000) ** (1 / 3))))
    small = lambda v: v[: v.shape[0] // s * s or None, : v.shape[1] // s * s or None, : v.shape[2] // s * s or None]
    mean = lambda v: small(v).reshape(max(v.shape[0] // s, 1), min(s, v.shape[0]), max(v.shape[1] // s, 1), min(s, v.shape[1]), max(v.shape[2] // s, 1), min(s, v.shape[2])).mean((1, 3, 5))
    if min(dense.shape) < s:
        s = 1
    grey = glow @ np.array((0.2126, 0.7152, 0.0722))
    if grey.max() <= 0 or heat.max() == 0:
        return [0.0] * 7
    steps = np.arange(256) / 255 * (STEPS - 1)
    table = np.stack([np.interp(steps, np.arange(STEPS), glow[:, k]) for k in range(3)], -1)
    table[0] = 0
    light = np.stack([mean(table[heat][..., k]) for k in range(3)], -1)
    stops = mean(dense.astype(np.float32)) / 255 * thick * cell * s
    # The way out, six ways, counts what stands before each cell.
    out = np.zeros(stops.shape)
    for axis in range(3):
        up = np.cumsum(stops, axis)
        out += np.exp(-(up - stops / 2)) + np.exp(-(up.max(axis, keepdims=True) - up + stops / 2))
    light *= (out / 6)[..., None]
    total = light.sum((0, 1, 2))
    each = light.sum(-1)
    if each.sum() <= 0:
        return [0.0] * 7
    at = np.stack(np.meshgrid(*[(np.arange(n) + 0.5) * s / full for n, full in zip(each.shape, dense.shape)], indexing="ij"), -1).reshape(-1, 3)
    at = np.minimum(at, 1.0) @ to[:, :3].T + to[:, 3]
    share = each.reshape(-1) / each.sum()
    middle = share @ at
    reach = math.sqrt(float(share @ ((at - middle) ** 2).sum(1)))
    return [*map(float, middle), max(reach * 0.7, cell), *(float(v) * (cell * s) ** 3 for v in total)]


def file_of(e):
    """The file with this frame of a volume, or nothing for one that nodes made."""
    v = e.data
    if not v.filepath or not v.grids.load():
        return ""
    path = bpy.path.abspath(v.grids.frame_filepath or v.filepath)
    return path if os.path.isfile(path) else ""


class Shelf:
    """Smoke that was made ready for the window once. Reading a file and working it out takes longer than a frame lasts, and a
    timeline goes round and round. What was used longest ago goes first when it gets too much."""

    def __init__(self, most=900_000_000):
        self.most, self.size, self.all, self.lock = most, 0, collections.OrderedDict(), threading.Lock()

    def get(self, k):
        with self.lock:
            if k in self.all:
                self.all.move_to_end(k)
                return True, self.all[k]
        return False, None

    def put(self, k, v):
        with self.lock:
            if k not in self.all:
                self.all[k] = v
                self.size += len(v) if v else 64
            while self.size > self.most and len(self.all) > 1:
                _, old = self.all.popitem(last=False)
                self.size -= len(old) if old else 64


shelf, tops_of, ahead = Shelf(), {}, {"worker": None}


def read(o, e, matrix, limit=MOST):
    """One volume, as the program takes it: its name, its heading and its cells. `None` if there is nothing to see."""
    path = file_of(e)
    if not path:
        return None
    m = e.data.materials[0] if len(e.data.materials) else None
    names = [g.name for g in e.data.grids]
    asked = [n for n in used_names(m.node_tree if m else None) if n in names and n != "density"]
    hot = next(iter(asked), next((n for n in HOT if n in names), ""))
    dense = next((n for n in ("density", names[0] if names else "") if n in names and n != hot), "")
    world = tuple(round(float(v), 6) for r in matrix for v in r)
    top = tops_of.get((path, hot))
    if top is None:
        top = tops_of[path, hot] = hottest(path, hot)
    made = look(m, hot, max(top, 1e-9))
    looks = (made[0], tuple(made[1]), made[2].tobytes())
    data = made_ready(path, dense, hot, world, looks, key(o), limit)
    if limit == MOST:
        prepare(path, dense, hot, world, m, key(o))
    return data


def hottest(path, hot):
    import openvdb
    if not hot:
        return 0.0
    g = openvdb.read(path, hot)
    return max(0.0, float(g.evalMinMax()[1])) if isinstance(g, openvdb.FloatGrid) and g.activeVoxelCount() else 0.0


def made_ready(path, dense, hot, world, looks, name, limit):
    k = (path, dense, hot, world, looks, name, limit)
    there, data = shelf.get(k)
    if not there:
        data = worked_out(path, dense, hot, world, looks, name, limit)
        shelf.put(k, data)
    return data


def prepare(path, dense, hot, world, m, name):
    """Has the other frames of a volume made ready meanwhile, by a thread that touches nothing of Blender's."""
    folder = os.path.dirname(path)
    stem = os.path.basename(path)[:-4].rstrip("0123456789")
    want = (folder, dense, hot, world, name, m.name if m else "")
    if want in done_ahead:
        return
    done_ahead.add(want)
    files = sorted(f for f in os.listdir(folder) if f.startswith(stem) and f.endswith(".vdb"))
    # How it looks hangs on how hot each frame gets, and only Blender's own thread can ask a material. So the thread finds the
    # heat, `step` the look, and the thread the rest.
    todo.extend((os.path.join(folder, f), dense, hot, world, name, want) for f in files)
    materials[want] = m
    if ahead["worker"] is None or not ahead["worker"].is_alive():
        ahead["worker"] = threading.Thread(target=work, daemon=True)
        ahead["worker"].start()


todo, done_ahead, materials, heats = collections.deque(), set(), {}, collections.deque()


def work():
    """The slow half of it: what each file holds. `step` gives it its look."""
    while todo or heats:
        if heats:
            path, dense, hot, world, looks, name = heats.popleft()
            try:
                made_ready(path, dense, hot, world, looks, name, MOST)
            except Exception as e:
                print("BloodBlender: smoke,", e)
            continue
        path, dense, hot, world, name, want = todo.popleft()
        try:
            if (path, hot) not in tops_of:
                tops_of[path, hot] = hottest(path, hot)
        except Exception:
            continue
        ready.append((path, dense, hot, world, name, want))


ready = collections.deque()


def step():
    """On Blender's own thread, now and then: gives the next frames their look, which takes no time."""
    for _ in range(min(len(ready), 20)):
        path, dense, hot, world, name, want = ready.popleft()
        try:
            made = look(materials[want], hot, max(tops_of[path, hot], 1e-9))
        except ReferenceError:
            continue
        heats.append((path, dense, hot, world, (made[0], tuple(made[1]), made[2].tobytes()), name))
    if heats and not ahead["worker"].is_alive():
        ahead["worker"] = threading.Thread(target=work, daemon=True)
        ahead["worker"].start()


def worked_out(path, dense, hot, world, looks, name, limit):
    import openvdb
    thick, color, glow = looks[0], list(looks[1]), np.frombuffer(looks[2], float).reshape(STEPS, 3)
    grids = [openvdb.read(path, n) if n else None for n in (dense, hot)]
    grids = [g if g is not None and isinstance(g, openvdb.FloatGrid) and g.activeVoxelCount() else None for g in grids]
    if not any(grids):
        return None
    boxes = [g.evalActiveVoxelBoundingBox() for g in grids if g]
    lo, hi = np.min([b[0] for b in boxes], 0) - 1, np.max([b[1] for b in boxes], 0) + 1
    size = hi - lo + 1
    # Taken wider apart where it is too much. It is never cut.
    step = max(1, math.ceil((float(np.prod(size.astype(float))) / limit) ** (1 / 3)), math.ceil(size.max() / 1000))
    cells, tops = [], []
    for g in grids:
        a = np.zeros(size, np.float32)
        if g:
            g.copyToArray(a, ijk=tuple(int(v) for v in lo))
        if step > 1:
            n = -(-size // step)
            a = np.pad(a, [(0, int(q * step - v)) for q, v in zip(n, size)]).reshape(n[0], step, n[1], step, n[2], step).mean((1, 3, 5))
        top = float(a.max())
        tops.append(top)
        cells.append(np.rint(np.clip(a / top, 0, 1) * 255).astype(np.uint8) if top > 0 else np.zeros(a.shape, np.uint8))
    shape_ = np.array(cells[0].shape)
    place = next(g for g in grids if g).transform
    corner = np.array(place.indexToWorld(tuple(float(v) for v in lo - 0.5)))
    ways = np.stack([np.array(place.indexToWorld(tuple(float(v) for v in lo - 0.5 + np.eye(3)[k] * shape_[k] * step))) - corner for k in range(3)], -1)
    world = np.array(world, float).reshape(4, 4)
    to = np.concatenate([world[:3, :3] @ ways, (world[:3, :3] @ corner + world[:3, 3])[:, None]], 1)
    cell = float(np.mean(np.linalg.norm(to[:, :3], axis=0) / shape_))
    if tops[1] <= 0:
        glow = np.zeros((STEPS, 3))
    thick *= tops[0]
    head = {"matrix": [float(v) for v in to.reshape(-1)], "size": [int(v) for v in shape_], "cell": cell, "thick": thick, "color": color,
            "glow": [round(float(v), 6) for v in glow.reshape(-1)], "lamp": lamp(cells[0], cells[1], thick, glow, to, cell)}
    if thick <= 0 and glow.max() <= 0:
        return None
    text, name = json.dumps(head).encode(), name.encode()
    return struct.pack("<I", len(name)) + name + struct.pack("<I", len(text)) + text + np.stack(cells, -1).transpose(2, 1, 0, 3).tobytes()


def key(o):
    return "v:" + o.original.name


def seal(e, matrix, looks):
    """What decides how it comes out, without reading it."""
    return file_of(e), tuple(round(v, 6) for r in matrix for v in r), looks, tuple(m.name if m else "" for m in e.data.materials)
