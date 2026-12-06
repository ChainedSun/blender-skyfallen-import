blender-skyfallen-import
========================

Addon for Blender that imports TheEngine's (Skyfallen Entertainment) 3D models. TheEngine is used in games: Dawn of Magick (Bloody Magick, Магия крови), Dawn of Magick 2 (Магия крови 2), Planet Alcatraz (Санитары Подземелий), Planet Alcatraz 2 (Саниатры подземелий 2), Elven Legacy, Fantasy Wars, King's Bounty, Warlock, Warlock 2.

This is a early version of an import script. The script is developed for Blender 2.93 and tested at 3D-models from Planet Alcatraz game (mesh format version 4.4 and 4.5).

For the addon installation copy the `skyfallen_import` directory into your blender addons directory and activate it in the user preferences.

The addon is licensed under the GNU GPL v.3.


### What is imported

1. Meshes
2. Materials (just textures and UV coordinates)
3. Armature and weights of vertices (from BMA files)


### TODO

1. Animations import
2. Support for mesh format versions greater then 4.5
3. Import material parameters


### The Engine's File Formats

1. BMS: Bloody Mesh Static
2. BMA: Bloody Mesh Animated (Skinned)
3. BSA: Bloody Skinned Animation
4. BCA: Bloody Compressed (?) Animation
5. BMT: Bloody Mesh Tiled
6. CMS: Collision Mesh

The prefix 'Bloody' is present for all file formats because of the first engine version was developed for the Dawn of Magick game aka Bloody Magick.


### DoM material panel (`dom_material/`, Blender 4.2 to 5.0)

For the DomRenderer mod of Dawn of Magic 2 (its own renderer draws `.glb` models with `.dmat` materials and `.hlsl` shaders). Sets up a material's game look in Blender and sends the model straight into the game folder.

**Install:** link or copy `dom_material` into Blender's `scripts\addons` folder and enable "DoM material (DomRenderer)" in Preferences > Add-ons. Its preferences: **Game folder** (empty: found by itself; the folder with `dawnofmagic2.exe`) and an **Extra shader folder** (more `.hlsl` files for the shader list; the game itself reads only `mods\DomRenderer\shaders`).

**The panel** (Properties > Material > "DoM material"; tick its header to make the material a DoM material):

- **Shader**: type or pick a name from the list of `.hlsl` files. The shader's `// param` and `// texture` lines become the fields below; the refresh button reads them again after you edit the shader. Switching shaders keeps the values you set (names the new shader does not have are listed as "kept, not in this shader" and not written).
- **Blend** (solid, cutout, alpha, add, multiply), **Cull** (back, none, front), **Pass** and **Depth write** (Auto: they follow the blend and are not written), **Fog** (0..1), **Cutout** (for blend cutout). Each tooltip says what it looks like.
- **Params**: one row per param with its type: a colour picker for `color` (numbers as written, no sRGB conversion), one to four number fields for `float`..`float4`. The arrow button on the right is "use default": pressed, the shader's default is used and nothing is written. Changing a value releases it.
- **Textures**: per texture, a Blender **Image** (written as its file name and copied into `mods\DomRenderer\textures` when it is missing or different there; an image with no file, or in a format the game cannot read, is saved as `.png`) or a **File** (a name in the textures folder or a game texture, `white` / `black` / `grey` / `normal`, or a path anywhere, which is copied in).
- **Read from .dmat**: loads a `.dmat` into the panel (starts at `<material name>.dmat` in the game's materials folder).
- **Write .dmat** / **Write selected** / **Write scene**: writes `mods\DomRenderer\materials\<material name>.dmat` for this material, or for every DoM material on the selected objects / in the scene. The file starts with a header (written by the panel, a check number, where to read about each setting) and gives each line a short note (what the blend does, each param's type and shader default).
- A `.dmat` that the panel did not write, or that was edited by hand after it wrote it, is **never replaced silently**: Blender asks first, and "Keep a .bak and write" keeps the old one as `<name>.dmat.bak` (`.2.bak`, ... when that exists); "Leave them" skips it.
- **Viewport preview**: a few nodes that roughly show the look (the colour param times the texture; lit for solid / cutout / alpha, emission for add, a tinted see-through for multiply; back faces hidden for cull back). The material's other nodes stay; only the Material Output's link moves. Animated noise, rims and scrolling show only in the game.
- **Model** + **Export to game** (also File > Export > "DoM model for the own renderer (.glb)"): the selection (with the armatures that move it) or every visible object goes to `mods\DomRenderer\models\<model>.glb` with Blender's glTF exporter, and the `.dmat` of its DoM materials is written first. The game reads changed files again within a second; show the model from Lua with `local x, y, z = Renderer.PlayerPosition()  World.ShowModel("<model>", x + 4, y, z)`.

The glTF settings (options of Blender's `bpy.ops.export_scene.gltf`, chosen for the mod's loader; `dom_material/export.py` says why each): GLB, +Y up, modifiers applied, UVs, normals, tangents, the active colour attribute as vertex colour, materials by name, no images inside the file, skins and animations on, shape keys off (the loader cannot read sparse accessors), no cameras or lights, no Draco compression.
