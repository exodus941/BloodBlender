"""Sounds on Blender's timeline: worked out by the program, packed into the file, and put down as ordinary sound strips.

A sound lands on its mark: at the playhead, or on every hit of something that moves, found in its motion. Each strip
remembers how it was made, so that it can be made again another way. Instruments by Anomaly's Blood and Bloodshot (MIT).
"""
import json
import math
import os
import subprocess
import tempfile

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

from . import sims

PROGRAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "BloodBlender.exe")
KEPT = "bloodblender_sound"  # On the strip: the order it was made from.
# As `SOUNDS` in viewer/sound.blood; `tools/release.py` compares them. From LONG on they last as long as they are told to.
SOUNDS = ["Wood", "Glass", "Metal", "Bell", "Soft", "Heavy", "Drum", "Stamp", "Tick", "Whoosh", "Riser", "Strings", "Choir", "Brass", "Bronze"]
LONG = SOUNDS[9:]
MOST = 400  # Hits in one strip.


class NoSound(Exception):
    """Why there is no sound, in words for a person or an AI."""


def lead(kind, seconds):
    """How long a sound begins before its mark."""
    return seconds if kind == "Riser" else seconds * 0.5 if kind == "Whoosh" else seconds * 0.35 if kind in LONG else 0.05


def fps(scene):
    return scene.render.fps / scene.render.fps_base


def strips(scene):
    e = scene.sequence_editor
    return [s for s in e.strips if KEPT in s] if e else []


def told(scene):
    """What the window and an AI hear of each: its mark is a frame."""
    out = []
    for s in strips(scene):
        o = json.loads(s[KEPT])
        out.append({"name": s.name, "kind": o["kind"], "frame": round(s.frame_start + o["lead"] * fps(scene) + o["first"], 2), "pitch": o["pitch"], "seconds": o["seconds"],
                    "room": o["room"], "volume": round(s.volume, 3), "hits": len(o["hits"]), "of": o.get("of", [])})
    return out


