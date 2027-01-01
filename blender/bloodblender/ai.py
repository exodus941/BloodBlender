"""Lets an AI build and change the scene, over MCP, with Blender's own parts and nothing else.

It listens on this computer only. An AI cannot run code or touch files with it: it names parts and settings, and
each is checked against what Blender itself lists. A call either works as a whole, as one step of undo, or changes
nothing. What was changed by hand stays as it is, unless the person asks for it to be changed.
"""
import base64
import json
import queue
import struct
import threading
import time
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bpy
from mathutils import Matrix

from . import film, foley, grip, night, sims

PORT = 9798
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
MINE = "bloodblender_ai"  # On what an AI made or set: each setting with the value it gave.
WAIT = 60.0
CLOSED = "The preview is not open, so there is no picture. The person can open it from Blender's sidebar, tab Blood."

ABOUT = """You share a live Blender scene with a person, who sees every change at once in Blender and in the BloodBlender preview.
Start with read_scene. Build only with parts that find_parts lists, so that all of it stays editable. Prefer modifiers, node inputs and keyframes over many fixed objects.
For anything physical (cloth, snow, liquids, breaking, fire) use simulate, for sound the sound step of change; both fit what is in the scene.
Units are metres, seconds come from the scene's fps, Z is up, rotations are degrees. Look at your work with see.
Settings the person changed by hand are kept: change one only if they asked for that, with over_hand_edits."""

SHAPES = {
    "cube": ("primitive_cube_add", {"size"}), "plane": ("primitive_plane_add", {"size"}), "sphere": ("primitive_uv_sphere_add", {"radius", "segments", "ring_count"}),
    "ico_sphere": ("primitive_ico_sphere_add", {"radius", "subdivisions"}), "cylinder": ("primitive_cylinder_add", {"radius", "depth", "vertices"}),
    "cone": ("primitive_cone_add", {"radius1", "radius2", "depth", "vertices"}), "torus": ("primitive_torus_add", {"major_radius", "minor_radius", "major_segments", "minor_segments"}),
    "grid": ("primitive_grid_add", {"size", "x_subdivisions", "y_subdivisions"}), "monkey": ("primitive_monkey_add", {"size"}),
}
OTHERS = {"camera", "point_light", "sun_light", "spot_light", "area_light", "empty", "text", "curve"}


class Wrong(Exception):
    """Something the AI has to put right, in words that say how."""


# ── What there is ────────────────────────────────────────────────────────────

def plain(v):
    if isinstance(v, (bool, int, str)) or v is None:
        return v
    if isinstance(v, float):
        return round(v, 5)
    if isinstance(v, bpy.types.ID):
        return v.name
    try:
        return [plain(x) for x in v]
    except TypeError:
        return str(v)


HIDDEN = {"name", "rna_type", "location", "width", "height", "select", "show_expanded", "is_active", "use_pin_to_last", "parent", "label", "use_custom_color", "color", "hide", "mute",
          "show_options", "show_preview", "show_texture", "execution_time", "persistent_uid", "show_in_editmode", "show_on_cage", "use_apply_on_spline", "location_absolute", "warning_propagation"}


def settings_of(x):
    """Each setting a part has: its kind, its range or choices, and its value."""
    out = {}
    for p in x.bl_rna.properties:
        if p.identifier.startswith("bl_") or p.identifier in HIDDEN or p.is_readonly or p.is_hidden or p.type in {"COLLECTION"}:
            continue
        row = {"kind": p.type.lower(), "value": plain(getattr(x, p.identifier, None))}
        if p.type in {"FLOAT", "INT"}:
            row["range"] = [plain(p.hard_min), plain(p.hard_max)]
        if p.type == "ENUM":
            row["choices"] = [e.identifier for e in p.enum_items][:60]
        if p.description:
            row["about"] = p.description
        out[p.identifier] = row
    return out


def ports(sockets):
    """A node's inputs or outputs by name. Of several with one name, as a Math node has, the later ones get a number."""
    out, seen = {}, {}
    for s in sockets:
        if s.enabled:
            seen[s.name] = seen.get(s.name, 0) + 1
            out[s.name if seen[s.name] == 1 else f"{s.name} {seen[s.name]}"] = s
    return out


def port(sockets, name):
    """One of them by that name, or by its place, counted from 0."""
    all_ = ports(sockets)
    if name in all_:
        return all_[name]
    if str(name).isdigit() and int(name) < len(all_):
        return list(all_.values())[int(name)]
    return None


def inputs_of(n):
    return {k: {"kind": s.type.lower(), "value": plain(getattr(s, "default_value", None)), "linked": s.is_linked} for k, s in ports(n.inputs).items()}


def node_classes(prefix):
    # By their names: Blender makes the classes only when they are asked for.
    return sorted(n for n in dir(bpy.types) if n.startswith(prefix) and issubclass(getattr(bpy.types, n), bpy.types.Node) and n not in {"GeometryNode", "ShaderNode", "FunctionNode", "CompositorNode"})


