import os.path
import re
import bpy
import bmesh
from bpy_extras.io_utils import axis_conversion
from mathutils import Matrix, Vector
from .skyfallen import SFGeometry

# What every bone of an imported skeleton keeps for the animation importer (dom_anim_import): its place
# in the skeleton's order (a .bsa lists its bones in that order) and its rest place as the file gives it
# (the inverse of the bone's stored matrix; 16 numbers row by row), in the file's own space like the
# armature itself.
BONE_INDEX = "dom_index"
# What every imported material keeps for the exporter: the texture name the model gave (e.g. "goblin.tga"),
# so a model whose texture file was not found still exports with its own name.
MATERIAL_TEXTURE = "dom_texture"
# Also kept for the skinned exporter (export_model.py), so a model goes back out as it came in: a material's
# four strings and 120 bytes of settings (models up to 4.5), a bone's end as the file gives it (the bone's
# tail may differ: a zero-length bone gets one), the model's .vmsp text (on the armature: attach points,
# collision spheres, material blocks).
MATERIAL_STRINGS = "dom_strings"
MATERIAL_BLOCK = "dom_block"
BONE_END = "dom_end"
MODEL_VMSP = "dom_vmsp"
# A material's own block of the .vmsp, word for word (type, all textures, colours, flags), so that a static
# model goes back out with the materials it came with; and, on a static model's object, the .vmsp's other
# lines (attach points, boxes, instancing), which belong to no material.
MATERIAL_VMSP = "dom_vmsp_block"
MATERIAL_NAME = "dom_name"          # the name the model gave the material (its block may have another, or none)
MODEL_VMSP_REST = "dom_vmsp_rest"
VMSP_BLOCK = re.compile(r"fxmaterial_\w+\s*\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}")
BONE_REST = "dom_rest"
OBJECT_AS_SHOWN = "dom_as_shown"   # a static model imported "For a building": left, right and front as in the game


def model_base(path):
    """The name a model's animations start with: the file name without its extension and a closing
    "_stay" (zoltar_stay.bma -> zoltar: zoltar_walk.bsa, zoltar_attack01.bsa ...)."""
    name = os.path.splitext(os.path.basename(path))[0]
    return name[:-5] if name.lower().endswith("_stay") else name


def animation_files(model_path, bone_count, bsa_bone_count):
    """The .bsa files beside a model that belong to it: named <model base>_<anything>.bsa, not belonging to
    a model of a longer name in the same folder (goblin_warrior_with_iron_stay.bma keeps its
    goblin_warrior_with_iron_*.bsa from goblin_warrior), and with as many bones as the skeleton
    (bsa_bone_count(path) reads a file's). Returns (paths, names of same-named files with another bone count)."""
    folder = os.path.dirname(model_path)
    base = model_base(model_path).lower()
    try:
        names = os.listdir(folder)
    except OSError:
        return [], []
    longer = {model_base(n).lower() for n in names if os.path.splitext(n)[1].lower() in (".bma", ".bms")}
    longer = [other for other in longer if other.startswith(base + "_")]
    found, other_bones = [], []
    for name in sorted(names, key=str.lower):
        stem, ext = os.path.splitext(name)
        stem = stem.lower()
        if ext.lower() != ".bsa" or not stem.startswith(base + "_"):
            continue
        if any(stem.startswith(other + "_") for other in longer):
            continue
        path = os.path.join(folder, name)
        if bsa_bone_count(path) != bone_count:
            other_bones.append(name)
            continue
        found.append(path)
    return found, other_bones


def file_rest_place(sf_bone):
    """A bone's rest place in the model: the file stores its inverse, row by row with the position in
    the last row, so it is the inverse of the transposed matrix."""
    return Matrix(sf_bone.matrix).transposed().inverted()

# The textures a 4.6+ material names in its parameters, by the keys load_material_from_vmsp takes.
PARAM_TEXTURES = (
    ("texDiffuse", "diffuse"),
    ("texSpecular", "specular"),
    ("texBump", "bump"),
    ("texMixed", "mixed"),
    ("texEnvmask", "envmask"),
)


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


