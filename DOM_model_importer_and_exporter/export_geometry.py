import os
import re
import struct

import bpy
import mathutils
from bpy_extras.io_utils import axis_conversion

from . import import_geometry as geometry_in


def write_struct(fmt, file, *values):
    """Write binary struct data"""
    data = struct.pack(fmt, *values)
    file.write(data)


def calc_label(string):
    """Calculate header label (same as import)"""
    result = 0
    for index, char in enumerate(string.lower()):
        byte = ord(char) << index
        result = result ^ byte
    return result


def write_header(header, count, file):
    """Write section header"""
    header_label = calc_label(header)
    write_struct("II", file, header_label, count)


# Kept on a material by the importer (import_geometry.MATERIAL_TEXTURE): the texture name the model gave.
MATERIAL_TEXTURE = "dom_texture"


def dds_name(name):
    """A texture file name as the game looks it up: .dds (the game reads a .tga or .psd name as .dds too)."""
    base, ext = os.path.splitext(name)
    return name if ext.lower() == ".dds" else base + ".dds"


def without_blender_number(name):
    """A name without the .001 Blender adds when a name is taken ("roof.003" -> "roof")."""
    base, ext = os.path.splitext(name)
    return base if len(ext) == 4 and ext[1:].isdigit() else name


def image_file_name(image):
    """An image's file name: from its file path, else its Blender name without the .001 Blender adds to
    a second image of the same name."""
    path = bpy.path.basename(image.filepath_raw or image.filepath or "")
    if path:
        return path
    return without_blender_number(image.name)


def same_texture(a, b):
    """Two texture names for one texture: the same name without extension or the game's "_hi" (the
    high-detail copy), any case (zoltar_stay.tga, zoltar_stay.dds, zoltar_stay_hi.dds)."""
    def base(name):
        stem = os.path.splitext(os.path.basename(name))[0].lower()
        return stem[:-3] if stem.endswith("_hi") else stem
    return base(a) == base(b)


def material_image(mat):
    """The image feeding a material's base colour, else its first image, or None."""
    if mat is None or not mat.use_nodes or not mat.node_tree:
        return None
    images = [n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image]
    for node in images:
        for output in node.outputs:
            for link in output.links:
                socket = link.to_socket.name.lower()
                if "base" in socket or "color" in socket:
                    return node.image
    return images[0].image if images else None


def material_colour(mat):
    """The colour (linear) of a material without a picture: its Principled BSDF's base colour, else the
    viewport colour; light grey without a material."""
    if mat is None:
        return (0.6, 0.6, 0.6)
    if mat.use_nodes and mat.node_tree:
        for node in mat.node_tree.nodes:
            if node.type == "BSDF_PRINCIPLED":
                return tuple(node.inputs["Base Color"].default_value[:3])
    return tuple(mat.diffuse_color[:3])


def material_texture(mat):
    """The texture name a material exports with: its image's (material_image), else the name the imported
    model gave, else "none" (the game's own value for no texture). When the image is the texture the
    imported model named, the model's own name is kept (zoltar_stay.tga)."""
    if mat is None:
        return "none"
    kept = mat.get(MATERIAL_TEXTURE)
    kept = kept if isinstance(kept, str) and kept else None
    image = material_image(mat)
    if image is not None:
        name = dds_name(image_file_name(image))
        return kept if kept and kept.lower() != "none" and same_texture(kept, name) else name
    return kept or "none"


def write_string(string, file):
    """Write string with length prefix and null terminator"""
    encoded = string.encode("cp1251")
    write_struct("I", file, len(encoded))
    file.write(encoded)
    write_struct("B", file, 0x00)


def write_vector(vec, file):
    """Write 3D vector"""
    write_struct("fff", file, vec[0], vec[1], vec[2])


def pack_vector(vector):
    """Pack a generic vector to 4 bytes (no mirror flag): each axis -1..1 as 0..255, rounded."""
    x, y, z = vector

    def byte(value):
        return max(0, min(255, int(round((value + 1) * 127.5))))

    px, py, pz = byte(x), byte(y), byte(z)

    packed = (0x00 << 24) | (px << 16) | (py << 8) | pz
    return packed


