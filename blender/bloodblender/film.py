"""The window's film looks on Blender's own render: one node group in the compositor, with a slider for each number.

After Bloodshot's CinemaGrade by Anomaly (MIT, https://github.com/anomalyco/bloodshot). The steps and their order are
those of `viewer/film_look.blood`, so that both pictures agree. The grain is Blender's noise, of the same strength and size.
"""
import json

import bpy

GROUP = "BloodBlender film"
KEPT = "bloodblender_film"  # On the node: which look, how much of it, and how the scene showed its colours before.

# The same numbers as `stock` in `viewer/film_look.blood`; `tools/release.py` compares them.
FIELDS = {
    "glow_from": ("Glow from", 100.0, 0, 100), "glow": ("Glow", 0.0, 0, 1), "radius": ("Glow radius", 14.0, 1, 200),
    "halo_from": ("Halation from", 100.0, 0, 100), "halo": ("Halation", 0.0, 0, 1), "halo_red": ("Halation warmth", 0.0, 0, 1),
    "fringe": ("Colour fringe", 0.0, 0, 10), "vignette": ("Vignette", 0.0, 0, 2),
    "grain": ("Grain", 0.0, 0, 0.5), "grain_size": ("Grain size", 1.6, 1, 10), "grain_colour": ("Grain colour", 0.2, 0, 1),
    "soft": ("Softness", 0.0, 0, 10), "soft_corner": ("Softness at the corners", 0.0, 0, 10), "barrel": ("Barrel", 0.0, -0.2, 0.2),
    "toe": ("Shadow lift", 0.0, 0, 0.2), "toe_warmth": ("Shadow warmth", 0.0, -1, 1), "dye": ("Dye", 0.0, 0, 1), "warmth": ("Print warmth", 0.0, -1, 1),
    "weave": ("Gate weave", 0.0, 0, 5), "flicker": ("Flicker", 0.0, 0, 0.2), "contrast": ("Contrast", 1.0, 0.5, 2),
}
LOOKS = {
    "AgX, as Blender": {},
    "500T, 35 mm": dict(glow_from=2.2, glow=0.018, radius=14.0, halo_from=2.4, halo=0.032, halo_red=0.28, fringe=0.20, vignette=0.12, grain=0.020, grain_size=1.8, grain_colour=0.28, soft=0.45, soft_corner=0.35, barrel=-0.005, toe=0.018, toe_warmth=0.16, dye=0.20, warmth=0.10, weave=0.20, flicker=0.004, contrast=1.07),
    "1980s, 35 mm": dict(glow_from=2.0, glow=0.028, radius=18.0, halo_from=2.1, halo=0.055, halo_red=0.42, fringe=0.38, vignette=0.16, grain=0.028, grain_size=2.2, grain_colour=0.36, soft=0.72, soft_corner=0.60, barrel=-0.009, toe=0.028, toe_warmth=0.48, dye=0.24, warmth=0.18, weave=0.30, flicker=0.006, contrast=1.04),
    "Warm print": dict(glow_from=2.3, glow=0.020, radius=14.0, halo_from=2.5, halo=0.036, halo_red=0.25, fringe=0.16, vignette=0.15, grain=0.017, grain_size=1.6, grain_colour=0.24, soft=0.35, soft_corner=0.25, barrel=-0.004, toe=0.015, toe_warmth=-0.36, dye=0.30, warmth=0.26, weave=0.16, flicker=0.003, contrast=1.13),
    "Cool print": dict(glow_from=2.5, glow=0.014, radius=14.0, halo_from=2.8, halo=0.022, halo_red=0.20, fringe=0.14, vignette=0.12, grain=0.016, grain_size=1.6, grain_colour=0.20, soft=0.35, soft_corner=0.22, barrel=-0.004, toe=0.016, toe_warmth=-0.48, dye=0.22, warmth=-0.26, weave=0.16, flicker=0.003, contrast=1.11),
    "Super 16": dict(glow_from=1.9, glow=0.032, radius=18.0, halo_from=2.0, halo=0.065, halo_red=0.48, fringe=0.48, vignette=0.20, grain=0.038, grain_size=2.8, grain_colour=0.40, soft=0.85, soft_corner=0.75, barrel=-0.012, toe=0.025, toe_warmth=0.26, dye=0.26, warmth=0.08, weave=0.45, flicker=0.008, contrast=1.05),
}
# What grows and shrinks with how much of the look shows. The rest stays.
SCALED = {"glow", "halo", "fringe", "vignette", "grain", "soft", "soft_corner", "barrel", "toe", "dye", "warmth", "weave", "flicker"}


