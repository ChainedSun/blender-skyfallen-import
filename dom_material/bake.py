"""Bake node patterns into a tileable picture, check a material's nodes, carry the values into a .dmat.

Material Properties > DoM material > "Bake patterns", "Node check", "How to bake". The guide text is GUIDE below.

How the bake works: each channel's node (with the nodes feeding it) is copied into a temporary material on a plane
with UV 0..1; its coordinate input is replaced by the TORUS coordinates (cos 2pi u, sin 2pi u, cos 2pi v, sin 2pi v)
for noise and Voronoi (4D), so the picture wraps without a seam on both axes; Cycles bakes the result (type Emit);
the channels are packed into one RGBA picture and written as <material>_bake.png into the game's textures folder.
A colour ramp becomes a 256 x 1 picture (<material>_ramp.png, evaluated exactly, no render). Then the chosen shader's
params are filled from the material's own nodes (carry.py) and the .dmat is written.
"""
import os
import re

import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty

from . import carry, dmat, folders, nodecheck, props, tile, writing

GUIDE = (
    ("What it does", (
        "Turns the expensive nodes (noise, Voronoi, wave ...) of this material into a picture the game reads,",
        "and fills a .dmat for one of the shipped shaders with the material's own values.")),
    ("1. Pick the patterns", (
        "Choose the shader (tornado: R streaks, G bending, B cells; effect: R is the pattern; glow / lit: use",
        "Mode 'Colour image'). Then, per row R G B A, pick a node of this material: a Noise, Voronoi, Wave ...",
        "(or a Math / Ramp node after it). Its own settings are used: Scale = how many features fit across the",
        "picture (times 'Tile covers'), Detail, Roughness, Distortion ... Leave a row empty for no pattern.")),
    ("2. Bake", (
        "'Bake and write .dmat' makes <material>_bake.png (and <material>_ramp.png when a colour ramp is chosen)",
        "in mods\\DomRenderer\\textures, switches the DoM material on, fills the shader's params and textures and",
        "writes <material>.dmat. Noise and Voronoi wrap on both sides (checked: the message says if a seam is",
        "left); Wave, Gradient, Checker ... are baked flat and tile only when their scale fits whole.")),
    ("3. Tune in the game", (
        "The picture is fixed; everything else (colours, strength, rim, scroll, twist) is a param: change it in",
        "this panel, press Write .dmat, and the game shows it within a second. Repeats U / V = how many times",
        "the picture repeats around / along the model.")),
    ("Node check", (
        "Lists the nodes that reach the Material Output as live (cheap code), bake (expensive as code: use the",
        "button) or unsupported (no route), their estimated cost, and the total against the loader's limits",
        "(48 params, 8 textures; 512 slots run on every card, 4096 on this PC).")),
    ("Colours", (
        "Colours are written as sRGB numbers by default (the game does no conversion, Blender's viewport does),",
        "so the game shows what you see here. Untick 'Colours as sRGB' to write Blender's linear numbers.")),
    ("Not in this step", (
        "Live noise (a node-to-shader generator), animation tracks, particles, normal maps. A pattern the",
        "shaders do not read stays in the picture; the notes after a bake say what was not carried.")),
)

TORUS_NODES = {"ShaderNodeTexNoise", "ShaderNodeTexVoronoi"}
COORD_NODES = {"ShaderNodeTexCoord", "ShaderNodeUVMap"}
TAU = 6.283185307179586
SIZES = ("128", "256", "512", "1024")
PICTURE_SUFFIX, RAMP_SUFFIX = "_bake", "_ramp"
AUTO_OUTPUTS = ("Fac", "Distance", "Value", "Color", "Result", "Vector")


class BakeError(Exception):
    pass


# ---------------------------------------------------------------------------------------------------------
# Settings kept on the material
# ---------------------------------------------------------------------------------------------------------
class DomBakeChannel(bpy.types.PropertyGroup):
    node: StringProperty(
        name="Node", description="A node of this material to bake (a Noise, Voronoi, Wave, Gradient ... or a Math / "
                                 "Colour Ramp node after one). The nodes feeding it are baked with it. Empty: this "
                                 "channel stays 0")
    output: StringProperty(
        name="Output", description="Which output of the node to bake. Empty: the first of Fac / Distance / Value / "
                                   "Color")


