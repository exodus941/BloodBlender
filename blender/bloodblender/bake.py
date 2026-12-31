"""Turns node materials into plain textures, in a Blender of its own so that the open one never waits.

    blender -b --factory-startup --python bake.py -- job.json

The job names a .blend with copies of the objects. Each finished page of textures is a folder `page<n>` holding
`page.json` and raw pictures. A material may be any mix of shaders and groups: each channel, such as roughness,
is traced back through them and baked as light.
"""
import hashlib
import json
import os
import sys

import bpy
import numpy as np

PAGE = 2048
EDGE = 4  # Pixels kept free round each object's part of a page.
WHITE = (1.0, 1.0, 1.0)
# What a channel is where no shader says.
BLANK = {"color": (0.8, 0.8, 0.8), "rough": 0.5, "metal": 0.0, "alpha": 1.0, "clear": 0.0, "glow": (0.0, 0.0, 0.0), "normal": None, "coat": 0.0, "coat_rough": 0.03}
PRINCIPLED = {"color": "Base Color", "rough": "Roughness", "metal": "Metallic", "alpha": "Alpha", "clear": "Transmission Weight", "normal": "Normal", "coat": "Coat Weight", "coat_rough": "Coat Roughness"}
# The window has one number for these, so nodes that drive them are averaged.
NUMBERS = {"clear", "coat", "coat_rough"}
# Other shaders: what each amounts to, besides its Color, Roughness and Normal sockets.
KINDS = {
    "BSDF_DIFFUSE": {"rough": 1.0}, "BSDF_GLOSSY": {"metal": 1.0}, "BSDF_METALLIC": {"metal": 1.0}, "BSDF_GLASS": {"clear": 1.0},
    "BSDF_REFRACTION": {"clear": 1.0}, "BSDF_TRANSLUCENT": {"rough": 1.0}, "SUBSURFACE_SCATTERING": {"rough": 1.0}, "BSDF_SHEEN": {"rough": 1.0},
}
VECTORS = {"color", "glow", "normal"}


