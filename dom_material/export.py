"""Export to game: the selection or the scene as mods\\DomRenderer\\models\\<name>.glb, with Blender's own glTF exporter.

The settings are options of Blender 5.0's bpy.ops.export_scene.gltf (listed by its RNA type,
bpy.ops.export_scene.gltf.get_rna_type().properties), chosen for the mod's loader (DOM-SecondDawn own-models.h and
PLANNING "Own renderer, step 5 as built"; Tools/renderer/make_tornado.py uses the same ones for the static tornado):
  export_format 'GLB'        the loader reads binary glTF only
  export_yup True            glTF's +Y up; the loader then turns Blender (x, y, z) into game (x, z, y)
  export_apply True          modifiers applied (the loader sees the mesh as the viewport shows it)
  export_texcoords / export_normals / export_tangents True
                             UVs, normals, tangents (the loader makes missing tangents itself; these are Blender's)
  export_vertex_color 'ACTIVE'   the active colour attribute becomes COLOR_0 (the shaders multiply by it)
  export_materials 'EXPORT'  the material NAMES are what link a mesh to <name>.dmat
  export_image_format 'NONE' no pictures inside the .glb: the .dmat names the textures
  export_skins / export_animations True   skins and actions, for the skinned models of step 9
  export_morph False         no shape keys: the loader rejects sparse accessors, which shape keys may use
  export_cameras / export_lights False
  draco compression off (its default): the loader cannot read it
"""
import os
import shutil
import tempfile

import bpy

from . import dmat, folders, writing

EXPORT_OPTIONS = dict(
    export_format="GLB", export_yup=True, export_apply=True, export_texcoords=True, export_normals=True,
    export_tangents=True, export_vertex_color="ACTIVE", export_materials="EXPORT", export_image_format="NONE",
    export_skins=True, export_animations=True, export_morph=False, export_cameras=False, export_lights=False,
)


def objects_to_export(context, selected_only):
    """The objects that go into the model: the selection (plus the armatures that move selected meshes), or every
    visible object of the scene."""
    if not selected_only:
        return [o for o in context.scene.objects if o.visible_get()]
    chosen = list(context.selected_objects)
    for obj in list(chosen):
        for mod in getattr(obj, "modifiers", ()):
            if mod.type == "ARMATURE" and mod.object is not None and mod.object not in chosen:
                chosen.append(mod.object)
        if obj.parent is not None and obj.parent.type == "ARMATURE" and obj.parent not in chosen:
            chosen.append(obj.parent)
    return chosen


def default_model_name(context):
    scene_name = context.scene.dom_model_name.strip()
    if scene_name:
        return scene_name
    if context.object is not None:
        return context.object.name
    return os.path.splitext(os.path.basename(bpy.data.filepath))[0] or "model"


def export_glb(context, name, objects):
    """Writes <models>\\<name>.glb: exported into a hidden folder beside it, then moved in with one rename, so the game
    (which reloads changed models) never reads half a file. Returns the path."""
    models = folders.renderer_folder("models")
    os.makedirs(models, exist_ok=True)
    temp_folder = tempfile.mkdtemp(prefix=".blender-export-", dir=models)
    temp = os.path.join(temp_folder, name + ".glb")
    view_layer = context.view_layer
    was_selected = [o for o in view_layer.objects if o.select_get()]
    active = view_layer.objects.active
    try:
        for o in was_selected:
            o.select_set(False)
        for o in objects:
            if o.name in view_layer.objects:
                o.select_set(True)
        bpy.ops.export_scene.gltf(filepath=temp, use_selection=True, **EXPORT_OPTIONS)
        target = os.path.join(models, name + ".glb")
        os.replace(temp, target)
        return target
    finally:
        for o in view_layer.objects:
            o.select_set(o in was_selected)
        view_layer.objects.active = active
        shutil.rmtree(temp_folder, ignore_errors=True)


def export_to_game(context, name, selected_only, existing):
    """Exports the model and writes the .dmat of every DoM material on it. Returns (path, notes, problems)."""
    notes, problems = [], []
    if not folders.renderer_folder("models"):
        problems.append("no game folder: set it in the add-on preferences (Edit > Preferences > Add-ons > DoM "
                        "material)")
        return None, notes, problems
    if not dmat.safe_name(name):
        problems.append(f"'{name}' cannot be a file name")
        return None, notes, problems
    objects = objects_to_export(context, selected_only)
    meshes = [o for o in objects if o.type == "MESH"]
    if not meshes:
        problems.append("nothing to export: no mesh " + ("selected" if selected_only else "visible in the scene"))
        return None, notes, problems
    mats = writing.dom_materials(meshes)
    for mat in mats:                      # the materials first: the model then shows with them at once
        writing.write_material(mat, existing, notes, problems)
    path = export_glb(context, name, objects)
    plain = sorted({slot.material.name for o in meshes for slot in o.material_slots
                    if slot.material is not None and not slot.material.dom.enabled})
    notes.insert(0, f"{len(meshes)} meshes, {len(mats)} .dmat written")
    if plain:
        notes.append("no DoM settings (the game uses its .dmat if there is one, else plain grey): " + ", ".join(plain))
    return path, notes, problems
