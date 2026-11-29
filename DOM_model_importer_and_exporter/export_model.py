"""Dawn of Magic skinned model export: the model as a .bma and every animation of its armature as a .bsa.

What is written (the layout 613 of the game's skinned models have, read by skyfallen.py):
  .bma, version 4.5: MeshHeader (skinned), Skeleton2 (every deform bone), MeshMaterials, MeshFragmentsSkinned,
  MeshVerticesSkinned, MeshIndices, MeshBoneBoxes (empty, as in every skinned model of the game).
    - Space: the game's model space, Y up (the importer's armature carries the turn to Blender's axes;
      a model made in Blender gets the same turn taken off).
    - Bones: name (31 letters at most: the game reads 32 bytes; it lowercases them), parent, start and
      end, a bounding sphere between them, flags 1, the inverse of the rest place (transposed). The order:
      an imported skeleton's own (dom_index), else parents before children. A bone's rest place is the
      file's (dom_rest) while the bone still starts where it did, else the Blender bone's.
      The game gives bones named like 3ds Max's Biped ("bip01 spine1" and everything above it) to its
      upper-body animation layer by name.
    - Fragments: triangles of one material using at most 16 bones (more bones: more fragments). Vertices
      belong to one fragment; each has up to 4 bones (the strongest, weights summing to 255).
    - Vertices: position x 512 in shorts (with its scale, 512, unless the model reaches past 64 units),
      normal and two tangents packed (game_vector), UV, bones, weights.
    - Indices: 16 bits over all the model's vertices, so 65,535 vertices at most.
    - Materials: name, texture (export_geometry.material_texture), the imported model's four strings and 120
      bytes when it had them, else "none" and the settings most of the game's models have.
  .vmsp beside it: the imported model's own (attach points for weapons and effects, collision spheres),
  its material blocks brought up to date with the materials; for a model made in Blender, a block per
  material and default attach points (hands, head, forearms where Biped bones are).
  .bsa (dom_anim_import.write_bsa) for every action that keys the armature's bones, each frame of its
  frame range one frame of the file, named <model>_<action>.bsa (an action already named so keeps its name),
  each bone relative to its parent in the game's space.
"""
import os
import re

import bpy
from bpy_extras.io_utils import axis_conversion
from mathutils import Matrix, Vector

from . import export_geometry as geometry_out
from . import import_geometry as geometry_in

VERSION = (4, 5)
MESH_SKINNED = 1
VERTEX_FORMAT = 1 | 2 | 4         # packed positions, bone indices, tangent and bitangent
POSITION_SCALE = 512              # every skinned model of the game stores position x 512
SHORT_MAX = 32767
MAX_FRAGMENT_BONES = 16
MAX_VERTEX_BONES = 4
MAX_VERTICES = 65535
BONE_NAME_LIMIT = 31
BONE_FLAGS = 1
SCENE_ROOT = "scene root"
# The 120 bytes of material settings most of the game's 4.5 models have (zoltar_stay.bma): 3, colours
# 0.588 and 0.9, 1.0, 128.
DEFAULT_MATERIAL_BLOCK = bytes.fromhex(
    "03000000000000000000000000000000" "2b87163f2b87163f2b87163f6666663f" "6666663f6666663f0000000000000000"
    "000000000000803f80000000").ljust(120, b"\x00")
# Attach points a Biped character gets when its model was made in Blender (as zoltar_stay.vmsp lists
# them: the game finds weapons' and effects' places by these numbers).
DEFAULT_ATTACH = ("bip01 l hand", "bip01 r hand", "bip01 head", "bip01 l forearm", "bip01 r forearm",
                  SCENE_ROOT, SCENE_ROOT, SCENE_ROOT, SCENE_ROOT)


class ExportError(Exception):
    """Something that stops the export, said for the person exporting."""


def game_from_world():
    """Blender's world space to the game's model space (Y up): the importer's turn, taken off."""
    return axis_conversion(from_forward="Z", from_up="Y").to_4x4().inverted()


def rigid(matrix):
    """The matrix without scale (the game's bones are turns and places only)."""
    location, rotation, _scale = matrix.decompose()
    return Matrix.Translation(location) @ rotation.to_matrix().to_4x4()


