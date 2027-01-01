"""A night sky for the scene: a world of Blender's own with a picture all round, and a sun lamp for the moonlight. The
picture is worked out by Bloodshot's sky (by Anomaly, MIT) in the program, unseen: first a rough one, then a sharp one.
"""
import json
import math
import time

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import sims

NAME, LAMP = "Night sky", "Moonlight"
KEPT = "bloodblender_night"  # On the world: its numbers, its lamp, the world before it, and what a hand has set.
ROUGH, SHARP = 512, 2048  # Rows of the picture; it is twice as wide.
TINT = (0.78, 0.86, 1.0)  # The moon's in Bloodshot's sky.
NUMBERS = {
    "bright": ("Sky brightness", 1.0, 0.0, 4.0),
    "moonlight": ("Moonlight", 0.5, 0.0, 5.0),
    "turn": ("Moon direction (°)", 0.0, 0.0, 360.0),
    "high": ("Moon height (°)", 25.0, 0.0, 90.0),
    "phase": ("Moon phase", 1.0, 0.0, 1.0),
    "large": ("Moon size", 3.0, 1.0, 12.0),
    "stars": ("Stars", 1.0, 0.0, 4.0),
    "clouds": ("Clouds", 0.3, 0.0, 1.0),
    "wisps": ("High thin clouds", 0.2, 0.0, 1.0),
    "seed": ("Another one", 1.0, 1.0, 99.0),
}
AT_ONCE = {"bright", "moonlight"}  # These need no new picture.
WHOLE = {"seed"}


def kept(w):
    try:
        return json.loads(w[KEPT]) if w and KEPT in w else None
    except ValueError:
        return None


def where(scene):
    """A moon that is in the picture at first: a little left of where the camera looks, and above its middle."""
    o = scene.camera
    if o is None or o.type != "CAMERA":
        return {}
    ahead = o.matrix_world.to_3x3() @ Vector((0, 0, -1))
    if ahead.length < 1e-6:
        return {}
    ahead.normalize()
    frame = o.data.view_frame(scene=scene)
    half = math.atan(max(abs(p.y) for p in frame) / max(abs(frame[0].z), 1e-6)) if o.data.type == "PERSP" else 0.3
    return {"turn": round(math.degrees(math.atan2(ahead.x, ahead.y)) - 10) % 360, "high": round(min(max(math.degrees(math.asin(ahead.z) + 0.55 * half), 8), 60))}


def towards(n):
    """The way to the moon. Its direction counts like a compass: 0 along Blender's Y, 90 along X."""
    a, h = math.radians(n["turn"]), math.radians(n["high"])
    return Vector((math.sin(a) * math.cos(h), math.cos(a) * math.cos(h), math.sin(h)))


def lit_part(phase):
    """How much light the moon gives for how much of it is lit: a half moon gives far less than half."""
    x = math.pi * (1 - min(max(phase, 0.0), 1.0))  # The sun's angle behind it.
    return (math.sin(x) + (math.pi - x) * math.cos(x)) / math.pi


def told(scene):
    """What the window shows: a slider for each number, or none without a night sky."""
    k = kept(scene.world)
    if k is None and work is None:
        return {"kind": "", "sliders": []}
    n = work.numbers if work else k["numbers"]
    return {"kind": NAME, "doing": "Working out the sky" if work else "", "note": "", "sliders": [
        {"id": i, "label": s[0], "kind": "INT" if i in WHOLE else "FLOAT", "value": n.get(i, s[1]), "low": s[2], "high": s[3]} for i, s in NUMBERS.items()]}


class Work(sims.Work):
    """One picture at the program. A sharp one follows a rough one."""

    def __init__(self, scene, n, hand, rows):
        self.scene, self.name, self.kind, self.numbers, self.hand, self.rows = scene.name, "", NAME, n, hand, rows
        d = towards(n)
        self.begin({"what": "sky", "size": rows, "to": list(d), "phase": n["phase"], "large": n["large"], "stars": n["stars"], "clouds": n["clouds"], "wisps": n["wisps"], "seed": int(n["seed"])})

    def take(self):
        scene = bpy.data.scenes.get(self.scene)
        if scene is None:
            raise sims.NoSim("The scene is gone.")
        data = self.answer()
        w, h = (int(x) for x in np.frombuffer(data, "<u4", 2))
        put(scene, self.numbers, self.hand, np.frombuffer(data, "<f4", offset=8).reshape(h, w, 3))


work = None


