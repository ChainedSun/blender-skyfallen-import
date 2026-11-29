"""Dawn of Magic .bsa animation importer.

Keys a .bsa animation onto an armature made by the DoM model importer (DOM_model_importer_and_exporter),
which records on every bone what this needs: its place in the skeleton's order (BONE_INDEX: the order a
.bsa lists bones in) and its rest place as the model file gives it (BONE_REST).

The .bsa (raw; the game's reader 0x006FE3E0): version (2.0 to 2.2), the AnimationHeader label, frames,
bones, the frame rate (30), then for every frame the AnimationFrame label and for every bone 7 floats:
its rotation (x, y, z, w) and position, both relative to its parent bone. 2.1 and 2.2 add boxes at the
end, which are not needed here.

How a frame is keyed, all in the armature's own space (the file's; the object carries the turn to
Blender's axes):
  1. Where the game puts each bone: its parent's place times its own rotation and position.
  2. Blender's bones point another way than the game's (a Blender bone runs from its head to its tail), so
     each bone has one fixed correction, from its game rest place to its Blender rest place, worked out
     from the rest pose the model file gives (not from the animation's first frame, which need not be the
     rest pose). The Blender bone's place for the frame: the game's place times that correction.
  3. Blender wants each bone's change from its rest pose, relative to its parent's place this frame:
     place = parent's place x (its rest relative to its parent's rest) x change. That is solved for the
     change, which is keyed as location and rotation.
Bones the file does not move keep their rest pose relative to their parent; file bones without a
Blender bone are skipped.

Many files at once: each becomes its own action, named after its file and kept (Blender's fake user:
an action nothing uses is otherwise deleted when the .blend is saved), so none is lost when the next one
goes on the armature. The first stays on the armature; the others are in the Action editor's list. An
action this importer made from a file of the same name is replaced, not doubled. The model importer's
Animations option calls import_files() with the .bsa files beside the model.
"""
import os
import re
import struct

import bpy
from bpy.props import CollectionProperty, EnumProperty, StringProperty
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix, Quaternion, Vector

bl_info = {
    "name": "Dawn of Magic BSA Importer",
    "author": "Vladilon & Assistant",
    "version": (17, 0, 0),
    "blender": (4, 2, 0),
    "location": "File > Import > DOM Animation (.bsa)",
    "description": "Imports raw Dawn of Magic .bsa animations onto an armature from the DoM model importer",
    "category": "Import-Export",
}

# Set on every bone by the DoM model importer (import_geometry.py).
BONE_INDEX = "dom_index"
BONE_REST = "dom_rest"
# Set on every action made here: the .bsa file it came from (a later import of that name replaces it).
ACTION_SOURCE = "dom_bsa"

HEADER_SIZE = 20          # version (4), AnimationHeader label (4), frames, bones, frame rate (4 each)
FRAME_LABEL_SIZE = 4
BONE_SIZE = 28            # 7 floats
KNOWN_VERSIONS = ((2, 0), (2, 1), (2, 2))
WRITTEN_VERSION = (2, 0)  # what write_bsa writes: no boxes at the end (2.1 and 2.2 add them)
GAME_FRAME_RATE = 30      # the frame rate every .bsa of the game gives


def calc_label(string):
    """A section label as the game makes it from its name."""
    result = 0
    for index, char in enumerate(string.lower()):
        result ^= ord(char) << index
    return result


class BsaAnimation:
    """A .bsa read whole: frames[f][b] = (rotation Quaternion, position Vector), relative to the parent."""

    def __init__(self, data):
        minor, major = struct.unpack_from("<2H", data, 0)
        if (major, minor) not in KNOWN_VERSIONS:
            raise ValueError(f"not a .bsa this importer knows (version {major}.{minor}; known 2.0 to 2.2)")
        label, self.frame_count, self.bone_count, self.frame_rate = struct.unpack_from("<4I", data, 4)
        if label != calc_label("AnimationHeader"):
            raise ValueError("no AnimationHeader where a .bsa has it")
        needed = HEADER_SIZE + self.frame_count * (FRAME_LABEL_SIZE + self.bone_count * BONE_SIZE)
        if len(data) < needed:
            raise ValueError(f"the file is shorter than its {self.frame_count} frames of {self.bone_count} bones")
        frame_label = calc_label("AnimationFrame")
        self.frames = []
        offset = HEADER_SIZE
        for frame in range(self.frame_count):
            if struct.unpack_from("<I", data, offset)[0] != frame_label:
                raise ValueError(f"frame {frame} does not start with its AnimationFrame label")
            offset += FRAME_LABEL_SIZE
            bones = []
            for _ in range(self.bone_count):
                qx, qy, qz, qw, px, py, pz = struct.unpack_from("<7f", data, offset)
                bones.append((Quaternion((qw, qx, qy, qz)), Vector((px, py, pz))))
                offset += BONE_SIZE
            self.frames.append(bones)


