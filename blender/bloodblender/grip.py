"""Gives a camera's move weight, with BloodGrip by Pablo Thiermann (MIT, see NOTICES.txt).

The camera's own keyframes are the marks: when it stands where, and looks where. BloodGrip works out the move and the
body that carries it. The result goes into actions of its own, a keyframe for each frame. The marks stay in the file, so
the move can be made again another way, or taken off.

Blender has Z up and a camera looks along its -Z. BloodGrip has Y up, and pan 0 looks along Blender's +Y.
"""
import hashlib
import json
import math
import os
import subprocess
import tempfile

import bpy
from mathutils import Matrix, Vector

KEPT = "bloodblender_grip"
SUPPORTS = ("Shoulder", "Hip", "Stabilizer", "LowStabilizer", "Trinity", "Gimbal", "Dolly", "Slider", "Pedestal", "Crane", "Jib", "Head", "Drone", "Fpv",
            "Vehicle", "ArmCar", "Lock", "Virtual")
PROGRAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "BloodBlender.exe")


class NoTake(Exception):
    """Why there is no take, for a person or an AI to read."""


def there(v):
    return [v[0], v[2], -v[1]]


def back(v):
    return Vector((v[0], -v[2], v[1]))


def curves(x):
    from . import ai
    return ai.curves_of(x)


def sum_of(cam):
    """What the keyframes amount to, to see whether a hand changed them."""
    h = hashlib.sha1()
    for x in (cam, cam.data):
        for f in sorted(curves(x), key=lambda f: (f.data_path, f.array_index)):
            h.update(f"{f.data_path}{f.array_index}".encode())
            for k in f.keyframe_points:
                h.update(f"{k.co[0]:.2f} {k.co[1]:.4f}".encode())
    return h.hexdigest()


def kept(cam):
    return json.loads(cam[KEPT]) if KEPT in cam else None


def by_hand(cam):
    """Whether someone changed the move after it was made."""
    k = kept(cam)
    return bool(k) and k["sum"] != sum_of(cam)


def moment(frame):
    bpy.context.scene.frame_set(math.floor(frame), subframe=frame - math.floor(frame))


def ahead(cam, at, way):
    """How far away lies what the camera looks at."""
    d = cam.data.dof
    if d.focus_object:
        return max((d.focus_object.matrix_world.translation - at).dot(way), 0.1)
    if d.use_dof:
        return max(d.focus_distance, 0.1)
    hit, place, *_ = bpy.context.scene.ray_cast(bpy.context.evaluated_depsgraph_get(), at + way * max(cam.data.clip_start, 0.01), way)
    return max((place - at).length, 0.5) if hit else 5.0


def marks(cam):
    """The camera's keyframes as marks, on the scene's frames."""
    paths = {"location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle"}
    times = sorted({round(k.co[0], 3) for f in curves(cam) if f.data_path in paths for k in f.keyframe_points})
    s = bpy.context.scene
    steps = []
    for t in times or [s.frame_start]:
        moment(t)
        m = cam.matrix_world
        at, way, right, up = m.translation.copy(), -m.col[2].xyz.normalized(), m.col[0].xyz.normalized(), m.col[1].xyz.normalized()
        steps.append({"do": "mark", "frame": t, "eye": list(at), "look": list(at + way * ahead(cam, at, way))})
        roll = math.degrees(math.atan2(-right.z, up.z)) if abs(way.z) < 0.99 else 0.0
        if abs(roll) > 0.5:
            steps.append({"do": "roll", "frame": t, "value": roll})
    lens = sorted((k.co[0], k.co[1]) for f in curves(cam.data) if f.data_path == "lens" for k in f.keyframe_points)
    for (a, _), (b, mm) in zip(lens, lens[1:]):
        steps.append({"do": "zoom", "frame": a, "to": b, "value": mm})
    return steps, (lens[0][1] if lens else cam.data.lens)


