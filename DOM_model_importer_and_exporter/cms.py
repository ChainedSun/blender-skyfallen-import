"""Collision files of Dawn of Magic 2 (.cms, the game's "ColMesh_t"): reader, writer, checker.

A collision file is what stops a character and carries it: triangles, sorted into kinds (walls inside,
floors outside, roof ...), each kind with a search tree so that the game finds the few triangles near a
character quickly. The model (.bms) is only drawn; without a .cms one walks through it.

No bpy in here: it also runs as a plain script,
    python cms.py check <file.cms or folder> [...]     reads, writes again, compares, checks the rules
    python cms.py rebuild <in.cms> <out.cms>           the same triangles with trees of our own
    python cms.py show <file.cms>                      what is in it

THE FILE (read in the game's code, ColMesh_Load 0x006E32B0, and checked on all its 1,340 files, 2026-12-17)
  u32 version 0x20002, u32 0x4BD5, u32 triangles in all, u32 number of parts, then for each part
    u32 kind (KINDS), u32 triangles, u32 nodes, u32 vertices
    triangles: 3 x u16 corner, u16 how many triangles of the same node still follow (0 = the node's last)
    nodes, 212 bytes each (the first one is the top of the tree):
      4 f  the plane that divides: normal and d; a point is in front when normal . point + d > 0
      3 f, f  middle and radius of a sphere around everything in and below the node
      3 i  node numbers: what is in front, what is behind, what lies across the plane (-1 = none)
      i    the node's own first triangle
      u32 1, u32 (leftover)
      15 f half sizes, three axes and middle of a turned box around everything in and below the node (the
           game does not read them: the planes say the same)
      24 f that box's six planes, normals outwards (the game skips a node when all is outside of one)
    vertices: 3 floats
  The corners run the other way round than in Blender: (b - a) x (c - a) points INTO the wall or floor
  (building.py keeps Blender's order, because its turn into the game's axes mirrors).
  u8 "has extras" (+ 8 bytes a triangle: its three neighbours' numbers, u16, 0xffff none, and u16 flags;
     nothing in the game's collision code was found reading them, and 888 files have none: left out here)
  4 f, 4 f the largest and the smallest corner of the box around all (4th number 1)
  Older versions: 0x20001 nodes of 48 bytes (no box) and no box at the end; 0x20000 also without the
  triangle total and without the "has extras" byte.

THE RULES of the game's trees (its 2,565 trees obey them all; check_tree tests ours):
  * every triangle is in exactly one node, every node has at least one triangle of its own;
  * a node with nodes below it: its own triangles lie IN its plane (within 0.0001), because the game only
    looks at them when a character touches the plane; a node without any may hold any triangles;
  * front, behind and across are sorted exactly (0.0001);
  * sphere and planes enclose everything in and below the node.

WHAT A KIND DOES (the game's masks, same reading): a character is stopped by and stands on ROOF to
FLOOR_OUTDOOR; it walks through TRANSPARENT and LANDSCAPE. Only the two floor kinds tell the game "this
character is in that building", which is what its way-finding inside needs.
"""
import math
import os
import struct
import sys

VERSION = 0x20002
MAGIC = 0x4BD5
KINDS = ("roof", "indoor", "outdoor", "floor_indoor", "floor_outdoor", "transparent", "landscape")
ROOF, INDOOR, OUTDOOR, FLOOR_INDOOR, FLOOR_OUTDOOR, TRANSPARENT, LANDSCAPE = range(7)

PLANE_ERROR = 1e-4       # the game's: what is nearer to a plane than this lies in it
LEAF_TRIANGLES = 15      # the game's trees stop dividing at about this many
MAX_VERTICES = 65535     # corners are 16 bits, per part
BOX_MARGIN = 1e-3        # our boxes and spheres are this much larger, so that rounding to floats never cuts
NODE = struct.Struct("<8f4i2I15f24f")
OLD_NODE = struct.Struct("<8f4i")


class CmsError(Exception):
    pass


