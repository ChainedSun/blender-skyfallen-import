"""Turning the panel's settings into .dmat files and texture files in the game folder."""
import filecmp
import os
import re
import shutil

import bpy

from . import dmat, folders, props


def material_of(context):
    """The material the panel shows (Material Properties' material), or the active object's active one."""
    mat = getattr(context, "material", None)
    if mat is None and context.object is not None:
        mat = context.object.active_material
    return mat


def dom_materials(objects):
    """The DoM materials (panel switched on) in the objects' material slots, each once, in order."""
    found = []
    for obj in objects:
        for slot in getattr(obj, "material_slots", ()):
            mat = slot.material
            if mat is not None and mat.dom.enabled and mat not in found:
                found.append(mat)
    return found


def materials_for(context, scope):
    if scope == "ACTIVE":
        mat = material_of(context)
        return [mat] if mat is not None and mat.dom.enabled else []
    objects = context.selected_objects if scope == "SELECTED" else context.scene.objects
    return dom_materials(objects)


def foreign_files(materials):
    """The .dmat files these materials would replace that the panel did not write (or that were edited by hand
    since)."""
    folder = folders.renderer_folder("materials")
    found = []
    for mat in materials:
        path = os.path.join(folder, mat.name + ".dmat")
        if folder and os.path.exists(path) and not dmat.written_by_panel(path):
            found.append(path)
    return found


# ---- Textures ----
def _png_name(name):
    stem = re.sub(r"[^A-Za-z0-9_.\-]+", "_", os.path.splitext(name)[0]) or "texture"
    return stem + ".png"


def _copy_if_needed(source, dest, notes):
    if os.path.exists(dest):
        if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(dest)):
            return
        if filecmp.cmp(source, dest, shallow=False):
            return
        notes.append(f"replaced textures\\{os.path.basename(dest)} with {source}")
    else:
        notes.append(f"copied {os.path.basename(dest)} into the textures folder")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(source, dest + ".writing")
    os.replace(dest + ".writing", dest)


def _save_image_as_png(image, dest, notes):
    """Saves a Blender image (generated, painted, packed in an unreadable format) as a .png at dest."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    old_format = image.file_format
    try:
        image.file_format = "PNG"
        image.save(filepath=dest)
    finally:
        image.file_format = old_format
    notes.append(f"saved image '{image.name}' as textures\\{os.path.basename(dest)}")


def texture_file(item, textures_folder, notes, problems):
    """The file name written for a texture slot, putting the picture into the textures folder when needed. None
    when nothing usable is chosen."""
    if item.source == "IMAGE":
        image = item.image
        if image is None:
            problems.append(f"texture {item.name}: no image chosen (the shader's default is used)")
            return None
        path = bpy.path.abspath(image.filepath, library=image.library) if image.filepath else ""
        ext = os.path.splitext(path)[1].lower()
        readable = ext in dmat.TEXTURE_EXTENSIONS
        if image.packed_file is not None and readable:
            name = os.path.basename(path)
            dest = os.path.join(textures_folder, name)
            data = bytes(image.packed_file.data)
            if not (os.path.exists(dest) and open(dest, "rb").read() == data):
                dmat.write_atomic(dest, data)
                notes.append(f"wrote packed image '{image.name}' as textures\\{name}")
            return name
        if path and readable and os.path.isfile(path) and not image.is_dirty:
            name = os.path.basename(path)
            _copy_if_needed(path, os.path.join(textures_folder, name), notes)
            return name
        if not image.has_data and not image.packed_file and image.source == "FILE":
            problems.append(f"texture {item.name}: image '{image.name}' has no picture ({path or 'no file'})")
            return None
        name = _png_name(os.path.basename(path) if path else image.name)
        _save_image_as_png(image, os.path.join(textures_folder, name), notes)
        return name
    text = item.file.strip()
    if not text:
        problems.append(f"texture {item.name}: no file given (the shader's default is used)")
        return None
    if text.lower() in dmat.BUILT_IN_TEXTURES or not ("/" in text or "\\" in text or ":" in text):
        return text
    path = bpy.path.abspath(text)
    name = os.path.basename(path)
    if os.path.isfile(path):
        _copy_if_needed(path, os.path.join(textures_folder, name), notes)
    else:
        problems.append(f"texture {item.name}: {path} does not exist; written as {name}")
    return name


# ---- One material ----
def spec_for(mat, notes, problems):
    """The dict dmat.dmat_text takes, from the material's panel settings (textures put in place)."""
    s = mat.dom
    info = props.sync_with_shader(s)
    if info is None:
        problems.append(f"{mat.name}: {s.shader_status}")
    textures_folder = folders.renderer_folder("textures")
    spec = {
        "name": mat.name,
        "shader": s.shader,
        "blend": s.blend,
        "pass": None if s.pass_mode == "AUTO" else s.pass_mode,
        "cull": s.cull,
        "depth_write": None if s.depth_write == "AUTO" else s.depth_write == "ON",
        "fog": s.fog,
        "cutout": s.cutout if (s.blend == "cutout" or abs(s.cutout - 0.5) > 1e-6) else None,
        "params": [],
        "textures": [],
    }
    for item in s.params:
        if item.declared and not item.use_default:
            spec["params"].append((item.name, item.type.lower(), item.numbers(), list(item.default)))
    for item in s.textures:
        if item.declared and not item.use_default:
            file = texture_file(item, textures_folder, notes, problems)
            if file:
                spec["textures"].append((item.name, item.sampler, file, item.default))
    return spec


def write_material(mat, existing, notes, problems):
    """Writes <materials>\\<mat.name>.dmat. existing: what to do with a file the panel did not write ("BACKUP" keeps it
    as .bak, "SKIP" leaves it). Returns the path written, or None."""
    folder = folders.renderer_folder("materials")
    if not folder:
        problems.append("no game folder: set it in the add-on preferences (Edit > Preferences > Add-ons > DoM "
                        "material)")
        return None
    if not dmat.safe_name(mat.name):
        problems.append(f"'{mat.name}' cannot be a file name (no \\ / : * ? \" < > | or ..)")
        return None
    path = os.path.join(folder, mat.name + ".dmat")
    if os.path.exists(path) and not dmat.written_by_panel(path):
        if existing == "SKIP":
            notes.append(f"left {mat.name}.dmat as it is (not written by the panel)")
            return None
        backup = dmat.backup_path(path)
        shutil.copyfile(path, backup)
        notes.append(f"kept the old {mat.name}.dmat as {os.path.basename(backup)}")
    source = bpy.data.filepath and os.path.basename(bpy.data.filepath) or "an unsaved .blend"
    lines = dmat.dmat_text(spec_for(mat, notes, problems), source)
    dmat.write_atomic(path, dmat.file_text(lines))
    return path
