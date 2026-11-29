import struct
import bpy
import os
import mathutils
from bpy_extras.io_utils import axis_conversion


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


def material_texture(mat):
    """The texture name a material exports with: the image feeding its base colour (else its first image),
    else the name the imported model gave, else "none" (the game's own value for no texture). When the
    image is the texture the imported model named, the model's own name is kept (zoltar_stay.tga)."""
    if mat is None:
        return "none"
    kept = mat.get(MATERIAL_TEXTURE)
    kept = kept if isinstance(kept, str) and kept else None
    image = None
    if mat.use_nodes and mat.node_tree:
        images = [n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image]
        for node in images:
            for output in node.outputs:
                for link in output.links:
                    socket = link.to_socket.name.lower()
                    if image is None and ("base" in socket or "color" in socket):
                        image = node.image
        if image is None and images:
            image = images[0].image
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


# ------------------------------------------------- shared by both exporters (this one and export_model)
def game_from_world():
    """Blender's world space to the game's model space (Y up): the importer's turn, taken off."""
    return axis_conversion(from_forward="Z", from_up="Y").to_4x4().inverted()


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


def collect_static(mesh_objects, material_map):
    """The selected meshes in the game's space, as fragments (one per material, in material order) and
    vertices. A vertex is one corner position with one UV and one normal: Blender's corner normals, so
    sharp edges and flat faces stay sharp. Triangles keep Blender's corner order (as the game's models and
    the skinned exporter have them)."""
    to_game = game_from_world()
    by_material = {}
    vertices = []
    keys = {}
    for obj in mesh_objects:
        matrix = to_game @ obj.matrix_world
        normal_matrix = matrix.to_3x3().inverted().transposed()
        mesh = obj.data
        mesh.calc_loop_triangles()
        corner_normals = mesh.corner_normals
        uv_layer = mesh.uv_layers.active
        for tri in mesh.loop_triangles:
            slot = obj.material_slots[tri.material_index].material if tri.material_index < len(obj.material_slots) else None
            material = material_map.get(slot, 0)
            corners = []
            for loop_index, vertex_index in zip(tri.loops, tri.vertices):
                position = matrix @ mesh.vertices[vertex_index].co
                normal = (normal_matrix @ corner_normals[loop_index].vector).normalized()
                uv = tuple(uv_layer.data[loop_index].uv) if uv_layer else (0.0, 0.0)
                corners.append((position, normal, uv, (obj.name, vertex_index)))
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
        print(f"  Object '{obj.name}': {len(mesh.loop_triangles)} triangles")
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


def write_meshes(file, filepath, mesh_objects):
    """Export these mesh objects as one BMS file, its .vmsp beside it and their textures"""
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

    fragments, all_vertices, all_faces = collect_static(mesh_objects, material_map)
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

    for mat in materials:
        # The model's own name: several of the game's materials share one ("roof", which the game fades
        # inside houses), and Blender numbers the repeats.
        mat_name = without_blender_number(mat.name) if mat and mat.name else "__noname"
        tex_name = material_texture(mat)
        if tex_name == "none":
            print(f"  NOTE: material '{mat_name}' has no texture (no image, and none from an import): written as \"none\"")

        write_string(mat_name, file)
        write_string(tex_name, file)

        # 4 unknown strings (always "none" in original files)
        for _ in range(4):
            write_string("none", file)

        # 120 bytes of material settings (use zeros as default)
        file.write(b"\x00" * 120)

        print(f"  Material: {mat_name}, texture: {tex_name} (BMS header)")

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

    # Export VMSP file
    # Handle filepath without extension correctly
    if "." in filepath:
        base_path = filepath.rsplit(".", 1)[0]
    else:
        base_path = filepath

    vmsp_path = base_path + ".vmsp"
    print(f"Target VMSP path: {vmsp_path}")
    export_vmsp(vmsp_path, materials)

    # Export/copy DDS textures
    export_textures(filepath, materials)

    return True


