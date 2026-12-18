"""A building of Dawn of Magic from a Blender collection (the "DoM Building" panel and File > Export entry).

A building is a .bld (a text file of the game) that names its model (.bms + .vmsp), its collision (.cms) and says
where its inside is and which ways creatures walk in it. This module makes all of them from the meshes of one
collection. What the person sets in Blender is in building_panel.py (object, material and collection settings),
the walk points are in building_ways.py, lamps and doors in building_things.py, the formats in cms.py and export_geometry.py; the game's side is
written down in DOM-SecondDawn, Notes/maps.md.

What becomes of what
  The model: every face, under one of three part names the game knows:
    "roof"     fades away while the player is inside;
    "indoor"   is drawn only while the player is inside;
    "outdoor"  is always drawn.
  The collision: every face but those said to have none. The game has kinds of it: floors (what a creature can
  stand on: the way-finding asks "which building's floor am I on") and the rest, by part. A face looking up no
  steeper than FLOOR_SLOPE is a floor, every other one a wall. Stairs get a smooth ramp in place of their steps.
  The inside: boxes over the floors that have something above them.

Storeys
  The game hides one part of a building ("roof") while the player is inside it: all or nothing. To hide only what
  is above the player, a house with n storeys is written as n buildings that stand in the same place:
    house.bld      storey 1; as its "roof": storey 2.        Inside = storey 1.
    house_2.bld    nothing; as its "roof": storey 3.         Inside = storeys 1 and 2.
    house_<n>.bld  nothing; as its "roof": the real roof.    Inside = storeys 1 to n.
  On storey 1 all of them fade, on storey 2 all but the first, and so on. All floors to stand on and the walk
  points are in the first. With one storey, or with the option off, it is the one file.
  A level names house.bld alone: our DLL (DOM-SecondDawn, building-storeys.cpp) reads the line "#dom_building storeys
  <n>" in it and puts the others at the same spot. Every file but the last also has boxes named ZONE_ABOVE over the
  storey it hides: the DLL hides the creatures and things in them together with it (the game would leave them
  standing in the air).
"""
import os
import re

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import building_things as things
from . import building_ways
from . import cms
from . import dds
from . import export_geometry as geometry_out
from . import import_geometry as geometry_in

FLOOR_SLOPE = 0.64            # a face whose normal points up at least this much (about 50 degrees) is a floor
NAME_LIMIT = 40               # letters of a building's name (the game's file names end at 63, ours add to it)
STOREY_GAP = 1.8              # floors nearer to each other than this are one storey
STOREY_AREA = 6.0             # a floor of less covered area is no storey of its own (a gallery can be given one)
SLAB = 0.8                    # how far below a floor its underside is looked for
CELL = 0.5                    # grid of the inside boxes
FAR_FROM_ORIGIN = 60.0
MARK = "#dom_building"        # begins the line by which the DLL knows our files (a comment to the game)
ZONE_ABOVE = "dom_storey_above"
MOST_STOREYS = 20


class BuildingError(Exception):
    """Something that stops the export, said for the person exporting."""


class Face:
    """A triangle of the building in the game's space (x, y up, z). Its corners run as the game's do: seen from
    the front the other way round than Blender's, so the normal is turned."""
    __slots__ = ("obj", "material", "corners", "normal", "part", "floor", "storey", "covered")

    def __init__(self, obj, material, corners):
        self.obj, self.material, self.corners = obj, material, corners
        a, b, c = (corner[0] for corner in corners)
        normal = (c - a).cross(b - a)
        self.normal = normal.normalized() if normal.length > 1e-9 else None
        self.part, self.floor, self.storey, self.covered = "outdoor", False, 1, False

    @property
    def points(self):
        return [corner[0] for corner in self.corners]

    def middle(self):
        a, b, c = self.points
        return (a + b + c) / 3

    def area(self):
        a, b, c = self.points
        return (b - a).cross(c - a).length / 2

    def copy(self, corners):
        face = Face(self.obj, self.material, corners)
        face.normal, face.part, face.floor, face.storey, face.covered = (
            self.normal, self.part, self.floor, self.storey, self.covered)
        return face


# ------------------------------------------------------------------------------------- what was set in Blender
def file_name(name):
    """A collection's name as the game's file name: small letters, digits and _."""
    base = geometry_out.without_blender_number(name)
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]", "_", base.lower())).strip("_")


