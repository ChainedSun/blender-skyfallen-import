import bpy
from bpy.props import StringProperty
from bpy_extras.io_utils import ImportHelper, ExportHelper
from bpy.types import Operator

bl_info = {
    "name": "Skyfallen TheEngine 3D Data Importer/Exporter",
    "author": "Danil Gulin",
    "version": (2, 1, 0),
    "blender": (2, 80, 0),
    "location": "File > Import/Export > Skyfallen Geometry",
    "description": "Imports and exports BMS and BMA files",
    "warning": "",
    "category": "Import-Export",
}


class ImportGeometry(Operator, ImportHelper):
    bl_idname = "import_geometry.skyfallen_geometry"
    bl_label = "Skyfallen Geometry (*.bms, *.bma)"

    filter_glob: StringProperty(default="*.bms;*.bma", options={"HIDDEN"})

    def execute(self, context):
        print("Importing file", self.filepath)
        from . import import_geometry

        with open(self.filepath, "rb") as file:
            import_geometry.read(file, self)
        return {"FINISHED"}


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


def menu_import_geometry(self, context):
    self.layout.operator(ImportGeometry.bl_idname, text=ImportGeometry.bl_label)


def menu_export_geometry(self, context):
    self.layout.operator(ExportGeometry.bl_idname, text=ExportGeometry.bl_label)


def register():
    bpy.utils.register_class(ImportGeometry)
    bpy.utils.register_class(ExportGeometry)
    bpy.types.TOPBAR_MT_file_import.append(menu_import_geometry)
    bpy.types.TOPBAR_MT_file_export.append(menu_export_geometry)


def unregister():
    bpy.utils.unregister_class(ImportGeometry)
    bpy.utils.unregister_class(ExportGeometry)
    bpy.types.TOPBAR_MT_file_import.remove(menu_import_geometry)
    bpy.types.TOPBAR_MT_file_export.remove(menu_export_geometry)


if __name__ == "__main__":
    register()
