# blender-skyfallen-import: Dawn of Magic 2 models and animations in Blender

Blender 5.0 add-ons that bring Dawn of Magic 2 models and animations into Blender and write them back in the game's formats. They serve the game mod in `I:\Development\VisualStudio\repos\D3D9` (its own CLAUDE.md; the file formats are explained in its `PLANNING.md`, section "Model formats").

Branch `dom`. `skyfallen_import/` is the original upstream add-on (Blender 2.93), kept unchanged.

## The three add-ons

- **`DOM_model_importer_and_exporter/`**: File > Import of `.bms` (static) and `.bma` (skinned) models, every version 4.2 to 4.8. The import's "Animations" box (on by default) also loads the model's `.bsa` files. File > Export:
  - **"DoM Model (.bms / .bma + .bsa)"** (`export_dom.py`, the main one): nothing needs selecting. Meshes an armature moves become a `.bma` 4.5 + `.vmsp` + every action as `<model>_<action>.bsa` (`export_model.py`); meshes no armature moves become a static `.bms` 4.4 + `.vmsp` (`export_geometry.export_static`). Options: "Selected only" (off: every visible mesh and armature), "Export as one model" (on: all into the named file, one armature at most and no mixing; off: one file per armature / plain mesh, named after the object), "Animations" (on).
  - The two older entries ("... selected meshes", "... selected armature") work on the selection; kept for files and scripts made with them.
  - `skyfallen.py` reads the files, `import_geometry.py` builds the Blender objects, `export_model.py` writes skinned models.
  - Materials and their `.vmsp` blocks are matched by name, case-insensitively (the `.bma` writes `BODY01`, the `.vmsp` `body01`; a name used twice, as the heroes' Light wing glow layer `LWING12`, takes the blocks in order). The four main characters (one model each, 264+ materials, 12 schools' looks per body part) are laid out one look per object by `I:\Development\DOM-Models\heroes\make_hero_blends.py`.
  - **"DoM Building"** (3D view, side bar, tab "DoM"; also File > Export): a collection becomes a building of the game. `building.py` (collection to `.bld`, `.bms`, `.vmsp`, `collision_<model>.cms`, pictures; floor / wall / roof; stairs as ramps; storeys, one `.bld` per storey so that what is above the player is hidden; mistakes as `BuildingError` / warnings in plain words), `building_ways.py` (walk points), `building_panel.py` (panel, the user's guide, menu), `building_example.py` (a two-storey test house), `dds.py`, `cms.py` (collision files: format notes at its top; runs without Blender: `python cms.py check|rebuild|show`). What the game does with it all: DOM-SecondDawn's `Notes/maps.md` section 14, `PLANNING.md` "Buildings from Blender, session 1".
  - **Left and right:** the game's space mirrors Blender's. The "DoM Model" export only turns (`game_from_world`): right for models that came from the game, but one made in Blender comes out mirrored and lit inside out. "DoM Building" uses `game_as_seen` and is right for things made in Blender; game pieces for it are imported with "For a building" (`as_shown`).
  - Static models keep their `.vmsp` whole (`dom_vmsp_block` on materials, `dom_vmsp_rest` on the object).
- **`dom_anim_import/`**: imports `.bsa` animations (many files at once) and writes `.bsa` (`write_bsa`). Its "Armature" choice defaults to "(match by name)": each file goes to the armature whose model name it starts with (`zoltar_attack01.bsa` -> the `zoltar_stay.bma` armature, longest name wins, same bone count), else to the selected armature when its bones fit; or every file onto one armature picked by hand. Bone counts alone do not tell skeletons apart (gorilla and zoltar both have 22).
- **`dom_material/`**: for the mod's own renderer (DomRenderer: `.glb` models, `.dmat` materials, `.hlsl` shaders; DOM-SecondDawn's `own-materials.h`, `own-shaders.h`, `own-models.h`), not the game's own formats, so a separate add-on. Material Properties > "DoM material": shader (from the game's `mods\DomRenderer\shaders` and an extra folder in the preferences; the game folder is found by itself), blend, cull, pass, depth write, fog, cutout, the shader's `// param` / `// texture` lines as fields ("default" toggle = not written), "Read from .dmat", "Write .dmat" (this material / selection / scene), "Viewport preview", "Export to game" (`.glb` + the `.dmat` of its materials; also File > Export). Settings live in `material.dom`. `dmat.py` mirrors the mod's readers without bpy (`own-shaders.cpp ParseDeclarations`, `own-materials-text.h`); keep it in step when the mod's format changes. A `.dmat` the panel did not write, or one edited by hand since (the CRC in its first line no longer matches), is never replaced silently: kept as `.bak`, or left with "Leave them". glTF options: `export.EXPORT_OPTIONS` (why each one: the top of `export.py`).