def put(scene, n, hand, sky):
    h, w = sky.shape[:2]
    px = np.ones((h, w, 4), np.float32)
    px[..., :3] = sky
    image = bpy.data.images.new(NAME, w, h, float_buffer=True)
    image.pixels.foreach_set(px.ravel())
    image.update()
    # A rough one too, or a file saved in between would open with a black sky.
    image.pack()
    world, k = scene.world, kept(scene.world)
    if k is None:
        k = {"before": world.name if world else ""}
        if world:
            world.use_fake_user = True  # Still there to go back to.
        world = bpy.data.worlds.new(NAME)
        if world.node_tree is None:
            world.use_nodes = True
        scene.world = world
    t = world.node_tree
    back = next((x for x in t.nodes if x.type == "BACKGROUND"), None) or t.nodes.new("ShaderNodeBackground")
    end = next((x for x in t.nodes if x.type == "OUTPUT_WORLD" and x.is_active_output), None) or t.nodes.new("ShaderNodeOutputWorld")
    env = next((x for x in t.nodes if x.type == "TEX_ENVIRONMENT"), None)
    if env is None:
        env = t.nodes.new("ShaderNodeTexEnvironment")
        env.location = (back.location.x - 320, back.location.y)
    was, env.image = env.image, image
    if not back.inputs["Color"].is_linked:
        t.links.new(env.outputs["Color"], back.inputs["Color"])
    if not end.inputs["Surface"].is_linked:
        t.links.new(back.outputs[0], end.inputs["Surface"])
    if was and was.name.startswith(NAME) and not was.users:
        bpy.data.images.remove(was)
    world.color = (0.01, 0.013, 0.02)  # For the solid view.
    k |= {"numbers": n, "hand": hand}
    lamp = bpy.data.objects.get(k.get("lamp", ""))
    if lamp is None or lamp.type != "LIGHT":
        if "lamp" not in k:  # One that was deleted stays away.
            d = bpy.data.lights.new(LAMP, "SUN")
            d.color = TINT
            lamp = bpy.data.objects.new(LAMP, d)
            scene.collection.objects.link(lamp)
            k["lamp"] = lamp.name
        else:
            lamp = None
    world[KEPT] = json.dumps(k)
    shine(scene, world, lamp, n)


def shine(scene, world, lamp, n):
    """What needs no new picture."""
    back = next((x for x in world.node_tree.nodes if x.type == "BACKGROUND"), None)
    if back:
        back.inputs["Strength"].default_value = n["bright"]
    if lamp:
        lamp.matrix_world = Matrix.Translation(lamp.matrix_world.translation) @ towards(n).to_track_quat("Z", "Y").to_matrix().to_4x4()
        lamp.data.energy = n["moonlight"] * lit_part(n["phase"])
        lamp.data.angle = math.radians(0.52 * n["large"])


def numbers(given):
    odd = set(given) - set(NUMBERS)
    if odd:
        raise sims.NoSim(f"A night sky has no {', '.join(sorted(odd))}. It has {', '.join(NUMBERS)}.")
    return {i: min(max(float(given.get(i, s[1])), s[2]), s[3]) for i, s in NUMBERS.items()}


def make(scene, by_hand=True, over=False, **given):
    """Gives the scene a night sky, or changes some numbers of the one it has. The answer is whether that is done already;
    if not, `step` puts it into the scene once it is worked out."""
    global work
    k = kept(scene.world)
    now = work.numbers if work else k["numbers"] if k else None
    hand = set(work.hand if work else k.get("hand", []) if k else [])
    if by_hand:
        hand |= set(given)
    elif not over and now:
        fixed = [i for i in given if i in hand and abs(float(given[i]) - now.get(i, 0)) > 1e-4]
        if fixed:
            raise sims.NoSim(f"{', '.join(fixed)} was set by hand. It stays, unless the person asked for this change; then set over_hand_edits.")
    n = numbers((now or where(scene)) | given)
    changed = {i for i in NUMBERS if now is None or n[i] != now.get(i)}
    if k and not work and changed <= AT_ONCE:
        scene.world[KEPT] = json.dumps(k | {"numbers": n, "hand": sorted(hand)})
        shine(scene, scene.world, bpy.data.objects.get(k.get("lamp", "")), n)
        return True
    stop()
    work = Work(scene, n, sorted(hand), ROUGH)
    return False


def step():
    """Looks whether a picture is done. The answer is 1 for a rough one that was put into the scene, 2 for the last."""
    global work
    if work is None or work.process.poll() is None:
        return 0
    w, work = work, None
    try:
        w.take()
    finally:
        w.close()
    if w.rows == SHARP:
        return 2
    work = Work(bpy.data.scenes[w.scene], w.numbers, w.hand, SHARP)
    return 1


def stop():
    global work
    if work:
        work.close()
        work = None


def take_off(scene, by_hand=True, over=False):
    """Brings back the world there was before. The answer is whether there was a night sky."""
    k, busy = kept(scene.world), work is not None
    if k and not by_hand and not over and k.get("hand"):
        raise sims.NoSim("The person has set this sky up by hand. It stays, unless they asked for this; then set over_hand_edits.")
    stop()
    if k is None:
        return busy
    w = scene.world
    images = {x.image for x in w.node_tree.nodes if x.type == "TEX_ENVIRONMENT" and x.image and x.image.name.startswith(NAME)}
    lamp = bpy.data.objects.get(k.get("lamp", ""))
    before = bpy.data.worlds.get(k["before"]) if k["before"] else None
    scene.world = before
    if lamp and lamp.type == "LIGHT":
        d = lamp.data
        bpy.data.objects.remove(lamp)
        if not d.users:
            bpy.data.lights.remove(d)
    if not w.users:
        bpy.data.worlds.remove(w)
    for i in images:
        if not i.users:
            bpy.data.images.remove(i)
    return True