class Node:
    __slots__ = ("plane", "center", "radius", "front", "behind", "across", "first", "mark", "box", "planes")

    def __init__(self, plane, center, radius, front, behind, across, first, mark=(1, 0), box=(), planes=()):
        self.plane, self.center, self.radius = tuple(plane), tuple(center), radius
        self.front, self.behind, self.across, self.first = front, behind, across, first
        self.mark, self.box, self.planes = tuple(mark), tuple(box), tuple(planes)

    @property
    def below(self):
        return [n for n in (self.front, self.behind, self.across) if n >= 0]


class Part:
    """The triangles of one kind: `triangles` (a, b, c, how many of the node follow), `nodes`, `vertices`."""

    def __init__(self, kind, triangles, nodes, vertices):
        self.kind, self.triangles, self.nodes, self.vertices = kind, triangles, nodes, vertices

    def corners(self, index):
        a, b, c = self.triangles[index][:3]
        return self.vertices[a], self.vertices[b], self.vertices[c]

    def own(self, node):
        """The numbers of a node's own triangles."""
        return range(node.first, node.first + self.triangles[node.first][3] + 1)


class ColMesh:
    def __init__(self, parts=(), extras=None, largest=None, smallest=None, version=VERSION):
        self.parts = list(parts)
        self.extras = extras                # bytes, 8 a triangle, or None
        self.largest, self.smallest = largest, smallest
        self.version = version

    @property
    def triangle_count(self):
        return sum(len(part.triangles) for part in self.parts)


# ------------------------------------------------------------------------------------------- reading
def read(data):
    """A ColMesh from the bytes of a .cms (versions 0x20000 to 0x20002)."""
    place = 0

    def take(layout):
        nonlocal place
        layout = layout if isinstance(layout, struct.Struct) else struct.Struct(layout)
        if place + layout.size > len(data):
            raise CmsError("the file ends too early")
        values = layout.unpack_from(data, place)
        place += layout.size
        return values

    version, magic = take("<2I")
    if not 0x20000 <= version <= VERSION or magic != MAGIC:
        raise CmsError(f"not a collision file this reader knows (version {version:#x})")
    if version > 0x20000:
        take("<I")                          # the triangle total
    mesh = ColMesh(version=version)
    for _ in range(take("<I")[0]):
        kind, triangle_count, node_count, vertex_count = take("<4I")
        if kind >= len(KINDS):
            raise CmsError(f"a part of the unknown kind {kind}")
        triangles = [take("<4H") for _ in range(triangle_count)]
        nodes = []
        for _ in range(node_count):
            v = take(NODE if version == VERSION else OLD_NODE)
            nodes.append(Node(v[:4], v[4:7], v[7], *v[8:12], *((v[12:14], v[14:29], v[29:]) if len(v) > 12 else ())))
        vertices = [take("<3f") for _ in range(vertex_count)]
        mesh.parts.append(Part(kind, triangles, nodes, vertices))
    if version > 0x20000 and take("<B")[0]:
        size = mesh.triangle_count * 8
        mesh.extras = data[place:place + size]
        place += size
    if version == VERSION:
        mesh.largest, mesh.smallest = take("<4f"), take("<4f")
    if place != len(data):
        raise CmsError(f"{len(data) - place} bytes are left over at the end")
    return mesh


def read_file(path):
    with open(path, "rb") as file:
        return read(file.read())


