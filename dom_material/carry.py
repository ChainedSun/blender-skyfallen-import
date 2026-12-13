"""Blender's values -> the params of the shipped shaders (effect, tornado, glow, lit), without Blender.

read_look() reads the material's node tree for what has a direct counterpart: the Material Output's surface (emission,
transparent, mix / add shader, Principled), a colour ramp, a Layer Weight / Fresnel rim. carry() turns that into the
.dmat settings of one shader: blend, params, texture names, and a list of what was NOT carried (shown to the user).
The tree is read through plain attributes so tests can use stand-in objects.
"""
from . import tile

TARGETS = ("effect", "tornado", "glow", "lit")

BASE_NODES = ("ShaderNodeBsdfDiffuse", "ShaderNodeBsdfToon", "ShaderNodeBsdfTranslucent", "ShaderNodeBsdfSheen",
              "ShaderNodeBsdfGlossy")


class Look:
    def __init__(self):
        self.blend = "solid"            # solid / alpha / add
        self.emission_color = None      # (r, g, b, a) linear, or None
        self.emission_strength = None
        self.base_color = None
        self.roughness = None
        self.alpha = None               # a number 0..1 (None = opaque or not a fixed number)
        self.ramp = None                # the colour ramp node that feeds the colour
        self.rim = None                 # None, or the Layer Weight Blend / 0.5 for a Fresnel
        self.notes = []
        self._clear = False


def _link(tree, sock):
    for l in tree.links:
        if l.to_socket == sock and getattr(l, "is_valid", True) and not getattr(l, "is_muted", False):
            return l
    return None


def _first_ramp_upstream(tree, sock, depth=0):
    """A ColorRamp feeding this socket directly or through Mix / Math nodes."""
    link = _link(tree, sock)
    if link is None or depth > 12:
        return None
    node = link.from_node
    if node.bl_idname == "ShaderNodeValToRGB":
        return node
    for s in node.inputs:
        found = _first_ramp_upstream(tree, s, depth + 1)
        if found is not None:
            return found
    return None


def _colour(tree, node, name, look, what):
    """The fixed colour of an input (rgba tuple) or None; a linked one looks for a ramp and says so."""
    sock = node.inputs.get(name) if hasattr(node.inputs, "get") else None
    if sock is None:
        sock = next((s for s in node.inputs if s.name == name), None)
    if sock is None:
        return None
    if getattr(sock, "is_linked", False):
        ramp = _first_ramp_upstream(tree, sock)
        if ramp is not None and look.ramp is None:
            look.ramp = ramp
        else:
            look.notes.append(f"{what}: the colour comes from nodes (not carried; set it in the panel)")
        return None
    v = tuple(sock.default_value)
    return (v + (1.0,))[:4] if len(v) == 3 else v[:4]


def _number(tree, node, name, look, what, default=None):
    sock = node.inputs.get(name) if hasattr(node.inputs, "get") else None
    if sock is None:
        sock = next((s for s in node.inputs if s.name == name), None)
    if sock is None:
        return default
    if getattr(sock, "is_linked", False):
        look.notes.append(f"{what}: comes from nodes (not carried as a number)")
        return None
    return float(sock.default_value)


