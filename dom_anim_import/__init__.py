import bpy
import struct
from mathutils import Vector, Quaternion, Matrix
from bpy.props import StringProperty
from bpy_extras.io_utils import ImportHelper

bl_info = {
    "name": "Dawn of Magic BSA Importer",
    "author": "Vladilon & Assistant",
    "version": (15, 0, 0),
    "blender": (5, 0, 0),
    "location": "File > Import",
    "description": "Imports RAW Dawn of Magic .bsa animations",
    "category": "Import-Export",
}

class ImportBSA(bpy.types.Operator, ImportHelper):
    bl_idname = "import_anim.dom_bsa"
    bl_label = "Import DOM BSA Animation"
    
    filename_ext = ".bsa"
    filter_glob: StringProperty(default="*.bsa", options={'HIDDEN'})

    def execute(self, context):
        obj = context.active_object
        if not obj or obj.type != 'ARMATURE':
            self.report({'ERROR'}, "Please select an Armature first!")
            return {'CANCELLED'}

        with open(self.filepath, 'rb') as f:
            data = f.read()
            
        frame_count = struct.unpack_from('<I', data, 0x08)[0]
        bone_count = struct.unpack_from('<I', data, 0x0C)[0]
        
        if not obj.animation_data:
            obj.animation_data_create()
        action = bpy.data.actions.new(name="BSA_Action")
        obj.animation_data.action = action

        ordered_bones = []
        def build_bone_list(bone):
            ordered_bones.append(bone)
            for child in bone.children:
                build_bone_list(child)
                
        root_bones = [b for b in obj.pose.bones if not b.parent]
        for rb in root_bones:
            build_bone_list(rb)

        # 1. Read All Frames into Memory
        frames_data = []
        offset = 20
        for fr in range(frame_count):
            offset += 4 # Skip frame separator
            frame_bones = {}
            for b in range(bone_count):
                if b >= len(ordered_bones):
                    offset += 28 
                    continue
                
                qx, qy, qz, qw, px, py, pz = struct.unpack_from('<fffffff', data, offset)
                offset += 28
                
                # Handedness Inversion (Left -> Right Space)
                anim_quat = Quaternion((qw, qx, -qy, -qz))
                anim_loc = Vector((px, py, pz))
                
                frame_bones[b] = {'rot': anim_quat, 'loc': anim_loc}
            frames_data.append(frame_bones)

        # 2. Calculate the "Rotation Adapter" for Blender's Bone Roll (Using Frame 0)
        engine_abs_rest_rot = {}
        rot_adapter = {}
        
        for b, pb in enumerate(ordered_bones):
            local_rot = frames_data[0][b]['rot']
            
            # Engine's Absolute Rest Rotation
            if pb.parent:
                parent_idx = ordered_bones.index(pb.parent)
                engine_abs_rest_rot[b] = engine_abs_rest_rot[parent_idx] @ local_rot
            else:
                engine_abs_rest_rot[b] = local_rot
                
            # Blender's Absolute Rest Rotation
            blender_abs_rest = pb.bone.matrix_local.to_quaternion()
            
            # The Adapter: Engine Space -> Blender Space
            rot_adapter[b] = engine_abs_rest_rot[b].inverted() @ blender_abs_rest

        # 3. Apply the Animation
        for fr in range(frame_count):
            engine_abs_anim_rot = {}
            blender_abs_anim_rot = {}
            
            for b, pb in enumerate(ordered_bones):
                pb.rotation_mode = 'QUATERNION'
                local_rot = frames_data[fr][b]['rot']
                
                # 3A. Engine's Absolute Rotation for this frame
                if pb.parent:
                    parent_idx = ordered_bones.index(pb.parent)
                    engine_abs_anim_rot[b] = engine_abs_anim_rot[parent_idx] @ local_rot
                else:
                    engine_abs_anim_rot[b] = local_rot

                # 3B. Target Absolute Rotation in Blender Space
                target_abs_rot = engine_abs_anim_rot[b] @ rot_adapter[b]
                blender_abs_anim_rot[b] = target_abs_rot
                
                # 3C. THE PIVOT LOCK: Isolate pure Delta Rotation
                if pb.parent:
                    parent_idx = ordered_bones.index(pb.parent)
                    parent_abs_rot = blender_abs_anim_rot[parent_idx]
                    
                    # Local rest rotation relative to parent
                    rest_local_rot = (pb.parent.bone.matrix_local.inverted() @ pb.bone.matrix_local).to_quaternion()
                    
                    # The absolute rotation this bone WOULD have if no animation was applied
                    base_abs_rot = parent_abs_rot @ rest_local_rot
                else:
                    base_abs_rot = pb.bone.matrix_local.to_quaternion()
                    # Apply Translation ONLY to the Root Bone
                    pb.location = frames_data[fr][b]['loc']
                    pb.keyframe_insert(data_path="location", frame=fr+1)

                # Extract the exact local offset required to hit the Target Rotation
                pb.rotation_quaternion = base_abs_rot.inverted() @ target_abs_rot
                pb.keyframe_insert(data_path="rotation_quaternion", frame=fr+1)

        self.report({'INFO'}, f"Successfully imported {frame_count} frames.")
        return {'FINISHED'}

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