"""Recipes: a scene that an AI wrote in Blood, as ordinary Blender things, and what a hand changes in it as Blood again.

The window sends the scene as JSON with its code. It gets a scene of its own here. Sent again, only what is different is
made anew, so that everything else stays what it was. What is changed in Blender goes back as calls of the kit, one a line,
and the window writes them at the end of the code."""
import hashlib
import json
import math
import os
import re
import struct
import time

import bpy
import numpy as np
from mathutils import Euler, Matrix, Vector

from . import ai, sims

NAME, DEF, WAS, CALLS = "bloodblender_recipe", "bloodblender_def", "bloodblender_was", "bloodblender_calls"
STEPS = 24  # As `COOLING` in flames.blood: each step that an ember cools down in is a material.
TAG = "bloodblender_called"  # What a recipe calls a thing. Blender may have had to name it otherwise, as names are shared by all scenes.
CALM = 0.6  # Seconds without a change before one is written down.
DEG = 180 / math.pi
v3 = lambda q: (q["x"], q["y"], q["z"])


# ── Names ────────────────────────────────────────────────────────────────────

def called(x):
    return x.get(TAG) or x.name


def find(s, name):
    """A recipe's thing by its name there, or one that a hand added."""
    o = s.objects.get(name)
    if o and (o.get(TAG) or o.name) == name:
        return o
    return next((o for o in s.objects if o.get(TAG) == name), None)


def own(pool, s, name):
    """A material or group of this recipe by its name there. What belongs to someone else is never taken for it."""
    return next((m for m in pool if m.get(TAG) == name and m.get(NAME) == s.get(NAME)), None)


def add(s, name, data):
    o = bpy.data.objects.new(name, data)
    o[TAG] = name
    s.collection.objects.link(o)
    return o


def mark(x, s, name):
    x[TAG], x[NAME] = name, s[NAME]
    return x


# ── Values ───────────────────────────────────────────────────────────────────

def owner_of(s, on):
    """What a part is on: a thing of the scene, `material:NAME`, `group:NAME`, `world` or `scene`."""
    if on == "scene":
        return s
    if on == "world":
        return s.world
    kind, _, name = on.partition(":")
    pool = {"material": bpy.data.materials, "group": bpy.data.node_groups}.get(kind)
    x = own(pool, s, name) if pool is not None and name else find(s, on)
    if x is None:
        raise ai.Wrong(f"There is no {on} here.")
    return x


def reach(x, path):
    """The thing at the end of a path of Blender's, and the setting's name. Names stand as they are: `modifiers.Wave.height`."""
    parts = path.split(".")
    while len(parts) > 1:
        head = parts.pop(0)
        y = getattr(x, head, None)
        if y is None:
            raise ai.Wrong(f"{getattr(x, 'name', x)} has no {head}.")
        if hasattr(y, "bl_rna") and not isinstance(y, bpy.types.bpy_prop_collection):
            x = y
            continue
        if head == "inputs":
            p = ai.port(y, ".".join(parts))
            if p is None:
                raise ai.Wrong(f"{x.name} has no input {'.'.join(parts)}. It has {list(ai.ports(y))}.")
            return p, "default_value"
        name = parts.pop(0)
        while name not in y and not name.isdigit() and len(parts) > 1:
            name += "." + parts.pop(0)
        if name.isdigit() and name not in y and int(name) < len(y):
            x = y[int(name)]
        elif name in y:
            x = y[name]
        else:
            raise ai.Wrong(f"There is no {head} {name} on {getattr(x, 'name', x)}.")
    return x, parts[0]


POOLS = {"Object": "objects", "Material": "materials", "NodeTree": "node_groups", "GeometryNodeTree": "node_groups", "ShaderNodeTree": "node_groups", "CompositorNodeTree": "node_groups", "Collection": "collections",
         "Curve": "curves", "Image": "images", "Texture": "textures", "Mesh": "meshes", "VectorFont": "fonts", "World": "worlds", "Action": "actions", "Text": "texts", "Camera": "cameras", "Light": "lights"}


def put(x, path, v):
    """Sets one setting. `v` is what JSON gave."""
    y, name = reach(x, path)
    if isinstance(y, bpy.types.NodesModifier) and name not in y.bl_rna.properties:
        s = bpy.context.scene
        ai.turn_dial(y, name, find(s, v) or own(bpy.data.materials, s, v) or bpy.data.collections.get(v) or v if isinstance(v, str) else v)
        return y, name
    p = y.bl_rna.properties.get(name)
    if p is None or name == "rna_type":
        raise ai.Wrong(f"{path} is not a setting of {getattr(x, 'name', x)}.")
    if p.type == "COLLECTION" or name in {"color_ramp", "mapping", "splines"}:
        fill(y, name, v)
        return y, name
    if p.type == "POINTER":
        if v is not None:
            pool = next((getattr(bpy.data, q) for k, q in POOLS.items() if p.fixed_type.identifier == k or p.fixed_type.identifier.startswith(k)), None)
            s = bpy.context.scene
            x = None if pool is None else find(s, v) if pool == bpy.data.objects else own(pool, s, v) or pool.get(v)
            if x is None:
                raise ai.Wrong(f"{path} takes the name of something that is there, and there is no {v}.")
            v = x
    elif getattr(p, "is_array", False) and isinstance(v, list):
        n = len(getattr(y, name))
        v = ([*v, 1.0] if len(v) == 3 and n == 4 else v)[:n]
    elif getattr(p, "is_enum_flag", False):
        v = set(v)
    elif p.type == "INT" and isinstance(v, float):
        v = int(v)
    try:
        setattr(y, name, v)
    except (TypeError, ValueError, AttributeError) as e:
        raise ai.Wrong(f"{path}: {e}") from None
    return y, name


def fill(y, name, v):
    """The few lists that decide how something looks: a colour ramp, curves, and the points of a curve object."""
    x = getattr(y, name)
    if name == "color_ramp":
        e = x.elements
        while len(e) > 1:
            e.remove(e[-1])
        for i, (at, color) in enumerate(v["elements"]):
            q = e[0] if i == 0 else e.new(at)
            q.position, q.color = at, color
        x.interpolation, x.color_mode = v.get("interpolation", "LINEAR"), v.get("color_mode", "RGB")
    elif name == "mapping":
        for c, points in zip(x.curves, v):
            while len(c.points) > 2:
                c.points.remove(c.points[1])
            for i, at in enumerate(points):
                q = c.points[i] if i < 2 else c.points.new(*at)
                q.location = at
        x.update()
    elif name == "splines":
        x.clear()
        for q in v:
            line = x.new(q["type"])
            if q["type"] == "BEZIER":
                line.bezier_points.add(len(q["points"]) - 1)
                for p, at in zip(line.bezier_points, q["points"]):
                    if len(at) == 9:
                        p.handle_left_type = p.handle_right_type = "FREE"
                        p.co, p.handle_left, p.handle_right = at[:3], at[3:6], at[6:]
                    else:
                        p.co, p.handle_left_type, p.handle_right_type = at, "AUTO", "AUTO"
            else:
                line.points.add(len(q["points"]) - 1)
                for p, at in zip(line.points, q["points"]):
                    p.co = at if len(at) == 4 else (*at, 1.0)
            line.use_cyclic_u = q.get("closed", False)
    else:
        raise ai.Wrong(f"{name} is a list that a recipe cannot fill.")


def listed(x, name):
    """One of those lists, as `fill` takes it."""
    y = getattr(x, name)
    if name == "color_ramp":
        return {"elements": [[ai.plain(e.position), ai.plain(e.color)] for e in y.elements], "interpolation": y.interpolation, "color_mode": y.color_mode}
    if name == "mapping":
        return [[ai.plain(p.location) for p in c.points] for c in y.curves]
    return [{"type": s.type, "closed": s.use_cyclic_u, "points": [[*ai.plain(p.co), *ai.plain(p.handle_left), *ai.plain(p.handle_right)] for p in s.bezier_points] if s.type == "BEZIER" else [ai.plain(p.co) for p in s.points]} for s in y]