def find_parts(kind, name=""):
    """Lists the parts of a kind, or says all about one."""
    mods = {e.identifier: e.name for e in bpy.types.Modifier.bl_rna.properties["type"].enum_items}
    if kind == "object":
        return {"shapes": {k: sorted(v[1]) for k, v in SHAPES.items()}, "others": sorted(OTHERS)}
    if kind == "modifier":
        if not name:
            return mods
        if name not in mods:
            raise Wrong(f"There is no modifier {name}. The names are those of find_parts with kind modifier.")
        mesh = bpy.data.meshes.new("find"); o = bpy.data.objects.new("find", mesh)
        try:
            m = o.modifiers.new("find", name)
            if m is None:
                raise Wrong(f"{name} does not fit a mesh.")
            return settings_of(m)
        finally:
            bpy.data.objects.remove(o); bpy.data.meshes.remove(mesh)
    prefix, tree = {"shader_node": ("ShaderNode", "ShaderNodeTree"), "geometry_node": (("GeometryNode", "FunctionNode", "ShaderNode"), "GeometryNodeTree")}[kind]
    if not name:
        return node_classes(prefix)
    t = bpy.data.node_groups.new("find", tree)
    try:
        n = t.nodes.new(name)
        return {"settings": settings_of(n), "inputs": inputs_of(n), "outputs": list(ports(n.outputs))}
    except RuntimeError as e:
        raise Wrong(f"There is no {kind} {name}. {e}")
    finally:
        bpy.data.node_groups.remove(t)


def curves_of(x):
    a = x.animation_data
    if not a or not a.action:
        return []
    found = []
    for layer in a.action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                if bag.slot == a.action_slot:
                    found += list(bag.fcurves)
    return found


def by_hand(x):
    """The settings an AI gave that are something else now."""
    given = json.loads(x.get(MINE, "{}"))
    out = []
    for path, v in given.items():
        try:
            if path.startswith("key:"):
                now = keys_now(x, path[4:])
            else:
                now = plain(read(x, path))
        except (Wrong, KeyError, IndexError, AttributeError, ValueError, TypeError):
            continue
        if not same(now, v):
            out.append(path)
    return out


def same(a, b):
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 1e-3 * max(1.0, abs(a), abs(b))
    return a == b


def one(o):
    d = {"name": o.name, "kind": o.type.lower(), "location": plain(o.location), "rotation": [round(v * 57.29577951, 3) for v in o.rotation_euler], "scale": plain(o.scale),
         "size": plain(o.dimensions)}
    if o.parent:
        d["parent"] = o.parent.name
    if o.modifiers:
        d["modifiers"] = [{"name": m.name, "type": m.type} for m in o.modifiers]
    if o.material_slots:
        d["materials"] = [s.material.name if s.material else None for s in o.material_slots]
    if o.type == "LIGHT":
        d["light"] = {"type": o.data.type, "energy": plain(o.data.energy), "color": plain(o.data.color)}
    if o.type == "CAMERA":
        d["lens"] = plain(o.data.lens)
    keys = {f"{f.data_path}[{f.array_index}]": [[plain(k.co[0]), plain(k.co[1])] for k in f.keyframe_points][:40] for f in curves_of(o)}
    if keys:
        d["keyframes"] = keys
    hands = by_hand(o) + ([f"data.{p}" for p in by_hand(o.data)] if o.data else [])
    if hands:
        d["changed_by_hand"] = hands
    if MINE in o:
        d["made_with_ai"] = True
    if (k := sims.told(o)) and k["kind"]:
        d["simulation"] = {"kind": k["kind"], **({"now": k["doing"]} if k["doing"] else {}), "numbers": {x["id"]: round(x["value"], 4) for x in k["sliders"]}, **({"note": k["note"]} if k["note"] else {})}
    if sims.MADE in o:
        d["made_by_the_simulation_of"] = o[sims.MADE]
    return d


def read_scene(names=None):
    s = bpy.context.scene
    r = s.render
    gone = [n for n in names or () if n not in s.objects]
    if gone:
        raise Wrong(f"There is no {' and no '.join(gone)}. The scene has {', '.join(o.name for o in s.objects) or 'no objects'}.")
    objects = [o for o in s.objects if not names or o.name in names]
    out = {"scene": {"frames": [s.frame_start, s.frame_end], "now": s.frame_current, "fps": r.fps / r.fps_base, "picture": [r.resolution_x, r.resolution_y], "camera": s.camera.name if s.camera else None, "film": film.on(s)},
           "objects": [one(o) for o in objects[:200]], "materials": sorted({x.material.name for o in objects for x in o.material_slots if x.material})}
    if (k := night.told(s))["kind"]:
        out["scene"]["night_sky"] = {**({"now": k["doing"]} if k["doing"] else {}), "numbers": {x["id"]: round(x["value"], 4) for x in k["sliders"]}}
    if foley.strips(s):
        out["sounds"] = foley.told(s)
    if len(objects) > 200:
        out["more"] = f"{len(objects) - 200} more objects. Ask for them by name."
    return out


# ── Changing it ──────────────────────────────────────────────────────────────

def get(name):
    o = bpy.context.scene.objects.get(name)
    if o is None:
        raise Wrong(f"There is no object {name}.")
    if o.library:
        raise Wrong(f"{name} is linked from another file and cannot be changed here.")
    return o


def owner_of(x, path):
    """The thing a setting belongs to, and its name there. Paths are such as location, data.lens, modifiers.Ocean.wave_scale,
    or, for a material, nodes.Principled BSDF.Roughness."""
    parts = path.split(".")
    while len(parts) > 1:
        head = parts.pop(0)
        if head in {"modifiers", "nodes", "constraints"}:
            from_ = x.node_tree.nodes if head == "nodes" else getattr(x, head, None)
            name = parts.pop(0)
            # Names may have dots in them.
            while from_ is not None and name not in from_ and len(parts) > 1:
                name += "." + parts.pop(0)
            if from_ is None or name not in from_:
                raise Wrong(f"There is no {head[:-1]} {name} on {x.name}.")
            x = from_[name]
            if head == "nodes" and port(x.inputs, ".".join(parts)):
                return port(x.inputs, ".".join(parts)), "default_value"
        elif head in {"data", "dof", "node_group", "world"}:
            x = getattr(x, head, None)
            if x is None:
                raise Wrong(f"It has no {head}.")
        else:
            raise Wrong(f"{head} is no part of a path. Use data, dof, modifiers, constraints or nodes.")
    return x, parts[0]


