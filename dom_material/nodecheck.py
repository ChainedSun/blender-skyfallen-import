"""The node checker: what a material's nodes would cost in the game's own renderer, without Blender.

It walks a node tree backwards from the Material Output (the nodes that really reach the output; the rest are
reported as "not connected") and sorts every node into
  live         becomes shader code (cheap: a few slots, tunable and animated in the game),
  bake         is expensive as code (noise, Voronoi ...): baked into a picture it costs one texture fetch,
  unsupported  has no route in the renderer (glass, volumes, subsurface ...); the note says what to use instead.
The numbers come from the research "Blender shaders and effects in the game" (RendererNotes\\blender-shaders.md of the
DOM: Second Dawn repo): section 2.2 (measured: fxc ps_3_0 slots) and section 4.1 (the route table); a number marked
"estimate" there is an estimate here. A slot is one pixel-shader instruction slot; the loader allows 48 params
(registers c16..c63) and 8 samplers.

The tree is read through plain attributes (bl_idname, inputs, links ...), so tests can use stand-in objects.
"""
LIVE, BAKE, UNSUPPORTED = "live", "bake", "unsupported"

MAX_PARAMS = 48                     # c16..c63 (own-shaders.cpp)
MAX_SAMPLERS = 8                    # s0..s7 (the loader's own limit; ps_3_0 has 16)
SLOTS_EVERYWHERE = 512              # what every ps_3_0 card must take
SLOTS_THIS_PC = 4096                # the RTX 2060's MaxPixelShader30InstructionSlots (a weaker card may stop earlier)
FETCH_SLOTS = 3                     # one texture fetch

# Noise: Perlin-type gradient noise per octave (measured 134; Detail 2 = 3 octaves = 406).
NOISE_PER_OCTAVE = 134
# Voronoi by (dimensions, feature): measured 2D F1 145, 3D F1 365, 3D F1+F2 423, 3D smooth 526, 3D edge 1064; the
# 1D and 4D numbers are estimates.
VORONOI = {("1D", "F1"): 40, ("2D", "F1"): 145, ("3D", "F1"): 365, ("4D", "F1"): 1000,
           ("2D", "F2"): 160, ("3D", "F2"): 423, ("4D", "F2"): 1100,
           ("2D", "SMOOTH_F1"): 190, ("3D", "SMOOTH_F1"): 526, ("4D", "SMOOTH_F1"): 1400,
           ("2D", "DISTANCE_TO_EDGE"): 330, ("3D", "DISTANCE_TO_EDGE"): 1064, ("4D", "DISTANCE_TO_EDGE"): 2800,
           ("2D", "N_SPHERE_RADIUS"): 160, ("3D", "N_SPHERE_RADIUS"): 365, ("4D", "N_SPHERE_RADIUS"): 1000}

