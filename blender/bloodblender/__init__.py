"""BloodBlender: opens a ray traced preview beside Blender, and sends it the scene as it changes.

Blender is the client. It looks for the window on this computer, connects by itself, and sends the
scene whole once, then only what changed. Coordinates stay Blender's own: Z up, metres.
"""
import atexit
import ctypes
import hashlib
import importlib
import json
import math
import os
import queue
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

import bpy
import gpu
import numpy as np
from bpy.app.handlers import persistent
from bpy_extras.view3d_utils import location_3d_to_region_2d
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

# After an update the old parts are still in memory. A part that is new has nothing to be read again.
for _part in ("film", "grip", "sims", "foley", "mist", "strands", "welcome", "night", "ai", "recipe"):
    if f"{__name__}.{_part}" in sys.modules:
        importlib.reload(sys.modules[f"{__name__}.{_part}"])
from . import ai, film, foley, grip, mist, night, recipe, sims, strands, welcome

bl_info = {
    "name": "BloodBlender",
    "description": "Ray traced preview beside Blender, with .blood, video and EXE export",
    "author": "BloodBlender",
    "version": (1, 2, 9),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > Blood",
    "category": "3D View",
}

HOST, PORT = "127.0.0.1", 9797
MAGIC = b"BB01"
HELLO, MESH, SCENE, IMAGE, DROP, VIEW, MOTION, SOUND, MIST, MISTS = 1, 2, 3, 4, 5, 6, 8, 9, 11, 12
RECORD, AGAIN, EDIT, PICK, MASTER, UNDO, REDO, CAMERA, LOOK, PICTURE, FOCUS = 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32
# What belongs to a frame of the timeline is kept by the window under its number, shown again by that alone, or forgotten.
KEEP, SHOW, FORGET = 14, 16, 17
KEPT = 0xFFFFFFFF
RECIPE, HAND_CODE = 33, 13  # A scene that an AI wrote, and what a hand changed in it, as code.
WANT = 10  # Asks the window for the picture it shows.
TICK = 0.03
LARGEST_IMAGE = 2048
LARGEST_SKY = 8192  # Stars are small.


def nine_bits(c):
    """Light of any strength in four bytes: nine bits for each colour, and five for the strength they share."""
    c = np.clip(c, 0, 65408)
    _, e = np.frexp(c.max(axis=2))
    e = np.clip(e, -15, 16)
    q = np.minimum(np.ldexp(c, (9 - e)[..., None]) + 0.5, 511).astype(np.uint32)
    return q[..., 0] | q[..., 1] << 9 | q[..., 2] << 18 | (e + 15).astype(np.uint32) << 27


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
        self.parcel, self.weight, self.total = [], 0, 0

    def send(self, kind, *parts):
        """Puts a message into the parcel. What belongs to one frame goes out as one, as each handing over to the other thread
        costs Blender some milliseconds."""
        size = sum(len(p) for p in parts)
        self.parcel += (MAGIC, struct.pack("<II", kind, size), *parts)
        self.weight += size
        self.total += size
        if self.weight > 8_000_000:
            self.flush()

    def flush(self):
        if self.parcel:
            self.out.put(b"".join(self.parcel))
            self.parcel, self.weight = [], 0

    def run(self):
        while not self.stop:
            try:
                with socket.create_connection((HOST, PORT), timeout=1.0) as s:
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    s.settimeout(None)
                    self.drain()
                    self.parcel, self.weight = [], 0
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
            # What the window says is read between any two messages: while a timeline runs there is always one more to send.
            try:
                s.sendall(self.out.get(timeout=0.001 if waiting else 0.02))
            except queue.Empty:
                pass
            if not select.select([s], [], [], 0)[0]:
                continue
            got = s.recv(1 << 20)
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
        self.thin = {}  # Hair that is shown with fewer strands.
        self.mats = {}  # Each material as it was read last.
        self.panes = None  # What the panes show, which is not asked for again while the timeline runs.
        self.mists = {}  # For each volume what decided its look, its file first, and whether there was anything in it.


link, sent = None, Sent()
dirty_meshes, dirty_images, dirty_scene = set(), set(), True
# Goes up when a material may look different.
looks = 0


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
        step = max(1, -(-max(w, h) // (LARGEST_SKY if use == "sky" else LARGEST_IMAGE)))
        px = px[::step, ::step]
        rgba = np.ones((*px.shape[:2], 4), np.float32)
        rgba[..., :min(4, image.channels)] = px[..., :4]
        if image.channels == 1:
            rgba[..., 1] = rgba[..., 2] = rgba[..., 0]
        rgba = np.nan_to_num(rgba, posinf=64.0)
        if use == "sky":
            c = rgba[..., :3]
            data = nine_bits(c if image.is_float else np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4))
        elif image.is_float and use == "color":
            c = np.clip(rgba[..., :3], 0, 1)
            rgba[..., :3] = np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)
        if use != "sky":
            data = (np.clip(rgba, 0, 1) * 255 + 0.5).astype(np.uint8)
        name = image.name.encode()
        if use == "sky":
            # The window lets go of a sky that is no longer up, so an older one that comes back is sent again.
            for old in [i for i, was in sent.images.items() if was[3] == "sky"]:
                del sent.images[old]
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


# Shaders with no shine of their own.
MATTE = {"BSDF_DIFFUSE", "BSDF_TRANSLUCENT", "SUBSURFACE_SCATTERING", "BSDF_SHEEN"}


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
        out["color"], out["ior"] = [0.0, 0.0, 0.0], 1.0
        out["emission"] = [c * k for c in n.inputs["Color"].default_value[:3]]
        return out
    if n and n.type in {"BSDF_HAIR_PRINCIPLED", "BSDF_HAIR"}:
        out["color"], out["roughness"] = strands.colour(n), number(n, "Roughness", 0.4) if n.type == "BSDF_HAIR_PRINCIPLED" else 0.4
        return out
    if n and n.type in MATTE:
        out["ior"] = 1.0
        return out
    if n and n.type in {"BSDF_GLASS", "BSDF_REFRACTION"}:
        out["ior"] = number(n, "IOR", 1.45)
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
        # The steps of a timeline that plays are no edits, so that goes on meanwhile.
        if self.wanted and time.monotonic() - self.since > CALM:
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
            sent.images[name] = (0, 0, "", "baked")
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
            out["hdr"] = bool(out["image"])
    return out


def cameras():
    """Every camera in the file, by name, hidden ones and those of other scenes too."""
    return sorted((o for o in bpy.data.objects if o.type == "CAMERA" and o.users_scene), key=lambda o: o.name)


def camera(o, deps):
    """One camera as it stands now, with its animation and constraints done."""
    o = o.evaluated_get(deps)
    d = o.data
    focus = (d.dof.focus_object.matrix_world.translation - o.matrix_world.translation).length if d.dof.focus_object else d.dof.focus_distance
    # Blender's own frame, with sensor, fit, shift and the shape of the pixels in it. In parts of the lens' angle,
    # so that it still fits when that is animated.
    ur, lr, _, ul = d.view_frame(scene=bpy.context.scene)
    flat = d.type == "ORTHO"
    k = 1.0 if flat else max(abs(ur.z), 1e-9) * math.tan(d.angle / 2)
    high = (ur.y - lr.y) / 2
    return {"high": high / k, "wide": (ur.x - ul.x) / 2 / max(high, 1e-9), "cx": (ur.x + ul.x) / 2 / k, "cy": (ur.y + lr.y) / 2 / k, "flat": flat,
            "name": o.name, "matrix": rows(o.matrix_world), "fov": float(d.angle), "focus": float(focus),
            "fstop": float(d.dof.aperture_fstop) if d.dof.use_dof else 0.0, "lens": float(d.lens)}


