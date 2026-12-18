"""The "DoM Building" panel (3D view, side bar, tab "DoM"), its settings, its guide and File > Export > "DoM Building".

The settings live on Blender's own things, so they are saved in the .blend: collection.dom_building, object.dom_building,
material.dom_building. What they do is in building.py.
"""
import os

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup

# The guide, as the panel shows it: (heading, lines). Short lines: the side bar is narrow.
GUIDE = (
    ("From here to the game", (
        "1. Put the house into a collection; its name",
        "    becomes the file name (a-z, 0-9, _).",
        "2. Press \"This collection is a building\".",
        "3. Name the roof's material or object \"roof...\".",
        "4. Put an Empty named \"entrance\" on the ground",
        "    before every door.",
        "5. Folder: one of your own in the game's",
        "    mods\\LooseFiles. Then \"Write the building\".",
        "6. Restart the game (it looks for new files when",
        "    it starts). In a level: Ctrl + E, the map",
        "    editor. Search for the name on the left, click",
        "    it, click into the world. Not in the list?",
        "    Tick \"what no level uses, too\".",
        "7. \"Show it in the game\". A house with doors: let",
        "    it make the world new, or they stay shut.",
        "Written again later? Restart the game; the level",
        "keeps the house where it stands. The examples",
        "below show everything that is told here.")),
    ("Size and place", (
        "1 unit here = 1 unit there; a person is 1.8 tall.",
        "The ground is Z = 0, the house is placed by",
        "Blender's origin. Doors: 1.4 wide or more, 2.2",
        "high. Rooms: 2.8 high or more. Letters and left",
        "and right come out as you see them here.")),
    ("Floor, wall, roof", (
        "Floor: every face that looks up, up to a slope",
        "of 50 degrees. Wall: every other face. Nothing",
        "to do for that, unless you want it otherwise:",
        "a material can be set to Floor, Wall or Nothing.",
        "Faces have a front and a back: switch on",
        "Overlays > Face Orientation, outside is blue.",
        "Roof: what goes away while you are inside.",
        "Inside: what is drawn only while you are inside.",
        "Outside: what is always there (the rest).")),
    ("Stairs", (
        "Each straight flight is an object of its own,",
        "named \"stairs...\" (or set to Stairs). It looks as",
        "you made it; the feet get a smooth ramp.",
        "Not steeper than 45 degrees, 1.4 wide or more.",
        "Leave 2 units of room above the steps: cut the",
        "hole in the floor above large enough.")),
    ("Storeys", (
        "Found by themselves: floors with something over",
        "them, 1.8 apart or more. Tall outer walls are cut",
        "at each storey for the game, not in your file.",
        "\"Hide the storeys above\": what is over the player",
        "goes out of sight, with everyone and everything",
        "that stands there. It writes one file more for",
        "every storey more (house.bld, house_2.bld ...);",
        "you place only house.bld, the others come with it.")),
    ("Lamps", (
        "A Blender light in the collection is a lamp in",
        "the game. Its place and its colour count, and",
        "\"Reaches\" below; Blender's power, size and kind",
        "do not: it shines to all sides. \"Flame\" adds the",
        "game's fire and its sound, and it flickers. Shape",
        "the lamp or torch itself as a mesh of the house.",
        "Inside it is dark by day, too: give every room one.")),
    ("Doors that open", (
        "A mesh named \"door...\" (or set to it), shut, as an",
        "object of its own. It turns round its origin: put",
        "the 3D cursor on the hinge, then Object > Set",
        "Origin > Origin to 3D Cursor. Try it here: R, Z,",
        "90, and take it back. \"Opens by\" is that number,",
        "negative for the other way. A handle: parent it",
        "to the door (Ctrl + P). It opens for everyone who",
        "comes within 2 units and shuts behind them.",
        "Leave a small gap to the frame and the floor.",
        "\"door frame\" and \"doorstep\" are no doors. Before",
        "a front door the Empty \"entrance\" is still needed.")),
    ("Pictures", (
        "A material's Base Color picture (256, 512, 1024",
        "pixels) is written with the building. A .dds is",
        "taken as one of the game's own, by its name.",
        "No picture: the colour is used. Emission glows.")),
    ("Parts of the game's own models", (
        "File > Import, with \"For a building\" switched on:",
        "then they look here as in the game and can go into",
        "your building. (Without it they come in mirrored,",
        "which is right only for changing that model.)")),
)