def numbers(look, amount):
    s = {k: v[1] for k, v in FIELDS.items()} | LOOKS[look]
    return {k: 1.0 + (v - 1.0) * amount if k == "contrast" else v * amount if k in SCALED else v for k, v in s.items()}


# ── Sums as nodes ────────────────────────────────────────────────────────────

class V:
    """An output socket that sums can be done with. Each step is a node; `three` for a colour or a vector."""

    def __init__(self, tree, socket, three=False):
        self.tree, self.socket, self.three = tree, socket, three

    def do(self, op, *others, flip=False):
        all_ = [self, *others]
        if flip:
            all_.reverse()
        three = any(isinstance(x, V) and x.three for x in all_)
        n = self.tree.nodes.new("ShaderNodeVectorMath" if three else "ShaderNodeMath")
        n.operation = op
        for s, x in zip(n.inputs, all_):
            if isinstance(x, V):
                self.tree.links.new(x.socket, s)
            else:
                s.default_value = (x if isinstance(x, tuple) else (x,) * 3) if three else x
        return V(self.tree, n.outputs["Vector" if three else "Value"], three)

    def __add__(self, o): return self.do("ADD", o)
    def __radd__(self, o): return self.do("ADD", o, flip=True)
    def __sub__(self, o): return self.do("SUBTRACT", o)
    def __rsub__(self, o): return self.do("SUBTRACT", o, flip=True)
    def __mul__(self, o): return self.do("MULTIPLY", o)
    def __rmul__(self, o): return self.do("MULTIPLY", o, flip=True)
    def __truediv__(self, o): return self.do("DIVIDE", o)
    def __rtruediv__(self, o): return self.do("DIVIDE", o, flip=True)
    def max(self, o): return self.do("MAXIMUM", o)
    def min(self, o): return self.do("MINIMUM", o)
    def clamp(self): return self.max(0.0).min(1.0)

    def exp(self):
        assert not self.three
        return self.do("EXPONENT")

    def above(self, o):
        assert not self.three
        return self.do("GREATER_THAN", o)

    def step(self, a, b):
        """Smoothstep."""
        n = self.tree.nodes.new("ShaderNodeMapRange")
        n.interpolation_type = "SMOOTHSTEP"
        n.inputs["From Min"].default_value, n.inputs["From Max"].default_value = a, b
        self.tree.links.new(self.socket, n.inputs["Value"])
        return V(self.tree, n.outputs["Result"])

    def split(self):
        n = self.tree.nodes.new("ShaderNodeSeparateXYZ")
        self.tree.links.new(self.socket, n.inputs[0])
        return [V(self.tree, s) for s in n.outputs[:3]]


def join(t, *xyz):
    n = t.nodes.new("ShaderNodeCombineXYZ")
    for s, x in zip(n.inputs, xyz):
        if isinstance(x, V):
            t.links.new(x.socket, s)
        else:
            s.default_value = x
    return V(t, n.outputs[0], True)


def mix(a, b, k):
    return a + (b - a) * k


def luma(c):
    r, g, b = c.split()
    return r * 0.2126 + g * 0.7152 + b * 0.0722