def find_armature(context):
    """The armature to export: the active object, or the armature of the active mesh."""
    obj = context.active_object
    if obj is None:
        return None
    if obj.type == "ARMATURE":
        return obj
    if obj.type == "MESH":
        for modifier in obj.modifiers:
            if modifier.type == "ARMATURE" and modifier.object is not None:
                return modifier.object
        if obj.parent is not None and obj.parent.type == "ARMATURE":
            return obj.parent
    return None


def skinned_meshes(armature):
    """The meshes the armature moves (an Armature modifier on it, or parented to it)."""
    meshes = []
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        uses = any(m.type == "ARMATURE" and m.object == armature for m in obj.modifiers)
        if uses or (obj.parent == armature and obj.parent_type in ("ARMATURE", "OBJECT")):
            meshes.append(obj)
    return meshes


# ---------------------------------------------------------------------------------------------- skeleton
class ExportBone:
    def __init__(self, name, blender_bone, rest, end):
        self.name = name
        self.blender = blender_bone       # None for the scene root this exporter adds
        self.rest = rest                  # game space
        self.end = end                    # game space
        self.parent = -1
        self.correction = Matrix.Identity(4)   # Blender bone's rest place -> the game bone's, armature space


def bone_rest_local(bone):
    """A bone's game rest place in armature space: the file's while the bone still starts where it did
    (an imported, unchanged bone), else the Blender bone's own."""
    stored = bone.get(geometry_in.BONE_REST)
    if stored is not None:
        values = list(stored)
        rest = Matrix((values[0:4], values[4:8], values[8:12], values[12:16]))
        if (rest.translation - bone.head_local).length < 1e-4:
            return rest, True
    return bone.matrix_local.copy(), False


def build_skeleton(armature, warnings):
    """The exported bones in the file's order, each with its parent's place in that order."""
    to_game = game_from_world() @ armature.matrix_world
    deform = [b for b in armature.data.bones if b.use_deform]
    if not deform:
        raise ExportError("The armature has no deform bones")
    exported = set(b.name for b in deform)

    def exported_parent(bone):
        parent = bone.parent
        while parent is not None and parent.name not in exported:
            parent = parent.parent
        return parent

    indices = [b.get(geometry_in.BONE_INDEX) for b in deform]
    order = None
    if all(i is not None for i in indices) and len(set(indices)) == len(indices):
        by_index = sorted(deform, key=lambda b: b.get(geometry_in.BONE_INDEX))
        place = {b.name: n for n, b in enumerate(by_index)}
        if all(exported_parent(b) is None or place[exported_parent(b).name] < place[b.name] for b in by_index):
            order = by_index
    if order is None:
        order = []

        def walk(bone):
            order.append(bone)
            children = [c for c in deform if exported_parent(c) == bone]
            for child in sorted(children, key=lambda c: (c.get(geometry_in.BONE_INDEX, 1 << 30), c.name)):
                walk(child)

        for root in sorted((b for b in deform if exported_parent(b) is None),
                           key=lambda b: (b.get(geometry_in.BONE_INDEX, 1 << 30), b.name)):
            walk(root)

    bones = []
    roots = [b for b in order if exported_parent(b) is None]
    if len(roots) > 1:
        bones.append(ExportBone(SCENE_ROOT, None, Matrix.Identity(4), Vector()))
        warnings.append(f"{len(roots)} bones had no parent: a \"{SCENE_ROOT}\" bone holds them")
    names = set()
    for bone in order:
        rest_local, from_file = bone_rest_local(bone)
        rest = rigid(to_game @ rest_local)
        stored_end = bone.get(geometry_in.BONE_END)
        end = Vector(stored_end) if (from_file and stored_end is not None) else to_game @ bone.tail_local
        name = bone.name.lower()
        if len(name) > BONE_NAME_LIMIT:
            name = name[:BONE_NAME_LIMIT]
            warnings.append(f"bone \"{bone.name}\" is longer than {BONE_NAME_LIMIT} letters: written as \"{name}\"")
        if name in names:
            raise ExportError(f"Two bones are named \"{name}\" (the game ignores case and reads {BONE_NAME_LIMIT} letters)")
        names.add(name)
        exported_bone = ExportBone(name, bone, rest, end)
        exported_bone.correction = bone.matrix_local.inverted() @ rest_local
        bones.append(exported_bone)
    place = {b.blender.name: n for n, b in enumerate(bones) if b.blender is not None}
    for exported_bone in bones:
        if exported_bone.blender is None:
            continue
        parent = exported_parent(exported_bone.blender)
        exported_bone.parent = place[parent.name] if parent is not None else (0 if bones[0].blender is None else -1)
    return bones