def vmsp_materials_by_name(vmsp_path):
    """The .vmsp's material blocks by the material's name (lower case, as the .vmsp writes it; the model
    file writes the same names in capitals): name -> [(block type, {texture kind: file name}), ...], one entry
    for each block of that name (a model can give two materials one name). A model with
    many materials (the heroes: 264, each naming its own atlas and gloss map) can only be matched this way:
    its .bma gives most materials the texture "none", and parse_vmsp_file keeps one block per type."""
    if not os.path.isfile(vmsp_path):
        return {}
    with open(vmsp_path, "r", encoding="cp1251", errors="replace") as f:
        content = f.read()
    pattern = r"(fxmaterial_\w+)\s*\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}"
    result = {}
    for block_type, block in re.findall(pattern, content, re.DOTALL):
        found = re.search(r'\bname\s*=\s*"([^"]*)"', block)
        if not found or not found.group(1):
            continue
        textures = {}
        for key, field in (("diffuse", "texDiffuse"), ("specular", "texSpecular"), ("bump", "texBump"),
                           ("normal", "texNormal"), ("mixed", "texMixed"), ("envmask", "texEnvmask")):
            texture = re.search(field + r'\s*=\s*\{\s*name\s*=\s*"([^"]+)"', block)
            if texture:
                textures[key] = texture.group(1)
        result.setdefault(found.group(1).lower(), []).append((block_type, textures))
    return result


def read_vmsp(vmsp_path):
    """The .vmsp's text, or "" when there is none."""
    if not os.path.isfile(vmsp_path):
        return ""
    with open(vmsp_path, "r", encoding="cp1251", errors="replace") as f:
        return f.read()


def vmsp_block_name(block):
    found = re.search(r'\bname\s*=\s*"([^"]*)"', block)
    return found.group(1).lower() if found else ""


def vmsp_blocks_for(names, text):
    """For each material name of the model (in the file's order) its block of the .vmsp, word for word, or
    None. The n-th material takes the n-th block when that block has its name (the game writes both in one
    order), else the next unused block of its name; a name no block has, in a model with as many blocks as
    materials (the academy's doors: "indoor" and ""), takes the block of its number."""
    blocks = VMSP_BLOCK.findall(text)
    by_name = {}
    for block in blocks:
        by_name.setdefault(vmsp_block_name(block), []).append(block)
    rank, result = {}, []
    for index, name in enumerate(names):
        name = "" if name == "__noname" else name.lower()
        number = rank.get(name, 0)
        rank[name] = number + 1
        if index < len(blocks) and vmsp_block_name(blocks[index]) == name:
            result.append(blocks[index])
        else:
            same = by_name.get(name)
            if same:
                result.append(same[min(number, len(same) - 1)])
            else:
                result.append(blocks[index] if len(blocks) == len(names) else None)
    return result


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


def find_texture_file(dirname, texname):
    """The file in dirname for a texture name a model gives (a .tga name is looked for as .dds; the
    name itself, then its _hi version), or ''."""
    if not texname:
        return ""
    base, ext = os.path.splitext(texname)
    if ext.lower() == ".tga":
        ext = ".dds"
    for candidate in (base + ext, base + "_hi" + ext):
        if os.path.isfile(os.path.join(dirname, candidate)):
            return candidate
    return ""