def write_bsa(path, frames, frame_rate=GAME_FRAME_RATE):
    """Writes a .bsa (version 2.0): frames is a list of frames, each a list of (rotation Quaternion,
    position Vector) for every bone in the skeleton's order, relative to its parent bone (the root's to
    the model), as BsaAnimation reads them."""
    bone_count = len(frames[0]) if frames else 0
    major, minor = WRITTEN_VERSION
    with open(path, "wb") as file:
        file.write(struct.pack("<2H", minor, major))
        file.write(struct.pack("<4I", calc_label("AnimationHeader"), len(frames), bone_count, frame_rate))
        frame_label = calc_label("AnimationFrame")
        for frame in frames:
            if len(frame) != bone_count:
                raise ValueError("every frame needs the same bones")
            file.write(struct.pack("<I", frame_label))
            for rotation, position in frame:
                file.write(struct.pack("<7f", rotation.x, rotation.y, rotation.z, rotation.w,
                                       position[0], position[1], position[2]))


def action_bone_names(action):
    """The names of the bones an action keys (Blender 4.4+ keeps its curves in layers and slots; older
    ones in action.fcurves)."""
    curves = []
    for layer in getattr(action, "layers", []):
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", []):
                curves.extend(bag.fcurves)
    if not curves and hasattr(action, "fcurves"):
        curves = list(action.fcurves)
    names = set()
    for curve in curves:
        match = re.match(r'pose\.bones\["(.+?)"\]', curve.data_path)
        if match:
            names.add(match.group(1))
    return names


def rest_from_property(values):
    """A bone's rest place from its BONE_REST property (16 numbers, row by row)."""
    values = list(values)
    return Matrix((values[0:4], values[4:8], values[8:12], values[12:16]))


def bones_parents_first(armature):
    """The armature's bones, each after its parent."""
    ordered = []

    def walk(bone):
        ordered.append(bone)
        for child in bone.children:
            walk(child)

    for bone in armature.data.bones:
        if bone.parent is None:
            walk(bone)
    return ordered


def key_animation(armature, animation, action_name):
    """Keys every frame of animation on armature (frames 1 to N). Returns (bones keyed, file bones with
    no Blender bone)."""
    bones = bones_parents_first(armature)

    # The bones the file moves (by their place in the skeleton's order), each with its fixed correction
    # from the game's rest place to Blender's.
    moved = []            # (file index, bone, file index of its parent or None), parents first
    correction = {}
    for bone in bones:
        index = bone.get(BONE_INDEX)
        rest = bone.get(BONE_REST)
        if index is None or rest is None or index >= animation.bone_count:
            continue
        correction[bone.name] = rest_from_property(rest).inverted() @ bone.matrix_local
        parent_index = bone.parent.get(BONE_INDEX) if bone.parent is not None else None
        moved.append((index, bone, parent_index))
    unmatched = animation.bone_count - len(moved)

    # Each bone's rest relative to its parent's rest (Blender's), and its inverse.
    rest_relative = {}
    for bone in bones:
        relative = bone.parent.matrix_local.inverted() @ bone.matrix_local if bone.parent else bone.matrix_local.copy()
        rest_relative[bone.name] = (relative, relative.inverted())

    if not armature.animation_data:
        armature.animation_data_create()
    action = bpy.data.actions.new(name=action_name)
    armature.animation_data.action = action
    for bone in bones:
        armature.pose.bones[bone.name].rotation_mode = "QUATERNION"

    previous_rotation = {}
    for frame_number, frame in enumerate(animation.frames, start=1):
        # 1. Where the game puts each bone the file moves.
        game_place = {}
        for index, bone, parent_index in moved:
            rotation, position = frame[index]
            local = Matrix.Translation(position) @ rotation.to_matrix().to_4x4()
            game_place[index] = game_place[parent_index] @ local if parent_index in game_place else local

        # 2 and 3. Each Blender bone's place, and the change from its rest that puts it there.
        blender_place = {}
        for bone in bones:
            relative, relative_inverse = rest_relative[bone.name]
            parent_place = blender_place[bone.parent.name] if bone.parent else Matrix.Identity(4)
            index = bone.get(BONE_INDEX)
            if bone.name not in correction:
                blender_place[bone.name] = parent_place @ relative   # not moved by the file: rest pose
                continue
            place = game_place[index] @ correction[bone.name]
            blender_place[bone.name] = place
            change = relative_inverse @ parent_place.inverted() @ place
            location, rotation, _scale = change.decompose()
            # q and -q are the same turn: stay on the side of the previous frame, so Blender does not
            # turn the long way round between the two.
            last = previous_rotation.get(bone.name)
            if last is not None and last.dot(rotation) < 0:
                rotation.negate()
            previous_rotation[bone.name] = rotation
            pose_bone = armature.pose.bones[bone.name]
            pose_bone.location = location
            pose_bone.rotation_quaternion = rotation
            pose_bone.keyframe_insert(data_path="location", frame=frame_number)
            pose_bone.keyframe_insert(data_path="rotation_quaternion", frame=frame_number)

    action.frame_range = (1, max(1, animation.frame_count))
    return len(moved), unmatched


