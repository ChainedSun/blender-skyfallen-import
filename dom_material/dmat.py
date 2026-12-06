"""The game mod's text formats, without Blender: shader declarations and .dmat material files.

Mirrors the DomRenderer mod (repo DOM-SecondDawn):
  - own-shaders.cpp ParseDeclarations: the "// param" and "// texture" comment lines of a .hlsl file;
  - own-materials-text.h Parse / CheckAgainstShader: the .dmat reader and its checks against the shader.
Kept free of bpy so it can be tested with plain Python too.

A .dmat (mods\\DomRenderer\\materials\\<material name>.dmat), one setting per line, # starts a comment:
    shader      = effect                  a file in mods\\DomRenderer\\shaders
    pass        = solid | seethrough      default: follows the blend
    blend       = solid | cutout | alpha | add | multiply
    cull        = back | none | front     default back
    depth_write = on | off                default: follows the blend
    fog         = 0..1                    default 1
    cutout      = 0..1                    default 0.5
    param   <name> = <1 to 4 numbers>
    texture <name> = <file>
"""
import os
import re
import zlib

PARAM_TYPES = ("float", "float2", "float3", "float4", "color")
PARAM_WIDTH = {"float": 1, "float2": 2, "float3": 3, "float4": 4, "color": 4}
BLENDS = ("solid", "cutout", "alpha", "add", "multiply")
CULLS = ("back", "none", "front")
BUILT_IN_TEXTURES = ("white", "black", "grey", "normal")
TEXTURE_EXTENSIONS = (".png", ".tga", ".dds", ".jpg", ".jpeg", ".bmp")

# The first line of every file this add-on writes. "check" is a CRC of the rest of the file: when it no longer
# matches, the file was edited by hand after Blender wrote it, and is treated like a file Blender did not write.
MARKER = "# Written by Blender's DoM material panel"
_CHECK_RE = re.compile(r"\bcheck ([0-9a-f]{8})\s*$")


# ---------------------------------------------------------------------------------------------------------
# Shader declarations
# ---------------------------------------------------------------------------------------------------------
class ShaderParam:
    def __init__(self, name, type, defaults, register):
        self.name = name
        self.type = type                    # one of PARAM_TYPES
        self.defaults = defaults            # 4 floats (unused ones 0; a colour's missing alpha 1)
        self.register = register            # c16..c63

    @property
    def width(self):
        return PARAM_WIDTH[self.type]


class ShaderTexture:
    def __init__(self, name, sampler, default):
        self.name = name
        self.sampler = sampler              # 0..7
        self.default = default              # white / black / grey / normal / a file name


class ShaderInfo:
    def __init__(self, name, path):
        self.name = name
        self.path = path
        self.params = []
        self.textures = []
        self.error = ""                     # the first bad declaration line (the game then does not compile it)

    def param(self, name):
        return next((p for p in self.params if p.name == name), None)

    def texture(self, name):
        return next((t for t in self.textures if t.name == name), None)


def parse_shader_text(name, text, path=""):
    """The // param and // texture lines of a shader, as the game reads them (own-shaders.cpp ParseDeclarations)."""
    info = ShaderInfo(name, path)
    register = 16
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.lstrip(" \t")
        if not stripped.startswith("//"):
            continue
        words = stripped[2:].split()
        if not words:
            continue
        kind = words[0].lower()
        if kind == "param":
            if len(words) < 3:
                info.error = f"line {number}: a // param line needs a name and a type"
                break
            pname, ptype = words[1], words[2].lower()
            if ptype not in PARAM_TYPES:
                info.error = f"line {number}: param {pname} has an unknown type '{ptype}'"
                break
            width = PARAM_WIDTH[ptype]
            defaults = [0.0, 0.0, 0.0, 0.0]
            given = 0
            bad = False
            for word in words[3:3 + width]:
                value = _leading_float(word)
                if value is None:
                    info.error = f"line {number}: param {pname}: '{word}' is not a number"
                    bad = True
                    break
                defaults[given] = value
                given += 1
            if bad:
                break
            if ptype == "color" and given < 4:
                defaults[3] = 1.0
            if info.param(pname):
                info.error = f"line {number}: param {pname} is declared twice"
                break
            if register > 63:
                info.error = f"line {number}: too many params (at most 48: c16..c63)"
                break
            info.params.append(ShaderParam(pname, ptype, defaults, register))
            register += 1
        elif kind == "texture":
            if len(words) < 3:
                info.error = f"line {number}: a // texture line needs a name and a sampler (s0..s7)"
                break
            tname, slot = words[1], words[2].lower()
            if len(slot) != 2 or slot[0] != "s" or slot[1] not in "01234567":
                info.error = f"line {number}: texture {tname}: the sampler must be s0..s7, not '{slot}'"
                break
            sampler = int(slot[1])
            default = words[3] if len(words) > 3 else "white"
            if any(t.name == tname or t.sampler == sampler for t in info.textures):
                info.error = f"line {number}: texture {tname}: the name or sampler s{sampler} is already used"
                break
            info.textures.append(ShaderTexture(tname, sampler, default))
    return info