# bl_idname -> (slots, note) for nodes that are always live. Slots are measured where the research has a number
# and small estimates (a few instructions per operation) elsewhere.
FREE = {
    "ShaderNodeTexCoord": "UV and Object are vertex data; Generated needs the model's bounds as a param; Window is not available yet",
    "ShaderNodeUVMap": "the model's UV set",
    "ShaderNodeValue": "a number: a param",
    "ShaderNodeRGB": "a colour: a param",
    "ShaderNodeSeparateXYZ": "", "ShaderNodeCombineXYZ": "", "ShaderNodeSeparateColor": "", "ShaderNodeCombineColor": "",
    "ShaderNodeSeparateRGB": "", "ShaderNodeCombineRGB": "", "ShaderNodeSeparateHSV": "", "ShaderNodeCombineHSV": "",
    "ShaderNodeVertexColor": "the model's vertex colour (COLOR_0)",
    "ShaderNodeColorAttribute": "the model's vertex colour (COLOR_0)",
    "ShaderNodeOutputMaterial": "", "ShaderNodeBsdfTransparent": "becomes the .dmat blend (alpha / add)",
    "ShaderNodeEmission": "colour x strength: the glow colour and Intensity of the shader",
    "ShaderNodeMixShader": "Mix(Transparent, X) = blend alpha with the factor as alpha",
    "ShaderNodeAddShader": "Add(Emission, Transparent) = blend add",
    "ShaderNodeLightPath": "has no meaning here: a constant",
    "ShaderNodeHoldout": "",
}
CHEAP = {   # bl_idname -> (slots, note)
    "ShaderNodeMapping": (2, "location / rotation / scale become params"),
    "ShaderNodeNewGeometry": (1, "position, normal, incoming: vertex data"),
    "ShaderNodeObjectInfo": (1, "location / random: the object's seed"),
    "ShaderNodeAttribute": (1, "only COLOR_0 and the UV sets are exported"),
    "ShaderNodeClamp": (2, ""), "ShaderNodeInvert": (1, ""), "ShaderNodeGamma": (3, ""),
    "ShaderNodeBrightContrast": (4, ""), "ShaderNodeHueSaturation": (12, ""), "ShaderNodeRGBToBW": (1, ""),
    "ShaderNodeMapRange": (4, ""), "ShaderNodeNormal": (3, ""), "ShaderNodeVectorRotate": (8, ""),
    "ShaderNodeVectorTransform": (4, ""), "ShaderNodeShaderToRGB": (1, ""), "ShaderNodeCameraData": (2, ""),
    "ShaderNodeFresnel": (19, "Schlick-type term of the IOR (measured 19)"),
    "ShaderNodeLayerWeight": (19, "Facing / Fresnel: becomes the rim (measured 19)"),
    "ShaderNodeTexGradient": (6, "closed form on the coordinate"),
    "ShaderNodeTexChecker": (8, "closed form (estimate)"),
    "ShaderNodeTexMagic": (30, "trig loops (estimate)"),
    "ShaderNodeTexBrick": (25, "offsets and squash need care (estimate)"),
    "ShaderNodeTexWhiteNoise": (10, "a hash: the pattern differs from Blender's (estimate)"),
    "ShaderNodeNormalMap": (12, "reads a tangent-space normal map picture"),
    "ShaderNodeBsdfDiffuse": (5, "like the lit shader"),
    "ShaderNodeBsdfToon": (8, "a stepped light, like the tornado's Shade"),
    "ShaderNodeBsdfTranslucent": (5, "approximated as diffuse"),
    "ShaderNodeBsdfGlossy": (12, "approximated by the lit shader's Specular (no reflections)"),
    "ShaderNodeBsdfPrincipled": (20, "base colour, roughness, alpha, emission carry over; metallic / IOR are rough approximations"),
    "ShaderNodeBsdfSheen": (8, "approximated as diffuse"),
    "ShaderNodeLightFalloff": (1, "a constant"),
}
UNSUPPORTED_NODES = {   # bl_idname -> what to do instead
    "ShaderNodeBsdfGlass": "no scene capture for our models: fake it with alpha + a rim",
    "ShaderNodeBsdfRefraction": "no refraction: fake it with alpha + a rim",
    "ShaderNodeSubsurfaceScattering": "no subsurface: use a diffuse colour",
    "ShaderNodeVolumePrincipled": "no volumes: use two or three nested shells (what the tornado does)",
    "ShaderNodeVolumeScatter": "no volumes: use nested shells",
    "ShaderNodeVolumeAbsorption": "no volumes: use nested shells",
    "ShaderNodeVolumeCoefficients": "no volumes: use nested shells",
    "ShaderNodeBsdfHair": "no hair", "ShaderNodeBsdfHairPrincipled": "no hair",
    "ShaderNodeBsdfRayPortal": "no portals",
    "ShaderNodeDisplacement": "displacement is not in the loader: model the shape or bake a normal map",
    "ShaderNodeVectorDisplacement": "displacement is not in the loader: model the shape or bake a normal map",
    "ShaderNodeAmbientOcclusion": "a Cycles feature: bake the AO into a picture or the vertex colour by hand",
    "ShaderNodeBevel": "a Cycles feature: bake it by hand (normal map)",
    "ShaderNodeWireframe": "a Cycles feature: bake it by hand",
    "ShaderNodeBump": "bake a normal map from the height pattern by hand (the button does not do normal maps yet)",
    "ShaderNodeTexEnvironment": "not meaningful on a model", "ShaderNodeTexSky": "not meaningful on a model",
    "ShaderNodeTexIES": "not meaningful on a model", "ShaderNodeTexPointDensity": "not meaningful on a model",
    "ShaderNodeScript": "script (OSL) nodes cannot be translated",
    "ShaderNodeBsdfBackground": "world shader: not for a model", "ShaderNodeBackground": "world shader: not for a model",
    "ShaderNodeEeveeSpecular": "use Principled",
    "ShaderNodeParticleInfo": "the renderer has no particles",
    "ShaderNodeTangent": "not available in the shaders yet",
    "ShaderNodeBlackbody": "a 1D ramp: bake it by hand (the button bakes colour ramps only)",
    "ShaderNodeWavelength": "a 1D ramp: bake it by hand",
    "ShaderNodeRGBCurve": "a curve: bake it into a 256 x 1 picture by hand (the button does ramps only)",
    "ShaderNodeFloatCurve": "a curve: bake it into a 256 x 1 picture by hand (the button does ramps only)",
    "ShaderNodeVectorCurve": "a curve: bake it into a picture by hand",
    "ShaderNodeOutputAOV": "not used", "ShaderNodeOutputLight": "not used", "ShaderNodeOutputWorld": "not used",
    "ShaderNodeOutputLineStyle": "not used",
}
SKIP = ("NodeFrame", "NodeReroute", "NodeGroupInput", "NodeGroupOutput")