def key(x, path, beats, how):
    y = None
    for b in beats:
        y, name = put(x, path, json.loads(b["to"]))
        y.keyframe_insert(name, frame=b["frame"])
    block = y.id_data
    full = (y.path_from_id(name) if y != block else name)
    for f in ai.curves_of(block):
        if f.data_path == full:
            for p in f.keyframe_points:
                p.interpolation = how


def settle(x, sets):
    for q in sets:
        if q["to"]:
            put(x, q["path"], json.loads(q["to"]))
        if q["keys"]:
            key(x, q["path"], q["keys"], q["ease"])


# ── Building ─────────────────────────────────────────────────────────────────

def mesh_of(t):
    import bmesh
    kind = t["shape"]
    name = f"{t['stuff'] or 'Plain'} {kind}" if kind != "mesh" else t["name"]
    d = bpy.data.meshes.new(name)
    if kind == "mesh":
        d.from_pydata([v3(c) for c in t["corners"]], [], t["faces"])
        if t["smooth"]:
            d.shade_smooth()
        d.update()
        return d
    b = bmesh.new()
    if kind == "ball":
        bmesh.ops.create_uvsphere(b, u_segments=32, v_segments=16, radius=1, calc_uvs=True)
    elif kind == "cube":
        bmesh.ops.create_cube(b, size=2, calc_uvs=True)
        if t["bevel"] > 0:
            bmesh.ops.bevel(b, geom=b.edges[:], offset=min(t["bevel"], 0.999), segments=4, profile=0.5, affect="EDGES")
    elif kind == "plane":
        bmesh.ops.create_grid(b, x_segments=1, y_segments=1, size=1, calc_uvs=True)
    elif kind == "ring":
        rings = []
        for i in range(48):
            a = i / 48 * math.tau
            rings.append([b.verts.new((math.cos(a) * (1 + 0.25 * math.cos(c)), math.sin(a) * (1 + 0.25 * math.cos(c)), 0.25 * math.sin(c))) for c in (j / 16 * math.tau for j in range(16))])
        for i in range(48):
            for j in range(16):
                b.faces.new((rings[i][j], rings[(i + 1) % 48][j], rings[(i + 1) % 48][(j + 1) % 16], rings[i][(j + 1) % 16]))
    else:
        bmesh.ops.create_cone(b, cap_ends=True, segments=48, radius1=1, radius2=0 if kind == "cone" else 1, depth=2, calc_uvs=True)
    for f in b.faces:
        f.smooth = kind in {"ball", "ring"} or kind in {"cone", "tube"} and len(f.verts) < 5 or kind == "cube" and t["bevel"] > 0
    b.to_mesh(d)
    b.free()
    return d


def clear_keys(x):
    if x.animation_data:
        a = x.animation_data.action
        x.animation_data_clear()
        if a and not a.users:
            bpy.data.actions.remove(a)


def rows_of(keys):
    return (("location", [(k["frame"], v3(k["at"])) for k in keys]), ("rotation_euler", [(k["frame"], tuple(a / DEG for a in v3(k["turn"]))) for k in keys]), ("scale", [(k["frame"], v3(k["size"])) for k in keys]))


def keyed(o, rows, ease):
    """Puts a thing on its keys. What does not change gets none."""
    moving = []
    for name, row in rows:
        setattr(o, name, row[0][1])
        if len(row) > 1:
            moving.append((name, row))
    for name, row in moving:
        for f, q in row:
            setattr(o, name, q)
            o.keyframe_insert(name, frame=f)
    if moving:
        for f in ai.curves_of(o):
            for p in f.keyframe_points:
                p.interpolation, p.handle_left_type, p.handle_right_type = ease, "AUTO_CLAMPED", "AUTO_CLAMPED"
            f.update()