# ------------------------------------------------- materials, shared by both exporters
# The 120 bytes of material settings most of the game's 4.5 models have (zoltar_stay.bma): 3, colours
# 0.588 and 0.9, 1.0, 128.
DEFAULT_MATERIAL_BLOCK = bytes.fromhex(
    "03000000000000000000000000000000" "2b87163f2b87163f2b87163f6666663f" "6666663f6666663f0000000000000000"
    "000000000000803f80000000").ljust(120, b"\x00")


def export_name(material):
    """The name a material is written with: the model's own, without the .001 Blender adds (several of the
    game's materials share one, "roof"); the game's models leave an unnamed material empty."""
    name = without_blender_number(material.name) if material and material.name else ""
    return "" if name == "__noname" else name


def write_material(file, material, name=None, texture=None):
    """A material in the .bms / .bma: name, texture, and the imported model's four other strings and 120
    bytes of settings when it had them, else "none" and the settings most of the game's models have."""
    write_string(export_name(material) if name is None else name, file)
    write_string(material_texture(material) if texture is None else texture, file)
    strings = list(material.get(geometry_in.MATERIAL_STRINGS, [])) if material else []
    for n in range(4):
        write_string(strings[n] if n < len(strings) else "none", file)
    block = material.get(geometry_in.MATERIAL_BLOCK) if material else None
    try:
        data = bytes.fromhex(block) if isinstance(block, str) else DEFAULT_MATERIAL_BLOCK
    except ValueError:
        data = DEFAULT_MATERIAL_BLOCK
    file.write(data[:120].ljust(120, b"\x00"))


# A material made in Blender: its picture, lit by sun and lamps.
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
DIFFUSE_NAME = r'(texDiffuse\s*=\s*\{\s*name\s*=\s*)"([^"]*)"'


def block_with_name(block, name):
    """A .vmsp material block under another material name."""
    return re.sub(r'(\bname\s*=\s*)"[^"]*"', lambda m: m.group(1) + '"' + name + '"', block, count=1)


def block_with_diffuse(block, texture):
    """A .vmsp material block with another main picture."""
    return re.sub(DIFFUSE_NAME, lambda m: m.group(1) + '"' + texture + '"', block, count=1)


def block_has_diffuse(block, texture):
    found = re.search(DIFFUSE_NAME, block)
    return found is not None and found.group(2).lower() == texture.lower()


# ------------------------------------------------- space, normals and tangents, shared by both exporters
def game_from_world():
    """Blender's world space to the game's model space (Y up): the importer's turn, taken off."""
    return axis_conversion(from_forward="Z", from_up="Y").to_4x4().inverted()


def game_as_seen():
    """Blender's world space to the game's, left and right kept as they look (tried in the game with a sign).
    The game shows its space mirrored against Blender's, so game_from_world, which only turns, swaps them.
    Mirroring also turns every face's corner order, which is right: in the game's models and collision the
    corners run the other way round than in Blender (10 of 10 models, every floor of the .cms files).
    What the importer brings in is swapped and inside out and goes back out the same way, so it stays right with
    game_from_world; something made in Blender needs this one."""
    return mathutils.Matrix.Scale(-1, 4, (1, 0, 0)) @ game_from_world()


def game_vector(vector):
    """A unit vector packed as the game's models store their normals and tangents: x, y, z as bytes and
    255 in the top byte (every vertex of the game's models; the importer reads that byte as "turned")."""
    return pack_vector(vector) | 0xFF000000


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


