"""Simulations for what is selected. What Blender can do itself is set up as Blender's own, with settings that were
measured beside Bloodshot's. What it cannot is worked out by Bloodshot's solvers (by Anomaly, MIT) in the program,
unseen, and left behind as ordinary Blender things: a cached mesh, points with nodes, pieces, a volume, a material.
"""
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

PROGRAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "BloodBlender.exe")
KEPT = "bloodblender_sim"  # On what it was made from: which one, its numbers, and all that was added.
MADE = "bloodblender_made"  # On whatever was added, so that no simulation takes it for something solid.

DETAIL = ("Detail", 10.0, 5.0, 40.0)
SWITCHES, WHOLE = {"wet", "hang"}, {"pour", "pieces", "seed", "crystals", "count", "cells"}
SEED = ("Another one", 1.0, 1.0, 99.0)
# Each has its words and its sliders: name, start, least, most. SWITCHES are on or off, WHOLE ones have no parts.
KINDS = {
    "Jelly": ("Wobbles, squashes and springs back", {"stiff": ("Stiffness (kPa)", 30.0, 2.0, 500.0), "damp": ("Calms down", 0.02, 0.0, 0.3), "detail": ("Detail", 6.0, 4.0, 16.0)}),
    "Snow": ("Packs, clumps and breaks apart", {"detail": DETAIL}),
    "Mud": ("Slumps, then stops dead", {"detail": DETAIL}),
    "Sand": ("Runs and piles up", {"wet": ("Wet", 0.0, 0.0, 1.0), "detail": DETAIL}),
    "Dust": ("A cloud that sinks and spreads", {"pour": ("Pours for (frames)", 6.0, 1.0, 120.0), "settle": ("Sinks", 2.5, 0.0, 10.0), "swirl": ("Swirls", 0.6, 0.0, 3.0), "thin": ("Thins out", 0.0, 0.0, 3.0), "detail": ("Detail", 6.0, 3.0, 20.0)}),
    "Shatter": ("Breaks into pieces when it is hit", {"pieces": ("Pieces", 30.0, 3.0, 300.0), "strength": ("Strength", 1200.0, 0.0, 20000.0), "rough": ("Rough breaks", 0.0, 0.0, 1.0), "seed": SEED}),
    "Lightning": ("Strikes from here to the other thing selected, or down", {"spread": ("Branches", 1.0, 0.0, 3.0), "thick": ("Thickness (mm)", 15.0, 1.0, 100.0), "seed": SEED}),
    "River": ("Water runs down over it, from the other thing selected or its highest side", {"water": ("How deep", 1.0, 0.2, 5.0), "fast": ("How fast", 1.0, 0.1, 4.0), "wide": ("How wide", 1.0, 0.2, 5.0), "cells": ("Detail", 160.0, 48.0, 512.0)}),
    "Frost": ("Ice crystals grow over it", {"crystals": ("Crystals", 12.0, 1.0, 64.0), "seconds": ("Grows for (s)", 3.0, 0.2, 20.0), "seed": SEED}),
}
# Blender's own, set up. The weights are Bloodshot's for these cloths, in grams for a square metre.
CLOTH = {"weight": ("Weight (g/m2)", 81.0, 20.0, 1000.0), "bend": ("Stiffness", 1.0, 0.0, 20.0), "hang": ("Hangs from its top", 0.0, 0.0, 1.0), "wind": ("Wind (m/s)", 0.0, 0.0, 30.0)}
LIQUID = {"thick": ("Thickness", 0.0, 0.0, 1.0), "detail": ("Detail", 12.0, 6.0, 40.0)}
GAS = {"height": ("Height (times its size)", 4.0, 1.0, 12.0), "wild": ("Wildness", 0.9, 0.0, 2.0), "smoke": ("Smoke", 1.0, 0.0, 4.0), "detail": ("Detail", 10.0, 5.0, 30.0), "seed": SEED}


def like(base, **starts):
    return {k: (v[0], starts.get(k, v[1]), *v[2:]) for k, v in base.items()}


KINDS |= {
    "Fire": ("Burns with real flames", GAS),
    "Smoke": ("Smokes without a flame", like(GAS, height=6.0)),
    "Explosion": ("Goes off in a fireball", {"burst": ("Force", 6.0, 1.0, 9.0), "smoke": ("Smoke", 2.0, 0.0, 4.0), "detail": ("Detail", 11.0, 4.0, 20.0), "seed": SEED}),
    "Cotton": ("Folds and drapes", CLOTH),
    "Silk": ("Light, and flows", like(CLOTH, weight=70.0, bend=0.1)),
    "Denim": ("Heavy, with stiff folds", like(CLOTH, weight=400.0, bend=1.0)),
    "Rubber": ("Falls and bounces", {"bounce": ("Bounce", 0.7, 0.0, 1.0), "weight": ("Weight (kg)", 2.0, 0.01, 1000.0)}),
    "Stone": ("Falls and stays put", {"bounce": ("Bounce", 0.05, 0.0, 1.0), "weight": ("Weight (kg)", 50.0, 0.01, 10000.0)}),
    "Water": ("Pours and splashes", LIQUID),
    "Honey": ("Pours slowly and folds", like(LIQUID, thick=0.5)),
    "Sea": ("Becomes open water", {"wind": ("Wind (m/s)", 10.0, 1.0, 30.0), "height": ("Wave height", 1.0, 0.0, 5.0), "across": ("Size (m)", 100.0, 5.0, 1000.0)}),
    "Hair": ("Grows hair that hangs and swings", {"length": ("Length (cm)", 20.0, 1.0, 100.0), "count": ("Hairs", 400.0, 10.0, 5000.0), "wide": ("Thickness (mm)", 3.0, 0.1, 20.0), "stiff": ("Stiffness", 0.9, 0.0, 1.0)}),
}


class NoSim(Exception):
    """Why it cannot be done, in words for a person or an AI."""


def kept(o):
    try:
        return json.loads(o[KEPT]) if o and KEPT in o else None
    except ValueError:
        return None


def told(o):
    """What the window shows for an object: which it has, and a slider for each number."""
    o = origin(o)
    if o is None or o.type != "MESH" or MADE in o:
        return None
    k = kept(o) or {"kind": "", "numbers": {}}
    # What it is about to be counts, so that a slider does not jump back while the program works.
    if work and work.name == o.name:
        k = {"kind": work.kind, "numbers": work.numbers}
    return {"kind": k["kind"], "doing": doing() if work and work.name == o.name else "", "note": k.get("note", ""), "sliders": [
        {"id": i, "label": s[0], "kind": "BOOLEAN" if i in SWITCHES else "INT" if i in WHOLE else "FLOAT", "value": k["numbers"].get(i, s[1]), "low": s[2], "high": s[3]} for i, s in KINDS[k["kind"]][1].items()] if k["kind"] in KINDS else []}


def numbers(kind, given):
    if kind not in KINDS:
        raise NoSim(f"There is no {kind}. There are {', '.join(KINDS)}.")
    odd = set(given) - set(KINDS[kind][1])
    if odd:
        raise NoSim(f"{kind} has no {', '.join(sorted(odd))}. It has {', '.join(KINDS[kind][1])}.")
    return {i: min(max(float(given.get(i, s[1])), s[2]), s[3]) for i, s in KINDS[kind][1].items()}


# ── What the solvers are given ───────────────────────────────────────────────

def world_mesh(o, deps):
    """An object's corners in the world and its triangles, as it is now."""
    e = o.evaluated_get(deps)
    m = e.to_mesh()
    m.calc_loop_triangles()
    co, tri = np.empty(len(m.vertices) * 3, np.float32), np.empty(len(m.loop_triangles) * 3, np.int32)
    m.vertices.foreach_get("co", co)
    m.loop_triangles.foreach_get("vertices", tri)
    e.to_mesh_clear()
    w = np.array(e.matrix_world, np.float64)
    if np.linalg.det(w[:3, :3]) < 0:
        tri = tri.reshape(-1, 3)[:, ::-1].ravel()
    return co.reshape(-1, 3) @ w[:3, :3].T + w[:3, 3], tri


def flat(a, digits=6):
    return [round(float(x), digits) for x in np.asarray(a).ravel()]


def wider(a, b, lo, hi, size):
    """Whether something from `a` to `b` is ground for a thing from `lo` to `hi`: it reaches past it on every side."""
    return bool((a[:2] < lo[:2]).all() and (b[:2] > hi[:2]).all() and (b - a)[:2].min() > 1.8 * size)


def slab(half):
    """A box as corners and triangles."""
    v = [(a * half[0], b * half[1], c * half[2]) for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)]
    return np.array(v), np.array([0, 1, 3, 0, 3, 2, 4, 6, 7, 4, 7, 5, 0, 4, 5, 0, 5, 1, 2, 3, 7, 2, 7, 6, 0, 2, 6, 0, 6, 4, 1, 5, 7, 1, 7, 3])


def closed(tri):
    """Whether triangles shut something in: every edge is there once each way."""
    t = tri.reshape(-1, 3).astype(np.int64)
    e = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    n = int(t.max()) + 1
    return np.array_equal(np.sort(e[:, 0] * n + e[:, 1]), np.sort(e[:, 1] * n + e[:, 0]))


def shut(own, tri, down):
    """Ground that is open below, such as a terrain, with a copy of itself `down` below it and walls between the two."""
    n, t = len(own), tri.reshape(-1, 3).astype(np.int64)
    e = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    there = set(map(tuple, e.tolist()))
    rim = np.array([(a, b) for a, b in there if (b, a) not in there], np.int64).reshape(-1, 2)
    a, b = rim[:, 0], rim[:, 1]
    return np.concatenate([own, own + down]), np.concatenate([t.reshape(-1), (t[:, ::-1] + n).reshape(-1), np.stack([b, a, a + n, b, a + n, b + n], -1).reshape(-1)])


def within(co, tri, near, room, whole):
    """The corners and triangles of a large ground that anything in `near` can reach, or nothing if that is not much less.
    Of a `whole` body only its upper side."""
    t = tri.reshape(-1, 3)
    p = co[t]
    up = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])[:, 2]
    keep = ((p[..., :2].max(1) > near[0][:2] - room) & (p[..., :2].min(1) < near[1][:2] + room)).all(1)
    if whole:
        keep &= up > 1e-12
    if not keep.any() or keep.sum() > 0.7 * len(t):
        return None
    t = t[keep]
    # The faces of an open ground may look down. What is on it is above all the same.
    if up[keep].sum() < 0:
        t = t[:, ::-1]
    used, new = np.unique(t, return_inverse=True)
    return used, new.reshape(-1)


def boxy(own, tri, half):
    """Whether something fills most of the box round it, so that the box can stand for it."""
    a, b, c = (own[tri.reshape(-1, 3)[:, k]] for k in range(3))
    return abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum())) / 6 > 0.85 * 8 * float(np.prod(half))


def columns(co, tri, near, count):
    """The top of something uneven as `count` columns each way: middle and half size of each, where it is near."""
    from mathutils.bvhtree import BVHTree
    tree = BVHTree.FromPolygons(co.tolist(), tri.reshape(-1, 3).tolist())
    lo, hi = np.maximum(co.min(0), near[0]), np.minimum(co.max(0), near[1])
    foot, top = float(min(co[:, 2].min(), near[0][2])) - 0.1 * float((hi - lo).max()), float(co[:, 2].max()) + 1.0
    step, out = (hi - lo)[:2] / count, []
    for i in range(count):
        for j in range(count):
            x, y = float(lo[0] + (i + 0.5) * step[0]), float(lo[1] + (j + 0.5) * step[1])
            hit = tree.ray_cast(Vector((x, y, top)), Vector((0, 0, -1)))[0]
            if hit and hit.z > foot:
                out += [x, y, (hit.z + foot) / 2, float(step[0]) / 2, float(step[1]) / 2, (hit.z - foot) / 2]
    return flat(out)