def has_skeleton_record(armature):
    """True when the DoM model importer made this armature (every .bsa needs its bone order and rest)."""
    return armature is not None and armature.type == "ARMATURE" and \
        any(BONE_INDEX in bone and BONE_REST in bone for bone in armature.data.bones)


def skeleton_bone_count(armature):
    """How many bones the model's skeleton has (the bone count a .bsa for it gives)."""
    indices = [bone.get(BONE_INDEX) for bone in armature.data.bones if bone.get(BONE_INDEX) is not None]
    return max(indices) + 1 if indices else 0


def bsa_bone_count(path):
    """The bone count in a .bsa's header (None when it is not a .bsa this reads)."""
    try:
        with open(path, "rb") as file:
            header = file.read(HEADER_SIZE)
        if len(header) < HEADER_SIZE:
            return None
        return struct.unpack_from("<5I", header)[3]
    except OSError:
        return None


def import_files(armature, paths, wm=None):
    """Keys every .bsa in paths onto armature, each its own action named after its file and kept (fake
    user), in the order given; the first one ends on the armature. Returns (imported, failed): imported
    is a list of (name, frames, bones keyed, file bones skipped), failed of (file name, reason)."""
    imported, failed = [], []
    first = None
    if wm:
        wm.progress_begin(0, max(1, len(paths)))
    for number, path in enumerate(paths):
        file_name = os.path.basename(path)
        name = os.path.splitext(file_name)[0]
        try:
            with open(path, "rb") as file:
                animation = BsaAnimation(file.read())
        except (OSError, ValueError, struct.error) as error:
            failed.append((file_name, str(error)))
            continue
        old = bpy.data.actions.get(name)
        if old is not None and old.get(ACTION_SOURCE):
            bpy.data.actions.remove(old)
        keyed, unmatched = key_animation(armature, animation, name)
        action = armature.animation_data.action
        action.use_fake_user = True
        action[ACTION_SOURCE] = file_name
        first = first or action
        imported.append((action.name, animation.frame_count, keyed, unmatched))
        if wm:
            wm.progress_update(number + 1)
    if wm:
        wm.progress_end()
    if first is not None:
        armature.animation_data.action = first
    return imported, failed


def summary(imported, failed, asked):
    """One line for the status bar (the whole list goes to the console)."""
    text = f"{len(imported)} of {asked} animations imported, each kept as its own action"
    if imported:
        text += f" (on the armature: {imported[0][0]})"
    skipped_bones = [name for name, _frames, _keyed, unmatched in imported if unmatched]
    if skipped_bones:
        text += f"; {len(skipped_bones)} have bones this skeleton lacks (skipped bones)"
    if failed:
        text += f"; {len(failed)} not imported (the console says why): " +", ".join(name for name, _reason in failed[:3]) + \
                (" ..." if len(failed) > 3 else "")
    return text


MATCH_BY_NAME = "__match_by_name__"


def model_stem(armature_name):
    """The name an armature's animations start with. The model importer names an armature after its file
    (zoltar_stay.bma): without the extension and a closing "_stay" -> zoltar (zoltar_walk.bsa,
    zoltar_attack01.bsa ...). The same rule as the model importer's model_base."""
    name = armature_name
    if name.lower().endswith((".bma", ".bms")):
        name = name[:-4]
    return name[:-5] if name.lower().endswith("_stay") else name