class Tracer:
    """Follows one material's shaders. A value is a number, a tuple, or an output socket."""

    def __init__(self, tree):
        self.root = tree
        self.copies = {}

    def value(self, tree, name, socket):
        """A plain input: what is linked to it, or what it is set to."""
        if socket is None:
            return BLANK[name]
        if socket.is_linked:
            return socket.links[0].from_socket
        if name == "normal":
            return None
        v = socket.default_value
        return tuple(v[:3]) if hasattr(v, "__len__") else float(v)

    def put(self, tree, socket, v):
        if isinstance(v, bpy.types.NodeSocket):
            tree.links.new(v, socket)
        elif hasattr(socket.default_value, "__len__"):
            v = v if isinstance(v, tuple) else (v, v, v)
            socket.default_value = (*v, 1.0)[: len(socket.default_value)]
        else:
            socket.default_value = v if isinstance(v, float) else sum(v) / 3

    def scale(self, tree, v, k):
        """`v` times `k`."""
        if not isinstance(v, bpy.types.NodeSocket) and not isinstance(k, bpy.types.NodeSocket):
            return tuple(x * k for x in v)
        n = tree.nodes.new("ShaderNodeVectorMath")
        n.operation = "MULTIPLY"
        self.put_vector(tree, n.inputs[0], v)
        self.put_vector(tree, n.inputs[1], k)
        return n.outputs[0]

    def put_vector(self, tree, socket, v):
        if isinstance(v, bpy.types.NodeSocket):
            tree.links.new(v, socket)
        else:
            socket.default_value = v if isinstance(v, tuple) else (v, v, v)

    def mix(self, tree, name, k, a, b):
        fixed = not isinstance(k, bpy.types.NodeSocket)
        if a is b or (not isinstance(a, bpy.types.NodeSocket) and not isinstance(b, bpy.types.NodeSocket) and a == b):
            return a
        if fixed and k <= 0:
            return a
        if fixed and k >= 1:
            return b
        if name == "normal":
            a, b = a or self.plain_normal(tree), b or self.plain_normal(tree)
        if fixed and not isinstance(a, bpy.types.NodeSocket) and not isinstance(b, bpy.types.NodeSocket):
            return tuple(x + (y - x) * k for x, y in zip(a, b)) if name in VECTORS else a + (b - a) * k
        n = tree.nodes.new("ShaderNodeMix")
        n.data_type = "VECTOR" if name in VECTORS else "FLOAT"
        n.clamp_factor = True
        at = {"VECTOR": (0, 4, 5, 1), "FLOAT": (0, 2, 3, 0)}[n.data_type]
        self.put(tree, n.inputs[at[0]], k)
        for i, v in ((at[1], a), (at[2], b)):
            (self.put_vector if name in VECTORS else self.put)(*((tree, n.inputs[i], v)))
        return n.outputs[at[3]]

    def plain_normal(self, tree):
        return tree.nodes.new("ShaderNodeNewGeometry").outputs["Normal"]

    def feeding(self, socket):
        """The output that feeds a shader input, through reroutes and muted nodes that pass it on."""
        while socket is not None and socket.is_linked:
            link = socket.links[0]
            if link.is_muted:
                return None
            node = link.from_node
            if node.type != "REROUTE":
                return link.from_socket
            socket = node.inputs[0]
        return None

    def through(self, tree, socket):
        return self.feeding(socket) and self.feeding(socket).node.type == "BSDF_TRANSPARENT"

    def matte(self, socket):
        return self.feeding(socket) and self.feeding(socket).node.type in {"BSDF_DIFFUSE", "BSDF_TRANSLUCENT", "SUBSURFACE_SCATTERING"}

    def channel(self, tree, socket, name, outer=()):
        """What `name` is for the shader that reaches `socket`, as something usable in `tree`."""
        out = self.feeding(socket)
        if out is None or out.node.mute:
            return BLANK[name]
        n = out.node
        if n.type == "BSDF_PRINCIPLED":
            if name == "glow":
                c = self.value(tree, "glow", n.inputs["Emission Color"])
                k = self.value(tree, "rough", n.inputs["Emission Strength"])
                return (0.0, 0.0, 0.0) if k == 0.0 else self.scale(tree, c, k)
            return self.value(tree, name, n.inputs.get(PRINCIPLED[name]))
        if n.type == "EMISSION":
            if name == "glow":
                return self.scale(tree, self.value(tree, "glow", n.inputs["Color"]), self.value(tree, "rough", n.inputs["Strength"]))
            return (0.0, 0.0, 0.0) if name == "color" else BLANK[name]
        if n.type == "BSDF_TRANSPARENT":
            return 0.0 if name == "alpha" else BLANK[name]
        if n.type == "MIX_SHADER":
            a, b = n.inputs[1], n.inputs[2]
            # Nothing of a see-through side shows, so only the other one gives colour and the rest.
            if name != "alpha" and self.through(tree, a):
                return self.channel(tree, b, name, outer)
            if name != "alpha" and self.through(tree, b):
                return self.channel(tree, a, name, outer)
            # A matte shader has no gloss, so the roughness of the mix is the other one's.
            if name == "rough" and self.matte(a) != self.matte(b):
                return self.channel(tree, b if self.matte(a) else a, name, outer)
            return self.mix(tree, name, self.value(tree, "rough", n.inputs[0]), self.channel(tree, a, name, outer), self.channel(tree, b, name, outer))
        if n.type == "ADD_SHADER":
            a, b = n.inputs[0], n.inputs[1]
            if name == "glow":
                x, y = self.channel(tree, a, name, outer), self.channel(tree, b, name, outer)
                if not isinstance(x, bpy.types.NodeSocket) and not isinstance(y, bpy.types.NodeSocket):
                    return tuple(p + q for p, q in zip(x, y))
                add = tree.nodes.new("ShaderNodeVectorMath")
                self.put_vector(tree, add.inputs[0], x)
                self.put_vector(tree, add.inputs[1], y)
                return add.outputs[0]
            first = self.feeding(a)
            return self.channel(tree, b if first is None or first.node.type == "EMISSION" else a, name, outer)
        if n.type == "GROUP" and n.node_tree:
            return self.inside(tree, n, out, name, outer)
        if n.type == "GROUP_INPUT" and outer:
            # A shader handed into the group: worked out outside it, and handed in as a value.
            up, node, more = outer[-1]
            there = next((s for s in node.inputs if s.identifier == out.identifier), None)
            v = self.channel(up, there, name, more)
            if not isinstance(v, bpy.types.NodeSocket):
                return v
            item = tree.interface.new_socket(f"blood {name} in", in_out="INPUT", socket_type="NodeSocketVector" if name in VECTORS else "NodeSocketFloat")
            up.links.new(v, next(s for s in node.inputs if s.identifier == item.identifier))
            return next(s for s in n.outputs if s.identifier == item.identifier)
        kind = KINDS.get(n.type, {})
        if name in kind:
            return kind[name]
        return self.value(tree, name, n.inputs.get({"color": "Color", "rough": "Roughness", "normal": "Normal"}.get(name, "")) or (n.inputs.get("Base Color") if name == "color" else None))

    def inside(self, tree, node, out, name, outer):
        """A channel of a group's shader: the group is copied, and gets an output for the channel."""
        if node.as_pointer() not in self.copies:
            node.node_tree = node.node_tree.copy()
            self.copies[node.as_pointer()] = {}
        known = self.copies[node.as_pointer()]
        key = (out.identifier, name)
        if key not in known:
            sub = node.node_tree
            end = next((x for x in sub.nodes if x.type == "GROUP_OUTPUT" and x.is_active_output), None)
            there = next((s for s in end.inputs if s.identifier == out.identifier), None) if end else None
            v = self.channel(sub, there, name, (*outer, (tree, node, outer))) if there else BLANK[name]
            if isinstance(v, bpy.types.NodeSocket):
                item = sub.interface.new_socket(f"blood {name}", in_out="OUTPUT", socket_type="NodeSocketVector" if name in VECTORS else "NodeSocketFloat")
                sub.links.new(v, next(s for s in end.inputs if s.identifier == item.identifier))
                v = item.identifier
            known[key] = v
        v = known[key]
        return next(s for s in node.outputs if s.identifier == v) if isinstance(v, str) else v