def solids(scene, target, first, last, near, body, fine=8):
    """Everything else that is solid here: its shape round its own middle, and where it is on each frame. What is uneven
    and stays where it is comes as columns too, `fine` each way."""
    deps = bpy.context.evaluated_depsgraph_get()
    out, moving = [], []
    lo, hi = near
    for o in bpy.context.view_layer.objects:
        if o == target or o.type != "MESH" or MADE in o or gone_soft(o) or not o.visible_get() or not o.data.polygons:
            continue
        e = o.evaluated_get(deps)
        co, tri = world_mesh(o, deps)
        whole = tri
        if not len(tri) or len(co) > 200000 or (co.max(0) < lo).any() or (co.min(0) > hi).any():
            continue
        place, turn, _ = e.matrix_world.decompose()
        box = np.array([c[:] for c in e.bound_box])
        middle = Vector(((box.min(0) + box.max(0)) / 2).tolist())
        r = np.array(turn.to_matrix())
        centre = np.array(e.matrix_world @ middle)
        own = (co - centre) @ r
        half = np.abs(own).max(0)
        level = np.ptp(co[:, 2]) < 1e-4 and wider(co.min(0), co.max(0), *body)
        if not level:
            # Something thin has a body too, under its face, or things would fall through it.
            thin = half < 0.02 * body[2]
            if thin.any():
                half = np.where(thin, 0.02 * body[2], half)
                axis = int(np.argmax(thin))
                down = r[:, axis] * (-1.0 if r[2, axis] > 0 else 1.0) * half[axis]
                middle = e.matrix_world.inverted() @ Vector((centre + down).tolist())
            if thin.any():
                own, tri = slab(half)
            else:
                whole_, still = closed(tri), not (o.animation_data or o.parent or o.constraints or o.rigid_body)
                part = within(co, tri, near, body[2], whole_) if still and len(tri) > 6000 else None
                if part:
                    own, tri = own[part[0]], part[1]
                if part or not whole_:
                    own, tri = shut(own, tri, np.array((0, 0, -max(0.3 * body[2], 0.02 * float(half.max())))) @ r)
        round_ = (o.rigid_body and o.rigid_body.collision_shape == "SPHERE") or (len(co) > 20 and np.std(np.linalg.norm(own, axis=1)) < 0.02 * half.max() and np.ptp(half) < 0.05 * half.max())
        uneven = not level and not round_ and not thin.any() and not boxy((co - centre) @ r, whole, half)
        out.append({"columns": columns(co, whole, near, fine) if uneven else [], "shape": "plane" if level else "sphere" if round_ else "box", "half": flat(half), "verts": flat(own), "tris": tri.tolist(), "path": [], "friction": min(max(o.rigid_body.friction, 0.0), 2.0) if o.rigid_body else 0.5})
        moving.append((o, middle))
    # Only what moves needs more than one place.
    now = scene.frame_current
    try:
        moves = any(o.animation_data or o.parent or o.constraints or o.rigid_body for o, _ in moving)
        for f in range(first, (last if moves else first) + 1):
            scene.frame_set(f)
            deps = bpy.context.evaluated_depsgraph_get()
            for s, (o, middle) in zip(out, moving):
                w = o.evaluated_get(deps).matrix_world
                p, q = w @ middle, w.to_quaternion()
                s["path"].append(flat((*p, q.x, q.y, q.z, q.w)))
    finally:
        scene.frame_set(now)
    for s in out:
        if all(np.allclose(p, s["path"][0], atol=1e-6) for p in s["path"]):
            s["path"] = s["path"][:1]
        else:
            # Columns stand still, and a box moves.
            s["columns"] = []
    return out


def partner(o, kind):
    """The other thing a river comes from or lightning strikes. It stays the same one until another is selected along with it."""
    also = [x for x in bpy.context.view_layer.objects if x.select_get() and x != o and MADE not in x and x.type not in {"CAMERA", "LIGHT", "LIGHT_PROBE", "SPEAKER"}]
    k = kept(o)
    if k and k["kind"] == kind and not (also and o.select_get()):
        return bpy.data.objects.get(k.get("with") or "")
    return also[0] if also else None


def order(scene, o, kind, n):
    """What the program is asked for."""
    first, last = scene.frame_start, scene.frame_end
    now = scene.frame_current
    scene.frame_set(first)
    try:
        co, tri = world_mesh(o, bpy.context.evaluated_depsgraph_get())
    finally:
        scene.frame_set(now)
    if not len(tri):
        raise NoSim(f"{o.name} has no faces.")
    lo, hi = co.min(0), co.max(0)
    size = float((hi - lo).max())
    if size <= 0:
        raise NoSim(f"{o.name} has no size.")
    a = {"fps": scene.render.fps / scene.render.fps_base, "frames": last - first + 1, "verts": flat(co), "tris": tri.tolist(), "turn": flat((lambda q: (q.x, q.y, q.z, q.w))(o.matrix_world.to_quaternion())), "gravity": -scene.gravity.z if scene.use_gravity else 0.0, "seed": int(n.get("seed", 1))}
    if kind in {"Jelly", "Snow", "Mud", "Sand", "Dust"}:
        reach = np.array([size * 6 + 2, size * 6 + 2, 1000.0])
        there = solids(scene, o, first, last, (lo - reach, hi + (size, size, size)), (lo, hi, size))
        floor = floor_under(o, lo, hi, size)
        drop = max(lo[2] - floor, 0.0)
        # As far to the sides as it could run.
        side = size * 1.2 + min(drop, 3.0 * size) * 0.8
        a |= {"solids": there, "low": flat((lo[0] - side, lo[1] - side, floor)), "high": flat((hi[0] + side, hi[1] + side, hi[2] + size * 0.3)), "cell": size / n["detail"]}
        if kind == "Jelly":
            a |= {"what": "jelly", "stiff": n["stiff"] * 1000.0, "damp": n["damp"]}
        elif kind == "Dust":
            a |= {"what": "dust", "density": 1.0, "pour": int(n["pour"]), "settle": n["settle"], "swirl": n["swirl"], "thin": n["thin"]}
        else:
            a |= {"what": kind.lower(), "kind": "wet" if n.get("wet", 0) >= 0.5 else ""}
    elif kind in {"Fire", "Smoke", "Explosion"}:
        boom = kind == "Explosion"
        tall = size * (8.0 if boom else n["height"])
        floor = floor_under(o, lo, hi, size)
        side = size * 0.6 + tall * (0.65 if boom else 0.35)
        low, high = np.array((lo[0] - side, lo[1] - side, max(floor, lo[2] - side))), hi + (side, side, tall * (1.4 if boom else 1.7))
        cell = max(size / n["detail"], float(np.prod(high - low) / 3e6) ** (1 / 3))
        a |= {"what": "smoke" if kind == "Smoke" else "fire", "low": flat(low), "high": flat(high), "cell": cell, "solids": solids(scene, o, first, first, (low, high), (lo, hi, size), 48),
              "height": tall, "rise": 0.8 * math.sqrt(size * 2), "wild": n.get("wild", 1.2), "smoke": n["smoke"]} | ({"burst": n["burst"], "lasts": 0.25} if boom else {})
    elif kind == "River":
        a |= river_ground(o, lo, hi, n)
    elif kind == "Shatter":
        a |= {"what": "break", "count": int(n["pieces"]), "rough": n["rough"] * size * 0.03, "density": 2400.0}
    elif kind == "Lightning":
        middle = (lo + hi) / 2
        other = partner(o, kind)
        a["with"] = other.name if other else ""
        if other:
            to = other.matrix_world.translation
        else:
            deps = bpy.context.evaluated_depsgraph_get()
            hit, place, *_ = scene.ray_cast(deps, Vector((middle[0], middle[1], lo[2] - 1e-3)), Vector((0, 0, -1)))
            to = place if hit else Vector((middle[0], middle[1], lo[2] - 2.0 * size))
        a |= {"what": "arc", "kind": "lichtenberg" if n["spread"] > 2 else "tesla" if n["spread"] > 0.5 else "welding", "from": flat((middle[0], middle[1], lo[2])), "to": flat(to), "thick": n["thick"] / 1000.0}
        for x in ("verts", "tris"):
            a[x] = []
    elif kind == "Frost":
        a |= {"what": "frost", "count": int(n["crystals"]), "size": 1024, "verts": [], "tris": []}
    return a


def upstream(ground, there):
    """Where a river would come in: the highest valley that the edge of the ground cuts through."""
    inner = np.pad(there, 1)
    inner = there & inner[:-2, 1:-1] & inner[2:, 1:-1] & inner[1:-1, :-2] & inner[1:-1, 2:]
    edge = np.argwhere(there & ~inner)
    middle = np.argwhere(there).mean(0)
    edge = edge[np.argsort(np.arctan2(*(edge - middle).T))]
    h = ground[tuple(edge.T)]
    h = sum(np.roll(h, k) for k in range(-2, 3)) / 5
    count, found = len(h), []
    for k in range(count):
        if h[k] > min(h[k - 1], h[(k + 1) % count]):
            continue
        # How far one has to climb, either way, before it goes lower than here.
        climbs = []
        for way in (1, -1):
            ring = h[(k + way * np.arange(1, count)) % count]
            lower = np.flatnonzero(ring < h[k])
            climbs.append(ring[:lower[0] + 1].max() - h[k] if len(lower) else np.inf)
        found.append((min(climbs), float(h[k]), k))
    valleys = [f for f in found if np.isfinite(f[0])]
    if valleys and max(valleys)[0] > 0.05 * np.ptp(h):
        k = max((f for f in valleys if f[0] > max(valleys)[0] / 3), key=lambda f: f[1])[2]
    else:
        # A plain slope: the middle of its top side.
        top = edge[h >= h.max() - 0.02 * max(np.ptp(h), 1e-9)]
        k = int(np.abs(edge - top.mean(0)).sum(1).argmin()) if np.ptp(h) > 1e-6 else 0
    return tuple(int(v) for v in edge[k])


def river_ground(o, lo, hi, n):
    """The ground as heights on a grid with all that lies on it, and where the water comes in."""
    from mathutils.bvhtree import BVHTree
    deps, trees, count = bpy.context.evaluated_depsgraph_get(), [], int(n["cells"])
    near = [x for x in others(o) if (lambda c: (c.max(0) > lo).all() and (c.min(0)[:2] < hi[:2]).all())(world_mesh(x, deps)[0])]
    for x in [o, *near]:
        co, tri = world_mesh(x, deps)
        trees.append(BVHTree.FromPolygons(co.tolist(), tri.reshape(-1, 3).tolist()))
    size = float((hi - lo)[:2].max())
    cell, up = size / count, float(hi[2]) + size
    ground = np.full((count, count), -1e9)
    for j in range(count):
        for i in range(count):
            for t in trees:
                hit = t.ray_cast(Vector((lo[0] + (i + 0.5) * cell, lo[1] + (j + 0.5) * cell, up)), Vector((0, 0, -1)))[0]
                if hit:
                    ground[j, i] = max(ground[j, i], hit.z)
    there = ground > -1e8
    if there.sum() < 64:
        raise NoSim(f"{o.name} is no ground for a river. It needs a side that faces up.")
    bottom = float(ground[there].min())
    ground[~there] = bottom - size * 0.05
    other = partner(o, "River")
    if other:
        w = other.matrix_world.translation
        j, i = (min(max(int((w[k] - lo[k]) / cell), 1), count - 2) for k in (1, 0))
    else:
        j, i = upstream(ground, there)
    y, x = np.mgrid[0:count, 0:count]
    r = np.hypot(x - i, y - j) * cell
    wide = 0.04 * size * n["wide"]
    spring = ((r < wide) & there).astype(float)
    # It sets off downhill, or for the middle where the ground is level.
    around = (r < 3 * wide) & there
    gy, gx = np.gradient(np.where(there, ground, bottom), cell)
    way = -np.array((gx[around].mean(), gy[around].mean()))
    if np.linalg.norm(way) < 0.02:
        way = np.array((count / 2 - i, count / 2 - j))
    way = way / max(np.linalg.norm(way), 1e-9)
    level = 0.015 * size * n["water"]
    return {"what": "river", "with": other.name if other else "", "size": count, "cell": cell, "ground": flat(ground), "depth": [0.0] * count ** 2, "spring": flat(spring), "level": level, "speed": 1.2 * math.sqrt(9.81 * level) * n["fast"], "velocity": flat((*way, 0.0)), "verts": [], "tris": []}


