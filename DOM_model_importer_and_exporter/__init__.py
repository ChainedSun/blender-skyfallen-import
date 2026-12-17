import os
import sys

import bpy
from bpy.props import BoolProperty, StringProperty
from bpy_extras.io_utils import ImportHelper, ExportHelper
from bpy.types import Operator

from . import building_panel

bl_info = {
    "name": "Skyfallen TheEngine 3D Data Importer/Exporter",
    "author": "Danil Gulin",
    "version": (2, 3, 0),
    "blender": (2, 80, 0),
    "location": "File > Import/Export > Skyfallen Geometry",
    "description": "Imports and exports BMS and BMA files, and writes buildings (BLD) from a collection",
    "warning": "",
    "category": "Import-Export",
}


def anim_importer():
    """The DoM .bsa importer add-on (dom_anim_import), or None when it is not installed."""
    try:
        import dom_anim_import
        return dom_anim_import
    except ImportError:
        pass
    for name, module in list(sys.modules.items()):
        if name.split(".")[-1] == "dom_anim_import" and hasattr(module, "import_files"):
            return module
    return None


class ImportGeometry(Operator, ImportHelper):
    bl_idname = "import_geometry.skyfallen_geometry"
    bl_label = "Skyfallen Geometry (*.bms, *.bma)"

    filter_glob: StringProperty(default="*.bms;*.bma", options={"HIDDEN"})
    import_animations: BoolProperty(
        name="Animations",
        description="Also import the model's animations: every .bsa beside it named after it (zoltar_stay.bma: "
                    "zoltar_*.bsa) with as many bones as its skeleton, each as its own action (needs the DoM .bsa importer)",
        default=True,
    )
    as_shown: BoolProperty(
        name="For a building",
        description="Show a static model as the game does: without this its left and right are swapped (letters read "
                    "backwards), which \"DoM Model\" swaps back when it exports. \"DoM Building\" needs it on",
        default=False,
    )

    def execute(self, context):
        print("Importing file", self.filepath)
        from . import import_geometry

        with open(self.filepath, "rb") as file:
            armature = import_geometry.read(file, self)
        if self.import_animations:
            self.add_animations(context, armature, import_geometry)
        return {"FINISHED"}

    def add_animations(self, context, armature, import_geometry):
        anims = anim_importer()
        if anims is None:
            self.report({"WARNING"}, "Animations: the DoM .bsa importer add-on is not installed, so none were imported")
            return
        if armature is None:
            self.report({"INFO"}, "Animations: this model has no skeleton, so it has none")
            return
        paths, other_bones = import_geometry.animation_files(
            self.filepath, anims.skeleton_bone_count(armature), anims.bsa_bone_count)
        for name in other_bones:
            print(f"  {name}: named after the model but made for another skeleton (bone count), not imported")
        if not paths:
            self.report({"INFO"}, f"Animations: no {import_geometry.model_base(self.filepath)}_*.bsa for this skeleton "
                                  f"beside the model")
            return
        imported, failed = anims.import_files(armature, paths, context.window_manager)
        for name, reason in failed:
            print(f"  {name}: not read ({reason})")
        text = anims.summary(imported, failed, len(paths))
        if other_bones:
            text += f"; left out, made for another skeleton: {len(other_bones)}"
        self.report({"WARNING"} if failed else {"INFO"}, "Animations: " + text)


class ExportGeometry(Operator, ExportHelper):
    bl_idname = "export_geometry.skyfallen_geometry"
    bl_label = "Skyfallen Geometry (*.bms)"

    filename_ext = ".bms"
    filter_glob: StringProperty(default="*.bms", options={"HIDDEN"})

    def execute(self, context):
        print("Exporting file", self.filepath)
        from . import export_geometry

        with open(self.filepath, "wb") as file:
            result = export_geometry.write(file, self, context)

        if result:
            self.report({"INFO"}, f"Exported to {self.filepath}")
            return {"FINISHED"}
        else:
            self.report({"ERROR"}, "Export failed - check console for details")
            return {"CANCELLED"}


