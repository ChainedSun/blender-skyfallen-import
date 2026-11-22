import os.path
import re
import bpy
import bmesh
from bpy_extras.io_utils import axis_conversion
from .skyfallen import SFGeometry


def check_dds_support():
    """Check if DDS addon is installed and enabled"""
    # Check for common DDS addon module names
    dds_addons = ["blender_dds_addon", "DDSPlugin", "addons.blender_dds_addon"]
    for addon_name in dds_addons:
        try:
            if addon_name in bpy.context.preferences.addons:
                return True
        except:
            pass

    # Try to load a test DDS file to check support
    return False


def parse_vmsp_file(vmsp_path):
    """Parse VMSP file to extract texture names for each material"""
    if not os.path.isfile(vmsp_path):
        return {}

    materials = {}
    try:
        with open(vmsp_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()

        # Parse material blocks - need to handle nested braces
        # Match fxmaterial_XXX { ... } where ... can contain nested braces
        pattern = r"(fxmaterial_\w+)\s*\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}"
        material_blocks = re.findall(pattern, content, re.DOTALL)

        print(f"Found {len(material_blocks)} material blocks in VMSP")

        for mat_type, mat_content in material_blocks:
            # Extract texture names
            textures = {}

            print(f"\nParsing material block: {mat_type}")
            print(f"Content length: {len(mat_content)} chars")

            # Find texDiffuse - handle any whitespace including tabs
            diffuse_match = re.search(
                r'texDiffuse\s*=\s*\{\s*name\s*=\s*"([^"]+)"', mat_content, re.MULTILINE
            )
            if diffuse_match:
                textures["diffuse"] = diffuse_match.group(1)
                print(f"  Found diffuse: {diffuse_match.group(1)}")
            else:
                print(f"  No diffuse texture found")

            # Find texSpecular/gloss
            specular_match = re.search(
                r'texSpecular\s*=\s*\{\s*name\s*=\s*"([^"]+)"',
                mat_content,
                re.MULTILINE,
            )
            if specular_match:
                textures["specular"] = specular_match.group(1)
                print(f"  Found specular: {specular_match.group(1)}")

            # Find texBump (normal map)
            bump_match = re.search(
                r'texBump\s*=\s*\{\s*name\s*=\s*"([^"]+)"', mat_content, re.MULTILINE
            )
            if bump_match:
                textures["bump"] = bump_match.group(1)
                print(f"  Found bump: {bump_match.group(1)}")

            # Find texNormal (alternative to texBump)
            normal_match = re.search(
                r'texNormal\s*=\s*\{\s*name\s*=\s*"([^"]+)"', mat_content, re.MULTILINE
            )
            if normal_match:
                textures["normal"] = normal_match.group(1)
                print(f"  Found normal: {normal_match.group(1)}")

            # Find texMixed (combined bump+gloss texture)
            mixed_match = re.search(
                r'texMixed\s*=\s*\{\s*name\s*=\s*"([^"]+)"', mat_content, re.MULTILINE
            )
            if mixed_match:
                textures["mixed"] = mixed_match.group(1)
                print(f"  Found mixed (bump+gloss): {mixed_match.group(1)}")

            # Find texEnvmask
            envmask_match = re.search(
                r'texEnvmask\s*=\s*\{\s*name\s*=\s*"([^"]+)"', mat_content, re.MULTILINE
            )
            if envmask_match:
                textures["envmask"] = envmask_match.group(1)
                print(f"  Found envmask: {envmask_match.group(1)}")

            materials[mat_type] = textures

    except Exception as e:
        print(f"Warning: Could not parse VMSP file: {e}")

    # Print what we found
    if materials:
        print(f"VMSP materials parsed:")
        for mat_name, tex_dict in materials.items():
            print(f"  {mat_name}:")
            for tex_type, tex_file in tex_dict.items():
                print(f"    {tex_type}: {tex_file}")

    return materials


def get_texture_name(path, mat_texname):
    # --- TGA TO DDS OVERRIDE ---
    # Forcefully convert legacy TGA requests to modern DDS
    if mat_texname.lower().endswith(".tga"):
        mat_texname = mat_texname[:-4] + ".dds"
    # ---------------------------

    texnames = [mat_texname]

    if mat_texname[-4:] == ".dds":
        texnames.append(mat_texname[:-4] + "_hi.dds")
        texnames.append(mat_texname[:-4] + ".dds")

    basename = os.path.basename(path)[:-4]
    texnames.append(basename + "_hi.dds")
    texnames.append(basename + ".dds")

    if basename[-6:] == "_model":
        texnames.append(basename[:-6] + "_tex_hi.dds")
        texnames.append(basename[:-6] + "_tex.dds")

    cmntexname = re.sub(r"_\d+$", "", basename)
    if cmntexname != basename:
        texnames.append(cmntexname + "_hi.dds")
        texnames.append(cmntexname + ".dds")

    # Validate list
    dirname = os.path.dirname(path)
    print(f"Searching for textures in: {dirname}")
    print(f"Trying texture names: {texnames}")
    for texname in texnames:
        fullpath = os.path.join(dirname, texname)
        if os.path.isfile(fullpath):
            print(f"Found texture: {texname}")
            return texname

    print(f"No texture found for material texture: {mat_texname}")
    return ""


def load_texture(material, texname, dirname):
    """Load texture using shader nodes (Blender 2.80+ compatible)"""
    path = os.path.join(dirname, texname)
    print(f"Attempting to load texture: {path}")

    # Enable use of nodes
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links

    # Clear default nodes
    nodes.clear()

    # Create nodes
    node_texture = nodes.new(type="ShaderNodeTexImage")
    node_bsdf = nodes.new(type="ShaderNodeBsdfPrincipled")
    node_output = nodes.new(type="ShaderNodeOutputMaterial")

    # Load image
    try:
        image = bpy.data.images.load(path, check_existing=True)
        node_texture.image = image
        print(f"✓ Successfully loaded texture: {texname}")
    except Exception as e:
        print(f"✗ Failed to load texture: {path}")
        print(f"  Error: {e}")
        if path.lower().endswith(".dds"):
            print(f"  Note: DDS support requires the Blender-DDS-Addon:")
            print(f"  https://github.com/matyalatte/Blender-DDS-Addon")

    # Position nodes
    node_texture.location = (-300, 300)
    node_bsdf.location = (0, 300)
    node_output.location = (300, 300)

    # Link nodes
    links.new(node_texture.outputs["Color"], node_bsdf.inputs["Base Color"])
    links.new(node_bsdf.outputs["BSDF"], node_output.inputs["Surface"])


def load_material_from_vmsp(material, vmsp_textures, dirname, material_type=None):
    """Load material with multiple textures from VMSP data"""
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links

    # Clear default nodes
    nodes.clear()

    # Create main nodes
    node_bsdf = nodes.new(type="ShaderNodeBsdfPrincipled")
    node_output = nodes.new(type="ShaderNodeOutputMaterial")
    node_bsdf.location = (300, 300)
    node_output.location = (600, 300)
    links.new(node_bsdf.outputs["BSDF"], node_output.inputs["Surface"])

    # Check if this is a glow/alpha material (fxmaterial_diffuse typically means glow effect)
    is_alpha_material = (
        material_type
        and "diffuse" in material_type.lower()
        and "specular" not in material_type.lower()
    )

    if is_alpha_material:
        print(f"  Detected glow/alpha material type")
        # Enable alpha blending
        material.blend_method = "BLEND"
        material.shadow_method = "NONE"

    y_offset = 300

    # Load diffuse texture
    if "diffuse" in vmsp_textures:
        diffuse_path = os.path.join(dirname, vmsp_textures["diffuse"])
        print(f"Attempting to load diffuse: {diffuse_path}")
        try:
            node_diffuse = nodes.new(type="ShaderNodeTexImage")
            node_diffuse.image = bpy.data.images.load(diffuse_path, check_existing=True)
            node_diffuse.location = (-300, y_offset)
            links.new(node_diffuse.outputs["Color"], node_bsdf.inputs["Base Color"])

            # For alpha materials, use the texture luminance as alpha
            if is_alpha_material:
                # Add ColorRamp or use the Color output as alpha directly
                node_rgb_to_bw = nodes.new(type="ShaderNodeRGBToBW")
                node_rgb_to_bw.location = (-100, y_offset - 200)
                links.new(node_diffuse.outputs["Color"], node_rgb_to_bw.inputs["Color"])
                links.new(node_rgb_to_bw.outputs["Val"], node_bsdf.inputs["Alpha"])

                # Set emission for glow effect
                links.new(
                    node_diffuse.outputs["Color"], node_bsdf.inputs["Emission Color"]
                )
                node_bsdf.inputs["Emission Strength"].default_value = 1.0

                print(
                    f"✓ Loaded diffuse as glow/alpha texture: {vmsp_textures['diffuse']}"
                )
            else:
                print(f"✓ Loaded diffuse texture: {vmsp_textures['diffuse']}")
        except Exception as e:
            print(f"✗ Cannot load diffuse texture: {diffuse_path}")
            print(f"  Error: {e}")
        y_offset -= 300

    # Load specular/gloss texture
    if "specular" in vmsp_textures:
        specular_path = os.path.join(dirname, vmsp_textures["specular"])
        try:
            node_specular = nodes.new(type="ShaderNodeTexImage")
            node_specular.image = bpy.data.images.load(specular_path)
            node_specular.image.colorspace_settings.name = "Non-Color"
            node_specular.location = (-300, y_offset)
            # Link to roughness (inverted glossiness)
            node_invert = nodes.new(type="ShaderNodeInvert")
            node_invert.location = (0, y_offset)
            links.new(node_specular.outputs["Color"], node_invert.inputs["Color"])
            links.new(node_invert.outputs["Color"], node_bsdf.inputs["Roughness"])
            print(f"Loaded specular/gloss texture: {vmsp_textures['specular']}")
        except:
            print(f"Cannot load specular texture: {specular_path}")
        y_offset -= 300

    # Load normal/bump map (prefer bump over normal)
    bump_texture_key = (
        "bump"
        if "bump" in vmsp_textures
        else "normal"
        if "normal" in vmsp_textures
        else None
    )
    if bump_texture_key:
        bump_path = os.path.join(dirname, vmsp_textures[bump_texture_key])
        try:
            node_normal_tex = nodes.new(type="ShaderNodeTexImage")
            node_normal_tex.image = bpy.data.images.load(bump_path, check_existing=True)
            node_normal_tex.image.colorspace_settings.name = "Non-Color"
            node_normal_tex.location = (-600, y_offset)

            node_normal_map = nodes.new(type="ShaderNodeNormalMap")
            node_normal_map.location = (-300, y_offset)

            links.new(node_normal_tex.outputs["Color"], node_normal_map.inputs["Color"])
            links.new(node_normal_map.outputs["Normal"], node_bsdf.inputs["Normal"])
            print(f"✓ Loaded {bump_texture_key} map: {vmsp_textures[bump_texture_key]}")
        except Exception as e:
            print(f"✗ Cannot load {bump_texture_key} texture: {bump_path}")
            print(f"  Error: {e}")
        y_offset -= 300


def find_bone_tail(sf_bones, bone_id):
    bone = sf_bones[bone_id]

    # Try to set tail by child head
    for sf_bone in sf_bones:
        if sf_bone.parent_id == bone_id:
            print("Warning: Fixed zero-length bone '{}' (by child)".format(bone.name))
            return sf_bone.pos_start

    # Fallback: copy parent bone lenght
    parent = sf_bones[bone.parent_id]
    delta_x = parent.pos_end[0] - parent.pos_start[0]
    delta_y = parent.pos_end[1] - parent.pos_start[1]
    delta_z = parent.pos_end[2] - parent.pos_start[2]

    pos = bone.pos_start
    print("Warning: Fixed zero-length bone '{}' (by parent)".format(bone.name))
    return pos[0] + delta_x, pos[1] + delta_y, pos[2] + delta_z


def read(file, operation):
    print("\n" + "=" * 70)
    print("SKYFALLEN IMPORT STARTED")
    print("=" * 70)
    print(f"Importing file: {operation.filepath}")

    # Check DDS support
    print("\nChecking DDS support...")
    has_dds = check_dds_support()
    if has_dds:
        print("✓ DDS addon appears to be enabled")
    else:
        print("⚠ WARNING: DDS addon may not be installed/enabled!")
        print("  Install from: https://github.com/matyalatte/Blender-DDS-Addon")

    amt = bpy.data.armatures.new("Skeleton")
    root_name = os.path.basename(operation.filepath)
    root = bpy.data.objects.new(root_name, amt)
    root.matrix_world = axis_conversion(from_forward="Z", from_up="Y").to_4x4()
    bpy.context.collection.objects.link(root)

    sf_geom = SFGeometry(file)

    print(f"\nGeometry info:")
    print(f"  Materials in file: {len(sf_geom.materials)}")
    print(f"  Fragments: {len(sf_geom.fragments)}")
    print(f"  Vertices: {len(sf_geom.vertices)}")

    # Check for VMSP file
    dirname = os.path.dirname(operation.filepath)
    basename = os.path.splitext(operation.filepath)[0]
    vmsp_path = basename + ".vmsp"

    print(f"\nLooking for VMSP file: {vmsp_path}")
    vmsp_materials = parse_vmsp_file(vmsp_path)

    if vmsp_materials:
        print(f"✓ Found VMSP file with {len(vmsp_materials)} material definitions")
        for mat_name, textures in vmsp_materials.items():
            print(f"  {mat_name}: {list(textures.keys())}")
    else:
        print("  No VMSP file found, will use texture names from BMS file")

    # List files in directory
    print(f"\nFiles in directory ({dirname}):")
    try:
        dir_files = os.listdir(dirname)
        dds_files = [f for f in dir_files if f.lower().endswith(".dds")]
        print(f"  Total files: {len(dir_files)}")
        print(f"  DDS files: {len(dds_files)}")
        if dds_files:
            print(f"  DDS files found: {dds_files[:10]}")  # Show first 10
    except Exception as e:
        print(f"  Could not list directory: {e}")

    # Process materials
    materials = []
    for mat_index, sf_mat in enumerate(sf_geom.materials):
        print(
            f"\n--- Processing material {mat_index}: '{sf_mat.name}' (texture field: '{sf_mat.texture}') ---"
        )
        material = bpy.data.materials.new(sf_mat.name)

        # Try to use VMSP data first
        material_loaded = False
        if vmsp_materials:
            # Try to match the material texture to a VMSP material's diffuse texture
            # Extract base name from texture field (remove extension, handle .tga -> .dds conversion)
            mat_tex_base = (
                sf_mat.texture.lower().replace(".tga", ".dds").replace(".dds", "")
            )

            print(f"  Looking for VMSP match for base name: '{mat_tex_base}'")

            vmsp_textures = None
            matched_vmsp = None

            # Try to find matching VMSP material by comparing texture names
            for vmsp_name, vmsp_tex_dict in vmsp_materials.items():
                if "diffuse" in vmsp_tex_dict:
                    vmsp_diffuse_base = (
                        vmsp_tex_dict["diffuse"].lower().replace(".dds", "")
                    )
                    print(
                        f"    Comparing with VMSP '{vmsp_name}': diffuse='{vmsp_diffuse_base}'"
                    )
                    if vmsp_diffuse_base == mat_tex_base:
                        vmsp_textures = vmsp_tex_dict
                        matched_vmsp = vmsp_name
                        print(f"    ✓ Match found!")
                        break

            # If no match found, use first material as fallback
            if not vmsp_textures and len(vmsp_materials) > 0:
                vmsp_textures = list(vmsp_materials.values())[0]
                matched_vmsp = list(vmsp_materials.keys())[0]
                print(
                    f"No texture match found, using first VMSP material: {matched_vmsp}"
                )

            if matched_vmsp:
                print(f"Matched to VMSP material: {matched_vmsp}")
                print(f"VMSP textures: {vmsp_textures}")

            if vmsp_textures and "diffuse" in vmsp_textures:
                print(f"Attempting to load from VMSP material data...")
                try:
                    load_material_from_vmsp(
                        material, vmsp_textures, dirname, matched_vmsp
                    )
                    material_loaded = True
                    print(f"✓ VMSP material loaded")
                except Exception as e:
                    print(f"✗ VMSP material loading failed: {e}")
                    material_loaded = False

        # Fallback to traditional texture loading from material texture name
        if not material_loaded:
            print(f"Using traditional texture search for: '{sf_mat.texture}'")
            texname = get_texture_name(operation.filepath, sf_mat.texture)
            if texname:
                load_texture(material, texname, dirname)
            else:
                print(f"Warning: No texture found for material '{sf_mat.name}'")

        materials.append(material)

    # Process Bones
    if sf_geom.bones:
        bpy.context.view_layer.objects.active = root
        bpy.ops.object.mode_set(mode="EDIT")

        for sf_bone in sf_geom.bones:
            bone = amt.edit_bones.new(sf_bone.name)
            bone.head = sf_bone.pos_start
            bone.tail = sf_bone.pos_end
            bone.use_deform = True

            if sf_bone.parent_id >= 0:
                bone.parent = amt.edit_bones[sf_bone.parent_id]

            if sf_bone.bs_range <= 0.01:
                bone.tail = find_bone_tail(sf_geom.bones, sf_bone.id)

        bpy.ops.object.mode_set(mode="OBJECT")

    for frag in sf_geom.fragments:
        name = sf_geom.materials[frag.mat_id].name
        mesh = bpy.data.meshes.new(name)
        obj = bpy.data.objects.new(name, mesh)
        obj.parent = root
        bpy.context.collection.objects.link(obj)

        # Push material
        material = materials[frag.mat_id]
        obj.data.materials.append(material)

        # Push vertices and faces to mesh
        offset = frag.faces_offset
        length = frag.faces_length
        indices = sf_geom.get_indices(offset, length)

        b_mesh = bmesh.new()
        b_mesh.from_mesh(mesh)

        # Vertices
        tex_coords = []
        for i in indices:
            sf_vertex = sf_geom.vertices[i]
            vertex = b_mesh.verts.new()
            vertex.co = sf_vertex.pos
            vertex.normal = sf_vertex.normal
            tex_coords.append(sf_vertex.tex_uv)

        b_mesh.verts.ensure_lookup_table()
        b_mesh.verts.index_update()

        # Faces
        for i in range(offset, offset + length):
            ids = sf_geom.faces[i].get_mapped_indices(indices)
            idx_1 = b_mesh.verts[ids[0]]
            idx_2 = b_mesh.verts[ids[1]]
            idx_3 = b_mesh.verts[ids[2]]
            try:
                b_mesh.faces.new((idx_1, idx_2, idx_3))
            except:
                msg = "Warning: Skipped face for '{}' ({})"
                print(msg.format(name, frag.mat_id))

        # Texture coordinates
        uv_layer = b_mesh.loops.layers.uv.new()
        for face in b_mesh.faces:
            for loop in face.loops:
                loop[uv_layer].uv = tex_coords[loop.vert.index]

        b_mesh.to_mesh(mesh)
        b_mesh.free()

        # Vertices weights and armature modifier
        if not sf_geom.bones:
            continue

        for vertex_id in range(len(indices)):
            index = indices[vertex_id]
            sf_vertex = sf_geom.vertices[index]

            for i in range(frag.vertex_bones):
                local_bone_id = sf_vertex.bones[i]
                weight = sf_vertex.weights[i]
                if local_bone_id >= 254 or weight <= 0:
                    continue

                bone_id = frag.bone_remap[local_bone_id]
                bone_name = sf_geom.bones[bone_id].name

                group = obj.vertex_groups.get(bone_name)
                if not group:
                    group = obj.vertex_groups.new(name=bone_name)

                group.add([vertex_id], weight, "REPLACE")

        modifier = obj.modifiers.new(type="ARMATURE", name="Armature")
        modifier.object = root
        modifier.use_bone_envelopes = False

    print("\n" + "=" * 70)
    print("IMPORT COMPLETE")
    print("=" * 70)
    print(
        f"Imported {len(materials)} materials and {len(sf_geom.fragments)} mesh objects"
    )
    print("\nCheck the console output above for texture loading details.")
    print("If textures failed to load, ensure DDS addon is installed and enabled.")
    print("=" * 70 + "\n")
