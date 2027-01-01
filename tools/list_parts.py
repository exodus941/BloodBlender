"""Writes studio/blender.txt: every modifier, constraint, node and kind of object that this Blender has, each with its settings,
their ranges and choices. Run it in Blender, with the add-on on, when a new Blender comes out. The program carries the file, so
that an AI knows all of it with no Blender open."""
import json
import pathlib
import sys

import bpy

ai, recipe = (sys.modules[f"bloodblender.{n}"] for n in ("ai", "recipe"))
OUT = pathlib.Path("E:/Acquired/BloodBlender/studio/blender.txt")


def short(x):
    """Settings in few words: kind, start, and range or choices."""
    out = {}
    for p in x.bl_rna.properties:
        k = p.identifier
        if k.startswith("bl_") or k in recipe.NOT_SETTINGS or p.is_readonly and k not in {"color_ramp", "mapping", "splines"} or p.type == "COLLECTION" and k != "splines":
            continue
        row = {"is": p.type.lower()}
        if p.type == "POINTER":
            row["of"] = p.fixed_type.identifier
        elif p.type == "ENUM":
            row["one_of"] = [e.identifier for e in p.enum_items]
        elif p.type in {"INT", "FLOAT"}:
            if p.is_array:
                row["count"] = p.array_length
            lo, hi = p.hard_min, p.hard_max
            if abs(lo) < 1e6 or abs(hi) < 1e6:
                row["range"] = [ai.plain(lo) if abs(lo) < 1e6 else None, ai.plain(hi) if abs(hi) < 1e6 else None]
        try:
            v = ai.plain(getattr(x, k))
            if p.type not in {"POINTER", "COLLECTION"}:
                row["start"] = sorted(v) if isinstance(v, (set, frozenset)) else v
        except (AttributeError, TypeError, ValueError):
            pass
        out[k] = row
    return out


parts = {"object": {}, "modifier": {}, "constraint": {}, "shader_node": {}, "geometry_node": {}, "compositor_node": {}}
mesh = bpy.data.meshes.new("find")
o = bpy.data.objects.new("find", mesh)
hosts = [o]
for kind in ("CURVE", "GREASEPENCIL", "LATTICE", "VOLUME", "CURVES"):
    hosts.append(bpy.data.objects.new("find", recipe.new_data(kind, "find")))
missed = []
for e in bpy.types.Modifier.bl_rna.properties["type"].enum_items:
    for h in hosts:
        try:
            m = h.modifiers.new("find", e.identifier)
        except (TypeError, RuntimeError):
            m = None
        if m:
            parts["modifier"][e.identifier] = {"name": e.name, "for": h.type, "settings": short(m)}
            h.modifiers.remove(m)
            break
    else:
        missed.append(e.identifier)
for e in bpy.types.Constraint.bl_rna.properties["type"].enum_items:
    try:
        c = o.constraints.new(e.identifier)
    except (TypeError, RuntimeError):
        missed.append(e.identifier)
        continue
    parts["constraint"][e.identifier] = {"name": e.name, "settings": short(c)}
    o.constraints.remove(c)
for kind in ("FONT", "CURVE", "SURFACE", "CURVES", "META", "LATTICE", "ARMATURE", "LIGHT_PROBE", "GREASEPENCIL", "SPEAKER", "VOLUME", "POINTCLOUD", "EMPTY"):
    d = recipe.new_data(kind, "find")
    parts["object"][kind] = {"settings": {f"data.{k}": v for k, v in short(d).items()} if d else {"empty_display_type": short(o).get("empty_display_type", {}), "empty_display_size": {"is": "float"}}}
for what, prefix, tree in (("shader_node", ("ShaderNode",), "ShaderNodeTree"), ("geometry_node", ("GeometryNode", "FunctionNode", "ShaderNode"), "GeometryNodeTree"), ("compositor_node", ("CompositorNode", "ShaderNode"), "CompositorNodeTree")):
    t = bpy.data.node_groups.new("find", tree)
    for name in sorted({*ai.node_classes(prefix), "NodeGroupInput", "NodeGroupOutput", "NodeReroute"}):
        try:
            n = t.nodes.new(name)
        except RuntimeError:
            continue
        ins = {k: {"is": p.type.lower(), **({"start": ai.plain(p.default_value)} if hasattr(p, "default_value") and not isinstance(p.default_value, bpy.types.ID) else {})} for k, p in ai.ports(n.inputs).items()}
        parts[what][name] = {"name": n.bl_label, "settings": short(n), "inputs": ins, "outputs": list(ai.ports(n.outputs))}
        t.nodes.remove(n)
    bpy.data.node_groups.remove(t)
for h in hosts:
    bpy.data.objects.remove(h)
for pool in ("meshes", "curves", "hair_curves", "metaballs", "lattices", "armatures", "lightprobes", "grease_pencils", "speakers", "volumes", "pointclouds"):
    for d in [d for d in getattr(bpy.data, pool) if d.name.split(".")[0] == "find" and not d.users]:
        getattr(bpy.data, pool).remove(d)
lines = ["\t".join((what, kind, d.pop("name", ""), json.dumps(d, separators=(",", ":"), sort_keys=True))) for what, kinds in parts.items() for kind, d in sorted(kinds.items())]
assert not any("\n" in x for x in lines)
OUT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
print({k: len(v) for k, v in parts.items()}, "not made:", missed, OUT.stat().st_size // 1024, "KB")
