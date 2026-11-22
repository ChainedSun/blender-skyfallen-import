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
"""
import os
import struct

import bpy
from bpy.props import StringProperty
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix, Quaternion, Vector

bl_info = {
    "name": "Dawn of Magic BSA Importer",
    "author": "Vladilon & Assistant",
    "version": (16, 0, 0),
    "blender": (4, 2, 0),
    "location": "File > Import > DOM Animation (.bsa)",
    "description": "Imports raw Dawn of Magic .bsa animations onto an armature from the DoM model importer",
    "category": "Import-Export",
}

# Set on every bone by the DoM model importer (import_geometry.py).
BONE_INDEX = "dom_index"
BONE_REST = "dom_rest"

HEADER_SIZE = 20          # version (4), AnimationHeader label (4), frames, bones, frame rate (4 each)
FRAME_LABEL_SIZE = 4
BONE_SIZE = 28            # 7 floats
KNOWN_VERSIONS = ((2, 0), (2, 1), (2, 2))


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


class ImportBSA(bpy.types.Operator, ImportHelper):
    """Import a Dawn of Magic .bsa animation onto the selected armature"""
    bl_idname = "import_anim.dom_bsa"
    bl_label = "Import DOM BSA Animation"

    filename_ext = ".bsa"
    filter_glob: StringProperty(default="*.bsa", options={"HIDDEN"})

    def execute(self, context):
        armature = context.active_object
        if not armature or armature.type != "ARMATURE":
            self.report({"ERROR"}, "Select an armature first")
            return {"CANCELLED"}
        if not any(BONE_INDEX in bone and BONE_REST in bone for bone in armature.data.bones):
            self.report({"ERROR"}, "This armature has no skeleton record: import its model again with the DoM model importer "
                                   "(it notes each bone's order and rest pose, which a .bsa needs)")
            return {"CANCELLED"}
        try:
            with open(self.filepath, "rb") as file:
                animation = BsaAnimation(file.read())
        except (OSError, ValueError, struct.error) as error:
            self.report({"ERROR"}, f"Cannot read {os.path.basename(self.filepath)}: {error}")
            return {"CANCELLED"}

        name = os.path.splitext(os.path.basename(self.filepath))[0]
        keyed, unmatched = key_animation(armature, animation, name)
        message = f"{name}: {animation.frame_count} frames on {keyed} bones (the game plays {animation.frame_rate} a second)"
        if unmatched:
            message += f"; {unmatched} of the file's bones have no bone here and were skipped"
        self.report({"WARNING"} if unmatched else {"INFO"}, message)
        return {"FINISHED"}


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