def uneven(tree, seen=None):
    """Whether the nodes need many samples: they look round themselves."""
    seen = seen if seen is not None else set()
    if tree in seen:
        return False
    seen.add(tree)
    return any(n.type in {"AMBIENT_OCCLUSION", "BEVEL"} or (n.type == "GROUP" and n.node_tree and uneven(n.node_tree, seen)) for n in tree.nodes)


def to_tangent(tree, v):
    """A world normal seen from the surface, as a colour."""
    new = tree.nodes.new
    out = new("ShaderNodeCombineXYZ")
    side = new("ShaderNodeTangent")
    side.direction_type, side.uv_map = "UV_MAP", "blood"
    up = new("ShaderNodeNewGeometry")
    # The smooth normal of the mesh. "Normal" of the geometry node is that, before any map.
    across = new("ShaderNodeVectorMath")
    across.operation = "CROSS_PRODUCT"
    tree.links.new(up.outputs["Normal"], across.inputs[0])
    tree.links.new(side.outputs[0], across.inputs[1])
    for i, axis in enumerate((side.outputs[0], across.outputs[0], up.outputs["Normal"])):
        dot, half = new("ShaderNodeVectorMath"), new("ShaderNodeMath")
        dot.operation, half.operation = "DOT_PRODUCT", "MULTIPLY_ADD"
        tree.links.new(v, dot.inputs[0])
        tree.links.new(axis, dot.inputs[1])
        tree.links.new(dot.outputs["Value"], half.inputs[0])
        half.inputs[1].default_value = half.inputs[2].default_value = 0.5
        tree.links.new(half.outputs[0], out.inputs[i])
    return out.outputs[0]