def read(x, path):
    owner, name = owner_of(x, path)
    if name == "rotation":
        return [v * 57.29577951 for v in owner.rotation_euler]
    if isinstance(owner, bpy.types.NodesModifier) and name not in owner.bl_rna.properties:
        return dial(owner, name)
    return getattr(owner, name)


def socket_of(m, name):
    """A geometry nodes modifier keeps its inputs under other names than it shows."""
    for i in m.node_group.interface.items_tree if m.node_group else ():
        if i.item_type == "SOCKET" and i.in_out == "INPUT" and name in {i.name, i.identifier}:
            return i.identifier
    raise Wrong(f"{m.name} has no input {name}.")


def dial(m, name):
    """What a geometry nodes modifier has for one of its inputs. Blender 5.3 moved them."""
    i = socket_of(m, name)
    return getattr(m.properties.inputs, i).value if hasattr(m, "properties") else m[i]


def turn_dial(m, name, v):
    i = socket_of(m, name)
    if hasattr(m, "properties"):
        getattr(m.properties.inputs, i).value = v
    else:
        m[i] = v
    m.id_data.update_tag()


def write(x, path, v):
    owner, name = owner_of(x, path)
    if name == "rotation":
        owner.rotation_euler = [float(a) / 57.29577951 for a in v]
        return
    if isinstance(owner, bpy.types.NodesModifier) and name not in owner.bl_rna.properties:
        turn_dial(owner, name, v)
        return
    p = owner.bl_rna.properties.get(name)
    if p is None or name in {"name", "rna_type"} or "filepath" in name:
        raise Wrong(f"{path} is not a setting. find_parts lists those of a modifier or node; read_scene shows paths in use.")
    if p.is_readonly:
        raise Wrong(f"{path} can only be read.")
    if p.type == "POINTER":
        kinds = {"Object": bpy.data.objects, "Material": bpy.data.materials, "NodeTree": bpy.data.node_groups, "Collection": bpy.data.collections, "Curve": bpy.data.curves}
        pool = next((d for k, d in kinds.items() if p.fixed_type.identifier.startswith(k)), None)
        if pool is None or (v is not None and v not in pool):
            raise Wrong(f"{path} takes the name of something that is in the file; there is no {v}.")
        v = pool[v] if v is not None else None
    try:
        # Colours may come without alpha.
        if getattr(p, "is_array", False) and isinstance(v, list) and len(v) == 3 and len(getattr(owner, name)) == 4:
            v = [*v, 1.0]
        setattr(owner, name, set(v) if getattr(p, "is_enum_flag", False) else v)
    except (TypeError, ValueError, AttributeError) as e:
        raise Wrong(f"{path}: {e}")


def give(x, path, v, over):
    """Sets a setting, unless a hand has been there since an AI last set it."""
    given = json.loads(x.get(MINE, "{}"))
    if path in given and not over:
        now = plain(read(x, path))
        if not same(now, given[path]):
            raise Wrong(f"{x.name}: {path} was changed by hand to {now}. It stays, unless the person asked for this change; then set over_hand_edits.")
    write(x, path, v)
    given[path] = plain(read(x, path))
    x[MINE] = json.dumps(given)


def keys_now(x, path):
    data = x.data if path.startswith("data.") else x
    path = path.removeprefix("data.")
    path = "rotation_euler" if path == "rotation" else path
    k = 57.29577951 if path == "rotation_euler" else 1.0
    return sorted([plain(p.co[0]), f.array_index, round(p.co[1] * k, 3)] for f in curves_of(data) if f.data_path == path for p in f.keyframe_points)


def key(x, path, keys, how, over):
    given = json.loads(x.get(MINE, "{}"))
    if f"key:{path}" in given and not over and not same(keys_now(x, path), given[f"key:{path}"]):
        raise Wrong(f"{x.name}: the keyframes of {path} were changed by hand. They stay, unless the person asked for this change; then set over_hand_edits.")
    owner, name = owner_of(x, path)
    real = "rotation_euler" if name == "rotation" else name
    block = owner.id_data
    full = real if owner == block else f"{owner.path_from_id()}.{real}"
    for f in [f for f in curves_of(block) if f.data_path == full]:
        for p in reversed(list(f.keyframe_points)):
            f.keyframe_points.remove(p, fast=True)
    for frame, v in keys:
        write(x, path, v)
        if not owner.keyframe_insert(real, frame=float(frame)):
            raise Wrong(f"{path} cannot be animated.")
    for f in curves_of(block):
        if f.data_path == full:
            for p in f.keyframe_points:
                p.interpolation = how
            f.update()
    given = json.loads(x.get(MINE, "{}"))
    given[f"key:{path}"] = keys_now(x, path)
    given.pop(path, None)
    x[MINE] = json.dumps(given)


