"""DoM material: sets up materials for the DomRenderer mod's own renderer in Blender and exports models to the game.

Material Properties > "DoM material" (switch it on in the panel's header):
  - Shader: one of the .hlsl files in the game's mods\\DomRenderer\\shaders (or the extra shader folder of the
    preferences). Its "// param" and "// texture" lines give the params and textures listed below.
  - Blend, Cull, Pass, Depth write, Fog, Cutout: the .dmat settings (the tooltips say what each does).
  - Params: each with its type and the shader's default. "Default" pressed = not written (the shader's default is
    used); changing a value releases it.
  - Textures: a Blender image (copied into mods\\DomRenderer\\textures when written) or a file name.
  - Read from .dmat: loads an existing <name>.dmat into the panel. Write .dmat: writes this material's file, or
    those of the selection / scene. Preview: a rough look in the viewport.
  - Export to game: the selection (or scene) as mods\\DomRenderer\\models\\<name>.glb with the .dmat of its
    materials. The game reads changed files again within a second.
A .dmat the panel did not write (or one edited by hand since) is never replaced silently: Blender asks, and the
old file is kept as <name>.dmat.bak.
"""
import os

import bpy
from bpy.props import BoolProperty, EnumProperty, PointerProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from . import bake, dmat, export, folders, preview, props, writing

bl_info = {
    "name": "DoM material (DomRenderer)",
    "author": "DOM: Second Dawn",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "Properties > Material > DoM material; File > Export > DoM model for the own renderer (.glb)",
    "description": "Material settings (.dmat) and .glb export for the DomRenderer mod of Dawn of Magic 2",
    "category": "Material",
}


# ---------------------------------------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------------------------------------
class DomMaterialPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    game_folder: StringProperty(
        name="Game folder", subtype="DIR_PATH",
        description="The Dawn of Magic 2 folder (the one with dawnofmagic2.exe). Empty: found by itself (GOG's "
                    "registry entry, then the usual install places). Shaders, materials, models and textures go "
                    "into its mods\\DomRenderer")
    shader_folder: StringProperty(
        name="Extra shader folder", subtype="DIR_PATH",
        description="Another folder with .hlsl files for the shader list (e.g. shaders you are writing). The game "
                    "itself only reads mods\\DomRenderer\\shaders: copy a shader there for the game to use it")

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "game_folder")
        found = folders.game_folder()
        if found:
            layout.label(text=f"Using: {found}", icon="CHECKMARK")
        else:
            layout.label(text="No game folder found: set it above", icon="ERROR")
        layout.prop(self, "shader_folder")


# ---------------------------------------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------------------------------------
EXISTING_ITEMS = [
    ("BACKUP", "Keep a .bak and write", "The old file is kept as <name>.dmat.bak (or .2.bak ...) and the panel's is "
                                        "written"),
    ("SKIP", "Leave them", "Files the panel did not write are not touched"),
]


def _report(op, notes, problems, done):
    for line in notes + problems:
        print("DoM material:", line)
    text = "; ".join([done] + notes + problems)
    op.report({"WARNING"} if problems else {"INFO"}, text)


class _AsksAboutOtherFiles:
    """invoke() asks before a .dmat that the panel did not write is replaced."""
    existing: EnumProperty(name="Files not written by the panel", items=EXISTING_ITEMS, default="BACKUP")

    def targets(self, context):
        return []

    def invoke(self, context, event):
        self._foreign = writing.foreign_files(self.targets(context))
        if self._foreign or getattr(self, "_always_dialog", False):
            return context.window_manager.invoke_props_dialog(self, width=520)
        return self.execute(context)

    def draw_foreign(self, layout):
        foreign = getattr(self, "_foreign", [])
        if not foreign:
            return
        box = layout.box()
        box.label(text="These .dmat files were not written by the panel (or were edited by hand):", icon="ERROR")
        for path in foreign:
            box.label(text="    " + os.path.basename(path))
        box.prop(self, "existing", expand=True)

    def draw(self, context):
        self.draw_foreign(self.layout)


class DOM_OT_refresh_shader(bpy.types.Operator):
    bl_idname = "dom_material.refresh_shader"
    bl_label = "Read the shader again"
    bl_description = ("Reads the shader file's // param and // texture lines again (after editing the shader). "
                      "Values you set stay")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mat = writing.material_of(context)
        if mat is None:
            return {"CANCELLED"}
        info = props.sync_with_shader(mat.dom)
        self.report({"INFO"} if info else {"WARNING"}, mat.dom.shader_status)
        return {"FINISHED"}


