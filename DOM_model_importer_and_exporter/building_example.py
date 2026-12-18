"""The example house of the "DoM Building" panel: two storeys, one room divided in two below, stairs, a balcony
without a rail, a roof and a sign with letters on it. Everything is made of boxes, so that it is easy to read.

Seen from above (X to the right, Y up; the door looks to -Y):

      +-----------------------------+
      | stairs up ->->->  |         |      12 x 9 units, walls 0.3 thick
      |                   |         |      floor of storey 1 at 0.2, of storey 2 at 3.2
      |                  door       |      the balcony is on storey 2, on the left (-X)
      |                   |         |
      +-------- door ---------------+
"""
import bpy
import numpy as np

LEFT, RIGHT, FRONT, BACK = -6.0, 6.0, -4.5, 4.5
WALL = 0.3
FLOOR_1, CEILING_1, FLOOR_2, TOP = 0.2, 3.0, 3.2, 6.0
STEPS, RISE, TREAD, STAIR_WIDTH = 15, 0.2, 0.3, 1.6
STAIR_LEFT = LEFT + WALL + 0.9
STAIR_FRONT = BACK - WALL - STAIR_WIDTH
TILE = 2.0               # a picture covers this many units

LETTERS = {"D": ("110", "101", "101", "101", "110"), "O": ("111", "101", "101", "101", "111"),
           "M": ("101", "111", "111", "101", "101")}


class Boxes:
    """Boxes gathered into one mesh, with the picture laid flat on every side."""
    def __init__(self):
        self.vertices, self.faces, self.uvs = [], [], []

    def add(self, x0, y0, z0, x1, y1, z1):
        base = len(self.vertices)
        self.vertices += [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        for a, b, c, d in ((0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)):
            self.face([base + n for n in (a, b, c, d)])

    def face(self, numbers):
        points = [self.vertices[n] for n in numbers]
        normal = np.cross(np.subtract(points[1], points[0]), np.subtract(points[2], points[0]))
        axis = int(np.argmax(np.abs(normal)))
        across, up = {0: (1, 2), 1: (0, 2), 2: (0, 1)}[axis]
        self.faces.append(tuple(numbers))
        self.uvs += [(p[across] / TILE, p[up] / TILE) for p in points]

    def wall(self, axis, at, start, end, bottom, top, openings=()):
        """A wall along X ("x") or Y ("y") with openings (from, to, bottom, top): a door or a window each."""
        def piece(a, b, low, high):
            if b - a > 1e-6 and high - low > 1e-6:
                if axis == "x":
                    self.add(a, at, low, b, at + WALL, high)
                else:
                    self.add(at, a, low, at + WALL, b, high)
        here = start
        for a, b, low, high in sorted(openings):
            piece(here, a, bottom, top)
            piece(a, b, bottom, low)
            piece(a, b, high, top)
            here = b
        piece(here, end, bottom, top)

    def object(self, collection, name, material):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.vertices, [], self.faces)
        layer = mesh.uv_layers.new(name="UVMap")
        for loop, uv in zip(layer.data, self.uvs):
            loop.uv = uv
        mesh.materials.append(material)
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        collection.objects.link(obj)
        return obj


def picture(name, pixels):
    """pixels: rows from top to bottom, red green blue, 0 to 1."""
    height, width = pixels.shape[:2]
    image = bpy.data.images.new(name, width, height)
    data = np.ones((height, width, 4), dtype=np.float32)
    data[:, :, :3] = pixels[::-1]
    image.pixels.foreach_set(data.ravel())
    image.pack()
    return image