def bone_for_group(armature, bones):
    """Vertex group name -> exported bone number (a group of a bone left out goes to its nearest exported
    ancestor)."""
    place = {b.blender.name: n for n, b in enumerate(bones) if b.blender is not None}
    result = {}
    for bone in armature.data.bones:
        walk = bone
        while walk is not None and walk.name not in place:
            walk = walk.parent
        if walk is not None:
            result[bone.name] = place[walk.name]
    return result


# ---------------------------------------------------------------------------------------------- geometry
def evaluated_mesh(obj, depsgraph):
    """The mesh with its modifiers but not the armature's (the rest pose the bones bind to)."""
    switched = []
    for modifier in obj.modifiers:
        if modifier.type == "ARMATURE" and modifier.show_viewport:
            modifier.show_viewport = False
            switched.append(modifier)
    try:
        depsgraph.update()
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        return evaluated, mesh, switched
    except Exception:
        for modifier in switched:
            modifier.show_viewport = True
        raise


def vertex_weights(vertex, group_names, group_bone, fallback):
    """A vertex's bones and weights: the 4 strongest, as bytes summing to 255."""
    total = {}
    for element in vertex.groups:
        if element.weight <= 0 or element.group >= len(group_names):
            continue
        bone = group_bone.get(group_names[element.group])
        if bone is not None:
            total[bone] = total.get(bone, 0.0) + element.weight
    strongest = sorted(total.items(), key=lambda item: -item[1])[:MAX_VERTEX_BONES]
    weight_sum = sum(w for _b, w in strongest)
    if weight_sum <= 0:
        return [(fallback, 255)], False
    as_bytes = [(b, int(round(w / weight_sum * 255))) for b, w in strongest]
    as_bytes = [(b, w) for b, w in as_bytes if w > 0] or [(strongest[0][0], 255)]
    remainder = 255 - sum(w for _b, w in as_bytes)
    as_bytes[0] = (as_bytes[0][0], as_bytes[0][1] + remainder)
    return as_bytes, True


def collect_triangles(meshes, armature, bones, materials, depsgraph, warnings):
    """Every triangle of the meshes, in the game's space: (material number, three corners), a corner being
    (position, normal, uv, [(bone, weight byte)]), plus the triangle's tangent and bitangent."""
    to_game = game_from_world()
    group_bone = bone_for_group(armature, bones)
    triangles = []
    unweighted = 0
    for obj in meshes:
        evaluated, mesh, switched = evaluated_mesh(obj, depsgraph)
        try:
            matrix = to_game @ evaluated.matrix_world
            normal_matrix = matrix.to_3x3().inverted().transposed()
            group_names = [g.name for g in obj.vertex_groups]
            fallback = 0
            if obj.parent == armature and obj.parent_type == "BONE" and obj.parent_bone in group_bone:
                fallback = group_bone[obj.parent_bone]
            weights = []
            for vertex in mesh.vertices:
                w, weighted = vertex_weights(vertex, group_names, group_bone, fallback)
                weights.append(w)
                unweighted += 0 if weighted else 1
            uv_layer = mesh.uv_layers.active
            corner_normals = mesh.corner_normals if hasattr(mesh, "corner_normals") else None
            mesh.calc_loop_triangles()
            for tri in mesh.loop_triangles:
                slot = obj.material_slots[tri.material_index].material if tri.material_index < len(obj.material_slots) else None
                material_number = materials.index(slot) if slot in materials else 0
                corners = []
                for loop_index, vertex_index in zip(tri.loops, tri.vertices):
                    position = matrix @ mesh.vertices[vertex_index].co
                    normal = corner_normals[loop_index].vector if corner_normals is not None else mesh.loops[loop_index].normal
                    normal = (normal_matrix @ normal).normalized()
                    uv = tuple(uv_layer.data[loop_index].uv) if uv_layer else (0.0, 0.0)
                    corners.append((position, normal, uv, weights[vertex_index], (obj.name, vertex_index)))
                (p0, _n0, uv0, _w0, _k0), (p1, _n1, uv1, _w1, _k1), (p2, _n2, uv2, _w2, _k2) = corners
                edge1, edge2 = p1 - p0, p2 - p0
                du1, dv1 = uv1[0] - uv0[0], uv1[1] - uv0[1]
                du2, dv2 = uv2[0] - uv0[0], uv2[1] - uv0[1]
                denominator = du1 * dv2 - du2 * dv1
                if abs(denominator) > 1e-12:
                    tangent = (edge1 * dv2 - edge2 * dv1) / denominator
                    bitangent = (edge2 * du1 - edge1 * du2) / denominator
                else:
                    tangent, bitangent = Vector((1, 0, 0)), Vector((0, 1, 0))
                triangles.append((material_number, corners, tangent, bitangent))
        finally:
            evaluated.to_mesh_clear()
            for modifier in switched:
                modifier.show_viewport = True
    if unweighted:
        warnings.append(f"{unweighted} vertices have no bone weights: they follow "
                        f"{'their parent bone' if any(o.parent_type == 'BONE' for o in meshes) else 'the first bone'}")
    return triangles