def add(c):
    kind, scene = c["kind"], bpy.context.scene
    more = c.get("settings", {})
    if kind in SHAPES:
        op, takes = SHAPES[kind]
        extra = set(more) - takes
        if extra:
            raise Wrong(f"A {kind} takes {sorted(takes)}, not {sorted(extra)}.")
        getattr(bpy.ops.mesh, op)(**more)
        o = bpy.context.view_layer.objects.active
        o.data.name = c["name"]
        if c.get("smooth"):
            o.data.shade_smooth()
    elif kind in OTHERS:
        if kind == "camera":
            d = bpy.data.cameras.new(c["name"])
        elif kind.endswith("_light"):
            d = bpy.data.lights.new(c["name"], kind.split("_")[0].upper())
        elif kind == "text":
            d = bpy.data.curves.new(c["name"], "FONT")
        elif kind == "curve":
            d = bpy.data.curves.new(c["name"], "CURVE")
            d.dimensions = "3D"
            line = d.splines.new("BEZIER")
            points = more.pop("points", [[0, 0, 0], [1, 0, 0]])
            line.bezier_points.add(len(points) - 1)
            for p, at in zip(line.bezier_points, points):
                p.co, p.handle_left_type, p.handle_right_type = at, "AUTO", "AUTO"
        else:
            d = None
        o = bpy.data.objects.new(c["name"], d)
        scene.collection.objects.link(o)
        for k, v in more.items():
            write(o, f"data.{k}", v)
    else:
        raise Wrong(f"There is no kind {kind}. find_parts with kind object lists them.")
    o.name = c["name"]
    o[MINE] = "{}"
    for path in ("location", "rotation", "scale"):
        if path in c:
            give(o, path, c[path], True)
    if kind == "camera" and (scene.camera is None or c.get("use")):
        scene.camera = o
        import sys
        space = sys.modules[__package__].eye()
        if space:
            space.region_3d.view_perspective = "CAMERA"
    return o.name


def material(c, over):
    m = bpy.data.materials.get(c["name"])
    if m is None:
        m = bpy.data.materials.new(c["name"])
        if m.node_tree is None:
            m.use_nodes = True
        m[MINE] = "{}"
    p = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    for k, v in c.get("principled", {}).items():
        if p is None or k not in p.inputs:
            raise Wrong(f"A Principled shader has no {k}. It has {[s.name for s in p.inputs] if p else 'no such node'}.")
        give(m, f"nodes.{p.name}.{k}", v, over)
    for n in c.get("on", []):
        o = get(n)
        if not hasattr(o.data, "materials"):
            raise Wrong(f"{n} takes no material.")
        if o.data.materials:
            o.material_slots[0].material = m
        else:
            o.data.materials.append(m)
    return m.name


def tree_of(c):
    """The nodes to change: a material's, the world's, or a geometry nodes group's, which is made if it is new."""
    if "material" in c:
        m = bpy.data.materials.get(c["material"])
        if m is None:
            raise Wrong(f"There is no material {c['material']}.")
        return m.node_tree
    if "group" in c:
        g = bpy.data.node_groups.get(c["group"])
        if g is None:
            g = bpy.data.node_groups.new(c["group"], "GeometryNodeTree")
            g.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
            g.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
            a, b = g.nodes.new("NodeGroupInput"), g.nodes.new("NodeGroupOutput")
            b.location.x = 800
            g.links.new(a.outputs[0], b.inputs[0])
        return g
    if c.get("world"):
        return bpy.context.scene.world.node_tree
    raise Wrong("Say which nodes: material, group or world.")


def nodes(c):
    t = tree_of(c)
    for i in c.get("inputs", []):
        if not any(x.item_type == "SOCKET" and x.in_out == "INPUT" and x.name == i["name"] for x in t.interface.items_tree):
            s = t.interface.new_socket(i["name"], in_out="INPUT", socket_type=i.get("type", "NodeSocketFloat"))
            if "value" in i:
                s.default_value = i["value"]
    for k, n in enumerate(c.get("add", [])):
        try:
            x = t.nodes.new(n["type"])
        except RuntimeError:
            raise Wrong(f"There is no node {n['type']}. find_parts lists them.")
        x.name = x.label = n["name"]
        x.location = n.get("at", [k * 200 - 600, -300])
        for a, v in n.get("settings", {}).items():
            write(x, a, v)
        for a, v in n.get("inputs", {}).items():
            s = port(x.inputs, a)
            if s is None:
                raise Wrong(f"{n['name']} has no input {a}. It has {list(ports(x.inputs))}.")
            s.default_value = [*v, 1.0] if isinstance(v, list) and len(v) == 3 and s.type == "RGBA" else v
    for a, out, b, into in c.get("links", []):
        if a not in t.nodes or b not in t.nodes:
            raise Wrong(f"There is no node {a if a not in t.nodes else b}. There are {[n.name for n in t.nodes]}.")
        x, y = port(t.nodes[a].outputs, out), port(t.nodes[b].inputs, into)
        if x is None or y is None:
            raise Wrong(f"{a} gives {list(ports(t.nodes[a].outputs))}; {b} takes {list(ports(t.nodes[b].inputs))}.")
        t.links.new(x, y)


def sound(s, c):
    how = {k: c[k] for k in ("pitch", "seconds", "room", "volume") if k in c}
    try:
        if "name" in c:
            if c.get("remove"):
                if not foley.take_off(s, c["name"]):
                    raise Wrong(f"There is no sound {c['name']}. read_scene lists them.")
                return c["name"]
            return foley.again(s, c["name"], kind=c.get("kind"), **how).name
        if "hits_of" in c:
            return foley.add_hits(s, c["kind"], [get(n) for n in c["hits_of"]], **how).name
        return foley.add(s, c["kind"], float(c["frame"]), **how).name
    except foley.NoSound as e:
        raise Wrong(str(e)) from None