# Pixeloid Sans, under the SIL Open Font License 1.1 (see NOTICES.txt), on its own grid: how wide a letter is with the gap after
# it, then its seven rows. `vendor/pixeloid/letters.py` reads them off the font.
LETTERS = {
    " ": (3, 0, 0, 0, 0, 0, 0, 0),
    ":": (2, 0, 0, 2, 0, 0, 0, 2),
    "A": (6, 8, 20, 20, 34, 62, 34, 34),
    "B": (6, 60, 34, 34, 60, 34, 34, 60),
    "C": (6, 28, 34, 32, 32, 32, 34, 28),
    "D": (6, 56, 36, 34, 34, 34, 36, 56),
    "E": (6, 62, 32, 32, 60, 32, 32, 62),
    "I": (4, 14, 4, 4, 4, 4, 4, 14),
    "L": (6, 32, 32, 32, 32, 32, 32, 62),
    "N": (7, 98, 82, 82, 74, 74, 70, 66),
    "O": (6, 28, 34, 34, 34, 34, 34, 28),
    "R": (6, 60, 34, 34, 60, 40, 36, 34),
    "T": (6, 62, 8, 8, 8, 8, 8, 8),
    "V": (6, 34, 34, 34, 20, 20, 8, 8),
    "W": (8, 130, 146, 146, 170, 170, 68, 68),
}


def pixels_of(text, x, y, size):
    """Squares, as triangles, for a line of text that ends at `x` and hangs from `y`."""
    letters = [LETTERS[c] for c in text]
    out, x = [], x - (sum(wide for wide, *_ in letters) - 1) * size
    for wide, *rows_ in letters:
        for r, bits in enumerate(rows_):
            for k in range(wide):
                if bits >> (wide - 1 - k) & 1:
                    a, b, d, e = x + k * size, y - r * size, x + (k + 1) * size, y - (r + 1) * size
                    out += [(a, b), (d, b), (d, e), (a, b), (d, e), (a, e)]
        x += wide * size
    return out


def dot():
    """How many pixels one of the label's is wide."""
    return max(1, round(bpy.context.preferences.system.ui_scale * 2))


def shape():
    """The width of a rendered picture for its height."""
    r = bpy.context.scene.render
    return r.resolution_x * r.pixel_aspect_x / max(r.resolution_y * r.pixel_aspect_y, 1e-9)


def frame_in(region):
    """The frame in a 3D view that is not a camera's: the largest of the picture's shape that fits, with a little air."""
    # And room for the label under it: four dots of gap, its seven, and two under it.
    wide, high = max(region.width * 0.94, 8), max(min(region.height * 0.94, region.height - 26 * dot()), 8)
    a = shape()
    return (wide, wide / a) if wide / high < a else (high * a, high)


def outline():
    """Marks what the window shows, in red."""
    c = bpy.context
    if not (link and link.connected and hand.mirror) or c.space_data != eye():
        return
    r, region = c.region_data, c.region
    # Through the camera, or from beside it: what the window shows is the camera's picture either way.
    if r.view_perspective == "CAMERA" or hand.mirror == 2:
        o = c.scene.camera
        if o is None or o.type != "CAMERA":
            return
        # The frame lies a little in front of the lens, wherever Blender draws it.
        at = [location_3d_to_region_2d(region, r, o.matrix_world.normalized() @ p) for p in o.data.view_frame(scene=c.scene)]
        if None in at:
            return
    else:
        w, h = frame_in(region)
        x, y = (region.width - w) / 2, (region.height - h) / 2
        at = [(x + w, y + h), (x + w, y), (x, y), (x, y + h)]
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    batch = batch_for_shader(shader, "LINE_LOOP", {"pos": [(p[0], p[1], 0.0) for p in at]})
    gpu.state.blend_set("ALPHA")
    shader.uniform_float("viewportSize", (region.width, region.height))
    shader.uniform_float("lineWidth", 2.0)
    shader.uniform_float("color", (0.86, 0.15, 0.15, 1.0))
    batch.draw(shader)
    size = dot()
    low = min(p[1] for p in at)
    # A frame that reaches the edge of the view keeps its label in sight.
    words = pixels_of("BLOODBLENDER VIEW: ACTIVE", round(min(max(p[0] for p in at), region.width - 8)), round(max(low - 4 * size, 9 * size)), size)
    plain = gpu.shader.from_builtin("UNIFORM_COLOR")
    plain.uniform_float("color", (0.86, 0.15, 0.15, 1.0))
    batch_for_shader(plain, "TRIS", {"pos": words}).draw(plain)
    gpu.state.blend_set("NONE")


drawn = None


def redraw():
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def view():
    """Where the first 3D view is looking from, for the window's follow switch."""
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                r = space.region_3d
                region = next(x for x in area.regions if x.type == "WINDOW")
                # Blender spreads 36 mm, twice as wide as a camera's, over the longer side.
                half = 36 / space.lens * (r.view_distance if r.view_perspective == "ORTHO" else 1.0)
                high = half * frame_in(region)[1] / max(region.width, region.height, 1)
                return {"high": high, "wide": shape(), "matrix": rows(r.view_matrix.inverted()), "lens": float(area.spaces.active.lens), "distance": float(r.view_distance), "through": r.view_perspective == "CAMERA", "flat": r.view_perspective == "ORTHO"}
    return None


def mesh_key(o):
    """Objects that share plain mesh data share one copy; a modified one has its own."""
    base = o.original
    own = base.type != "MESH" or len(base.modifiers) or base.mode == "EDIT" or base.data.shape_keys
    return f"o:{base.name}" if own else f"m:{base.data.name}"


# ── Being moved from the window ──────────────────────────────────────────────
# There is one history, Blender's. The window keeps none: its undo is Blender's undo.

class Hand:
    """What the window has done here, and who leads."""

    def __init__(self):
        self.looked = False  # Whether the scene was looked over for lights.
        self.heard = ""  # The sound that the window last made or changed.
        self.playing = False  # A step of the timeline is no move by hand.
        self.playing_on = False  # The timeline runs.
        self.steps = 0  # How many times anything has been changed or undone, by anyone.
        self.mirror = 1  # What the window looks through: 0 a view of its own, 1 this view, 2 the camera.
        self.edit = 0  # The number of the window's last change that is in the scene.
        self.master = 1  # 0 Blender, 1 both alike, 2 the window.
        self.held, self.note = {}, ""
        self.moved = 0.0  # When something was last moved from the window, or a step undone.
        self.turning = 0.0  # When a setting was last turned, until that is a step of undo.

    def rolling(self):
        """Whether the timeline runs."""
        return any(w.screen.is_animation_playing for w in bpy.context.window_manager.windows)


hand = Hand()


def busy():
    """Why nothing can be changed from outside just now, or nothing."""
    c = bpy.context
    if c.mode != "OBJECT":
        return "Blender is in " + c.mode.replace("_", " ").title().replace("Edit Mesh", "Edit Mode") + ". Go back to Object Mode to move things from here."
    if any(len(w.modal_operators) for w in c.window_manager.windows):
        return "Blender is in the middle of something."
    return ""


def alone(o):
    """Whether nothing but a hand moves it."""
    a = o.animation_data
    return o.parent is None and not o.constraints and not (a and (a.action or a.drivers or a.nla_tracks)) and not o.rigid_body