def material(s, m):
    x = own(bpy.data.materials, s, m["name"]) or mark(bpy.data.materials.new(m["name"]), s, m["name"])
    if x.node_tree is None:
        x.use_nodes = True
    b = next((n for n in x.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if b is None:
        plain_tree(x.node_tree)
        b = next(n for n in x.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    c = (*v3(m["color"]), 1.0)
    for k, q in {"Base Color": c, "Metallic": m["metal"], "Roughness": m["rough"], "Transmission Weight": m["clear"], "Emission Color": c, "Emission Strength": m["glow"]}.items():
        b.inputs[k].default_value = q
    x.diffuse_color, x.metallic, x.roughness = c, m["metal"], m["rough"]
    return x


def plain_tree(t):
    t.nodes.clear()
    b, o = t.nodes.new("ShaderNodeBsdfPrincipled"), t.nodes.new("ShaderNodeOutputMaterial")
    o.location.x = 300
    t.links.new(b.outputs[0], o.inputs[0])


def ladder(s, w):
    """The materials that an ember cools down through, from ash to white hot, as in `ember` of flames.blood."""
    stops = ((0.05, (0.5, 0.02, 0.0)), (0.4, (1.0, 0.22, 0.02)), (0.9, (1.0, 0.75, 0.3)))
    out = []
    for i in range(STEPS):
        h = i / (STEPS - 1)
        c = [float(np.interp(h, [s[0] for s in stops], [s[1][k] for s in stops])) for k in range(3)]
        m = material(s, {"name": f"{w['name']} {i + 1}", "color": {"x": c[0], "y": c[1], "z": c[2]}, "metal": 0.0, "rough": 0.9, "clear": 0.0, "glow": w["glow"] * h ** 2.5})
        next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value = (0.03, 0.025, 0.022, 1.0)
        out.append(m)
    return out


def sparks(t):
    """Points with a shape on each. The first third of the points are the places. The second has each one's size and heat
    for its X and Y, and the last the way it is drawn out along."""
    for name, kind, low in (("Geometry", "NodeSocketGeometry", None), ("Shape", "NodeSocketObject", None), ("Size", "NodeSocketFloat", 1.0), ("Steps", "NodeSocketInt", STEPS)):
        sims.socket(t, name, kind, low)
    sims.socket(t, "Geometry", "NodeSocketGeometry", out=True)
    n, l = t.nodes.new, t.links.new
    def made(kind, x, y, **settings):
        q = n(kind)
        q.location = (x, y)
        for k, v in settings.items():
            setattr(q, k, v)
        return q
    a = made("NodeGroupInput", -1400, 0)
    size = made("GeometryNodeAttributeDomainSize", -1200, 200)
    l(a.outputs["Geometry"], size.inputs[0])
    third = made("FunctionNodeIntegerMath", -1000, 200, operation="DIVIDE")
    l(size.outputs["Point Count"], third.inputs[0])
    third.inputs[1].default_value = 3
    index, where = made("GeometryNodeInputIndex", -1000, 0), made("GeometryNodeInputPosition", -1000, -500)
    def other(k, y):
        by = made("FunctionNodeIntegerMath", -800, y, operation="MULTIPLY")
        l(third.outputs[0], by.inputs[0])
        by.inputs[1].default_value = k
        plus = made("FunctionNodeIntegerMath", -600, y, operation="ADD")
        l(index.outputs[0], plus.inputs[0])
        l(by.outputs[0], plus.inputs[1])
        at = made("GeometryNodeSampleIndex", -400, y, data_type="FLOAT_VECTOR")
        l(a.outputs["Geometry"], at.inputs["Geometry"])
        l(where.outputs[0], next(i for i in at.inputs if i.enabled and i.name == "Value"))
        l(plus.outputs[0], at.inputs["Index"])
        return next(o for o in at.outputs if o.enabled)
    much, way = other(1, -100), other(2, -400)
    apart = made("ShaderNodeSeparateXYZ", -200, -100)
    l(much, apart.inputs[0])
    wide = made("ShaderNodeMath", 0, -100, operation="MULTIPLY")
    l(apart.outputs[0], wide.inputs[0])
    l(a.outputs["Size"], wide.inputs[1])
    far = made("ShaderNodeVectorMath", -200, -400, operation="LENGTH")
    l(way, far.inputs[0])
    long = made("ShaderNodeMath", 0, -300, operation="MULTIPLY_ADD")
    l(far.outputs["Value"], long.inputs[0])
    long.inputs[1].default_value = 0.5
    l(wide.outputs[0], long.inputs[2])
    scale = made("ShaderNodeCombineXYZ", 200, -200)
    for i, q in enumerate((long, wide, wide)):
        l(q.outputs[0], scale.inputs[i])
    turn = made("FunctionNodeAlignRotationToVector", 0, -500, axis="X")
    l(way, turn.inputs["Vector"])
    first = made("FunctionNodeCompare", -600, 300, data_type="INT", operation="LESS_THAN")
    ints = [i for i in first.inputs if i.enabled]
    l(index.outputs[0], ints[0])
    l(third.outputs[0], ints[1])
    points = made("GeometryNodeMeshToPoints", -200, 300)
    l(a.outputs["Geometry"], points.inputs["Mesh"])
    l(first.outputs[0], points.inputs["Selection"])
    back = made("ShaderNodeVectorMath", 200, -450, operation="SCALE")
    l(way, back.inputs[0])
    back.inputs["Scale"].default_value = -0.5
    hot = made("GeometryNodeStoreNamedAttribute", 0, 300, data_type="FLOAT", domain="POINT")
    l(points.outputs[0], hot.inputs["Geometry"])
    hot.inputs["Name"].default_value = "heat"
    l(apart.outputs[1], next(i for i in hot.inputs if i.enabled and i.name == "Value"))
    moved = made("GeometryNodeSetPosition", 200, 300)
    l(hot.outputs[0], moved.inputs["Geometry"])
    l(back.outputs[0], moved.inputs["Offset"])
    shape = made("GeometryNodeObjectInfo", 200, 100)
    l(a.outputs["Shape"], shape.inputs["Object"])
    on = made("GeometryNodeInstanceOnPoints", 450, 300)
    l(moved.outputs[0], on.inputs["Points"])
    l(shape.outputs["Geometry"], on.inputs["Instance"])
    l(turn.outputs[0], on.inputs["Rotation"])
    l(scale.outputs[0], on.inputs["Scale"])
    real = made("GeometryNodeRealizeInstances", 650, 300)
    l(on.outputs[0], real.inputs[0])
    heat = made("GeometryNodeInputNamedAttribute", 450, 0, data_type="FLOAT")
    heat.inputs["Name"].default_value = "heat"
    less = made("FunctionNodeIntegerMath", 450, -150, operation="SUBTRACT")
    l(a.outputs["Steps"], less.inputs[0])
    less.inputs[1].default_value = 1
    step = made("ShaderNodeMath", 650, 0, operation="MULTIPLY_ADD")
    l(next(o for o in heat.outputs if o.enabled), step.inputs[0])
    l(less.outputs[0], step.inputs[1])
    step.inputs[2].default_value = 0.5
    down = made("ShaderNodeMath", 800, 0, operation="FLOOR")
    l(step.outputs[0], down.inputs[0])
    worn = made("GeometryNodeSetMaterialIndex", 1000, 300)
    l(real.outputs[0], worn.inputs["Geometry"])
    l(down.outputs[0], worn.inputs["Material Index"])
    end = made("NodeGroupOutput", 1200, 300)
    l(worn.outputs[0], end.inputs[0])


def small(shape):
    """A particle's shape, with few faces."""
    import bmesh
    d, b = bpy.data.meshes.new(f"Small {shape}"), bmesh.new()
    if shape == "ball":
        bmesh.ops.create_icosphere(b, subdivisions=1, radius=1)
    elif shape == "cube":
        bmesh.ops.create_cube(b, size=2)
    elif shape == "plane":
        bmesh.ops.create_grid(b, x_segments=1, y_segments=1, size=1)
    else:
        bmesh.ops.create_cone(b, cap_ends=True, segments=8, radius1=1, radius2=0 if shape == "cone" else 1, depth=2)
    for f in b.faces:
        f.smooth = shape == "ball"
    b.to_mesh(d)
    b.free()
    return d


def swarm(s, w, o):
    n, steps = w["count"], len(w["paths"]) // (w["count"] * 3)
    at = np.array(w["paths"], "<f4").reshape(steps, n, 3)
    hot = len(w["heats"]) > 0
    sizes = np.array(w["sizes"], "<f4").reshape(steps, n) if len(w["sizes"]) else np.ones((steps, n), "<f4")
    much = np.zeros((steps, n, 3), "<f4")
    much[..., 0], much[..., 1] = sizes, np.array(w["heats"], "<f4").reshape(steps, n) if hot else 0
    way = np.zeros((steps, n, 3), "<f4")
    way[1:] = (at[1:] - at[:-1]) * w["streak"]
    way[1:][(sizes[:-1] <= 0) | (sizes[1:] <= 0)] = 0
    frames = np.concatenate([at, much, way], 1)
    if o is None:
        o = add(s, w["name"], bpy.data.meshes.new(w["name"]))
    old, d = o.data, bpy.data.meshes.new(w["name"])
    d.from_pydata([tuple(p) for p in frames[0].tolist()], [], [])
    o.data = d
    if old.users == 0:
        bpy.data.meshes.remove(old)
    for m in list(o.modifiers):
        o.modifiers.remove(m)
    path = os.path.join(sims.new_folder(o, "particles"), "particles.pc2")
    sims.pc2(path, frames, s.frame_start)
    sims.cached(o, path, s.frame_start)
    shape = bpy.data.objects.new(f"{w['name']} shape", small(w["shape"]))
    for m in ladder(s, w) if hot else [own(bpy.data.materials, s, w["stuff"])]:
        shape.data.materials.append(m)
    m = o.modifiers.new("Particles", "NODES")
    m.node_group = sims.tree("BloodBlender sparks", sparks)
    sims.feed(m, shape=shape, size=w["size"], steps=STEPS if hot else 1)
    return o


def aimed(at, aim):
    return (Vector(aim) - Vector(at)).to_track_quat("-Z", "Y").to_euler()


def lamp(s, l, o):
    d = o.data if o and o.type == "LIGHT" and o.data.type == l["kind"] else bpy.data.lights.new(l["name"], l["kind"])
    if o is None:
        o = add(s, l["name"], d)
    o.data = d
    d.energy, d.color = l["power"], v3(l["color"])
    if l["kind"] == "AREA":
        d.shape, d.size = "SQUARE", l["wide"]
    elif l["kind"] == "SUN":
        d.angle = l["wide"] / DEG
    else:
        d.shadow_soft_size = l["wide"] / 2
    if l["kind"] == "SPOT":
        d.spot_size, d.spot_blend = l["cone"] / DEG, 0.15
    o.location, o.rotation_euler = v3(l["at"]), aimed(v3(l["at"]), v3(l["aim"]))
    return o


def camera(s, shots):
    o = find(s, "Camera")
    if o is None or o.type != "CAMERA":
        o = add(s, "Camera", bpy.data.cameras.new("Camera"))
    clear_keys(o)
    clear_keys(o.data)
    last = None
    for c in shots:
        e = aimed(v3(c["at"]), v3(c["aim"]))
        # The short way round.
        if last is not None:
            e = Euler(Vector(e) + Vector([round((a - b) / math.tau) * math.tau for a, b in zip(last, e)]))
        last = e
        o.location, o.rotation_euler, o.data.lens = v3(c["at"]), e, c["lens"]
        if len(shots) > 1:
            o.keyframe_insert("location", frame=c["frame"])
            o.keyframe_insert("rotation_euler", frame=c["frame"])
            o.data.keyframe_insert("lens", frame=c["frame"])
    s.camera = o
    return o


def tree(s, g):
    """One tree of nodes, in the place of what was there."""
    on = g["on"]
    if on.startswith("group:"):
        name = on[6:]
        t = own(bpy.data.node_groups, s, name) or mark(bpy.data.node_groups.new(name, "GeometryNodeTree"), s, name)
        t.interface.clear()
        for d in g["dials"] or [{"name": "Geometry", "kind": "NodeSocketGeometry", "to": "", "out": q} for q in (False, True)]:
            q = t.interface.new_socket(d["name"], in_out="OUTPUT" if d["out"] else "INPUT", socket_type=d["kind"])
            if d["to"] and hasattr(q, "default_value"):
                q.default_value = json.loads(d["to"])
    elif on == "compositor":
        t = s.compositing_node_group or bpy.data.node_groups.new(s.name, "CompositorNodeTree")
        s.compositing_node_group = t
    else:
        x = s.world if on == "world" else own(bpy.data.materials, s, on[9:]) or mark(bpy.data.materials.new(on[9:]), s, on[9:])
        if x.node_tree is None:
            x.use_nodes = True
        t = x.node_tree
    t.nodes.clear()
    for n in g["nodes"]:
        try:
            q = t.nodes.new(n["kind"])
        except RuntimeError:
            raise ai.Wrong(f"{on}: there is no node {n['kind']}.") from None
        q.name = n["name"]
        q.location = (n["x"], n["y"])
        # What a node is decides which inputs it has, so that comes first.
        settle(q, sorted(n["set"], key=lambda z: z["path"].startswith("inputs.")))
    for l in g["links"]:
        a, b = ai.port(t.nodes[l["from"]].outputs, l["out"]), ai.port(t.nodes[l["to"]].inputs, l["into"])
        if a is None or b is None:
            raise ai.Wrong(f"{on}: {l['from']} gives {list(ai.ports(t.nodes[l['from']].outputs))}, and {l['to']} takes {list(ai.ports(t.nodes[l['to']].inputs))}.")
        t.links.new(a, b)


def new_data(kind, name):
    pools = {"FONT": ("curves", "FONT"), "CURVE": ("curves", "CURVE"), "SURFACE": ("curves", "SURFACE"), "CURVES": ("hair_curves", None), "META": ("metaballs", None), "LATTICE": ("lattices", None), "ARMATURE": ("armatures", None), "CAMERA": ("cameras", None),
             "LIGHT_PROBE": ("lightprobes", "SPHERE"), "GREASEPENCIL": ("grease_pencils", None), "SPEAKER": ("speakers", None), "VOLUME": ("volumes", None), "MESH": ("meshes", None), "POINTCLOUD": ("pointclouds", None)}
    if kind == "EMPTY":
        return None
    if kind not in pools:
        raise ai.Wrong(f"{name}: there is no kind {kind}. There are EMPTY, {', '.join(pools)}.")
    pool, more = pools[kind]
    made = getattr(bpy.data, pool)
    d = made.new(name, more) if more else made.new(name)
    if kind == "CURVE":
        d.dimensions = "3D"
    return d


def part(s, p):
    if p["what"] == "object":
        o = find(s, p["name"])
        if o is None or o.type != p["kind"]:
            if o:
                bpy.data.objects.remove(o)
            o = add(s, p["name"], new_data(p["kind"], p["name"]))
        if p["on"]:
            o.parent, o.matrix_parent_inverse = owner_of(s, p["on"]), Matrix()
        settle(o, p["set"])
        return o
    x = owner_of(s, p["on"])
    if p["what"] in {"modifier", "constraint"}:
        pool = x.modifiers if p["what"] == "modifier" else x.constraints
        name = p["name"] or p["kind"].replace("_", " ").title()
        m = pool.get(name)
        if m is None or m.type != p["kind"]:
            if m:
                pool.remove(m)
            try:
                m = pool.new(name, p["kind"]) if p["what"] == "modifier" else pool.new(p["kind"])
            except (TypeError, RuntimeError):
                m = None
            if m is None:
                raise ai.Wrong(f"{p['kind']} is no {p['what']} for {x.name}.")
            m.name = name
        settle(m, sorted(p["set"], key=lambda q: q["path"] != "node_group"))
    elif p["what"] == "simulate":
        sims.make(s, x, p["kind"], **{q["path"]: float(json.loads(q["to"])) for q in p["set"]})
    else:
        settle(x, p["set"])
    return None


def curve(s, c):
    x = owner_of(s, c["on"])
    y, name = reach(x, c["path"])
    block = y.id_data
    full = y.path_from_id(name) if y != block else name
    now = getattr(y, name)
    many = hasattr(now, "__len__") and not isinstance(now, str)
    f = next((f for f in ai.curves_of(block) if f.data_path == full and f.array_index == c["index"]), None)
    if f is None:
        y.keyframe_insert(name, index=c["index"] if many else -1, frame=c["points"][0])
        f = next(f for f in ai.curves_of(block) if f.data_path == full and f.array_index == c["index"])
    while len(f.keyframe_points):
        f.keyframe_points.remove(f.keyframe_points[-1], fast=True)
    for i in range(0, len(c["points"]), 6):
        q = c["points"][i:i + 6]
        k = f.keyframe_points.insert(q[0], q[1], options={"FAST"})
        k.interpolation, k.handle_left_type, k.handle_right_type = c["how"], "FREE", "FREE"
        k.handle_left, k.handle_right = q[2:4], q[4:6]
    f.update()


def fire(s, f, i, folder):
    """The flames that the window's solver has worked out already, as what Simulate makes."""
    o = find(s, f["of"])
    with open(os.path.join(folder, f"fire {i}.bin"), "rb") as h:
        data = h.read()
    n = {k: float(f[k]) for k in sims.KINDS[f["kind"]][1] if k in f}
    cell = struct.unpack_from("<f", data, 28)[0]
    sims.put(s, o, f["kind"], sims.numbers(f["kind"], n), lambda k: sims.take_gas(s, o, k, data), cell)


def take(data):
    """Builds what the window sent. The answer is the scene."""
    a, b = struct.unpack_from("<II", data)
    head = json.loads(data[8:8 + a])
    return build(json.loads(data[8 + a + b:] or data[8 + a:8 + a + b]), head["code"], head["hand"], head["folder"])


def hdri(s, r):
    """The recipe's HDRI as a picture in the world, and what the camera sees in its place; or the plain colour alone."""
    t = s.world.node_tree
    nodes, links = t.nodes, t.links
    back = next((n for n in nodes if n.type == "BACKGROUND" and not n.get(TAG)), None) or nodes.new("ShaderNodeBackground")
    end = next((n for n in nodes if n.type == "OUTPUT_WORLD"), None) or nodes.new("ShaderNodeOutputWorld")
    back.inputs[0].default_value = (*v3(r["sky"]), 1.0)
    before = [n.image for n in nodes if n.get(TAG) and n.type == "TEX_ENVIRONMENT" and n.image]
    for n in [n for n in nodes if n.get(TAG)]:
        nodes.remove(n)
    links.new(back.outputs[0], end.inputs["Surface"])

    def made(kind, x, y):
        n = nodes.new(kind)
        n[TAG], n.location = "hdri", (back.location.x + x, back.location.y + y)
        return n

    if r["hdri"]:
        # Its name says what is in it: a picture that kept its name would count as the one that the window has.
        name = f"{r['name'][:40]} sky {hashlib.blake2b(json.dumps([r['sky'], r['hdri']]).encode(), digest_size=3).hexdigest()}"
        w, h = 512, 256
        up, round_ = ((np.arange(h) + 0.5) / h - 0.5) * np.pi, (0.5 - (np.arange(w) + 0.5) / w) * 2 * np.pi
        d = np.stack(np.broadcast_arrays(np.cos(up)[:, None] * np.cos(round_), np.cos(up)[:, None] * np.sin(round_), np.sin(up)[:, None]), -1)
        px = np.ones((h, w, 4), np.float32)
        px[..., :3] = v3(r["sky"])
        for g in r["hdri"]:
            to = np.array(v3(g["toward"]))
            to = to / np.linalg.norm(to)
            if g["high"] <= 0:
                a = 2 * np.degrees(np.arctan2(np.linalg.norm(d - to, axis=-1), np.linalg.norm(d + to, axis=-1))) / g["wide"]
                much = np.exp(-a * a)
            else:
                flat = math.hypot(to[0], to[1])
                side = np.array((1.0, 0.0, 0.0) if flat < 1e-4 else (-to[1] / flat, to[0] / flat, 0.0))
                x, y, z = d @ side, d @ np.cross(to, side), d @ to
                far = np.maximum(abs(np.degrees(np.arctan2(x, z))) / (g["wide"] / 2), abs(np.degrees(np.arctan2(y, np.hypot(x, z)))) / (g["high"] / 2))
                much = np.clip((1 - far) / max(g["soft"], 0.02), 0, 1)
                much = much * much * (3 - 2 * much)
            px[..., :3] += much[..., None] * np.array(v3(g["color"]))
        image = bpy.data.images.new(name, w, h, float_buffer=True)
        image.pixels.foreach_set(px.ravel())
        image.update()
        image.pack()
        env = made("ShaderNodeTexEnvironment", -320, 0)
        env.image = image
        links.new(env.outputs["Color"], back.inputs["Color"])
    for i in before:
        if not i.users:
            bpy.data.images.remove(i)
    if r["behind"]:
        path, seen, mix = made("ShaderNodeLightPath", 0, 360), made("ShaderNodeBackground", 0, -160), made("ShaderNodeMixShader", 220, 0)
        seen.inputs[0].default_value = (*v3(r["behind"][0]), 1.0)
        links.new(path.outputs["Is Camera Ray"], mix.inputs[0])
        links.new(back.outputs[0], mix.inputs[1])
        links.new(seen.outputs[0], mix.inputs[2])
        links.new(mix.outputs[0], end.inputs["Surface"])


def build(r, code, hand, folder):
    window = bpy.context.window_manager.windows[0]
    s = next((x for x in bpy.data.scenes if x.get(NAME) == r["name"]), None)
    fresh = s is None
    if fresh:
        s = bpy.data.scenes.new(r["name"])
        s[NAME], s[DEF] = r["name"], "{}"
        s.render.resolution_x, s.render.resolution_y = 1920, 1080
        s.world = bpy.data.worlds.new(r["name"])
        s.world.use_nodes = True
    had, have = json.loads(s[DEF]), {}
    window.scene = s
    s.render.fps, s.render.fps_base, s.frame_start, s.frame_end = r["fps"], 1.0, 1, r["frames"]
    def other(kind, x, name):
        """Whether it is not as it was the last time it was built."""
        k, text = f"{kind}:{name}", json.dumps(x, sort_keys=True)
        have[k] = text if len(text) < 400 else hashlib.blake2b(text.encode(), digest_size=16).hexdigest()
        return had.get(k) != have[k]

    # By hand something may have changed that is the same in the recipe: what the hand part does not hold goes back.
    touched = {k for k in json.loads(s.get(CALLS, "{}"))} - set(calls_of(hand))
    # What a hand had added goes too once its call is gone, which only happens if the person asked to drop what they did.
    # It is one step of undo, as the rest is.
    added = {c.split("\0")[-1] for c in touched if c.startswith(("part\0", "thing\0", "lamp\0"))}
    touched = {c.split("\0")[1] for c in touched if "\0" in c}
    graphs = {g["on"] for g in r["graphs"]}
    if other("world", [r["sky"], r["hdri"], r["behind"]], "") or "world" in touched or "dark" in touched:
        hdri(s, r)
    for m in r["stuff"]:
        x = own(bpy.data.materials, s, m["name"])
        if f"material:{m['name']}" not in graphs and (other("stuff", m, m["name"]) or m["name"] in touched or f"material:{m['name']}" in touched or x is None):
            if x and x.node_tree and f"material:{m['name']}" in touched:
                plain_tree(x.node_tree)
            material(s, m)
        elif x is None:
            material(s, m)
    names = {x["name"] for x in (*r["things"], *r["swarms"], *r["lamps"])} | {p["name"] for p in r["parts"] if p["what"] == "object"} | ({"Camera"} if r["camera"] else set())
    for o in list(s.objects):
        if o.get(TAG) and o[TAG] not in names or TAG not in o and sims.MADE not in o and o.name in added - names:
            sims.take_off(s, o)
            bpy.data.objects.remove(o, do_unlink=True)
    shared, things = {}, {t["name"]: t for t in r["things"]}
    rebuilt = set()
    for t in r["things"]:
        o = find(s, t["name"])
        if not other("thing", t, t["name"]) and o and t["name"] not in touched:
            continue
        rebuilt.add(t["name"])
        k = (t["shape"], t["stuff"], t["bevel"], t["smooth"]) if t["shape"] != "mesh" else t["name"]
        if k not in shared:
            shared[k] = mesh_of(t)
            if t["stuff"]:
                shared[k].materials.append(own(bpy.data.materials, s, t["stuff"]))
        if o is None or o.type != "MESH":
            o = add(s, t["name"], shared[k])
        else:
            old, o.data = o.data, shared[k]
            if old.users == 0:
                bpy.data.meshes.remove(old)
            for m in list(o.modifiers):
                o.modifiers.remove(m)
            clear_keys(o)
            o.constraints.clear()
        o.rotation_mode = "XYZ"
        keyed(o, rows_of(t["keys"]), t["ease"])
    for t in r["things"]:
        o, up = find(s, t["name"]), find(s, t["parent"]) if t["parent"] else None
        if o.parent != up or t["name"] in rebuilt:
            o.parent, o.matrix_parent_inverse = up, Matrix()
    for w in r["swarms"]:
        o = find(s, w["name"])
        if other("swarm", w, w["name"]) or o is None or w["name"] in touched:
            swarm(s, w, o)
    for l in r["lamps"]:
        o = find(s, l["name"])
        if other("lamp", l, l["name"]) or o is None or l["name"] in touched:
            if o:
                clear_keys(o)
            lamp(s, l, o)
    if r["camera"] and (other("camera", r["camera"], "") or find(s, "Camera") is None or "Camera" in touched or "shots" in touched):
        camera(s, r["camera"])
    for g in r["graphs"]:
        if other("graph", g, g["on"]) or g["on"] in touched:
            tree(s, g)
    for i, p in enumerate(r["parts"]):
        name = p["name"] or p["on"]
        if other("part", p, f"{i}") or p["on"] in rebuilt or p["name"] in rebuilt or name in touched or p["on"] in touched:
            part(s, p)
    for i, c in enumerate(r["curves"]):
        if other("curve", c, f"{c['on']} {c['path']} {c['index']}") or c["on"] in rebuilt or c["on"] in touched:
            curve(s, c)
    for i, f in enumerate(r["fires"]):
        o = find(s, f["of"])
        now = json.dumps([things[f["of"]], f, r["fps"], r["frames"]], sort_keys=True)
        if other("fire", now, f["name"]) or not sims.kept(o):
            fire(s, f, i, folder)
    text = bpy.data.texts.get(f"{r['name']}.blood") or bpy.data.texts.new(f"{r['name']}.blood")
    text.from_string(code)
    if fresh:
        for area in window.screen.areas:
            if area.type == "VIEW_3D" and r["camera"]:
                area.spaces.active.region_3d.view_perspective = "CAMERA"
        s.frame_set(1)
    bpy.context.view_layer.update()
    s[CALLS] = json.dumps(calls_of(hand))
    watch.start(s, calls_of(hand))
    # Last, so that a build that broke off is done again.
    s[DEF] = json.dumps(have)
    bpy.ops.ed.undo_push(message=f"Recipe {r['name']}")
    return s


# ── What a hand changed ──────────────────────────────────────────────────────

def f32(x):
    """A number as Blood writes it."""
    t = f"{float(x):.6f}".rstrip("0")
    t = t + "0" if t.endswith(".") else t
    return "0.0" if t == "-0.0" else t


def word(x):
    return '"' + str(x).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("$", "$$") + '"'


def vec(q):
    return f"kit.v({', '.join(f32(x) for x in q)})"


def text(v):
    """A JSON value inside a string of Blood."""
    return word(json.dumps(v, separators=(",", ":")))


def key_of(call):
    """What a call is about. Of two about one thing only the newer one counts."""
    m = re.match(r"s\.(\w+)\((.*)", call)
    if not m:
        return call
    name, rest = m.groups()
    first = re.findall(r'"((?:[^"\\]|\\.)*)"', rest)
    if name == "set":
        return f"set\0{first[0]}\0{first[1]}"
    if name == "curve":
        return f"curve\0{first[0]}\0{first[1]}\0{re.search(r'index: (\d+)', rest).group(1)}"
    if name == "part":
        return "part\0" + "\0".join(re.search(rf'{k}: "((?:[^"\\]|\\.)*)"', rest).group(1) if re.search(rf'{k}: "', rest) else "" for k in ("on", "name"))
    if name in {"shots", "time", "dark"}:
        return f"{name}\0{name}"
    return f"{name}\0{first[0] if first else ''}"


def calls_of(hand):
    return {key_of(line.strip()): line.strip() for line in hand.splitlines() if line.strip()}


NOT_SETTINGS = ai.HIDDEN | {"matrix_basis", "matrix_local", "matrix_world", "matrix_parent_inverse", "location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale", "delta_location", "dimensions", "data", "parent", "animation_data",
                            "active_material_index", "active_shape_key_index", "active_index", "preview", "asset_data", "tag", "use_fake_user", "use_extra_user", "is_library_indirect", "is_runtime_data", "session_uid", "is_evaluated", "original", "active_material",
                            "show_wire", "show_name", "show_axis", "is_holdout_", "pass_index", "node_tree", "use_nodes", "warnings", "node_warnings", "panels", "bake_directory", "bake_target", "show_group_selector", "show_manage_panel", "text_boxes",
                            "select_control_point", "select_left_handle", "select_right_handle", "display", "lineart", "cycles", "cycles_visibility", "location_absolute", "internal_links", "width_hidden", "is_valid", "enable_from_active", "name_full", "angle_x", "angle_y", "texspace_location", "texspace_size"}


def moving(block):
    """What a block's keyframes drive. Its value is another one on each frame, and no hand changed it: its curve tells."""
    return {f.data_path for f in ai.curves_of(block)} if getattr(block, "animation_data", None) else set()


def settings(x, driven=frozenset()):
    """Every setting of a thing that can be set, as JSON takes it, but for what its keyframes drive."""
    out = {}
    at = ""
    if driven and not isinstance(x, bpy.types.ID):
        at = x.path_from_id() + "."
    for p in x.bl_rna.properties:
        k = p.identifier
        # A lens has its length and its angle, which are one thing.
        if driven and (at + k in driven or k in {"angle", "lens"} and driven & {"lens", "angle"}) or k == "angle" and isinstance(x, bpy.types.Camera):
            continue
        if k.startswith("bl_") or k in NOT_SETTINGS or p.is_readonly and k not in {"color_ramp", "mapping", "splines"} or p.is_hidden and not isinstance(x, bpy.types.Node) or p.type == "COLLECTION" and k != "splines":
            continue
        if p.type == "POINTER" and k not in {"color_ramp", "mapping"}:
            v = getattr(x, k, None)
            if v is None or isinstance(v, bpy.types.ID):
                out[k] = called(v) if v else None
            continue
        try:
            out[k] = listed(x, k) if k in {"color_ramp", "mapping", "splines"} else ai.plain(sorted(getattr(x, k)) if getattr(p, "is_enum_flag", False) else getattr(x, k))
        except (AttributeError, TypeError, ValueError):
            pass
    if isinstance(x, bpy.types.NodesModifier) and x.node_group:
        for i in x.node_group.interface.items_tree:
            if i.item_type == "SOCKET" and i.in_out == "INPUT":
                try:
                    v = ai.dial(x, i.identifier)
                except (AttributeError, KeyError, ai.Wrong):
                    continue
                out[i.name] = called(v) if isinstance(v, bpy.types.ID) else ai.plain(v)
    return out


def tree_def(t):
    nodes_, driven = [], moving(t)
    for n in t.nodes:
        fixed = {} if n.bl_idname in {"NodeReroute"} else settings(n, driven)
        nodes_.append({"name": n.name, "kind": n.bl_idname, "at": [round(n.location.x), round(n.location.y)], "set": fixed, "inputs": {k: ai.plain(p.default_value) for k, p in ai.ports(n.inputs).items() if not p.is_linked and hasattr(p, "default_value") and not (driven and p.path_from_id("default_value") in driven)}})
    name = lambda ports_, p: next((k for k, q in ai.ports(ports_).items() if q == p), p.name)
    return {"nodes": nodes_, "links": sorted([l.from_node.name, name(l.from_node.outputs, l.from_socket), l.to_node.name, name(l.to_node.inputs, l.to_socket)] for l in t.links if l.is_valid),
            "dials": [[i.name, i.socket_type, ai.plain(getattr(i, "default_value", None)), i.in_out == "OUTPUT"] for i in t.interface.items_tree if i.item_type == "SOCKET"] if t.bl_idname == "GeometryNodeTree" else []}


def graph_call(on, d):
    def one(path, v):
        return f"kit.Set {{ path: {word(path)}, to: {text(v)} }}"
    fresh = bpy.data.node_groups.new("find", {"group": "GeometryNodeTree", "compositor": "CompositorNodeTree"}.get(on.split(":")[0], "ShaderNodeTree"))
    rows = []
    try:
        for n in d["nodes"]:
            # Only what is not as a new node has it.
            try:
                q = fresh.nodes.new(n["kind"])
                usual = settings(q)
                for k, v in n["set"].items():
                    if not ai.same(usual.get(k), v) and isinstance(v, (str, bool)):
                        try:
                            setattr(q, k, v)
                        except (TypeError, AttributeError):
                            pass
                inputs = {k: ai.plain(getattr(p, "default_value", None)) for k, p in ai.ports(q.inputs).items()}
            except RuntimeError:
                usual, inputs = {}, {}
            sets = [one(k, v) for k, v in n["set"].items() if not ai.same(usual.get(k), v)] + [one(f"inputs.{k}", v) for k, v in n["inputs"].items() if v is not None and not ai.same(inputs.get(k), v)]
            rows.append(f"kit.Node {{ name: {word(n['name'])}, kind: {word(n['kind'])}, x: {f32(n['at'][0])}, y: {f32(n['at'][1])}, set: [{', '.join(sets)}] }}")
    finally:
        bpy.data.node_groups.remove(fresh)
    links = [f"kit.Link {{ from: {word(a)}, out: {word(b)}, to: {word(c)}, into: {word(e)} }}" for a, b, c, e in d["links"]]
    dials = [f"kit.Dial {{ name: {word(a)}, kind: {word(b)}, to: {text(c) if c is not None else word('')}, out: {'true' if e else 'false'} }}" for a, b, c, e in d["dials"]]
    return f"s.graph(kit.Graph {{ on: {word(on)}, nodes: [{', '.join(rows)}], links: [{', '.join(links)}], dials: [{', '.join(dials)}] }})"


def curve_rows(block, skip=()):
    """Every curve of a block, by the path that the kit uses."""
    out = {}
    for f in ai.curves_of(block):
        if f.data_path in skip:
            continue
        n = len(f.keyframe_points)
        if not n:
            continue
        a = np.empty((3, n * 2), np.float32)
        for i, k in enumerate(("co", "handle_left", "handle_right")):
            f.keyframe_points.foreach_get(k, a[i])
        path = re.sub(r'\["((?:[^"\\]|\\.)*)"\]', r".\1", f.data_path)
        path = re.sub(r"\[(\d+)\]", r".\1", path)
        out[f"{path}\0{f.array_index}"] = [f.keyframe_points[0].interpolation, [round(float(x), 5) for x in np.stack([a[0].reshape(-1, 2), a[1].reshape(-1, 2), a[2].reshape(-1, 2)], 1).reshape(-1)]]
    return out


MOVES = ("location", "rotation_euler", "scale")


def offset(o, rows):
    """Blender keeps how a parent stood when a hand put something under it. The kit counts from the parent itself."""
    if o.parent is None or o.matrix_parent_inverse == Matrix():
        return rows
    out = []
    for r in rows:
        at, turn, size = (o.matrix_parent_inverse @ Matrix.LocRotScale(Vector(r[1:4]), Euler([a / DEG for a in r[4:7]]), Vector(r[7:10]))).decompose()
        out.append([r[0], *at, *(a * DEG for a in turn.to_euler("XYZ")), *size])
    return out


def keys_of(o):
    """A thing's keys as the kit has them, or none where its curves are more than that can say."""
    curves_ = [f for f in ai.curves_of(o) if f.data_path in MOVES]
    turn = o.rotation_euler if o.rotation_mode == "XYZ" else o.matrix_basis.to_euler("XYZ")
    still = [[1.0, *o.location, *(a * DEG for a in turn), *o.scale]]
    if not curves_:
        return offset(o, still), "BEZIER", True
    frames = sorted({round(p.co[0], 3) for f in curves_ for p in f.keyframe_points})
    how = {p.interpolation for f in curves_ for p in f.keyframe_points}
    # The kit has one key for all three at a time, with handles that Blender sets itself.
    plain = len(how) == 1 and how <= {"BEZIER", "LINEAR", "CONSTANT"} and all(p.handle_left_type == p.handle_right_type == "AUTO_CLAMPED" for f in curves_ for p in f.keyframe_points) and all(len(f.keyframe_points) == len(frames) for f in curves_)
    by = {(f.data_path, f.array_index): f for f in curves_}
    rows = []
    for t in frames:
        row = [t]
        for name in MOVES:
            for i in range(3):
                x = by[name, i].evaluate(t) if (name, i) in by else getattr(o, name)[i]
                row.append(x * DEG if name == "rotation_euler" else x)
        rows.append(row)
    return offset(o, rows), next(iter(how)) if len(how) == 1 else "BEZIER", plain


def key_list(rows):
    return "[" + ", ".join(f"kit.Key {{ frame: {f32(r[0])}, at: {vec(r[1:4])}, turn: {vec(r[4:7])}, size: {vec(r[7:10])} }}" for r in rows) + "]"


def mesh_seal(d):
    co = np.empty(len(d.vertices) * 3, np.float32)
    d.vertices.foreach_get("co", co)
    at = np.empty(len(d.loops), np.int32)
    d.loops.foreach_get("vertex_index", at)
    return hashlib.blake2b(co.round(5).tobytes() + at.tobytes(), digest_size=12).hexdigest()


def look_at(s):
    """Everything of a scene that a hand can change, each thing under what it is about."""
    out, groups = {}, set()
    out["time"] = [s.frame_end, s.render.fps]
    seen = {}
    for o in s.objects:
        if sims.MADE in o:
            continue
        d = o.data
        if d is not None and d not in seen:
            seen[d] = mesh_seal(d) if o.type == "MESH" else settings(d, moving(d))
        rows, ease, plain = keys_of(o)
        driven = moving(o)
        mine = {"type": o.type, "keys": [[round(x, 4) for x in r] for r in rows], "ease": ease, "plain": plain, "parent": called(o.parent) if o.parent else "", "wears": called(o.material_slots[0].material) if o.material_slots and o.material_slots[0].material else "",
                "data": seen.get(d), "set": settings(o, driven), "curves": curve_rows(o, () if not plain else MOVES), "mods": {m.name: [m.type, settings(m, driven)] for m in o.modifiers}, "ties": {m.name: [m.type, settings(m, driven)] for m in o.constraints}, "sim": (sims.kept(o) or {}).get("kind")}
        if d is not None and d.animation_data:
            mine["data_curves"] = curve_rows(d)
        out[f"o:{called(o)}"] = mine
        groups |= {m.node_group for m in o.modifiers if m.type == "NODES" and m.node_group and not m.node_group.name.startswith("BloodBlender")}
        for q in o.material_slots:
            if q.material and q.material.node_tree and sims.LOOK not in q.material:
                out[f"material:{called(q.material)}"] = tree_def(q.material.node_tree)
    for g in groups:
        out[f"group:{called(g)}"] = tree_def(g)
    if s.world and s.world.node_tree:
        out["world"] = tree_def(s.world.node_tree)
    return out


def stuff_of(name, d, was):
    """A material in the kit's own words, if no more than those was changed."""
    a, b = json.loads(json.dumps(d)), json.loads(json.dumps(was))
    p = next((n for n in a["nodes"] if n["kind"] == "ShaderNodeBsdfPrincipled"), None)
    q = next((n for n in b["nodes"] if n["kind"] == "ShaderNodeBsdfPrincipled"), None)
    if p is None or q is None:
        return None
    i, j = dict(p["inputs"]), q["inputs"]
    kit = ("Base Color", "Metallic", "Roughness", "Transmission Weight", "Emission Color", "Emission Strength")
    if any(k not in i for k in kit) or any(not ai.same(i[k], j.get(k)) for k in i if k not in kit) or i["Emission Strength"] > 0 and not ai.same(i["Emission Color"][:3], i["Base Color"][:3]):
        return None
    for x in (*a["nodes"], *b["nodes"]):
        x["at"] = 0
    p["inputs"] = q["inputs"] = {}
    if not (a["links"] == b["links"] and len(a["nodes"]) == len(b["nodes"]) and all(ai.same(x["set"].get(k), y["set"].get(k)) for x, y in zip(a["nodes"], b["nodes"]) for k in x["set"])):
        return None
    return f"s.material(kit.Stuff {{ name: {word(name)}, color: {vec(i['Base Color'][:3])}, metal: {f32(i['Metallic'])}, rough: {f32(i['Roughness'])}, clear: {f32(i['Transmission Weight'])}, glow: {f32(i['Emission Strength'])} }})"


def sets_of(on, path, now, was):
    return [f"s.set({word(on)}, {word(path + k)}, {text(v)})" for k, v in now.items() if k not in was or not deep_same(v, was[k])]


def deep_same(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(deep_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(deep_same(x, y) for x, y in zip(a, b))
    return ai.same(a, b)


def curve_calls(on, before, now, was):
    out = []
    for k, (how, points) in now.items():
        if k in was and deep_same([how, points], was[k]):
            continue
        path, i = k.split("\0")
        out.append(f"s.curve(kit.Curve {{ on: {word(on)}, path: {word(before + path)}, index: {i}, how: {word(how)}, points: [{', '.join(f32(x) for x in points)}] }})")
    return out


def as_thing(s, o, n):
    d = o.data
    if len(d.loops) > 200000:
        raise ai.Wrong(f"{o.name} is too fine to be written down as code. It stays in Blender only.")
    flat = len(d.polygons) and not d.polygons[0].use_smooth
    return (f"s.thing(kit.Thing {{ name: {word(called(o))}, shape: \"mesh\", stuff: {word(n['wears'])}, parent: {word(n['parent'])}, smooth: {'false' if flat else 'true'}, "
            f"corners: [{', '.join(vec(v.co) for v in d.vertices)}], faces: [{', '.join('[' + ', '.join(f'{i}u32' for i in p.vertices) + ']' for p in d.polygons)}], keys: {key_list(n['keys'])}, ease: {word(n['ease'])} }})")


def part_call(what, kind, on, name, now, usual):
    sets = ", ".join(f"kit.Set {{ path: {word(k)}, to: {text(v)} }}" for k, v in now.items() if k not in usual or not deep_same(v, usual[k]))
    return f"s.part(kit.Part {{ what: {word(what)}, kind: {word(kind)}, on: {word(on)}, name: {word(name)}, set: [{sets}] }})"


def usual_of(what, kind):
    """What a new one of a kind has for its settings."""
    d = bpy.data.meshes.new("find")
    o = bpy.data.objects.new("find", d)
    try:
        m = o.modifiers.new("find", kind) if what == "modifier" else o.constraints.new(kind)
        return settings(m) if m else {}
    except (TypeError, RuntimeError):
        return {}
    finally:
        bpy.data.objects.remove(o)
        bpy.data.meshes.remove(d)


def lamp_call(o):
    d = o.data
    wide = d.size if d.type == "AREA" else d.angle * DEG if d.type == "SUN" else d.shadow_soft_size * 2
    aim = o.location + o.rotation_euler.to_matrix() @ Vector((0, 0, -1)) * max(o.location.length, 1.0)
    return f"s.lamp(kit.Lamp {{ name: {word(called(o))}, kind: {word(d.type)}, at: {vec(o.location)}, aim: {vec(aim)}, power: {f32(d.energy)}, wide: {f32(wide)}, cone: {f32(d.spot_size * DEG if d.type == 'SPOT' else 45)}, color: {vec(d.color)} }})"


LAMP = {"type", "energy", "color", "shape", "size", "angle", "shadow_soft_size", "spot_size", "spot_blend"}


def shots_call(o):
    """The camera's keys as shots. What it looks at is set as far off as the shot's middle was."""
    rows, ease, _ = keys_of(o)
    lens = next((f for f in ai.curves_of(o.data) if f.data_path == "lens"), None)
    out = []
    for r in rows:
        m = Euler([a / DEG for a in r[4:7]]).to_matrix()
        at = Vector(r[1:4])
        aim = at + m @ Vector((0, 0, -1)) * max(at.length, 1.0)
        out.append(f"kit.Shot {{ frame: {f32(r[0])}, at: {vec(at)}, aim: {vec(aim)}, lens: {f32(lens.evaluate(r[0]) if lens else o.data.lens)} }}")
    return f"s.shots([{', '.join(out)}])"


def calls(s, now, was):
    """What was done by hand since the recipe was built, as calls of the kit."""
    out = []
    if now["time"] != was["time"]:
        out.append(f"s.time({now['time'][0]}u32, {now['time'][1]}u32)")
    for k in was:
        if k.startswith("o:") and k not in now:
            out.append(f"s.drop({word(k[2:])})")
    for k, n in now.items():
        if k.startswith("o:"):
            name, o, w = k[2:], find(s, k[2:]), was.get(k)
            if w is None:
                # New here.
                if n["type"] == "MESH":
                    out.append(as_thing(s, o, n))
                    w = n | {"mods": {}, "ties": {}, "curves": {}, "sim": None}
                elif n["type"] == "LIGHT":
                    out.append(lamp_call(o))
                    w = n | {"mods": {}, "ties": {}, "curves": {}}
                else:
                    sets = {"location": ai.plain(o.location), "rotation_euler": ai.plain(o.rotation_euler), "scale": ai.plain(o.scale)}
                    sets |= {f"data.{a}": b for a, b in (n["data"] or {}).items()} if isinstance(n["data"], dict) else {}
                    fresh = new_data(n["type"], "find") if n["type"] != "EMPTY" else None
                    usual = {f"data.{a}": b for a, b in settings(fresh).items()} if fresh else {}
                    if fresh:
                        bpy.data.batch_remove([fresh])
                    out.append(part_call("object", n["type"], n["parent"], name, sets, usual))
                    w = n | {"mods": {}, "ties": {}, "curves": {}}
            if n["type"] == "LIGHT":
                if (n["keys"], {a: n["data"].get(a) for a in LAMP}) != (w["keys"], {a: w["data"].get(a) for a in LAMP}) and len(n["keys"]) < 2:
                    out.append(lamp_call(o))
                elif n["keys"] != w["keys"]:
                    n["curves"] |= curve_rows(o)
                out += sets_of(name, "data.", {a: b for a, b in n["data"].items() if a not in LAMP}, w["data"])
            elif n["type"] == "CAMERA" and o == s.camera and called(o) == "Camera":
                if not deep_same([n["keys"], n["data"].get("lens"), n.get("data_curves")], [w["keys"], w["data"].get("lens"), w.get("data_curves")]):
                    out.append(shots_call(o))
                out += sets_of(name, "data.", {a: b for a, b in n["data"].items() if a != "lens"}, w["data"])
            else:
                if n["type"] == "MESH" and n["data"] != w["data"]:
                    out.append(as_thing(s, o, n))
                elif not deep_same([n["keys"], n["ease"]], [w["keys"], w["ease"]]):
                    if n["type"] == "MESH" and "Particles" not in n["mods"]:
                        out.append(f"s.keys({word(name)}, {key_list(n['keys'])}, {word(n['ease'])})")
                    else:
                        out += [f"s.set({word(name)}, {word(p)}, {text(ai.plain(getattr(o, p)))})" for p in MOVES]
                if n["parent"] != w["parent"] and n["type"] == "MESH" and n["data"] == w["data"]:
                    out.append(f"s.under({word(name)}, {word(n['parent'])})")
                if n["wears"] != w["wears"] and n["type"] == "MESH" and n["data"] == w["data"]:
                    out.append(f"s.wears({word(name)}, {word(n['wears'])})")
                if isinstance(n["data"], dict) and isinstance(w["data"], dict):
                    out += sets_of(name, "data.", n["data"], w["data"])
            out += sets_of(name, "", n["set"], w["set"])
            out += curve_calls(name, "", n["curves"], w["curves"])
            if n["type"] != "CAMERA":
                out += curve_calls(name, "data.", n.get("data_curves", {}), w.get("data_curves", {}))
            for what, field, head in (("modifier", "mods", "modifiers."), ("constraint", "ties", "constraints.")):
                for m, (kind, sets) in n[field].items():
                    if n["sim"] != w["sim"] and m.startswith("BloodBlender"):
                        continue
                    if m not in w[field]:
                        out.append(part_call(what, kind, name, m, sets, usual_of(what, kind)))
                    else:
                        out += sets_of(name, f"{head}{m}.", sets, w[field][m][1])
            if n["sim"] and n["sim"] != w["sim"]:
                k_ = sims.kept(o)
                out.append(part_call("simulate", k_["kind"], name, "", k_["numbers"], {}))
        elif k != "time" and not deep_same(n, was.get(k)):
            w = was.get(k)
            simple = stuff_of(k[9:], n, w) if w and k.startswith("material:") else None
            if k == "world" and w:
                a, b = ({x["name"]: x["inputs"] for x in d["nodes"]} for d in (n, w))
                if n["links"] == w["links"] and a.keys() == b.keys() and all(ai.same(a[x].get(y), b[x].get(y)) for x in a for y in a[x] if y != "Color"):
                    c = next((x["inputs"]["Color"] for x in n["nodes"] if x["kind"] == "ShaderNodeBackground" and "Color" in x["inputs"]), None)
                    simple = f"s.dark({vec(c[:3])})" if c else None
            out.append(simple or graph_call(k, n))
    return out


def written(calls_):
    return "".join(f"    {c}\n" for c in calls_.values())


def standing(s, words, fresh):
    """What the window is told of a recipe's scene: its code as the file keeps it, and what a hand changed."""
    text = bpy.data.texts.get(f"{s[NAME]}.blood")
    return json.dumps({"name": s[NAME], "code": text.as_string() if text else "", "hand": words, "fresh": fresh}).encode()


def first_word(s):
    """The same for a window that has just come."""
    return standing(s, written(json.loads(s.get(CALLS, "{}"))), True) if NAME in s else None


class Watch:
    """Waits until the hand rests, and sends what it changed."""

    def __init__(self):
        self.scene, self.was, self.base, self.sent, self.due, self.note = "", None, {}, "", 0.0, ""

    def start(self, s, base):
        # As the file would have it, or a tuple would never be the list it comes back as.
        self.scene, self.base, self.due = s.name, base, 0.0
        self.was = json.loads(json.dumps(look_at(s)))
        s[WAS] = json.dumps(self.was)
        self.sent = written(base)

    def touched(self):
        if self.scene or any(NAME in s for s in bpy.data.scenes):
            self.due = time.monotonic() + CALM

    def step(self):
        """What to send now, if anything."""
        if not self.due or time.monotonic() < self.due:
            return None
        self.due = 0.0
        s = bpy.context.scene
        if NAME not in s:
            return None
        if self.was is None or self.scene != s.name:
            # A file that was opened, or another recipe's scene.
            self.scene, self.base, self.was = s.name, json.loads(s.get(CALLS, "{}")), json.loads(s.get(WAS, "null"))
            if self.was is None:
                return None
        try:
            new = {key_of(c): c for c in calls(s, json.loads(json.dumps(look_at(s))), self.was)}
        except ai.Wrong as e:
            self.note = str(e)
            return None
        gone = {k.split("\0")[1] for k in new if k.startswith("drop\0")}
        kept = {k: c for k, c in self.base.items() if k.split("\0")[1:2] == [] or k.split("\0")[1] not in gone}
        out = written(kept | new)
        if out == self.sent:
            return None
        self.sent = out
        # Kept in the file, so that it is known what was done by hand after it is opened again.
        s[CALLS] = json.dumps(calls_of(out))
        return standing(s, out, False)


watch = Watch()
