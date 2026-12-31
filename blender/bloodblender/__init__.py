"""BloodBlender: opens a ray traced preview beside Blender, and sends it the scene as it changes.

Blender is the client. It looks for the window on this computer, connects by itself, and sends the
scene whole once, then only what changed. Coordinates stay Blender's own: Z up, metres.
"""
import atexit
import ctypes
import hashlib
import json
import os
import queue
import select
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time

import bpy
import numpy as np
from bpy.app.handlers import persistent

bl_info = {
    "name": "BloodBlender",
    "description": "Ray traced preview beside Blender, with .blood, video and EXE export",
    "author": "BloodBlender",
    "version": (0, 1, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > Blood",
    "category": "3D View",
}

HOST, PORT = "127.0.0.1", 9797
MAGIC = b"BB01"
HELLO, MESH, SCENE, IMAGE, DROP, VIEW, MOTION, SOUND = 1, 2, 3, 4, 5, 6, 8, 9
RECORD, AGAIN = 22, 23
TICK = 0.03
LARGEST_IMAGE = 2048
# How long nothing may have changed before materials are baked.
CALM = 1.0


class Link(threading.Thread):
    """Owns the socket. Blender's data is never touched here, only bytes."""

    def __init__(self):
        super().__init__(daemon=True)
        self.out = queue.Queue()
        self.heard = queue.Queue()
        self.connected = False
        self.fresh = False
        self.stop = False

    def send(self, kind, *parts):
        size = sum(len(p) for p in parts)
        self.out.put(b"".join((MAGIC, struct.pack("<II", kind, size), *parts)))

    def run(self):
        while not self.stop:
            try:
                with socket.create_connection((HOST, PORT), timeout=1.0) as s:
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    s.settimeout(None)
                    self.drain()
                    self.connected = self.fresh = True
                    self.talk(s)
            except OSError:
                pass
            self.connected = False
            time.sleep(0.5)

    def drain(self):
        # Changes for a window that has gone are no use to a new one, which gets everything.
        while not self.out.empty():
            self.out.get_nowait()

    def talk(self, s):
        waiting = b""
        while not self.stop:
            try:
                s.sendall(self.out.get(timeout=0.02))
                continue
            except queue.Empty:
                pass
            if not select.select([s], [], [], 0)[0]:
                continue
            got = s.recv(65536)
            if not got:
                return
            waiting += got
            while len(waiting) >= 12:
                kind, size = struct.unpack("<II", waiting[4:12])
                if waiting[:4] != MAGIC or len(waiting) < 12 + size:
                    break
                self.heard.put((kind, waiting[12:12 + size]))
                waiting = waiting[12 + size:]


class Sent:
    """What the window already has."""

    def __init__(self):
        self.meshes, self.images, self.scene, self.view = {}, {}, None, None


link, sent = None, Sent()
dirty_meshes, dirty_images, dirty_scene = set(), set(), True


# ── Reading Blender ──────────────────────────────────────────────────────────

def mesh_bytes(mesh, slots, own=None):
    """Loose triangles: a material slot each, then position, normal and uv at every corner. `own` replaces the uv."""
    mesh.calc_loop_triangles()
    n = len(mesh.loop_triangles)
    if n == 0:
        return None
    verts = np.empty(n * 3, np.int32)
    loops = np.empty(n * 3, np.int32)
    slot = np.empty(n, np.int32)
    mesh.loop_triangles.foreach_get("vertices", verts)
    mesh.loop_triangles.foreach_get("loops", loops)
    mesh.loop_triangles.foreach_get("material_index", slot)
    places = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", places)
    normals = np.empty(len(mesh.loops) * 3, np.float32)
    mesh.corner_normals.foreach_get("vector", normals)
    out = np.zeros((n * 3, 8), np.float32)
    out[:, 0:3] = places.reshape(-1, 3)[verts]
    out[:, 3:6] = normals.reshape(-1, 3)[loops]
    if own is not None:
        out[:, 6:8] = own[loops]
    elif mesh.uv_layers.active:
        uv = np.empty(len(mesh.loops) * 2, np.float32)
        mesh.uv_layers.active.data.foreach_get("uv", uv)
        out[:, 6:8] = uv.reshape(-1, 2)[loops]
    slot = np.clip(slot, 0, max(0, slots - 1)).astype(np.uint32)
    return struct.pack("<I", n), slot.tobytes(), np.nan_to_num(out).tobytes()


def source(socket_):
    """The node feeding a socket, through reroutes."""
    while socket_ and socket_.is_linked:
        node = socket_.links[0].from_node
        if node.type != "REROUTE":
            return node
        socket_ = node.inputs[0]
    return None


def image_of(socket_):
    node = source(socket_)
    if node and node.type == "NORMAL_MAP":
        node = source(node.inputs["Color"])
    return node.image if node and node.type == "TEX_IMAGE" else None


def send_image(image, use="color"):
    """Its name, once the window has its pixels; empty if there are none. `use` is color, data or sky."""
    if image is None or not image.has_data and not image.size[0]:
        return ""
    w, h = image.size
    if not w or not h:
        return ""
    key = (w, h, image.filepath, use)
    if sent.images.get(image.name) != key or image.name in dirty_images:
        dirty_images.discard(image.name)
        px = np.empty(w * h * image.channels, np.float32)
        image.pixels.foreach_get(px)
        px = px.reshape(h, w, image.channels)
        step = max(1, -(-max(w, h) // LARGEST_IMAGE))
        px = px[::step, ::step]
        rgba = np.ones((*px.shape[:2], 4), np.float32)
        rgba[..., :min(4, image.channels)] = px[..., :4]
        if image.channels == 1:
            rgba[..., 1] = rgba[..., 2] = rgba[..., 0]
        rgba = np.nan_to_num(rgba, posinf=64.0)
        if image.is_float and use == "sky":
            # Bright light in 8 bits: the root of the colour, and how strong it is in alpha.
            top = np.ceil(np.clip(rgba[..., :3].max(axis=2) / 64, 1 / 255, 1) * 255) / 255
            rgba[..., :3] = np.sqrt(np.clip(rgba[..., :3] / (top[..., None] * 64), 0, 1))
            rgba[..., 3] = top
        elif image.is_float and use == "color":
            c = np.clip(rgba[..., :3], 0, 1)
            rgba[..., :3] = np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)
        data = (np.clip(rgba, 0, 1) * 255 + 0.5).astype(np.uint8)
        name = image.name.encode()
        link.send(IMAGE, struct.pack("<I", len(name)), name, struct.pack("<II", data.shape[1], data.shape[0]), data.tobytes())
        sent.images[image.name] = key
    return image.name


def number(node, name, fallback):
    s = node.inputs.get(name)
    return float(s.default_value) if s else fallback


def find_principled(tree, seen=None):
    """The first Principled shader, in groups too."""
    seen = seen if seen is not None else set()
    if tree in seen:
        return None
    seen.add(tree)
    for n in tree.nodes:
        if n.type == "BSDF_PRINCIPLED":
            return n
    return next(filter(None, (find_principled(n.node_tree, seen) for n in tree.nodes if n.type == "GROUP" and n.node_tree)), None)


def material(m):
    out = {"name": m.name if m else "", "color": [0.8, 0.8, 0.8], "metallic": 0.0, "roughness": 0.5, "ior": 1.45,
           "transmission": 0.0, "alpha": 1.0, "emission": [0.0, 0.0, 0.0], "coat": 0.0, "coat_roughness": 0.03,
           "color_image": "", "alpha_image": "", "rough_image": "", "metal_image": "", "normal_image": "", "emission_image": ""}
    if m is None:
        return out
    out["color"] = list(m.diffuse_color[:3])
    out["metallic"], out["roughness"] = float(m.metallic), float(m.roughness)
    tree = m.node_tree
    if tree is None:
        return out
    top = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    n = source(top.inputs["Surface"]) if top else None
    if n and n.type == "EMISSION":
        k = number(n, "Strength", 1.0)
        out["color"] = [0.0, 0.0, 0.0]
        out["emission"] = [c * k for c in n.inputs["Color"].default_value[:3]]
        return out
    if n is None or n.type != "BSDF_PRINCIPLED":
        n = find_principled(tree)
    if n is None:
        return out
    out["color"] = list(n.inputs["Base Color"].default_value[:3])
    for key, name in (("metallic", "Metallic"), ("roughness", "Roughness"), ("ior", "IOR"), ("alpha", "Alpha"),
                      ("transmission", "Transmission Weight"), ("coat", "Coat Weight"), ("coat_roughness", "Coat Roughness")):
        out[key] = number(n, name, out[key])
    k = number(n, "Emission Strength", 0.0)
    out["emission"] = [c * k for c in n.inputs["Emission Color"].default_value[:3]]
    for key, name in (("color_image", "Base Color"), ("rough_image", "Roughness"), ("metal_image", "Metallic"),
                      ("normal_image", "Normal"), ("emission_image", "Emission Color")):
        out[key] = send_image(image_of(n.inputs.get(name)), "color" if key in {"color_image", "emission_image"} else "data")
    return out


# ── Baking ───────────────────────────────────────────────────────────────────
# The window reads a Principled or Emission shader with pictures plugged straight in. Anything else is turned
# into pictures by a second Blender, unseen, which runs bake.py. Until it is done the plain reading stands in.

def plain(m):
    """Whether the window can show the material as it is."""
    tree = m.node_tree if m else None
    if tree is None:
        return True
    top = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    n = source(top.inputs["Surface"]) if top else None
    if n is None:
        return True
    if n.type == "EMISSION":
        return not any(s.is_linked for s in n.inputs)
    if n.type != "BSDF_PRINCIPLED":
        return False
    straight = {"Base Color", "Roughness", "Metallic", "Normal", "Emission Color"}
    shows = straight | {"Alpha", "Transmission Weight", "Emission Strength", "IOR", "Coat Weight"}
    for s in n.inputs:
        if not s.is_linked or s.name not in shows:
            continue
        x = source(s)
        if s.name == "Normal" and x and x.type == "NORMAL_MAP":
            if x.space != "TANGENT" or x.uv_map or x.inputs["Strength"].is_linked or abs(x.inputs["Strength"].default_value - 1) > 0.01:
                return False
            x = source(x.inputs["Color"])
        if s.name not in straight or x is None or x.type != "TEX_IMAGE" or x.inputs["Vector"].is_linked or x.extension != "REPEAT" or x.projection != "FLAT":
            return False
    return True


def tell(x, into, seen):
    """Everything that decides how a node tree looks, fed to a hash."""
    if x in seen:
        return
    seen.add(x)
    say = lambda *v: into.update(repr(v).encode())
    for n in x.nodes:
        say(n.bl_idname, n.name, n.mute)
        for p in n.bl_rna.properties:
            if p.identifier in {"location", "location_absolute", "width", "height", "select", "dimensions", "label", "color", "show_options", "show_preview", "warning_propagation", "parent"}:
                continue
            v = getattr(n, p.identifier, None)
            if p.type in {"BOOLEAN", "INT", "FLOAT", "STRING", "ENUM"}:
                say(p.identifier, tuple(v) if getattr(p, "is_array", False) else v)
            elif isinstance(v, bpy.types.Image):
                say(v.name, tuple(v.size), v.filepath, v.colorspace_settings.name, edits.get(v.name, 0))
            elif isinstance(v, bpy.types.ColorRamp):
                say(v.interpolation, v.color_mode, [(e.position, tuple(e.color)) for e in v.elements])
            elif isinstance(v, bpy.types.CurveMapping):
                say([[(tuple(q.location), q.handle_type) for q in c.points] for c in v.curves])
            elif isinstance(v, bpy.types.Object):
                say(v.name)
        for s in n.inputs:
            if hasattr(s, "default_value") and not s.is_linked:
                v = s.default_value
                say(s.identifier, tuple(v) if hasattr(v, "__len__") and not isinstance(v, str) else v if isinstance(v, (int, float, str, bool)) else str(v))
        if n.type == "GROUP" and n.node_tree:
            say(n.node_tree.name)
            tell(n.node_tree, into, seen)
    for l in x.links:
        say(l.from_node.name, l.from_socket.identifier, l.to_node.name, l.to_socket.identifier, l.is_muted)


class Baker:
    """Which objects need their materials baked, the Blender that does it, and what it has made."""

    def __init__(self):
        for old in os.scandir(tempfile.gettempdir()):
            # Left by a Blender that was killed.
            if old.name.startswith("bloodblender-") and old.is_dir() and time.time() - old.stat().st_mtime > 86400:
                shutil.rmtree(old.path, ignore_errors=True)
        self.root = tempfile.mkdtemp(prefix="bloodblender-")
        # Blender does not switch add-ons off when it closes.
        atexit.register(self.close)
        self.done, self.wanted, self.failed = {}, {}, {}
        self.kinds, self.process, self.folder, self.asked = {}, None, "", {}
        self.pages, self.runs, self.since = {}, 0, time.monotonic()

    def kind(self, m):
        """`None` for a material that needs no baking, or a seal of its nodes."""
        if m is None:
            return None
        m = m.original
        if m.name not in self.kinds:
            if plain(m):
                self.kinds[m.name] = None
            else:
                h = hashlib.blake2b(digest_size=16)
                tell(m.node_tree, h, set())
                self.kinds[m.name] = h.hexdigest()
        return self.kinds[m.name]

    def find(self, o):
        """What was baked for an object, if it needed any. Asks for it, or for a newer one, if need be."""
        slots = [s.material for s in o.material_slots]
        kinds = [self.kind(m) for m in slots]
        name = o.original.name
        if not any(kinds):
            self.wanted.pop(name, None)
            self.done.pop(name, None)
            return None
        key = (tuple(k or m and m.name for k, m in zip(kinds, slots)), shapes.get(name, 0))
        have = self.done.get(name)
        if have and have["key"] == key:
            self.wanted.pop(name, None)
        elif self.failed.get(name) != key:
            self.wanted[name] = key
        # An older look is nearer the truth than the plain reading, as long as the shape is the same.
        return have if have and have["key"][1] == key[1] else None

    def step(self):
        """Starts the other Blender once all is calm, and takes in what it has finished. True if anything came."""
        if self.process:
            over, came = self.process.poll() is not None, False
            while os.path.isdir(os.path.join(self.folder, f"page{self.taken}")):
                self.take(os.path.join(self.folder, f"page{self.taken}"))
                self.taken += 1
                came = True
            if over:
                self.process = None
                for name, key in self.asked.items():
                    if name in self.wanted and self.wanted[name] == key:
                        self.failed[name] = key
                        del self.wanted[name]
                        print("BloodBlender: could not bake", name, "see", os.path.join(self.folder, "log.txt"))
                self.asked = {}
            return came
        playing = any(w.screen.is_animation_playing for w in bpy.context.window_manager.windows)
        if self.wanted and not playing and time.monotonic() - self.since > CALM:
            self.start()
        return False

    def start(self):
        objects = [o for o in (bpy.data.objects.get(n) for n in self.wanted) if o and o.mode in {"OBJECT", "TEXTURE_PAINT"}]
        self.wanted = {o.name: self.wanted[o.name] for o in objects}
        if not objects:
            return
        self.runs += 1
        self.folder, self.taken, self.asked = os.path.join(self.root, str(self.runs)), 0, dict(self.wanted)
        os.makedirs(self.folder)
        # What is painted but not saved is only in memory.
        painted = {}
        for i in bpy.data.images:
            if i.is_dirty and i.users and i.size[0] and i.source in {"GENERATED", "FILE"}:
                px = np.empty(i.size[0] * i.size[1] * i.channels, np.float32)
                i.pixels.foreach_get(px)
                painted[i.name] = os.path.join(self.folder, f"image{len(painted)}")
                px.tofile(painted[i.name])
        blend = os.path.join(self.folder, "objects.blend")
        bpy.data.libraries.write(blend, set(objects), path_remap="ABSOLUTE")
        job = os.path.join(self.folder, "job.json")
        with open(job, "w", encoding="utf-8") as f:
            json.dump({"blend": blend, "out": self.folder, "frame": bpy.context.scene.frame_current, "objects": [{"name": o.name} for o in objects], "painted": painted}, f)
        with open(os.path.join(self.folder, "log.txt"), "wb") as log:
            # No window, and never in the way of the open Blender.
            self.process = subprocess.Popen([bpy.app.binary_path, "-b", "--factory-startup", "--python-exit-code", "3", "--python", os.path.join(HERE, "bake.py"), "--", job],
                                            stdout=log, stderr=log, stdin=subprocess.DEVNULL, creationflags=0x08004000 if os.name == "nt" else 0)

    def take(self, folder):
        with open(os.path.join(folder, "page.json"), encoding="utf-8") as f:
            page = json.load(f)
        label = f"bake {self.runs} {self.taken} "
        for kind in ("color", "surface", "normal", "glow"):
            if os.path.exists(os.path.join(folder, kind)):
                self.pages[label + kind] = (os.path.join(folder, kind), page["size"])
        for e in page["objects"]:
            if e["name"] in self.asked:
                uv = np.fromfile(os.path.join(folder, e["uv"]), "<f4").reshape(-1, 2)
                self.done[e["name"]] = {"key": self.asked[e["name"]], "seal": e["seal"], "uv": uv, "slots": e["slots"], "label": label, "glow": page["top"].get("glow", 1.0), "id": f"{label}{e['name']}"}
                self.wanted.pop(e["name"], None)

    def send(self, name):
        """A page's picture, once the window lacks it."""
        if name in self.pages and name not in sent.images:
            path, size = self.pages[name]
            text = name.encode()
            with open(path, "rb") as f:
                link.send(IMAGE, struct.pack("<I", len(text)), text, struct.pack("<II", size, size), f.read())
            sent.images[name] = True
        return name if name in self.pages else ""

    def material(self, m, have, k):
        """A slot of a baked object: numbers where they are the same all over, pictures elsewhere."""
        out = material(m)
        if k >= len(have["slots"]):
            return out
        fixed, linked = have["slots"][k]["fixed"], have["slots"][k]["linked"]
        pick = lambda name, kind: self.send(have["label"] + kind) if name in linked else ""
        out["name"] = f"{out['name']} | {have['id']}"
        out["color"], out["emission"] = fixed.get("color", [1.0] * 3), fixed.get("glow", [have["glow"]] * 3)
        out["roughness"], out["metallic"], out["alpha"] = fixed.get("rough", 0.5), fixed.get("metal", 0.0), fixed.get("alpha", 1.0)
        out["transmission"], out["coat"], out["coat_roughness"] = fixed.get("clear", 0.0), fixed.get("coat", 0.0), fixed.get("coat_rough", 0.03)
        out["color_image"], out["alpha_image"] = pick("color", "color"), pick("alpha", "color")
        out["rough_image"], out["metal_image"] = pick("rough", "surface"), pick("metal", "surface")
        out["normal_image"], out["emission_image"] = pick("normal", "normal"), pick("glow", "glow")
        return out

    def close(self):
        if self.process:
            self.process.kill()
            self.process.wait()
        shutil.rmtree(self.root, ignore_errors=True)
        atexit.unregister(self.close)


HERE = os.path.dirname(os.path.abspath(__file__))
baker = None
# How often each painted picture and each object's shape has changed.
edits, shapes = {}, {}


def rows(m):
    return [float(m[r][c]) for r in range(3) for c in range(4)]


def light(o, matrix):
    d = o.data
    spot = d.type == "SPOT"
    wide = float(getattr(d, "size", 0.0)) if d.type == "AREA" else 0.0
    tall = float(d.size_y) if d.type == "AREA" and d.shape in {"RECTANGLE", "ELLIPSE"} else wide
    return {"name": o.name, "kind": d.type, "matrix": rows(matrix), "color": list(d.color), "power": float(d.energy),
            "radius": float(d.angle) * 0.5 if d.type == "SUN" else float(getattr(d, "shadow_soft_size", 0.0)),
            "wide": wide, "tall": tall, "cone": float(d.spot_size) if spot else 0.0, "blend": float(d.spot_blend) if spot else 0.0}


def world(scene):
    w = scene.world
    out = {"color": [0.05, 0.05, 0.05], "strength": 1.0, "image": "", "hdr": False, "seen": []}
    if w is None:
        return out
    out["color"] = list(w.color)
    tree = w.node_tree
    top = next((x for x in tree.nodes if x.type == "OUTPUT_WORLD" and x.is_active_output), None) if tree else None
    n = source(top.inputs["Surface"]) if top else None
    if n and n.type == "MIX_SHADER":
        # One sky to light the scene and another behind it, told apart by the Light Path node.
        path, a, b = source(n.inputs[0]), source(n.inputs[1]), source(n.inputs[2])
        if path and path.type == "LIGHT_PATH" and b and b.type == "BACKGROUND" and not b.inputs["Color"].is_linked:
            k = number(b, "Strength", 1.0)
            out["seen"] = [c * k for c in b.inputs["Color"].default_value[:3]]
        n = a if a and a.type == "BACKGROUND" else b
    if n and n.type == "BACKGROUND":
        out["color"], out["strength"] = list(n.inputs["Color"].default_value[:3]), number(n, "Strength", 1.0)
        env = source(n.inputs["Color"])
        if env and env.type == "TEX_ENVIRONMENT":
            out["image"] = send_image(env.image, "sky")
            out["hdr"] = bool(out["image"] and env.image.is_float)
    return out


def cameras():
    """Every camera in the file, by name, hidden ones and those of other scenes too."""
    return sorted((o for o in bpy.data.objects if o.type == "CAMERA" and o.users_scene), key=lambda o: o.name)


def camera(o, deps):
    """One camera as it stands now, with its animation and constraints done."""
    o = o.evaluated_get(deps)
    d = o.data
    focus = (d.dof.focus_object.matrix_world.translation - o.matrix_world.translation).length if d.dof.focus_object else d.dof.focus_distance
    return {"name": o.name, "matrix": rows(o.matrix_world), "fov": float(d.angle), "focus": float(focus),
            "fstop": float(d.dof.aperture_fstop) if d.dof.use_dof else 0.0, "lens": float(d.lens)}


def view():
    """Where the first 3D view is looking from, for the window's follow switch."""
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                r = area.spaces.active.region_3d
                return {"matrix": rows(r.view_matrix.inverted()), "lens": float(area.spaces.active.lens), "distance": float(r.view_distance)}
    return None


def mesh_key(o):
    """Objects that share plain mesh data share one copy; a modified one has its own."""
    base = o.original
    own = base.type != "MESH" or len(base.modifiers) or base.mode == "EDIT" or base.data.shape_keys
    return f"o:{base.name}" if own else f"m:{base.data.name}"


# ── Sending ──────────────────────────────────────────────────────────────────

def push():
    """Sends whatever differs from what the window has."""
    global dirty_scene
    again = False
    deps = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    mats, index, objects, lights, live = [], {}, [], [], set()

    def slot(m):
        name = m.name if m else ""
        if name not in index:
            index[name] = len(mats)
            mats.append(material(m))
        return index[name]

    for inst in deps.object_instances:
        o = inst.object
        if not inst.show_self:
            continue
        if o.type == "LIGHT":
            lights.append(light(o, inst.matrix_world))
            continue
        if o.type not in {"MESH", "CURVE", "SURFACE", "FONT", "META"}:
            continue
        have = baker.find(o)
        key = f"b:{have['id']}" if have else mesh_key(o)
        if have:
            used = []
            for k, s in enumerate(o.material_slots):
                name = (have["id"], k)
                if name not in index:
                    index[name] = len(mats)
                    mats.append(baker.material(s.material, have, k))
                used.append(index[name])
        else:
            used = [slot(s.material) for s in o.material_slots] or [slot(None)]
        if key not in live and (key not in sent.meshes or key in dirty_meshes):
            mesh = o.to_mesh()
            own = None
            if have and mesh:
                loops = np.empty(len(mesh.loops), np.int32)
                mesh.loops.foreach_get("vertex_index", loops)
                if hashlib.blake2b(loops.tobytes(), digest_size=16).hexdigest() == have["seal"]:
                    own = have["uv"]
                else:
                    # The other Blender got another shape, so its pictures would not fit.
                    baker.failed[o.original.name] = have["key"]
                    del baker.done[o.original.name]
                    changed_scene()
                    again = True
            parts = mesh_bytes(mesh, len(used), own) if mesh else None
            o.to_mesh_clear()
            if parts is None:
                continue
            seal = hashlib.blake2b(b"".join(parts), digest_size=16).digest()
            if sent.meshes.get(key) != seal:
                name = key.encode()
                link.send(MESH, struct.pack("<I", len(name)), name, *parts)
                sent.meshes[key] = seal
        live.add(key)
        objects.append({"name": o.original.name, "mesh": key, "matrix": rows(inst.matrix_world), "materials": used})
    dirty_meshes.clear()
    dirty_scene = again
    for key in [k for k in sent.meshes if k not in live]:
        link.send(DROP, key.encode())
        del sent.meshes[key]
    text = json.dumps({"name": scene.name, "objects": objects, "materials": mats, "lights": lights, "world": world(scene), "cameras": [camera(o, deps) for o in cameras()], "active": scene.camera.name if scene.camera else "",
                       "output": [int(v * scene.render.resolution_percentage / 100) for v in (scene.render.resolution_x, scene.render.resolution_y)]})
    if text != sent.scene:
        link.send(SCENE, text.encode())
        sent.scene = text


BENDERS = {"ARMATURE", "CLOTH", "CORRECTIVE_SMOOTH", "CURVE", "HOOK", "LATTICE", "MESH_DEFORM", "SHRINKWRAP", "SIMPLE_DEFORM", "SOFT_BODY", "SURFACE_DEFORM", "WAVE", "WARP"}


def sound():
    """All that is heard along the timeline, as a FLAC file; empty if nothing is."""
    scene = bpy.context.scene
    strips = scene.sequence_editor and any(s.type == "SOUND" and not s.mute for s in scene.sequence_editor.strips_all)
    if not strips and not any(o.type == "SPEAKER" and o.data.sound and not o.data.muted for o in scene.objects):
        return b""
    path = os.path.join(baker.root, "sound.flac")
    try:
        bpy.ops.sound.mixdown(filepath=path, check_existing=False, container="FLAC", codec="FLAC", format="S24", mixrate=48000)
        with open(path, "rb") as f:
            return f.read()
    except (RuntimeError, OSError) as e:
        print("BloodBlender: no sound,", e)
        return b""


def record():
    """Plays the timeline through and sends it: places, glows, and the meshes that bend."""
    scene, deps = bpy.context.scene, bpy.context.evaluated_depsgraph_get()
    was, first, last = scene.frame_current, scene.frame_start, scene.frame_end
    bends = {mesh_key(o): o for o in scene.objects if o.type == "MESH" and o.visible_get()
             and (o.data.shape_keys or any(m.type in BENDERS and m.show_viewport for m in o.modifiers))}
    names, mats, places, glows, extras, shapes, corners = None, None, [], [], [], {k: [] for k in bends}, {}
    lamps = [o["name"] for o in json.loads(sent.scene)["lights"]] if sent.scene else []
    eyes, active = cameras(), []
    try:
        for f in range(first, last + 1):
            scene.frame_set(f)
            here = {i.object.original.name: np.array(rows(i.matrix_world), np.float32) for i in deps.object_instances if i.show_self}
            if names is None:
                names = [o["name"] for o in json.loads(sent.scene)["objects"]] if sent.scene else list(here)
                mats = [m.name for m in bpy.data.materials if m.users and m.node_tree]
                before = [here.get(n, np.array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0], np.float32)) for n in names]
            # An object that is hidden for a while is shrunk to nothing where it was.
            before = [here[n] if n in here else b * np.float32(0) + b * np.array([0, 0, 0, 1] * 3, np.float32) for n, b in zip(names, before)]
            places.append(np.stack(before))
            row = [[*e["matrix"], e["fov"], e["focus"], e["fstop"], e["lens"]] for e in (camera(o, deps) for o in eyes)]
            # Markers can switch cameras on the way.
            active.append(eyes.index(scene.camera) if scene.camera in eyes else -1)
            lit = {i.object.original.name: light(i.object, i.matrix_world) for i in deps.object_instances if i.object.type == "LIGHT"}
            dark = {"matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0], "power": 0.0, "color": [0, 0, 0]}
            extras.append(row + [[*x["matrix"], x["power"], *x["color"]] for x in (lit.get(n, dark) for n in lamps)])
            glows.append([material(bpy.data.materials[n])["emission"] for n in mats])
            for key, o in bends.items():
                e = o.evaluated_get(deps)
                m = e.to_mesh()
                co = np.empty(len(m.vertices) * 3, np.float32)
                m.vertices.foreach_get("co", co)
                if key not in corners:
                    m.calc_loop_triangles()
                    corners[key] = np.empty(len(m.loop_triangles) * 3, np.int32)
                    m.loop_triangles.foreach_get("vertices", corners[key])
                shapes[key].append(co.reshape(-1, 3))
                e.to_mesh_clear()
    finally:
        scene.frame_set(was)
    # A mesh whose vertex count changes on the way cannot be bent; it keeps its shape.
    good = [k for k in bends if len({len(c) for c in shapes[k]}) == 1 and len(shapes[k][0])]
    same = lambda x: all(np.array_equal(x[0], y) for y in x[1:])
    still = same(places) and same(glows) and same(extras) and len(set(active)) == 1 and all(same(shapes[k]) for k in good)
    head = json.dumps({"cameras": [o.name for o in eyes], "active": active, "lights": lamps, "still": still, "fps": scene.render.fps / scene.render.fps_base, "first": first, "frames": len(places), "objects": names, "materials": mats,
                       "marks": [{"name": m.name, "frame": m.frame} for m in sorted(scene.timeline_markers, key=lambda m: m.frame) if first <= m.frame <= last],
                       "bends": [{"mesh": k, "verts": len(shapes[k][0]), "corners": len(corners[k])} for k in good]}).encode()
    parts = [struct.pack("<I", len(head)), head, np.stack(places).astype("<f4").tobytes(), np.array(glows, "<f4").tobytes(), np.array(extras, "<f4").tobytes()]
    for k in good:
        all_ = np.stack(shapes[k])
        lo = all_.min(axis=(0, 1))
        size = np.maximum(all_.max(axis=(0, 1)) - lo, 1e-9)
        data = np.round((all_ - lo) / size * 65535).astype("<u2").tobytes()
        parts += [corners[k].astype("<u4").tobytes(), lo.astype("<f4").tobytes(), size.astype("<f4").tobytes(), data, b"\0" * (-len(data) % 4)]
    # The window starts on the timeline, so the sound goes first.
    link.send(SOUND, sound())
    link.send(MOTION, *parts)


def hear(kind, data):
    if kind == RECORD:
        record()
        return
    if kind == AGAIN:
        sent.scene = None
        dirty_meshes.update(sent.meshes)
        sent.meshes = {k: b"" for k in sent.meshes}
        changed_scene()
        return


def tick():
    global sent, dirty_scene
    if link is None:
        return None
    try:
        while not link.heard.empty():
            hear(*link.heard.get_nowait())
        if link.connected:
            if link.fresh:
                link.fresh, sent, dirty_scene = False, Sent(), True
                link.send(HELLO, json.dumps({"app": "Blender", "version": bpy.app.version_string, "file": bpy.data.filepath}).encode())
            if baker.step():
                dirty_scene = True
            if dirty_scene or dirty_meshes:
                push()
            v = view()
            if v and v != sent.view:
                link.send(VIEW, json.dumps(v).encode())
                sent.view = v
    except Exception as e:  # A timer that raises is dropped by Blender, and the link would go quiet.
        print("BloodBlender:", repr(e))
        dirty_scene = False
        dirty_meshes.clear()
    return TICK


def changed_scene():
    global dirty_scene
    dirty_scene = True


@persistent
def changed(scene, deps):
    global dirty_scene
    if deps.updates and baker:
        baker.since = time.monotonic()
    for u in deps.updates:
        dirty_scene = True
        if isinstance(u.id, (bpy.types.Material, bpy.types.NodeTree, bpy.types.Image)) and baker:
            baker.kinds.clear()
        if u.is_updated_geometry:
            if isinstance(u.id, bpy.types.Object):
                dirty_meshes.add(mesh_key(u.id))
                name = u.id.original.name
                shapes[name] = shapes.get(name, 0) + 1
                if baker and name in baker.done:
                    dirty_meshes.add(f"b:{baker.done[name]['id']}")
            elif isinstance(u.id, bpy.types.Mesh):
                dirty_meshes.add(f"m:{u.id.original.name}")
        if isinstance(u.id, bpy.types.Image):
            dirty_images.add(u.id.original.name)
            edits[u.id.original.name] = edits.get(u.id.original.name, 0) + 1


def fresh_baker():
    global baker
    if baker:
        baker.close()
    baker = Baker()
    shapes.clear()
    edits.clear()


@persistent
def loaded(*_):
    global sent, dirty_scene
    sent, dirty_scene = Sent(), True
    dirty_meshes.clear()
    fresh_baker()


# ── The window ───────────────────────────────────────────────────────────────

PROGRAM = os.path.join(HERE, "BloodBlender.exe")
# The share of the screen that Blender keeps.
SHARE = 0.62


def windows_of(pid):
    """The top windows of a process that are shown, or are the preview waiting to be."""
    user, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def look(handle, _):
        owner = ctypes.c_ulong()
        user.GetWindowThreadProcessId(ctypes.c_void_p(handle), ctypes.byref(owner))
        if owner.value == pid:
            title = ctypes.create_unicode_buffer(64)
            user.GetWindowTextW(ctypes.c_void_p(handle), title, 64)
            if user.IsWindowVisible(ctypes.c_void_p(handle)) or title.value == "BloodBlender":
                found.append(handle)
        return True

    user.EnumWindows(look, None)
    return found


def frame(handle):
    """A window's place, and how much wider Windows makes it than it looks, on each side."""
    r, seen = (ctypes.c_long * 4)(), (ctypes.c_long * 4)()
    ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(handle), r)
    ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(handle), 9, seen, 16)
    return list(r), [seen[0] - r[0], seen[1] - r[1], r[2] - seen[2], r[3] - seen[3]]