# Nodes the Bake button can turn into a picture channel.
BAKEABLE = {"ShaderNodeTexNoise", "ShaderNodeTexVoronoi", "ShaderNodeTexWave", "ShaderNodeTexGradient",
            "ShaderNodeTexMagic", "ShaderNodeTexChecker", "ShaderNodeTexBrick", "ShaderNodeTexWhiteNoise",
            "ShaderNodeValToRGB", "ShaderNodeMath", "ShaderNodeVectorMath", "ShaderNodeMix", "ShaderNodeMapRange",
            "ShaderNodeClamp", "ShaderNodeInvert", "ShaderNodeSeparateXYZ", "ShaderNodeCombineXYZ",
            "ShaderNodeMixRGB", "ShaderNodeRGBToBW", "ShaderNodeGamma", "ShaderNodeBrightContrast"}
# Patterns (what the button packs into the channels); ramps get their own 256 x 1 picture.
PATTERNS = {"ShaderNodeTexNoise", "ShaderNodeTexVoronoi", "ShaderNodeTexWave", "ShaderNodeTexGradient",
            "ShaderNodeTexMagic", "ShaderNodeTexChecker", "ShaderNodeTexBrick", "ShaderNodeTexWhiteNoise"}
RAMP_LIVE_STOPS = 4                 # up to this many stops: lerps in the shader (17 slots for 8 stops); more: a 1D picture

_MATH_HEAVY = {"SINE", "COSINE", "TANGENT", "ARCSINE", "ARCCOSINE", "ARCTANGENT", "ARCTAN2", "POWER", "LOGARITHM",
               "EXPONENT", "SINH", "COSH", "TANH", "SQRT", "INVERSE_SQRT", "PINGPONG", "WRAP", "SMOOTH_MIN",
               "SMOOTH_MAX", "MODULO", "FLOORED_MODULO", "SNAP"}