def change(steps, over):
    """Does each step. The caller takes them all back if one is wrong."""
    s, made = bpy.context.scene, []
    for i, c in enumerate(steps):
        try:
            do = c["do"]
            if do == "add":
                made.append(add(c))
            elif do == "set":
                x = bpy.data.materials.get(c["material"]) if "material" in c else get(c["object"])
                if x is None:
                    raise Wrong(f"There is no material {c['material']}.")
                for path, v in c["values"].items():
                    # A setting of the camera or lamp itself is remembered there.
                    if path.startswith("data.") and "material" not in c:
                        give(x.data, path[5:], v, over)
                    else:
                        give(x, path, v, over)
            elif do == "modifier":
                o = get(c["object"])
                m = o.modifiers.new(c["name"], c["type"])
                if m is None:
                    raise Wrong(f"{c['type']} does not fit {o.name}.")
                if "group" in c:
                    m.node_group = tree_of({"group": c["group"]})
                for k, v in c.get("settings", {}).items():
                    give(o, f"modifiers.{m.name}.{k}", v, over)
            elif do == "material":
                made.append(material(c, over))
            elif do == "nodes":
                nodes(c)
            elif do == "keyframes":
                key(get(c["object"]), c["path"], c["keys"], c.get("interpolation", "BEZIER"), over)
            elif do == "parent":
                o, p = get(c["object"]), get(c["to"]) if c.get("to") else None
                # Where a new thing stands is only worked out by an update.
                bpy.context.view_layer.update()
                at = o.matrix_world.copy()
                o.parent = p
                bpy.context.view_layer.update()
                o.matrix_world = at
                # The numbers are its parent's now, and no hand changed them.
                given = json.loads(o.get(MINE, "{}"))
                for path in {"location", "rotation", "scale"} & given.keys():
                    given[path] = plain(read(o, path))
                o[MINE] = json.dumps(given)
            elif do == "delete":
                o = get(c["object"])
                if (MINE not in o or by_hand(o)) and not over:
                    raise Wrong(f"{o.name} was made or changed by the person. Delete it only if they asked for that; then set over_hand_edits.")
                bpy.data.objects.remove(o)
            elif do == "sound":
                made.append(sound(s, c))
            elif do == "scene":
                for k, v in c["values"].items():
                    if k == "frames":
                        s.frame_start, s.frame_end = v
                    elif k == "fps":
                        s.render.fps, s.render.fps_base = int(v), 1.0
                    elif k == "picture":
                        s.render.resolution_x, s.render.resolution_y = v
                    elif k == "camera":
                        s.camera = get(v)
                    elif k == "now":
                        s.frame_set(int(v))
                    elif k == "film":
                        if v.get("look") in film.LOOKS:
                            film.give(s, v["look"], min(max(float(v.get("amount", 1.0)), 0.0), 2.0))
                        elif v.get("look") is None:
                            film.take_off(s)
                        else:
                            raise Wrong(f"The film looks are {list(film.LOOKS)}, or null for none.")
                    elif k == "world_color":
                        if s.world is None:
                            s.world = bpy.data.worlds.new("World")
                        b = next((n for n in s.world.node_tree.nodes if n.type == "BACKGROUND"), None) if s.world.node_tree else None
                        if b:
                            b.inputs[0].default_value = (*v[:3], 1.0)
                        s.world.color = v[:3]
                    else:
                        raise Wrong(f"The scene has frames, fps, picture, camera, now, film and world_color, not {k}.")
            else:
                raise Wrong(f"There is no step {do}.")
        except Wrong as e:
            raise Wrong(f"Step {i + 1}: {e} Nothing was changed.")
        except KeyError as e:
            raise Wrong(f"Step {i + 1} ({c.get('do')}) lacks {e}. Nothing was changed.")
        except (TypeError, ValueError, RuntimeError, AttributeError, IndexError) as e:
            raise Wrong(f"Step {i + 1} ({c.get('do')}): {e} Nothing was changed.")
    bpy.context.view_layer.update()
    return made


# ── What an AI is told it can do ─────────────────────────────────────────────

def schema(needs=(), **props):
    return {"type": "object", "properties": props, "required": list(needs), "additionalProperties": False}


