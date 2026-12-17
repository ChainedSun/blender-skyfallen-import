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


def make(context, name="dom_example_house"):
    """Makes the house in a new collection and marks it as a building."""
    collection = bpy.data.collections.new(name)
    context.scene.collection.children.link(collection)
    collection.dom_building.is_building = True

    stone = material("example walls", picture("example_stone.png", bricks(256, (0.62, 0.58, 0.50), (0.40, 0.37, 0.32), 8, 4, 1)))
    plaster = material("example walls above", picture("example_plaster.png", bricks(256, (0.78, 0.70, 0.55), (0.45, 0.30, 0.18), 2, 1, 2)))
    boards = material("example boards", picture("example_boards.png", bricks(256, (0.45, 0.30, 0.17), (0.20, 0.13, 0.08), 8, 1, 3)))
    steps = material("example steps", colour=(0.22, 0.12, 0.05))
    tiles = material("roof tiles", picture("example_tiles.png", bricks(256, (0.50, 0.20, 0.13), (0.28, 0.10, 0.07), 8, 8, 4)))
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

    # The roof: two slopes and the triangles at both ends.
    roof = Boxes()
    x0, x1, y0, y1, z, ridge = LEFT - 0.5, RIGHT + 0.5, FRONT - 0.6, BACK + 0.6, TOP - 0.3, TOP + 2.6
    roof.vertices = [(x0, y0, z), (x1, y0, z), (x1, 0, ridge), (x0, 0, ridge), (x1, y1, z), (x0, y1, z)]
    roof.face((0, 1, 2, 3))
    roof.face((3, 2, 4, 5))
    roof.vertices += [(LEFT, FRONT, TOP), (LEFT, BACK, TOP), (LEFT, 0, ridge - 0.1), (RIGHT, FRONT, TOP), (RIGHT, BACK, TOP), (RIGHT, 0, ridge - 0.1)]
    roof.face((6, 8, 7))
    roof.face((9, 10, 11))
    roof.vertices += [(v[0], v[1], v[2] - 0.12) for v in roof.vertices[:6]]
    roof.face((15, 14, 13, 12))
    roof.face((17, 16, 14, 15))
    roof.object(collection, "roof", tiles)

    # A sign beside the door: the letters must be readable in the game.
    board = Boxes()
    board.vertices = [(0.4, FRONT - 0.05, 1.2), (2.4, FRONT - 0.05, 1.2), (2.4, FRONT - 0.05, 2.2), (0.4, FRONT - 0.05, 2.2)]
    board.faces, board.uvs = [(0, 1, 2, 3)], [(0, 0), (1, 0), (1, 1), (0, 1)]
    board.object(collection, "sign", sign).dom_building.role = "LOOKS"

    entrance = bpy.data.objects.new("entrance", None)
    entrance.location = (-1.2, FRONT - 1.5, 0.0)
    entrance.empty_display_type = "SINGLE_ARROW"
    collection.objects.link(entrance)
    return collection