def _shader(tree, sock, look):
    """Reads the shader behind a socket; returns 'emit', 'clear', 'surface', 'other' or None (nothing linked)."""
    link = _link(tree, sock)
    if link is None:
        return None
    node = link.from_node
    t = node.bl_idname
    if t == "ShaderNodeEmission":
        look.emission_color = _colour(tree, node, "Color", look, "Emission colour")
        look.emission_strength = _number(tree, node, "Strength", look, "Emission strength", 1.0)
        return "emit"
    if t == "ShaderNodeBsdfTransparent":
        return "clear"
    if t == "ShaderNodeBsdfPrincipled":
        look.base_color = _colour(tree, node, "Base Color", look, "Base colour")
        look.roughness = _number(tree, node, "Roughness", look, "Roughness")
        a = _number(tree, node, "Alpha", look, "Alpha", 1.0)
        if a is None or a < 0.999:
            look.blend = "alpha"
            look.alpha = a
        strength = _number(tree, node, "Emission Strength", look, "Emission strength", 0.0)
        if strength:
            look.emission_color = _colour(tree, node, "Emission Color", look, "Emission colour")
            look.emission_strength = strength
        return "surface"
    if t in BASE_NODES:
        look.base_color = _colour(tree, node, "Color", look, "Colour")
        look.roughness = _number(tree, node, "Roughness", look, "Roughness")
        return "surface"
    if t == "ShaderNodeMixShader":
        fac_sock = node.inputs[0]
        fac = None if getattr(fac_sock, "is_linked", False) else float(fac_sock.default_value)
        a = _shader(tree, node.inputs[1], look)
        b = _shader(tree, node.inputs[2], look)
        if a == "clear" and b not in ("clear", None):
            look.blend, look.alpha = "alpha", fac
        elif b == "clear" and a not in ("clear", None):
            look.blend, look.alpha = "alpha", (None if fac is None else 1.0 - fac)
        else:
            look.notes.append("Mix Shader of two real surfaces: the second one is used")
        if fac is None:
            look.notes.append("the Mix Shader's factor comes from nodes: it is the alpha pattern (not carried; "
                              "bake it into a channel and use it in the shader)")
        return b if b not in (None, "clear") else a
    if t == "ShaderNodeAddShader":
        a = _shader(tree, node.inputs[0], look)
        b = _shader(tree, node.inputs[1], look)
        if "clear" in (a, b):
            look.blend = "add"
        else:
            look.notes.append("Add Shader of two surfaces: the first is used")
        return b if a == "clear" else a
    look.notes.append(f"{node.bl_idname.replace('ShaderNode', '')}: no counterpart in the game's shaders (ignored)")
    return "other"


