"""The first runs in Blender: a short list in the sidebar, ticked as each thing is done, and the sidebar opened at it once."""
import json
import os
import textwrap

import bpy

TIMES = 3
STEPS = (
    ("open", "Press Open preview above", "A ray traced window opens beside Blender."),
    ("here", "Move something here", "Select it, press G. It moves in the preview too."),
    ("there", "Move something in the preview", "Click it there and drag an arrow. It moves here."),
    ("undo", "Undo", "Ctrl Z in either window takes back the last step."),
)
FACTS = (
    ("The red frame marks what the preview shows.", "SHADING_BBOX"),
    ("The switch in the preview sets who leads.", "FILE_REFRESH"),
    ("What it makes are Blender's own things, yours to edit.", "MODIFIER"),
)


class State:
    def __init__(self):
        self.done, self.shown = set(), False
        self.at = None  # What was selected last, and where it stood.


state = State()


def path():
    return os.path.join(bpy.utils.user_resource("CONFIG", create=True), "bloodblender_welcome.json")


def read():
    try:
        with open(path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write(d):
    try:
        with open(path(), "w", encoding="utf-8") as f:
            json.dump(d, f)
    except OSError:
        pass


def begin():
    """Counts this run of Blender, and not each time the add-on is read again in it."""
    d = read()
    if d.get("off"):
        return
    if d.get("run") != os.getpid():
        d["run"], d["times"] = os.getpid(), int(d.get("times", 0)) + 1
        write(d)
    state.shown = d["times"] <= TIMES
    if state.shown and not d.get("seen"):
        bpy.app.timers.register(lead_there, first_interval=1.0)


def lead_there(tries=[0]):
    """Opens the sidebar at the tab Blood, once ever: no one would look for it there."""
    tries[0] += 1
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type != "VIEW_3D":
                continue
            area.spaces.active.show_region_ui = True
            side = next((r for r in area.regions if r.type == "UI"), None)
            try:
                side.active_panel_category = "Blood"
            except (AttributeError, TypeError):
                # Its tabs are only there once it was drawn.
                area.tag_redraw()
                return 0.3 if tries[0] < 20 else None
            area.tag_redraw()
            write(read() | {"seen": True})
            return None
    return 1.0 if tries[0] < 20 else None


def tick(what):
    if state.shown and what not in state.done:
        state.done.add(what)
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()


def moved(deps):
    """Whether the person has just moved the thing that is selected."""
    o = bpy.context.view_layer.objects.active
    if o is None or not any(u.is_updated_transform and isinstance(u.id, bpy.types.Object) and u.id.original == o for u in deps.updates):
        return False
    now, was = (o.name, [round(v, 4) for row in o.matrix_world for v in row]), state.at
    state.at = now
    # Something new comes with a place of its own, and was not moved there.
    return was is not None and was[0] == now[0] and was[1] != now[1]


class BLOOD_OT_welcome(bpy.types.Operator):
    bl_idname = "blood.welcome"
    bl_label = "Show the guide"
    bl_description = "Shows or puts away the short guide to BloodBlender"
    off: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, _):
        state.shown = not self.off
        if self.off:
            write(read() | {"off": True})
        else:
            state.done.clear()
        return {"FINISHED"}


class BLOOD_PT_welcome(bpy.types.Panel):
    bl_label = "Getting started"
    bl_space_type, bl_region_type, bl_category = "VIEW_3D", "UI", "Blood"
    bl_order = 1

    @classmethod
    def poll(cls, _):
        return state.shown

    def draw(self, context):
        # Blender cuts a line that is too long, so it is broken here, by the width there is.
        wide = max(18, int((context.region.width / context.preferences.system.ui_scale - 64) / 6.2))

        def say(to, words, icon="NONE", indent=False):
            for i, line in enumerate(textwrap.wrap(words, wide)):
                to.label(text=line, icon=icon if i == 0 else "BLANK1" if icon != "NONE" or indent else "NONE")

        col = self.layout.column(align=True)
        say(col, "The preview and Blender show one scene. Move something in either, and it moves in both.")
        for name, label, then in STEPS:
            col = self.layout.column(align=True)
            did = name in state.done
            say(col, label, "CHECKMARK" if did else "RADIOBUT_OFF")
            sub = col.column(align=True)
            sub.active = False
            for line in textwrap.wrap(then, wide):
                sub.label(text=line, icon="BLANK1")
        col = self.layout.column(align=True)
        for words, icon in FACTS:
            say(col, words, icon)
        self.layout.operator("blood.welcome", text="Got it, do not show again", icon="CHECKMARK").off = True


CLASSES = (BLOOD_OT_welcome, BLOOD_PT_welcome)