class DomBake(bpy.types.PropertyGroup):
    target: EnumProperty(
        name="Shader", default="tornado",
        description="Which shipped shader the .dmat is written for. The picture's channels go where that shader reads "
                    "them, and Blender's values are carried into its params",
        items=[("tornado", "tornado", "R = streaks, G = bending / detail, B = cells (as tornado_noise.png). Colours "
                                      "from the colour ramp's first and last stop, see-through, rim"),
               ("effect", "effect", "R = the pattern (Pattern 3). Colours from the ramp's first, middle and last "
                                    "stop, rim, opacity, glow strength"),
               ("glow", "glow", "The picture is the Albedo. Colour and strength from the Emission node. Use Mode "
                                "'Colour image' for a coloured picture"),
               ("lit", "lit", "The picture is the Albedo. Base colour and roughness from the Principled / Diffuse "
                              "node. Use Mode 'Colour image'")])
    mode: EnumProperty(
        name="Mode", default="PACK",
        description="What the picture holds",
        items=[("PACK", "Patterns in channels", "Up to four patterns, one per channel R G B A (grey values). For "
                                                "tornado and effect"),
               ("COLOR", "Colour image", "One node's colour output as an RGB picture (sRGB, alpha 1). For glow and "
                                         "lit")])
    size: EnumProperty(name="Size", default="256", items=[(s, f"{s} x {s}", "") for s in SIZES],
                       description="The picture's size in pixels (square). 256 is enough for soft noise; Voronoi "
                                   "edges want 512")
    tile_units: FloatProperty(
        name="Tile covers", default=1.0, min=0.05, max=64.0,
        description="How many Blender units of pattern the picture covers. The nodes' Scale is features per unit, so "
                    "Scale 8 with Tile covers 1 = 8 features across the picture. Raise it to see more of the "
                    "pattern in one picture without changing the nodes")
    r: PointerProperty(type=DomBakeChannel)
    g: PointerProperty(type=DomBakeChannel)
    b: PointerProperty(type=DomBakeChannel)
    a: PointerProperty(type=DomBakeChannel)
    ramp_node: StringProperty(
        name="Colour ramp", description="A Colour Ramp node to bake as a 256 x 1 picture (any stops, any "
                                        "interpolation, exact). Its first / middle / last stop also become the "
                                        "shader's colours. Empty: the ramp feeding the colour is used for the "
                                        "colours, no picture is written")
    srgb: BoolProperty(
        name="Colours as sRGB", default=True,
        description="On: colours are written as the numbers that look like Blender's viewport (the game does no "
                    "colour conversion). Off: Blender's linear numbers as they are")
    repeat_u: IntProperty(name="Repeats U", default=1, min=1, max=64,
                          description="How many times the picture repeats around the model (u). A whole number")
    repeat_v: IntProperty(name="Repeats V", default=1, min=1, max=64,
                          description="How many times the picture repeats along the model (v)")
    write_dmat: BoolProperty(name="Write .dmat", default=True,
                             description="Also write <material>.dmat after the bake (a .dmat the panel did not write "
                                         "is kept as .bak, you are asked first)")
    status: StringProperty(options={"SKIP_SAVE"})

    def channels(self):
        return (("R", self.r), ("G", self.g), ("B", self.b), ("A", self.a))


# ---------------------------------------------------------------------------------------------------------
# Copying the nodes into the bake material
# ---------------------------------------------------------------------------------------------------------
_SKIP_PROPS = {"rna_type", "name", "label", "location", "width", "height", "dimensions", "select", "parent", "hide",
               "mute", "show_options", "show_preview", "show_texture", "use_custom_color", "color", "inputs", "outputs",
               "internal_links", "type", "color_ramp", "mapping", "node_tree", "location_absolute", "warning_propagation",
               "width_hidden"}