class DOM_OT_read_dmat(bpy.types.Operator, ImportHelper):
    bl_idname = "dom_material.read_dmat"
    bl_label = "Read from .dmat"
    bl_description = ("Loads a .dmat file into this material's panel (it starts at <material name>.dmat in the "
                      "game's materials folder). Params and textures the file does not set go back to the "
                      "shader's defaults")
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".dmat"
    filter_glob: StringProperty(default="*.dmat", options={"HIDDEN"})

    def invoke(self, context, event):
        mat = writing.material_of(context)
        folder = folders.renderer_folder("materials")
        if mat is not None and folder:
            self.filepath = os.path.join(folder, mat.name + ".dmat")
        return super().invoke(context, event)

    def execute(self, context):
        mat = writing.material_of(context)
        if mat is None:
            self.report({"ERROR"}, "No material")
            return {"CANCELLED"}
        try:
            parsed = dmat.read_dmat(self.filepath)
        except OSError as error:
            self.report({"ERROR"}, f"Cannot read {self.filepath}: {error}")
            return {"CANCELLED"}
        props.fill_from_dmat(mat.dom, parsed)
        problems = parsed.problems + dmat.check_against_shader(parsed, props.shader_info(mat.dom))
        for p in problems:
            print("DoM material:", os.path.basename(self.filepath), p)
        self.report({"WARNING"} if problems else {"INFO"},
                    f"Read {os.path.basename(self.filepath)}" + (f": {len(problems)} problems (see the system "
                                                                 f"console): " + problems[0] if problems else ""))
        return {"FINISHED"}


class DOM_OT_write_dmat(_AsksAboutOtherFiles, bpy.types.Operator):
    bl_idname = "dom_material.write_dmat"
    bl_label = "Write .dmat"
    bl_description = ("Writes <material name>.dmat into the game's mods\\DomRenderer\\materials, and copies the "
                      "chosen images into its textures folder. A file the panel did not write is kept as .bak "
                      "(you are asked first)")
    bl_options = {"REGISTER"}

    scope: EnumProperty(
        name="Which",
        items=[("ACTIVE", "This material", "Only the material shown"),
               ("SELECTED", "Selected objects", "Every DoM material on the selected objects"),
               ("SCENE", "Whole scene", "Every DoM material on the scene's objects")],
        default="ACTIVE")

    def targets(self, context):
        return writing.materials_for(context, self.scope)

    def execute(self, context):
        mats = self.targets(context)
        if not mats:
            self.report({"ERROR"}, "No DoM material to write (switch the panel on in the material's header)")
            return {"CANCELLED"}
        notes, problems, written = [], [], []
        for mat in mats:
            path = writing.write_material(mat, self.existing, notes, problems)
            if path:
                written.append(os.path.basename(path))
        _report(self, notes, problems, f"Wrote {', '.join(written) or 'nothing'} in "
                                       f"{folders.renderer_folder('materials')}")
        return {"FINISHED"}


class DOM_OT_preview(bpy.types.Operator):
    bl_idname = "dom_material.preview"
    bl_label = "Viewport preview"
    bl_description = ("Builds a few nodes that roughly show the look in the viewport (colour, texture, glow, "
                      "see-through, cull). The material's other nodes stay; only the Material Output's link moves "
                      "to the new ones. Animated parts of the shader show only in the game")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mat = writing.material_of(context)
        if mat is None:
            return {"CANCELLED"}
        self.report({"INFO"}, "Preview: " + preview.build(mat))
        return {"FINISHED"}


class DOM_OT_export_to_game(_AsksAboutOtherFiles, bpy.types.Operator):
    bl_idname = "dom_material.export_to_game"
    bl_label = "Export to game"
    bl_description = ("Exports the selection (or the visible scene) as mods\\DomRenderer\\models\\<name>.glb with "
                      "Blender's glTF exporter (+Y up, modifiers applied, tangents, vertex colours, skins and "
                      "animations) and writes the .dmat of its DoM materials. The game shows it within a second")
    bl_options = {"REGISTER"}
    _always_dialog = True

    model_name: StringProperty(name="Model name",
                               description="The file name: mods\\DomRenderer\\models\\<name>.glb (Lua: "
                                           "World.ShowModel(\"<name>\", x, y, z))")
    selected_only: BoolProperty(name="Selected only", default=True,
                                description="On: the selected objects (and the armatures that move them). Off: "
                                            "every visible object of the scene")

    def targets(self, context):
        objects = export.objects_to_export(context, self.selected_only)
        return writing.dom_materials([o for o in objects if o.type == "MESH"])

    def invoke(self, context, event):
        if not self.model_name:
            self.model_name = export.default_model_name(context)
        if not context.selected_objects:
            self.selected_only = False
        return super().invoke(context, event)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "model_name")
        layout.prop(self, "selected_only")
        layout.label(text="To: " + os.path.join(folders.renderer_folder("models") or "(no game folder)",
                                                (self.model_name or "?") + ".glb"))
        self.draw_foreign(layout)

    def execute(self, context):
        name = self.model_name.strip() or export.default_model_name(context)
        path, notes, problems = export.export_to_game(context, name, self.selected_only, self.existing)
        if path is None:
            self.report({"ERROR"}, "; ".join(problems))
            return {"CANCELLED"}
        context.scene.dom_model_name = name
        _report(self, notes, problems, f"Exported {path}")
        return {"FINISHED"}


# ---------------------------------------------------------------------------------------------------------
# The panel
# ---------------------------------------------------------------------------------------------------------
class _MaterialPanel:
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "material"

    @classmethod
    def poll(cls, context):
        return getattr(context, "material", None) is not None