def group():
    """The node group, made once a file."""
    t = bpy.data.node_groups.get(GROUP)
    if t:
        return t
    t = bpy.data.node_groups.new(GROUP, "CompositorNodeTree")
    t.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    t.interface.new_socket("Image", in_out="INPUT", socket_type="NodeSocketColor")
    for name, start, low, high in [("Exposure", 0.0, -10, 10), *FIELDS.values()]:
        s = t.interface.new_socket(name, in_out="INPUT", socket_type="NodeSocketFloat")
        s.default_value, s.min_value, s.max_value = start, low, high
    new, link = t.nodes.new, t.links.new
    start = new("NodeGroupInput")
    p = {k: V(t, start.outputs[v[0]]) for k, v in FIELDS.items()}
    image = V(t, start.outputs["Image"], True)

    def node(kind, *into, **settings):
        n = new(kind)
        for k, v in settings.items():
            setattr(n, k, v)
        for s, x in into:
            if isinstance(x, V):
                link(x.socket, n.inputs[s])
            else:
                n.inputs[s].default_value = x
        return n

    info = node("CompositorNodeImageInfo", ("Image", image))
    wide, high, _ = V(t, info.outputs["Dimensions"], True).split()
    scale, asp = high / 1080.0, wide / high
    at = node("CompositorNodeImageCoordinates", ("Image", image))
    uv = V(t, at.outputs["Normalized"], True)
    x, y, _ = uv.split()
    dx, dy = (x - 0.5) * asp, y - 0.5
    r2 = (dx * dx + dy * dy) / ((asp * asp + 1.0) * 0.25)
    frame = V(t, new("CompositorNodeSceneTime").outputs["Frame"])

    def chance(k):
        """A number for this frame, between -1 and 1, mostly near 0."""
        a = node("ShaderNodeTexWhiteNoise", ("W", frame + 17.3 * k), noise_dimensions="1D")
        b = node("ShaderNodeTexWhiteNoise", ("W", frame + 17.3 * k + 5.7), noise_dimensions="1D")
        return V(t, a.outputs["Value"]) + V(t, b.outputs["Value"]) - 1.0

    # Lens and gate: where each pixel's light comes from.
    k1 = p["barrel"]
    grow = (1.0 - k1 * r2) / (1.0 - k1.min(0.0))
    sx = (x - 0.5) * grow + 0.5 + chance(1) * p["weave"] * scale / wide
    sy = (y - 0.5) * grow + 0.5 + chance(2) * p["weave"] * scale / high

    def seen(u, v):
        n = node("CompositorNodeMapUV", ("Image", image), ("UV", join(t, u, v, 1.0)))
        n.inputs["Interpolation"].default_value = "Bilinear"
        for s in ("Extension X", "Extension Y"):
            n.inputs[s].default_value = "Extend"
        return V(t, n.outputs["Image"], True)

    def blur(c, sigma):
        """Blender's Gaussian is a third as wide as the size it is given."""
        size = (sigma * 3.0)
        n = node("CompositorNodeBlur", ("Image", c), ("Size", join(t, size, size, 0.0)))
        n.inputs["Type"].default_value = "Gaussian"
        return V(t, n.outputs["Image"], True)

    first = seen(sx, sy)
    # Two blurs, for the middle and the corners, and the place between them.
    soft = mix(blur(first, p["soft"] * scale), blur(first, (p["soft"] + p["soft_corner"]) * scale), r2.min(1.0))
    away = r2 * p["fringe"] * scale / (dx * dx + dy * dy).max(1e-12).do("SQRT")
    ox, oy = dx * away / wide, dy * away / high
    r, g, b = soft.split()
    fr, _, fb = first.split()
    c = join(t, r + seen(sx - ox, sy - oy).split()[0] - fr, g, b + seen(sx + ox, sy + oy).split()[2] - fb).max(0.0)
    ev = V(t, start.outputs["Exposure"])
    c = c * ev.do("POWER", 2.0, flip=True)

    # Glow and halation: what is bright, spread out.
    lit = (first * ev.do("POWER", 2.0, flip=True)).min(1000.0)
    lr, lg, lb = lit.split()
    top = lr.max(lg).max(lb)

    def over(th):
        knee = th * 0.5
        s = (top - th + knee).max(0.0).min(knee * 2.0)
        return lit * ((s * s / (knee * 4.0 + 0.00001)).max(top - th) / top.max(0.00001))

    near = p["radius"] * scale
    glow = over(p["glow_from"])
    hr, hg, hb = over(p["halo_from"]).split()
    halo = blur(join(t, hr * 0.55 + hg * 0.35 + hb * 0.10, 0.0, 0.0), near * 2.0).split()[0]
    c = c + mix(blur(glow, near), blur(glow, near * 2.0), 0.45) * p["glow"]
    red = p["halo_red"] * 0.55
    c = c + join(t, 1.0, 0.095 + red * 0.045, 0.035 - red * 0.007) * (halo * p["halo"])

    v = 1.0 / (1.0 + p["vignette"] * r2)
    c = c * (v * v) * (1.0 + chance(3) * p["flicker"]).max(0.5)
    r, g, b = c.split()
    mx = r.max(g).max(b)
    ch = (mx - r.min(g).min(b)) / mx.max(0.00001)
    c = c * (1.0 - p["dye"] * ch * ch / (1.0 + (mx - 1.5).max(0.0) * 0.25) * 0.72).max(0.35)

    # Blender's own AgX, with the contrast in its log: 25 stops, of which 10 lie under the middle.
    def space(c, a, b):
        n = node("CompositorNodeConvertColorSpace", ("Image", c), from_color_space=a, to_color_space=b)
        return V(t, n.outputs["Image"], True)

    c = (space(c, "Linear Rec.709", "AgX Log") - 0.4) * p["contrast"] + 0.4
    c = space(space(c, "AgX Log", "AgX Base sRGB"), "sRGB", "Linear Rec.709").clamp()

    # The print: warmth, then what the shadows keep of the paper.
    w = p["warmth"]
    warm = w.above(0.0)
    y = luma(c)
    k = y.step(0.02, 0.38) * (1.0 - 0.25 * y.step(0.82, 1.0))
    gain = join(t, w * 0.14, w * mix(-0.025, 0.03, warm), w * mix(-0.13, -0.17, warm))
    c = (c * (1.0 + gain * k)).clamp()
    q, toe = p["toe_warmth"], p["toe"]
    hot = q.above(0.0)
    y = luma(c)
    lift = mix(((toe + 0.055) / 1.055).do("POWER", 2.4), toe / 12.92, 1.0 - toe.above(0.04045))
    k = (y * -16.0).exp() * toe.above(0.0)
    tint = join(t, (1.0 + q * mix(0.36, 0.28, hot)).max(0.25), 1.0 + q * mix(-0.10, 0.14, hot), (1.0 + q * mix(-0.34, -0.42, hot)).max(0.25))
    c = (c * (1.0 + (tint - 1.0) * (k * 0.45)) + tint * (lift * k)).clamp()

    # Grain sits on what the eye sees, so it goes on after the screen's own curve.
    e = space(c, "Linear Rec.709", "sRGB")
    l = luma(e)
    k = l.step(0.0, 0.14) * (0.2 + 0.8 * (1.0 - l.step(0.45, 1.0))) * (1.0 - l * l * l * l)
    pixel = V(t, at.outputs["Pixel"], True) / (p["grain_size"].max(1.0) * scale).max(0.75)

    def clouds(shift):
        a = node("ShaderNodeTexNoise", ("Vector", pixel + shift), ("W", frame * 13.7 + shift), ("Scale", 0.62), ("Detail", 1.0), ("Roughness", 0.4), noise_dimensions="4D")
        return a
    grey, colours = clouds(3.1), clouds(71.9)
    a = (V(t, grey.outputs["Factor"]) - 0.5) * GRAIN
    m = p["grain_colour"]
    n = mix(join(t, a, a, a), (V(t, colours.outputs["Color"], True) - 0.5) * GRAIN, m) * mix(join(t, 1.0, 1.0, 1.0), join(t, 1.06, 0.92, 1.12), m)
    n = n / (1.0 - 2.0 * m * (1.0 - m)).max(0.25).do("SQRT")
    c = space((e + n * (p["grain"] * k)).clamp(), "sRGB", "Linear Rec.709")

    end = new("NodeGroupOutput")
    link(c.socket, end.inputs["Image"])
    tidy(t)
    return t