def move(handle, left, top, right, bottom):
    """Puts a window's visible edges there, without bringing it forward."""
    extra = frame(handle)[1]
    ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(handle), None, left - extra[0], top - extra[1],
                                      right - left + extra[0] + extra[2], bottom - top + extra[1] + extra[3], 0x0014)


def side_by_side(pid, tries=[0]):
    """Blender on the left and the preview on the right of the screen Blender is on. Waits for the preview."""
    user = ctypes.windll.user32
    user.MonitorFromWindow.restype = ctypes.c_void_p
    mine = max(windows_of(os.getpid()), key=lambda h: (lambda r: (r[2] - r[0]) * (r[3] - r[1]))(frame(h)[0]), default=None)
    other = next(iter(windows_of(pid)), None)
    if other is None or mine is None:
        tries[0] += 1
        return 0.2 if tries[0] < 100 else None
    tries[0] = 0

    class Info(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("all", ctypes.c_long * 4), ("work", ctypes.c_long * 4), ("flags", ctypes.c_ulong)]
    info = Info()
    info.size = ctypes.sizeof(Info)
    user.GetMonitorInfoW(ctypes.c_void_p(user.MonitorFromWindow(ctypes.c_void_p(mine), 2)), ctypes.byref(info))
    left, top, right, bottom = info.work
    middle = left + int((right - left) * SHARE)
    if user.IsZoomed(ctypes.c_void_p(mine)):
        user.ShowWindow(ctypes.c_void_p(mine), 4)  # Not maximised any more, and not brought forward.
    move(mine, left, top, middle, bottom)
    move(other, middle, top, right, bottom)
    user.ShowWindow(ctypes.c_void_p(other), 8)  # Shown where it stands, without taking the keyboard.
    move(other, middle, top, right, bottom)  # Its borders are only known once it shows.
    return None