def edit(data):
    """Puts a thing where the window has it. The last message of a drag makes one step of undo of it all."""
    e = json.loads(data)
    o = bpy.data.objects.get(e["name"])
    why = busy() if hand.master else "Blender leads. Set the switch to Both to move things from here."
    if o is None or why:
        hand.note = why or "It is not in Blender any more."
    elif o.library:
        hand.note = f"{o.name} is linked from another file, so it can only be moved there."
    else:
        m = e["matrix"]
        o.matrix_world = Matrix((m[0:4], m[4:8], m[8:12], (0, 0, 0, 1)))
        hand.held[o.name] = rows(o.matrix_world)
        hand.note = ""
        if not o.select_get():
            only(o)
        if e["done"]:
            scene = bpy.context.scene
            if scene.tool_settings.use_keyframe_insert_auto:
                turn = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(o.rotation_mode, "rotation_euler")
                for path in ((("location",), (turn,), ("scale",), ("location", turn))[e["tool"]]):
                    o.keyframe_insert(path, frame=scene.frame_current)
            elif o.animation_data and o.animation_data.action:
                hand.note = f"{o.name} is animated. Switch on Auto Keying in Blender to keep this, or it goes at the next frame."
            bpy.context.view_layer.update()
            bpy.ops.ed.undo_push(message=f"{('Move', 'Rotate', 'Scale', 'Move camera')[e['tool']]} in BloodBlender")
    hand.edit = e["serial"]


def pick(data):
    """Selects what was clicked in the window."""
    e = json.loads(data)
    hand.edit = e["serial"]
    if bpy.context.mode != "OBJECT":
        return
    only(bpy.context.view_layer.objects.get(e["name"]))
    bpy.ops.ed.undo_push(message="Select in BloodBlender")


def only(o):
    """Selects one thing, or nothing."""
    view_layer = bpy.context.view_layer
    for x in view_layer.objects.selected:
        x.select_set(False)
    if o and o.name in view_layer.objects:
        o.select_set(True)
        view_layer.objects.active = o


def eye():
    """The first 3D view, which the window shares."""
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                return area.spaces.active
    return None


def grip_of(cam):
    """Who holds a camera, how much of the body shows and which take it is, or nothing."""
    k = grip.kept(cam) if cam else None
    return [k["how"].get("support", "Shoulder"), str(k["how"].get("shake", 1.0)), str(k["how"].get("seed", 1))] if k else []


def settings(o):
    """Every setting of a camera that can be a number, a switch or a choice, as Blender itself lists them."""
    out, d = [], o.data
    lens = o.type == "CAMERA"
    pano = ("fisheye", "panorama", "latitude", "longitude", "central_cylindrical", "custom")
    for owner, where in ((d, ""), (d.dof, "dof.")) if lens else ((d, ""),):
        base = {p.identifier for p in bpy.types.ID.bl_rna.properties}
        for p in owner.bl_rna.properties:
            i = p.identifier
            if p.is_readonly or p.is_hidden or i in base or i == "use_nodes" or p.type not in {"FLOAT", "INT", "BOOLEAN", "ENUM"} or getattr(p, "is_array", False) or getattr(p, "is_enum_flag", False):
                continue
            # What another kind of lens would use says nothing here.
            if lens and ((i.startswith(pano) and d.type != "PANO") or (i == "ortho_scale" and d.type != "ORTHO") or (i in {"lens", "angle", "lens_unit"} and d.type != "PERSP")):
                continue
            if where and i != "use_dof" and not d.dof.use_dof:
                continue
            v = getattr(owner, i)
            row = {"id": where + i, "label": p.name if "_" not in p.name else p.name.replace("_", " ").capitalize(), "round": p.unit == "ROTATION", "kind": p.type, "value": 0.0, "low": 0.0, "high": 1.0, "items": []}
            if p.type == "ENUM":
                row["items"] = [e.name for e in p.enum_items]
                row["value"] = float(next((k for k, e in enumerate(p.enum_items) if e.identifier == v), 0))
            else:
                row["value"] = float(v)
                if p.type != "BOOLEAN":
                    row["low"], row["high"] = float(max(p.soft_min, -1e6)), float(min(p.soft_max, 1e6))
            out.append(row)
    return out


def lit():
    """Whether anything lights the scene: a lamp, a sky with a picture, or a sky that is bright by itself."""
    if any(o.type == "LIGHT" and o.visible_get() and o.data.energy > 0 for o in bpy.context.view_layer.objects):
        return True
    w = world(bpy.context.scene)
    return bool(w["image"]) or max(w["color"]) * w["strength"] > 0.2


def add_studio():
    """A soft sun and a grey sky, as things of Blender's own."""
    scene = bpy.context.scene
    d = bpy.data.lights.new("Studio sun", "SUN")
    d.energy, d.color, d.angle = 2.4, (1.0, 0.96, 0.9), 0.24
    o = bpy.data.objects.new("Studio sun", d)
    scene.collection.objects.link(o)
    turn, high = math.radians(320), math.radians(45)
    o.matrix_world = Vector((math.cos(high) * math.sin(turn), -math.cos(high) * math.cos(turn), math.sin(high))).to_track_quat("Z", "Y").to_matrix().to_4x4() @ Matrix.Identity(4)
    o.location = (0, 0, 5)
    w = bpy.data.worlds.new("Studio")
    w.color = (0.3, 0.32, 0.35)
    if w.node_tree is None:
        w.use_nodes = True
    b = next((n for n in w.node_tree.nodes if n.type == "BACKGROUND"), None)
    if b:
        b.inputs[0].default_value = (0.3, 0.32, 0.35, 1.0)
    if scene.world:
        scene.world.use_fake_user = True  # Still there to go back to.
    scene.world = w
    bpy.context.view_layer.update()
    only(o)
    bpy.ops.ed.undo_push(message="Studio lights from BloodBlender")


def first_light():
    """Once for each file, when there is something to see: a scene without lights gets the studio, and Blender says so."""
    if hand.looked or busy() or not any(o.type == "MESH" and o.visible_get() for o in bpy.context.view_layer.objects):
        return
    hand.looked = True
    if lit():
        return
    add_studio()
    words = ("This scene had no lights, so BloodBlender added its studio lights:", "a sun called Studio sun, and a world called Studio.", "Change, replace or undo them like anything else.")

    def tell(self, _):
        for t in words:
            self.layout.label(text=t)
    window = bpy.context.window_manager.windows[0]
    with bpy.context.temp_override(window=window):
        bpy.context.window_manager.popup_menu(tell, title="BloodBlender", icon="INFO")
    hand.note = "This scene had no lights, so the studio lights were added in Blender. Replace them there or here."