def armature_for(path, armatures, fallback=None):
    """The armature a .bsa belongs to: the one whose model name the file name starts with
    (zoltar_attack01.bsa -> the zoltar_stay.bma armature), the longest such name winning (goblin_warrior_x
    over goblin_warrior), among those with as many bones as the file. With no such name, fallback (the
    selected armature) when its bones fit. Returns (armature or None, why not)."""
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    count = bsa_bone_count(path)
    if count is None:
        return None, "not a .bsa this importer reads"
    named = [(model_stem(armature.name).lower(), armature) for armature in armatures]
    matches = [(name, armature) for name, armature in named if stem == name or stem.startswith(name + "_")]
    fitting = [(name, armature) for name, armature in matches if skeleton_bone_count(armature) == count]
    if fitting:
        return max(fitting, key=lambda match: len(match[0]))[1], ""
    if fallback is not None and fallback in armatures and skeleton_bone_count(fallback) == count:
        return fallback, ""
    if matches:
        return None, (", ".join(armature.name for _name, armature in matches) +
                      f" match the name but not its {count} bones")
    return None, ("no armature's name starts it (" + ", ".join(armature.name for armature in armatures[:6]) +
                  (" ..." if len(armatures) > 6 else "") + "); pick one in Armature")


_armature_items = []   # Blender needs the list kept alive while the window shows it


def armature_items(self, context):
    _armature_items.clear()
    _armature_items.append((MATCH_BY_NAME, "(match by name)",
                            "Each file goes to the armature its name starts with: zoltar_attack01.bsa -> the "
                            "zoltar_stay.bma armature (else to the selected armature, when its bones fit)"))
    for obj in bpy.data.objects:
        if has_skeleton_record(obj):
            _armature_items.append((obj.name, obj.name, f"Every file onto {obj.name}"))
    return _armature_items


class ImportBSA(bpy.types.Operator, ImportHelper):
    """Import Dawn of Magic .bsa animations (select as many files as you like); each goes to the armature its
    name belongs to, or to the one picked in Armature"""
    bl_idname = "import_anim.dom_bsa"
    bl_label = "Import DOM BSA Animation"

    filename_ext = ".bsa"
    filter_glob: StringProperty(default="*.bsa", options={"HIDDEN"})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})
    armature: EnumProperty(
        name="Armature",
        description="Which armature the animations go onto (only armatures made by the DoM model importer: a .bsa "
                    "needs the bone order and rest pose it notes)",
        items=armature_items,
    )

    def execute(self, context):
        names = sorted(f.name for f in self.files if f.name)
        paths = [os.path.join(self.directory, name) for name in names] if names else [self.filepath]
        armatures = [obj for obj in bpy.data.objects if has_skeleton_record(obj)]
        if not armatures:
            self.report({"ERROR"}, "No armature made by the DoM model importer in this file: import the model first "
                                   "(it notes each bone's order and rest pose, which a .bsa needs)")
            return {"CANCELLED"}

        groups, failed, other_counts = {}, [], []
        if self.armature != MATCH_BY_NAME:
            chosen = bpy.data.objects.get(self.armature)
            if not has_skeleton_record(chosen):
                self.report({"ERROR"}, f"{self.armature} is not an armature made by the DoM model importer")
                return {"CANCELLED"}
            groups[chosen] = paths
            other_counts = [os.path.basename(path) for path in paths if bsa_bone_count(path) != skeleton_bone_count(chosen)]
        else:
            selected = context.active_object if has_skeleton_record(context.active_object) else None
            for path in paths:
                armature, why = armature_for(path, armatures, selected)
                if armature is None:
                    failed.append((os.path.basename(path), why))
                else:
                    groups.setdefault(armature, []).append(path)

        imported = []
        for armature, group in groups.items():
            done, not_read = import_files(armature, group, context.window_manager)
            print(f"  onto {armature.name}:")
            for name, frames, keyed, unmatched in done:
                print(f"    {name}: {frames} frames on {keyed} bones" + (f", {unmatched} file bones skipped" if unmatched else ""))
            imported.extend(done)
            failed.extend(not_read)
        for name, reason in failed:
            print(f"  {name}: not imported ({reason})")
        problems = failed or any(unmatched for *_rest, unmatched in imported)
        text = summary(imported, failed, len(paths))
        if other_counts:
            problems = True
            text += (f"; {len(other_counts)} made for a skeleton with another bone count than {self.armature} "
                     f"(e.g. {other_counts[0]}): they may look wrong")
        if len(groups) > 1 or self.armature == MATCH_BY_NAME:
            text += "; onto " + ", ".join(armature.name for armature in groups) if groups else ""
        self.report({"WARNING"} if problems else {"INFO"}, text)
        return {"FINISHED"} if imported else {"CANCELLED"}


def menu_func_import(self, context):
    self.layout.operator(ImportBSA.bl_idname, text="DOM Animation (.bsa)")


def register():
    bpy.utils.register_class(ImportBSA)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)


def unregister():
    bpy.utils.unregister_class(ImportBSA)
    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)


if __name__ == "__main__":
    register()