# ── What comes back ──────────────────────────────────────────────────────────

# What has one of these is itself as it was: a river's bed, a burning log, a head with hair.
STAYS = {"River", "Fire", "Smoke", "Lightning", "Frost", "Hair"}


def gone_soft(o):
    """Whether a simulation moves the thing itself or stands in its place, so that nothing can rest on it."""
    k = kept(o)
    return bool(k) and k["kind"] not in STAYS


def others(o):
    return [x for x in bpy.context.view_layer.objects if x.type == "MESH" and x != o and MADE not in x and not gone_soft(x) and x.visible_get() and x.data.polygons]


def floor_under(o, lo, hi, size):
    """How high the ground is that is clearly wider than the thing on it. A ball below is none. Uneven ground counts by
    its lowest place round about, so that things can run down to it."""
    from mathutils.bvhtree import BVHTree
    deps, under = bpy.context.evaluated_depsgraph_get(), []
    for x in others(o):
        c, t = world_mesh(x, deps)
        if not len(c):
            continue
        a, b = c.min(0), c.max(0)
        if not wider(a, b, lo, hi, size) or a[2] > lo[2] + 1e-3:
            continue
        if b[2] <= lo[2] + 1e-3 and b[2] - a[2] < 0.02 * size:
            under.append(float(b[2]))
            continue
        tree = BVHTree.FromPolygons(c.tolist(), t.reshape(-1, 3).tolist())
        mid, reach = (lo + hi) / 2, (hi - lo) / 2 + size
        hits = [tree.ray_cast(Vector((mid[0] + u * reach[0], mid[1] + v * reach[1], lo[2] + 1e-3)), Vector((0, 0, -1)))[0] for u in np.linspace(-1, 1, 9) for v in np.linspace(-1, 1, 9)]
        if tree.ray_cast(Vector((mid[0], mid[1], lo[2] + 1e-3)), Vector((0, 0, -1)))[0]:
            under.append(min(h.z for h in hits if h))
    return max(under) if under else float(lo[2]) - 2.0 * size


def folder_for(o):
    """Where long results live: beside the file, or among Blender's temporary ones while there is no file."""
    base = bpy.path.abspath("//bloodblender") if bpy.data.filepath else os.path.join(bpy.app.tempdir or tempfile.gettempdir(), "bloodblender")
    path = os.path.join(base, re.sub(r"[^\w.-]+", "_", o.name))
    os.makedirs(path, exist_ok=True)
    return path


def in_file(path):
    return bpy.path.relpath(path) if bpy.data.filepath else path


def pc2(path, frames, first):
    n, k, _ = frames.shape
    with open(path, "wb") as f:
        f.write(struct.pack("<12siiffi", b"POINTCACHE2\0", 1, k, float(first), 1.0, n))
        f.write(frames.astype("<f4").tobytes())


def settle(to):
    """Before a file is saved: what was cached among Blender's temporary files, which it clears, goes beside the file."""
    base = os.path.join(bpy.app.tempdir or tempfile.gettempdir(), "bloodblender")
    home = os.path.join(os.path.dirname(to), "bloodblender")
    for o in bpy.data.objects:
        k = kept(o)
        if not k:
            continue
        for x in (bpy.data.objects.get(n) for n in k["objects"]):
            for m in x.modifiers if x else ():
                if m.type == "FLUID" and m.fluid_type == "DOMAIN" and os.path.normcase(m.domain_settings.cache_directory).startswith(os.path.normcase(base)):
                    m.domain_settings.cache_directory = "//bloodblender/" + os.path.relpath(m.domain_settings.cache_directory, base).replace("\\", "/")
        if not any(os.path.normcase(f).startswith(os.path.normcase(base)) for f in k["files"]):
            continue
        moved = {}
        for f in k["files"]:
            new = os.path.join(home, os.path.relpath(f, base))
            if os.path.isdir(f):
                shutil.copytree(f, new, dirs_exist_ok=True)
            elif os.path.exists(f):
                os.makedirs(os.path.dirname(new), exist_ok=True)
                shutil.copy(f, new)
            moved[os.path.normcase(f)] = new
        for x in [o, *(bpy.data.objects.get(n) for n in k["objects"])]:
            for m in x.modifiers if x else ():
                if m.type == "MESH_CACHE" and os.path.normcase(m.filepath) in moved:
                    m.filepath = moved[os.path.normcase(m.filepath)]
            if x and x.type == "VOLUME" and os.path.normcase(os.path.dirname(x.data.filepath)) in moved:
                x.data.filepath = os.path.join(moved[os.path.normcase(os.path.dirname(x.data.filepath))], os.path.basename(x.data.filepath))
        # No path of this computer stays in the file.
        o[KEPT] = json.dumps(k | {"files": ["//bloodblender/" + os.path.relpath(f, home).replace("\\", "/") for f in moved.values()]})


def cached(o, path, first):
    m = o.modifiers.new("BloodBlender", "MESH_CACHE")
    m.cache_format, m.filepath, m.frame_start = "PC2", in_file(path), first
    return m


def new_object(scene, o, name, data, k):
    x = bpy.data.objects.new(f"{o.name} {name}", data)
    x[MADE] = o.name
    (o.users_collection[0] if o.users_collection else scene.collection).objects.link(x)
    k["objects"].append(x.name)
    return x


def hide(o, k):
    k["shown"] = [o.hide_viewport, o.hide_render]
    o.hide_viewport = o.hide_render = True


def tree(name, build, kind="GeometryNodeTree"):
    t = bpy.data.node_groups.get(name)
    if t is None:
        t = bpy.data.node_groups.new(name, kind)
        build(t)
    return t


def socket(t, name, kind, value=None, low=None, high=None, out=False):
    s = t.interface.new_socket(name, in_out="OUTPUT" if out else "INPUT", socket_type=kind)
    if value is not None:
        s.default_value = value
    if low is not None:
        s.min_value, s.max_value = low, high
    return s


def chain(t, *steps):
    """Nodes in a row: each a type, what its first link goes to, and its other inputs by name."""
    last, x = None, 0
    for kind, into, given in steps:
        n = t.nodes.new(kind)
        n.location = (x, 0)
        x += 220
        for a, v in given.items():
            if a.startswith("."):
                setattr(n, a[1:], v)
            elif isinstance(v, bpy.types.NodeSocket):
                t.links.new(v, n.inputs[a])
            else:
                n.inputs[a].default_value = v
        if last is not None:
            t.links.new(last, n.inputs[into])
        last = next((s for s in n.outputs if s.enabled), None)
    return last


def grains(t):
    """Each point as a little pebble."""
    socket(t, "Geometry", "NodeSocketGeometry", out=True)
    socket(t, "Geometry", "NodeSocketGeometry")
    socket(t, "Grain size", "NodeSocketFloat", 0.01, 0.0001, 10.0)
    socket(t, "Material", "NodeSocketMaterial")
    start = t.nodes.new("NodeGroupInput")
    start.location = (-300, 0)
    pebble = t.nodes.new("GeometryNodeMeshIcoSphere")
    pebble.location = (0, -250)
    pebble.inputs["Subdivisions"].default_value = 1
    t.links.new(start.outputs["Grain size"], pebble.inputs["Radius"])
    size = t.nodes.new("FunctionNodeRandomValue")
    size.location = (0, -450)
    size.data_type = "FLOAT_VECTOR"
    size.inputs["Min"].default_value, size.inputs["Max"].default_value = (0.7, 0.7, 0.7), (1.2, 1.2, 1.2)
    end = chain(t, ("GeometryNodeMeshToPoints", 0, {}), ("GeometryNodeInstanceOnPoints", "Points", {"Instance": pebble.outputs["Mesh"], "Scale": size.outputs[0]}), ("GeometryNodeRealizeInstances", 0, {}), ("GeometryNodeSetMaterial", "Geometry", {"Material": start.outputs["Material"]}))
    t.links.new(start.outputs["Geometry"], next(n for n in t.nodes if n.type == "MESH_TO_POINTS").inputs[0])
    out = t.nodes.new("NodeGroupOutput")
    out.location = (900, 0)
    t.links.new(end, out.inputs[0])


def skin(t):
    """One smooth surface round all points."""
    socket(t, "Geometry", "NodeSocketGeometry", out=True)
    socket(t, "Geometry", "NodeSocketGeometry")
    socket(t, "Grain size", "NodeSocketFloat", 0.02, 0.0001, 10.0)
    socket(t, "Fineness", "NodeSocketFloat", 0.01, 0.0005, 10.0)
    socket(t, "Smooth", "NodeSocketInt", 6, 0, 50)
    socket(t, "Material", "NodeSocketMaterial")
    start = t.nodes.new("NodeGroupInput")
    start.location = (-300, 0)
    # The steps of the solver's grid go, the shape stays.
    where, blur = t.nodes.new("GeometryNodeInputPosition"), t.nodes.new("GeometryNodeBlurAttribute")
    where.location, blur.location, blur.data_type = (200, -300), (400, -300), "FLOAT_VECTOR"
    t.links.new(where.outputs[0], next(i for i in blur.inputs if i.enabled and i.name == "Value"))
    t.links.new(start.outputs["Smooth"], blur.inputs["Iterations"])
    end = chain(t, ("GeometryNodeMeshToPoints", 0, {}), ("GeometryNodePointsToVolume", "Points", {"Resolution Mode": "Size", "Voxel Size": start.outputs["Fineness"], "Radius": start.outputs["Grain size"], "Density": 1.0}),
                ("GeometryNodeVolumeToMesh", "Volume", {"Threshold": 0.1}), ("GeometryNodeSetPosition", "Geometry", {"Position": blur.outputs[0]}), ("GeometryNodeSetShadeSmooth", 0, {}), ("GeometryNodeSetMaterial", "Geometry", {"Material": start.outputs["Material"]}))
    t.links.new(start.outputs["Geometry"], next(n for n in t.nodes if n.type == "MESH_TO_POINTS").inputs[0])
    out = t.nodes.new("NodeGroupOutput")
    out.location = (1100, 0)
    t.links.new(end, out.inputs[0])


def strike(t):
    """What of an arc has been reached yet."""
    socket(t, "Geometry", "NodeSocketGeometry", out=True)
    socket(t, "Geometry", "NodeSocketGeometry")
    socket(t, "Reach", "NodeSocketFloat", 1.0, 0.0, 1.0)
    start = t.nodes.new("NodeGroupInput")
    start.location = (-300, 0)
    late = t.nodes.new("GeometryNodeInputNamedAttribute")
    late.location = (-300, -250)
    late.inputs["Name"].default_value = "late"
    more = t.nodes.new("FunctionNodeCompare")
    more.location = (-80, -200)
    t.links.new(late.outputs["Attribute"], more.inputs[0])
    t.links.new(start.outputs["Reach"], more.inputs[1])
    cut = t.nodes.new("GeometryNodeDeleteGeometry")
    cut.location = (150, 0)
    t.links.new(start.outputs["Geometry"], cut.inputs[0])
    t.links.new(more.outputs[0], cut.inputs["Selection"])
    out = t.nodes.new("NodeGroupOutput")
    out.location = (400, 0)
    t.links.new(cut.outputs[0], out.inputs[0])


