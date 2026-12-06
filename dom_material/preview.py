"""A rough viewport look for a DoM material: a few nodes that approximate what the game's shader draws.

Only the simple part of the look: a colour param (Color, BaseColor, ColorLight ... or the first colour) times a
texture (an image chosen in the panel, or a file from the textures folder), lit for blend solid / cutout / alpha,
glowing for add, a tinted see-through for multiply; Intensity scales a glow; cull back hides back faces. Animated
noise, rims, scrolling and the like are the shader's own and only show in the game.

The nodes are named "DoM preview ..." and replaced each time; the material's other nodes stay (only the output's
link changes), so linking the old surface back to the Material Output restores it.
"""
import os

import bpy

from . import folders

PREFIX = "DoM preview"
COLOUR_NAMES = ("Color", "BaseColor", "Albedo", "Tint", "ColorLight", "ColorMid", "ColorHigh", "GlowColor")
TEXTURE_NAMES = ("Albedo", "BaseColor", "Diffuse", "Color", "Texture")


def _value(item):
    return list(item.color if item.type == "COLOR" else item.value)


def _pick_colour(s):
    declared = [p for p in s.params if p.declared]
    for name in COLOUR_NAMES:
        for p in declared:
            if p.name == name and p.type == "COLOR":
                return _value(p)
    for p in declared:
        if p.type == "COLOR":
            return _value(p)
    return [0.8, 0.8, 0.8, 1.0]


def _pick_float(s, name, fallback):
    for p in s.params:
        if p.declared and p.name == name and p.type == "FLOAT":
            return _value(p)[0]
    return fallback


def _image_for(item):
    if item.source == "IMAGE":
        return item.image
    file = item.file.strip()
    if not file or file.lower() in ("white", "black", "grey", "normal"):
        return None
    path = bpy.path.abspath(file) if ("/" in file or "\\" in file) else os.path.join(folders.renderer_folder("textures"), file)
    if os.path.isfile(path):
        return bpy.data.images.load(path, check_existing=True)
    return None


def _pick_image(s):
    usable = [t for t in s.textures if t.declared and not t.use_default]
    ordered = sorted(usable, key=lambda t: (t.name not in TEXTURE_NAMES, t.sampler))
    for t in ordered:
        image = _image_for(t)
        if image is not None:
            return image
    return None


def build(mat):
    """Builds the preview nodes for the material. Returns a short description of what was made."""
    s = mat.dom
    if hasattr(mat, "use_nodes") and not mat.use_nodes:
        mat.use_nodes = True
    tree = mat.node_tree
    nodes, links = tree.nodes, tree.links
    for node in [n for n in nodes if n.name.startswith(PREFIX)]:
        nodes.remove(node)
    output = next((n for n in nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    if output is None:
        output = nodes.new("ShaderNodeOutputMaterial")
        output.location = (400, 0)
    x0, y0 = output.location.x - 900, output.location.y

    def new(kind, label, x, y):
        node = nodes.new(kind)
        node.name = node.label = f"{PREFIX} {label}"
        node.location = (x0 + x, y0 + y)
        return node

    colour = _pick_colour(s)
    rgb = new("ShaderNodeRGB", "colour", 0, 150)
    rgb.outputs[0].default_value = (colour[0], colour[1], colour[2], 1.0)
    colour_socket = rgb.outputs[0]
    alpha = colour[3]
    alpha_socket = None
    image = _pick_image(s)
    if image is not None:
        tex = new("ShaderNodeTexImage", "texture", 0, -100)
        tex.image = image
        mix = new("ShaderNodeMix", "colour x texture", 250, 100)
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.inputs["Factor"].default_value = 1.0
        links.new(rgb.outputs[0], mix.inputs[6])
        links.new(tex.outputs["Color"], mix.inputs[7])
        colour_socket = mix.outputs[2]
        times = new("ShaderNodeMath", "alpha", 250, -150)
        times.operation = "MULTIPLY"
        times.inputs[1].default_value = alpha
        links.new(tex.outputs["Alpha"], times.inputs[0])
        alpha_socket = times.outputs[0]

    blend = s.blend
    if blend == "cutout":
        cut = new("ShaderNodeMath", "cutout", 420, -150)
        cut.operation = "GREATER_THAN"
        cut.inputs[1].default_value = s.cutout - 1e-4
        if alpha_socket is not None:
            links.new(alpha_socket, cut.inputs[0])
        else:
            cut.inputs[0].default_value = alpha
        alpha_socket = cut.outputs[0]

    if blend == "add":
        emission = new("ShaderNodeEmission", "glow", 500, 100)
        links.new(colour_socket, emission.inputs["Color"])
        strength = _pick_float(s, "Intensity", 1.0)
        if alpha_socket is not None:
            scale = new("ShaderNodeMath", "glow strength", 420, -150)
            scale.operation = "MULTIPLY"
            scale.inputs[1].default_value = strength
            links.new(alpha_socket, scale.inputs[0])
            links.new(scale.outputs[0], emission.inputs["Strength"])
        else:
            emission.inputs["Strength"].default_value = strength * alpha
        clear = new("ShaderNodeBsdfTransparent", "behind", 500, -100)
        add = new("ShaderNodeAddShader", "add", 700, 0)
        links.new(emission.outputs[0], add.inputs[0])
        links.new(clear.outputs[0], add.inputs[1])
        surface = add.outputs[0]
        what = "glow (emission over see-through)"
    elif blend == "multiply":
        tint = new("ShaderNodeBsdfTransparent", "multiply", 500, 0)
        links.new(colour_socket, tint.inputs["Color"])
        surface = tint.outputs[0]
        what = "tinted see-through (multiply)"
    else:
        bsdf = new("ShaderNodeBsdfPrincipled", "surface", 450, 100)
        links.new(colour_socket, bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.8
        if blend in ("alpha", "cutout"):
            if alpha_socket is not None:
                links.new(alpha_socket, bsdf.inputs["Alpha"])
            else:
                bsdf.inputs["Alpha"].default_value = alpha
        surface = bsdf.outputs[0]
        what = {"solid": "lit surface", "cutout": "lit surface, cut out by alpha",
                "alpha": "lit surface, see-through by alpha"}[blend]
    links.new(surface, output.inputs["Surface"])

    see_through = blend in ("alpha", "add", "multiply")
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED" if see_through else "DITHERED"
    mat.use_backface_culling = s.cull == "back"
    mat.diffuse_color = (colour[0], colour[1], colour[2], 1.0)    # the Solid viewport's colour
    return what + (f", texture {image.name}" if image is not None else "")