# ------------------------------------------------------------------------------------------- writing
def write(mesh):
    """The bytes of a .cms (always version 0x20002). A part read from an older file needs a new tree first
    (rebuild): its nodes have no boxes."""
    out = [struct.pack("<4I", VERSION, MAGIC, mesh.triangle_count, len(mesh.parts))]
    for part in mesh.parts:
        if len(part.vertices) > MAX_VERTICES:
            raise CmsError(f"the part {KINDS[part.kind]} has {len(part.vertices)} corner points; {MAX_VERTICES} fit")
        out.append(struct.pack("<4I", part.kind, len(part.triangles), len(part.nodes), len(part.vertices)))
        out.extend(struct.pack("<4H", *t) for t in part.triangles)
        for n in part.nodes:
            if len(n.planes) != 24:
                raise CmsError("a node without its box (read from an older file): rebuild the tree first")
            out.append(NODE.pack(*n.plane, *n.center, n.radius, n.front, n.behind, n.across, n.first,
                                 *n.mark, *n.box, *n.planes))
        out.extend(struct.pack("<3f", *v) for v in part.vertices)
    out.append(struct.pack("<B", 1 if mesh.extras else 0))
    if mesh.extras:
        out.append(bytes(mesh.extras))
    out.append(struct.pack("<8f", *mesh.largest, *mesh.smallest))
    return b"".join(out)


# ------------------------------------------------------------------------------------ building a tree
def sub(a, b):
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def triangle_plane(a, b, c):
    """The triangle's plane (normal, d) or None when it has no area."""
    normal = cross(sub(b, a), sub(c, a))
    length = math.sqrt(dot(normal, normal))
    if length < 1e-9:
        return None
    normal = (normal[0] / length, normal[1] / length, normal[2] / length)
    return (*normal, -dot(normal, a))