def _copy_properties(src, dst):
    for prop in src.bl_rna.properties:
        ident = prop.identifier
        if ident in _SKIP_PROPS or ident.startswith("bl_") or prop.is_readonly:
            continue
        if prop.type == "POINTER" and ident != "image":
            continue
        try:
            setattr(dst, ident, getattr(src, ident))
        except (AttributeError, TypeError, ValueError, RuntimeError):
            pass
    if src.bl_idname == "ShaderNodeValToRGB":
        ramp, out = src.color_ramp, dst.color_ramp
        out.interpolation, out.color_mode = ramp.interpolation, ramp.color_mode
        out.hue_interpolation = ramp.hue_interpolation
        while len(out.elements) > 1:
            out.elements.remove(out.elements[-1])
        first = ramp.elements[0]
        out.elements[0].position, out.elements[0].color = first.position, first.color
        for e in list(ramp.elements)[1:]:
            new = out.elements.new(e.position)
            new.color = e.color


def _incoming(tree, sock):
    for l in tree.links:
        if l.to_socket == sock and l.is_valid and not l.is_muted:
            return l
    return None


class _Copier:
    """Copies a node and what feeds it into the bake material, swapping the coordinates for the tile's."""

    def __init__(self, src, dst_tree, units):
        self.src, self.dst, self.units = src, dst_tree, units
        self.done = {}
        self._uv = None
        self._flat = None
        self._torus = None

    # ---- the tile's coordinates
    def _new(self, idname, **kw):
        n = self.dst.nodes.new(idname)
        for k, v in kw.items():
            setattr(n, k, v)
        return n

    def _math(self, op, a, b=None, value=None):
        n = self._new("ShaderNodeMath", operation=op)
        self.dst.links.new(a, n.inputs[0])
        if b is not None:
            self.dst.links.new(b, n.inputs[1])
        elif value is not None:
            n.inputs[1].default_value = value
        return n.outputs[0]

    def uv_xy(self):
        if self._uv is None:
            tc = self._new("ShaderNodeTexCoord")
            sep = self._new("ShaderNodeSeparateXYZ")
            self.dst.links.new(tc.outputs["UV"], sep.inputs[0])
            self._uv = (sep.outputs["X"], sep.outputs["Y"])
        return self._uv

    def flat(self):
        """(u, v, 0) x the tile's size in units: the plain coordinate."""
        if self._flat is None:
            u, v = self.uv_xy()
            comb = self._new("ShaderNodeCombineXYZ")
            self.dst.links.new(self._math("MULTIPLY", u, value=self.units), comb.inputs["X"])
            self.dst.links.new(self._math("MULTIPLY", v, value=self.units), comb.inputs["Y"])
            self._flat = comb.outputs[0]
        return self._flat

    def torus(self):
        """(vector, w): the point on the torus for the pixel's (u, v), the circles' circumference = the tile's size."""
        if self._torus is None:
            u, v = self.uv_xy()
            r = self.units / TAU
            au, av = self._math("MULTIPLY", u, value=TAU), self._math("MULTIPLY", v, value=TAU)
            cu, su = self._math("MULTIPLY", self._math("COSINE", au), value=r), \
                self._math("MULTIPLY", self._math("SINE", au), value=r)
            cv, sv = self._math("MULTIPLY", self._math("COSINE", av), value=r), \
                self._math("MULTIPLY", self._math("SINE", av), value=r)
            comb = self._new("ShaderNodeCombineXYZ")
            self.dst.links.new(cu, comb.inputs["X"])
            self.dst.links.new(su, comb.inputs["Y"])
            self.dst.links.new(cv, comb.inputs["Z"])
            self._torus = (comb.outputs[0], sv)
        return self._torus

    # ---- copying
    def output(self, node, from_socket):
        """The socket in the bake material that carries what `from_socket` of `node` carries."""
        t = node.bl_idname
        if t in COORD_NODES or t == "ShaderNodeNewGeometry":
            return self.flat()
        if t == "ShaderNodeMapping":
            link = _incoming(self.src, node.inputs["Vector"])
            return self.flat() if link is None else self.output(link.from_node, link.from_socket)
        if t == "ShaderNodeGroup":
            raise BakeError(f"'{node.name}' is a group node: ungroup it (Ctrl+Alt+G) or pick a node inside it")
        if node.name not in self.done:
            self.done[node.name] = self.copy(node)
        index = list(node.outputs).index(from_socket)
        return self.done[node.name].outputs[index]

    def copy(self, node):
        t = node.bl_idname
        dst = self.dst.nodes.new(t)
        _copy_properties(node, dst)
        torus = t in TORUS_NODES
        if t == "ShaderNodeTexNoise":
            dst.noise_dimensions = "4D"
        elif t == "ShaderNodeTexVoronoi":
            dst.voronoi_dimensions = "4D"
        is_texture = t.startswith("ShaderNodeTex") and "Vector" in node.inputs
        for index, sock in enumerate(node.inputs):
            target = dst.inputs[index]
            link = _incoming(self.src, sock)
            if is_texture and sock.name == "Vector":
                source = None
                if link is not None:                       # through Mapping nodes, to the real source
                    start = link
                    while start is not None and start.from_node.bl_idname == "ShaderNodeMapping":
                        start = _incoming(self.src, start.from_node.inputs["Vector"])
                    if start is not None and start.from_node.bl_idname not in COORD_NODES | {"ShaderNodeNewGeometry"}:
                        source = self.output(start.from_node, start.from_socket)
                if source is None:
                    source = self.torus()[0] if torus else self.flat()
                self.dst.links.new(source, target)
            elif torus and sock.name == "W":
                self.dst.links.new(self.torus()[1], target)
            elif link is not None:
                self.dst.links.new(self.output(link.from_node, link.from_socket), target)
            elif hasattr(sock, "default_value"):
                try:
                    target.default_value = sock.default_value
                except (AttributeError, TypeError, ValueError):
                    pass
        return dst


