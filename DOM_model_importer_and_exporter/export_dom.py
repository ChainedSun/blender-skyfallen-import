"""One exporter for Dawn of Magic models (File > Export > "DoM Model (.bms / .bma + .bsa)").

It decides the format from what it is given, so nothing needs to be selected first:
  * meshes an armature moves (an Armature modifier, or parented to it) -> a skinned .bma with its .vmsp,
    and every action of the armature as <model>_<action>.bsa beside it (export_model.export);
  * meshes no armature moves -> a static .bms with its .vmsp (export_geometry.export_static).

Options (the export window):
  Selected only        off: every visible mesh and armature in the scene; on: only the selected ones.
  Export as one model  on: everything into the one file named in the window (its extension is set to .bms
                       or .bma by what is exported); one model holds one armature, and cannot mix meshes an
                       armature moves with meshes none moves.
                       off: one file per armature (.bma) and per plain mesh (.bms), each named after its
                       object, in the window's folder.
  Animations           write the .bsa files with a .bma.
"""
import os
import re

from . import export_geometry
from . import export_model
from .export_model import ExportError


def armature_of(obj):
    """The armature that moves a mesh (its Armature modifier, else an armature parent), or None."""
    for modifier in obj.modifiers:
        if modifier.type == "ARMATURE" and modifier.object is not None:
            return modifier.object
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        return obj.parent
    return None


def file_stem(name):
    """An object's name as a file name: without a model extension (the importer names an armature after
    its file, "zoltar_stay.bma") and without characters a file name cannot have."""
    stem = os.path.splitext(name)[0] if name.lower().endswith((".bma", ".bms")) else name
    return re.sub(r'[<>:"/\\|?*]+', "_", stem).strip() or "model"


def plan(context, filepath, selected_only, one_model):
    """What to write: a list of (kind, path, what), kind "bma" (what = the armature) or "bms" (what = the
    meshes). Raises ExportError when the choice cannot be exported as asked."""
    if selected_only:
        objects = list(context.selected_objects)
    else:
        objects = [obj for obj in context.view_layer.objects if obj.visible_get()]
    armatures, plain = [], []
    for obj in objects:
        if obj.type == "ARMATURE":
            if obj not in armatures:
                armatures.append(obj)
        elif obj.type == "MESH":
            armature = armature_of(obj)
            if armature is None:
                plain.append(obj)
            elif armature not in armatures:
                armatures.append(armature)
    where = "selected" if selected_only else "visible"
    if not armatures and not plain:
        raise ExportError(f"Nothing to export: no {where} mesh or armature")

    folder = os.path.dirname(filepath)
    jobs = []
    if one_model:
        base = os.path.join(folder, file_stem(os.path.basename(filepath)))
        if len(armatures) > 1:
            raise ExportError("One model holds one armature; found " + ", ".join(a.name for a in armatures) +
                              ". Untick \"Export as one model\" (one file each), or tick \"Selected only\" and select one")
        if armatures and plain:
            raise ExportError(f"\"{armatures[0].name}\" moves some meshes but not " + ", ".join(m.name for m in plain[:4]) +
                              (" ..." if len(plain) > 4 else "") + ": parent them to the armature (or give them an "
                              "Armature modifier), or untick \"Export as one model\"")
        if armatures:
            jobs.append(("bma", base + ".bma", armatures[0]))
        else:
            jobs.append(("bms", base + ".bms", plain))
    else:
        for armature in armatures:
            jobs.append(("bma", os.path.join(folder, file_stem(armature.name) + ".bma"), armature))
        for mesh in plain:
            jobs.append(("bms", os.path.join(folder, file_stem(mesh.name) + ".bms"), [mesh]))
        seen = {}
        for _kind, path, what in jobs:
            key = os.path.splitext(path)[0].lower()   # a .bma and a .bms of one name would share the .vmsp
            name = what.name if hasattr(what, "name") else what[0].name
            if key in seen:
                raise ExportError(f"\"{seen[key]}\" and \"{name}\" would both be written as {os.path.basename(key)}: rename one")
            seen[key] = name
    return jobs


def run(context, jobs, with_animations):
    """Writes the planned files. Returns (report lines, warnings)."""
    report, warnings = [], []
    for kind, path, what in jobs:
        if kind == "bma":
            lines, problems = export_model.export(context, what, path, with_animations)
            report.extend(lines)
            warnings.extend(problems)
        elif export_geometry.export_static(path, what):
            report.append(f"{os.path.basename(path)}: {len(what)} mesh(es) as a static model (and its .vmsp)")
        else:
            raise ExportError(f"{os.path.basename(path)} could not be written (the console says why)")
    return report, warnings
