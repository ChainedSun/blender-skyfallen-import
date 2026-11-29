import struct
import bpy
import bmesh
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


def pack_normal(normal):
    """Pack normal vector to 4 bytes"""
    x, y, z = normal

    # Determine if we need to mirror
    mirror = False
    if x < 0 or y < 0 or z < 0:
        # Check if mirroring would help
        if abs(-x) + abs(-y) + abs(-z) < abs(x) + abs(y) + abs(z):
            mirror = True
            x, y, z = -x, -y, -z

    # Pack to bytes (0-255 range)
    px = int((x + 1) * 127.5) & 0xFF
    py = int((y + 1) * 127.5) & 0xFF
    pz = int((z + 1) * 127.5) & 0xFF

    # Set mirror flag in highest byte
    mirror_byte = 0xFF if mirror else 0x00

    # Combine into 32-bit integer
    packed = (mirror_byte << 24) | (px << 16) | (py << 8) | pz
    return packed


def pack_vector(vector):
    """Pack a generic vector to 4 bytes (no mirror flag): each axis -1..1 as 0..255, rounded."""
    x, y, z = vector

    def byte(value):
        return max(0, min(255, int(round((value + 1) * 127.5))))

    px, py, pz = byte(x), byte(y), byte(z)

    packed = (0x00 << 24) | (px << 16) | (py << 8) | pz
    return packed


def pack_position(pos, scale):
    """Pack position as 3 shorts plus scale short (for packed format)."""

    def to_short(v):
        # Inverse of: (val - 0.5) * 2 / scale - 1
        val = ((v + 1.0) * scale / 2.0) + 0.5
        if val < 0:
            val = 0
        if val > scale:
            val = scale
        return int(round(val))

    x = to_short(pos[0])
    y = to_short(pos[1])
    z = to_short(pos[2])
    s = int(scale)
    return x, y, z, s