def make(scene, order, frame, volume, channel=0):
    """A strip that is heard on `frame`, on a channel with room for it. Its sound is packed into the file."""
    # A strip starts on a whole frame. What is left of the way to the mark is quiet at the start of the sound.
    start = math.floor(frame - order["lead"] * fps(scene) + 1e-6)
    order = order | {"lead": (frame - start) / fps(scene)}
    with tempfile.TemporaryDirectory(prefix="bloodblender-") as d:
        ask, wav = os.path.join(d, "order.json"), os.path.join(d, order["kind"].lower() + ".wav")
        with open(ask, "w", encoding="utf-8") as f:
            json.dump({k: order[k] for k in ("kind", "hits", "lead", "seconds", "pitch", "room")}, f)
        try:
            r = subprocess.run([PROGRAM, "--sound", ask, wav], capture_output=True, text=True, encoding="utf-8", timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as e:
            raise NoSound(f"The sound could not be made: {e}") from None
        if r.returncode or not os.path.exists(wav):
            raise NoSound(r.stderr.strip() or "The sound could not be made.")
        editor = scene.sequence_editor or scene.sequence_editor_create()
        # Blender reads how long it is from the file, so the strip is made while there is one. High up, nothing is in its way.
        s = editor.strips.new_sound(order["kind"], wav, 100, start)
        others = [x for x in editor.strips if x != s]
        while not channel or any(x.channel == channel and x.frame_final_start < s.frame_final_end and x.frame_final_end > s.frame_final_start for x in others):
            channel += 1
        s.channel = channel
        s.sound.pack()
        s.sound.name = order["kind"]
        # The file is gone in a moment, and what is packed needs no path of this computer's.
        s.sound.filepath = "//" + os.path.basename(wav)
        s.volume = volume
        s[KEPT] = json.dumps(order)
        return s


def drop(scene, s):
    was = s.sound
    scene.sequence_editor.strips.remove(s)
    if was and not was.users:
        bpy.data.sounds.remove(was)


def order_of(kind, pitch=1.0, seconds=1.0, room=0.0):
    if kind not in SOUNDS:
        raise NoSound(f"There is no sound {kind}. There are {', '.join(SOUNDS)}.")
    seconds = min(max(float(seconds), 0.1), 30.0)
    return {"kind": kind, "pitch": min(max(float(pitch), 0.25), 4.0), "seconds": seconds, "room": min(max(float(room), 0.0), 1.0), "lead": lead(kind, seconds)}


def add(scene, kind, frame, volume=1.0, **how):
    order = order_of(kind, **how) | {"hits": [[0.0, 0.0, 0.0, 1.0]], "first": 0.0}
    return make(scene, order, frame, volume)


def add_hits(scene, kind, objects, volume=1.0, **how):
    """One strip with a sound on every hit of these. Louder where it hits harder, and heard from where it is seen."""
    found = hits_of(scene, objects)
    if not found:
        names = ", ".join(o.name for o in objects)
        raise NoSound(f"{names} hits nothing on this timeline." if len(objects) == 1 else f"None of {names} hits anything on this timeline.")
    first = found[0][0]
    rate = fps(scene)
    order = order_of(kind, **how) | {"hits": [[round((f - first) / rate, 5), level, pan, pitch] for f, level, pan, pitch in found], "first": 0.0, "of": [o.name for o in objects]}
    return make(scene, order, first, volume)


def again(scene, name, volume=None, kind=None, **how):
    """Makes a strip's sound another way, on the same mark."""
    s = next((s for s in strips(scene) if s.name == name), None)
    if s is None:
        raise NoSound(f"There is no sound {name} on the timeline.")
    if volume is not None:
        s.volume = volume
    old = json.loads(s[KEPT])
    new = old | order_of(kind or old["kind"], **{k: how.get(k, old[k]) for k in ("pitch", "seconds", "room")})
    if new | {"lead": 0} == old | {"lead": 0}:
        return s
    x = make(scene, new, s.frame_start + old["lead"] * fps(scene), s.volume, s.channel)
    x.pan, x.mute = s.pan, s.mute
    # Keyframes on its volume find it by its name. One that was called after its kind is called after the new one.
    keep, x.name = s.name, "bloodblender new"
    drop(scene, s)
    x.name = keep if keep.split(".")[0] != old["kind"] else new["kind"]
    return x


def take_off(scene, name):
    s = next((s for s in strips(scene) if s.name == name), None)
    if s:
        drop(scene, s)
    return s is not None


BENDS = {"MESH_CACHE", "CLOTH", "SOFT_BODY", "NODES", "ARMATURE", "FLUID"}


def moving(objects):
    """What is seen of these: a simulation's pieces or its result stand for what they were made from."""
    out = []
    for o in objects:
        k = sims.kept(o)
        made = [bpy.data.objects.get(n) for n in k["objects"]] if k else []
        made = [x for x in made if x and x.type == "MESH"]
        for x in made if made and (o.hide_viewport or o.hide_render) else [o]:
            if x not in out:
                out.append(x)
    return out


def middle(o, deps):
    """Where a thing is. One that bends moves without its origin."""
    e = o.evaluated_get(deps)
    if o.type != "MESH" or not any(m.type in BENDS and m.show_viewport for m in o.modifiers):
        return e.matrix_world.translation.copy()
    m = e.to_mesh()
    co = np.empty(len(m.vertices) * 3, np.float32)
    m.vertices.foreach_get("co", co)
    e.to_mesh_clear()
    return e.matrix_world @ Vector(co.reshape(-1, 3).mean(0).tolist()) if len(co) else e.matrix_world.translation.copy()


def hits_of(scene, objects):
    """Every sudden change of speed: its frame, how loud, how far left or right in the picture, and a slight change of pitch."""
    objects = moving(objects)
    now, paths, seen, rate = scene.frame_current, {o.name: [] for o in objects}, {o.name: [] for o in objects}, fps(scene)
    first, last = scene.frame_start, min(scene.frame_end, scene.frame_start + 5000)
    try:
        for f in range(first, last + 1):
            scene.frame_set(f)
            deps = bpy.context.evaluated_depsgraph_get()
            for o in objects:
                p = middle(o, deps)
                paths[o.name].append(p)
                seen[o.name].append(min(max((world_to_camera_view(scene, scene.camera, p).x - 0.5) * 1.6, -1.0), 1.0) if scene.camera else 0.0)
        found = [(first + f, hard, name) for name, p in paths.items() for f, hard in jolts(p, 1.0 / rate)]
        found.sort()
        # Of a rattle, only what is loud enough to be heard.
        top = max((h for _, h, _ in found), default=0.0)
        found = [x for x in found if x[1] > top * 0.03]
        if len(found) > MOST:
            floor = sorted((h for _, h, _ in found), reverse=True)[MOST - 1]
            found = [x for x in found if x[1] >= floor][:MOST]
        out = []
        for i, (f, hard, name) in enumerate(found):
            pan = seen[name][min(int(f) - first, len(seen[name]) - 1)]
            # Two hits of one thing never sound quite the same.
            out.append((f, round(20.0 * math.log10(hard / top), 2), round(pan, 3), round(1.0 + 0.04 * math.sin(i * 2.4), 4)))
        return out
    finally:
        scene.frame_set(now)


def jolts(p, dt):
    """Where a path bends more sharply than its surroundings: frames from its start, with parts, and the jump in speed."""
    v = [(b - a) / dt for a, b in zip(p, p[1:])]
    pull = [y - x for x, y in zip(v, v[1:])]  # What each frame adds to the speed, such as gravity.
    seen = [(0.0, None, None)] * len(v)
    for k in range(1, len(v) - 1):
        # The usual pull around here is the middle one of the nearest ten, which a hit or two do not change.
        r = min(4, k - 1, len(pull) - 1 - k)
        if r < 2:
            continue
        near = pull[k - 1 - r:k + 1 + r]
        usual = Vector(sorted(x[i] for x in near)[len(near) // 2] for i in range(3))
        jump = v[k + 1] - v[k - 1] - usual * 2.0
        if jump.length > max(0.35, sorted(x.length for x in near)[len(near) // 2] * 1.5):
            seen[k] = (jump.length, jump, usual)
    out = []
    for k in range(1, len(v) - 1):
        hard, jump, usual = seen[k]
        if not hard or hard < seen[k - 1][0] or hard <= seen[k + 1][0]:
            continue
        # Along the way it was knocked, the path before and the path after cross at the moment of the hit.
        way = jump / hard
        a0, a1 = (v[k - 1] + usual).dot(way), (v[k + 1] - usual).dot(way)
        t = (p[k + 1].dot(way) - p[k].dot(way) - a1 * dt) / (a0 - a1) / dt if abs(a0 - a1) > 1e-6 else 0.5
        out.append((k + min(max(t, 0.0), 1.0), hard))
    return out