def place(v, frame, what):
    """Three numbers, or the name of an object: where that is at a frame."""
    if isinstance(v, str):
        o = bpy.context.scene.objects.get(v)
        if o is None:
            raise NoTake(f"There is no object {v} for `{what}`.")
        moment(frame)
        return list(o.matrix_world.translation)
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        raise NoTake(f"`{what}` is three numbers or an object's name.")
    return [float(x) for x in v]


def note_of(cam, how, steps, mm):
    """The shot as BloodGrip reads it: seconds from the scene's first frame, and its own axes."""
    s, r, d = bpy.context.scene, bpy.context.scene.render, cam.data
    fps = r.fps / r.fps_base
    sec = lambda f: (float(f) - s.frame_start) / fps
    out = []
    for x in steps:
        do = x.get("do", "")
        first = float(x.get("frame", s.frame_start))
        last = float(x.get("to", first))
        c = {"do": do, "at": sec(first), "to": sec(last)}
        for k in ("value", "support", "size", "tall", "round", "above"):
            if k in x:
                c[k] = x[k]
        if do in {"follow", "trail"}:
            o = bpy.context.scene.objects.get(str(x.get("object")))
            if o is None:
                raise NoTake(f"`{do}` needs the name of an object to go with.")
            path = []
            n = max(int(last - first), 1)
            for i in range(n + 1):
                moment(first + (last - first) * i / n)
                path.append(there(o.matrix_world.translation + Vector((0, 0, float(x.get("height", 0))))))
            c["path"] = path
            off = x.get("offset", [0, -3, 0])
            # Beside, behind and above it, or along the scene's axes.
            c["eye"] = [float(off[0]), float(off[2]), -float(off[1])] if do == "trail" else there([float(v) for v in off])
        else:
            for k in ("eye", "look"):
                if x.get(k) is not None:
                    c[k] = there(place(x[k], last if do in {"pan", "whip", "pull"} else first, k))
        out.append(c)
    wide, high = r.resolution_x * r.pixel_aspect_x, r.resolution_y * r.pixel_aspect_y
    note = {"support": how.get("support", "Shoulder"), "from": 0.0, "to": sec(s.frame_end), "fps": fps, "frames": s.frame_end - s.frame_start + 1, "mm": float(how.get("mm", mm)),
            "gate": d.sensor_width, "stop": d.dof.aperture_fstop if d.dof.use_dof else 0.0, "aspect": wide / high, "steps": out}
    for k in ("shake", "kg", "rough", "seed", "ease", "lenses"):
        if k in how:
            note[k] = how[k]
    if how.get("arm") is not None:
        note["arm"] = there(place(how["arm"], s.frame_start, "arm"))
    return note


def work_out(note):
    with tempfile.TemporaryDirectory() as t:
        a, b = os.path.join(t, "shot.json"), os.path.join(t, "take.json")
        with open(a, "w", encoding="utf-8") as f:
            json.dump(note, f)
        try:
            subprocess.run([PROGRAM, "--grip", a, b], creationflags=0x08000000, timeout=60)
            with open(b, encoding="utf-8") as f:
                take = json.load(f)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            raise NoTake("The move could not be worked out.") from None
    if take["error"]:
        raise NoTake(take["error"])
    return take


def matrix_of(p):
    pan, tilt, roll = (math.radians(x) for x in p[3:6])
    way = Vector((math.sin(pan) * math.cos(tilt), math.cos(pan) * math.cos(tilt), math.sin(tilt)))
    right = Vector((math.cos(pan), -math.sin(pan), 0.0))
    up = right.cross(way)
    right, up = right * math.cos(roll) - up * math.sin(roll), up * math.cos(roll) + right * math.sin(roll)
    m = Matrix((right, up, -way)).transposed().to_4x4()
    m.translation = back(p[:3])
    return m


def lay(x, path, frames, rows):
    """A keyframe for each frame, on every channel of a path."""
    x.keyframe_insert(path, frame=frames[0])
    for f in [f for f in curves(x) if f.data_path == path]:
        k = f.keyframe_points
        k.add(len(frames) - len(k))
        k.foreach_set("co", [v for t, r in zip(frames, rows) for v in (t, r[f.array_index])])
        for p in k:
            p.interpolation = "LINEAR"
        f.update()