def textures_from_params(sf_mat, dirname):
    """The texture files a 4.6+ material names that are in dirname, by load_material_from_vmsp's keys."""
    found = {}
    for param, key in PARAM_TEXTURES:
        value = sf_mat.params.get(param)
        name = find_texture_file(dirname, value) if isinstance(value, str) else ""
        if name:
            found[key] = name
    return found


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
        # Enable alpha blending (Blender 4.2 replaced these settings: set the ones this Blender has)
        if hasattr(material, "surface_render_method"):
            material.surface_render_method = "BLENDED"
        elif hasattr(material, "blend_method"):
            material.blend_method = "BLEND"
        if hasattr(material, "shadow_method"):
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
            node_specular.image = bpy.data.images.load(specular_path, check_existing=True)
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

    sf_geom = SFGeometry(file)
    model_name = os.path.splitext(os.path.basename(operation.filepath))[0]
    to_blender = axis_conversion(from_forward="Z", from_up="Y").to_4x4()

    # "For a building": a static model as the game shows it. The game's space is mirrored against Blender's, and its
    # models' faces run the other way round: taken over as they are (the import's way so far), letters read
    # backwards and every face shows its back. Mirrored, both come right.
    as_shown = not sf_geom.bones and getattr(operation, "as_shown", False)
    if as_shown:
        for vertex in sf_geom.vertices:
            vertex.pos = (-vertex.pos[0], *vertex.pos[1:])
            vertex.normal = (vertex.normal[0], -vertex.normal[1], -vertex.normal[2])

    # A skinned model hangs under its armature (which carries the axis change); a static one has none.
    root = None
    if sf_geom.bones:
        amt = bpy.data.armatures.new("Skeleton")
        root = bpy.data.objects.new(os.path.basename(operation.filepath), amt)
        root.matrix_world = to_blender
        bpy.context.collection.objects.link(root)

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
    vmsp_by_name = vmsp_materials_by_name(vmsp_path)
    vmsp_whole = read_vmsp(vmsp_path)
    vmsp_blocks = vmsp_blocks_for([sf_mat.name for sf_mat in sf_geom.materials], vmsp_whole)
    if root is not None and vmsp_whole:
        root[MODEL_VMSP] = vmsp_whole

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
    name_count = {}    # how many materials of each name came before: the n-th takes the n-th .vmsp block of that name
    for mat_index, sf_mat in enumerate(sf_geom.materials):
        print(
            f"\n--- Processing material {mat_index}: '{sf_mat.name}' (texture field: '{sf_mat.texture}') ---"
        )
        material = bpy.data.materials.new(sf_mat.name)
        material[MATERIAL_TEXTURE] = sf_mat.texture or "none"
        if sf_mat.block is not None:
            material[MATERIAL_STRINGS] = list(sf_mat.strings)
            material[MATERIAL_BLOCK] = sf_mat.block.hex()
        if vmsp_blocks[mat_index]:
            material[MATERIAL_VMSP] = vmsp_blocks[mat_index]
            material[MATERIAL_NAME] = sf_mat.name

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

            # The block that names this material (what a model of many looks needs), else the texture compare
            same_name = vmsp_by_name.get(sf_mat.name.lower())
            named = None
            if same_name:
                named = same_name[min(name_count.get(sf_mat.name.lower(), 0), len(same_name) - 1)]
                name_count[sf_mat.name.lower()] = name_count.get(sf_mat.name.lower(), 0) + 1
                matched_vmsp, vmsp_textures = named
                print(f"    \u2713 The .vmsp has a block named '{sf_mat.name.lower()}': {matched_vmsp}")

            # Try to find matching VMSP material by comparing texture names
            for vmsp_name, vmsp_tex_dict in ([] if named is not None else vmsp_materials.items()):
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

        # A 4.6+ material names its own textures (diffuse, specular, bump...): use the ones found here
        if not material_loaded and sf_mat.params:
            param_textures = textures_from_params(sf_mat, dirname)
            if "diffuse" in param_textures:
                print(f"Using the material's own textures ({sf_mat.kind}): {param_textures}")
                try:
                    load_material_from_vmsp(material, param_textures, dirname)
                    material_loaded = True
                except Exception as e:
                    print(f"✗ Loading the material's textures failed: {e}")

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

        created = []
        for sf_bone in sf_geom.bones:
            bone = amt.edit_bones.new(sf_bone.name)
            created.append(bone.name)   # Blender adds .001 to a repeated name
            bone.head = sf_bone.pos_start
            bone.tail = sf_bone.pos_end
            bone.use_deform = True

            if sf_bone.parent_id >= 0:
                bone.parent = amt.edit_bones[sf_bone.parent_id]

            if sf_bone.bs_range <= 0.01:
                bone.tail = find_bone_tail(sf_geom.bones, sf_bone.id)

        bpy.ops.object.mode_set(mode="OBJECT")

        for sf_bone, name in zip(sf_geom.bones, created):
            bone = amt.bones[name]
            bone[BONE_INDEX] = sf_bone.id
            bone[BONE_REST] = [value for row in file_rest_place(sf_bone) for value in row]
            bone[BONE_END] = list(sf_bone.pos_end)

    # One mesh for the whole model: one vertex for each of the file's vertices a triangle uses, one
    # material slot for each material the fragments use, the triangles in fragment order. A triangle
    # whose corners already make a face (the back of a two-sided surface) gets its own copies of the
    # corners, so it is kept; a triangle with a repeated corner is left out.
    mesh = bpy.data.meshes.new(model_name)
    obj = bpy.data.objects.new(model_name, mesh)
    b_mesh = bmesh.new()
    uv_layer = b_mesh.loops.layers.uv.new()
    shared = {}       # file vertex index -> its bmesh vertex
    file_index = []   # file vertex index of each bmesh vertex, in the order they are made
    owner = {}        # file vertex index -> the first fragment using it (its bone remap)
    slots = {}        # material index -> slot
    copied = degenerate = 0

    def new_vertex(index):
        vertex = b_mesh.verts.new(sf_geom.vertices[index].pos)
        file_index.append(index)
        return vertex

    for frag in sf_geom.fragments:
        if frag.mat_id not in slots:
            slots[frag.mat_id] = len(slots)
            mesh.materials.append(materials[frag.mat_id])
        for triangle in sf_geom.fragment_triangles(frag):
            if len(set(triangle)) < 3:
                degenerate += 1
                continue
            corners = []
            for index in triangle:
                if index not in shared:
                    shared[index] = new_vertex(index)
                    owner[index] = frag
                corners.append(shared[index])
            try:
                face = b_mesh.faces.new(corners)
            except ValueError:
                face = b_mesh.faces.new([new_vertex(index) for index in triangle])
                copied += 1
            face.material_index = slots[frag.mat_id]
            face.smooth = True
            for loop, index in zip(face.loops, triangle):
                loop[uv_layer].uv = sf_geom.vertices[index].tex_uv

    b_mesh.to_mesh(mesh)
    b_mesh.free()
    if copied or degenerate:
        print(f"Two-sided triangles kept with their own corners: {copied}; triangles with a repeated corner left out: {degenerate}")

    # An animated mesh's other frames, as shape keys (Frame 1 is the mesh itself)
    if sf_geom.frames:
        obj.shape_key_add(name="Frame 1", from_mix=False)
        for number, frame in enumerate(sf_geom.frames, start=2):
            key = obj.shape_key_add(name=f"Frame {number}", from_mix=False)
            for vertex_id, index in enumerate(file_index):
                key.data[vertex_id].co = frame[index].pos
        print(f"Vertex animation: {len(sf_geom.frames) + 1} frames, as shape keys")

    # The file's normals
    try:
        normals = [Vector(sf_geom.vertices[index].normal).normalized() for index in file_index]
        mesh.normals_split_custom_set_from_vertices(normals)
    except Exception as e:
        print(f"Warning: the file's normals could not be set: {e}")

    bpy.context.collection.objects.link(obj)
    if root:
        obj.parent = root

        # Weights: each vertex's bones through its fragment's remap (a slot the fragment leaves unused,
        # 255, and a weight of 0 are skipped)
        groups = {}
        for vertex_id, index in enumerate(file_index):
            sf_vertex = sf_geom.vertices[index]
            frag = owner[index]
            for i in range(frag.vertex_bones):
                local_bone_id = sf_vertex.bones[i]
                weight = sf_vertex.weights[i]
                if weight <= 0 or local_bone_id >= len(frag.bone_remap):
                    continue
                bone_id = frag.bone_remap[local_bone_id]
                if bone_id >= len(sf_geom.bones):
                    continue
                bone_name = sf_geom.bones[bone_id].name
                if bone_name not in groups:
                    groups[bone_name] = obj.vertex_groups.new(name=bone_name)
                groups[bone_name].add([vertex_id], weight, "REPLACE")

        modifier = obj.modifiers.new(type="ARMATURE", name="Armature")
        modifier.object = root
        modifier.use_bone_envelopes = False
    else:
        obj.matrix_world = to_blender
        if as_shown:
            obj[OBJECT_AS_SHOWN] = True
        rest = VMSP_BLOCK.sub("", vmsp_whole).strip()
        if rest:
            obj[MODEL_VMSP_REST] = rest

    print("\n" + "=" * 70)
    print("IMPORT COMPLETE")
    print("=" * 70)
    print(
        f"Imported {len(sf_geom.fragments)} fragments as one object with {len(slots)} materials "
        f"({len(mesh.vertices)} vertices, {len(mesh.polygons)} triangles)"
    )
    print("\nCheck the console output above for texture loading details.")
    print("If textures failed to load, ensure DDS addon is installed and enabled.")
    print("=" * 70 + "\n")
    return root  # the armature (None for a static model)