class BLOOD_OT_preview(bpy.types.Operator):
    bl_idname = "blood.preview"
    bl_label = "Open preview"
    bl_description = "Open the ray traced preview and put it beside Blender"
    running = None

    @classmethod
    def poll(cls, _):
        return os.name == "nt" and os.path.exists(PROGRAM)

    def execute(self, _):
        cls = BLOOD_OT_preview
        if cls.running is None or cls.running.poll() is not None:
            cls.running = subprocess.Popen([PROGRAM, "--beside"], cwd=os.path.expanduser("~"))
        bpy.app.timers.register(lambda: side_by_side(cls.running.pid), first_interval=0.3)
        return {"FINISHED"}


class BLOOD_PT_link(bpy.types.Panel):
    bl_label = "BloodBlender"
    bl_space_type, bl_region_type, bl_category = "VIEW_3D", "UI", "Blood"

    def draw(self, _):
        on = link is not None and link.connected
        self.layout.operator("blood.preview", icon="WINDOW", text="Put beside Blender" if on else "Open preview")
        self.layout.label(text="Connected" if on else "Preview is not open", icon="LINKED" if on else "UNLINKED")
        if on and baker and (baker.process or baker.wanted):
            self.layout.label(text=f"Baking materials: {max(len(baker.wanted), 1)} left", icon="MATERIAL")


def register():
    global link
    bpy.utils.register_class(BLOOD_OT_preview)
    bpy.utils.register_class(BLOOD_PT_link)
    bpy.app.handlers.depsgraph_update_post.append(changed)
    bpy.app.handlers.load_post.append(loaded)
    fresh_baker()
    link = Link()
    link.start()
    bpy.app.timers.register(tick, persistent=True)


def unregister():
    global link, baker
    if link:
        link.stop = True
    link = None
    if baker:
        baker.close()
    baker = None
    bpy.app.handlers.depsgraph_update_post.remove(changed)
    bpy.app.handlers.load_post.remove(loaded)
    bpy.utils.unregister_class(BLOOD_PT_link)
    bpy.utils.unregister_class(BLOOD_OT_preview)