class Slot:
    """One material of one object, taken apart."""

    def __init__(self, m):
        self.m = m = m.copy() if m else bpy.data.materials.new("none")
        tree = self.tree = m.node_tree
        self.fixed, self.linked, self.noisy = {}, {}, uneven(tree)
        end = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output and n.target in {"ALL", "CYCLES"}), None)
        end = end or next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"), None) or tree.nodes.new("ShaderNodeOutputMaterial")
        t = Tracer(tree)
        for name in BLANK:
            v = t.channel(tree, end.inputs["Surface"], name)
            if isinstance(v, bpy.types.NodeSocket):
                self.linked[name] = to_tangent(tree, v) if name == "normal" else v
            else:
                self.fixed[name] = v
        for l in list(end.inputs["Displacement"].links) + list(end.inputs["Volume"].links):
            tree.links.remove(l)
        self.light = tree.nodes.new("ShaderNodeEmission")
        tree.links.new(self.light.outputs[0], end.inputs["Surface"])
        self.target = tree.nodes.new("ShaderNodeTexImage")
        tree.nodes.active = self.target

    def aim(self, name, image):
        self.target.image = image
        for l in list(self.light.inputs["Color"].links):
            self.tree.links.remove(l)
        if name in self.linked:
            self.tree.links.new(self.linked[name], self.light.inputs["Color"])
        else:
            v = self.fixed[name]
            v = (0.5, 0.5, 1.0) if name == "normal" else v if isinstance(v, tuple) else (v, v, v)
            self.light.inputs["Color"].default_value = (*v, 1.0)


def shape(o, deps):
    """The object as it shows, on its own and unwrapped, and a seal to tell that the open Blender has the same."""
    e = o.evaluated_get(deps)
    mesh = bpy.data.meshes.new_from_object(e, preserve_all_data_layers=True, depsgraph=deps)
    loops = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", loops)
    if o.type == "MESH":
        # Generated coordinates stay those of the unmodified shape.
        mesh.use_auto_texspace = False
        mesh.texspace_location, mesh.texspace_size = o.data.texspace_location, o.data.texspace_size
    new = bpy.data.objects.new("bake", mesh)
    new.matrix_world = o.matrix_world
    bpy.context.scene.collection.objects.link(new)
    for x in bpy.context.selected_objects:
        x.select_set(False)
    bpy.context.view_layer.objects.active = new
    new.select_set(True)
    render = next((u.name for u in mesh.uv_layers if u.active_render), None)
    while len(mesh.uv_layers) > 7:
        mesh.uv_layers.remove(next(u for u in reversed(mesh.uv_layers) if u.name != render))
    layer = mesh.uv_layers.new(name="blood", do_init=False)
    mesh.uv_layers.active = layer
    if render:
        mesh.uv_layers[render].active_render = True
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.reveal()
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.004, area_weight=0.0, correct_aspect=True, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    area = sum(p.area for p in mesh.polygons) * abs(new.matrix_world.determinant()) ** (2 / 3)
    return new, hashlib.blake2b(loops.tobytes(), digest_size=16).hexdigest(), area