# Blender's noise times this varies as much as the window's grain: 0.431 either side of nothing, measured.
GRAIN = 4.6


def tidy(t):
    """Nodes in columns by how far they are from the start, so that a person can read the group."""
    depth, into = {}, {}
    for l in t.links:
        into.setdefault(l.to_node, []).append(l.from_node)

    def far(n):
        if n not in depth:
            depth[n] = 0
            depth[n] = 1 + max((far(m) for m in into.get(n, [])), default=-1)
        return depth[n]
    rows = {}
    for n in t.nodes:
        d = far(n)
        n.location = (d * 200, -rows.get(d, 0) * 180)
        n.hide = n.bl_idname in {"ShaderNodeMath", "ShaderNodeVectorMath"}
        rows[d] = rows.get(d, 0) + 1


# ── On and off ───────────────────────────────────────────────────────────────

def node_of(scene):
    # Blender 4 kept its compositor elsewhere, and lacks most of these nodes.
    t = getattr(scene, "compositing_node_group", None)
    return next((n for n in t.nodes if n.type == "GROUP" and n.node_tree and n.node_tree.name.startswith(GROUP) and KEPT in n), None) if t else None


def on(scene):
    """The look on Blender's render and how much of it shows, or nothing."""
    n = node_of(scene)
    if n is None or n.mute:
        return None
    k = json.loads(n[KEPT])
    return (k["look"], k["amount"]) if k["look"] in LOOKS else None