def triangle_tangents(p0, p1, p2, uv0, uv1, uv2):
    """A triangle's tangent (the direction the texture's U grows) and bitangent (V, as Blender counts it,
    upwards), not normalised: a vertex adds up those of its triangles."""
    edge1, edge2 = p1 - p0, p2 - p0
    du1, dv1 = uv1[0] - uv0[0], uv1[1] - uv0[1]
    du2, dv2 = uv2[0] - uv0[0], uv2[1] - uv0[1]
    denominator = du1 * dv2 - du2 * dv1
    if abs(denominator) > 1e-12:
        return (edge1 * dv2 - edge2 * dv1) / denominator, (edge2 * du1 - edge1 * du2) / denominator
    return mathutils.Vector((1, 0, 0)), mathutils.Vector((0, 1, 0))


def write_normal_and_tangents(file, normal, tangent, bitangent):
    """A vertex's normal and two tangents as every model of the game has them (measured on zoltar_stay.bma
    and 23 static models, 4.2 to 4.7): the normal turned (the importer turns it back), then the texture's
    V direction (the game counts V downwards, so Blender's bitangent turned), then its U direction (the
    tangent); 255 in the top byte of all three. `tangent` and `bitangent` are the sums of the vertex's
    triangles (triangle_tangents)."""
    tangent, bitangent = orthonormal(normal, tangent, bitangent)
    write_struct("I", file, game_vector(-normal))
    write_struct("I", file, game_vector(-bitangent))
    write_struct("I", file, game_vector(tangent))


# --------------------------------------------------------------------------------- static positions
# A static model's packed position (the game's reader, and skyfallen.SFVertex): value = (short - 0.5) x 2 /
# scale - 1, so short = (value + 1) x scale / 2 + 0.5, any short. The scale is 512 unless the mesh header
# has bit 29 and a float after it (the game's bigger 4.7 models: 1971.8, 3462.0). The fourth short is 0
# in every static model of the game.
STATIC_SCALE = 512
SCALED_FLAG = 1 << 29
SHORT_MIN, SHORT_MAX = -32768, 32767


def static_scale(positions):
    """The scale the positions are stored with, and whether the header must carry it: 512 (most of the
    game's static models) when every position fits in a short with it, else the largest scale that fits
    (a model reaching past about 127 units, or below -129)."""
    low = min((min(p) for p in positions), default=0.0)
    high = max((max(p) for p in positions), default=0.0)

    def fits(scale):
        return (low + 1) * scale / 2 + 0.5 >= SHORT_MIN and (high + 1) * scale / 2 + 0.5 <= SHORT_MAX

    if fits(STATIC_SCALE):
        return STATIC_SCALE, False
    limits = []
    if high + 1 > 0:
        limits.append(2 * (SHORT_MAX - 0.5) / (high + 1))
    if low + 1 < 0:
        limits.append(2 * (SHORT_MIN - 0.5) / (low + 1))
    return min(limits) * 0.9999, True


def static_short(value, scale):
    """One axis of a static position as the stored short (static_scale chose a scale it fits)."""
    return max(SHORT_MIN, min(SHORT_MAX, int(round((value + 1) * scale / 2 + 0.5))))


MAX_STATIC_VERTICES = 65535      # the indices are 16 bits over all the model's vertices (4.4 has no vertex offset)


def static_triangles(mesh_objects, as_seen=False):
    """The meshes' triangles in the game's space: (object, Blender material or None, three corners), a corner
    being (position, normal, uv, what it belongs to). The normals are Blender's corner normals, so sharp
    edges and flat faces stay sharp (for as_seen turned, as write_normal_and_tangents wants them). Modifiers are applied. Triangles keep Blender's corner order (as
    the game's models and the skinned exporter have them), turned round for a mirrored object (a negative
    scale), whose faces would otherwise be seen from behind. as_seen: for what is made in Blender
    (game_as_seen), else for what came from the game through the importer."""
    to_game = game_as_seen() if as_seen else game_from_world()
    triangles = []
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in mesh_objects:
        evaluated = obj.evaluated_get(depsgraph)
        matrix = to_game @ evaluated.matrix_world
        normal_matrix = matrix.to_3x3().inverted().transposed()
        mirrored = evaluated.matrix_world.determinant() < 0
        mesh = evaluated.to_mesh()
        mesh.calc_loop_triangles()
        corner_normals = mesh.corner_normals
        uv_layer = mesh.uv_layers.active
        for tri in mesh.loop_triangles:
            slot = obj.material_slots[tri.material_index].material if tri.material_index < len(obj.material_slots) else None
            corners = []
            pairs = list(zip(tri.loops, tri.vertices))
            for loop_index, vertex_index in (reversed(pairs) if mirrored else pairs):
                position = matrix @ mesh.vertices[vertex_index].co
                normal = (normal_matrix @ corner_normals[loop_index].vector).normalized()
                uv = tuple(uv_layer.data[loop_index].uv) if uv_layer else (0.0, 0.0)
                corners.append((position, -normal if as_seen else normal, uv, (obj.name, vertex_index)))
            triangles.append((obj, slot, corners))
        print(f"  Object '{obj.name}': {len(mesh.loop_triangles)} triangles")
        evaluated.to_mesh_clear()
    return triangles