class Fragment:
    def __init__(self, material):
        self.material = material
        self.bones = []          # exported bone numbers, at most 16 (the remap)
        self.triangles = []      # each three vertex numbers (global)


def build_fragments(triangles, warnings):
    """Fragments (one material, at most 16 bones each) and the vertices (each in one fragment). Fragments
    are written in the order they were opened, each material's together."""
    fragments, vertices = [], []
    by_material = {}
    for triangle in triangles:
        by_material.setdefault(triangle[0], []).append(triangle)
    for material in sorted(by_material):
        open_fragments = []      # (fragment, its set of bones, its vertex keys)
        for _material, corners, tangent, bitangent in by_material[material]:
            needed = set(b for corner in corners for b, _w in corner[3])
            # The fragment this triangle adds fewest bones to; a new one when none has room.
            best = None
            for entry in open_fragments:
                added = len(needed - entry[1])
                if len(entry[1]) + added <= MAX_FRAGMENT_BONES and (best is None or added < best[0]):
                    best = (added, entry)
                    if added == 0:
                        break
            if best is None:
                entry = (Fragment(material), set(), {})
                open_fragments.append(entry)
                fragments.append(entry[0])
            else:
                entry = best[1]
            fragment, bone_set, keys = entry
            for bone in sorted(needed - bone_set):
                fragment.bones.append(bone)
                bone_set.add(bone)
            numbers = []
            for position, normal, uv, weights, source in corners:
                key = (source, round(uv[0], 5), round(uv[1], 5), round(normal.x, 4), round(normal.y, 4), round(normal.z, 4))
                number = keys.get(key)
                if number is None:
                    number = len(vertices)
                    keys[key] = number
                    vertices.append({"position": position, "normal": normal, "uv": uv, "weights": weights,
                                     "tangent": Vector(), "bitangent": Vector(), "fragment": fragment})
                vertices[number]["tangent"] += tangent
                vertices[number]["bitangent"] += bitangent
                numbers.append(number)
            fragment.triangles.append(numbers)
    if len(vertices) > MAX_VERTICES:
        raise ExportError(f"The model has {len(vertices)} vertices; a .bma 4.5 holds {MAX_VERTICES}")
    return fragments, vertices


def game_vector(vector):
    """A unit vector packed as the game's models store their normals and tangents: x, y, z as bytes and
    255 in the top byte (every vertex of the game's models; the importer reads that byte as "turned")."""
    return geometry_out.pack_vector(vector) | 0xFF000000