def hear_camera(data):
    """Makes, uses or sets a camera."""
    e = json.loads(data)
    scene = bpy.context.scene
    if e["what"] == "frame":
        r = bpy.context.scene.render
        w, h, share = (int(v) for v in e["matrix"][:3])
        if hand.master and 4 <= w <= 65536 and 4 <= h <= 65536:
            r.resolution_x, r.resolution_y, r.resolution_percentage = w, h, min(max(share, 1), 32767)
            bpy.ops.ed.undo_push(message="Frame size in BloodBlender")
            redraw()
        return
    if e["what"] == "view":
        space = eye()
        if space and hand.master:
            space.lens = min(max(e["value"], 1.0), 250.0)
        return
    why = busy() if hand.master else "Blender leads. Set the switch to Both to change cameras from here."
    if why:
        hand.note = why
        return
    hand.note = ""
    if e["what"] == "light":
        d = bpy.data.lights.new(e["id"].title() + " light", e["id"])
        d.energy = 3.0 if e["id"] == "SUN" else 500.0
        if e["id"] == "AREA":
            d.size = 1.0
        o = bpy.data.objects.new(d.name, d)
        scene.collection.objects.link(o)
        # It shines the way the window looks, from where it looks.
        m = e["matrix"]
        o.matrix_world = Matrix((m[0:4], m[4:8], m[8:12], (0, 0, 0, 1)))
        bpy.context.view_layer.update()
        only(o)
        bpy.ops.ed.undo_push(message="Add light in BloodBlender")
        return
    if e["what"] == "eye":
        space = eye()
        if space and (e["value"] == 1 or scene.camera):
            want = "CAMERA" if e["value"] == 2 else "PERSP"
            if (space.region_3d.view_perspective == "CAMERA") != (want == "CAMERA"):
                space.region_3d.view_perspective = want
        return
    if e["what"] == "studio":
        add_studio()
        return
    if e["what"].startswith("sim"):
        hear_sim(scene, e)
        return
    if e["what"].startswith("sky"):
        hear_sky(scene, e)
        return
    if e["what"].startswith("sound"):
        hear_sound(scene, e)
        return
    if e["what"] == "film":
        # Which look is in `matrix`, counted from one, and how much of it in `value`. Nothing takes it off.
        try:
            if e["matrix"]:
                film.give(scene, list(film.LOOKS)[int(e["matrix"][0]) - 1], round(e["value"], 2))
            else:
                film.take_off(scene)
        except (ValueError, TypeError) as why:
            hand.note = str(why)
        hand.turning = time.monotonic()
        return
    if e["what"] == "add":
        d = bpy.data.cameras.new("Camera")
        d.lens = min(max(e["value"], 1.0), 5000.0)
        o = bpy.data.objects.new("Camera", d)
        scene.collection.objects.link(o)
        m = e["matrix"]
        o.matrix_world = Matrix((m[0:4], m[4:8], m[8:12], (0, 0, 0, 1)))
    else:
        o = bpy.data.objects.get(e["name"])
        if o is None or o.type not in {"CAMERA", "LIGHT"}:
            return
    if e["what"] == "grip":
        # Who holds the camera is in `id`, how much of the body shows in `value`, and which take in `matrix`.
        try:
            report, clean = grip.give(o, {"support": e["id"], "shake": round(e["value"], 2), "seed": int(e["matrix"][0]) if e["matrix"] else 1})
            hand.note = "" if clean else f"{o.name}: {grip.trouble(report)}"
        except grip.NoTake as why:
            hand.note = str(why)
            return
        bpy.ops.ed.undo_push(message=f"Camera on a {e['id']} in BloodBlender")
        return
    if e["what"] == "ungrip":
        if grip.take_off(o):
            bpy.ops.ed.undo_push(message="Camera back to its marks in BloodBlender")
        return
    if e["what"] == "focus":
        # On what is named in `id`, or on nothing.
        o.data.dof.focus_object = bpy.data.objects.get(e["id"])
        o.data.dof.use_dof = True
        bpy.ops.ed.undo_push(message="Focus in BloodBlender")
        return
    if e["what"] == "set":
        owner, i = (o.data.dof, e["id"][4:]) if e["id"].startswith("dof.") else (o.data, e["id"])
        p = owner.bl_rna.properties.get(i)
        if p is None or p.is_readonly:
            return
        v = e["value"]
        setattr(owner, i, p.enum_items[int(v)].identifier if p.type == "ENUM" else bool(v) if p.type == "BOOLEAN" else int(round(v)) if p.type == "INT" else v)
        hand.turning = time.monotonic()
        if scene.tool_settings.use_keyframe_insert_auto and p.is_animatable:
            owner.id_data.keyframe_insert(e["id"], frame=scene.frame_current)
        return
    scene.camera = o
    # A new camera can be selected only once the view layer knows it.
    bpy.context.view_layer.update()
    only(o)
    space = eye()
    if space:
        space.region_3d.view_perspective = "CAMERA"
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Add camera in BloodBlender" if e["what"] == "add" else "Use camera in BloodBlender")


def hear_sound(scene, e):
    """Puts a sound on the timeline, or makes one that is there another way. What it is comes in `id`, and its pitch,
    length, room and volume in `matrix`."""
    try:
        if e["what"] == "sound_off":
            foley.take_off(scene, e["name"])
            hand.heard = ""
            bpy.ops.ed.undo_push(message="Remove sound in BloodBlender")
            return
        pitch, seconds, room, volume = e["matrix"][:4]
        how = {"pitch": round(pitch, 3), "seconds": round(seconds, 2), "room": round(room, 2), "volume": round(volume, 3)}
        if e["what"] == "sound_set":
            hand.heard = foley.again(scene, e["name"], kind=e["id"], **how).name
            hand.turning = time.monotonic()
            return
        if e["what"] == "sound_hits":
            c = bpy.context
            moving = [o for o in c.view_layer.objects if o.select_get() and o.type not in {"CAMERA", "LIGHT", "EMPTY"}]
            hand.heard = foley.add_hits(scene, e["id"], moving, **how).name
        else:
            hand.heard = foley.add(scene, e["id"], scene.frame_current, **how).name
        bpy.ops.ed.undo_push(message=f"{e['id']} sound in BloodBlender")
    except foley.NoSound as why:
        hand.note = str(why)


def hear_sim(scene, e):
    """Simulates what is selected, turns one of its sliders, or takes it off."""
    o = bpy.data.objects.get(e["name"])
    try:
        if e["what"] == "sim_off":
            sims.stop()
            if sims.take_off(scene, o):
                bpy.ops.ed.undo_push(message="Remove simulation in BloodBlender")
            return
        now = sims.told(o)
        given = {x["id"]: x["value"] for x in now["sliders"]} if now and e["what"] == "sim_set" else {}
        kind = now["kind"] if given else e["id"]
        if given:
            given[e["id"]] = e["value"]
        if sims.make(scene, o, kind, **given):
            bpy.ops.ed.undo_push(message=f"{kind} in BloodBlender")
    except sims.NoSim as why:
        hand.note = str(why)


def hear_sky(scene, e):
    """Gives the scene a night sky, turns one of its sliders, or takes it off."""
    try:
        if e["what"] == "sky_off":
            if night.take_off(scene):
                bpy.ops.ed.undo_push(message="Remove night sky in BloodBlender")
            return
        if night.make(scene, **({e["id"]: e["value"]} if e["what"] == "sky_set" else {})):
            hand.turning = time.monotonic()
    except sims.NoSim as why:
        hand.note = str(why)


def skied():
    """Puts a night sky into the scene once the program has worked it out. Only the sharp one is a step of undo."""
    try:
        got = night.step()
    except sims.NoSim as why:
        hand.note, got = str(why), 0
        changed_scene()
        return
    if got == 2:
        hand.note = ""
        bpy.ops.ed.undo_push(message="Night sky in BloodBlender")
    if got:
        changed_scene()


def simulated():
    """Puts a simulation into the scene once the program has worked it out."""
    try:
        kind = sims.step()
    except sims.NoSim as why:
        hand.note, kind = str(why), ""
        changed_scene()
        return
    if kind:
        hand.note = ""
        bpy.ops.ed.undo_push(message=f"{kind} in BloodBlender")
        changed_scene()


def film_of(scene):
    """The film look on Blender's render as the window counts them."""
    f = film.on(scene)
    return [list(film.LOOKS).index(f[0]) + 1, f[1]] if f else []