def write(file, operation, context):
    """Export selected mesh objects as BMS file"""
    print("\n" + "=" * 70)
    print("SKYFALLEN EXPORT STARTED")
    print("=" * 70)
    print(f"Exporting to: {operation.filepath}")

    # Get selected mesh objects
    mesh_objects = [obj for obj in context.selected_objects if obj.type == "MESH"]

    if not mesh_objects:
        print("ERROR: No mesh objects selected!")
        return False

    print(f"Found {len(mesh_objects)} mesh object(s) to export")

    # Write version header (4.4)
    write_struct("2H", file, 4, 4)  # minor=4, major=4

    # Write mesh format header (static, not skinned, not tiled, not stripped)
    flags = 0  # All flags off for simple static mesh
    header_label = calc_label("MeshHeader")
    write_struct("II", file, header_label, flags)

    # No scale flag, use default scale
    # (scale is written only if bit 29 is set)

    # No bones (static mesh)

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

    # Collect all geometry
    all_vertices = []
    all_faces = []
    fragments = []

    vertex_offset = 0
    face_offset = 0

    for obj in mesh_objects:
        # Apply world transform and axis conversion
        matrix = (
            obj.matrix_world
            @ axis_conversion(from_forward="Z", from_up="Y").to_4x4().inverted()
        )

        # Get mesh data
        mesh = obj.data

        # Create BMesh for easier access
        bm = bmesh.new()
        bm.from_mesh(mesh)

        # Triangulate mesh
        bmesh.ops.triangulate(bm, faces=bm.faces[:])

        bm.normal_update()
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        # Ensure we have UV layer
        uv_layer = bm.loops.layers.uv.active
        if not uv_layer:
            uv_layer = bm.loops.layers.uv.new()

        # Get material index
        mat_index = 0
        if obj.material_slots and obj.material_slots[0].material:
            mat_index = material_map.get(obj.material_slots[0].material, 0)

        # Collect unique vertices and faces for this fragment
        frag_vertices = []
        frag_faces = []
        vert_map = {}  # (vert, uv, normal) -> our index
        tangent_accum = {}
        bitangent_accum = {}

        for face in bm.faces:
            if len(face.verts) != 3:
                print(f"  Warning: Skipping non-triangular face")
                continue

            face_indices = []
            # Compute face tangent/bitangent
            loops = face.loops
            p0 = matrix @ loops[0].vert.co
            p1 = matrix @ loops[1].vert.co
            p2 = matrix @ loops[2].vert.co

            uv0 = loops[0][uv_layer].uv if uv_layer else (0.0, 0.0)
            uv1 = loops[1][uv_layer].uv if uv_layer else (0.0, 0.0)
            uv2 = loops[2][uv_layer].uv if uv_layer else (0.0, 0.0)

            edge1 = p1 - p0
            edge2 = p2 - p0
            duv1 = mathutils.Vector((uv1[0] - uv0[0], uv1[1] - uv0[1]))
            duv2 = mathutils.Vector((uv2[0] - uv0[0], uv2[1] - uv0[1]))

            denom = duv1.x * duv2.y - duv2.x * duv1.y
            if denom != 0.0:
                f = 1.0 / denom
                tangent = (edge1 * duv2.y - edge2 * duv1.y) * f
                bitangent = (edge2 * duv1.x - edge1 * duv2.x) * f
            else:
                tangent = mathutils.Vector((1.0, 0.0, 0.0))
                bitangent = mathutils.Vector((0.0, 1.0, 0.0))

            for loop in loops:
                vert = loop.vert

                # Transform vertex
                co = matrix @ vert.co
                loop_normal = (
                    loop.normal if hasattr(loop, "normal") else loop.vert.normal
                )
                normal = matrix.to_3x3() @ loop_normal
                normal.normalize()

                # Get UV
                uv = loop[uv_layer].uv if uv_layer else (0.0, 0.0)

                key = (
                    vert,
                    round(uv[0], 6),
                    round(uv[1], 6),
                    round(normal[0], 6),
                    round(normal[1], 6),
                    round(normal[2], 6),
                )

                if key not in vert_map:
                    vert_map[key] = len(frag_vertices)
                    frag_vertices.append({"pos": co, "normal": normal, "uv": uv})
                    tangent_accum[key] = mathutils.Vector((0.0, 0.0, 0.0))
                    bitangent_accum[key] = mathutils.Vector((0.0, 0.0, 0.0))

                tangent_accum[key] += tangent
                bitangent_accum[key] += bitangent

                face_indices.append(vert_map[key])

            frag_faces.append(face_indices)

        # Finalize tangents/bitangents
        for key, idx in vert_map.items():
            normal = frag_vertices[idx]["normal"]
            t = tangent_accum[key]
            if t.length > 0:
                # Orthonormalize tangent to normal
                n = mathutils.Vector(normal)
                t = t - n * n.dot(t)
                t.normalize()
            else:
                t = mathutils.Vector((1.0, 0.0, 0.0))

            b = n.cross(t)
            if b.length == 0:
                b = mathutils.Vector((0.0, 1.0, 0.0))

            frag_vertices[idx]["tangent"] = t
            frag_vertices[idx]["bitangent"] = b

        bm.free()

        # Add fragment info
        fragments.append(
            {
                "mat_id": mat_index,
                "vertex_offset": vertex_offset,
                "vertex_count": len(frag_vertices),
                "face_offset": face_offset,
                "face_count": len(frag_faces),
            }
        )

        all_vertices.extend(frag_vertices)
        all_faces.extend(frag_faces)

        vertex_offset += len(frag_vertices)
        face_offset += len(frag_faces)

        print(
            f"  Object '{obj.name}': {len(frag_vertices)} verts, {len(frag_faces)} faces, material {mat_index}"
        )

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
        # Write position (packed shorts + scale short)
        px, py, pz, ps = pack_position(vert["pos"], 512)
        write_struct("hhhh", file, px, py, pz, ps)

        # Write normal (packed)
        packed_normal = pack_normal(vert["normal"])
        write_struct("I", file, packed_normal)

        # Write tangent/bitangent (packed)
        packed_tangent = pack_vector(vert.get("tangent", (1.0, 0.0, 0.0)))
        packed_bitangent = pack_vector(vert.get("bitangent", (0.0, 1.0, 0.0)))
        write_struct("I", file, packed_tangent)
        write_struct("I", file, packed_bitangent)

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
        # Write as shorts (3 indices per face)
        # Flip winding order: (0, 2, 1) instead of (0, 1, 2)
        write_struct("hhh", file, face[0], face[2], face[1])

    print("\n" + "=" * 70)
    print("BMS EXPORT COMPLETE")
    print("=" * 70)
    print(f"Exported {len(all_vertices)} vertices, {len(all_faces)} faces")
    print("=" * 70 + "\n")

    # Export VMSP file
    # Handle filepath without extension correctly
    if "." in operation.filepath:
        base_path = operation.filepath.rsplit(".", 1)[0]
    else:
        base_path = operation.filepath

    vmsp_path = base_path + ".vmsp"
    print(f"Target VMSP path: {vmsp_path}")
    export_vmsp(vmsp_path, materials)

    # Export/copy DDS textures
    export_textures(operation.filepath, materials)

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