def orthonormal(normal, tangent, bitangent):
    """Tangent and bitangent at right angles to the normal (Gram-Schmidt), unit length."""
    t = tangent - normal * normal.dot(tangent)
    if t.length < 1e-8:
        t = normal.orthogonal()
    t.normalize()
    b = bitangent - normal * normal.dot(bitangent) - t * t.dot(bitangent)
    if b.length < 1e-8:
        b = normal.cross(t)
    b.normalize()
    return t, b


# ---------------------------------------------------------------------------------------------- writing
def write_material(file, material):
    write = geometry_out.write_string
    name = geometry_out.without_blender_number(material.name) if material and material.name else ""
    write("" if name == "__noname" else name, file)   # the game's models leave an unnamed material empty
    write(geometry_out.material_texture(material), file)
    strings = list(material.get(geometry_in.MATERIAL_STRINGS, [])) if material else []
    for n in range(4):
        write(strings[n] if n < len(strings) else "none", file)
    block = material.get(geometry_in.MATERIAL_BLOCK) if material else None
    try:
        data = bytes.fromhex(block) if isinstance(block, str) else DEFAULT_MATERIAL_BLOCK
    except ValueError:
        data = DEFAULT_MATERIAL_BLOCK
    file.write(data[:120].ljust(120, b"\x00"))


def write_bma(path, bones, materials, fragments, vertices):
    w = geometry_out.write_struct
    with open(path, "wb") as file:
        w("2H", file, VERSION[1], VERSION[0])
        geometry_out.write_header("MeshHeader", MESH_SKINNED, file)

        geometry_out.write_header("Skeleton2", len(bones), file)
        for bone in bones:
            start = bone.rest.translation
            middle = (start + bone.end) / 2
            geometry_out.write_string(bone.name, file)
            w("i", file, bone.parent)
            geometry_out.write_vector(start, file)
            geometry_out.write_vector(bone.end, file)
            geometry_out.write_vector(middle, file)
            w("f", file, (bone.end - start).length / 2)
            w("i", file, BONE_FLAGS)
            stored = bone.rest.inverted().transposed()
            for row in stored:
                w("4f", file, *row)

        geometry_out.write_header("MeshMaterials", len(materials), file)
        for material in materials:
            write_material(file, material)

        geometry_out.write_header("MeshFragmentsSkinned", len(fragments), file)
        offset = 0
        for fragment in fragments:
            remap = list(fragment.bones) + [255] * (MAX_FRAGMENT_BONES - len(fragment.bones))
            used = max((len(vertices[n]["weights"]) for tri in fragment.triangles for n in tri), default=1)
            w("I", file, VERTEX_FORMAT)
            w("i", file, fragment.material)
            w("i", file, offset * 3)
            w("i", file, len(fragment.triangles) * 3)
            w("i", file, used)
            w("16B", file, *remap)
            offset += len(fragment.triangles)

        geometry_out.write_header("MeshVerticesSkinned", len(vertices), file)
        for vertex in vertices:
            position = vertex["position"]
            reach = max(abs(position.x), abs(position.y), abs(position.z))
            scale = POSITION_SCALE if reach * POSITION_SCALE <= SHORT_MAX else max(1, int(SHORT_MAX / reach))
            w("4h", file, *(int(round(c * scale)) for c in position), scale)
            # As the game's models have them (measured against zoltar_stay.bma): the normal turned (the
            # importer turns it back), then the texture's V direction (the game counts V downwards, so
            # Blender's bitangent turned), then its U direction (the tangent).
            normal = vertex["normal"]
            tangent, bitangent = orthonormal(normal, vertex["tangent"], vertex["bitangent"])
            w("I", file, game_vector(-normal))
            w("I", file, game_vector(-bitangent))
            w("I", file, game_vector(tangent))
            u, v = vertex["uv"]
            w("2h", file, max(-32768, min(32767, int(round(u * 2048)))), max(-32768, min(32767, int(round((1.0 - v) * 2048)))))
            local = {bone: n for n, bone in enumerate(vertex["fragment"].bones)}
            weights = vertex["weights"] + [(vertex["weights"][0][0], 0)] * (MAX_VERTEX_BONES - len(vertex["weights"]))
            w("4B", file, *(local[b] for b, _w in weights))
            w("4B", file, *(wt for _b, wt in weights))

        index_count = sum(len(f.triangles) for f in fragments) * 3
        geometry_out.write_header("MeshIndices", index_count, file)
        for fragment in fragments:
            for tri in fragment.triangles:
                w("3H", file, *tri)

        geometry_out.write_header("MeshBoneBoxes", 0, file)