def build_static(triangles):
    """Triangles as (material number, three corners as static_triangles gives them) to what the file holds:
    fragments (one per material, in material order), vertices and faces. A vertex is one corner position with
    one UV and one normal."""
    by_material = {}
    vertices = []
    keys = {}
    for material, corners in triangles:
        tangent, bitangent = triangle_tangents(corners[0][0], corners[1][0], corners[2][0],
                                               corners[0][2], corners[1][2], corners[2][2])
        numbers = []
        for position, normal, uv, source in corners:
            # One vertex per material too: a fragment's triangles use its own vertices.
            key = (material, source, round(uv[0], 5), round(uv[1], 5),
                   round(normal.x, 4), round(normal.y, 4), round(normal.z, 4))
            number = keys.get(key)
            if number is None:
                number = len(vertices)
                keys[key] = number
                vertices.append({"pos": position, "normal": normal, "uv": uv,
                                 "tangent": mathutils.Vector(), "bitangent": mathutils.Vector()})
            vertices[number]["tangent"] += tangent
            vertices[number]["bitangent"] += bitangent
            numbers.append(number)
        by_material.setdefault(material, []).append(numbers)
    fragments = []
    faces = []
    for material in sorted(by_material):
        fragments.append({"mat_id": material, "face_offset": len(faces), "face_count": len(by_material[material])})
        faces.extend(by_material[material])
    return fragments, vertices, faces


def write(file, operation, context):
    """Export the selected mesh objects as a BMS file (the old menu entry)"""
    return write_meshes(file, operation.filepath, [obj for obj in context.selected_objects if obj.type == "MESH"])


def export_static(filepath, mesh_objects):
    """Writes the meshes as one .bms at filepath (with its .vmsp and textures). True when written."""
    with open(filepath, "wb") as file:
        return write_meshes(file, filepath, mesh_objects)


def write_meshes(file, filepath, mesh_objects, textures=True):
    """Export these mesh objects as one BMS file, its .vmsp beside it and (textures) their pictures as PNG"""
    print("\n" + "=" * 70)
    print("SKYFALLEN EXPORT STARTED")
    print("=" * 70)
    print(f"Exporting to: {filepath}")

    if not mesh_objects:
        print("ERROR: No mesh objects to export!")
        return False

    print(f"Found {len(mesh_objects)} mesh object(s) to export")

    # Collect materials
    materials = []
    material_map = {}  # Blender material -> index

    for obj in mesh_objects:
        for mat_slot in obj.material_slots:
            if mat_slot.material and mat_slot.material not in material_map:
                material_map[mat_slot.material] = len(materials)
                materials.append(mat_slot.material)

    if not materials:
        # Add dummy material
        materials.append(None)

    triangles = [(material_map.get(slot, 0), corners) for _obj, slot, corners in static_triangles(mesh_objects)]
    if not write_bms(file, triangles, materials, [export_name(m) for m in materials]):
        return False
    rest = next((obj[geometry_in.MODEL_VMSP_REST] for obj in mesh_objects if obj.get(geometry_in.MODEL_VMSP_REST)), "")
    with open(os.path.splitext(filepath)[0] + ".vmsp", "w", encoding="cp1251", errors="replace") as vmsp_file:
        vmsp_file.write(static_vmsp_text(materials, [export_name(m) for m in materials], rest=rest))

    if textures:
        export_textures(filepath, materials)
    return True