def hear_look(data):
    """Turns the 3D view the way the window's was turned."""
    space = eye()
    if space and hand.master:
        m = json.loads(data)["matrix"]
        r = space.region_3d
        if r.view_perspective == "CAMERA":
            r.view_perspective = "PERSP"
        r.view_distance = max(json.loads(data)["value"], 1e-3)
        r.view_matrix = Matrix((m[0:4], m[4:8], m[8:12], (0, 0, 0, 1))).inverted()


def turned():
    """Settings turned one after the other make one step of undo."""
    hand.turning = 0.0
    bpy.ops.ed.undo_push(message="Settings in BloodBlender")


def step_back(forward):
    why = busy()
    if why:
        hand.note = why
        return
    op = bpy.ops.ed.redo if forward else bpy.ops.ed.undo
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        if op.poll():
            op()


@persistent
def stepped(*_):
    """After any undo or redo, wherever it was asked for: everything is looked at again."""
    global dirty_scene
    hand.moved = time.monotonic()
    welcome.tick("undo")
    night.stop()  # A sky on its way belongs to what was just taken back.
    hand.steps += 1
    dirty_scene = True
    dirty_meshes.update(sent.meshes)
    hand.held.clear()
    if baker:
        baker.kinds.clear()
        baker.since = time.monotonic()


def lead():
    """While the window leads, puts back what was moved here."""
    if hand.master != 2 or busy():
        return
    for o in bpy.context.view_layer.objects:
        if not alone(o):
            continue
        now, was = rows(o.matrix_world), hand.held.get(o.name)
        if was is None:
            hand.held[o.name] = now
        elif max(abs(a - b) for a, b in zip(now, was)) > 1e-5:
            o.matrix_world = Matrix((was[0:4], was[4:8], was[8:12], (0, 0, 0, 1)))
            hand.note = "BloodBlender leads, so the move in Blender was put back."


def one_way(deps):
    """What the window shows only in a made-up or fixed state, in words for a person."""
    kinds = {"VOLUME": "volumes", "CURVES": None, "GREASEPENCIL": "Grease Pencil", "POINTCLOUD": "point clouds", "LATTICE": None, "ARMATURE": None, "EMPTY": None, "CAMERA": None, "SPEAKER": None}
    missing = sorted({kinds[o.type] for o in bpy.context.view_layer.objects if kinds.get(o.type) and o.visible_get() and not sent.mists.get(mist.key(o), (("",),))[0][0]} | {"fire and smoke" for o in bpy.context.view_layer.objects if o.type == "MESH" and gassy(o) and o.visible_get()})
    out = []
    if baker and (baker.done or baker.wanted):
        n = len(set(baker.done) | set(baker.wanted))
        out.append(f"{n} object{'s have' if n > 1 else ' has'} node materials. They arrive here baked, and can only be changed in Blender.")
    if missing:
        out.append(f"Not shown here, only in Blender: {', '.join(missing)}.")
    c = bpy.context.scene.camera
    if c and c.type == "CAMERA":
        d = c.data
        odd = [w for w, on in ((f"the {d.bl_rna.properties['type'].enum_items[d.type].name.lower()} lens", d.type not in {"PERSP", "ORTHO"}),
                               ("the shape of the blur", d.dof.use_dof and (d.dof.aperture_blades or d.dof.aperture_ratio != 1)), ("clipping", d.clip_start > 1)) if on]
        if odd:
            out.append(f"{c.name}: {', '.join(odd)} can be set from here, but only Blender's own render shows it.")
    for name, each in sent.thin.items():
        out.append(f"{name}: one strand in {each} is shown here, and thicker. Blender's own render has them all.")
    if any(i.is_instance for i in deps.object_instances):
        out.append("Copies made by collections or nodes can only be moved in Blender.")
    return out


# ── Sending ──────────────────────────────────────────────────────────────────

def gassy(o):
    """The box that Blender's fire or smoke burns in."""
    return any(m.type == "FLUID" and m.fluid_type == "DOMAIN" and m.domain_settings.domain_type == "GAS" for m in o.modifiers)


def helper(o):
    """What only helps in Blender's view: a wire that no render shows, or a box of smoke."""
    return o.display_type in {"WIRE", "BOUNDS"} and o.hide_render or gassy(o)


def puff(o, matrix):
    """Sends a volume if it is another one than the window has, which one that moves is on every frame."""
    key, seal, had = mist.key(o), mist.seal(o, matrix, looks), sent.mists.get(mist.key(o), (None, False))
    if had[0] == seal:
        return
    data = mist.read(o, o, matrix)
    sent.mists[key] = (seal, data is not None)
    if data is not None:
        link.send(MIST, data)
    elif had[1]:
        link.send(DROP, key.encode())


def push():
    """Sends whatever differs from what the window has."""
    global dirty_scene
    again = False
    deps = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    mats, index, objects, lights, live, airy = [], {}, [], [], set(), set()
    hand.playing_on = hand.rolling()

    def slot(m):
        name = m.name if m else ""
        if name not in index:
            index[name] = len(mats)
            # While the timeline runs only what has keys of its own can look different.
            kept = sent.mats.get(name) if hand.playing_on else None
            if kept is None or m is not None and (m.animation_data or m.node_tree and m.node_tree.animation_data):
                kept = sent.mats[name] = material(m)
            mats.append(kept)
        return index[name]

    for inst in deps.object_instances:
        o = inst.object
        if not inst.show_self:
            continue
        if o.type == "LIGHT":
            lights.append(light(o, inst.matrix_world))
            continue
        if o.type == "VOLUME":
            if mist.key(o) not in airy:
                airy.add(mist.key(o))
                puff(o, inst.matrix_world)
            continue
        if o.type not in {"MESH", "CURVE", "SURFACE", "FONT", "META", "CURVES"} or helper(o):
            continue
        hairy = o.type == "CURVES"
        have = None if hairy else baker.find(o)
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
            mesh = None if hairy else o.to_mesh()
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
            if hairy:
                parts, each = strands.bytes_of(o)
                sent.thin.pop(o.original.name, None)
                if each > 1:
                    sent.thin[o.original.name] = each
            else:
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
        objects.append({"name": o.original.name, "mesh": key, "matrix": rows(inst.matrix_world), "materials": used, "free": not inst.is_instance and o.original.library is None})
    dirty_meshes.clear()
    dirty_scene = again
    for key in [k for k in sent.meshes if k not in live]:
        link.send(DROP, key.encode())
        del sent.meshes[key]
    for key in [k for k in sent.mists if k not in airy]:
        if sent.mists.pop(key)[1]:
            link.send(DROP, key.encode())
    active = bpy.context.view_layer.objects.active
    # While the timeline runs nobody changes a setting, so what the panes show is not asked for again on each frame.
    if sent.panes is None or not hand.playing_on:
        sent.panes = {"one_way": one_way(deps), "grip": grip_of(scene.camera), "film": film_of(scene), "sounds": foley.told(scene), "night": night.told(scene), "sim": sims.told(active) if active and active.select_get() else None}
    text = json.dumps(sent.panes | {"edit": hand.edit, "picked": active.name if active and active.select_get() else "", "word": hand.note,
                       "heard": hand.heard, "sims": [[k, v[0], "" if k in sims.NATIVE else "Bloodshot"] for k, v in sims.KINDS.items()], "lamp": settings(active) if active and active.type == "LIGHT" and active.select_get() else [], "name": scene.name, "objects": objects, "materials": mats, "lights": lights, "world": world(scene), "cameras": [camera(o, deps) for o in cameras()], "active": scene.camera.name if scene.camera else "", "ai": desk.linked() if desk else "", "doing": desk.doing if desk else "", "focus": scene.camera.data.dof.focus_object.name if scene.camera and scene.camera.type == "CAMERA" and scene.camera.data.dof.focus_object else "", "settings": settings(scene.camera) if scene.camera and scene.camera.type == "CAMERA" else [],
                       "size": [scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage],
                       "output": [int(v * scene.render.resolution_percentage / 100) for v in (scene.render.resolution_x, scene.render.resolution_y)]})
    if text != sent.scene:
        link.send(SCENE, text.encode())
        sent.scene = text