def object_role(obj):
    """What an object is in the building: its setting, else what its name says, else an ordinary part."""
    role = obj.dom_building.role
    if role != "AUTO":
        return role
    name = obj.name.lower()
    if obj.type == "LIGHT":
        return "LAMP"
    if obj.type == "EMPTY":
        return "ENTRANCE" if name.startswith(("entrance", "door")) else "INSIDE" if name.startswith("inside") else "IGNORE"
    return ("STAIRS" if name.startswith("stairs") else "ROOF" if name.startswith("roof") else
            "DOOR" if things.is_door_name(name) else "NORMAL")


def material_part(material):
    """The part a material belongs to: its setting, else what its name says, else "outdoor"."""
    if material is None:
        return "outdoor"
    part = material.dom_building.part
    if part != "AUTO":
        return part.lower()
    name = material.name.lower()
    return "roof" if name.startswith("roof") else "indoor" if name.startswith(("indoor", "inside")) else "outdoor"


def building_objects(collection):
    """The collection's objects that count: meshes, empties and lights not switched off for renders (the camera icon)."""
    return [o for o in collection.all_objects if o.type in ("MESH", "EMPTY", "LIGHT") and not o.hide_render]


def same_name_collections(collection):
    """Other building collections whose files would get the same names."""
    own = file_name(collection.name)
    return [c for c in bpy.data.collections
            if c != collection and c.dom_building.is_building and file_name(c.name) == own]


# ----------------------------------------------------------------------------------------------------- stairs
def hull(points):
    """The convex hull's triangles, looking outwards (Blender's corner order)."""
    import bmesh
    mesh = bmesh.new()
    try:
        for point in points:
            mesh.verts.new(point)
        bmesh.ops.remove_doubles(mesh, verts=list(mesh.verts), dist=1e-4)
        bmesh.ops.convex_hull(mesh, input=list(mesh.verts))
        bmesh.ops.delete(mesh, geom=[v for v in mesh.verts if not v.link_faces], context="VERTS")
        bmesh.ops.triangulate(mesh, faces=list(mesh.faces))
        middle = Vector()
        for vert in mesh.verts:
            middle += vert.co / len(mesh.verts)
        result = []
        for face in mesh.faces:
            a, b, c = (v.co.copy() for v in face.verts)
            if (b - a).cross(c - a).dot(a - middle) < 0:
                b, c = c, b
            result.append((a, b, c))
        return result
    finally:
        mesh.free()


def rising_plane(triangles):
    """The largest sloping face of a hull: (its normal, its corners), or None."""
    found = {}
    for a, b, c in triangles:
        normal = (b - a).cross(c - a)
        area = normal.length / 2
        if area < 1e-6:
            continue
        normal.normalize()
        if 0.2 < normal.y < 0.995:
            entry = found.setdefault(tuple(round(v, 2) for v in normal), [0.0, normal, []])
            entry[0] += area
            entry[2].extend((a, b, c))
    if not found:
        return None
    _area, normal, corners = max(found.values(), key=lambda entry: entry[0])
    return normal, corners


def ramp(name, points, warnings):
    """Stairs as the player's feet get them: the hull of the steps (a plane over their edges), drawn out at the
    foot to the ground, so that the first step is no threshold."""
    triangles = hull(points)
    slope = rising_plane(triangles)
    if slope is None:
        raise BuildingError(f'The stairs "{name}" do not rise: an object set to Stairs must be one straight flight of steps')
    normal, on_plane = slope
    foot = min(p.y for p in points)
    low = min(p.y for p in on_plane)
    if low - foot > 1e-3:
        downhill = Vector((normal.x, 0, normal.z))
        run = (low - foot) * normal.y / downhill.length
        out = downhill.normalized() * run + Vector((0, foot - low, 0))
        triangles = hull(list(points) + [p + out for p in on_plane if p.y - low < 1e-3])
    if normal.y < FLOOR_SLOPE:
        warnings.append(f'the stairs "{name}" are steeper than 50 degrees: the player may not get up them')
    return triangles


# ---------------------------------------------------------------------------------------- reading the collection
class Building:
    """Everything the files are made of, in the game's space."""
    def __init__(self, collection):
        self.collection = collection
        self.name = file_name(collection.name)
        self.warnings = []
        self.drawn, self.solid = [], []      # faces
        self.entrances, self.inside = [], [] # (name, place); (low corner, high corner)
        self.lamps, self.doors = [], []      # (Blender object, place); building_things.Door
        self.floors = []                     # the storeys' floor heights, lowest first
        self.cuts = []                       # cuts[n] = height where storey n + 2 begins
        self.tree = None                     # of the solid faces

    def make_tree(self):
        """A search tree over the solid faces: the number it finds is the face's place in self.solid."""
        points = [p for f in self.solid for p in f.points]
        self.tree = BVHTree.FromPolygons(points, [(n, n + 1, n + 2) for n in range(0, len(points), 3)])

    def low(self):
        return Vector([min(p[a] for f in self.drawn + self.solid for p in f.points) for a in range(3)])

    def high(self):
        return Vector([max(p[a] for f in self.drawn + self.solid for p in f.points) for a in range(3)])