def _output_socket(node, name):
    if name:
        sock = node.outputs.get(name)
        if sock is None:
            raise BakeError(f"node '{node.name}' has no output '{name}'")
        return sock
    for want in AUTO_OUTPUTS:
        sock = node.outputs.get(want)
        if sock is not None and sock.enabled:
            return sock
    for sock in node.outputs:
        if sock.enabled:
            return sock
    raise BakeError(f"node '{node.name}' has no output")


# ---------------------------------------------------------------------------------------------------------
# The Cycles bake
# ---------------------------------------------------------------------------------------------------------
def _enable_cycles():
    if "cycles" not in bpy.context.preferences.addons:
        bpy.ops.preferences.addon_enable(module="cycles")


class Stage:
    """A temporary scene with a plane (UV 0..1) and an image to bake onto; removed on exit."""

    def __init__(self, size):
        self.size = size

    def __enter__(self):
        _enable_cycles()
        self.scene = bpy.data.scenes.new("_dom_bake")
        scene = self.scene
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 1
        scene.cycles.use_adaptive_sampling = False
        scene.cycles.use_denoising = False
        scene.render.bake.margin = 0
        scene.render.bake.use_clear = True
        scene.render.bake.use_selected_to_active = False
        scene.render.bake.target = "IMAGE_TEXTURES"
        self.mesh = bpy.data.meshes.new("_dom_bake")
        self.mesh.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
        self.mesh.update()
        uv = self.mesh.uv_layers.new(name="UVMap")
        for loop, coord in zip(self.mesh.loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
            uv.data[loop.index].uv = coord
        self.obj = bpy.data.objects.new("_dom_bake", self.mesh)
        scene.collection.objects.link(self.obj)
        self.layer = scene.view_layers[0]
        self.layer.objects.active = self.obj
        self.obj.select_set(True, view_layer=self.layer)
        self.image = bpy.data.images.new("_dom_bake", self.size, self.size, alpha=True, float_buffer=True,
                                         is_data=True)
        self.image.colorspace_settings.name = "Non-Color"
        self.materials = []
        return self

    def __exit__(self, *exc):
        for m in self.materials:
            bpy.data.materials.remove(m)
        bpy.data.objects.remove(self.obj)
        bpy.data.meshes.remove(self.mesh)
        bpy.data.images.remove(self.image)
        bpy.data.scenes.remove(self.scene)
        return False

    def bake(self, tree, node, output_name, units, color):
        """A float (size, size, 4) array, row 0 = the bottom row (Blender's order). color: keep the colour; else the
        value (a grey) goes through Emission."""
        mat = bpy.data.materials.new("_dom_bake")
        self.materials.append(mat)
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        copier = _Copier(tree, nt, units)
        source = copier.output(node, _output_socket(node, output_name))
        if not color and source.type == "RGBA":
            bw = nt.nodes.new("ShaderNodeRGBToBW")
            nt.links.new(source, bw.inputs[0])
            source = bw.outputs[0]
        emit = nt.nodes.new("ShaderNodeEmission")
        nt.links.new(source, emit.inputs["Color"])
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(emit.outputs[0], out.inputs["Surface"])
        pic = nt.nodes.new("ShaderNodeTexImage")
        pic.image = self.image
        nt.nodes.active = pic
        pic.select = True
        self.mesh.materials.clear()
        self.mesh.materials.append(mat)
        with bpy.context.temp_override(scene=self.scene, view_layer=self.layer, active_object=self.obj,
                                       object=self.obj, selected_objects=[self.obj],
                                       selected_editable_objects=[self.obj]):
            result = bpy.ops.object.bake(type="EMIT")
        if "FINISHED" not in result:
            raise BakeError("Cycles did not bake (" + ", ".join(result) + ")")
        buf = np.empty(self.size * self.size * 4, dtype=np.float32)
        self.image.pixels.foreach_get(buf)
        return buf.reshape(self.size, self.size, 4).astype(np.float64)


# ---------------------------------------------------------------------------------------------------------
# One bake
# ---------------------------------------------------------------------------------------------------------
class BakeResult:
    def __init__(self):
        self.picture = ""               # file name of the pattern picture ("" = none written)
        self.picture_path = ""
        self.ramp_picture = ""
        self.ramp_path = ""
        self.channels = ""              # letters baked, e.g. "RG"
        self.seams = {}                 # letter -> tile.seam_report
        self.notes = []
        self.problems = []
        self.carried = None


def _stem(name):
    return re.sub(r"[^A-Za-z0-9_.\-]+", "_", name) or "material"


def _write_png(path, pixels, notes):
    if os.path.exists(path) and not tile.has_marker(path):
        backup = dmat.backup_path(path)
        with open(path, "rb") as a, open(backup, "wb") as b:
            b.write(a.read())
        notes.append(f"kept the old {os.path.basename(path)} (not written by the bake) as {os.path.basename(backup)}")
    data = tile.png_bytes(tile.to_bytes(pixels), {tile.PNG_MARKER_KEY: "1"})
    dmat.write_atomic(path, data)


def _load_image(path):
    """Shows the written file in Blender (so it can be opened in an image editor)."""
    try:
        img = bpy.data.images.load(path, check_existing=True)
        img.reload()
        return img
    except RuntimeError:
        return None


def bake_material(mat, textures_folder):
    """Bakes what the material's DoM bake settings say into pictures in textures_folder. Returns a BakeResult (no
    .dmat yet). Raises BakeError."""
    settings = mat.dom_bake
    tree = mat.node_tree
    if tree is None:
        raise BakeError("the material has no nodes")
    result = BakeResult()
    stem = _stem(mat.name)
    size = int(settings.size)
    picks = []
    for letter, ch in settings.channels():
        if not ch.node:
            continue
        node = tree.nodes.get(ch.node)
        if node is None:
            raise BakeError(f"row {letter}: no node '{ch.node}' in this material")
        picks.append((letter, node, ch.output))
    ramp = tree.nodes.get(settings.ramp_node) if settings.ramp_node else None
    if settings.ramp_node and (ramp is None or ramp.bl_idname != "ShaderNodeValToRGB"):
        raise BakeError(f"'{settings.ramp_node}' is not a Colour Ramp node of this material")
    if not picks and ramp is None:
        raise BakeError("nothing to bake: pick a node for at least one row, or a colour ramp")
    if settings.mode == "COLOR" and len(picks) > 1:
        result.notes.append("Mode 'Colour image' bakes the first row only")
        picks = picks[:1]
    if picks:
        pixels = np.zeros((size, size, 4), dtype=np.float64)
        pixels[..., 3] = 1.0
        with Stage(size) as stage:
            if settings.mode == "COLOR":
                letter, node, output = picks[0]
                rgba = stage.bake(tree, node, output, settings.tile_units, True)
                pixels[..., :3] = tile.srgb_encode(rgba[..., :3]) if settings.srgb else np.clip(rgba[..., :3], 0, 1)
                result.channels = "RGB"
                for i, name in enumerate("RGB"):
                    result.seams[name] = tile.seam_report(pixels[..., i])
            else:
                for letter, node, output in picks:
                    rgba = stage.bake(tree, node, output, settings.tile_units, False)
                    index = "RGBA".index(letter)
                    pixels[..., index] = np.clip(rgba[..., 0], 0.0, 1.0)
                    result.channels += letter
                    result.seams[letter] = tile.seam_report(pixels[..., index])
        for letter, rep in result.seams.items():
            if not tile.seam_ok(rep):
                result.problems.append(
                    f"{letter}: the picture does not wrap cleanly (the step across the edge is "
                    f"{max(rep['ratio_x'], rep['ratio_y']):.1f}x the usual one). Noise and Voronoi are made to "
                    f"wrap; for other nodes the Scale must fit the tile whole")
        result.picture = stem + PICTURE_SUFFIX + ".png"
        result.picture_path = os.path.join(textures_folder, result.picture)
        _write_png(result.picture_path, tile.flip_rows(pixels), result.notes)
        _load_image(result.picture_path)
    if ramp is not None:
        grid = tile.ramp_pixels(lambda x: tuple(ramp.color_ramp.evaluate(x)), 256, settings.srgb)
        result.ramp_picture = stem + RAMP_SUFFIX + ".png"
        result.ramp_path = os.path.join(textures_folder, result.ramp_picture)
        _write_png(result.ramp_path, grid, result.notes)
        _load_image(result.ramp_path)
    look = carry.read_look(tree)
    result.carried = carry.carry(settings.target, look, srgb=settings.srgb, repeat_u=settings.repeat_u,
                                 repeat_v=settings.repeat_v, picture=result.picture or None,
                                 channels=result.channels if settings.mode == "PACK" else "R", ramp=ramp,
                                 ramp_picture=result.ramp_picture or None)
    if settings.mode == "COLOR" and settings.target in ("tornado", "effect"):
        result.carried.notes.append(f"{settings.target} reads grey patterns: Mode 'Patterns in channels' is the "
                                    "usual one for it")
    return result


def apply_to_panel(mat, carried, notes):
    """Puts the carried values into the material's DoM panel settings (shader, blend, cull, params, textures)."""
    s = mat.dom
    s.enabled = True
    if s.shader != carried.shader:
        s.shader = carried.shader               # its update reads the shader's declarations
    info = props.sync_with_shader(s)
    if info is None:
        notes.append(s.shader_status)
        return
    s.blend = carried.blend
    s.cull = "back" if getattr(mat, "use_backface_culling", False) else "none"
    for name, numbers in carried.params.items():
        item = next((p for p in s.params if p.name == name and p.declared), None)
        if item is None:
            notes.append(f"the shader has no param {name}: not set")
            continue
        values = list(item.default)
        for i, n in enumerate(numbers[:4]):
            values[i] = float(n)
        item.value = values
        item.color = values
        item.use_default = False
    for name, file in carried.textures.items():
        item = next((t for t in s.textures if t.name == name and t.declared), None)
        if item is None:
            notes.append(f"the shader has no texture {name}: not set")
            continue
        item.source = "FILE"
        item.file = file
        item.image = None
        item.use_default = False


# ---------------------------------------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------------------------------------
class DOM_OT_bake(bpy.types.Operator):
    bl_idname = "dom_material.bake"
    bl_label = "Bake and write .dmat"
    bl_description = ("Bakes the picked nodes into <material>_bake.png (R G B A = the rows; noise and Voronoi wrap "
                      "without a seam) and the colour ramp into <material>_ramp.png (256 x 1), both in the game's "
                      "textures folder. Then switches the DoM material on, fills the chosen shader's params from "
                      "this material's nodes and writes <material>.dmat. Takes a few seconds")
    bl_options = {"REGISTER"}

    existing: EnumProperty(name="Files not written by the panel", items=[
        ("BACKUP", "Keep a .bak and write", "The old file is kept as <name>.dmat.bak and the panel's is written"),
        ("SKIP", "Leave them", "Files the panel did not write are not touched")], default="BACKUP")

    @classmethod
    def poll(cls, context):
        mat = writing.material_of(context)
        return mat is not None and mat.node_tree is not None

    def invoke(self, context, event):
        mat = writing.material_of(context)
        self._foreign = writing.foreign_files([mat]) if mat.dom_bake.write_dmat else []
        if self._foreign:
            return context.window_manager.invoke_props_dialog(self, width=520)
        return self.execute(context)

    def draw(self, context):
        box = self.layout.box()
        box.label(text="This .dmat was not written by the panel (or was edited by hand):", icon="ERROR")
        for path in getattr(self, "_foreign", []):
            box.label(text="    " + os.path.basename(path))
        box.prop(self, "existing", expand=True)

    def execute(self, context):
        mat = writing.material_of(context)
        folder = folders.renderer_folder("textures")
        if not folder:
            self.report({"ERROR"}, "No game folder: set it in the add-on preferences")
            return {"CANCELLED"}
        try:
            result = bake_material(mat, folder)
        except BakeError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        notes = list(result.notes)
        apply_to_panel(mat, result.carried, notes)
        notes.extend(result.carried.notes)
        problems = list(result.problems)
        done = "Baked " + ", ".join(x for x in (result.picture, result.ramp_picture) if x)
        if mat.dom_bake.write_dmat:
            path = writing.write_material(mat, self.existing, notes, problems)
            done += f" and wrote {os.path.basename(path)}" if path else " (the .dmat was not written)"
        mat.dom_bake.status = done
        for line in notes + problems:
            print("DoM bake:", line)
        self.report({"WARNING"} if problems else {"INFO"}, "; ".join([done] + problems + notes[:3]) +
                    (f" (+{len(notes) - 3} more in the system console)" if len(notes) > 3 else ""))
        return {"FINISHED"}


def check_text(mat):
    """The node check as plain text lines."""
    report = nodecheck.analyse(mat.node_tree)
    lines = [f"Node check of material '{mat.name}'"]
    if report.error:
        return lines + [report.error]
    for item in report.items:
        cost = f"{item.live_slots} slots as code" if item.kind == nodecheck.BAKE else f"{item.slots} slots"
        extra = f" - {item.note}" if item.note else ""
        lines.append(f"  {item.kind.upper():<11} {item.title}  ({item.idname.replace('ShaderNode', '')}): {cost}{extra}")
    if report.unconnected:
        lines.append("  Not connected to the output (ignored): " + ", ".join(report.unconnected))
    lines.append(f"Total: about {report.slots} slots (512 run everywhere, 4096 on this PC), {report.params} of "
                 f"{nodecheck.MAX_PARAMS} params, {report.samplers} of {nodecheck.MAX_SAMPLERS} textures "
                 f"({report.baked_pictures} baked picture(s), {report.ramp_pictures} ramp picture(s))")
    lines.extend("PROBLEM: " + p for p in report.problems)
    return lines


class DOM_OT_check_report(bpy.types.Operator):
    bl_idname = "dom_material.check_report"
    bl_label = "Full report"
    bl_description = "Writes the node check, with every note, into a text called 'DoM node check' (open it in a Text Editor)"
    bl_options = {"REGISTER"}

    def execute(self, context):
        mat = writing.material_of(context)
        if mat is None:
            return {"CANCELLED"}
        text = bpy.data.texts.get("DoM node check") or bpy.data.texts.new("DoM node check")
        text.clear()
        text.write("\n".join(check_text(mat)) + "\n")
        self.report({"INFO"}, "Written to the text 'DoM node check'")
        return {"FINISHED"}


# ---------------------------------------------------------------------------------------------------------
# Panels (children of "DoM material")
# ---------------------------------------------------------------------------------------------------------
class _SubPanel:
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "material"
    bl_parent_id = "DOM_PT_material"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        mat = getattr(context, "material", None)
        return mat is not None and mat.node_tree is not None


class DOM_PT_bake(_SubPanel, bpy.types.Panel):
    bl_label = "Bake patterns"
    bl_idname = "DOM_PT_bake"

    def draw(self, context):
        mat = context.material
        b = mat.dom_bake
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(b, "target")
        layout.prop(b, "mode")
        col = layout.column(align=True)
        col.label(text="Patterns (a node of this material per row):")
        rows = b.channels() if b.mode == "PACK" else b.channels()[:1]
        for letter, ch in rows:
            row = col.row(align=True)
            row.label(text=letter if b.mode == "PACK" else "Colour")
            row.prop_search(ch, "node", mat.node_tree, "nodes", text="")
            node = mat.node_tree.nodes.get(ch.node) if ch.node else None
            if node is not None and len([o for o in node.outputs if o.enabled]) > 1:
                row.prop_search(ch, "output", node, "outputs", text="")
        layout.prop_search(b, "ramp_node", mat.node_tree, "nodes", text="Colour ramp")
        col = layout.column(align=True)
        col.prop(b, "size")
        col.prop(b, "tile_units")
        row = layout.row(align=True)
        row.prop(b, "repeat_u")
        row.prop(b, "repeat_v")
        layout.prop(b, "srgb")
        layout.prop(b, "write_dmat")
        layout.operator(DOM_OT_bake.bl_idname, icon="RENDER_RESULT")
        if b.status:
            layout.label(text=b.status, icon="INFO")


class DOM_PT_nodecheck(_SubPanel, bpy.types.Panel):
    bl_label = "Node check"
    bl_idname = "DOM_PT_nodecheck"

    def draw(self, context):
        mat = context.material
        layout = self.layout
        report = nodecheck.analyse(mat.node_tree)
        if report.error:
            layout.label(text=report.error, icon="ERROR")
            return
        icons = {nodecheck.LIVE: "CHECKMARK", nodecheck.BAKE: "IMAGE_DATA", nodecheck.UNSUPPORTED: "CANCEL"}
        col = layout.column(align=True)
        for item in report.items:
            row = col.row(align=True)
            row.label(text=item.title, icon=icons[item.kind])
            text = (f"bake ({item.live_slots} as code)" if item.kind == nodecheck.BAKE else
                    "no route" if item.kind == nodecheck.UNSUPPORTED else f"{item.slots}")
            row.label(text=text)
            if item.kind != nodecheck.LIVE and item.note:
                col.label(text="    " + item.note)
        if report.unconnected:
            layout.label(text=f"Not connected, ignored: {len(report.unconnected)}", icon="UNLINKED")
        box = layout.box()
        box.label(text=f"About {report.slots} slots  (512 run everywhere, 4096 on this PC)",
                  icon="ERROR" if report.slots > nodecheck.SLOTS_EVERYWHERE else "CHECKMARK")
        box.label(text=f"Params {report.params} of {nodecheck.MAX_PARAMS}",
                  icon="ERROR" if report.params > nodecheck.MAX_PARAMS else "CHECKMARK")
        box.label(text=f"Textures {report.samplers} of {nodecheck.MAX_SAMPLERS}  ({report.baked_pictures} baked, "
                       f"{report.ramp_pictures} ramp)",
                  icon="ERROR" if report.samplers > nodecheck.MAX_SAMPLERS else "CHECKMARK")
        layout.operator(DOM_OT_check_report.bl_idname, icon="TEXT")


class DOM_PT_bake_guide(_SubPanel, bpy.types.Panel):
    bl_label = "How to bake"
    bl_idname = "DOM_PT_bake_guide"

    def draw(self, context):
        for title, lines in GUIDE:
            col = self.layout.column(align=True)
            col.label(text=title + ":")
            for line in lines:
                col.label(text="  " + line)
            self.layout.separator(factor=0.5)


CLASSES = (DomBakeChannel, DomBake, DOM_OT_bake, DOM_OT_check_report, DOM_PT_bake, DOM_PT_nodecheck, DOM_PT_bake_guide)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Material.dom_bake = PointerProperty(type=DomBake)


def unregister():
    del bpy.types.Material.dom_bake
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