class Reel:
    """A timeline goes round and round, and each time Blender would send all of it again. So each frame is sent once, and kept by
    the window. After that its number is enough, until something is edited."""

    def __init__(self):
        self.frames, self.moving, self.size, self.about, self.away = set(), set(), 0, None, False

    def roll(self):
        """Blender plays: this frame by its number, or whole, if the window has not had it."""
        global dirty_scene
        scene = bpy.context.scene
        about = (hand.steps, scene.name, scene.frame_start, scene.frame_end, len(scene.objects), id(link), id(sent))
        if about != self.about:
            self.forget()
            self.about = about
        f = scene.frame_current
        if f in self.frames:
            link.send(SHOW, struct.pack("<I", f))
            dirty_scene, self.away = False, True
            dirty_meshes.clear()
            return
        # Whole means with all that moves, whatever the window has from the frame before.
        self.stale()
        before, weight = dict(sent.meshes), link.total
        keeps = self.size < 1_200_000_000
        if keeps:
            link.send(KEEP, struct.pack("<I", f))
        push()
        if keeps:
            link.send(KEEP, struct.pack("<I", KEPT))
        new = {k for k, seal in sent.meshes.items() if before.get(k) != seal} - self.moving
        if new:
            # Something more that bends: the frames from before are without it.
            self.forget()
            self.about, self.moving = about, self.moving | new
        elif keeps:
            self.frames.add(f)
            self.size += link.total - weight

    def stale(self):
        """What the window has of anything that moves is from another frame."""
        sent.scene = None
        for k in self.moving & sent.meshes.keys():
            sent.meshes[k] = b""
            dirty_meshes.add(k)
        for k, (_, there) in list(sent.mists.items()):
            sent.mists[k] = (None, there)

    def rest(self):
        """Blender stands again, or something was edited."""
        if self.away:
            self.stale()
            self.away = False

    def forget(self):
        if self.frames:
            link.send(FORGET)
        self.frames, self.moving, self.size = set(), set(), 0


reel = Reel()


BENDERS = {"FLUID", "ARMATURE", "BUILD", "CAST", "CLOTH", "DISPLACE", "LAPLACIANSMOOTH", "MESH_CACHE", "MESH_SEQUENCE_CACHE", "NODES", "OCEAN", "SMOOTH", "CORRECTIVE_SMOOTH", "CURVE", "HOOK", "LATTICE", "MESH_DEFORM", "SHRINKWRAP", "SIMPLE_DEFORM", "SOFT_BODY", "SURFACE_DEFORM", "WAVE", "WARP"}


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
    bends = {mesh_key(o): o for o in scene.objects if o.type in {"MESH", "CURVES"} and o.visible_get() and not helper(o)
             and (o.type == "CURVES" or o.data.shape_keys or any(m.type in BENDERS and m.show_viewport for m in o.modifiers))}
    names, mats, places, glows, extras, shapes, corners, ways = None, None, [], [], [], {k: [] for k in bends}, {}, {}
    worn = {k: [] for k in bends}  # Which material each triangle has.
    smooth = set()  # Without a flat face or a sharp edge.
    lamps = [o["name"] for o in json.loads(sent.scene)["lights"]] if sent.scene else []
    eyes, active = cameras(), []
    # Smoke is large, so a long timeline has it in fewer cells: no more than 1.2 GB in all.
    airs, drift = [o for o in scene.objects if o.type == "VOLUME" and o.visible_get()], {}
    most = min(mist.MOST, int(6e8 / max(1, (last - first + 1) * len(airs))))
    link.send(MISTS, struct.pack("<I", 0))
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
            for o in airs:
                e = o.evaluated_get(deps)
                drift.setdefault(o.name, set()).add(mist.seal(e, e.matrix_world, looks))
                data = mist.read(e, e, e.matrix_world, most)
                if data is not None:
                    link.send(MISTS, struct.pack("<I", f - first), data)
            for key, o in bends.items():
                e = o.evaluated_get(deps)
                if o.type == "CURVES":
                    co, tris, _ = strands.tubes(e)
                    had = corners.setdefault(key, [])
                    had.append(had[-1] if had and np.array_equal(had[-1], tris) else tris)
                    smooth.add(o.name)
                    shapes[key].append(co)
                    continue
                m = e.to_mesh()
                co = np.empty(len(m.vertices) * 3, np.float32)
                m.vertices.foreach_get("co", co)
                # Water and the like are other triangles on each frame, so each is kept until it is known.
                # Its faces tell. How a square is halved can change as it bends, and does not matter.
                faces = np.empty(len(m.loops), np.int32)
                m.loops.foreach_get("vertex_index", faces)
                had = corners.setdefault(key, [])
                if not had and not any(a.name in {"sharp_face", "sharp_edge"} for a in m.attributes):
                    smooth.add(o.name)
                if had and np.array_equal(ways[key], faces):
                    had.append(had[-1])
                else:
                    m.calc_loop_triangles()
                    tris = np.empty(len(m.loop_triangles) * 3, np.int32)
                    m.loop_triangles.foreach_get("vertices", tris)
                    had.append(tris)
                    ways[key] = faces
                if len(e.material_slots) > 1 and len(m.materials) > 1:
                    m.calc_loop_triangles()
                    which = np.empty(len(m.loop_triangles), np.int32)
                    m.loop_triangles.foreach_get("material_index", which)
                    worn[key].append(which.astype(np.uint8))
                shapes[key].append(co.reshape(-1, 3))
                e.to_mesh_clear()
    finally:
        scene.frame_set(was)
    good = [k for k in bends if any(len(c) for c in shapes[k])]
    loose = {k for k in good if any(c is not corners[k][0] for c in corners[k])}
    # What a video of it takes in memory. A mesh that is too much for that keeps its shape.
    heavy = {k for k in loose if sum(len(c) for c in corners[k]) * 4 + sum(len(c) for c in shapes[k]) * 6 > 1.5e9}
    if heavy:
        hand.note = "Too fine to play along the whole timeline, so it stands still in the preview's exports: " + ", ".join(sorted(bends[k].name for k in heavy)) + "."
    good = [k for k in good if k not in heavy]
    worn = {k: w for k, w in worn.items() if len(w) == len(shapes[k]) and any(len(a) != len(w[0]) or not np.array_equal(a, w[0]) for a in w)}
    same = lambda x: all(np.array_equal(x[0], y) for y in x[1:])
    still = not worn and same(places) and same(glows) and same(extras) and len(set(active)) == 1 and not loose and all(same(shapes[k]) for k in good) and all(len(d) == 1 for d in drift.values())
    head = json.dumps({"cameras": [o.name for o in eyes], "active": active, "lights": lamps, "still": still, "fps": scene.render.fps / scene.render.fps_base, "first": first, "frames": len(places), "objects": names, "materials": mats,
                       "marks": [{"name": m.name, "frame": m.frame} for m in sorted(scene.timeline_markers, key=lambda m: m.frame) if first <= m.frame <= last],
                       "bends": [{"mesh": k, "verts": max(len(c) for c in shapes[k]), "corners": max(len(c) for c in corners[k]), "loose": k in loose, "smooth": bends[k].name in smooth, "worn": k in worn} for k in good]}).encode()
    parts = [struct.pack("<I", len(head)), head, np.stack(places).astype("<f4").tobytes(), np.array(glows, "<f4").tobytes(), np.array(extras, "<f4").tobytes()]
    for k in good:
        if k in loose:
            whole = np.concatenate([c for c in shapes[k] if len(c)])
            lo = whole.min(axis=0)
            size = np.maximum(whole.max(axis=0) - lo, 1e-9)
            parts += [lo.astype("<f4").tobytes(), size.astype("<f4").tobytes()]
            verts, most = max(len(c) for c in shapes[k]), max(len(c) for c in corners[k])
            for c, t in zip(shapes[k], corners[k]):
                data = np.zeros((verts, 3), "<u2")
                data[:len(c)] = np.round((c - lo) / size * 65535)
                data = data.tobytes()
                parts += [np.pad(t, (0, most - len(t))).astype("<u4").tobytes(), data, b"\0" * (-len(data) % 4)]
            continue
        all_ = np.stack(shapes[k])
        lo = all_.min(axis=(0, 1))
        size = np.maximum(all_.max(axis=(0, 1)) - lo, 1e-9)
        data = np.round((all_ - lo) / size * 65535).astype("<u2").tobytes()
        parts += [corners[k][0].astype("<u4").tobytes(), lo.astype("<f4").tobytes(), size.astype("<f4").tobytes(), data, b"\0" * (-len(data) % 4)]
    for k in (k for k in good if k in worn):
        most = max(len(c) for c in corners[k]) // 3
        data = b"".join(np.pad(w, (0, most - len(w))).tobytes() for w in worn[k])
        parts += [data, b"\0" * (-len(data) % 4)]
    # The window starts on the timeline, so the sound goes first.
    link.send(SOUND, sound())
    link.send(MOTION, *parts)