class DOM_PT_material(_MaterialPanel, bpy.types.Panel):
    bl_label = "DoM material"
    bl_idname = "DOM_PT_material"

    def draw_header(self, context):
        self.layout.prop(context.material.dom, "enabled", text="")

    def draw(self, context):
        mat = context.material
        s = mat.dom
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        if not s.enabled:
            layout.label(text="Off: the game draws this material by its own .dmat, or plain grey")
            layout.operator(DOM_OT_read_dmat.bl_idname, icon="FILEBROWSER")
            return
        if not folders.game_folder():
            layout.label(text="No game folder: set it in the add-on preferences", icon="ERROR")
        row = layout.row(align=True)
        row.prop(s, "shader")
        row.operator(DOM_OT_refresh_shader.bl_idname, text="", icon="FILE_REFRESH")
        if s.shader_status:
            layout.label(text=s.shader_status, icon="ERROR" if s.shader_status.startswith("No ") or "Problem" in
                         s.shader_status else "INFO")
        layout.prop(s, "blend")
        layout.prop(s, "cull")
        col = layout.column()
        col.prop(s, "pass_mode")
        col.prop(s, "depth_write")
        layout.prop(s, "fog", slider=True)
        row = layout.row()
        row.active = s.blend == "cutout"
        row.prop(s, "cutout", slider=True)

        col = layout.column(align=True)
        row = col.row(align=True)
        row.operator(DOM_OT_read_dmat.bl_idname, icon="FILEBROWSER")
        row.operator(DOM_OT_write_dmat.bl_idname, icon="FILE_TICK").scope = "ACTIVE"
        row = col.row(align=True)
        row.operator(DOM_OT_write_dmat.bl_idname, text="Write selected").scope = "SELECTED"
        row.operator(DOM_OT_write_dmat.bl_idname, text="Write scene").scope = "SCENE"
        col.operator(DOM_OT_preview.bl_idname, icon="SHADING_RENDERED")
        row = layout.row(align=True)
        row.prop(context.scene, "dom_model_name", text="Model")
        row.operator(DOM_OT_export_to_game.bl_idname, icon="EXPORT")


class DOM_PT_material_params(_MaterialPanel, bpy.types.Panel):
    bl_label = "Params"
    bl_parent_id = "DOM_PT_material"

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.material.dom.enabled

    def draw(self, context):
        s = context.material.dom
        layout = self.layout
        declared = [p for p in s.params if p.declared]
        if not declared:
            layout.label(text="The shader declares no params")
        for p in declared:
            row = layout.row(align=True)
            split = row.split(factor=0.3, align=True)
            split.label(text=f"{p.name}  ({p.type.lower()})")
            values = split.row(align=True)
            values.active = not p.use_default
            if p.type == "COLOR":
                values.prop(p, "color", text="")
            else:
                for i in range(p.width):
                    values.prop(p, "value", index=i, text="")
            row.prop(p, "use_default", text="", icon="LOOP_BACK", toggle=True)
        _draw_extra(layout, s, [p.name for p in s.params if not p.declared], "params")


class DOM_PT_material_textures(_MaterialPanel, bpy.types.Panel):
    bl_label = "Textures"
    bl_parent_id = "DOM_PT_material"

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.material.dom.enabled

    def draw(self, context):
        s = context.material.dom
        layout = self.layout
        declared = [t for t in s.textures if t.declared]
        if not declared:
            layout.label(text="The shader declares no textures")
        for t in declared:
            box = layout.box()
            row = box.row(align=True)
            row.label(text=f"{t.name}  (s{t.sampler}, default {t.default})")
            row.prop(t, "use_default", text="", icon="LOOP_BACK", toggle=True)
            row = box.row(align=True)
            row.active = not t.use_default
            row.prop(t, "source", expand=True)
            if t.source == "IMAGE":
                box.template_ID(t, "image", open="image.open")
            else:
                box.prop(t, "file", text="")
        _draw_extra(layout, s, [t.name for t in s.textures if not t.declared], "textures")


def _draw_extra(layout, s, names, kind):
    if not names:
        return
    layout.label(text=f"Kept, not in this shader (not written): {', '.join(names)}", icon="INFO")


def menu_export(self, context):
    self.layout.operator(DOM_OT_export_to_game.bl_idname, text="DoM model for the own renderer (.glb)")


CLASSES = props.CLASSES + (DomMaterialPreferences, DOM_OT_refresh_shader, DOM_OT_read_dmat, DOM_OT_write_dmat,
                           DOM_OT_preview, DOM_OT_export_to_game, DOM_PT_material, DOM_PT_material_params,
                           DOM_PT_material_textures)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Material.dom = PointerProperty(type=props.DomMaterial)
    bake.register()
    bpy.types.Scene.dom_model_name = StringProperty(
        name="Model name", description="The model's file name for Export to game: mods\\DomRenderer\\models\\"
                                       "<name>.glb (empty: the active object's name)")
    bpy.types.TOPBAR_MT_file_export.append(menu_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(menu_export)
    del bpy.types.Scene.dom_model_name
    bake.unregister()
    del bpy.types.Material.dom
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