class ExportModel(Operator, ExportHelper):
    """Export the selected armature's model as a Dawn of Magic .bma, with every animation as a .bsa beside it"""
    bl_idname = "export_geometry.dom_model"
    bl_label = "DoM Model and Animations (.bma + .bsa)"

    filename_ext = ".bma"
    filter_glob: StringProperty(default="*.bma", options={"HIDDEN"})
    export_animations: BoolProperty(
        name="Animations",
        description="Also write every action that moves the armature's bones as <model>_<action>.bsa beside the model",
        default=True,
    )

    def execute(self, context):
        from . import export_model

        armature = export_model.find_armature(context)
        if armature is None:
            self.report({"ERROR"}, "Select the model's armature (or a mesh it moves)")
            return {"CANCELLED"}
        try:
            report, warnings = export_model.export(context, armature, self.filepath, self.export_animations)
        except export_model.ExportError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        for line in report + warnings:
            print("  " + line)
        text = "; ".join(report)
        if warnings:
            text += f" ({len(warnings)} warnings: {warnings[0]}{' ...' if len(warnings) > 1 else ''}; the console lists them)"
        self.report({"WARNING"} if warnings else {"INFO"}, text)
        return {"FINISHED"}


class ExportDomModel(Operator, ExportHelper):
    """Export Dawn of Magic models: meshes no armature moves as a static .bms, meshes an armature moves as a .bma
    with every animation as a .bsa (nothing needs to be selected)"""
    bl_idname = "export_scene.dom_model"
    bl_label = "DoM Model (.bms / .bma + .bsa)"

    filename_ext = ""          # .bms or .bma, set by what is exported
    check_extension = None
    filter_glob: StringProperty(default="*.bms;*.bma", options={"HIDDEN"})
    selected_only: BoolProperty(
        name="Selected only",
        description="Only the selected meshes and armatures (off: every visible one in the scene)",
        default=False,
    )
    one_model: BoolProperty(
        name="Export as one model",
        description="Everything into the one file named here (one armature at most). Off: one file per armature "
                    "(.bma) and per plain mesh (.bms), each named after its object, in this folder",
        default=True,
    )
    export_animations: BoolProperty(
        name="Animations",
        description="With a .bma, also write every action that moves its armature's bones as <model>_<action>.bsa beside it",
        default=True,
    )

    def execute(self, context):
        from . import export_dom
        from .export_model import ExportError

        try:
            jobs = export_dom.plan(context, self.filepath, self.selected_only, self.one_model)
            report, warnings = export_dom.run(context, jobs, self.export_animations)
        except ExportError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        for line in report + warnings:
            print("  " + line)
        text = "; ".join(report)
        if warnings:
            text += f" ({len(warnings)} warnings: {warnings[0]}{' ...' if len(warnings) > 1 else ''}; the console lists them)"
        self.report({"WARNING"} if warnings else {"INFO"}, text)
        return {"FINISHED"}


def menu_import_geometry(self, context):
    self.layout.operator(ImportGeometry.bl_idname, text=ImportGeometry.bl_label)


def menu_export_geometry(self, context):
    self.layout.operator(ExportDomModel.bl_idname, text=ExportDomModel.bl_label)
    # The two older entries work on the selection (kept for files and scripts made with them).
    self.layout.operator(ExportGeometry.bl_idname, text="Skyfallen Geometry (*.bms), selected meshes")
    self.layout.operator(ExportModel.bl_idname, text="DoM Model and Animations (.bma + .bsa), selected armature")


def register():
    bpy.utils.register_class(ImportGeometry)
    bpy.utils.register_class(ExportGeometry)
    bpy.utils.register_class(ExportModel)
    bpy.utils.register_class(ExportDomModel)
    bpy.types.TOPBAR_MT_file_import.append(menu_import_geometry)
    bpy.types.TOPBAR_MT_file_export.append(menu_export_geometry)
    building_panel.register()


def unregister():
    building_panel.unregister()
    bpy.utils.unregister_class(ImportGeometry)
    bpy.utils.unregister_class(ExportGeometry)
    bpy.utils.unregister_class(ExportModel)
    bpy.utils.unregister_class(ExportDomModel)
    bpy.types.TOPBAR_MT_file_import.remove(menu_import_geometry)
    bpy.types.TOPBAR_MT_file_export.remove(menu_export_geometry)


if __name__ == "__main__":
    register()