def inside_out(faces):
    """Whether an object's faces close it all round and show their backs to the outside."""
    edges, volume, origin = {}, 0.0, faces[0].points[0]
    for face in faces:
        a, b, c = [p - origin for p in face.points]
        volume += a.dot(c.cross(b))
        corners = [tuple(round(v, 3) for v in p) for p in (a, b, c)]
        for p, q in zip(corners, corners[1:] + corners[:1]):
            edges[p, q] = edges.get((p, q), 0) + 1
            edges[q, p] = edges.get((q, p), 0) - 1
    return volume < -1e-3 and not any(edges.values())


def read_collection(collection):
    building = Building(collection)
    warnings = building.warnings
    to_game = geometry_out.game_as_seen()
    objects = building_objects(collection)
    roles = {o: object_role(o) for o in objects}
    meshes = [o for o in objects if o.type == "MESH" and roles[o] != "IGNORE"]
    if not meshes:
        raise BuildingError(f'The collection "{collection.name}" holds no mesh: put the house\'s objects into it')
    doors = {}
    for obj in objects:
        matrix = to_game @ obj.matrix_world
        if obj.type == "LIGHT" and roles[obj] != "IGNORE":
            building.lamps.append((obj, matrix.translation.copy()))
        elif obj.type == "MESH" and roles[obj] == "DOOR":
            doors[obj] = things.Door(obj, matrix.translation.copy())
        if obj.type != "EMPTY":
            continue
        if roles[obj] == "ENTRANCE":
            building.entrances.append((obj.name, matrix.translation.copy()))
        elif roles[obj] == "INSIDE":
            size = obj.empty_display_size
            corners = [matrix @ Vector((x, y, z)) for x in (-size, size) for y in (-size, size) for z in (-size, size)]
            building.inside.append((Vector([min(c[a] for c in corners) for a in range(3)]),
                                    Vector([max(c[a] for c in corners) for a in range(3)])))

    swapped = [o.name for o in meshes if o.get(geometry_in.MODEL_VMSP_REST) and not o.get(geometry_in.OBJECT_AS_SHOWN)]
    if swapped:
        warnings.append("imported without \"For a building\", so left and right are swapped and the faces show their backs: "
                        "import it again with it: " + ", ".join(swapped[:4]) + (" ..." if len(swapped) > 4 else ""))
    stairs, flat = {}, {}
    for obj, material, corners in geometry_out.static_triangles(meshes, as_seen=True):
        face = Face(obj, material, corners)
        if face.normal is None:
            flat[obj.name] = flat.get(obj.name, 0) + 1
            continue
        role = roles[obj]
        door = doors.get(things.door_of(obj, roles))
        if door is not None:                 # not a part of the house: nothing below looks at it
            if role != "COLLISION":
                door.faces.append(face)
            continue
        face.part = "roof" if role == "ROOF" else material_part(material)
        if role != "COLLISION":
            building.drawn.append(face)
        if role == "STAIRS":
            stairs.setdefault(obj, []).extend(face.points)
            continue
        walk = material.dom_building.walk if material else "AUTO"
        if role == "LOOKS" or walk == "NONE":
            continue
        if walk == "FLOOR" and face.normal.y <= -FLOOR_SLOPE:
            raise BuildingError(f'The floor of "{obj.name}" looks down (material "{material.name}" is set to Floor): turn its '
                                "faces round (Edit Mode, Mesh > Normals > Flip)")
        face.floor = face.normal.y > 0.2 if walk == "FLOOR" else (
            walk == "AUTO" and face.part != "roof" and face.normal.y >= FLOOR_SLOPE)
        building.solid.append(face)
    for obj, points in stairs.items():
        for triangle in ramp(obj.name, points, warnings):
            face = Face(obj, None, [(p, None, (0.0, 0.0), None) for p in reversed(triangle)])
            if face.normal is not None:
                face.floor = face.normal.y >= 0.3
                building.solid.append(face)
    by_object = {}
    for face in building.drawn:
        by_object.setdefault(face.obj, []).append(face)
    turned = [obj.name for obj, faces in by_object.items() if inside_out(faces)]
    if turned:
        warnings.append("inside out (floors look down, walls show their backs): turn them round in Edit Mode with Mesh > Normals > "
                        "Recalculate Outside: " + ", ".join(turned[:6]) + (" ..." if len(turned) > 6 else ""))
    if flat:
        warnings.append("faces without any area were left out: " + ", ".join(f"{n} ({c})" for n, c in sorted(flat.items())[:4]))
    building.doors = sorted((door for door in doors.values() if door.faces), key=lambda door: door.obj.name)
    for door in building.doors:
        door.check(warnings)
    if not building.solid:
        raise BuildingError("Nothing stops the player: every object or material is set to have no collision")
    if not any(f.floor for f in building.solid):
        down = any(f.normal.y <= -FLOOR_SLOPE for f in building.solid)
        raise BuildingError("No floor: no face looks up" + (
            " (the flat ones look down: turn them round in Edit Mode with Mesh > Normals > Flip)" if down else
            " (a floor is a face that looks up, or one whose material is set to Floor)"))

    building.make_tree()
    find_storeys(building, stairs)
    building.make_tree()                 # the walls are cut at the storeys now
    return building