def take_off(cam):
    """Back to the marks."""
    k = kept(cam)
    if not k:
        return False
    for x, name in ((cam, k["action"]), (cam.data, k["lens_action"])):
        if x.animation_data:
            made = x.animation_data.action
            x.animation_data.action = bpy.data.actions.get(name) if name else None
            if made and made.name in k["made"] and made.users == 0:
                bpy.data.actions.remove(made)
    cam.matrix_world = Matrix([k["at"][i:i + 4] for i in range(0, 16, 4)])
    cam.data.lens, cam.data.dof.focus_distance = k["lens"], k["focus"]
    del cam[KEPT]
    moment(bpy.context.scene.frame_current)
    return True


def give(cam, how, steps=None):
    """Makes the take and writes it into the camera. The answer is BloodGrip's report, and whether it found no fault."""
    if cam.parent or cam.constraints:
        raise NoTake(f"{cam.name} hangs on something else. Clear its parent and constraints first.")
    s, now = bpy.context.scene, bpy.context.scene.frame_current
    before = kept(cam)
    if before:
        take_off(cam)
        if steps is None:
            steps = before["steps"] if before["given"] else None
    given = steps is not None
    try:
        found, mm = marks(cam)
        steps = steps if given else found
        if any(x.get("do") == "pull" for x in steps) and cam.data.dof.focus_object:
            raise NoTake(f"{cam.name} focuses on {cam.data.dof.focus_object.name}. Clear that before a pull.")
        take = work_out(note_of(cam, how, steps, mm))
        moment(s.frame_start)
        keep = {"how": how, "steps": steps, "given": given, "at": [v for r in cam.matrix_world for v in r], "lens": cam.data.lens, "focus": cam.data.dof.focus_distance}
        for x, k in ((cam, "action"), (cam.data, "lens_action")):
            a = x.animation_data and x.animation_data.action
            keep[k] = a.name if a else ""
            if a:
                a.use_fake_user = True  # The marks stay in the file.
        frames, poses = list(range(s.frame_start, s.frame_end + 1)), take["poses"]
        ms = [matrix_of(p) for p in poses]
        made = bpy.data.actions.new(f"{cam.name} {how.get('support', 'Shoulder')}")
        cam.animation_data_create().action = made
        lay(cam, "location", frames, [m.translation for m in ms])
        if cam.rotation_mode == "QUATERNION":
            rows = [m.to_quaternion() for m in ms]
            for a, b in zip(rows, rows[1:]):
                b.make_compatible(a)
            lay(cam, "rotation_quaternion", frames, rows)
        else:
            if cam.rotation_mode == "AXIS_ANGLE":
                cam.rotation_mode = "XYZ"
            rows = []
            for m in ms:
                rows.append(m.to_euler(cam.rotation_mode, rows[-1]) if rows else m.to_euler(cam.rotation_mode))
            lay(cam, "rotation_euler", frames, rows)
        keep["made"] = [made.name]
        zooms = max(p[7] for p in poses) - min(p[7] for p in poses) > 0.01
        pulls = cam.data.dof.use_dof and not cam.data.dof.focus_object
        if zooms or pulls:
            lens = bpy.data.actions.new(f"{cam.name} lens")
            cam.data.animation_data_create().action = lens
            keep["made"].append(lens.name)
            if zooms:
                lay(cam.data, "lens", frames, [[p[7]] for p in poses])
            if pulls:
                lay(cam.data, "dof.focus_distance", frames, [[max(p[6], 0.01)] for p in poses])
        elif abs(poses[0][7] - cam.data.lens) > 0.01:
            cam.data.lens = poses[0][7]
        keep["sum"] = sum_of(cam)
        cam[KEPT] = json.dumps(keep)
        return take["report"], take["clean"]
    finally:
        moment(now)


def trouble(report):
    """The first fault of a report, in one line."""
    return next((" ".join(l.split()) for l in report.splitlines() if l.startswith("FAULT")), "")