class DomBuildingCollection(PropertyGroup):
    is_building: BoolProperty(name="This collection is a building", default=False)
    hide_storeys: BoolProperty(
        name="Hide the storeys above", default=True,
        description="While the player is on one storey, everything above it goes away, not only the roof. Writes one .bld more "
                    "for every storey more; only the first is placed, the others come with it")
    walk_points: BoolProperty(
        name="Creatures can walk inside", default=True,
        description="Work out the points creatures find their way by on the floors and stairs, with the entrances as doors")
    folder: StringProperty(
        name="Folder", subtype="DIR_PATH", default="",
        description="Where the files go: a folder of your own in the game's mods\\LooseFiles")
    last: StringProperty(default="")           # the last export's lines, shown in the panel


class DomBuildingObject(PropertyGroup):
    role: EnumProperty(name="This object is", default="AUTO", items=(
        ("AUTO", "As its name says", "\"stairs...\", \"roof...\", \"door...\", and Empties \"entrance...\" and \"inside...\"; anything else is an ordinary part"),
        ("NORMAL", "An ordinary part", "Seen, and it stops the player"),
        ("STAIRS", "Stairs", "One straight flight: seen as it is, walked on as a smooth ramp"),
        ("ROOF", "Roof", "Goes away while the player is inside"),
        ("DOOR", "Door that opens", "Turns round its origin (the hinge) when somebody comes near; a handle parented to it turns with it"),
        ("LOOKS", "Only seen", "The player walks through it (curtains, plants, small things)"),
        ("COLLISION", "Only collision", "Not seen; it stops the player (a simple shape in place of a detailed one)"),
        ("ENTRANCE", "Entrance (an Empty)", "On the ground before a door: creatures come in here"),
        ("INSIDE", "Inside box (an Empty)", "Being in this box is being inside. Takes the place of the boxes the export works out"),
        ("IGNORE", "Nothing", "Left out of the building"),
    ))
    storey: IntProperty(
        name="Storey", default=0, min=0, max=20,
        description="The storey the object belongs to, 1 the lowest. 0: worked out from its height")
    opens: FloatProperty(
        name="Opens by", default=90.0, min=-180.0, max=180.0, subtype="NONE", precision=0,
        description="Degrees the door turns round its origin, as Blender counts them (R, Z, 90). Negative: the other way")
    reach: FloatProperty(
        name="Reaches", default=8.0, min=1.0, max=60.0, precision=1,
        description="How far the lamp's light goes. (Blender's power does not count in the game, its colour does)")
    flicker: BoolProperty(name="Flickers", default=False, description="As a torch or a candle does")
    flame: EnumProperty(name="Flame", default="NONE", items=(
        ("NONE", "None", "Only light: a lantern, a lamp, a window"),
        ("SMALL", "Small, as a torch's", "The game's flame and crackling just under the light's place; flickers"),
        ("LARGE", "Large, as a fire's", "The game's large flames and crackling just under the light's place; flickers"),
    ))


class DomBuildingMaterial(PropertyGroup):
    part: EnumProperty(name="Goes away", default="AUTO", items=(
        ("AUTO", "As its name says", "\"roof...\", \"indoor...\", \"outdoor...\"; anything else is always there"),
        ("ROOF", "Roof: while inside", "Goes away while the player is inside"),
        ("INDOOR", "Inside: while outside", "Drawn only while the player is inside"),
        ("OUTDOOR", "Never", "Always drawn"),
    ))
    walk: EnumProperty(name="To the feet", default="AUTO", items=(
        ("AUTO", "Floor or wall by its slope", "A face that looks up is a floor, every other one a wall"),
        ("FLOOR", "Floor", "Can be stood on, also when steep"),
        ("WALL", "Wall", "Stops the player; creatures do not stand on it (a table top)"),
        ("NONE", "Nothing", "The player walks through it"),
    ))