# ---------------------------------------------------------------------------------------------------- storeys
def something_above(building, point, reach=60.0):
    """Whether the building has anything solid over a point of a floor."""
    return building.tree.ray_cast(point + Vector((0, 0.3, 0)), Vector((0, 1, 0)), reach)[0] is not None


def enclosed(building, point):
    """Whether a point of a floor is in a room: something above it, and walls on at least 6 of 8 sides (so not
    the ground under the eaves or a balcony). Looked for at the knees, the chest and under the ceiling: a door
    or a window in the way still has wall over it."""
    up = Vector((0, 1, 0))
    above = building.tree.ray_cast(point + up * 0.3, up, 60.0)[0]
    if above is None:
        return False
    heights = (0.3, 1.0, above.y - point.y - 0.1)
    walls = 0
    for x, z in ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)):
        side = Vector((x, 0, z)).normalized()
        walls += any(building.tree.ray_cast(point + up * height, side, 60.0)[0] is not None for height in heights)
    return walls >= 6


def find_storeys(building, stairs):
    """The storeys' floor heights, where each begins (the underside of its floor), and every face's storey."""
    floors = [f for f in building.solid if f.floor]
    for face in floors:
        middle = face.middle()
        face.covered = any(something_above(building, p) for p in [middle] + [(middle + p) / 2 for p in face.points])
    groups = []          # [height, area, area of the largest face, whose height it is] of level, covered floors
    for height, area in sorted((f.middle().y, f.area()) for f in floors
                               if f.covered and f.obj not in stairs and f.normal.y > 0.95):
        if groups and height - groups[-1][0] < 0.6:
            groups[-1][1] += area
            if area > groups[-1][2]:
                groups[-1][0], groups[-1][2] = height, area
        else:
            groups.append([height, area, area])
    largest = max((area for _height, area, _one in groups), default=0.0)
    for height, area, _one in groups:
        if area >= max(min(STOREY_AREA, largest), 0.15 * largest) and (
                not building.floors or height - building.floors[-1] >= STOREY_GAP):
            building.floors.append(height)
    if not building.floors:
        building.floors.append(min(f.middle().y for f in floors))
    for height in building.floors[1:]:
        under = {}           # height: area of the faces that look down there (the floor's underside; lintels and sills, too)
        for face in building.solid:
            y = face.middle().y
            if face.normal.y < -0.9 and height - SLAB < y < height - 0.02:
                under[round(y, 2)] = under.get(round(y, 2), 0.0) + face.area()
        large = [y for y, area in under.items() if area >= max(1.0, 0.3 * max(under.values()))]
        building.cuts.append(min(large) if large else height - 0.2)

    start = {obj: min(p.y for p in points) for obj, points in stairs.items()}

    def number(face):
        given = face.obj.dom_building.storey
        if given:
            return min(given, len(building.floors))
        y = start[face.obj] + 0.05 if face.obj in start else face.middle().y + 1e-3
        return 1 + sum(1 for cut in building.cuts if y >= cut)

    for faces in (building.drawn, building.solid):
        kept = []
        for face in faces:
            pieces = [face]
            if face.part != "roof" and face.obj not in start and not face.obj.dom_building.storey:
                for cut in building.cuts:
                    pieces = [p for piece in pieces for p in split(piece, cut)]
            for piece in pieces:
                piece.storey = number(piece)
            kept.extend(pieces)
        faces[:] = kept