def bricks(size, colour, joint, rows, columns, seed):
    """A wall of stones (or, with one column, boards)."""
    random = np.random.default_rng(seed)
    pixels = np.zeros((size, size, 3), dtype=np.float32)
    shades = random.uniform(0.82, 1.12, (rows, columns))
    for y in range(size):
        row = y * rows // size
        shift = (row % 2) * size // (2 * columns) if columns > 1 else 0
        for x in range(size):
            place = (x + shift) % size
            edge = min(y % (size // rows), place % (size // columns) if columns > 1 else 9)
            pixels[y, x] = np.array(joint if edge < 2 else colour) * shades[row, place * columns // size]
    return np.clip(pixels * random.uniform(0.94, 1.06, (size, size, 1)), 0, 1)


def letters(word, paper, ink):
    """A sign: the word in large square letters."""
    rows = ["0" * (4 * len(word) + 1)] + ["0" + "0".join(LETTERS[c][n] for c in word) + "0" for n in range(5)] + ["0" * (4 * len(word) + 1)]
    grid = np.array([[int(c) for c in row] for row in rows])
    ys, xs = np.arange(128) * len(rows) // 128, np.arange(256) * len(rows[0]) // 256
    return np.where(grid[np.ix_(ys, xs)][:, :, None] == 1, np.array(ink), np.array(paper)).astype(np.float32)


def material(name, image=None, colour=(0.5, 0.5, 0.5)):
    result = bpy.data.materials.new(name)
    result.use_nodes = True
    shader = next(n for n in result.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    shader.inputs["Base Color"].default_value = (*colour, 1)
    shader.inputs["Roughness"].default_value = 0.9
    if image is not None:
        node = result.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        node.location = (-400, 200)
        result.node_tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])
    return result


def add_roof(collection, top, tiles):
    """Two slopes and the triangles at both ends."""
    roof = Boxes()
    x0, x1, y0, y1, z, ridge = LEFT - 0.5, RIGHT + 0.5, FRONT - 0.6, BACK + 0.6, top - 0.3, top + 2.6
    roof.vertices = [(x0, y0, z), (x1, y0, z), (x1, 0, ridge), (x0, 0, ridge), (x1, y1, z), (x0, y1, z)]
    roof.face((0, 1, 2, 3))
    roof.face((3, 2, 4, 5))
    roof.vertices += [(LEFT, FRONT, top), (LEFT, BACK, top), (LEFT, 0, ridge - 0.1), (RIGHT, FRONT, top), (RIGHT, BACK, top), (RIGHT, 0, ridge - 0.1)]
    roof.face((6, 8, 7))
    roof.face((9, 10, 11))
    roof.vertices += [(v[0], v[1], v[2] - 0.12) for v in roof.vertices[:6]]
    roof.face((15, 14, 13, 12))
    roof.face((17, 16, 14, 15))
    roof.object(collection, "roof", tiles)


def add_entrance(collection, x):
    """The Empty on the ground before the door in the front wall: creatures come in here."""
    entrance = bpy.data.objects.new("entrance", None)
    entrance.location = (x, FRONT - 1.5, 0.0)
    entrance.empty_display_type = "SINGLE_ARROW"
    collection.objects.link(entrance)


def materials():
    """Stone, plaster, boards, the steps' wood and the roof's tiles."""
    stone = material("example walls", picture("example_stone.png", bricks(256, (0.62, 0.58, 0.50), (0.40, 0.37, 0.32), 8, 4, 1)))
    plaster = material("example walls above", picture("example_plaster.png", bricks(256, (0.78, 0.70, 0.55), (0.45, 0.30, 0.18), 2, 1, 2)))
    boards = material("example boards", picture("example_boards.png", bricks(256, (0.45, 0.30, 0.17), (0.20, 0.13, 0.08), 8, 1, 3)))
    steps = material("example steps", colour=(0.22, 0.12, 0.05))
    tiles = material("roof tiles", picture("example_tiles.png", bricks(256, (0.50, 0.20, 0.13), (0.28, 0.10, 0.07), 8, 8, 4)))
    return stone, plaster, boards, steps, tiles


def make(context, name="dom_example_house"):
    """Makes the house in a new collection and marks it as a building."""
    collection = bpy.data.collections.new(name)
    context.scene.collection.children.link(collection)
    collection.dom_building.is_building = True

    stone, plaster, boards, steps, tiles = materials()
    sign = material("example sign", picture("example_sign.png", letters("DOM", (0.9, 0.85, 0.7), (0.15, 0.1, 0.4))))

    # Storey 1: floor, outer walls (a door in front, a window on the right), a wall between with a way through.
    floor = Boxes()
    floor.add(LEFT, FRONT, 0.0, RIGHT, BACK, FLOOR_1)
    floor.add(-2.2, FRONT - 0.8, 0.0, -0.2, FRONT, 0.1)
    floor.object(collection, "floor below", boards)
    walls = Boxes()
    walls.wall("x", FRONT, LEFT, RIGHT, FLOOR_1, CEILING_1, [(-2.0, -0.4, FLOOR_1, 2.6)])
    walls.wall("x", BACK - WALL, LEFT, RIGHT, FLOOR_1, CEILING_1)
    walls.wall("y", LEFT, FRONT + WALL, BACK - WALL, FLOOR_1, CEILING_1)
    walls.wall("y", RIGHT - WALL, FRONT + WALL, BACK - WALL, FLOOR_1, CEILING_1, [(-1.0, 1.0, 1.2, 2.4)])
    walls.wall("y", 2.0, FRONT + WALL, BACK - WALL, FLOOR_1, CEILING_1, [(-0.8, 0.8, FLOOR_1, 2.6)])
    walls.object(collection, "walls below", stone)

    # Stairs along the back wall, rising to the right.
    flight = Boxes()
    for n in range(STEPS):
        x = STAIR_LEFT + n * TREAD
        flight.add(x, STAIR_FRONT, FLOOR_1, x + TREAD, BACK - WALL, FLOOR_1 + (n + 1) * RISE)
    flight.object(collection, "stairs", steps)
    stair_end = STAIR_LEFT + STEPS * TREAD

    # Storey 2: the floor leaves the stairs open; walls with a way out to the balcony on the left and windows.
    above = Boxes()
    above.add(LEFT, FRONT, CEILING_1, RIGHT, STAIR_FRONT, FLOOR_2)
    above.add(stair_end, STAIR_FRONT, CEILING_1, RIGHT, BACK, FLOOR_2)
    above.add(LEFT, STAIR_FRONT, CEILING_1, STAIR_LEFT, BACK, FLOOR_2)
    above.add(STAIR_LEFT, BACK - WALL, CEILING_1, stair_end, BACK, FLOOR_2)
    above.add(LEFT - 2.5, -3.0, CEILING_1, LEFT, 1.0, FLOOR_2)
    above.object(collection, "floor above", boards)
    walls = Boxes()
    walls.wall("x", FRONT, LEFT, RIGHT, FLOOR_2, TOP, [(-3.5, -2.0, 4.2, 5.4), (1.5, 3.0, 4.2, 5.4)])
    walls.wall("x", BACK - WALL, LEFT, RIGHT, FLOOR_2, TOP)
    walls.wall("y", LEFT, FRONT + WALL, BACK - WALL, FLOOR_2, TOP, [(-1.8, -0.2, FLOOR_2, 5.6)])
    walls.wall("y", RIGHT - WALL, FRONT + WALL, BACK - WALL, FLOOR_2, TOP)
    walls.object(collection, "walls above", plaster)
    rail = Boxes()
    rail.add(STAIR_LEFT, STAIR_FRONT - 0.1, FLOOR_2, stair_end, STAIR_FRONT, FLOOR_2 + 1.0)
    rail.add(STAIR_LEFT - 0.1, STAIR_FRONT - 0.1, FLOOR_2, STAIR_LEFT, BACK - WALL, FLOOR_2 + 1.0)
    rail.object(collection, "rail", steps)

    add_roof(collection, TOP, tiles)

    # A sign beside the door: the letters must be readable in the game.
    board = Boxes()
    board.vertices = [(0.4, FRONT - 0.05, 1.2), (2.4, FRONT - 0.05, 1.2), (2.4, FRONT - 0.05, 2.2), (0.4, FRONT - 0.05, 2.2)]
    board.faces, board.uvs = [(0, 1, 2, 3)], [(0, 0), (1, 0), (1, 1), (0, 1)]
    board.object(collection, "sign", sign).dom_building.role = "LOOKS"

    add_entrance(collection, -1.2)
    return collection


# ---------------------------------------------------------------------------------------- the house of three storeys
TOWER_FLOORS = (0.2, 3.2, 6.2)
TOWER_TOP = 9.0
TOWER_WALL = 3.0          # the wall between the two rooms


def door(collection, name, hinge, along, width, height, material, opens):
    """A door, shut: its origin is its hinge, and it goes from there along X ("x") or Y ("y"). With a handle that hangs on it."""
    leaf = Boxes()
    if along == "x":
        leaf.add(0, -0.05, 0.02, width, 0.05, height)
    else:
        leaf.add(-0.05, 0, 0.02, 0.05, width, height)
    result = leaf.object(collection, name, material)
    result.location = hinge
    result.dom_building.opens = opens
    knob = Boxes()
    place = (width - 0.2, 0) if along == "x" else (0, width - 0.2)
    knob.add(place[0] - 0.12, place[1] - 0.12, 1.0, place[0] + 0.12, place[1] + 0.12, 1.12)
    handle = knob.object(collection, f"handle of {name}", material)
    handle.parent = result
    return result


def lamp(collection, name, place, colour, reach, flame="NONE"):
    """A Blender light. In the game its place, its colour, how far it reaches and its flame count."""
    data = bpy.data.lights.new(name, "POINT")
    data.color, data.energy = colour, 100
    result = bpy.data.objects.new(name, data)
    result.location = place
    result.dom_building.reach, result.dom_building.flame = reach, flame
    collection.objects.link(result)
    return result


def make_tower(context, name="dom_example_tower"):
    """Three storeys of 12 x 9 units with a door that opens, one more upstairs, a torch, two lamps and two flights of
    stairs: the first along the back wall to the right, the second along the front wall to the left.

      storey 1: one room, the front door at x -0.8 to 0.8        storey 2 and 3: a wall at x 3 (on 2 with a door in it)
    """
    collection = bpy.data.collections.new(name)
    context.scene.collection.children.link(collection)
    collection.dom_building.is_building = True
    stone, plaster, boards, steps, tiles = materials()
    first, second, third = TOWER_FLOORS
    length = STEPS * TREAD
    up_1 = (STAIR_LEFT, STAIR_FRONT, STAIR_LEFT + length, BACK - WALL)              # the stairs seen from above: x, y, x, y
    up_2 = (1.0 - length, FRONT + WALL, 1.0, FRONT + WALL + STAIR_WIDTH)

    def floor(number, height, hole=None):
        boxes = Boxes()
        low = height - 0.2
        if hole is None:
            boxes.add(LEFT, FRONT, low, RIGHT, BACK, height)
            boxes.add(-1.0, FRONT - 0.8, low, 1.0, FRONT, height - 0.1)             # the doorstep
        else:
            x0, y0, x1, y1 = hole
            boxes.add(LEFT, FRONT, low, RIGHT, y0, height)
            boxes.add(LEFT, y1, low, RIGHT, BACK, height)
            boxes.add(LEFT, y0, low, x0, y1, height)
            boxes.add(x1, y0, low, RIGHT, y1, height)
        boxes.object(collection, f"floor {number}", boards)

    def walls(number, bottom, top, material, front=(), back=(), left=(), right=(), between=None):
        boxes = Boxes()
        boxes.wall("x", FRONT, LEFT, RIGHT, bottom, top, front)
        boxes.wall("x", BACK - WALL, LEFT, RIGHT, bottom, top, back)
        boxes.wall("y", LEFT, FRONT + WALL, BACK - WALL, bottom, top, left)
        boxes.wall("y", RIGHT - WALL, FRONT + WALL, BACK - WALL, bottom, top, right)
        if between is not None:
            boxes.wall("y", TOWER_WALL, FRONT + WALL, BACK - WALL, bottom, top, between)
        boxes.object(collection, f"walls {number}", material)

    def flight(number, bottom, stairs, to_right):
        x0, y0, x1, y1 = stairs
        boxes = Boxes()
        for n in range(STEPS):
            x = x0 + n * TREAD if to_right else x1 - (n + 1) * TREAD
            boxes.add(x, y0, bottom, x + TREAD, y1, bottom + (n + 1) * RISE)
        boxes.object(collection, f"stairs {number}", steps)

    def rail(number, height, hole, front, left):
        """Along the open side of the hole, and at the end where the stairs are still low."""
        x0, y0, x1, y1 = hole
        boxes = Boxes()
        boxes.add(x0, *((y0 - 0.1, height, x1, y0) if front else (y1, height, x1, y1 + 0.1)), height + 1.0)
        boxes.add(*((x0 - 0.1, y0, height, x0, y1) if left else (x1, y0, height, x1 + 0.1, y1)), height + 1.0)
        boxes.object(collection, f"rail {number}", steps)

    floor(1, first)
    walls(1, first, second - 0.2, stone, front=[(-0.8, 0.8, first, first + 2.4)], right=[(-1.0, 1.0, 1.2, 2.4)])
    flight(1, first, up_1, True)
    floor(2, second, up_1)
    walls(2, second, third - 0.2, plaster, back=[(1.5, 2.7, second + 1, second + 2.2)], left=[(-1.0, 1.0, second + 1, second + 2.2)],
          between=[(-0.8, 0.8, second, second + 2.4)])
    rail(2, second, up_1, front=True, left=True)
    flight(2, second, up_2, False)
    floor(3, third, up_2)
    walls(3, third, TOWER_TOP, plaster, front=[(2.0, 3.5, third + 1, third + 2.2)], left=[(-1.0, 1.0, third + 1, third + 2.2)],
          right=[(-1.0, 1.0, third + 1, third + 2.2)])
    rail(3, third, up_2, front=False, left=False)
    add_roof(collection, TOWER_TOP, tiles)

    # The doors: both hang at the left end of their opening, seen from the side they open to.
    door(collection, "door front", (-0.78, FRONT + 0.15, first), "x", 1.56, 2.36, steps, 90)
    door(collection, "door upstairs", (TOWER_WALL + 0.15, -0.78, second), "y", 1.56, 2.36, steps, -90)
    # The lamps: a torch below, a warm lamp on storey 2, a blue one on storey 3.
    bracket = Boxes()
    bracket.add(4.5, BACK - WALL - 0.3, first + 1.2, 4.7, BACK - WALL, first + 1.5)
    bracket.object(collection, "bracket of the torch", steps)
    lamp(collection, "torch", (4.6, BACK - WALL - 0.2, first + 2.0), (1.0, 0.45, 0.12), 9, "SMALL")
    lamp(collection, "lamp", (0.0, 0.5, third - 0.6), (1.0, 0.8, 0.5), 8)
    lamp(collection, "lamp blue", (2.0, 1.0, third + 2.0), (0.1, 0.25, 1.0), 9)
    add_entrance(collection, 0.0)
    return collection