def building_of(context):
    """The building collection being worked on: the active collection or the one around it, else the active
    object's, else the file's only one."""
    def holder(collection):
        if collection.dom_building.is_building:
            return collection
        for outer in bpy.data.collections:
            if outer.dom_building.is_building and collection in outer.children_recursive:
                return outer
        return None

    found = holder(context.collection) if context.collection else None
    if found is None and context.object is not None:
        found = next((h for h in map(holder, context.object.users_collection) if h), None)
    if found is None:
        marked = [c for c in bpy.data.collections if c.dom_building.is_building]
        found = marked[0] if len(marked) == 1 else None
    return found


class DOM_OT_mark_building(Operator):
    bl_idname = "dom.mark_building"
    bl_label = "This collection is a building"
    bl_description = "Make the active collection (the one chosen in the Outliner) a building"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.collection is not None and context.collection != context.scene.collection

    def execute(self, context):
        context.collection.dom_building.is_building = True
        return {"FINISHED"}


class DOM_OT_example_house(Operator):
    bl_idname = "dom.example_house"
    bl_label = "Make the example house"
    bl_description = "A house of two storeys with stairs, a balcony and a sign, in a new collection: everything the guide " \
                     "speaks of, to look at and to try"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from . import building_example
        collection = building_example.make(context)
        self.report({"INFO"}, f'Made the collection "{collection.name}"')
        return {"FINISHED"}


class DOM_OT_example_tower(Operator):
    bl_idname = "dom.example_tower"
    bl_label = "Make the example of three storeys"
    bl_description = "A house of three storeys with doors that open, a torch and two lamps, in a new collection"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from . import building_example
        collection = building_example.make_tower(context)
        self.report({"INFO"}, f'Made the collection "{collection.name}"')
        return {"FINISHED"}