def split(face, height):
    """A face cut along a level plane: what is below and what is above."""
    ys = [p.y - height for p in face.points]
    if max(ys) < 0.01 or min(ys) > -0.01:
        return [face]
    below, above = [], []
    for n in range(3):
        (p, pn, puv, ps), (q, qn, quv, _qs) = face.corners[n], face.corners[(n + 1) % 3]
        y, next_y = ys[n], ys[(n + 1) % 3]
        if y <= 0:
            below.append(face.corners[n])
        if y >= 0:
            above.append(face.corners[n])
        if y * next_y < 0:
            t = y / (y - next_y)
            place = p.lerp(q, t)
            normal = pn.lerp(qn, t).normalized() if pn is not None else None
            uv = (puv[0] + (quv[0] - puv[0]) * t, puv[1] + (quv[1] - puv[1]) * t)
            corner = (place, normal, uv, (ps and ps[0], tuple(round(c, 4) for c in place)))
            below.append(corner)
            above.append(corner)
    result = []
    for polygon in (below, above):
        for n in range(1, len(polygon) - 1):
            piece = face.copy([polygon[0], polygon[n], polygon[n + 1]])
            if piece.area() > 1e-7:
                result.append(piece)
    return result


# ------------------------------------------------------------------------------------------------- inside boxes
def rectangles(cells):
    """Grid cells (x, z) as few rectangles (x0, z0, x1, z1), the upper ends not included."""
    left = set(cells)
    result = []
    while left:
        x0, z0 = min(left, key=lambda c: (c[1], c[0]))
        x1 = x0
        while (x1, z0) in left:
            x1 += 1
        z1 = z0 + 1
        while all((x, z1) in left for x in range(x0, x1)):
            z1 += 1
        left.difference_update((x, z) for x in range(x0, x1) for z in range(z0, z1))
        result.append((x0, z0, x1, z1))
    return result