- **`dom_material` bake and node check** (sub-panels of "DoM material": "Bake patterns", "Node check", "How to bake"; `bake.py`, `nodecheck.py`, `carry.py`, `tile.py`): step 1 of the hybrid in the DOM repo's `RendererNotes/blender-shaders.md`. Bake: per row R G B A pick a node of the material (Noise, Voronoi, Wave ... or a Math / Ramp after it); it is copied into a temporary material on a UV plane, noise and Voronoi get torus coordinates (4D) so they wrap on both axes, Cycles bakes Emit, the rows are packed into `<material>_bake.png`; a colour ramp becomes `<material>_ramp.png` (256 x 1, evaluated exactly). Then `carry.py` fills the chosen shader's params (tornado, effect, glow, lit) from the material's Emission / Principled / Mix Shader / ramp / Layer Weight nodes, and the `.dmat` is written. Wave, Gradient etc. are baked flat and seam (measured: a default wave and a linear gradient do not wrap). Colours are written sRGB-encoded by default. The checker (`nodecheck.analyse`, no bpy) sorts the nodes reaching the output into live / bake / unsupported with slot costs from the research and totals against 48 params, 8 samplers, 512 / 4096 slots. Pictures it wrote carry a PNG text chunk; others are kept as `.bak`. The shipped shaders have no sampler for the ramp picture: only first / middle / last stops reach them. Not built: node-to-HLSL generator, tracks, particles.

All three are linked (junctions) into `%APPDATA%\Blender Foundation\Blender\5.0\scripts\addons`, so Blender always runs the code in this repo (`dom_material` needs its junction made once, then enabling in Preferences > Add-ons).

## How they fit together

- The model importer stores the game's data on what it makes, and the exporter and animation importer read it back: on bones `dom_index` (the bone's place in the file), `dom_rest`, `dom_end`; on materials `dom_texture`, `dom_strings`, `dom_block`; the `.vmsp` text on the armature (`dom_vmsp`). An armature imported before these existed must be imported again.
- `.bsa` bones follow the `.bma` skeleton order, not Blender's tree order.
- Game conventions both exporters match (measured on zoltar and 23 static models): normals stored turned (−N) with 0xFF in the top byte; S = −bitangent, T = tangent (`export_geometry.write_normal_and_tangents`, shared); triangles in Blender's corner order; V flipped; skinned positions ×512 per vertex; static positions `(v + 1) × scale / 2 + 0.5` with scale 512 (or header bit 29 + a float when the model is too big), fourth short 0; ≤16 bones per fragment.
- Blender 5.0: actions are "slotted" (set `action_slot` when assigning an action), and actions with no users are dropped on save (imported actions get a fake user).

## Testing

- Headless, with scripts kept in the scratchpad, never in this repo:
  `"D:\Program Files\Blender Foundation\Blender 5.0\blender.exe" -b --factory-startup --python <script.py> -- <args>`
  The script adds this repo to `sys.path`, imports and `register()`s both add-ons.
- Buildings: `bpy.ops.dom.example_house()` then `bpy.ops.export_scene.dom_building(directory=...)`; the test in the game is DOM-SecondDawn's `Tools/levels/make_house_test.py` with `Tools/game/scripts/p22_house.txt`.
- Game files to test with: extract them with `D3D9\Tools\bm-extract\bmextract.py`. Proven references: a zoltar round trip (skeleton, materials, vertices, all 31 animations identical) and a Blender-made rig with more than 16 bones.
- In the game: put the exported `.bma`, `.vmsp` and `.bsa` files in a test folder under `<game>\mods\LooseFiles` (a loose `.bsa` plays instead of the game's `.bca`), test through the D3D9 command channel under that repo's rules, then delete the test folder.

## Rules

- Commit only when the user asks; never push. End messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **`PROJECT_CONTEXT.md` and `zoltar_attack01.txt` are the user's** (untracked): never commit, edit or delete them.
- Line endings: files in `DOM_model_importer_and_exporter/` are CRLF; `dom_anim_import/__init__.py` is LF.
- Present options and a recommendation, then stop; build only on an explicit go-ahead. Plain words when explaining.