def hear(kind, data):
    if kind == PICTURE:
        w, h = struct.unpack_from("<II", data)
        px = np.frombuffer(data, np.uint8, offset=8).reshape(h, w, 4)
        # An AI sees no more in a larger one.
        px = px[:, :, 2::-1]
        if max(w, h) > 1280:
            # Each new row and column between the two it falls between.
            for axis, n in ((0, h), (1, w)):
                m = max(1, round(n * 1280 / max(w, h)))
                at = np.clip((np.arange(m) + 0.5) * n / m - 0.5, 0, n - 1)
                lo = at.astype(int)
                part = (at - lo).astype(np.float32).reshape((-1, 1, 1) if axis == 0 else (1, -1, 1))
                px = np.take(px, lo, axis) * (1 - part) + np.take(px, np.minimum(lo + 1, n - 1), axis) * part
            px = np.rint(px).astype(np.uint8)
        if desk:
            desk.picture = ai.png(px.shape[1], px.shape[0], px.tobytes())
        return
    if kind == LOOK:
        hear_look(data)
        return
    if kind in {EDIT, PICK, MASTER, UNDO, REDO, CAMERA}:
        if hand.turning and kind != CAMERA:
            turned()
        if kind == CAMERA:
            hear_camera(data)
        elif kind == EDIT:
            edit(data)
            o = bpy.data.objects.get(json.loads(data)["name"])
            if o and o.type != "CAMERA":
                welcome.tick("there")
            hand.moved = time.monotonic()
        elif kind == PICK:
            pick(data)
        elif kind == MASTER:
            hand.master, hand.mirror, hand.note = data[0], data[1], ""
            redraw()
            hand.held.clear()
        else:
            step_back(kind == REDO)
        changed_scene()
        return
    if kind == RECIPE:
        try:
            recipe.take(data)
            hand.note = ""
        except Exception as e:  # Whatever it is, the person is told, and the rest of the link goes on.
            hand.note = f"The recipe did not come over whole: {e}"
            print("BloodBlender:", repr(e))
        fresh_baker()
        changed_scene()
        return
    if kind == RECORD:
        record()
        return
    if kind == AGAIN:
        sent.scene = None
        sent.mists.clear()
        dirty_meshes.update(sent.meshes)
        sent.meshes = {k: b"" for k in sent.meshes}
        changed_scene()
        return


def tick():
    global sent, dirty_scene
    if link is None:
        return None
    try:
        # An AI's work goes on without a preview too.
        if desk:
            desk.step()
        mist.step()
        if not busy():
            simulated()
            skied()
        asked = []
        while not link.heard.empty():
            asked.append(link.heard.get_nowait())
        for i, (kind, data) in enumerate(asked):
            # Of a drag only the newest place matters, but its end always counts.
            if kind == EDIT and i + 1 < len(asked) and asked[i + 1][0] == EDIT and not json.loads(data)["done"]:
                continue
            # A slider that is dragged asks for many sounds, and only its last one is worth making.
            if kind == CAMERA and i + 1 < len(asked) and asked[i + 1][0] == CAMERA and any(w in data and w in asked[i + 1][1] for w in (b'"sound_set"', b'"sim_set"')):
                continue
            hear(kind, data)
        if link.connected:
            if link.fresh:
                link.fresh, sent, dirty_scene = False, Sent(), True
                welcome.tick("open")
                hand.__init__()
                redraw()
                link.send(HELLO, json.dumps({"app": "Blender", "version": bpy.app.version_string, "file": bpy.data.filepath}).encode())
                known = recipe.first_word(bpy.context.scene)
                if known:
                    link.send(HAND_CODE, known)
            if hand.turning and time.monotonic() - hand.turning > 0.5 and not busy():
                turned()
            if baker.step():
                dirty_scene = True
            if dirty_scene:
                first_light()
                lead()
            if dirty_scene or dirty_meshes:
                if hand.rolling():
                    reel.roll()
                else:
                    reel.rest()
                    push()
            # Blender stands still while it is written down, so never in the middle of something.
            if not busy():
                words = recipe.watch.step()
                if words is not None:
                    link.send(HAND_CODE, words)
                if recipe.watch.note != hand.note and recipe.watch.note:
                    hand.note, recipe.watch.note = recipe.watch.note, ""
                    changed_scene()
            v = view()
            if v and v != sent.view:
                link.send(VIEW, json.dumps(v).encode())
                sent.view = v
        link.flush()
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
    global dirty_scene, looks
    if welcome.state.shown and time.monotonic() - hand.moved > 1.0 and not hand.playing and welcome.moved(deps):
        welcome.tick("here")
    if deps.updates:
        if not hand.playing:
            recipe.watch.touched()
        hand.steps += 1
        if baker:
            baker.since = time.monotonic()
    for u in deps.updates:
        dirty_scene = True
        looks += isinstance(u.id, (bpy.types.Material, bpy.types.NodeTree))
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


@persistent
def framed(scene, deps):
    """The timeline was moved or plays. Blender says so here only, and nothing was edited by it."""
    steps, since = hand.steps, baker.since if baker else 0.0
    hand.playing = True
    changed(scene, deps)
    hand.steps, hand.playing = steps, False
    if baker:
        baker.since = since
    # A volume has another file on each frame, and that is no update to Blender.
    if any(o.type == "VOLUME" for o in scene.objects):
        changed_scene()


desk = None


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
    hand.looked = False
    if link:
        link.fresh = link.connected  # Another file: the window starts from nothing.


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


class Placement(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint), ("flags", ctypes.c_uint), ("show", ctypes.c_uint), ("least", ctypes.c_long * 2), ("most", ctypes.c_long * 2), ("normal", ctypes.c_long * 4)]


# What the preview ends with when it wants to be started again, after an update.
RESTART = 20