def shelves(sizes):
    """Places squares on pages, largest first: a page, x and y for each."""
    order, at = sorted(range(len(sizes)), key=lambda i: -sizes[i]), [None] * len(sizes)
    pages = []
    for i in order:
        s = sizes[i]
        for p, rows in enumerate(pages):
            row = next((r for r in rows if r[1] >= s and r[2] + s <= PAGE), None)
            if row is None and sum(r[1] for r in rows) + s <= PAGE:
                row = [sum(r[1] for r in rows), s, 0]
                rows.append(row)
            if row:
                break
        else:
            row = [0, s, 0]
            pages.append([row])
            p = len(pages) - 1
        at[i] = (p, row[2], row[0])
        row[2] += s
    return at


def bake(new, slots, name, image):
    bpy.context.scene.cycles.samples = 16 if any(s.noisy and name in s.linked for s in slots) else 1
    for x in bpy.context.selected_objects:
        x.select_set(False)
    new.select_set(True)
    bpy.context.view_layer.objects.active = new
    for s in slots:
        s.aim(name, image)
    bpy.ops.object.bake(type="EMIT", margin=EDGE, margin_type="EXTEND", use_clear=False)


def paired(linked):
    """The channels to read from pictures."""
    out = set(linked) - NUMBERS
    if "alpha" in out:
        out.add("color")
    return out | {"rough", "metal"} if out & {"rough", "metal"} else out


def average(new, slots, one, name, at):
    """What a channel comes to over the part of an object that has one slot's material."""
    image = bpy.data.images.new("average", PAGE, PAGE, alpha=False, float_buffer=True, is_data=True)
    image.generated_color = (-1.0, -1.0, -1.0, 1.0)
    others = [(s, s.linked.pop(name, None), s.fixed.get(name)) for s in slots if s is not one]
    for s, _, _ in others:
        s.fixed[name] = 1000.0
    bake(new, slots, name, image)
    for s, socket, was in others:
        if socket:
            s.linked[name] = socket
        s.fixed.pop(name)
        if was is not None:
            s.fixed[name] = was
    x, y, edge = at
    part = pixels(image)[y:y + edge, x:x + edge, 0]
    bpy.data.images.remove(image)
    part = part[(part >= 0) & (part < 100)]
    return float(part.mean()) if len(part) else BLANK[name]


def srgb(c):
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def pixels(image):
    out = np.empty(PAGE * PAGE * 4, np.float32)
    image.pixels.foreach_get(out)
    return np.nan_to_num(out).reshape(PAGE, PAGE, 4)