class Item:
    """One node of the report."""

    def __init__(self, node, path=""):
        self.name = node.name
        self.label = (getattr(node, "label", "") or node.name)
        self.idname = node.bl_idname
        self.path = path                # "Group name / " when inside a group node
        self.kind = LIVE
        self.slots = 0                  # what it costs in the kind it is sorted into (a bake group's fetch is counted once, below)
        self.live_slots = 0             # what it would cost as live shader code
        self.samplers = 0               # sampler slots of its own (an Image Texture)
        self.registers = 0              # params, estimated
        self.note = ""
        self.button = False             # the Bake button can bake it

    @property
    def title(self):
        return self.path + self.label


class Report:
    def __init__(self):
        self.items = []
        self.unconnected = []           # names of nodes that do not reach the output (not counted)
        self.baked_pictures = 0         # pattern pictures (up to four patterns each)
        self.ramp_pictures = 0
        self.slots = 0
        self.samplers = 0
        self.params = 0
        self.problems = []              # the things over a limit
        self.error = ""

    def count(self, kind):
        return sum(1 for i in self.items if i.kind == kind)


def _input_value(sock):
    return getattr(sock, "default_value", None)


def _linked(sock):
    return bool(getattr(sock, "is_linked", False))


def _unlinked_inputs(node, only=None):
    for sock in node.inputs:
        if _linked(sock) or not getattr(sock, "enabled", True) or getattr(sock, "hide", False):
            continue
        if getattr(sock, "hide_value", False) or not hasattr(sock, "default_value"):
            continue
        if only is not None and sock.name not in only:
            continue
        yield sock