class ExportDomBuilding(Operator):
    """Write the building collection as the game's files: .bld, .bms, .vmsp, .cms and its pictures"""
    bl_idname = "export_scene.dom_building"
    bl_label = "Write the building"

    directory: StringProperty(subtype="DIR_PATH", options={"SKIP_SAVE"})
    filter_folder: BoolProperty(default=True, options={"HIDDEN"})
    ask: BoolProperty(default=True, options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        collection = building_of(context)
        if collection is None:
            return self.execute(context)        # says what is missing
        folder = bpy.path.abspath(collection.dom_building.folder) if collection.dom_building.folder else ""
        if folder and not self.ask:
            self.directory = folder
            return self.execute(context)
        self.directory = folder
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from . import building
        from .cms import CmsError

        collection = building_of(context)
        if collection is None:
            self.report({"ERROR"}, "No building: choose the house's collection in the Outliner and press \"This collection is a "
                                   "building\" (3D view, side bar (N), tab DoM)")
            return {"CANCELLED"}
        settings = collection.dom_building
        if not self.directory:
            self.report({"ERROR"}, "No folder chosen")
            return {"CANCELLED"}
        if context.mode == "EDIT_MESH":         # what is being edited is not in the mesh yet
            bpy.ops.object.mode_set(mode="OBJECT")
        try:
            report, warnings = building.write_building(collection, self.directory, settings.hide_storeys, settings.walk_points)
        except (building.BuildingError, CmsError) as error:
            settings.last = "NOT WRITTEN: " + str(error)
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        except OSError as error:
            settings.last = f"NOT WRITTEN: the folder cannot be written to ({error})"
            self.report({"ERROR"}, settings.last)
            return {"CANCELLED"}
        settings.folder = self.directory
        settings.last = "\n".join(["Note: " + line for line in warnings] + report)
        for line in settings.last.split("\n"):
            print("  " + line)
        self.report({"WARNING"} if warnings else {"INFO"},
                    report[0] + (f"; {len(warnings)} notes, the panel lists them" if warnings else ""))
        return {"FINISHED"}


def wrapped(layout, text, context, icon="NONE"):
    """A text over as many lines as the side bar's width needs."""
    width = max(20, int(context.region.width / (7.2 * context.preferences.system.ui_scale)) - 4)
    line, lines = "", []
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    for number, line in enumerate(lines + [line]):
        layout.label(text=line, icon=icon if number == 0 else ("BLANK1" if icon != "NONE" else "NONE"))


class BuildingPanel:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "DoM"


class DOM_PT_building(BuildingPanel, Panel):
    bl_label = "DoM Building"

    def draw(self, context):
        layout = self.layout
        collection = building_of(context)
        if collection is None:
            wrapped(layout, "Choose the house's collection in the Outliner, then:", context)
            layout.operator(DOM_OT_mark_building.bl_idname, icon="HOME")
            layout.operator(DOM_OT_example_house.bl_idname, icon="MESH_CUBE")
            layout.operator(DOM_OT_example_tower.bl_idname, icon="MESH_CUBE")
            return
        from .building import file_name
        settings = collection.dom_building
        layout.label(text=f"{collection.name}: {file_name(collection.name) or '?'}.bld", icon="HOME")
        layout.prop(settings, "hide_storeys")
        layout.prop(settings, "walk_points")
        layout.prop(settings, "folder")
        layout.operator(ExportDomBuilding.bl_idname, icon="EXPORT").ask = False
        if settings.last:
            box = layout.box()
            column = box.column(align=True)
            for line in settings.last.split("\n"):
                bad = line.startswith("NOT WRITTEN")
                wrapped(column, line, context, "ERROR" if bad or line.startswith("Note:") else "DOT")


class DOM_PT_building_object(BuildingPanel, Panel):
    bl_label = "This object and its material"
    bl_parent_id = "DOM_PT_building"

    @classmethod
    def poll(cls, context):
        return context.object is not None and building_of(context) is not None

    def draw(self, context):
        from .building import material_part, object_role
        layout = self.layout
        obj = context.object
        names = {item.identifier: item.name for item in DomBuildingObject.bl_rna.properties["role"].enum_items}
        layout.label(text=obj.name, icon="OBJECT_DATA")
        if obj.type == "LIGHT":
            layout.label(text="A lamp: its place and colour count")
            layout.prop(obj.dom_building, "reach")
            layout.prop(obj.dom_building, "flame")
            row = layout.row()
            row.enabled = obj.dom_building.flame == "NONE"
            row.prop(obj.dom_building, "flicker")
            return
        layout.prop(obj.dom_building, "role", text="")
        if obj.dom_building.role == "AUTO":
            layout.label(text="Now: " + names[object_role(obj)].lower())
        if obj.type != "MESH":
            return
        if object_role(obj) == "DOOR":
            layout.prop(obj.dom_building, "opens")
        else:
            layout.prop(obj.dom_building, "storey")
        material = obj.active_material
        if material is not None:
            layout.separator()
            layout.label(text=material.name, icon="MATERIAL")
            layout.prop(material.dom_building, "part")
            if material.dom_building.part == "AUTO":
                layout.label(text="Now: " + {"roof": "goes away while inside", "indoor": "drawn only while inside",
                                             "outdoor": "always there"}[material_part(material)])
            layout.prop(material.dom_building, "walk")


class DOM_PT_building_guide(BuildingPanel, Panel):
    bl_label = "How to"
    bl_parent_id = "DOM_PT_building"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        for heading, lines in GUIDE:
            column = self.layout.column(align=True)
            column.label(text=heading, icon="INFO")
            for line in lines:
                column.label(text=line)
        self.layout.operator(DOM_OT_example_house.bl_idname, icon="MESH_CUBE")
        self.layout.operator(DOM_OT_example_tower.bl_idname, icon="MESH_CUBE")


def menu_export(self, context):
    self.layout.operator(ExportDomBuilding.bl_idname, text="DoM Building (.bld + .bms + .cms)").ask = True


CLASSES = (DomBuildingCollection, DomBuildingObject, DomBuildingMaterial, DOM_OT_mark_building, DOM_OT_example_house,
           DOM_OT_example_tower, ExportDomBuilding, DOM_PT_building, DOM_PT_building_object, DOM_PT_building_guide)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Collection.dom_building = PointerProperty(type=DomBuildingCollection)
    bpy.types.Object.dom_building = PointerProperty(type=DomBuildingObject)
    bpy.types.Material.dom_building = PointerProperty(type=DomBuildingMaterial)
    bpy.types.TOPBAR_MT_file_export.append(menu_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(menu_export)
    del bpy.types.Material.dom_building
    del bpy.types.Object.dom_building
    del bpy.types.Collection.dom_building
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