def main(job):
    names = [o["name"] for o in job["objects"]]
    with bpy.data.libraries.load(job["blend"]) as (there, here):
        here.objects = [n for n in there.objects if n in names]
    for name, path in job["painted"].items():
        i = bpy.data.images.get(name)
        if i:
            px = np.fromfile(path, np.float32)
            if len(px) == i.size[0] * i.size[1] * i.channels:
                i.pixels.foreach_set(px)
                i.update()
    scene = bpy.context.scene
    for o in list(scene.objects):
        bpy.data.objects.remove(o)
    objects = [o for o in here.objects if o]
    for o in objects:
        scene.collection.objects.link(o)
    scene.render.engine = "CYCLES"
    scene.cycles.device, scene.cycles.use_denoising = "CPU", False
    scene.cycles.use_adaptive_sampling = False
    scene.render.bake.use_selected_to_active = False
    scene.frame_set(job["frame"])
    deps = bpy.context.evaluated_depsgraph_get()
    shapes = [shape(o, deps) for o in objects]
    for o in objects:
        o.hide_render = True
    # Larger things get more pixels, within what one page holds.
    whole = max(sum(s[2] for s in shapes), 1e-12)
    edges = [int(min(PAGE, max(128, 2 ** round(np.log2(max(1.0, PAGE * 1.4 * (s[2] / whole) ** 0.5)))))) for s in shapes]
    at = shelves(edges)
    for page in range(max(p for p, _, _ in at) + 1):
        mine = [i for i in range(len(objects)) if at[i][0] == page]
        images, found, taken = {}, [], []
        for i in mine:
            o, (new, seal, _) = objects[i], shapes[i]
            _, x, y = at[i]
            layer = new.data.uv_layers["blood"].data
            uv = np.empty(len(layer) * 2, np.float32)
            layer.foreach_get("uv", uv)
            uv = (uv.reshape(-1, 2) * (edges[i] - 2 * EDGE) + (x + EDGE, y + EDGE)) / PAGE
            layer.foreach_set("uv", uv.astype(np.float32).ravel())
            if not new.material_slots:
                new.data.materials.append(None)
            slots = [Slot(s.material) for s in o.material_slots] or [Slot(None)]
            for k, s in enumerate(slots[: len(new.material_slots)]):
                new.material_slots[k].link = "DATA"
                new.material_slots[k].material = s.m
            for name in BLANK:
                # Channels that share a picture are made together, so that all of it is right for every slot.
                near = {"color": {"color", "alpha"}, "rough": {"rough", "metal"}, "metal": {"rough", "metal"}}.get(name, {name})
                if name in NUMBERS or not any(near & s.linked.keys() for s in slots):
                    continue
                if name not in images:
                    images[name] = bpy.data.images.new(f"{page} {name}", PAGE, PAGE, alpha=False, float_buffer=True, is_data=True)
                bake(new, slots, name, images[name])
            for name in NUMBERS:
                for s in slots:
                    if name in s.linked:
                        s.fixed[name] = average(new, slots, s, name, (x, y, edges[i]))
            taken.append((o.name, seal, uv.astype("<f4")))
            found.append([{"fixed": {k: v for k, v in s.fixed.items() if v is not None}, "linked": sorted(paired(s.linked))} for s in slots])
            for s in slots:
                bpy.data.materials.remove(s.m)
            new.hide_render = True
        folder = os.path.join(job["out"], f"page{page}")
        os.makedirs(folder + ".part", exist_ok=True)
        inside = lambda f: os.path.join(folder + ".part", f)
        top = {}

        def save(name, rgba):
            # Rounded up or down by chance, or a soft fade would come out as rings.
            (np.clip(rgba, 0, 1) * 255 + np.random.default_rng(1).random(rgba.shape, np.float32) * 0.999).astype(np.uint8).tofile(inside(name))
        read = {k: pixels(v) for k, v in images.items()}
        ones = np.ones((PAGE, PAGE), np.float32)
        if "color" in read or "alpha" in read:
            c = read.get("color", None)
            rgb = srgb(c[..., :3]) if c is not None else np.ones((PAGE, PAGE, 3), np.float32)
            save("color", np.dstack((rgb, read["alpha"][..., 0] if "alpha" in read else ones)))
        if "rough" in read or "metal" in read:
            save("surface", np.dstack((ones, read["rough"][..., 0] if "rough" in read else ones * 0.5, read["metal"][..., 0] if "metal" in read else ones * 0, ones)))
        if "normal" in read:
            n = read["normal"][..., :3]
            save("normal", np.dstack((np.where(n.sum(axis=2, keepdims=True) > 0.01, n, (0.5, 0.5, 1.0)), ones)))
        if "glow" in read:
            # The window takes no strength below 1.
            top["glow"] = float(max(read["glow"][..., :3].max(), 1.0))
            save("glow", np.dstack((srgb(read["glow"][..., :3] / top["glow"]), ones)))
        entries = []
        for (name, seal, uv), slots in zip(taken, found):
            key = f"uv{len(entries)}"
            uv.tofile(inside(key))
            entries.append({"name": name, "seal": seal, "uv": key, "slots": slots})
        with open(inside("page.json"), "w", encoding="utf-8") as f:
            json.dump({"objects": entries, "top": top, "size": PAGE}, f)
        os.replace(folder + ".part", folder)
        for v in images.values():
            bpy.data.images.remove(v)
        print("page", page, len(mine), "objects", sorted(images))


if __name__ == "__main__":
    with open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8") as f:
        main(json.load(f))