# ---------------------------------------------------------------------------------------------- .vmsp
BLOCK_RE = re.compile(r"(fxmaterial_\w+)\s*\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}")
DEFAULT_BLOCK = """fxmaterial_diffuse {
\tflags = 3
\talphacut = 128
\tblend = 0
\tlayer = 0
\tname = ""
\talpha = 255
\talphagen = { min=0 max=1 noiseamp=0.2 periodmin=1 periodmax=2 }
\ttexDiffuse = { name="" target=0 }
\tcLuminosity = { x=0 y=0 z=0 w=1 }
\tcDiffuse = { x=1 y=1 z=1 w=1 }
\tfShadowTransp = 0.85
\ttgDiffuse = { type=0 speedu=0 speedv=0 scaleu=1 scalev=1 }
}"""


def vmsp_text(armature, materials, bones, triangles):
    """The .vmsp: one material block per material (the imported model's own block of that name, else its
    first, else a plain diffuse one; name and diffuse texture set to the material's), then the imported
    model's other lines (attach points, collision spheres) or defaults."""
    stored = armature.get(geometry_in.MODEL_VMSP) or ""
    blocks = [m.group(0) for m in BLOCK_RE.finditer(stored)]
    by_name = {}
    for block in blocks:
        found = re.search(r'name\s*=\s*"([^"]*)"', block)
        by_name.setdefault(found.group(1) if found else "", block)
    out = []
    for material in materials:
        name = geometry_out.without_blender_number(material.name) if material and material.name else ""
        block_name = "" if name == "__noname" else name
        block = by_name.get(block_name) or (blocks[0] if blocks else DEFAULT_BLOCK)
        texture = geometry_out.material_texture(material)
        diffuse = geometry_out.dds_name(texture) if texture != "none" else ""
        block = re.sub(r'(\bname\s*=\s*)"[^"]*"', lambda m: m.group(1) + '"' + block_name + '"', block, count=1)
        block = re.sub(r'(texDiffuse\s*=\s*\{\s*name\s*=\s*)"[^"]*"', lambda m: m.group(1) + '"' + diffuse + '"', block, count=1)
        out.append(block)
    text = "\n\n".join(out) + "\n\n"
    rest = BLOCK_RE.sub("", stored).strip()
    if rest:
        text += rest + "\n"
    else:
        names = {b.name for b in bones}
        top = max((c[0].y for t in triangles for c in t[1]), default=1.8)
        text += "patch_static_cs_count 0 1 1\n"
        text += f"patch_static_cs 0.000 {top * 0.25:.3f} 0.000   {max(0.2, top * 0.25):.3f}\n"
        text += f"patch_static_cs 0.000 {top * 0.72:.3f} 0.000   {max(0.2, top * 0.25):.3f}\n\n"
        for number, name in enumerate(DEFAULT_ATTACH):
            place = name if name in names else SCENE_ROOT
            text += f'patch_attach {number} "{place}"   0.000000 0.000000 0.000000   0.000000 0.000000 0.000000   1.000000\n'
        text += "\npatch_instanced 0\n"
    return text


# ---------------------------------------------------------------------------------------------- animations
def animation_actions(armature):
    """The actions that key this armature's bones, by name."""
    anims = anim_module()
    bone_names = set(b.name for b in armature.data.bones)
    found = []
    for action in bpy.data.actions:
        if anims.action_bone_names(action) & bone_names:
            found.append(action)
    return sorted(found, key=lambda a: a.name.lower())


def anim_module():
    """The DoM .bsa add-on (dom_anim_import), which reads and writes .bsa files."""
    import sys
    try:
        import dom_anim_import
        return dom_anim_import
    except ImportError:
        for name, module in list(sys.modules.items()):
            if name.split(".")[-1] == "dom_anim_import" and hasattr(module, "write_bsa"):
                return module
    raise ExportError("The animations need the DoM .bsa importer add-on (dom_anim_import)")