def float32(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def side_of(plane, corners):
    """1 in front of the plane, -1 behind, 0 in it, 2 across."""
    front = behind = False
    for p in corners:
        distance = plane[0] * p[0] + plane[1] * p[1] + plane[2] * p[2] + plane[3]
        if distance > PLANE_ERROR:
            front = True
        elif distance < -PLANE_ERROR:
            behind = True
    return 2 if front and behind else 1 if front else -1 if behind else 0


def enclosing(points):
    """Middle, radius, box (15 numbers) and planes (24) around points: a box along the axes."""
    low = [min(p[i] for p in points) - BOX_MARGIN for i in range(3)]
    high = [max(p[i] for p in points) + BOX_MARGIN for i in range(3)]
    middle = [(low[i] + high[i]) / 2 for i in range(3)]
    half = [(high[i] - low[i]) / 2 for i in range(3)]
    radius = max(math.dist(middle, p) for p in points) + BOX_MARGIN
    axes = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    planes = []
    for i, axis in enumerate(axes):
        planes += [*axis, -high[i]]
    for i, axis in enumerate(axes):
        planes += [-axis[0], -axis[1], -axis[2], low[i]]
    return middle, radius, [*half, *axes[0], *axes[1], *axes[2], *middle], planes


TRIED_PLANES = 24     # how many dividing planes are compared per node


def choose_plane(numbers, corners, planes):
    """The triangle whose plane divides these triangles best: both sides alike, little across."""
    step = max(1, len(numbers) // TRIED_PLANES)
    best, best_cost = None, None
    for number in numbers[::step]:
        counts = {1: 0, -1: 0, 0: 0, 2: 0}
        for other in numbers:
            counts[side_of(planes[number], corners[other])] += 1
        cost = abs(counts[1] - counts[-1]) + 2 * counts[2] - 2 * counts[0]
        if best_cost is None or cost < best_cost:
            best, best_cost = number, cost
    return best


def build_part(kind, triangles):
    """A Part of `kind` from triangles, each three points (x, y, z) in the game's space, corners in the
    model's order. Triangles without area are left out (None when nothing is left)."""
    vertices, places, corners, indices, planes = [], {}, [], [], []
    for triangle in triangles:
        points = [tuple(float32(c) for c in p) for p in triangle]
        plane = triangle_plane(*points)
        if plane is None:
            continue
        index = []
        for p in points:
            key = tuple(round(c, 4) for c in p)
            if key not in places:
                places[key] = len(vertices)
                vertices.append(p)
            index.append(places[key])
        if len(set(index)) < 3:
            continue
        points = [vertices[i] for i in index]
        plane = triangle_plane(*points)
        if plane is None:
            continue
        corners.append(points)
        indices.append(index)
        planes.append(tuple(float32(c) for c in plane))
    if not indices:
        return None
    if len(vertices) > MAX_VERTICES:
        raise CmsError(f"the part {KINDS[kind]} has {len(vertices)} corner points; {MAX_VERTICES} fit")

    nodes, ordered = [], []
    # A list of work instead of a function calling itself: a tree may be deep.
    work = [(list(range(len(indices))), None, None)]
    while work:
        numbers, parent, field = work.pop()
        points = [p for n in numbers for p in corners[n]]
        center, radius, box, box_planes = enclosing(points)
        own, rest = numbers, {1: [], -1: [], 2: []}
        plane = planes[numbers[0]]
        if len(numbers) > LEAF_TRIANGLES:
            chosen = choose_plane(numbers, corners, planes)
            plane = planes[chosen]
            own = []
            for n in numbers:
                # The chosen one is in its own plane by definition (rounding may say otherwise far from 0).
                side = 0 if n == chosen else side_of(plane, corners[n])
                (own if side == 0 else rest[side]).append(n)
        node = Node(plane, center, radius, -1, -1, -1, len(ordered), box=box, planes=box_planes)
        number = len(nodes)
        nodes.append(node)
        if parent is not None:
            setattr(nodes[parent], field, number)
        ordered.extend((*indices[n], len(own) - 1 - i) for i, n in enumerate(own))
        for side, name in ((2, "across"), (-1, "behind"), (1, "front")):
            if rest[side]:
                work.append((rest[side], number, name))
    return Part(kind, ordered, nodes, vertices)


def build(by_kind):
    """A ColMesh from {kind: [triangles]} (see build_part)."""
    parts = [build_part(kind, by_kind[kind]) for kind in sorted(by_kind)]
    parts = [part for part in parts if part]
    if not parts:
        raise CmsError("no triangle to collide with")
    points = [p for part in parts for p in part.vertices]
    return ColMesh(parts, None, (*(max(p[i] for p in points) for i in range(3)), 1.0),
                   (*(min(p[i] for p in points) for i in range(3)), 1.0))


def rebuild(mesh):
    """The same triangles with trees of our own."""
    return build({part.kind: [part.corners(i) for i in range(len(part.triangles))] for part in mesh.parts})


# ------------------------------------------------------------------------------------------ checking
def check_tree(part, error=2e-4):
    """The rules at the top of this file. Returns a list of what is broken (empty: all in order)."""
    broken, seen = [], [0] * len(part.triangles)
    reached = set()
    under = {}

    def collect(number):          # node -> all triangles in and below it, children first
        stack = [(number, False)]
        while stack:
            n, done = stack.pop()
            node = part.nodes[n]
            if done:
                under[n] = list(part.own(node)) + [t for c in node.below for t in under[c]]
                continue
            if n in reached:
                broken.append(f"node {n} is reached twice")
                under.setdefault(n, [])
                continue
            reached.add(n)
            stack.append((n, True))
            stack.extend((c, False) for c in node.below)

    collect(0)
    if len(reached) != len(part.nodes):
        broken.append(f"{len(part.nodes) - len(reached)} nodes are never reached")
    for number in sorted(reached):
        node = part.nodes[number]
        own = list(part.own(node))
        if [part.triangles[t][3] for t in own] != list(range(len(own) - 1, -1, -1)):
            broken.append(f"node {number}: its triangles do not count down")
        for t in own:
            seen[t] += 1

        def distances(numbers):
            return [dot(node.plane, p) + node.plane[3] for t in numbers for p in part.corners(t)]

        if node.below:
            if max(abs(d) for d in distances(own)) > error:
                broken.append(f"node {number}: a triangle of its own is not in its plane")
            if node.front >= 0 and min(distances(under[node.front])) < -error:
                broken.append(f"node {number}: something in front lies behind")
            if node.behind >= 0 and max(distances(under[node.behind])) > error:
                broken.append(f"node {number}: something behind lies in front")
        points = [p for t in under[number] for p in part.corners(t)]
        if max(math.dist(node.center, p) for p in points) > node.radius + error:
            broken.append(f"node {number}: the sphere does not enclose it")
        for i in range(0, len(node.planes), 4):
            plane = node.planes[i:i + 4]
            if max(dot(plane, p) + plane[3] for p in points) > error:
                broken.append(f"node {number}: the box does not enclose it")
                break
    if any(count != 1 for count in seen):
        broken.append(f"{sum(count != 1 for count in seen)} triangles are not in exactly one node")
    return broken


def depth(part):
    deepest, work = 0, [(0, 1)]
    while work:
        number, level = work.pop()
        deepest = max(deepest, level)
        work.extend((n, level + 1) for n in part.nodes[number].below)
    return deepest


def triangle_set(mesh):
    """All triangles as a comparable set: kind and rounded corners, starting at the smallest corner."""
    result = []
    for part in mesh.parts:
        for i in range(len(part.triangles)):
            points = [tuple(round(c, 3) + 0.0 for c in p) for p in part.corners(i)]
            first = points.index(min(points))
            result.append((part.kind, *points[first:], *points[:first]))
    return sorted(result)


# ----------------------------------------------------------------------------------- as a script
def files_of(arguments):
    for path in arguments:
        if os.path.isdir(path):
            yield from (os.path.join(path, n) for n in sorted(os.listdir(path)) if n.lower().endswith(".cms"))
        else:
            yield path


def command_check(arguments):
    count = same = triangles = lost = 0
    problems, depths = [], [0, 0]
    for path in files_of(arguments):
        name = os.path.basename(path)
        count += 1
        with open(path, "rb") as file:
            data = file.read()
        try:
            mesh = read(data)
            if mesh.version == VERSION:
                if write(mesh) == data:
                    same += 1
                else:
                    problems.append(f"{name}: written again it differs")
                for part in mesh.parts:
                    problems += [f"{name}, {KINDS[part.kind]}, as the game made it: {line}" for line in check_tree(part)]
            ours = read(write(rebuild(mesh)))
            for part in ours.parts:
                problems += [f"{name}, {KINDS[part.kind]}, our tree: {line}" for line in check_tree(part)]
            depths[0] = max([depths[0]] + [depth(part) for part in mesh.parts])
            depths[1] = max([depths[1]] + [depth(part) for part in ours.parts])
            triangles += ours.triangle_count
            lost += mesh.triangle_count - ours.triangle_count
        except (CmsError, struct.error) as error:
            problems.append(f"{name}: {error}")
    print(f"{count} files; {same} written again byte for byte; our trees: {triangles} triangles, "
          f"{lost} left out (no area); deepest tree: the game's {depths[0]}, ours {depths[1]}")
    for line in problems[:40]:
        print("  " + line)
    print(f"{len(problems)} problems")
    return 1 if problems else 0


def command_show(arguments):
    for path in files_of(arguments):
        mesh = read_file(path)
        print(f"{os.path.basename(path)}: version {mesh.version:#x}, {mesh.triangle_count} triangles")
        for part in mesh.parts:
            low = [min(v[i] for v in part.vertices) for i in range(3)]
            high = [max(v[i] for v in part.vertices) for i in range(3)]
            print(f"  {KINDS[part.kind]:14} {len(part.triangles):5} triangles {len(part.nodes):5} nodes  "
                  f"x {low[0]:.2f}..{high[0]:.2f}  y {low[1]:.2f}..{high[1]:.2f}  z {low[2]:.2f}..{high[2]:.2f}")
    return 0


def main(arguments):
    if len(arguments) >= 2 and arguments[0] == "check":
        return command_check(arguments[1:])
    if len(arguments) >= 2 and arguments[0] == "show":
        return command_show(arguments[1:])
    if len(arguments) == 3 and arguments[0] == "rebuild":
        with open(arguments[2], "wb") as file:
            file.write(write(rebuild(read_file(arguments[1]))))
        return command_show([arguments[2]])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