def _leading_float(word):
    """strtof: a number at the start of the word (the game takes "1," as 1). None when there is none."""
    match = re.match(r"\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", word)
    if not match:
        return None
    return float(match.group(0))


_shader_cache = {}


def read_shader(path):
    """A shader file's declarations, cached by the file's time and size. None when it cannot be read."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = (os.path.normcase(os.path.abspath(path)), stat.st_mtime_ns, stat.st_size)
    cached = _shader_cache.get(key[0])
    if cached and cached[0] == key:
        return cached[1]
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as file:
            text = file.read()
    except OSError:
        return None
    info = parse_shader_text(os.path.splitext(os.path.basename(path))[0], text, path)
    _shader_cache[key[0]] = (key, info)
    return info


def list_shaders(folders):
    """{name: path} of every .hlsl in the folders; the first folder that has a name wins."""
    found = {}
    for folder in folders:
        if not folder or not os.path.isdir(folder):
            continue
        for entry in sorted(os.listdir(folder)):
            stem, ext = os.path.splitext(entry)
            if ext.lower() == ".hlsl" and stem.lower() not in {n.lower() for n in found}:
                found[stem] = os.path.join(folder, entry)
    return found


def find_shader(name, folders):
    """The path of shader <name>.hlsl in the folders (case does not matter, as on Windows), or ""."""
    low = name.lower()
    for stem, path in list_shaders(folders).items():
        if stem.lower() == low:
            return path
    return ""


# ---------------------------------------------------------------------------------------------------------
# Reading a .dmat (own-materials-text.h Parse)
# ---------------------------------------------------------------------------------------------------------
class Material:
    def __init__(self, name=""):
        self.name = name
        self.shader = "lit"
        self.shader_given = False
        self.blend = "solid"
        self.pass_ = None                   # None = not written (follows the blend); "solid" / "seethrough"
        self.cull = "back"
        self.depth_write = None             # None = not written (follows the blend); True / False
        self.fog = 1.0
        self.cutout = 0.5
        self.cutout_given = False
        self.params = {}                    # name -> list of the numbers written (1..4)
        self.textures = {}                  # name -> file
        self.param_line = {}
        self.texture_line = {}
        self.shader_line = 0
        self.problems = []                  # "line 7: ..."
        self.valid = 0
        self.content = 0

    def effective_pass(self):
        if self.pass_:
            return self.pass_
        return "solid" if self.blend in ("solid", "cutout") else "seethrough"

    def effective_depth_write(self):
        if self.depth_write is not None:
            return self.depth_write
        return self.blend in ("solid", "cutout")


def parse_dmat(name, text):
    m = Material(name)
    seen = set()
    if text.startswith("\ufeff"):
        text = text[1:]
    for number, raw in enumerate(text.splitlines(), 1):
        content = raw.split("#", 1)[0].strip()
        if not content:
            continue
        m.content += 1

        def problem(what):
            m.problems.append(f"line {number}: {what}")

        if "=" not in content:
            problem(f"'{content}' is not 'setting = value'")
            continue
        left, value = content.split("=", 1)
        words = left.split()
        value = value.strip()
        if not words:
            problem("nothing before '='")
            continue
        key = words[0].lower()
        if key in ("param", "texture"):
            if len(words) != 2 or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", words[1]):
                problem(f"{key} needs a name")
                continue
            pname = words[1]
            if key == "param":
                numbers = _parse_numbers(value)
                if numbers is None:
                    problem(f"param '{pname}': '{value}' is not a list of numbers")
                    continue
                if not 1 <= len(numbers) <= 4:
                    problem(f"param '{pname}' needs 1 to 4 numbers, has {len(numbers)}")
                    continue
                if pname in m.params:
                    problem(f"param '{pname}' is set twice (the last one counts)")
                m.params[pname] = numbers
                m.param_line[pname] = number
            else:
                if not value:
                    problem(f"texture '{pname}' has no file name")
                    continue
                if ".." in value or ":" in value or value[0] in "/\\":
                    problem(f"texture '{pname}': '{value}' is not a plain file name")
                    continue
                if pname in m.textures:
                    problem(f"texture '{pname}' is set twice (the last one counts)")
                m.textures[pname] = value
                m.texture_line[pname] = number
            m.valid += 1
            continue
        if len(words) != 1 or key not in ("shader", "pass", "blend", "cull", "depth_write", "fog", "cutout"):
            problem(f"unknown setting '{left.strip()}'")
            continue
        if key in seen:
            problem(f"'{key}' is set twice (the last one counts)")
        seen.add(key)
        v = value.lower()
        ok = True
        if key == "shader":
            if value and re.fullmatch(r"[A-Za-z0-9_.\-]+", value):
                m.shader, m.shader_given, m.shader_line = value, True, number
            else:
                problem(f"shader '{value}' is not a shader name")
                ok = False
        elif key == "pass":
            if v == "solid":
                m.pass_ = "solid"
            elif v in ("seethrough", "see-through", "see_through"):
                m.pass_ = "seethrough"
            else:
                problem(f"pass '{value}' is not one of solid, seethrough")
                ok = False
        elif key == "blend":
            if v in BLENDS:
                m.blend = v
            else:
                problem(f"blend '{value}' is not one of solid, cutout, alpha, add, multiply")
                ok = False
        elif key == "cull":
            if v in CULLS:
                m.cull = v
            else:
                problem(f"cull '{value}' is not one of back, none, front")
                ok = False
        elif key == "depth_write":
            if v in ("on", "1", "yes", "true"):
                m.depth_write = True
            elif v in ("off", "0", "no", "false"):
                m.depth_write = False
            else:
                problem(f"depth_write '{value}' is not on or off")
                ok = False
        else:
            numbers = _parse_numbers(value)
            if numbers is None or len(numbers) != 1:
                problem(f"{key} '{value}' is not one number")
                ok = False
            elif not 0.0 <= numbers[0] <= 1.0:
                problem(f"{key} {value} is outside 0..1")
                ok = False
            elif key == "fog":
                m.fog = numbers[0]
            else:
                m.cutout, m.cutout_given = numbers[0], True
        if ok:
            m.valid += 1
    if m.content and not m.valid:
        m.problems.append("nothing in the file was understood: the game uses the default material")
    return m


def _parse_numbers(text):
    numbers = []
    for piece in text.replace(",", " ").split():
        try:
            number = float(piece)
        except ValueError:
            return None
        if number != number:
            return None
        numbers.append(number)
    return numbers


def read_dmat(path):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as file:
        text = file.read()
    return parse_dmat(os.path.splitext(os.path.basename(path))[0], text)


def check_against_shader(material, shader):
    """The game's checks against the shader (own-materials-text.h CheckAgainstShader). shader: ShaderInfo or None
    (no such file)."""
    found = []
    at = f"line {material.shader_line}: " if material.shader_line else ""
    if shader is None:
        return [f"{at}shader '{material.shader}' has no file {material.shader}.hlsl in the shaders folder"]
    declared_params = ", ".join(p.name for p in shader.params) or "none"
    declared_textures = ", ".join(t.name for t in shader.textures) or "none"
    for name, numbers in material.params.items():
        where = f"line {material.param_line[name]}: " if name in material.param_line else ""
        p = shader.param(name)
        if not p:
            found.append(f"{where}param '{name}' is not declared by shader '{material.shader}' (it declares: "
                         f"{declared_params})")
        elif len(numbers) > p.width:
            found.append(f"{where}param '{name}' has {len(numbers)} numbers, the shader's is {p.width} wide")
    for name in material.textures:
        if not shader.texture(name):
            where = f"line {material.texture_line[name]}: " if name in material.texture_line else ""
            found.append(f"{where}texture '{name}' is not declared by shader '{material.shader}' (it declares: "
                         f"{declared_textures})")
    return found


# ---------------------------------------------------------------------------------------------------------
# Writing a .dmat
# ---------------------------------------------------------------------------------------------------------
BLEND_NOTES = {
    "solid": "opaque: nothing mixes",
    "cutout": "opaque, pixels with alpha below 'cutout' are not drawn",
    "alpha": "see-through by the alpha (0 invisible, 1 solid)",
    "add": "adds its light: only ever brighter, black is invisible",
    "multiply": "multiplies the screen by its colour: only ever darker",
}
CULL_NOTES = {"back": "the back of each triangle is not drawn", "none": "both sides show",
              "front": "the front is not drawn (the inside of a dome)"}


def format_number(value):
    """Short, exact enough for a float32: 0.6000000238 -> 0.6, 2.0 -> 2."""
    text = f"{value:.6g}"
    if text in ("-0", "-0.0"):
        text = "0"
    return text


def format_numbers(values):
    return " ".join(format_number(v) for v in values)


def dmat_text(spec, source=""):
    """The text of a .dmat (lines without line ends). spec: a dict
        name, shader, blend, pass (None = auto), cull, depth_write (None = auto), fog, cutout (None = not written),
        params: [(name, type, [numbers], [shader defaults])], textures: [(name, sampler, file, shader default)],
        shader_file: where the shader was found ("" = not found)
    source: where it came from (the .blend), for the header."""
    name, shader = spec["name"], spec["shader"]
    lines = [
        f"# {name}.dmat: a material for the DomRenderer mod's own renderer. Edit it in Blender (Material",
        "# Properties > DoM material) and write it again there: a hand edit here is kept as a .bak the next time.",
    ]
    if source:
        lines.append(f"# From material \"{name}\" in {source}.")
    lines += [
        "#",
        f"# The rules for every setting are at the top of example.dmat; what each param of the shader does is at the top",
        f"# of mods\\DomRenderer\\shaders\\{shader}.hlsl. Params not written here keep the shader's default. Save while",
        "# the game runs: the change shows within a second.",
        "# " + "-" * 110,
    ]
    rows = [("shader", shader, "")]
    rows.append(("blend", spec["blend"], BLEND_NOTES[spec["blend"]]))
    if spec.get("pass"):
        rows.append(("pass", spec["pass"], "which drawing round: solid, or seethrough (sorted, after the solid)"))
    rows.append(("cull", spec["cull"], CULL_NOTES[spec["cull"]]))
    if spec.get("depth_write") is not None:
        rows.append(("depth_write", "on" if spec["depth_write"] else "off", "hides what is drawn behind it later"
                     if spec["depth_write"] else "hides nothing behind it"))
    rows.append(("fog", format_number(spec["fog"]), "how much of the level's fog it takes (0..1)"))
    if spec.get("cutout") is not None:
        rows.append(("cutout", format_number(spec["cutout"]), "alpha below this is not drawn (blend cutout)"))
    for key, value, note in rows:
        lines.append(_with_note(f"{key:<11} = {value}", note))
    params = spec.get("params", [])
    if params:
        lines.append("")
        width = max(len(p[0]) for p in params)
        for pname, ptype, numbers, defaults in params:
            note = f"{ptype}, shader default {format_numbers(defaults[:PARAM_WIDTH[ptype]])}"
            lines.append(_with_note(f"param {pname:<{width}} = {format_numbers(numbers)}", note))
    textures = spec.get("textures", [])
    if textures:
        lines.append("")
        width = max(len(t[0]) for t in textures)
        for tname, sampler, file, default in textures:
            lines.append(_with_note(f"texture {tname:<{width}} = {file}", f"s{sampler}, shader default {default}"))
    return lines


def _with_note(text, note):
    return f"{text:<34}  # {note}" if note else text


def body_check(lines):
    """The CRC of the lines after the marker, line ends ignored."""
    return "%08x" % (zlib.crc32("\n".join(line.rstrip() for line in lines).encode("utf-8")) & 0xFFFFFFFF)


def file_text(lines):
    """The whole file: the marker line with the check, then the lines; CRLF (as the mod writes its files, for
    Notepad)."""
    return "\r\n".join([f"{MARKER}, check {body_check(lines)}"] + lines) + "\r\n"


def written_by_panel(path):
    """True when the file was written by this panel and not edited since (its check still matches)."""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as file:
            text = file.read()
    except OSError:
        return False
    lines = text.splitlines()
    if not lines or not lines[0].startswith(MARKER):
        return False
    match = _CHECK_RE.search(lines[0])
    if not match:
        return False
    body = lines[1:]
    while body and not body[-1].strip():
        body.pop()
    return match.group(1) == body_check(body)


def backup_path(path):
    """<file>.bak, or <file>.2.bak, .3.bak ... when that is taken (an older backup is never replaced)."""
    candidate = path + ".bak"
    number = 2
    while os.path.exists(candidate):
        candidate = f"{path}.{number}.bak"
        number += 1
    return candidate


def write_atomic(path, data):
    """Writes through a temporary file and a rename, so the game (which reloads changed files) never reads half."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    temp = path + ".writing"
    mode = "wb" if isinstance(data, (bytes, bytearray)) else "w"
    with open(temp, mode, **({} if mode == "wb" else {"encoding": "utf-8", "newline": ""})) as file:
        file.write(data)
    os.replace(temp, path)


def safe_name(name):
    """A material or model name the game accepts as a file name (own-materials.cpp SafeName)."""
    return bool(name) and not re.search(r'[\\/:*?"<>|]', name) and ".." not in name