def write_bms(file, triangles, materials, names, texture_names=None):
    """Writes a static .bms 4.4 into the open file: triangles as build_static takes them, the materials (None =
    a nameless one without a picture), each with the name it gets in the file and, where it is not its own, the
    picture's name. False when the model is too big."""
    fragments, all_vertices, all_faces = build_static(triangles)
    if len(all_vertices) > MAX_STATIC_VERTICES:
        print(f"ERROR: the model has {len(all_vertices)} vertices; a .bms 4.4 holds {MAX_STATIC_VERTICES}")
        return False
    scale, scaled = static_scale([v["pos"] for v in all_vertices])

    # Write version header (4.4)
    write_struct("2H", file, 4, 4)  # minor=4, major=4

    # Mesh format header: static, not tiled, not stripped; bit 29 + the scale when 512 is too small
    header_label = calc_label("MeshHeader")
    write_struct("II", file, header_label, SCALED_FLAG if scaled else 0)
    if scaled:
        write_struct("f", file, scale)
        print(f"  The model reaches past what scale 512 holds: positions stored with scale {scale:.1f}")

    print(f"Exporting {len(materials)} material(s)")

    # Write materials
    write_header("MeshMaterials", len(materials), file)

    for number, mat in enumerate(materials):
        texture = texture_names[number] if texture_names else material_texture(mat)
        if texture == "none":
            print(f"  NOTE: material '{mat.name if mat else ''}' has no texture (no image, and none from an import): written as \"none\"")
        write_material(file, mat, names[number], texture)

    # Write fragments
    write_header("MeshFragmentsStatic", len(fragments), file)

    for frag in fragments:
        # Vertex format flags
        vertex_fmt = (1 << 0) | (1 << 2)  # Packed positions + bump vectors
        write_struct("I", file, vertex_fmt)

        # Material ID, face offset*3, face length*3
        write_struct("i", file, frag["mat_id"])
        write_struct("i", file, frag["face_offset"] * 3)
        write_struct("i", file, frag["face_count"] * 3)

        # No vertex offset for version 4.4
        # No bone data for static mesh

    # Write vertices
    write_header("MeshVerticesStatic", len(all_vertices), file)

    for vert in all_vertices:
        # Position: three packed shorts, then 0 (as the game's static models have it)
        write_struct("hhhh", file, *(static_short(c, scale) for c in vert["pos"]), 0)

        # Normal and the two tangents, the game's way
        write_normal_and_tangents(file, vert["normal"], vert["tangent"], vert["bitangent"])

        # Write UV (as shorts * 2048)
        # Fix overflow: UVs must fit in signed short (-32768 to 32767)
        # 32767 / 2048 is approx 15.99. UVs outside -16 to 16 will crash.
        # We need to wrap them: val = (val + 32768) % 65536 - 32768
        u_int = int(vert["uv"][0] * 2048.0)
        v_int = int((1.0 - vert["uv"][1]) * 2048.0)  # Flip V

        # Wrapping logic to keep in int16 range
        def wrap_to_short(val):
            return (val + 32768) % 65536 - 32768

        u = wrap_to_short(u_int)
        v = wrap_to_short(v_int)

        write_struct("h", file, u)
        write_struct("h", file, v)

    # Write faces
    total_indices = len(all_faces) * 3
    write_header("MeshIndices", total_indices, file)

    for face in all_faces:
        # 16 bits each, in Blender's corner order (the game's own winding)
        write_struct("3H", file, *face)

    print("\n" + "=" * 70)
    print("BMS EXPORT COMPLETE")
    print("=" * 70)
    print(f"Exported {len(all_vertices)} vertices, {len(all_faces)} faces")
    print("=" * 70 + "\n")

    return True