def export_vmsp(vmsp_path, materials):
    """Export VMSP material file"""
    print("=" * 70)
    print(f"EXPORTING VMSP: {vmsp_path}")
    print("=" * 70)

    try:
        with open(vmsp_path, "w", encoding="utf-8") as f:
            for i, mat in enumerate(materials):
                if not mat:
                    continue

                # Determine material type based on what textures are present
                has_specular = False
                has_normal = False
                diffuse_tex = material_texture(mat)
                if diffuse_tex != "none":
                    diffuse_tex = dds_name(diffuse_tex)
                specular_tex = "none"
                bump_tex = "none"

                if mat.use_nodes:
                    for node in mat.node_tree.nodes:
                        if node.type == "TEX_IMAGE" and node.image:
                            img_name = dds_name(image_file_name(node.image))

                            # Try to determine texture type from node connections
                            for output in node.outputs:
                                for link in output.links:
                                    socket_name = link.to_socket.name.lower()
                                    if "base" in socket_name or "color" in socket_name:
                                        pass  # the diffuse: material_texture above
                                    elif (
                                        "rough" in socket_name
                                        or "specular" in socket_name
                                    ):
                                        specular_tex = img_name
                                        has_specular = True
                                    elif "normal" in socket_name:
                                        bump_tex = img_name
                                        has_normal = True


                # Determine auxiliary textures
                # Search for _glossness and _ebm variants if not found in nodes
                env_tex = "perlin_cube01.dds"  # Hardcoded default from reference

                # Derive base texture name from diffuse, fallback to material name
                base_tex_name = diffuse_tex if diffuse_tex != "none" else mat.name
                if base_tex_name.lower().endswith(".dds"):
                    base_tex_name = base_tex_name[:-4]

                specular_tex = f"{base_tex_name}_glossness.dds"
                envmask_tex = (
                    f"{base_tex_name}_ebm.dds"  # Guessing standard naming convention
                )

                # Choose material type based on explicit node connections only
                if has_specular or has_normal:
                    mat_type = "fxmaterial_specularenvmask"
                else:
                    mat_type = "fxmaterial_diffuse"

                # Write material block
                f.write(f"{mat_type} {{\n")
                f.write(f"\tflags = 18\n")  # 18 = 0x12
                f.write(f"\talphacut = 128\n")
                f.write(f"\tblend = 0\n")
                f.write(f"\tlayer = 0\n")
                f.write(f'\tname = ""\n')
                f.write(f"\talpha = 255\n")
                f.write(
                    f"\talphagen = {{ min=0 max=1 noiseamp=0.2 periodmin=1 periodmax=2 }}\n"
                )

                # Write textures
                f.write(f'\ttexDiffuse = {{ name="{diffuse_tex}" target=0 }}\n')
                if mat_type == "fxmaterial_specularenvmask":
                    f.write(f'\ttexSpecular = {{ name="{specular_tex}" target=0 }}\n')
                    f.write(f'\ttexEnv = {{ name="{env_tex}" target=0 }}\n')
                    f.write(f'\ttexEnvmask = {{ name="{envmask_tex}" target=0 }}\n')

                # Write color parameters
                if mat_type == "fxmaterial_specularenvmask":
                    f.write(f"\tcLuminosity = {{ x=0.051 y=0.075 z=0.051 w=1 }}\n")
                    f.write(f"\tcDiffuse = {{ x=0.851 y=0.890 z=1 w=1 }}\n")
                    f.write(f"\tcSpecular = {{ x=0.416 y=0.459 z=0.561 w=1 }}\n")
                    f.write(f"\tcEnv = {{ x=1 y=1 z=1 w=1 }}\n")

                    f.write(f"\tfShadowTransp = 0.86\n")

                    f.write(
                        f"\ttgDiffuse = {{ type=0 speedu=0 speedv=0 scaleu=1 scalev=1 }}\n"
                    )
                    f.write(
                        f"\ttgSpecular = {{ type=0 speedu=0 speedv=0 scaleu=1 scalev=1 }}\n"
                    )
                else:
                    f.write(f"\tcLuminosity = {{ x=1 y=1 z=1 w=1 }}\n")
                    f.write(f"\tcDiffuse = {{ x=1 y=1 z=1 w=1 }}\n")
                    f.write(f"\tfShadowTransp = 1\n")

                    f.write(
                        f"\ttgDiffuse = {{ type=0 speedu=0 speedv=0 scaleu=1 scalev=1 }}\n"
                    )

                f.write(f"}}\n\n")

                print(
                    f"  Material '{mat.name}': type={mat_type}, diffuse={diffuse_tex}"
                )

            print("✓ VMSP export complete (materials)\n")

            # Add patch/instance commands
            # These are required for the game to place the object in the scene
            print("  Writing scene attachment commands...")
            f.write("# Attaching to scene root\n")
            f.write(
                'patch_attach 0 "scene root" 0.000000 0.000000 0.000000 0.000000 0.000000 0.000000 1.000000\n'
            )
            f.write("\n")
            f.write("patch_instanced 0\n")
            f.write("\n")

        return True

    except Exception as e:
        print(f"✗ VMSP export failed: {e}\n")
        return False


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
