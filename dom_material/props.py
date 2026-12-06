"""What the DoM material panel stores on a material (material.dom), saved in the .blend."""
import os

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty,
                       IntProperty, PointerProperty, StringProperty)

from . import dmat, folders

# While the panel fills values itself (reading a shader or a .dmat), editing a value does not count as the user
# setting it.
_filling = False


def _value_edited(self, context):
    if not _filling:
        self.use_default = False


def _shader_search(self, context, edit_text):
    names = sorted(dmat.list_shaders(folders.shader_folders()), key=str.lower)
    return [n for n in names if edit_text.lower() in n.lower()] or names


def _shader_changed(self, context):
    sync_with_shader(self)


class DomParam(bpy.types.PropertyGroup):
    name: StringProperty(name="Name")
    type: EnumProperty(name="Type", items=[(t.upper(), t, "") for t in dmat.PARAM_TYPES], default="FLOAT")
    use_default: BoolProperty(
        name="Use default",
        description="On: the shader's default is used and the param is not written into the .dmat. Off: the value "
                    "here is written. Changing the value turns this off",
        default=True)
    value: FloatVectorProperty(name="Value", size=4, precision=3, step=10, update=_value_edited,
                               description="The numbers written for this param (as many as its type is wide)")
    color: FloatVectorProperty(name="Colour", size=4, subtype="COLOR_GAMMA", min=0.0, soft_max=1.0,
                               update=_value_edited,
                               description="r g b a, each 0..1, written as they are (the game does no sRGB "
                                           "conversion, so the swatch shows what the shader gets)")
    default: FloatVectorProperty(name="Shader default", size=4)
    declared: BoolProperty(name="In the shader", default=True,
                           description="The current shader declares this param. Others are kept here but not "
                                       "written")

    @property
    def width(self):
        return dmat.PARAM_WIDTH[self.type.lower()]

    def numbers(self):
        source = self.color if self.type == "COLOR" else self.value
        return [float(v) for v in source[:self.width]]


class DomTexture(bpy.types.PropertyGroup):
    name: StringProperty(name="Name")
    sampler: IntProperty(name="Sampler", min=0, max=7)
    default: StringProperty(name="Shader default")
    use_default: BoolProperty(
        name="Use default",
        description="On: the shader's default texture is used and nothing is written. Off: the picture chosen here",
        default=True)
    source: EnumProperty(
        name="From",
        items=[("IMAGE", "Image", "A Blender image: written as its file name, and copied into "
                                  "mods\\DomRenderer\\textures when it is not there (saved as .png when it has no "
                                  "file the game can read)"),
               ("FILE", "File", "A file name: a picture in mods\\DomRenderer\\textures, one of the game's own "
                                "texture names, or white / black / grey / normal. A full path is copied into the "
                                "textures folder")],
        default="IMAGE", update=_value_edited)
    image: PointerProperty(name="Image", type=bpy.types.Image, update=_value_edited)
    file: StringProperty(name="File", subtype="FILE_PATH", update=_value_edited,
                         description="A file in mods\\DomRenderer\\textures or a game texture name (e.g. "
                                     "tornado_noise.png), white / black / grey / normal, or a picture anywhere "
                                     "(copied into the textures folder when written)")
    declared: BoolProperty(name="In the shader", default=True)


class DomMaterial(bpy.types.PropertyGroup):
    enabled: BoolProperty(
        name="DoM material",
        description="This material is drawn by the DomRenderer mod with the settings below: \"Write .dmat\" and "
                    "\"Export to game\" write <material name>.dmat for it",
        default=False)
    shader: StringProperty(
        name="Shader",
        description="The shader file (mods\\DomRenderer\\shaders\\<name>.hlsl, or the extra shader folder of the "
                    "add-on preferences). Its // param and // texture lines give the params and textures below",
        default="lit", search=_shader_search, search_options={"SORT", "SUGGESTION"}, update=_shader_changed)
    shader_status: StringProperty(name="Shader status", options={"SKIP_SAVE"})
    blend: EnumProperty(
        name="Blend",
        description="How the colour mixes with what is already on the screen",
        items=[("solid", "Solid", "Opaque: nothing mixes"),
               ("cutout", "Cutout", "Opaque, but pixels whose alpha is below Cutout are not drawn (leaves, fences)"),
               ("alpha", "Alpha", "See-through by the alpha: 0 invisible, 1 solid (glass, smoke, ghosts)"),
               ("add", "Add", "Adds its light: only ever brighter, black is invisible (fire, glow, magic)"),
               ("multiply", "Multiply", "Multiplies the screen by its colour: only ever darker, white is "
                                        "invisible (shadows, dirt)")],
        default="solid")
    pass_mode: EnumProperty(
        name="Pass",
        description="Which drawing round it joins",
        items=[("AUTO", "Auto", "Not written: solid for blend solid and cutout, see-through for the others"),
               ("solid", "Solid", "Drawn with the solid things, before the see-through ones"),
               ("seethrough", "See-through", "Drawn after the solid things, sorted far to near")],
        default="AUTO")
    cull: EnumProperty(
        name="Cull",
        description="Which side of each triangle is not drawn",
        items=[("back", "Back", "The usual: the back is not drawn"),
               ("none", "None", "Both sides show (thin shells, leaves, cloth)"),
               ("front", "Front", "The front is not drawn (the inside of a dome)")],
        default="back")
    depth_write: EnumProperty(
        name="Depth write",
        description="Whether it hides what is drawn behind it later",
        items=[("AUTO", "Auto", "Not written: on for blend solid and cutout, off for the others"),
               ("ON", "On", "Hides things behind it"),
               ("OFF", "Off", "Hides nothing (see-through things that must not block each other)")],
        default="AUTO")
    fog: FloatProperty(name="Fog", min=0.0, max=1.0, default=1.0,
                       description="How much of the level's fog it takes: 1 like the world, 0 none (a glow that "
                                   "stays bright in mist)")
    cutout: FloatProperty(name="Cutout", min=0.0, max=1.0, default=0.5,
                          description="For blend Cutout: alpha below this is not drawn")
    params: CollectionProperty(type=DomParam)
    textures: CollectionProperty(type=DomTexture)
    show_extra: BoolProperty(name="Not in this shader", default=False)