# Attach points 0 to 8 at the model's origin: every static model of the game has these lines.
DEFAULT_STATIC_REST = "".join(
    f'patch_attach {n} "scene root"   0.000000 0.000000 0.000000   0.000000 0.000000 0.000000   1.000000\n'
    for n in range(9)) + "\npatch_instanced 0"


def emission(material):
    """A material's glow as three numbers 0 to 1 (Principled BSDF: Emission colour times strength)."""
    if material and material.use_nodes and material.node_tree:
        for node in material.node_tree.nodes:
            if node.type == "BSDF_PRINCIPLED":
                colour, strength = node.inputs.get("Emission Color"), node.inputs.get("Emission Strength")
                if colour is not None and strength is not None:
                    return [max(0.0, min(1.0, c * strength.default_value)) for c in colour.default_value[:3]]
    return [0.0, 0.0, 0.0]


def static_block(material, name, texture=None):
    """A static material's block of the .vmsp: the one it was imported with, word for word (its picture
    changed when the material's was), else the default: the picture, lit, glowing as the material's
    Emission says."""
    texture = texture or material_texture(material)
    diffuse = dds_name(texture) if texture != "none" else ""
    stored = material.get(geometry_in.MATERIAL_VMSP) if material else None
    if isinstance(stored, str) and geometry_in.VMSP_BLOCK.search(stored):
        block = stored
        if name.lower() != material.get(geometry_in.MATERIAL_NAME, "").lower().replace("__noname", ""):
            block = block_with_name(block, name)
        if diffuse and not block_has_diffuse(block, diffuse) and not same_texture(diffuse, dds_name(material.get(MATERIAL_TEXTURE) or "none")):
            block = block_with_diffuse(block, diffuse)
        return block
    block = block_with_diffuse(block_with_name(DEFAULT_BLOCK, name), diffuse)
    glow = emission(material)
    if any(glow):
        block = re.sub(r"cLuminosity = \{[^}]*\}", "cLuminosity = {{ x={:.3f} y={:.3f} z={:.3f} w=1 }}".format(*glow), block)
    return block


def static_vmsp_text(materials, names, texture_names=None, rest=""):
    """A static model's .vmsp: a block per material, then the imported model's other lines (attach points,
    boxes, instancing) or the game's usual ones."""
    blocks = [static_block(m, names[n], texture_names[n] if texture_names else None) for n, m in enumerate(materials)]
    return "\n\n".join(blocks) + "\n\n" + (rest or DEFAULT_STATIC_REST) + "\n"


def export_textures(bms_path, materials):
    """Export textures as PNG (user must convert to DDS)"""
    print("=" * 70)
    print("EXPORTING TEXTURES (PNG)")
    print("=" * 70)

    export_dir = os.path.dirname(bms_path)
    textures_exported = 0

    for mat in materials:
        if not mat or not mat.use_nodes:
            continue

        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.image:
                image = node.image

                # Determine output filename (preserve base name, force .png)
                # If image.name ends with .dds or other extension, strip it
                base_name = image.name
                if "." in base_name:
                    base_name = base_name.rsplit(".", 1)[0]

                output_name = base_name + ".png"
                output_path = os.path.join(export_dir, output_name)

                try:
                    # Save image as PNG
                    # We use save_render to respect color management if needed,
                    # but save() is safer for raw data. Let's start with save_render
                    # for that "WYSIWYG" feel, or just simple save.
                    # Simple save is better for textures.

                    # Temporarily change filepath to save location to use image.save()
                    # OR use image.save_render(filepath=...)

                    # Safer approach:
                    image.save_render(filepath=output_path)

                    print(f"  ✓ Saved PNG: {output_name}")
                    textures_exported += 1

                except Exception as e:
                    print(f"  ✗ Failed to save {output_name}: {e}")

    print(f"\n✓ Textures: {textures_exported} exported")
    print("=" * 70 + "\n")
    return True