def give(scene, look, amount=1.0):
    """Puts a look on the render, or changes the one that is there. The rest of the compositor stays as it is."""
    if not hasattr(scene, "compositing_node_group"):
        raise ValueError("Film looks on Blender's own render need Blender 5 or later.")
    n, v = node_of(scene), scene.view_settings
    if n is None:
        t = scene.compositing_node_group
        made = t is None
        if made:
            t = scene.compositing_node_group = bpy.data.node_groups.new("Compositor", "CompositorNodeTree")
            t.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
            layers, end = t.nodes.new("CompositorNodeRLayers"), t.nodes.new("NodeGroupOutput")
            end.location.x = 600
            t.links.new(layers.outputs["Image"], end.inputs[0])
        end = next((x for x in t.nodes if x.type == "GROUP_OUTPUT" and x.is_active_output), None)
        if end is None or not end.inputs or not end.inputs[0].is_linked:
            raise ValueError("The compositor in this scene has no picture on its output yet.")
        source = end.inputs[0].links[0].from_socket
        n = t.nodes.new("CompositorNodeGroup")
        n.node_tree, n.name, n.label, n.width = group(), GROUP, GROUP, 240
        n.location = (end.location.x - 300, end.location.y)
        t.links.new(source, n.inputs["Image"])
        t.links.new(n.outputs[0], end.inputs[0])
        # The group ends in screen colours, so Blender must not grade them again.
        n[KEPT] = json.dumps({"before": [v.view_transform, v.look, v.exposure, v.gamma], "made": made})
        n.inputs["Exposure"].default_value = v.exposure
        v.view_transform, v.look, v.exposure, v.gamma = "Standard", "None", 0.0, 1.0
    n.mute = False
    n[KEPT] = json.dumps(json.loads(n[KEPT]) | {"look": look, "amount": amount})
    for k, x in numbers(look, amount).items():
        n.inputs[FIELDS[k][0]].default_value = x
    return n


def take_off(scene):
    """Takes the look off and shows colours as before."""
    n = node_of(scene)
    if n is None:
        return False
    t, v, kept = scene.compositing_node_group, scene.view_settings, json.loads(n[KEPT])
    source = n.inputs["Image"].links[0].from_socket if n.inputs["Image"].is_linked else None
    ends = [l.to_socket for l in n.outputs[0].links]
    t.nodes.remove(n)
    if source:
        for e in ends:
            t.links.new(source, e)
    # Unless someone has chosen another way since.
    if v.view_transform == "Standard":
        v.view_transform = kept["before"][0]
        v.look, v.exposure, v.gamma = kept["before"][1:]
    if kept["made"] and len(t.nodes) == 2:
        scene.compositing_node_group = None
        if not t.users:
            bpy.data.node_groups.remove(t)
    return True