def read_look(tree):
    look = Look()
    if tree is None:
        return look
    outputs = [n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    out = next((n for n in outputs if getattr(n, "is_active_output", False)), outputs[0] if outputs else None)
    if out is None:
        look.notes.append("no Material Output")
        return look
    _shader(tree, out.inputs["Surface"], look)
    for n in tree.nodes:
        if n.bl_idname == "ShaderNodeLayerWeight" and any(getattr(o, "is_linked", False) for o in n.outputs):
            blend = _number(tree, n, "Blend", look, "Layer Weight blend", 0.5)
            look.rim = 0.5 if blend is None else blend
            break
        if n.bl_idname == "ShaderNodeFresnel" and any(getattr(o, "is_linked", False) for o in n.outputs):
            look.rim = 0.5
            break
    return look


# ---------------------------------------------------------------------------------------------------------
class Carried:
    """What carry() decided for one shader."""

    def __init__(self, shader):
        self.shader = shader
        self.blend = "solid"
        self.params = {}                # name -> [numbers]
        self.textures = {}              # name -> file
        self.notes = []


def _enc(color, srgb):
    r, g, b, a = (list(color) + [1.0])[:4]
    if srgb:
        r, g, b = (float(tile.srgb_encode(x)) for x in (r, g, b))
    return [r, g, b, a]


def _stops(ramp):
    return [(float(e.position), tuple(e.color)) for e in ramp.color_ramp.elements]


def carry(target, look, srgb=True, repeat_u=1, repeat_v=1, picture=None, channels="", ramp=None, ramp_picture=None):
    """The .dmat settings for shader `target` from a Look.
    picture: the baked picture's file name (None = no picture); channels: which of "RGBA" hold a pattern;
    ramp: a ColorRamp node to take colours from (overrides the one found in the tree); ramp_picture: the 256 x 1
    file (written beside; the shipped shaders have no sampler for it, so it is only mentioned)."""
    c = Carried(target)
    c.blend = look.blend
    c.notes.extend(look.notes)
    node = ramp if ramp is not None else look.ramp
    stops = _stops(node) if node is not None else []
    colour = look.emission_color or look.base_color
    strength = look.emission_strength
    p = c.params

    def colour_pair():
        """(low, high, mid or None, mid position) as encoded colours."""
        if len(stops) >= 2:
            low, high = _enc(stops[0][1], srgb), _enc(stops[-1][1], srgb)
            mid = None
            if len(stops) >= 3:
                pos, col = stops[len(stops) // 2]
                mid = (_enc(col, srgb), pos)
            return low, high, mid
        if colour is not None:
            high = _enc(colour, srgb)
            low = [x * 0.15 for x in high[:3]] + [high[3]]
            c.notes.append("no colour ramp: the dark colour is 15% of the light one")
            return low, high, None
        return None, None, None

    low, high, mid = colour_pair()
    if len(stops) > 3 and target in ("effect", "tornado"):
        c.notes.append(f"the colour ramp has {len(stops)} stops: the game's shader takes {2 if target == 'tornado' else 3} "
                       f"colours (first, last" + (", middle" if target == "effect" else "") + "); the 256 x 1 "
                       "picture holds all of them for a shader that reads it")
    if target == "effect":
        if low is not None:
            p["ColorLow"], p["ColorHigh"] = low, high
            p["Ramp"] = [3, mid[1]] if mid else [2, 0.5]
            if mid:
                p["ColorMid"] = mid[0]
        if strength is not None:
            p["Intensity"] = [strength]
        if picture and "R" in channels:
            p["Pattern"] = [3]
            p["Layer1"] = [repeat_u, repeat_v, 0, 0]
            c.textures["PatternTexture"] = picture
            if len(channels) > 1:
                c.notes.append("the effect shader reads only the red channel of the picture")
        elif picture:
            c.notes.append("effect reads the picture's red channel: put a pattern in the R row")
        if look.alpha is not None:
            p["Opacity"] = [0.0, look.alpha]
    elif target == "tornado":
        if low is not None:
            p["ColorDark"], p["ColorLight"] = low, high
        if strength is not None:
            p["Intensity"] = [strength]
        if picture:
            p["Streaks"] = [repeat_u, repeat_v, 0, 0]
            p["Detail"] = [repeat_u, repeat_v, 0, 0]
            c.textures["Noise"] = picture
            c.notes.append("tornado reads R as the streaks, G as the bending and B as cells: the rows R, G, B of the "
                           "bake are those; Streaks and Detail get the repeats and no sliding (set the speeds in the panel)")
        if look.alpha is not None:
            p["Opacity"] = [0.0, look.alpha]
    elif target == "glow":
        if high is not None:
            p["Color"] = high[:3] + [look.alpha if look.alpha is not None else high[3]]
        if strength is not None:
            p["Intensity"] = [strength]
        if picture:
            p["Tiling"] = [repeat_u, repeat_v]
            c.textures["Albedo"] = picture
        if len(stops) >= 2:
            c.notes.append("glow has one colour: the ramp's last stop is used")
    elif target == "lit":
        base = look.base_color or look.emission_color
        if base is not None:
            col = _enc(base, srgb)
            p["Color"] = col[:3] + [look.alpha if look.alpha is not None else col[3]]
        if look.roughness is not None:
            r = max(0.05, min(1.0, look.roughness))
            p["Specular"] = [round((1.0 - r) * 0.6, 3), round(max(2.0, min(128.0, 2.0 / (r * r) - 2.0)), 1)]
        if picture:
            c.textures["Albedo"] = picture
        if look.emission_strength:
            c.notes.append("lit has no emission: use glow for a glowing material")
    else:
        c.notes.append(f"no carry-over rules for shader '{target}'")
    if look.rim is not None and target in ("effect", "tornado", "glow"):
        p["Rim"] = [1.0, round(2.0 + 4.0 * max(0.0, min(1.0, look.rim)), 2)]
        c.notes.append("Layer Weight / Fresnel became Rim (strength 1, thinness from Blend): a rough match")
    if ramp_picture:
        c.notes.append(f"colour ramp picture {ramp_picture} written (no shipped shader reads a ramp picture yet)")
    return c