TEXT, LIST = {"type": "string"}, {"type": "array"}
TOOLS = [
    {"name": "read_scene", "description": "What is in the scene now: objects with their places, modifiers, materials and keyframes, and what the person changed by hand.",
     "inputSchema": schema(objects={**LIST, "items": TEXT, "description": "Only these."}), "annotations": {"readOnlyHint": True}},
    {"name": "find_parts", "description": "The parts there are to build with, straight from this Blender. Without a name it lists a kind; with one it gives every setting, range and choice of that part.",
     "inputSchema": schema(["kind"], kind={"type": "string", "enum": ["object", "modifier", "shader_node", "geometry_node"]}, name=TEXT), "annotations": {"readOnlyHint": True}},
    {"name": "change", "description": """Changes the scene in one go: all steps, or none if one is wrong. It is one step of undo. Each step is an object with `do`:
add: kind, name, location, rotation, scale, smooth, settings (of the shape, or of the camera, light, text or curve; a curve takes points), use (make a camera the active one)
set: object or material, values {path: value}. Paths: location, rotation, scale, data.lens, data.dof.use_dof, data.energy, modifiers.NAME.setting, and for a material nodes.NAME.Input
modifier: object, name, type, settings, group (for type NODES)
material: name, principled {"Base Color": [r,g,b], "Roughness": 0.2}, on [objects]
nodes: material, group or world true; add [{type, name, settings, inputs, at}], links [[from, output, to, input]], inputs [{name, type, value}] that a group shows as sliders. Where a node has two inputs of one name, the second is called Value 2 and so on
keyframes: object, path, keys [[frame, value]], interpolation (BEZIER, LINEAR, CONSTANT, ...). They replace that path's keys
parent: object, to
delete: object
sound: kind (""" + ", ".join(foley.SOUNDS) + """) with frame, where it lands, or with hits_of [objects], which finds every hit in their motion and sounds each as hard as it is. Also pitch (1), seconds (for """ + ", ".join(foley.LONG) + """), room (0 to 1), volume (1). With the name of one that is there it is made another way, or removed with remove true
scene: values {frames: [first, last], fps, picture: [w, h], camera, now, world_color, film: {look, amount}}. film grades the preview and Blender's render alike, as a node group in the compositor. Its looks: """ + "; ".join(f'"{k}"' for k in film.LOOKS) + ". amount is 0 to 2",
     "inputSchema": schema(["label", "steps"], label={"type": "string", "description": "What this does, in a few words the person will read."}, steps={**LIST, "items": {"type": "object"}},
                           over_hand_edits={"type": "boolean", "description": "Only if the person asked to change what they had set by hand."})},
    {"name": "camera_move", "description": """Films with weight: BloodGrip works out how a camera with a real body behind it makes a move, and writes it as keyframes. Prefer it to bare camera keyframes. It answers with a report. A FAULT means this support cannot make that move, and says what to change; do that and call again.
Without steps, the camera's own keyframes are the marks. Each step is an object with `do` and `frame`; eye, look and arm are [x,y,z] or an object's name:
mark: eye, look or both. Marks between the first and the last are passed without stopping. A first mark before the first frame, or a last one after the end, films a camera that is already moving
hold: to. Stands still until that frame
pan, whip: to, look. Turns from one thing to another
pull: to, look. Moves the focus (needs depth of field). Without look, the focus goes back to what it looks at
zoom: to, value (mm). keep_size: to, look. A dolly zoom
roll: value (degrees). pass: support. Someone else takes the camera over
follow, trail: to, object, offset [right, forward, up], height. Trail goes round behind it as it turns; follow keeps to the scene's axes
show: eye (between a person's eyes), look (what they look at), size (ExtremeCloseUp, CloseUp, MediumCloseUp, Medium, Cowboy, Full, Wide), tall, round (degrees), above. Finds the place for the lens
Walking is 1.2 to 1.5 m/s, a jog 2.5, a run 4 to 5. Eyes on a shoulder are about 1.55 m up. The ground is at 0.""",
     "inputSchema": schema(["camera", "support"], camera=TEXT, support={"type": "string", "enum": list(grip.SUPPORTS)}, steps={**LIST, "items": {"type": "object"}},
                           shake={"type": "number", "minimum": 0, "maximum": 4, "description": "How much of the body shows. 1 is usual."}, seed={"type": "integer", "minimum": 0, "description": "Another number is another take."},
                           kg={"type": "number"}, rough={"type": "boolean", "description": "A loose, urgent hand."}, ease={"type": "number"}, mm={"type": "number"}, arm={"description": "Where a crane or jib stands."},
                           lenses={"type": "string", "enum": ["Classic", "Fast", "Vintage", "Large", "Scope", "Sixteen", "Zoom"]}, take_off={"type": "boolean", "description": "Goes back to the marks instead."},
                           over_hand_edits={"type": "boolean", "description": "Only if the person asked to change what they had set by hand."})},
    {"name": "simulate", "description": "Makes a mesh behave like something, for the whole timeline, on everything solid in the scene. It stays editable in Blender, and calling it again changes it. Prefer it to setting up physics by hand: the numbers are measured. Give things their place, size and floor first; units are real. Kinds, and the numbers each takes with [start, least, most] (one beyond is held to the end of its range, and the answer says so; the mesh is closed, has faces and a size, and is no result of another simulation; one is worked out at a time):\n" + "\n".join(f"{k}: {v[0].lower()}. " + ", ".join(f"{i} {[*s[1:]]} {s[0].lower()}" for i, s in v[1].items()) for k, v in sims.KINDS.items()),
     "inputSchema": schema(["object"], object=TEXT, kind={"type": "string", "enum": list(sims.KINDS)}, numbers={"type": "object", "additionalProperties": {"type": "number"}}, remove={"type": "boolean", "description": "Takes it off instead."})},
    {"name": "night_sky", "description": "Gives the scene a night: a world with a moon, stars and clouds all round, and a sun lamp called Moonlight that shines from the moon. Calling it again changes only the numbers you give. Without any, the moon stands where the camera in use sees it, so place the camera first. Numbers: " + "; ".join(f"{i}: {s[0]}, {s[2]:g} to {s[3]:g}, usually {s[1]:g}" for i, s in night.NUMBERS.items()) + ". turn counts like a compass, 0 along +Y and 90 along +X. A night is dark: dim other lights rather than brighten it.",
     "inputSchema": schema(numbers={"type": "object", "additionalProperties": {"type": "number"}}, remove={"type": "boolean", "description": "Brings back the world from before instead."},
                           over_hand_edits={"type": "boolean", "description": "Only if the person asked to change what they had set by hand."})},
    {"name": "see", "description": "The picture the person sees now in the BloodBlender preview, ray traced.", "inputSchema": schema(), "annotations": {"readOnlyHint": True}},
    {"name": "undo", "description": "Takes back your last change, if nothing has been done since.", "inputSchema": schema()},
]


# ── The line ─────────────────────────────────────────────────────────────────