def place_file():
    return os.path.join(bpy.utils.user_resource("CONFIG", create=True), "bloodblender_window.json")


def version_on_disk():
    """The version of the add-on's file, which an update may have changed under Blender."""
    try:
        with open(os.path.join(HERE, "__init__.py"), encoding="utf-8") as f:
            found = re.search(r'"version": \((\d+), (\d+), (\d+)\)', f.read())
    except OSError:
        return bl_info["version"]
    return tuple(int(x) for x in found.groups()) if found else bl_info["version"]


def renew(reopen):
    """Takes up the add-on's new files without a restart of Blender."""
    me = sys.modules[__name__]
    me.unregister()
    importlib.reload(me)
    me.register()
    if reopen:
        bpy.ops.blood.preview()


def remember(last=[None]):
    """Keeps where the user has the preview, so that it opens there again. Takes up an update once it is closed."""
    running = BLOOD_OT_preview.running
    if running is None or running.poll() is not None:
        reopen = running is not None and running.poll() == RESTART
        BLOOD_OT_preview.running = None
        if version_on_disk() != bl_info["version"]:
            bpy.app.timers.register(lambda: renew(reopen))
            return None
        if reopen:
            bpy.ops.blood.preview()
        return 1.0
    user = ctypes.windll.user32
    h = next((h for h in windows_of(running.pid) if user.IsWindowVisible(ctypes.c_void_p(h)) and not user.IsIconic(ctypes.c_void_p(h))), None)
    if h:
        p = Placement()
        p.length = ctypes.sizeof(p)
        user.GetWindowPlacement(ctypes.c_void_p(h), ctypes.byref(p))
        now = {"at": frame(h)[0], "normal": list(p.normal), "full": bool(user.IsZoomed(ctypes.c_void_p(h)))}
        if now != last[0]:
            last[0] = now
            try:
                with open(place_file(), "w", encoding="utf-8") as f:
                    json.dump(now, f)
            except OSError:
                pass
    return 1.0


def put_back(pid, tries=[0]):
    """The preview where the user last had it. Blender stays where it is. Side by side the first time only."""
    user = ctypes.windll.user32
    user.MonitorFromRect.restype = ctypes.c_void_p
    try:
        with open(place_file(), encoding="utf-8") as f:
            old = json.load(f)
        at, normal = (ctypes.c_long * 4)(*old["at"]), (ctypes.c_long * 4)(*old["normal"])
    except (OSError, ValueError, KeyError, TypeError):
        return side_by_side(pid)
    if not user.MonitorFromRect(ctypes.byref(at), 0):  # That screen is not there any more.
        return side_by_side(pid)
    h = next(iter(windows_of(pid)), None)
    if h is None:
        tries[0] += 1
        return 0.2 if tries[0] < 100 else None
    tries[0] = 0
    h = ctypes.c_void_p(h)
    p = Placement()
    p.length, p.show, p.normal = ctypes.sizeof(p), 4, normal  # Shown without taking the keyboard.
    user.SetWindowPlacement(h, ctypes.byref(p))
    if old.get("full"):
        # Asking Windows to maximise would bring it forward, so it is marked as maximised where it was.
        user.GetWindowLongW.restype = ctypes.c_long
        user.SetWindowLongW(h, -16, ctypes.c_long(user.GetWindowLongW(h, -16) | 0x01000000))
    user.SetWindowPos(h, None, at[0], at[1], at[2] - at[0], at[3] - at[1], 0x0034)
    return None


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
    bl_description = "Open the ray traced preview where it was last, or put an open one beside Blender"
    running = None

    @classmethod
    def poll(cls, _):
        return os.name == "nt" and os.path.exists(PROGRAM)

    def execute(self, _):
        cls = BLOOD_OT_preview
        if cls.running is None or cls.running.poll() is not None:
            cls.running = subprocess.Popen([PROGRAM, "--beside"], cwd=os.path.expanduser("~"))
            bpy.app.timers.register(lambda: put_back(cls.running.pid), first_interval=0.3)
            return {"FINISHED"}
        bpy.app.timers.register(lambda: side_by_side(cls.running.pid), first_interval=0.3)
        return {"FINISHED"}


class BLOOD_PT_link(bpy.types.Panel):
    bl_label = "BloodBlender"
    bl_space_type, bl_region_type, bl_category = "VIEW_3D", "UI", "Blood"

    def draw(self, _):
        on = link is not None and link.connected
        self.layout.operator("blood.preview", icon="WINDOW", text="Put beside Blender" if on else "Open preview")
        who = desk.linked() if desk else ""
        self.layout.label(text=f"{who} is linked" if who else "No AI is linked", icon="LINKED" if who else "UNLINKED")
        self.layout.label(text="Connected" if on else "Preview is not open", icon="LINKED" if on else "UNLINKED")
        if on and baker and (baker.process or baker.wanted):
            self.layout.label(text=f"Baking materials: {max(len(baker.wanted), 1)} left", icon="MATERIAL")
        if not welcome.state.shown:
            self.layout.operator("blood.welcome", icon="QUESTION")


@persistent
def saving(to=None, *_):
    """What simulations cached before the file had a place goes beside it."""
    try:
        if isinstance(to, str) and to:
            sims.settle(to)
    except OSError as e:
        hand.note = f"A simulation's cache could not be put beside the file: {e}"


def register():
    global link, drawn, desk
    bpy.utils.register_class(BLOOD_OT_preview)
    bpy.utils.register_class(BLOOD_PT_link)
    for c in welcome.CLASSES:
        bpy.utils.register_class(c)
    if bpy.app.background:  # A Blender without a window has no one to show a preview to.
        return
    bpy.app.handlers.depsgraph_update_post.append(changed)
    bpy.app.handlers.frame_change_post.append(framed)
    bpy.app.handlers.load_post.append(loaded)
    bpy.app.handlers.save_pre.append(saving)
    bpy.app.handlers.undo_post.append(stepped)
    bpy.app.handlers.redo_post.append(stepped)
    fresh_baker()
    link = Link()
    link.start()
    desk = ai.Desk(sys.modules[__name__])
    bpy.app.timers.register(tick, persistent=True)
    bpy.app.timers.register(remember, first_interval=3.0, persistent=True)
    welcome.begin()
    drawn = bpy.types.SpaceView3D.draw_handler_add(outline, (), "WINDOW", "POST_PIXEL")


def unregister():
    global link, baker, desk
    for c in reversed(welcome.CLASSES):
        bpy.utils.unregister_class(c)
    if bpy.app.background:
        bpy.utils.unregister_class(BLOOD_PT_link)
        bpy.utils.unregister_class(BLOOD_OT_preview)
        return
    # An updated add-on must not find the old one still at work.
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    if bpy.app.timers.is_registered(remember):
        bpy.app.timers.unregister(remember)
    if desk:
        desk.close()
    desk = None
    if link:
        link.stop = True
    link = None
    if baker:
        baker.close()
    baker = None
    bpy.app.handlers.depsgraph_update_post.remove(changed)
    bpy.app.handlers.frame_change_post.remove(framed)
    bpy.app.handlers.load_post.remove(loaded)
    bpy.app.handlers.save_pre.remove(saving)
    night.stop()
    sims.stop()
    bpy.types.SpaceView3D.draw_handler_remove(drawn, "WINDOW")
    redraw()
    bpy.app.handlers.undo_post.remove(stepped)
    bpy.app.handlers.redo_post.remove(stepped)
    bpy.utils.unregister_class(BLOOD_PT_link)
    bpy.utils.unregister_class(BLOOD_OT_preview)