def feed(m, **values):
    """Sets a nodes modifier's inputs by the names they show."""
    for i in m.node_group.interface.items_tree:
        if i.item_type == "SOCKET" and i.in_out == "INPUT" and i.name.replace(" ", "_").lower() in values:
            v = values[i.name.replace(" ", "_").lower()]
            try:
                getattr(m.properties.inputs, i.identifier).value = v
            except AttributeError:
                m[i.identifier] = v


def input_path(m, name):
    i = next(i for i in m.node_group.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT" and i.name == name)
    return f'modifiers["{m.name}"].properties.inputs.{i.identifier}.value' if hasattr(m, "properties") else f'modifiers["{m.name}"]["{i.identifier}"]'


LOOK = "bloodblender_look"


def ours(name):
    """The material made here for this look. One of the person's own may well have the same name, and is left alone."""
    return next((m for m in bpy.data.materials if m.get(LOOK) == name), None)


def plain_material(name, color, rough, glow=0.0):
    m = ours(name)
    if m is None:
        m = bpy.data.materials.new(name)
        m[LOOK] = name
        if m.node_tree is None:
            m.use_nodes = True
        p = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
        p.inputs["Base Color"].default_value, p.inputs["Roughness"].default_value = (*color, 1.0), rough
        if glow:
            p.inputs["Emission Color"].default_value, p.inputs["Emission Strength"].default_value = (*color, 1.0), glow
    return m


def own_material(o):
    return next((s.material for s in o.material_slots if s.material), None)


def take_jelly(scene, o, k, data):
    n, count = np.frombuffer(data, "<u4", 2)
    w = np.frombuffer(data, "<f4", offset=8).reshape(n, count, 3)
    back = np.array(o.matrix_world.inverted(), np.float64)
    path = os.path.join(folder_for(o), "jelly.pc2")
    pc2(path, w @ back[:3, :3].T + back[:3, 3], scene.frame_start)
    k["modifiers"].append(cached(o, path, scene.frame_start).name)
    k["files"].append(in_file(path))


LOOKS = {"Snow": ((0.92, 0.95, 1.0), 0.6), "Mud": ((0.14, 0.085, 0.048), 0.35), "Sand": ((0.76, 0.62, 0.40), 0.9)}


def take_grains(scene, o, k, data):
    kind = k["kind"]
    n, count = np.frombuffer(data, "<u4", 2)
    w = np.frombuffer(data, "<f4", offset=8).reshape(n, count, 3)
    path = os.path.join(folder_for(o), kind.lower() + ".pc2")
    # Its origin is where the other's is, so that it can be taken hold of there.
    middle = o.matrix_world.translation.copy()
    w = w - np.array(middle, np.float32)
    pc2(path, w, scene.frame_start)
    k["files"].append(in_file(path))
    m = bpy.data.meshes.new(f"{o.name} {kind.lower()}")
    m.vertices.add(int(count))
    m.vertices.foreach_set("co", w[0].ravel())
    m.update()
    x = new_object(scene, o, kind.lower(), m, k)
    x.location = middle
    x.data.materials.append(own_material(o) or plain_material(kind, *LOOKS[kind]))
    cached(x, path, scene.frame_start)
    g = x.modifiers.new("Grains", "NODES")
    gap = k["cell"] * 0.5
    if kind == "Sand":
        g.node_group = tree("BloodBlender grains", grains)
        feed(g, grain_size=gap * 0.55, material=x.data.materials[0])
    else:
        g.node_group = tree("BloodBlender skin", skin)
        feed(g, grain_size=gap * 0.95, fineness=gap * 0.5, material=x.data.materials[0])
    hide(o, k)


def new_folder(o, name):
    """An empty folder that had no other name before. Blender knows a volume by its file, and would go on to show the
    one from before in a file that was written over."""
    root = folder_for(o)
    old = [f for f in os.listdir(root) if f == name or f.startswith(name + " ") and f[len(name) + 1:].isdigit()]
    n = max([int(f[len(name) + 1:] or 0) for f in old], default=0) + 1
    for f in old:
        shutil.rmtree(os.path.join(root, f), ignore_errors=True)
    folder = os.path.join(root, f"{name} {n}")
    os.makedirs(folder)
    return folder


def take_dust(scene, o, k, data):
    import openvdb
    folder = new_folder(o, "dust")
    head, i = np.frombuffer(data, "<u4"), 1
    f = head.view("<f4")
    for j in range(int(head[0])):
        nx, ny, nz = (int(v) for v in head[i:i + 3])
        lo, cell = f[i + 3:i + 6], float(f[i + 6])
        i += 7
        d = f[i:i + nx * ny * nz].reshape(nz, ny, nx).transpose(2, 1, 0) if nx else np.zeros((1, 1, 1), "f4")
        i += nx * ny * nz
        g = openvdb.FloatGrid()
        g.copyFromArray(np.ascontiguousarray(d), tolerance=1e-4)
        g.name = "density"
        cell = cell or k["cell"]
        g.transform = openvdb.createLinearTransform([[cell, 0, 0, 0], [0, cell, 0, 0], [0, 0, cell, 0], [float(lo[0]) + cell / 2, float(lo[1]) + cell / 2, float(lo[2]) + cell / 2, 1]])
        openvdb.write(os.path.join(folder, f"dust_{scene.frame_start + j:04d}.vdb"), grids=[g])
    v = bpy.data.volumes.new(f"{o.name} dust")
    v.filepath = in_file(os.path.join(folder, f"dust_{scene.frame_start:04d}.vdb"))
    v.is_sequence, v.frame_duration, v.frame_start, v.frame_offset = True, int(head[0]), scene.frame_start, scene.frame_start - 1
    x = new_object(scene, o, "dust", v, k)
    m = ours("Dust")
    if m is None:
        m = bpy.data.materials.new("Dust")
        m[LOOK] = "Dust"
        if m.node_tree is None:
            m.use_nodes = True
        t = m.node_tree
        t.nodes.clear()
        a, b = t.nodes.new("ShaderNodeVolumePrincipled"), t.nodes.new("ShaderNodeOutputMaterial")
        b.location.x = 300
        a.inputs["Color"].default_value, a.inputs["Density"].default_value = (0.55, 0.48, 0.40, 1.0), 8.0
        t.links.new(a.outputs[0], b.inputs["Volume"])
    x.data.materials.append(m)
    k["files"].append(in_file(folder))
    hide(o, k)


def take_gas(scene, o, k, data):
    import openvdb
    kind = k["kind"]
    folder = new_folder(o, kind.lower())
    count, nx, ny, nz = (int(v) for v in np.frombuffer(data, "<u4", 4))
    lx, ly, lz, cell = (float(v) for v in np.frombuffer(data, "<f4", 4, 16))
    cells = np.frombuffer(data, np.uint8, offset=32).reshape(count, nz, ny, nx, 4)
    place = openvdb.createLinearTransform([[cell, 0, 0, 0], [0, cell, 0, 0], [0, 0, cell, 0], [lx + cell / 2, -(lz + nz * cell) + cell / 2, ly + cell / 2, 1]])
    # The room it was worked out in must not show as a flat cut: smoke wears away over the upper half and by the sides,
    # from its thinnest parts on. What an explosion leaves thins out with time, as there is nothing to feed it.
    ease = lambda t: (lambda q: q * q * (3 - 2 * q))(np.clip(t, 0, 1))
    x, z, y = (np.abs((np.arange(nx) + 0.5) / nx * 2 - 1), np.abs((np.arange(nz) + 0.5) / nz * 2 - 1), (np.arange(ny) + 0.5) / ny)
    side = (x[:, None] ** 4 + z[None, :] ** 4) ** 0.25
    fade = (ease((0.98 - side) / 0.25)[:, :, None] * ease((0.98 - y) / 0.5)[None, None, :]).astype(np.float32)
    second = scene.render.fps / scene.render.fps_base
    for j in range(count):
        thin = np.float32(math.exp(-max(j / second - 0.6, 0.0) / 0.9)) if kind == "Explosion" else np.float32(1)
        grids = []
        for name, c, most in (("density", 0, 3.0), ("flame", 1, 1.0)):
            g = openvdb.FloatGrid()
            v = cells[j, ::-1, :, :, c].transpose(2, 0, 1).astype(np.float32) * (most / 255.0)
            g.copyFromArray(np.ascontiguousarray(np.maximum(v * fade * thin - (0.06 * most) * (1 - fade * thin), 0.0)), tolerance=0.006)
            g.name, g.transform = name, place
            grids.append(g)
        openvdb.write(os.path.join(folder, f"{kind.lower()}_{scene.frame_start + j:04d}.vdb"), grids=grids)
    v = bpy.data.volumes.new(f"{o.name} {kind.lower()}")
    v.filepath = in_file(os.path.join(folder, f"{kind.lower()}_{scene.frame_start:04d}.vdb"))
    v.is_sequence, v.frame_duration, v.frame_start, v.frame_offset = True, count, scene.frame_start, scene.frame_start - 1
    x = new_object(scene, o, kind.lower(), v, k)
    x.data.materials.append(gas_material(kind))
    k["files"].append(in_file(folder))
    if kind == "Explosion":
        hide(o, k)


def take_river(scene, o, k, data):
    from . import ai
    count, n = (int(v) for v in np.frombuffer(data, "<u4", 2))
    a = np.frombuffer(data, "<f4", offset=8).reshape(count, n, n, 4)
    deps = bpy.context.evaluated_depsgraph_get()
    co, tri = world_mesh(o, deps)
    lo, cell = co.min(0), k["cell"]
    # Where it is dry the sheet lies under the bed itself, never on a stone: it would stick out below the stone's belly.
    from mathutils.bvhtree import BVHTree
    tree, high = BVHTree.FromPolygons(co.tolist(), tri.reshape(-1, 3).tolist()), float(co[:, 2].max()) + 1.0
    bed = a[0, ..., 1].astype(np.float64)
    for q in np.ndindex(n, n):
        hit = tree.ray_cast(Vector((lo[0] + (q[1] + 0.5) * cell, lo[1] + (q[0] + 0.5) * cell, high)), Vector((0, 0, -1)))[0]
        if hit:
            bed[q] = hit.z
    # Stones stand in the water: beside one it is as deep as further off.
    free = (a[0, ..., 1] - bed < 0.5 * cell).astype(np.float64)
    # On a steep bank a film that has run up is no water's edge. The level beside it is.
    steep = np.hypot(*np.gradient(a[0, ..., 1].astype(np.float64), cell))
    # Between two corners the ground may dip, so it goes under the lowest ground next to it.
    around = np.pad(bed, 1, mode="edge")
    bed = np.min([around[1 + i:n + 1 + i, 1 + j:n + 1 + j] for i in (-1, 0, 1) for j in (-1, 0, 1)], 0) - 0.5 * cell
    middle = o.matrix_world.translation.copy()
    y, x = np.mgrid[0:n, 0:n]

    def blurred(v):
        for axis in (0, 1, 0, 1):
            e = np.pad(v, [(2, 2) if q == axis else (0, 0) for q in (0, 1)], mode="edge")
            v = sum(c * np.take(e, np.arange(n) + i, axis) for i, c in enumerate((0.0625, 0.25, 0.375, 0.25, 0.0625)))
        return v

    thin, frames = 0.002 * cell * n * 0.5, []
    for f in a:
        wet = f[..., 0] > np.maximum(thin, 0.7 * cell * np.minimum(steep, 2.0))
        stage = np.where(wet, f[..., 1] + f[..., 0], 0.0)
        # The surface goes on under the bank, so that the ground cuts it off where it should.
        known = wet.copy()
        for _ in range(3):
            total, number = np.zeros_like(stage), np.zeros(stage.shape)
            edge_known, edge_stage = np.pad(known, 1), np.pad(stage, 1)
            for y_, x_ in ((0, 1), (2, 1), (1, 0), (1, 2)):
                near = edge_known[y_:y_ + n, x_:x_ + n]
                total += np.where(near, edge_stage[y_:y_ + n, x_:x_ + n], 0)
                number += near
            new = ~known & (number > 0)
            stage = np.where(new, total / np.maximum(number, 1), stage)
            known |= new
        # A softened depth sets where the water ends, so that its edge runs between the cells and not along them. By the
        # edge the level is softened too: a film that has run up the bank is no level.
        soft = blurred(f[..., 0] * free) / np.maximum(blurred(free), 0.05)
        share = blurred(known.astype(np.float64))
        level = blurred(np.where(known, stage, 0.0)) / np.maximum(share, 1e-6)
        inside = np.clip((blurred(wet.astype(np.float64)) - 0.75) * 4.0, 0.0, 1.0)
        stage = np.where(known, stage * inside + level * (1.0 - inside), stage)
        # Its last bit dives. Water and ground that nearly touch weave through each other, one tooth for each cell.
        z = np.where(known, np.minimum(stage, f[..., 1] + 4.0 * (soft - thin)), bed)
        frames.append(np.stack([lo[0] + (x + 0.5) * cell - middle.x, lo[1] + (y + 0.5) * cell - middle.y, z - middle.z], -1).reshape(-1, 3))
    folder = folder_for(o)
    path = os.path.join(folder, "river.pc2")
    pc2(path, np.stack(frames), scene.frame_start)
    m = bpy.data.meshes.new(f"{o.name} river")
    i = np.arange(n * n).reshape(n, n)
    m.from_pydata(frames[0].tolist(), [], np.stack([i[:-1, :-1], i[:-1, 1:], i[1:, 1:], i[1:, :-1]], -1).reshape(-1, 4).tolist())
    uv = m.uv_layers.new(name="Foam")
    corner = np.empty(len(m.loops), np.int32)
    m.loops.foreach_get("vertex_index", corner)
    uv.data.foreach_set("uv", np.stack([(corner % n + 0.5) / n, (corner // n + 0.5) / n], -1).astype(np.float32).ravel())
    m.shade_smooth()
    r = new_object(scene, o, "river", m, k)
    r.location = middle
    cached(r, path, scene.frame_start)
    foam = os.path.join(folder, "foam")
    shutil.rmtree(foam, ignore_errors=True)
    os.makedirs(foam)
    for j, f in enumerate(a):
        with open(os.path.join(foam, f"foam_{scene.frame_start + j:04d}.png"), "wb") as w:
            w.write(ai.png(n, n, np.repeat((np.clip(f[::-1, :, 2], 0, 1) * 255).astype(np.uint8)[..., None], 3, 2).tobytes()))
    w = plain_material(f"{o.name} river", (0.55, 0.78, 0.82), 0.06)
    k["materials"] = [w.name]
    t = w.node_tree
    b = next(q for q in t.nodes if q.type == "BSDF_PRINCIPLED")
    b.inputs["Transmission Weight"].default_value, b.inputs["IOR"].default_value = 0.7, 1.33
    white, end, both, shot = t.nodes.new("ShaderNodeBsdfDiffuse"), next(q for q in t.nodes if q.type == "OUTPUT_MATERIAL"), t.nodes.new("ShaderNodeMixShader"), t.nodes.new("ShaderNodeTexImage")
    white.inputs["Color"].default_value = (0.9, 0.95, 1.0, 1.0)
    shot.image = bpy.data.images.load(os.path.join(foam, f"foam_{scene.frame_start:04d}.png"))
    shot.image.filepath, shot.image.source, shot.image.colorspace_settings.name = in_file(os.path.join(foam, f"foam_{scene.frame_start:04d}.png")), "SEQUENCE", "Non-Color"
    shot.image_user.frame_duration, shot.image_user.frame_start, shot.image_user.frame_offset, shot.image_user.use_auto_refresh = count, scene.frame_start, scene.frame_start - 1, True
    for q, at in ((shot, (-350, 250)), (white, (0, -250)), (both, (320, 100)), (end, (550, 100))):
        q.location = at
    for a_, b_ in ((shot.outputs["Color"], both.inputs[0]), (b.outputs[0], both.inputs[1]), (white.outputs[0], both.inputs[2]), (both.outputs[0], end.inputs["Surface"])):
        t.links.new(a_, b_)
    r.data.materials.append(w)
    k["files"] += [in_file(path), in_file(foam)]


def take_pieces(scene, o, k, data):
    u, f = np.frombuffer(data, "<u4"), np.frombuffer(data, "<f4")
    i, made = 1, []
    inside = plain_material("Broken inside", (0.55, 0.52, 0.48), 0.9)
    group = bpy.data.collections.new(f"{o.name} pieces")
    (o.users_collection[0] if o.users_collection else scene.collection).children.link(group)
    k["collection"] = group.name
    for j in range(int(u[0])):
        middle, nv, nt = f[i:i + 3], int(u[i + 3]), int(u[i + 4])
        i += 5
        v = f[i:i + nv * 3].reshape(-1, 3)
        i += nv * 3
        t = u[i:i + nt * 3].reshape(-1, 3).astype(int)
        i += nt * 3
        new = u[i:i + nt]
        i += nt
        m = bpy.data.meshes.new(f"{o.name} piece")
        m.from_pydata(v.tolist(), [], t.tolist())
        m.materials.append(own_material(o))
        m.materials.append(inside)
        m.polygons.foreach_set("material_index", new.astype(np.int32))
        m.update()
        # Corners that came apart for the solver are one again, so that Blender sees a closed body.
        import bmesh
        b = bmesh.new()
        b.from_mesh(m)
        bmesh.ops.remove_doubles(b, verts=b.verts, dist=1e-6)
        b.to_mesh(m)
        b.free()
        x = bpy.data.objects.new(f"{o.name} piece {j + 1}", m)
        x.location, x[MADE] = middle.tolist(), o.name
        group.objects.link(x)
        k["objects"].append(x.name)
        made.append(x)
    pairs = [(int(u[p]), int(u[p + 1]), float(f[p + 2]), Vector(f[p + 3:p + 6].tolist())) for p in range(i + 1, i + 1 + int(u[i]) * 6, 6)]
    hide(o, k)
    bodies(scene, o, k, made)
    if k["numbers"]["strength"] > 0:
        glue(scene, o, k, group, made, pairs)


def bodies(scene, o, k, made, friction=0.6, bounce=0.05, shape="CONVEX_HULL", mass=0.0):
    """Things that fall, on whatever is solid here."""
    window = bpy.context.window_manager.windows[0]
    layer = bpy.context.view_layer
    with bpy.context.temp_override(window=window):
        layer.update()
        was = [x for x in layer.objects if x.select_get()], layer.objects.active
        k["world"] = scene.rigidbody_world is None
        for x in layer.objects:
            x.select_set(False)
        for x in made:
            x.select_set(True)
        layer.objects.active = made[0]
        bpy.ops.rigidbody.objects_add(type="ACTIVE")
        for x in made:
            r = x.rigid_body
            r.collision_shape, r.mass, r.friction, r.restitution = shape, mass or max(volume(x.data) * 2400.0, 0.001), friction, bounce
            r.use_margin, r.collision_margin = True, 0.0
            # It holds still until it is touched or falls.
            x.select_set(False)
        ground = [x for x in others(o) if not x.rigid_body]
        for x in ground:
            x.select_set(True)
            layer.objects.active = x
        if ground:
            bpy.ops.rigidbody.objects_add(type="PASSIVE")
            for x in ground:
                x.rigid_body.collision_shape, x.rigid_body.use_margin, x.rigid_body.collision_margin = "MESH", True, 0.0
                # Blender multiplies the two that meet, so the ground leaves it to what falls.
                x.rigid_body.friction = x.rigid_body.restitution = 1.0
                x.rigid_body.kinematic = bool(x.animation_data or x.parent or x.constraints)
                x.select_set(False)
            k["ground"] = [x.name for x in ground]
        w = scene.rigidbody_world
        w.substeps_per_frame, w.solver_iterations = max(w.substeps_per_frame, 16), max(w.solver_iterations, 30)
        w.point_cache.frame_start, w.point_cache.frame_end = scene.frame_start, scene.frame_end
        for x in was[0]:
            if not x.hide_viewport:
                x.select_set(True)
        layer.objects.active = o if was[1] == o else was[1]


def volume(m):
    m.calc_loop_triangles()
    return abs(sum(m.vertices[a].co.dot(m.vertices[b].co.cross(m.vertices[c].co)) for a, b, c in (t.vertices for t in m.loop_triangles))) / 6.0


def glue(scene, o, k, group, made, pairs):
    """Every two pieces that touch hold on to each other, until a knock is stronger than their shared face."""
    window, layer = bpy.context.window_manager.windows[0], bpy.context.view_layer
    held = []
    for a, b, area, middle in pairs:
        e = bpy.data.objects.new(f"{o.name} hold", None)
        e.empty_display_size, e.location, e[MADE], e.hide_render = 0.02, middle, o.name, True
        group.objects.link(e)
        held.append((e, a, b, area))
        k["objects"].append(e.name)
    with bpy.context.temp_override(window=window):
        layer.update()
        was = layer.objects.active
        for e, a, b, area in held:
            layer.objects.active = e
            bpy.ops.rigidbody.constraint_add(type="FIXED")
            c = e.rigid_body_constraint
            c.object1, c.object2, c.disable_collisions = made[a], made[b], True
            c.use_breaking, c.breaking_threshold = True, k["numbers"]["strength"] * area
            e.hide_viewport = False
            e.select_set(False)
        layer.objects.active = was


def take_arc(scene, o, k, data):
    u, f = np.frombuffer(data, "<u4"), np.frombuffer(data, "<f4")
    nv, nt = int(u[0]), int(u[1])
    v, t, more = f[2:2 + nv * 3].reshape(-1, 3), u[2 + nv * 3:2 + nv * 3 + nt * 3].reshape(-1, 3), f[2 + nv * 3 + nt * 3:].reshape(-1, 2)
    middle = o.matrix_world.translation.copy()
    v = v - np.array(middle, np.float32)
    m = bpy.data.meshes.new(f"{o.name} lightning")
    m.from_pydata(v.tolist(), [], t.astype(int).tolist())
    for i, name in enumerate(("bright", "late")):
        m.attributes.new(name, "FLOAT", "POINT").data.foreach_set("value", more[:, i].astype(np.float32))
    m.shade_smooth()
    x = new_object(scene, o, "lightning", m, k)
    x.location = middle
    glow = plain_material(f"{o.name} lightning", (0.62, 0.76, 1.0), 0.5, 60.0)
    k["materials"] = [glow.name]
    x.data.materials.append(glow)
    g = x.modifiers.new("Strike", "NODES")
    g.node_group = tree("BloodBlender strike", strike)
    # It reaches across in a tenth of a second, flashes, and dies away over the next third.
    rate, now = scene.render.fps / scene.render.fps_base, scene.frame_current
    path = input_path(g, "Reach")
    for s, value in ((0.0, 0.0), (0.1, 1.0)):
        feed(g, reach=value)
        x.keyframe_insert(path, frame=now + s * rate)
    shine = next(n for n in glow.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Emission Strength"]
    for s, value in ((0.0, 8.0), (0.09, 8.0), (0.1, 80.0), (0.16, 25.0), (0.2, 60.0), (0.28, 12.0), (0.45, 0.0)):
        shine.default_value = value
        shine.keyframe_insert("default_value", frame=now + s * rate)
    for f_, off in ((now - 1, True), (now, False), (now + 0.45 * rate, True)):
        for p in ("hide_viewport", "hide_render"):
            setattr(x, p, off)
            x.keyframe_insert(p, frame=f_)


def frost(t):
    """The shader as it was, with ice over it. `Freeze` grows it."""
    socket(t, "Shader", "NodeSocketShader", out=True)
    socket(t, "Shader", "NodeSocketShader")
    socket(t, "Freeze", "NodeSocketFloat", 1.0, 0.0, 1.0)
    socket(t, "When and how thick", "NodeSocketColor")
    a = t.nodes.new("NodeGroupInput")
    a.location = (-700, 0)
    parts = t.nodes.new("ShaderNodeSeparateColor")
    parts.location = (-480, -150)
    t.links.new(a.outputs["When and how thick"], parts.inputs[0])
    soft = t.nodes.new("ShaderNodeMapRange")
    soft.location = (-250, 0)
    soft.interpolation_type = "SMOOTHSTEP"
    since = t.nodes.new("ShaderNodeMath")
    since.location = (-450, 100)
    since.operation = "SUBTRACT"
    t.links.new(a.outputs["Freeze"], since.inputs[0])
    t.links.new(parts.outputs[0], since.inputs[1])
    t.links.new(since.outputs[0], soft.inputs["Value"])
    soft.inputs["From Max"].default_value = 0.06
    there = t.nodes.new("ShaderNodeMath")
    there.location = (-50, 0)
    there.operation = "MULTIPLY"
    t.links.new(soft.outputs["Result"], there.inputs[0])
    t.links.new(parts.outputs[1], there.inputs[1])
    bump = t.nodes.new("ShaderNodeBump")
    bump.location = (-50, -250)
    bump.inputs["Strength"].default_value, bump.inputs["Distance"].default_value = 0.6, 0.002
    t.links.new(parts.outputs[2], bump.inputs["Height"])
    ice = t.nodes.new("ShaderNodeBsdfPrincipled")
    ice.location = (150, -200)
    ice.inputs["Base Color"].default_value, ice.inputs["Roughness"].default_value = (0.86, 0.93, 1.0, 1.0), 0.58
    t.links.new(bump.outputs[0], ice.inputs["Normal"])
    mix = t.nodes.new("ShaderNodeMixShader")
    mix.location = (450, 0)
    t.links.new(there.outputs[0], mix.inputs[0])
    t.links.new(a.outputs["Shader"], mix.inputs[1])
    t.links.new(ice.outputs[0], mix.inputs[2])
    end = t.nodes.new("NodeGroupOutput")
    end.location = (650, 0)
    t.links.new(mix.outputs[0], end.inputs[0])


def take_frost(scene, o, k, data):
    w, h = (int(x) for x in np.frombuffer(data, "<u4", 2))
    a = np.frombuffer(data, "<f4", offset=8).reshape(h, w, 3)
    picture = bpy.data.images.new(f"{o.name} frost", w, h, float_buffer=False, is_data=True)
    px = np.ones((h, w, 4), np.float32)
    px[..., :3] = a[::-1]
    picture.pixels.foreach_set(np.clip(px, 0, 1).ravel())
    picture.pack()
    m = own_material(o)
    if m is None:
        m = bpy.data.materials.new(o.name)
        if m.node_tree is None:
            m.use_nodes = True
        o.data.materials.append(m)
        k["materials"] = [m.name]
    elif m.users > 1:
        # Only this object freezes.
        k["was"] = m.name
        m = m.copy()
        next(s for s in o.material_slots if s.material).material = m
        k["materials"] = [m.name]
    t = m.node_tree
    end = next(n for n in t.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output)
    if not end.inputs["Surface"].is_linked:
        raise NoSim(f"The material of {o.name} has no surface.")
    source = end.inputs["Surface"].links[0].from_socket
    ice, shot = t.nodes.new("ShaderNodeGroup"), t.nodes.new("ShaderNodeTexImage")
    ice.node_tree, ice.name, ice.label = tree("BloodBlender frost", frost, "ShaderNodeTree"), "BloodBlender frost", "Frost"
    ice.location, shot.location = (end.location.x - 200, end.location.y), (end.location.x - 500, end.location.y - 250)
    shot.image, shot.name = picture, "BloodBlender frost picture"
    if not o.data.uv_layers:
        at = t.nodes.new("ShaderNodeTexCoord")
        at.name, at.location = "BloodBlender frost place", (shot.location.x - 200, shot.location.y)
        shot.projection, shot.projection_blend = "BOX", 0.2
        t.links.new(at.outputs["Generated"], shot.inputs["Vector"])
    t.links.new(source, ice.inputs["Shader"])
    t.links.new(shot.outputs["Color"], ice.inputs["When and how thick"])
    t.links.new(ice.outputs[0], end.inputs["Surface"])
    rate, now = scene.render.fps / scene.render.fps_base, scene.frame_current
    for f, v in ((now, 0.0), (now + k["numbers"]["seconds"] * rate, 1.0)):
        ice.inputs["Freeze"].default_value = v
        ice.inputs["Freeze"].keyframe_insert("default_value", frame=f)
    k["frost"] = m.name


TAKE = {"Jelly": take_jelly, "Snow": take_grains, "Mud": take_grains, "Sand": take_grains, "Dust": take_dust, "Shatter": take_pieces, "Lightning": take_arc, "Frost": take_frost, "Fire": take_gas, "Smoke": take_gas, "Explosion": take_gas, "River": take_river}


# ── Blender's own, set up ────────────────────────────────────────────────────

def finer(o, k, pieces):
    """Enough corners to bend, without touching the mesh itself."""
    e = o.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    size = max(o.dimensions)
    longest = max(((o.matrix_world @ e.vertices[a].co - o.matrix_world @ e.vertices[b].co).length for a, b in (x.vertices for x in e.edges)), default=0.0)
    steps = min(max(math.ceil(math.log2(max(longest * pieces / size, 1.0))), 0), 6)
    # Four times as many faces each time. Past some thousands Blender crawls.
    while steps and len(e.polygons) * 4 ** steps > 5000:
        steps -= 1
    if steps:
        m = o.modifiers.new("BloodBlender finer", "SUBSURF")
        m.subdivision_type, m.levels, m.render_levels = "SIMPLE", steps, steps
        k["modifiers"].append(m.name)
        bpy.context.view_layer.update()
    return o.evaluated_get(bpy.context.evaluated_depsgraph_get()).data


# Past this many faces Blender's cloth crawls: 40,000 took 4.7 s a frame.
LIGHT = 5000


def lighter(scene, o, k):
    """A simpler copy of a fine mesh to work the cloth out on, which the mesh itself then follows. `None` if it needs none."""
    import bmesh
    deps = bpy.context.evaluated_depsgraph_get()
    e = o.evaluated_get(deps)
    full = len(e.data.polygons)
    if full <= LIGHT:
        return None
    m = bpy.data.meshes.new_from_object(e, preserve_all_data_layers=True, depsgraph=deps)
    x = new_object(scene, o, "light copy", m, k)
    # In the same place, whatever carries the object about.
    x.parent = o
    for g in o.vertex_groups:
        x.vertex_groups.new(name=g.name)
    grid = sum(p.loop_total == 4 for p in m.polygons) > 0.9 * full
    d = x.modifiers.new("Decimate", "DECIMATE")
    lo, hi = (np.array([v.co[:] for v in m.vertices]).min(0), np.array([v.co[:] for v in m.vertices]).max(0))
    done = False
    if grid:
        # Squares stay squares, which bend like cloth does. Each round leaves half of them.
        d.decimate_type, d.iterations = "UNSUBDIV", max(1, math.ceil(math.log2(full / LIGHT)))
        bpy.context.view_layer.update()
        small = x.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        co = np.array([v.co[:] for v in small.vertices]) if len(small.vertices) else np.zeros((1, 3))
        done = LIGHT / 8 < len(small.polygons) <= LIGHT * 1.2 and np.abs(np.concatenate([co.min(0) - lo, co.max(0) - hi])).max() < 0.02 * (hi - lo).max()
    if not done:
        d.decimate_type, d.ratio = "COLLAPSE", min(1.0, 2.0 * LIGHT / max(sum(p.loop_total - 2 for p in m.polygons), 1))
        bpy.context.view_layer.update()
    small = bpy.data.meshes.new_from_object(x.evaluated_get(bpy.context.evaluated_depsgraph_get()), preserve_all_data_layers=True, depsgraph=bpy.context.evaluated_depsgraph_get())
    x.modifiers.remove(d)
    x.data = small
    bpy.data.meshes.remove(m)
    if not done:
        # Pairs of triangles made squares again: cloth of triangles alone is far stiffer.
        b = bmesh.new()
        b.from_mesh(small)
        bmesh.ops.join_triangles(b, faces=b.faces, angle_face_threshold=0.7, angle_shape_threshold=1.2)
        b.to_mesh(small)
        b.free()
    small.materials.clear()
    x.display_type, x.hide_render = "WIRE", True
    s = o.modifiers.new("BloodBlender follow", "SURFACE_DEFORM")
    k["modifiers"].append(s.name)
    s.target = x
    bpy.context.view_layer.update()
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0], object=o, active_object=o, selected_objects=[o]):
        bpy.ops.object.surfacedeform_bind(modifier=s.name)
    if not s.is_bound:
        raise NoSim(f"{o.name} is too fine for cloth at {full:,} faces, and could not be tied to a simpler copy. Take out faces that share an edge with more than one other, or make it coarser.")
    x.hide_set(True)
    # The copy lies in the mesh itself, so that must not be in its way, whoever made it solid.
    for c in [c for c in o.modifiers if c.type == "COLLISION" and c.name.startswith("BloodBlender solid")]:
        o.modifiers.remove(c)
    if o.collision and o.collision.use:
        o.collision.use, k["solid"] = False, True
    k["note"] = f"For visualization, the motion is worked out on a simpler approximation of this mesh ({len(small.polygons):,} of {full:,} faces). Your full mesh follows it."
    return x


def cloth(scene, o, k, n):
    # Folds are round. A mesh that was shaded flat is again, once it is no cloth.
    if any(not p.use_smooth for p in o.data.polygons):
        k["flat"] = [p.index for p in o.data.polygons if not p.use_smooth]
        o.data.shade_smooth()
    was = scene.frame_current
    scene.frame_set(scene.frame_start)
    try:
        light = lighter(scene, o, k)
    finally:
        scene.frame_set(was)
    whole = o
    if light:
        o = light
        e = o.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    else:
        e = finer(o, k, 40)
    area = sum(p.area for p in e.polygons) * abs(o.matrix_world.determinant()) ** (2 / 3)
    spacing2 = area / max(len(e.vertices), 1)
    if n["hang"] >= 0.5:
        co = [o.matrix_world @ v.co for v in o.data.vertices]
        top, high = max(c.z for c in co), max(max(c.z for c in co) - min(c.z for c in co), 1e-6)
        g = o.vertex_groups.new(name="BloodBlender held")
        g.add([i for i, c in enumerate(co) if c.z > top - high * 0.01], 1.0, "REPLACE")
        held = g.name
        if not light:
            k["group"] = g.name
    else:
        held = ""
    held = next((g for g in (held, "Pins", "Pin") if g and g in o.vertex_groups), "")
    m = o.modifiers.new("Cloth", "CLOTH")
    if not light:
        k["modifiers"].append(m.name)
    c, q = m.settings, m.collision_settings
    m.point_cache.frame_start, m.point_cache.frame_end = scene.frame_start, scene.frame_end
    # Measured beside Bloodshot's cotton, silk and denim: 2, 4 and 5 cm apart on a sheet of a metre.
    heavy = n["weight"] / 1000.0
    c.quality, c.mass, c.air_damping = 10, 0.05, min(0.093 / heavy, 10.0)
    c.tension_stiffness = c.compression_stiffness = 100.0
    c.shear_stiffness, c.bending_stiffness, c.bending_model = 1.0, n["bend"], "ANGULAR"
    c.tension_damping = c.compression_damping = c.shear_damping = 5.0
    c.bending_damping = 0.5
    c.vertex_group_mass = held
    # A fold tighter than the mesh comes out as saw teeth from corner to corner. This rounds them, after the cloth is worked out.
    r = o.modifiers.new("BloodBlender round", "SMOOTH")
    r.factor, r.iterations = 0.5, 3
    if not light:
        k["modifiers"].append(r.name)
        r = o.modifiers.new("BloodBlender fine", "SUBSURF")
        r.levels = r.render_levels = 1
        k["modifiers"].append(r.name)
    q.use_collision, q.distance_min, q.collision_quality, q.use_self_collision, q.self_distance_min = True, 0.002, 4, True, 0.002
    k["collide"] = []
    for x in others(whole):
        if not any(m.type == "COLLISION" for m in x.modifiers):
            x.modifiers.new("BloodBlender solid", "COLLISION")
            x.collision.thickness_outer, x.collision.cloth_friction, x.collision.damping = 0.001, 5.0, 0.0
            k["collide"].append(x.name)
    if n["wind"] > 0:
        w = new_object(scene, whole, "wind", None, k)
        w.empty_display_type, w.location, w.rotation_euler = "SINGLE_ARROW", (o.matrix_world.translation.x - max(o.dimensions) * 1.5, *o.matrix_world.translation[1:]), (0.0, math.pi / 2, 0.0)
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0], object=w, active_object=w, selected_objects=[w]):
            bpy.ops.object.forcefield_toggle()
        # Beside Bloodshot at 6 m/s: a corner of cotton every 2.5 cm gets 450 times the speed squared.
        w.field.type, w.field.strength, w.field.flow = "WIND", 450.0 * n["wind"] ** 2 * (0.081 / heavy) * (spacing2 / 0.000625), 0.0
        w.field.noise = 0.0


def falls(scene, o, k, n):
    co, _ = world_mesh(o, bpy.context.evaluated_depsgraph_get())
    r = np.linalg.norm(co - (co.min(0) + co.max(0)) / 2, axis=1)
    ball = len(co) > 20 and np.std(r) < 0.02 * r.max()
    if o.rigid_body:
        raise NoSim(f"{o.name} is a rigid body already. Its settings are in Blender's Physics tab.")
    bodies(scene, o, k, [o], friction=0.85 if k["kind"] == "Rubber" else 0.6, bounce=n["bounce"], shape="SPHERE" if ball else "CONVEX_HULL", mass=n["weight"])
    k["body"] = True


def room(scene, o, k, gas):
    """A box of air around it for Blender's fluid."""
    co, _ = world_mesh(o, bpy.context.evaluated_depsgraph_get())
    lo, hi = co.min(0), co.max(0)
    size = float((hi - lo).max())
    deps = bpy.context.evaluated_depsgraph_get()
    floor = floor_under(o, lo, hi, size)
    if gas:
        lo, hi = lo - (size, size, size * 0.3), hi + (size, size, size * 4)
    else:
        side = size * 1.2 + min(max(float(lo[2]) - floor, 0.0), 3 * size) * 0.8
        lo, hi = np.array((lo[0] - side, lo[1] - side, floor)), hi + (side, side, size * 0.3)
    m = bpy.data.meshes.new(f"{o.name} {k['kind'].lower()}")
    half = (hi - lo) / 2
    m.from_pydata([(a * half[0], b * half[1], c * half[2]) for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)], [], [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    x = new_object(scene, o, k["kind"].lower(), m, k)
    x.location = ((lo + hi) / 2).tolist()
    bpy.context.view_layer.update()
    f = x.modifiers.new("Fluid", "FLUID")
    f.fluid_type = "DOMAIN"
    d = f.domain_settings
    d.domain_type, d.resolution_max = "GAS" if gas else "LIQUID", int(min(max((hi - lo).max() / size * k["numbers"]["detail"], 24), 192))
    d.cache_directory = in_file(os.path.join(folder_for(o), k["kind"].lower()))
    d.cache_type, d.cache_frame_start, d.cache_frame_end = "REPLAY", scene.frame_start, scene.frame_end
    # What else stands in it is in its way.
    k["effect"] = []
    for y in others(o):
        c, _ = world_mesh(y, deps)
        if y == x or y.name in k["objects"] or np.ptp(c[:, 2]) < 1e-4 or (c.min(0) > hi).any() or (c.max(0) < lo).any() or c[:, 2].max() <= lo[2] + 1e-3 or any(m.type == "FLUID" for m in y.modifiers):
            continue
        e = y.modifiers.new("BloodBlender solid", "FLUID")
        e.fluid_type = "EFFECTOR"
        k["effect"].append(y.name)
    f = o.modifiers.new("Fluid", "FLUID")
    f.fluid_type = "FLOW"
    k["modifiers"].append(f.name)
    return x, d, f.flow_settings


def liquid(scene, o, k, n):
    x, d, f = room(scene, o, k, False)
    f.flow_type, f.flow_behavior = "LIQUID", "GEOMETRY"
    d.use_mesh, d.use_collision_border_top, d.use_fractions = True, False, False
    # Measured beside Bloodshot: water 3.4 cm and honey 2.8 cm apart in a tank of a metre.
    if n["thick"] > 0:
        d.simulation_method, d.use_viscosity, d.viscosity_value = "APIC", True, n["thick"] * 0.01
        d.timesteps_min, d.timesteps_max = 1, 8
    else:
        d.simulation_method, d.flip_ratio, d.timesteps_min, d.timesteps_max = "FLIP", 0.7, 1, 8
    d.particle_randomness, d.particle_radius = 0.1, 1.0
    honey = k["kind"] == "Honey"
    m = plain_material(k["kind"], (0.95, 0.55, 0.08) if honey else (0.9, 0.97, 1.0), 0.05)
    p = next(q for q in m.node_tree.nodes if q.type == "BSDF_PRINCIPLED")
    p.inputs["Transmission Weight"].default_value, p.inputs["IOR"].default_value = (0.45, 1.49) if honey else (1.0, 1.33)
    x.data.materials.append(m)
    for q in x.data.polygons:
        q.use_smooth = True
    hide_later(o, k)


def hide_later(o, k):
    """Blender's fluid still needs it in the scene, so it is only out of sight."""
    k["seen"] = [o.display_type, o.hide_render]
    o.display_type, o.hide_render = "WIRE", True


def gas_material(kind):
    fire = kind != "Smoke"
    m = ours(kind)
    if m is None:
        m = bpy.data.materials.new(kind)
        m[LOOK] = kind
        if m.node_tree is None:
            m.use_nodes = True
        t = m.node_tree
        t.nodes.clear()
        a, b = t.nodes.new("ShaderNodeVolumePrincipled"), t.nodes.new("ShaderNodeOutputMaterial")
        b.location.x = 300
        a.inputs["Color"].default_value, a.inputs["Density"].default_value = (0.2, 0.2, 0.2, 1.0) if fire else (0.6, 0.6, 0.6, 1.0), 6.0
        if fire:
            # The hotter it is the whiter it burns, and it lights what is round it.
            hot, ramp, much = t.nodes.new("ShaderNodeAttribute"), t.nodes.new("ShaderNodeValToRGB"), t.nodes.new("ShaderNodeMath")
            hot.attribute_name, much.operation = "flame", "MULTIPLY"
            hot.location, ramp.location, much.location = (-700, 0), (-450, 100), (-450, -200)
            e = ramp.color_ramp.elements
            e[0].position, e[0].color = 0.05, (0.5, 0.02, 0.0, 1.0)
            e[1].position, e[1].color = 0.9, (1.0, 0.75, 0.3, 1.0)
            e.new(0.4).color = (1.0, 0.22, 0.02, 1.0)
            much.inputs[1].default_value = 15.0
            if kind == "Explosion":
                # A fireball is thick: only a steep fall from its hottest parts to the rest shows its folds.
                e[0].position, e[1].position, e[2].position = 0.1, 0.45, 1.0
                e[0].color, e[1].color, e[2].color = (0.25, 0.008, 0.0, 1.0), (1.0, 0.14, 0.01, 1.0), (1.0, 0.55, 0.16, 1.0)
                much.inputs[1].default_value = 45.0
                steep = t.nodes.new("ShaderNodeMath")
                steep.operation, steep.location = "POWER", (-570, -200)
                steep.inputs[1].default_value = 2.5
                t.links.new(hot.outputs["Fac"], steep.inputs[0])
            t.links.new(hot.outputs["Fac"], ramp.inputs[0])
            t.links.new(steep.outputs[0] if kind == "Explosion" else hot.outputs["Fac"], much.inputs[0])
            t.links.new(ramp.outputs[0], a.inputs["Emission Color"])
            t.links.new(much.outputs[0], a.inputs["Emission Strength"])
        t.links.new(a.outputs[0], b.inputs["Volume"])
    return m


def ocean(scene, o, k, n):
    m = o.modifiers.new("Ocean", "OCEAN")
    k["modifiers"].append(m.name)
    # Measured beside Bloodshot: waves of 2.10 against 2.08 m at 10 m/s.
    m.geometry_mode, m.spectrum, m.spatial_size, m.size = "GENERATE", "PHILLIPS", int(n["across"]), 1.0
    m.viewport_resolution = m.resolution = 12
    m.wind_velocity, m.wave_scale, m.wave_scale_min, m.choppiness, m.depth, m.damping, m.wave_alignment = n["wind"], 1.31 * n["height"], 0.01, 1.0, 200.0, 0.5, 0.0
    if not any(s.material for s in o.material_slots):
        # Waves of plain grey look like dunes. A look of the person's own stays.
        w = plain_material("Open water", (0.012, 0.045, 0.07), 0.06)
        w.node_tree.nodes[next(q.name for q in w.node_tree.nodes if q.type == "BSDF_PRINCIPLED")].inputs["IOR"].default_value = 1.33
        k["dressed"] = len(o.data.materials) == 0
        if k["dressed"]:
            o.data.materials.append(w)
        else:
            o.material_slots[0].material = w
        k["materials"] = [w.name]
    rate = scene.render.fps / scene.render.fps_base
    for f in (scene.frame_start, scene.frame_end):
        m.time = (f - scene.frame_start) / rate
        m.keyframe_insert("time", frame=f)
    from . import ai
    for c in ai.curves_of(o):
        if c.data_path.endswith(".time"):
            c.extrapolation = "LINEAR"
            for p in c.keyframe_points:
                p.interpolation = "LINEAR"


def hair(scene, o, k, n):
    path = os.path.join(bpy.utils.system_resource("DATAFILES"), "assets", "nodes", "geometry_nodes_dynamics_assets.blend")
    if "Hair Dynamics" not in bpy.data.node_groups:
        if not os.path.exists(path):
            raise NoSim("Hair needs Blender 5.3 or later, which brings the nodes for it.")
        with bpy.data.libraries.load(path, link=False) as (a, b):
            b.node_groups = ["Hair Dynamics"]
    o.data.calc_loop_triangles()
    if not o.data.uv_layers:
        k["uv"] = o.data.uv_layers.new(name="BloodBlender hair").name
        # Each face has a corner of the picture to itself, so that a hair's root has one place only.
        side = math.ceil(math.sqrt(len(o.data.polygons)))
        for i, p in enumerate(o.data.polygons):
            for j, l in enumerate(p.loop_indices):
                a = 2 * math.pi * j / len(p.loop_indices)
                o.data.uv_layers[k["uv"]].data[l].uv = ((i % side + 0.5 + 0.4 * math.cos(a)) / side, (i // side + 0.5 + 0.4 * math.sin(a)) / side)
    uv = o.data.uv_layers.active
    tris = o.data.loop_triangles
    dice = np.random.default_rng(1)
    areas = np.array([t.area for t in tris])
    points, roots = 12, []
    size = abs(o.matrix_world.determinant()) ** (1 / 3)
    each = n["length"] / 100.0 / size / (points - 1)
    where = []
    for i in dice.choice(len(tris), int(n["count"]), p=areas / areas.sum()):
        a, b = dice.random(2)
        if a + b > 1:
            a, b = 1 - a, 1 - b
        w = (1 - a - b, a, b)
        t = tris[i]
        p = sum((o.data.vertices[v].co * x for v, x in zip(t.vertices, w)), Vector())
        roots.append(tuple(sum((uv.data[l].uv * x for l, x in zip(t.loops, w)), Vector((0, 0)))))
        where += [p + t.normal * each * j for j in range(points)]
    d = bpy.data.hair_curves.new(f"{o.name} hair")
    d.add_curves([points] * int(n["count"]))
    d.attributes["position"].data.foreach_set("vector", np.array(where, np.float32).ravel())
    # Blender takes a strand without this for one of a centimetre. They thin out to the tip.
    d.attributes.new("radius", "FLOAT", "POINT").data.foreach_set("value", np.tile(n["wide"] / 2000.0 / size * np.linspace(1.0, 0.35, points), int(n["count"])).astype(np.float32))
    k["rest"] = o.add_rest_position_attribute
    o.add_rest_position_attribute = True
    d.surface, d.surface_uv_map = o, uv.name
    d.attributes.new("surface_uv_coordinate", "FLOAT2", "CURVE").data.foreach_set("vector", np.array(roots, np.float32).ravel())
    x = new_object(scene, o, "hair", d, k)
    x.parent = o
    x.data.materials.append(plain_material("Hair", (0.12, 0.06, 0.03), 0.4))
    m = x.modifiers.new("Hair", "NODES")
    m.node_group = bpy.data.node_groups["Hair Dynamics"]
    # Measured beside Bloodshot: 0.8 cm apart on a strand of 40 cm.
    feed(m, mode="Physics (Experimental)", bendiness=n["stiff"], root_bendiness=0.1, linear=1.0, angular=1.0, substeps=80 if n["count"] <= 100 else 20, constraint_steps=40 if n["count"] <= 100 else 10, mass=0.0004)


NATIVE = {"Cotton": cloth, "Silk": cloth, "Denim": cloth, "Rubber": falls, "Stone": falls, "Water": liquid, "Honey": liquid, "Sea": ocean, "Hair": hair}


# ── Making, waiting and taking off ───────────────────────────────────────────

class Work:
    """One order at the program. Blender goes on while it works."""

    def __init__(self, scene, o, kind, n):
        self.scene, self.name, self.kind, self.numbers = scene.name, o.name, kind, n
        a = order(scene, o, kind, n)
        self.cell, self.other = a.get("cell", 0.0), a.pop("with", "")
        self.begin(a)

    def begin(self, a):
        self.folder = tempfile.mkdtemp(prefix="bloodblender-")
        self.since = time.monotonic()
        self.out = os.path.join(self.folder, "out.bin")
        ask = os.path.join(self.folder, "order.json")
        with open(ask, "w", encoding="utf-8") as f:
            json.dump(a, f)
        self.words = open(os.path.join(self.folder, "words.txt"), "w+", encoding="utf-8")
        try:
            self.process = subprocess.Popen([PROGRAM, "--solve", ask, self.out], stdout=self.words, stderr=self.words, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        except OSError as e:
            self.close()
            raise NoSim(f"The program could not be started: {e}") from None

    def close(self):
        if getattr(self, "process", None) and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        self.words.close()
        shutil.rmtree(self.folder, ignore_errors=True)

    def answer(self):
        self.words.seek(0)
        why = self.words.read().strip()
        if self.process.returncode or not os.path.exists(self.out):
            raise NoSim(why or f"{self.kind} did not come out right.")
        with open(self.out, "rb") as f:
            return f.read()

    def take(self):
        """Puts the result into the scene."""
        data = self.answer()
        scene, o = bpy.data.scenes.get(self.scene), bpy.data.objects.get(self.name)
        if scene is None or o is None:
            raise NoSim(f"{self.name} is gone.")
        put(scene, o, self.kind, self.numbers, lambda k: TAKE[self.kind](scene, o, k, data), self.cell, self.other)


work = None


def put(scene, o, kind, n, build, cell=0.0, other=""):
    """Takes off what was there and builds the new one, all of it or nothing."""
    take_off(scene, o)
    k = {"kind": kind, "numbers": n, "cell": cell, "with": other, "objects": [], "modifiers": [], "files": []}
    try:
        build(k)
    except Exception:
        o[KEPT] = json.dumps(k)
        take_off(scene, o)
        raise
    o[KEPT] = json.dumps(k)
    # What is hidden cannot be selected, so its result is instead.
    x = bpy.data.objects.get(k["objects"][0]) if k["objects"] else None
    layer = bpy.context.view_layer
    if x and o.hide_viewport and layer.objects.active in (o, None):
        layer.update()
        x.select_set(True)
        layer.objects.active = x


def origin(o):
    """What a result was made from, or the thing itself."""
    return bpy.data.objects.get(o[MADE], o) if o and MADE in o else o


def make(scene, o, kind, **given):
    """Sets one up. The answer is whether it is there already; if not, `step` puts it into the scene once it is worked out."""
    global work
    o = origin(o)
    if o is None or o.type != "MESH":
        raise NoSim("Select a mesh first.")
    if MADE in o:
        raise NoSim(f"{o.name} was made by a simulation, and what it was made from is gone.")
    n = numbers(kind, given)
    if work:
        work.close()
        work = None
    if kind in NATIVE:
        put(scene, o, kind, n, lambda k: NATIVE[kind](scene, o, k, n))
        return True
    was = suspend(o)
    try:
        work = Work(scene, o, kind, n)
    finally:
        was()
    return False


def suspend(o):
    """What an earlier one added is out of the way while the object itself is read. The answer puts it back."""
    k = kept(o)
    if not k:
        return lambda: None
    off = [m for m in o.modifiers if m.name in k["modifiers"] and m.show_viewport]
    for m in off:
        m.show_viewport = False
    hidden = o.hide_viewport
    o.hide_viewport = False
    bpy.context.view_layer.update()

    def back():
        for m in off:
            m.show_viewport = True
        o.hide_viewport = hidden
    return back


def step():
    """Looks whether the program is done. The answer is nothing, or the kind that was put into the scene."""
    global work
    if work is None or work.process.poll() is None:
        return None
    w, work = work, None
    try:
        w.take()
        return w.kind
    finally:
        w.close()


def doing():
    return f"Working out the {work.kind.lower()}" if work else ""


def stop():
    global work
    if work:
        work.close()
        work = None


def unkey(x, start):
    """Keyframes of something that goes, go with it."""
    a = x.animation_data
    if not a or not a.action:
        return
    left = 0
    for layer in a.action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for c in [c for c in bag.fcurves if bag.slot == a.action_slot and c.data_path.startswith(start)]:
                    bag.fcurves.remove(c)
                left += len(bag.fcurves)
    if not left:
        action = a.action
        x.animation_data_clear()
        if not action.users:
            bpy.data.actions.remove(action)


def take_off(scene, o):
    """Everything a simulation added goes, and the object is as before."""
    o = origin(o)
    k = kept(o)
    if not k:
        return False
    chosen = bpy.context.view_layer.objects.active
    chosen = chosen is not None and chosen.name in k["objects"]
    for name in k["objects"]:
        x = bpy.data.objects.get(name)
        if x and MADE in x:
            data = x.data
            bpy.data.objects.remove(x)
            if data and not data.users:
                {"Mesh": bpy.data.meshes, "Volume": bpy.data.volumes, "Curves": bpy.data.hair_curves}[type(data).__name__].remove(data)
    c = bpy.data.collections.get(k.get("collection", ""))
    if c and not c.objects:
        bpy.data.collections.remove(c)
    for name in k["modifiers"]:
        if name in o.modifiers:
            unkey(o, f'modifiers["{name}"]')
            o.modifiers.remove(o.modifiers[name])
    if k.get("body") and o.rigid_body:
        k["ground"] = [*k.get("ground", []), o.name]
    for name, kind in [(x, "COLLISION") for x in k.get("collide", ())] + [(x, "FLUID") for x in k.get("effect", ())]:
        x = bpy.data.objects.get(name)
        for m in [m for m in x.modifiers if m.type == kind and m.name.startswith("BloodBlender solid")] if x else ():
            x.modifiers.remove(m)
    if k.get("group") in {g.name for g in o.vertex_groups}:
        o.vertex_groups.remove(o.vertex_groups[k["group"]])
    if k.get("solid") and o.collision:
        o.collision.use = True
    if "seen" in k:
        o.display_type, o.hide_render = k["seen"]
    for i in k.get("flat", ()):
        if i < len(o.data.polygons):
            o.data.polygons[i].use_smooth = False
    if "rest" in k:
        o.add_rest_position_attribute = k["rest"]
    if k.get("uv") in {u.name for u in o.data.uv_layers}:
        o.data.uv_layers.remove(o.data.uv_layers[k["uv"]])
    if k.get("ground"):
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
            for name in k["ground"]:
                x = bpy.data.objects.get(name)
                if x and x.rigid_body:
                    with bpy.context.temp_override(object=x, active_object=x, selected_objects=[x]):
                        bpy.ops.rigidbody.object_remove()
    w = scene.rigidbody_world
    if k.get("world") and w and not any(x.rigid_body for x in scene.objects):
        groups = [c for c in (w.collection, w.constraints) if c]
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0], scene=scene):
            bpy.ops.rigidbody.world_remove()
        for c in groups:
            if not c.objects:
                bpy.data.collections.remove(c)
    m = bpy.data.materials.get(k.get("frost", ""))
    if m:
        t = m.node_tree
        ice = t.nodes.get("BloodBlender frost")
        if ice:
            unkey(t, 'nodes["BloodBlender frost"]')
            source = ice.inputs["Shader"].links[0].from_socket if ice.inputs["Shader"].is_linked else None
            ends = [l.to_socket for l in ice.outputs[0].links]
            for name in ("BloodBlender frost", "BloodBlender frost picture", "BloodBlender frost place"):
                if name in t.nodes:
                    picture = getattr(t.nodes[name], "image", None)
                    t.nodes.remove(t.nodes[name])
                    if picture and not picture.users:
                        bpy.data.images.remove(picture)
            for e in ends if source else ():
                t.links.new(source, e)
        if k.get("was", "") in bpy.data.materials:
            next(s for s in o.material_slots if s.material == m).material = bpy.data.materials[k["was"]]
    if "dressed" in k:
        at = next((i for i, s in enumerate(o.material_slots) if s.material and s.material.name in k["materials"]), None)
        if at is not None and k["dressed"]:
            o.data.materials.pop(index=at)
        elif at is not None:
            o.material_slots[at].material = None
    for name in k.get("materials", ()):
        x = bpy.data.materials.get(name)
        if x and not x.users:
            bpy.data.materials.remove(x)
    if "shown" in k:
        o.hide_viewport, o.hide_render = k["shown"]
    if chosen and not o.hide_viewport:
        bpy.context.view_layer.update()
        o.select_set(True)
        bpy.context.view_layer.objects.active = o
    # Files stay: an undo may want them back. The next one of the same name writes over them.
    del o[KEPT]
    return True