class Desk:
    """Takes calls on its own thread, and has them done on Blender's."""

    def __init__(self, base):
        self.base, self.asked, self.sessions = base, queue.Queue(), {}
        self.doing, self.until, self.last, self.picture = "", 0.0, None, None
        self.deep = 1  # How many steps of undo lead back over the last change that worked.
        self.server = None
        desk = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def reply(self, code, body=None, **heads):
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(code)
                if data:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in heads.items():
                    self.send_header(k.replace("_", "-"), v)
                self.end_headers()
                self.wfile.write(data)

            def local(self):
                """Keeps web pages out: a browser says where a request comes from, and which name it used."""
                here = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
                origin = self.headers.get("Origin")
                return self.headers.get("Host") in here and (origin is None or origin.split("://")[-1] in here)

            def do_GET(self):
                self.reply(405 if self.local() else 403)

            def do_DELETE(self):
                desk.sessions.pop(self.headers.get("Mcp-Session-Id"), None)
                desk.base.changed_scene()
                self.reply(200)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(min(n, 8_000_000))
                if not self.local() or n > 8_000_000:
                    self.close_connection = True
                    return self.reply(403)
                try:
                    m = json.loads(body)
                    assert isinstance(m, dict)
                except (ValueError, AssertionError):
                    return self.reply(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "That is not one JSON-RPC message."}})
                if "id" not in m or "method" not in m:
                    return self.reply(202)
                heads, key = {}, self.headers.get("Mcp-Session-Id")
                p = m.get("params") or {}
                if m["method"] == "initialize":
                    who = p.get("clientInfo") or {}
                    key = uuid.uuid4().hex
                    desk.sessions[key] = [title(who), time.monotonic()]
                    heads["Mcp_Session_Id"] = key
                    desk.base.changed_scene()
                    want = p.get("protocolVersion")
                    result = {"protocolVersion": want if want in VERSIONS else VERSIONS[0], "capabilities": {"tools": {}}, "serverInfo": {"name": "bloodblender", "title": "BloodBlender", "version": ".".join(map(str, desk.base.bl_info["version"]))}, "instructions": ABOUT}
                elif key not in desk.sessions:
                    return self.reply(404 if key else 400, {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32600, "message": "Start with initialize."}})
                elif m["method"] == "ping":
                    result = {}
                elif m["method"] == "tools/list":
                    result = {"tools": TOOLS}
                elif m["method"] == "tools/call":
                    desk.sessions[key][1] = time.monotonic()
                    result = desk.call(desk.sessions[key][0], p.get("name"), p.get("arguments") or {})
                else:
                    return self.reply(200, {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": f"There is no {m['method']} here."}})
                self.reply(200, {"jsonrpc": "2.0", "id": m["id"], "result": result}, **heads)

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            # Two Blenders must not share the port, which Windows would otherwise allow.
            allow_reuse_address = False

            def handle_error(self, *_):
                """An AI that hangs up in the middle is nothing to report in Blender's console."""

        self.door, self.tried = lambda: Server(("127.0.0.1", PORT), Handler), 0.0
        self.unlock()

    def unlock(self):
        """Another Blender may have the port, or one that was closed just now. `step` then tries again each second."""
        first, self.tried = not self.tried, time.monotonic()
        try:
            self.server = self.door()
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
        except OSError as e:
            if first:
                print("BloodBlender: no AI can link yet,", e)

    def call(self, who, name, a):
        done = threading.Event()
        job = {"who": who, "name": name, "a": a, "done": done, "answer": None, "late": False}
        self.asked.put(job)
        if not done.wait(WAIT):
            job["late"] = True
            return said("Blender did not answer. It may be busy, or waiting for the person.", True)
        return job["answer"]

    def linked(self):
        """The AI on the line: the one heard from last. One that has said nothing for ten minutes has gone."""
        now = time.monotonic()
        live = [s for s in list(self.sessions.values()) if now - s[1] < 600]
        return max(live, key=lambda s: s[1])[0] if live else ""

    def step(self):
        """One job, on Blender's thread. True if there was one."""
        if self.server is None and time.monotonic() - self.tried > 1:
            self.unlock()
        if self.doing and time.monotonic() > self.until:
            self.doing = ""
            self.base.changed_scene()
        try:
            job = self.asked.get_nowait()
        except queue.Empty:
            return False
        if job["late"]:
            return False
        try:
            answer = self.work(job)
        except Wrong as e:
            answer = said(str(e), True)
        except Exception as e:  # An AI has to hear of it, and Blender's timer must go on.
            answer = said(f"Blender could not do it: {e!r}", True)
        if answer is None:
            if time.monotonic() - job.setdefault("since", time.monotonic()) < 20:
                self.asked.put(job)
                return False
            answer = said("The preview sent no picture in time. It may be busy with an export. Try again in a moment." if self.base.link.connected else CLOSED, True)
        job["answer"] = answer
        job["done"].set()
        return True

    def show(self, words):
        self.doing, self.until = words, time.monotonic() + 3
        self.base.changed_scene()

    def work(self, job):
        name, a, b = job["name"], job["a"], self.base
        if name == "read_scene":
            return said(json.dumps(read_scene(a.get("objects"))))
        if name == "find_parts":
            return said(json.dumps(find_parts(a["kind"], a.get("name", ""))))
        if name == "see":
            if not job.get("sent"):
                if not b.link.connected:
                    raise Wrong(CLOSED)
                if not any(o.type in {"MESH", "CURVE", "SURFACE", "FONT", "META", "CURVES"} and o.visible_get() for o in bpy.context.view_layer.objects):
                    raise Wrong("There is nothing in the scene to see yet.")
                self.show("is looking")
                self.picture, job["sent"] = None, time.monotonic()
                b.link.send(b.WANT)
                return None
            if self.picture is None:
                return None
            return {"content": [{"type": "image", "data": base64.b64encode(self.picture).decode(), "mimeType": "image/png"}]}
        why = b.busy() if b.hand.master != 2 else "The person has set BloodBlender to lead, so nothing can be changed through Blender. Ask them to set the switch to Both."
        if why:
            raise Wrong(why)
        if name == "undo":
            if self.last is None or self.last != b.hand.steps:
                raise Wrong("Something has been done since, so that is the person's to undo.")
            self.last = None
            for _ in range(self.deep):
                b.step_back(False)
            self.show("took back its last change")
            return said("Taken back.")
        if name == "camera_move":
            return self.film(job, a)
        if name == "simulate":
            return self.simulate(job, a)
        if name == "night_sky":
            return self.night(job, a)
        if name != "change":
            raise Wrong(f"There is no tool {name}.")
        label = " ".join(str(a.get("label", "a change")).split())[:80]
        self.show(label)
        good = self.last is not None and self.last == b.hand.steps
        bpy.ops.ed.undo_push(message="Before an AI's change")
        try:
            made = change(a["steps"], bool(a.get("over_hand_edits")))
        except Wrong:
            # Whatever the steps before did goes with it.
            self.back_out(good)
            raise
        bpy.ops.ed.undo_push(message=f"{job['who']}: {label}")
        self.last, self.deep = b.hand.steps, 1
        return said(json.dumps({"done": label, "made": made}))

    def night(self, job, a):
        s, over = bpy.context.scene, bool(a.get("over_hand_edits"))
        try:
            if a.get("remove"):
                if not night.take_off(s, False, over):
                    raise Wrong("There is no night sky.")
                there = True
            else:
                there = night.make(s, False, over, **a.get("numbers", {}))
        except sims.NoSim as e:
            raise Wrong(str(e)) from None
        self.show("takes the night sky off" if a.get("remove") else "makes a night sky")
        if not there:
            return said("A rough sky shows in a moment and the sharp one within a minute. read_scene shows it under scene as night_sky, with now while it is not done.")
        bpy.ops.ed.undo_push(message=f"{job['who']}: {'no night sky' if a.get('remove') else 'night sky'}")
        self.last, self.deep = self.base.hand.steps, 1
        return said("Done.")

    def simulate(self, job, a):
        s, o, held = bpy.context.scene, get(a["object"]), []
        try:
            if a.get("remove"):
                sims.stop()
                if not sims.take_off(s, o):
                    raise Wrong(f"{o.name} has no simulation.")
                there = True
            else:
                asked = a.get("numbers", {})
                there = sims.make(s, o, a["kind"], **asked)
                # A number that was pulled back into its range is no secret.
                kept = sims.numbers(a["kind"], asked)
                held = [f"{i} is {kept[i]:g}, not {float(v):g}: it goes from {sims.KINDS[a['kind']][1][i][2]:g} to {sims.KINDS[a['kind']][1][i][3]:g}." for i, v in asked.items() if kept[i] != float(v)]
        except sims.NoSim as e:
            raise Wrong(str(e)) from None
        self.show(f"takes the simulation off {o.name}" if a.get("remove") else f"turns {o.name} into {a['kind'].lower()}")
        if not there:
            return said("The program works it out now, which can take a minute. read_scene shows it under the object as simulation, with now while it is not done. Set up nothing it depends on meanwhile. " + " ".join(held))
        bpy.ops.ed.undo_push(message=f"{job['who']}: {o.name}, {'no simulation' if a.get('remove') else a['kind']}")
        self.last, self.deep = self.base.hand.steps, 1
        return said("Done. Play from the first frame to see it move. " + " ".join(held))

    def back_out(self, good):
        """Takes back what a change did before it failed. The change before it, if it was `good`, can still be undone."""
        bpy.ops.ed.undo_push(message="An AI's change that failed")
        self.base.step_back(False)
        if good:
            self.last, self.deep = self.base.hand.steps, self.deep + 1

    def film(self, job, a):
        b, cam = self.base, get(a["camera"])
        if cam.type != "CAMERA":
            raise Wrong(f"{cam.name} is not a camera.")
        if grip.by_hand(cam) and not a.get("over_hand_edits"):
            raise Wrong(f"The person changed this move of {cam.name} by hand. Change it only if they asked for that, with over_hand_edits.")
        self.show(f"films with a {a['support']}")
        good = self.last is not None and self.last == b.hand.steps
        bpy.ops.ed.undo_push(message="Before an AI's change")
        try:
            if a.get("take_off"):
                words = "Back to its marks." if grip.take_off(cam) else "It had no such move."
            else:
                words, _ = grip.give(cam, {k: a[k] for k in ("support", "shake", "seed", "kg", "rough", "ease", "mm", "arm", "lenses") if k in a}, a.get("steps"))
        except grip.NoTake as why:
            self.back_out(good)
            raise Wrong(str(why)) from None
        bpy.ops.ed.undo_push(message=f"{job['who']}: {cam.name} on a {a['support']}")
        self.last, self.deep = b.hand.steps, 1
        return said(words)

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()


def said(text, wrong=False):
    return {"content": [{"type": "text", "text": text}], "isError": wrong}


def title(who):
    """An AI's name as people write it."""
    name = str(who.get("title") or who.get("name") or "An AI")
    name = "".join(c for c in name if c.isprintable())[:40]
    return name if who.get("title") or any(c.isupper() for c in name) else name.replace("-", " ").replace("_", " ").title().replace(" Ai", " AI")


def png(wide, high, rgb):
    """A picture file from rows of red, green and blue."""
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + rgb[y * wide * 3:(y + 1) * wide * 3] for y in range(high))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", wide, high, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows, 6)) + part(b"IEND", b"")