def cells_of(faces, size):
    """The grid cells whose middle lies in one of the faces seen from above, with the height there."""
    result = {}
    for face in faces:
        a, b, c = face.points
        area = (b.x - a.x) * (c.z - a.z) - (c.x - a.x) * (b.z - a.z)
        if abs(area) < 1e-9:
            continue
        xs, zs = (a.x, b.x, c.x), (a.z, b.z, c.z)
        for i in range(int(min(xs) // size), int(max(xs) // size) + 1):
            for j in range(int(min(zs) // size), int(max(zs) // size) + 1):
                x, z = (i + 0.5) * size, (j + 0.5) * size
                u = ((x - a.x) * (c.z - a.z) - (c.x - a.x) * (z - a.z)) / area
                v = ((b.x - a.x) * (z - a.z) - (x - a.x) * (b.z - a.z)) / area
                if u >= -1e-6 and v >= -1e-6 and u + v <= 1 + 1e-6:
                    y = a.y + (b.y - a.y) * u + (c.y - a.y) * v
                    result[(i, j)] = max(y, result.get((i, j), y))
    return result


def inside_boxes(building):
    """Per storey, the boxes (low corner, high corner) that are inside it: the person's own (Empties set to
    Inside), else over every floor with something above, and over the stairs that lead there (so that the last
    steps count as inside too)."""
    count = len(building.floors)
    bottoms = [building.floors[0] - 0.5] + building.cuts
    tops = building.cuts + [building.high().y + 0.5]
    result = [[] for _ in range(count)]
    for n in range(count):
        if building.inside:
            for low, high in building.inside:
                y0, y1 = max(low.y, bottoms[n]), min(high.y, tops[n])
                if y1 - y0 > 0.3:
                    result[n].append((Vector((low.x, y0, low.z)), Vector((high.x, y1, high.z))))
            continue
        # (A floor under the open sky is left out: a flat roof must not hide the room under it here.)
        faces = [f for f in building.solid if f.floor and f.covered and
                 (f.storey == n + 1 or (f.storey == n and max(p.y for p in f.points) > bottoms[n]))]
        cells = [cell for cell, y in cells_of(faces, CELL).items()
                 if enclosed(building, Vector(((cell[0] + 0.5) * CELL, y, (cell[1] + 0.5) * CELL)))]
        result[n] = [(Vector((x0 * CELL, bottoms[n], z0 * CELL)), Vector((x1 * CELL, tops[n], z1 * CELL)))
                     for x0, z0, x1, z1 in rectangles(cells)]
    return result


def footprint(building):
    """The boxes of ground the house stands on: the game's outdoor way-finding must not walk through it (the
    doors are the walk points' entrances)."""
    ground = building.floors[0]
    cells = cells_of([f for f in building.solid if f.storey == 1 and f.part != "roof"], 1.0)
    top = building.cuts[0] if building.cuts else building.high().y
    return [(Vector((x0, ground - 0.5, z0)), Vector((x1, top, z1))) for x0, z0, x1, z1 in rectangles(cells)]


# --------------------------------------------------------------------------------------------------- pictures
class Pictures:
    """The materials' pictures: one of the game's own (.dds) by its name; any other picture is written beside
    the model as <building>_<picture>.dds; a material without a picture gets its colour as a small one."""
    def __init__(self, building, folder):
        self.building, self.folder = building, folder
        self.names, self.written, self.named = {}, {}, set()

    def name(self, material):
        if material not in self.names:
            self.names[material] = self.make(material)
        return self.names[material]

    def make(self, material):
        image = geometry_out.material_image(material)
        if image is None:
            kept = geometry_out.material_texture(material)
            if kept != "none":
                self.named.add(geometry_out.dds_name(kept))
                return kept
            colour = geometry_out.material_colour(material)
            name = f"{self.building.name}_{file_name(material.name) if material else 'plain'}.dds"
            return self.write(name, material, lambda path: dds.write_colour(path, colour))
        picture = geometry_out.image_file_name(image)
        if picture.lower().endswith(".dds"):
            self.named.add(picture)
            return geometry_out.material_texture(material)
        if image.size[0] == 0:
            raise BuildingError(f'The picture "{picture}" of the material "{material.name}" cannot be read: the file is not '
                                f'where Blender looks for it ({bpy.path.abspath(image.filepath)})')
        if any(side & (side - 1) for side in image.size):
            self.building.warnings.append(f'the picture "{picture}" is {image.size[0]} x {image.size[1]}: the game wants 256, 512, 1024 ...')
        name = f"{self.building.name}_{file_name(os.path.splitext(picture)[0])}.dds"
        return self.write(name, image, lambda path: dds.write_image(path, image))

    def write(self, name, source, writer):
        if len(name) > 63:
            raise BuildingError(f'The picture\'s name is too long for the game: "{name}" (63 letters at most)')
        if name not in self.written:
            writer(os.path.join(self.folder, name))
            self.written[name] = source
        elif self.written[name] != source:
            raise BuildingError(f'Two pictures or materials would both be written as "{name}" ("{self.written[name].name}" and '
                                f'"{source.name}"): rename one')
        return name


# ------------------------------------------------------------------------------------------------------- files
def above_boxes(building, storey):
    """The boxes over the floors of a storey, from its underside to the next one's: who is in them is on it."""
    bottom = building.cuts[storey - 2]
    top = building.cuts[storey - 1] if storey <= len(building.cuts) else building.high().y + 1
    cells = cells_of([f for f in building.drawn + building.solid if f.storey == storey and f.part != "roof" and
                      abs(f.normal.y) > 0.5], 1.0)
    return [(Vector((x0 - 0.5, bottom, z0 - 0.5)), Vector((x1 + 0.5, top, z1 + 0.5))) for x0, z0, x1, z1 in rectangles(cells)]


def zone_lines(number, low, high, kind):
    """One zone of the .bld. "inside": standing in it is being inside (the 4th flag; 64 as the academy's rooms have).
    "ground": the house stands on it ("size box"). "above": nothing to the game, only a place with a name."""
    inside, size_box = kind == "inside", int(kind == "ground")
    zone_name = ZONE_ABOVE if kind == "above" else ""
    w, h, d = high - low
    corners = [(0, 0, 0), (0, h, 0), (w, h, 0), (w, 0, 0), (0, 0, d), (0, h, d), (w, h, d), (w, 0, d)]
    return [f'build_start_zone "{zone_name}"',
            "build_zone_box " + " ".join(f"{c:.6f}" for corner in corners for c in corner),
            f"build_zone_flags 0 0 0 {1 if inside else 0}",
            f"build_zone_flags_mask {64 if inside else 0}",
            f"build_zone_is_size_box {size_box}",
            "build_zone_prefered_distance 0.000000",
            "build_zone_angle -45.000000",
            f"build_properties {low.x:.6f} {low.y:.6f} {low.z:.6f} 1.000000 0.000000 0.000000 0.000000",
            f'build_objectname "Zone#{number:3d}" {number}']


def collision_name(stem):
    """The game takes a model's collision by this name; a .cms of any other name stays without effect, whatever the
    .bld says (tried in the game)."""
    return f"collision_{stem}.cms"


def bld_text(building, stem, mark, zones, ways, with_collision, extras):
    """mark: what the DLL is told about the file; zones: (low corner, high corner, kind); extras: the lines of lamps and doors."""
    low, high = building.low(), building.high()
    lines = [f"build_global_boundingbox {low.x:.6f} {low.y:.6f} {low.z:.6f} {high.x:.6f} {high.y:.6f} {high.z:.6f} ",
             f"{MARK} {mark}",
             f"build_building_properties {high.y:.6f}"]
    for number, (a, b, kind) in enumerate(zones):
        lines += zone_lines(number, a, b, kind)
    lines += [f'build_ctg "{stem}.bms"', "build_find_position", ""]
    lines += ways
    lines.append(f'build_start_mesh "{stem}.bms"')
    if with_collision:
        lines.append(f'build_object_colmesh "{collision_name(stem)}"')
    lines += ["build_main_building", "build_objectflag 1", "build_zero_coords",
              "build_properties 0.000000 0.000000 0.000000 1.000000 0.000000 0.000000 0.000000",
              f'build_objectname "{stem}#  1" 0', ""]
    return "\r\n".join(lines + extras + [""] * bool(extras))


def collision_kind(face, hidden):
    """The game's kind of a collision face; hidden: it is drawn as part of something that is taken away."""
    if face.floor:
        return cms.FLOOR_INDOOR if face.covered else cms.FLOOR_OUTDOOR
    if hidden or face.part == "roof":
        return cms.ROOF
    return cms.INDOOR if face.part == "indoor" else cms.OUTDOOR


def write_building(collection, folder, hide_storeys=True, walk_points=True):
    """Writes the collection's building into the folder. Returns (report lines, warnings)."""
    name = file_name(collection.name)
    if not name:
        raise BuildingError(f'The collection "{collection.name}" gives no file name: use the letters a to z, digits and _')
    if len(name) > NAME_LIMIT:
        raise BuildingError(f'The building\'s name is too long for the game: "{name}" has {len(name)} letters, {NAME_LIMIT} at most '
                            "(it is the collection's name)")
    others = same_name_collections(collection)
    if others:
        raise BuildingError(f'Two buildings would be written as "{name}.bld": the collections "{collection.name}" and '
                            f'"{others[0].name}": rename one')
    building = read_collection(collection)
    warnings = building.warnings
    if name != collection.name:
        warnings.append(f'the files are named "{name}" (the game knows small letters, digits and _)')
    middle = (building.low() + building.high()) / 2
    if max(abs(middle.x), abs(middle.z)) > FAR_FROM_ORIGIN:
        warnings.append("the house stands far from Blender's origin: in the game it will stand as far from where it is placed")

    count = len(building.floors)
    files = count if hide_storeys else 1
    has_roof = any(f.part == "roof" for f in building.drawn)
    inside = inside_boxes(building)
    if not any(inside):
        warnings.append("nothing is over the floor, so no place counts as inside and no roof will fade")
    elif not has_roof:
        if files > 1:
            raise BuildingError('No part is marked as the roof: name its material or object "roof...", or set it to Roof '
                                '(or switch "Hide the storeys above the player" off)')
        warnings.append('no part is marked as the roof (a material or an object whose name starts with "roof", or set to '
                        "Roof): nothing will be taken away while the player is inside")
    ways, way_report = [], "no walk points (switched off)"
    if walk_points:
        ways, way_report = building_ways.lines(building)
        if not building.entrances:
            warnings.append('no entrance is marked (an Empty named "entrance" on the ground before the door): creatures will '
                            "not find the way in")

    os.makedirs(folder, exist_ok=True)
    pictures = Pictures(building, folder)
    old_doors = written_doors(os.path.join(folder, name + ".bld"))
    door_stems = [f"{name}_door_{number}" for number in range(1, len(building.doors) + 1)]
    for door, stem in zip(building.doors, door_stems):
        try:
            things.write_door(door, stem, folder, pictures, collision_name)
        except ValueError as error:
            raise BuildingError(str(error))
    for stem in old_doors - set(door_stems):
        remove_files(folder, stem)
    extras = things.lamp_lines(building.lamps) + things.door_lines(building.doors, door_stems)
    report = []
    for number in range(1, files + 1):
        stem = name if number == 1 else f"{name}_{number}"
        last = number == files

        def part_here(face):
            """The part name a face has in this file, or None when it is in another one."""
            if face.part == "roof":
                return "roof" if last else None
            if files == 1 or (number == 1 and face.storey == 1):
                return face.part
            return "roof" if face.storey == number + 1 else None

        slots, triangles = {}, []
        for face in building.drawn:
            part = part_here(face)
            if part is not None:
                triangles.append((slots.setdefault((face.material, part), len(slots)), face.corners))
        if not triangles:
            raise BuildingError(f"Nothing is drawn in {stem}.bms: every object there is set to Only collision")
        materials, names = [m for m, _p in slots], [p for _m, p in slots]
        textures = [pictures.name(m) for m in materials]
        path = os.path.join(folder, stem)
        with open(path + ".bms", "wb") as file:
            if not geometry_out.write_bms(file, triangles, materials, names, textures):
                raise BuildingError(f"The model is too big for one file of the game ({geometry_out.MAX_STATIC_VERTICES} corners): make "
                                    "a part of it a building of its own, placed at the same spot")
        with open(path + ".vmsp", "w", encoding="cp1251", errors="replace", newline="\r\n") as file:
            file.write(geometry_out.static_vmsp_text(materials, names, textures))

        kinds = {}
        for face in building.solid:
            here = number == 1 if face.floor else part_here(face) is not None
            if here:
                kinds.setdefault(collision_kind(face, files > 1 and face.storey > 1), []).append(
                    tuple(tuple(p) for p in face.points))
        if kinds:
            with open(os.path.join(folder, collision_name(stem)), "wb") as file:
                file.write(cms.write(cms.build(kinds)))
        boxes = [box for storey in (inside if last else inside[:number]) for box in storey]
        with open(path + ".bld", "w", encoding="cp1251", newline="") as file:
            zones = [(a, b, "inside") for a, b in boxes]
            if number == 1:
                zones += [(a, b, "ground") for a, b in footprint(building)]
            if not last:
                zones += [(a, b, "above") for a, b in above_boxes(building, number + 1)]
            file.write(bld_text(building, stem, f"storeys {files}" if number == 1 else f"storey {number} of {name}", zones,
                                ways if number == 1 else [], bool(kinds), extras if number == 1 else []))
        report.append(f"{stem}.bld ({len(triangles)} faces, {len(boxes)} inside boxes)")
    report.append(f"{count} storey{'s' if count > 1 else ''}, floors at " + ", ".join(f"{y:.2f}" for y in building.floors))
    report.append(way_report)
    if building.lamps or building.doors:
        report.append(f"{len(building.lamps)} lamp{'' if len(building.lamps) == 1 else 's'}, "
                      f"{len(building.doors)} door{'' if len(building.doors) == 1 else 's'} that open{'s' if len(building.doors) == 1 else ''}")
    if pictures.written:
        report.append(f"{len(pictures.written)} pictures written")
    if pictures.named:
        report.append("pictures used by name, as the game's own: " + ", ".join(sorted(pictures.named)))
    for number in range(files + 1, MOST_STOREYS + 1):
        remove_old(folder, name, number)
    if files > 1:
        report.append(f"place {name}.bld alone: the other storeys come with it")
    return report, warnings


def remove_old(folder, name, number):
    """Takes away a further storey's files that an earlier export of a higher house wrote (only files with our line)."""
    stem = f"{name}_{number}"
    path = os.path.join(folder, stem + ".bld")
    if not os.path.isfile(path):
        return
    with open(path, encoding="cp1251", errors="replace") as file:
        if f"{MARK} storey {number} of {name}\n" not in file.read():
            return
    remove_files(folder, stem)


def written_doors(path):
    """The names of the doors an earlier export wrote for this house."""
    if not os.path.isfile(path):
        return set()
    with open(path, encoding="cp1251", errors="replace") as file:
        text = file.read()
    own = re.escape(os.path.splitext(os.path.basename(path))[0])
    return set(re.findall(rf'build_start_mover "({own}_door_\d+)\.bms"', text)) if MARK in text else set()


def remove_files(folder, stem):
    for old in (stem + ".bld", stem + ".bms", stem + ".vmsp", collision_name(stem)):
        if os.path.isfile(os.path.join(folder, old)):
            os.remove(os.path.join(folder, old))