def _registers(node, only=None):
    """Params an unlinked set of inputs needs: a colour is one register, other numbers pack four to a register."""
    floats, colors = 0, 0
    for sock in _unlinked_inputs(node, only):
        kind = getattr(sock, "type", "VALUE")
        if kind == "RGBA":
            colors += 1
        elif kind in ("VECTOR",):
            floats += 3
        elif kind in ("VALUE", "INT", "BOOLEAN"):
            floats += 1
    return colors + -(-floats // 4)


def _value(node, name, default=None):
    sock = node.inputs.get(name) if hasattr(node.inputs, "get") else None
    if sock is None:
        for s in node.inputs:
            if s.name == name:
                sock = s
                break
    if sock is None:
        return default
    if _linked(sock):
        return None                      # not a fixed number
    v = _input_value(sock)
    return default if v is None else v


def classify(node):
    """The Item for one node (kind, slots, note). Group nodes are handled by the walk, not here."""
    item = Item(node)
    t = node.bl_idname
    item.registers = _registers(node)
    if t in FREE:
        item.note = FREE[t]
        if t not in ("ShaderNodeValue", "ShaderNodeRGB", "ShaderNodeEmission", "ShaderNodeMixShader"):
            item.registers = 0
    elif t in CHEAP:
        item.live_slots, item.note = CHEAP[t]
        if t == "ShaderNodeBsdfPrincipled":
            item.registers = _registers(node, only={"Base Color", "Roughness", "Alpha", "Emission Color",
                                                    "Emission Strength", "Metallic"})
    elif t == "ShaderNodeTexImage":
        item.live_slots = FETCH_SLOTS
        item.samplers = 1
        item.registers = 0
        item.note = "a texture fetch; the image goes into the .dmat as a texture"
    elif t == "ShaderNodeMath":
        op = getattr(node, "operation", "ADD")
        item.live_slots = 4 if op in _MATH_HEAVY else 1
    elif t == "ShaderNodeVectorMath":
        op = getattr(node, "operation", "ADD")
        item.live_slots = {"NORMALIZE": 3, "LENGTH": 3, "DISTANCE": 4, "REFLECT": 4, "REFRACT": 8, "CROSS_PRODUCT": 3,
                           "DOT_PRODUCT": 1, "SINE": 3, "COSINE": 3, "TANGENT": 3, "FRACTION": 2, "MODULO": 4,
                           "WRAP": 4, "SNAP": 3}.get(op, 1)
    elif t in ("ShaderNodeMix", "ShaderNodeMixRGB"):
        blend = getattr(node, "blend_type", "MIX")
        item.live_slots = 3 if blend in ("MIX", "ADD", "MULTIPLY", "SUBTRACT") else (14 if blend in (
            "HUE", "SATURATION", "COLOR", "VALUE") else 6)
    elif t == "ShaderNodeValToRGB":
        stops = len(node.color_ramp.elements)
        if stops <= RAMP_LIVE_STOPS:
            item.live_slots = 1 + 2 * stops
            item.note = f"{stops} stops as lerps; the colours become params"
        else:
            item.kind = BAKE
            item.live_slots = 1 + 2 * stops
            item.note = f"{stops} stops: a 256 x 1 picture (exact for any interpolation) instead of {1 + 2 * stops} slots"
            item.button = True
    elif t == "ShaderNodeTexNoise":
        octaves = int(max(0.0, (_value(node, "Detail", 2.0) or 0.0))) + 1 if _value(node, "Detail", 2.0) is not None else 4
        item.live_slots = NOISE_PER_OCTAVE * octaves
        if (_value(node, "Distortion", 0.0) is None) or (_value(node, "Distortion", 0.0) or 0) != 0:
            item.live_slots += 3 * NOISE_PER_OCTAVE
        if getattr(node, "noise_dimensions", "3D") == "4D":
            item.live_slots = int(item.live_slots * 1.4)
        item.kind = BAKE
        item.button = True
        item.note = f"noise, {octaves} octaves: about {item.live_slots} slots as code (Blender's numbers cannot be matched live)"
    elif t == "ShaderNodeTexVoronoi":
        key = (getattr(node, "voronoi_dimensions", "3D"), getattr(node, "feature", "F1"))
        item.live_slots = VORONOI.get(key, VORONOI.get((key[0], "F1"), 365))
        item.kind = BAKE
        item.button = True
        item.note = f"Voronoi {key[0]} {key[1]}: about {item.live_slots} slots as code"
    elif t == "ShaderNodeTexWave":
        distorted = _value(node, "Distortion", 0.0)
        if distorted is None or distorted != 0:
            item.live_slots = 149
            item.kind = BAKE
            item.button = True
            item.note = "wave with distortion (a noise inside): 149 slots as code"
        else:
            item.live_slots = 25
            item.note = "a plain wave is a sine (estimate)"
            item.button = True
    elif t == "ShaderNodeTexGabor":
        item.live_slots = 1500
        item.kind = BAKE
        item.note = "many impulses per cell: not worth live (estimate); the button cannot bake it yet"
    elif t in UNSUPPORTED_NODES:
        item.kind = UNSUPPORTED
        item.note = UNSUPPORTED_NODES[t]
        item.registers = 0
    else:
        item.kind = UNSUPPORTED
        item.note = "not in the checker's table: no known route"
        item.registers = 0
    item.slots = item.live_slots
    if item.kind != LIVE and item.kind != BAKE:
        item.slots = 0
    if t in BAKEABLE:
        item.button = item.button or t in PATTERNS
    return item


def _active_output(nodes):
    outs = [n for n in nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    for n in outs:
        if getattr(n, "is_active_output", False) and getattr(n, "target", "ALL") in ("ALL", "EEVEE"):
            return n
    for n in outs:
        if getattr(n, "is_active_output", False):
            return n
    return outs[0] if outs else None


def _links_to(tree, sock):
    return [l for l in tree.links if l.to_socket == sock and getattr(l, "is_valid", True)
            and not getattr(l, "is_muted", False)]


def _visit(tree, node, from_socket, path, seen, order, frame):
    """Visits a node and everything feeding it. frame = (outer tree, the group node, its path, its frame) while inside
    a group node, so a Group Input can continue outside."""
    t = node.bl_idname
    if t == "NodeGroupInput":
        if frame is not None:
            outer_tree, group_node, outer_path, outer_frame = frame
            outer_in = next((s for s in group_node.inputs if s.identifier == from_socket.identifier), None)
            if outer_in is not None:
                for link in _links_to(outer_tree, outer_in):
                    _visit(outer_tree, link.from_node, link.from_socket, outer_path, seen, order, outer_frame)
        return
    key = (id(tree), path, node.name)
    if key in seen:
        return
    seen.add(key)
    if t == "ShaderNodeGroup":
        inner = getattr(node, "node_tree", None)
        if inner is None:
            return
        order.append((node, path, True))
        out = next((n for n in inner.nodes if n.bl_idname == "NodeGroupOutput" and getattr(n, "is_active_output", True)),
                   None)
        if out is not None:
            for sock in out.inputs:
                for link in _links_to(inner, sock):
                    _visit(inner, link.from_node, link.from_socket, path + node.name + " / ", seen, order,
                           (tree, node, path, frame))
        return
    order.append((node, path, False))
    for sock in node.inputs:
        for link in _links_to(tree, sock):
            _visit(tree, link.from_node, link.from_socket, path, seen, order, frame)


def analyse(tree):
    """The Report for a material's node tree (material.node_tree)."""
    report = Report()
    if tree is None:
        report.error = "the material has no nodes"
        return report
    output = _active_output(tree.nodes)
    if output is None:
        report.error = "no Material Output node"
        return report
    seen, order = set(), []
    _visit(tree, output, None, "", seen, order, None)
    reached = {n.name for n, p, g in order if not p}
    for node, path, is_group in order:
        if node.bl_idname in SKIP or is_group:
            continue
        item = classify(node)
        item.path = path
        report.items.append(item)
    for node in tree.nodes:
        if node.name not in reached and node.bl_idname not in SKIP and node.bl_idname != "ShaderNodeGroup":
            report.unconnected.append(node.name)
    # Totals. Bake nodes cost a shared fetch: up to four patterns per picture, one fetch per picture; a baked ramp is
    # its own picture.
    patterns = [i for i in report.items if i.kind == BAKE and i.idname in PATTERNS]
    ramps = [i for i in report.items if i.kind == BAKE and i.idname == "ShaderNodeValToRGB"]
    others = [i for i in report.items if i.kind == BAKE and i.idname not in PATTERNS and i.idname != "ShaderNodeValToRGB"]
    report.baked_pictures = -(-len(patterns) // 4)
    report.ramp_pictures = len(ramps)
    live_slots = sum(i.live_slots for i in report.items if i.kind == LIVE)
    report.slots = live_slots + FETCH_SLOTS * (report.baked_pictures + report.ramp_pictures) + sum(
        i.live_slots for i in others)
    for i in report.items:
        if i.kind == BAKE:
            i.slots = 0                   # paid by the shared fetch above
        else:
            i.slots = i.live_slots if i.kind == LIVE else 0
    report.samplers = sum(i.samplers for i in report.items if i.kind == LIVE) + report.baked_pictures + \
        report.ramp_pictures
    report.params = sum(i.registers for i in report.items if i.kind == LIVE)
    if report.params > MAX_PARAMS:
        report.problems.append(f"{report.params} params needed, the loader allows {MAX_PARAMS}")
    if report.samplers > MAX_SAMPLERS:
        report.problems.append(f"{report.samplers} textures needed, the loader allows {MAX_SAMPLERS}")
    if report.slots > SLOTS_THIS_PC:
        report.problems.append(f"about {report.slots} slots: more than this PC's card takes ({SLOTS_THIS_PC})")
    elif report.slots > SLOTS_EVERYWHERE:
        report.problems.append(f"about {report.slots} slots: runs here, but over the {SLOTS_EVERYWHERE} every card takes")
    if report.count(UNSUPPORTED):
        report.problems.append(f"{report.count(UNSUPPORTED)} node(s) have no route")
    return report