CLASSES = (DomParam, DomTexture, DomMaterial)


def shader_info(settings):
    """The ShaderInfo of the material's shader, or None when no file of that name is found."""
    path = dmat.find_shader(settings.shader, folders.shader_folders()) if settings.shader else ""
    return dmat.read_shader(path) if path else None


def sync_with_shader(settings):
    """Makes the param and texture lists follow the shader's declarations, in its order. Values set by the user stay;
    names the shader does not declare are kept (marked, not written) so switching shaders back loses nothing; an
    undeclared name still on its default is dropped."""
    global _filling
    info = shader_info(settings)
    if info is None:
        found = folders.shader_folders()
        settings.shader_status = (f"No {settings.shader}.hlsl in " + (" or ".join(found) if found else
                                  "a shaders folder (set the game folder in the add-on preferences)"))
        for item in list(settings.params) + list(settings.textures):
            item.declared = False
        return None
    settings.shader_status = (f"{os.path.basename(info.path)}: {len(info.params)} params, {len(info.textures)} "
                              f"textures" + (f".  Problem: {info.error}" if info.error else ""))
    _filling = True
    try:
        for index, p in enumerate(info.params):
            item = next((x for x in settings.params if x.name == p.name), None)
            if item is None:
                item = settings.params.add()
                item.name = p.name
                item.use_default = True
            item.type = p.type.upper()
            item.default = p.defaults
            item.declared = True
            if item.use_default:
                item.value = p.defaults
                item.color = p.defaults
            settings.params.move(_index(settings.params, p.name), index)
        for i in reversed(range(len(info.params), len(settings.params))):
            item = settings.params[i]
            item.declared = False
            if item.use_default:
                settings.params.remove(i)
        for index, t in enumerate(info.textures):
            item = next((x for x in settings.textures if x.name == t.name), None)
            if item is None:
                item = settings.textures.add()
                item.name = t.name
                item.use_default = True
            item.sampler = t.sampler
            item.default = t.default
            item.declared = True
            settings.textures.move(_index(settings.textures, t.name), index)
        for i in reversed(range(len(info.textures), len(settings.textures))):
            item = settings.textures[i]
            item.declared = False
            if item.use_default:
                settings.textures.remove(i)
    finally:
        _filling = False
    return info


def _index(collection, name):
    return next(i for i, x in enumerate(collection) if x.name == name)


def fill_from_dmat(settings, parsed):
    """Puts a read .dmat (dmat.Material) into the panel. Params with fewer numbers than their type keep the shader's
    default for the rest (as the game does)."""
    global _filling
    settings.enabled = True
    _filling = True
    try:
        settings.blend = parsed.blend
        settings.pass_mode = parsed.pass_ or "AUTO"
        settings.cull = parsed.cull
        settings.depth_write = "AUTO" if parsed.depth_write is None else ("ON" if parsed.depth_write else "OFF")
        settings.fog = parsed.fog
        settings.cutout = parsed.cutout
        for item in settings.params:
            item.use_default = True
        for item in settings.textures:
            item.use_default = True
    finally:
        _filling = False
    settings.shader = parsed.shader          # its update re-reads the shader (and resets the values on default)
    sync_with_shader(settings)
    _filling = True
    try:
        for name, numbers in parsed.params.items():
            item = next((x for x in settings.params if x.name == name), None)
            if item is None:                      # not declared by the shader: kept, marked, not written
                item = settings.params.add()
                item.name = name
                item.declared = False
                item.type = ("FLOAT", "FLOAT2", "FLOAT3", "FLOAT4")[min(len(numbers), 4) - 1]
                item.default = (0.0, 0.0, 0.0, 0.0)
            values = list(item.default)
            for i, n in enumerate(numbers[:4]):
                values[i] = n
            item.value = values
            item.color = values
            item.use_default = False
        for name, file in parsed.textures.items():
            item = next((x for x in settings.textures if x.name == name), None)
            if item is None:
                item = settings.textures.add()
                item.name = name
                item.declared = False
            item.source = "FILE"
            item.file = file
            item.image = None
            item.use_default = False
    finally:
        _filling = False