def bsa_name(model_path, action):
    base = geometry_in.model_base(model_path)
    stem = re.sub(r"[^\w\-]+", "_", action.name).strip("_") or "animation"
    if not stem.lower().startswith(base.lower() + "_"):
        stem = base + "_" + stem
    return stem + ".bsa"


def sample_action(context, armature, bones, action):
    """Every frame of the action's range, each bone relative to its parent in the game's space."""
    data = armature.animation_data or armature.animation_data_create()
    data.action = action
    if hasattr(data, "action_slot") and data.action_slot is None and len(getattr(action, "slots", [])):
        data.action_slot = action.slots[0]
    to_game = game_from_world() @ armature.matrix_world
    start, end = action.frame_range
    frames = []
    scene = context.scene
    for frame in range(int(round(start)), int(round(end)) + 1):
        scene.frame_set(frame)
        places = []
        for bone in bones:
            if bone.blender is None:
                places.append(Matrix.Identity(4))
                continue
            pose = armature.pose.bones[bone.blender.name].matrix
            places.append(rigid(to_game @ pose @ bone.correction))
        frame_bones = []
        for n, bone in enumerate(bones):
            local = places[bone.parent].inverted() @ places[n] if bone.parent >= 0 else places[n]
            frame_bones.append((local.to_quaternion(), local.translation.copy()))
        frames.append(frame_bones)
    return frames


def export_animations(context, armature, bones, model_path):
    """Writes every action of the armature beside the model; returns (written names, problems)."""
    anims = anim_module()
    actions = animation_actions(armature)
    data = armature.animation_data
    kept_action = data.action if data else None
    kept_slot = getattr(data, "action_slot", None) if data else None
    kept_frame = context.scene.frame_current
    kept_position = armature.data.pose_position
    armature.data.pose_position = "POSE"
    written, problems = [], []
    try:
        for action in actions:
            try:
                frames = sample_action(context, armature, bones, action)
                name = bsa_name(model_path, action)
                anims.write_bsa(os.path.join(os.path.dirname(model_path), name), frames)
                written.append(name)
            except Exception as error:
                problems.append(f"{action.name}: {error}")
    finally:
        armature.data.pose_position = kept_position
        if armature.animation_data:
            armature.animation_data.action = kept_action
            if kept_slot is not None and hasattr(armature.animation_data, "action_slot"):
                armature.animation_data.action_slot = kept_slot
        context.scene.frame_set(kept_frame)
    return written, problems


# ---------------------------------------------------------------------------------------------- export
def export(context, armature, path, with_animations=True):
    """Writes the .bma, its .vmsp and (with_animations) a .bsa per action. Returns a report: lines of
    what was written and any warnings."""
    warnings = []
    meshes = skinned_meshes(armature)
    if not meshes:
        raise ExportError(f"No mesh is moved by \"{armature.name}\" (an Armature modifier on it, or parented to it)")
    bones = build_skeleton(armature, warnings)
    materials = []
    for obj in meshes:
        for slot in obj.material_slots:
            if slot.material not in materials:
                materials.append(slot.material)
    if not materials:
        materials.append(None)
    depsgraph = context.evaluated_depsgraph_get()
    triangles = collect_triangles(meshes, armature, bones, materials, depsgraph, warnings)
    if not triangles:
        raise ExportError("The meshes have no faces")
    fragments, vertices = build_fragments(triangles, warnings)
    write_bma(path, bones, materials, fragments, vertices)
    with open(os.path.splitext(path)[0] + ".vmsp", "w", encoding="cp1251", errors="replace", newline="\n") as file:
        file.write(vmsp_text(armature, materials, bones, triangles))
    report = [f"{os.path.basename(path)}: {len(bones)} bones, {len(materials)} materials, {len(fragments)} fragments, "
              f"{len(vertices)} vertices, {sum(len(f.triangles) for f in fragments)} triangles (and its .vmsp)"]
    if with_animations:
        written, problems = export_animations(context, armature, bones, path)
        report.append(f"{len(written)} animations written as .bsa beside it")
        warnings.extend(problems)
    return report, warnings
