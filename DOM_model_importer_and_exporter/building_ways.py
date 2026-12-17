"""Walk points of a building: what the game's creatures find their way by inside it.

The game's own buildings have a net of points 1 unit apart over every floor, 0.2 above it, each linked to up to 8
neighbours (always both ways), and points with the flag 3 where the net meets the ground outside: the doors. The
lines that say so in a .bld: build_start_ways, build_ways_box (the net's box, divided into 16 x 16 cells),
build_ways_group (a cell, and then its points), build_waypoint (number, place, flags), build_waylink_start and
build_waylink (from, to), build_end_ways.

Here: a fine net (half a unit) over every floor and ramp where somebody can stand, linked where somebody can walk.
Every second point of it is the net that is written; where that falls apart (a narrow door, a stair between two
of its rows), the shortest way through the fine net joins it again. A point nearer to a wall, a rail or the edge of
a floor beside a stair than the game lets a character come is pushed away from it, or left out. An entrance (the Empty on the ground before
the door) becomes a point itself, joined to the nearest points it has a free way to.
"""
import heapq
from math import cos, pi, sin

from mathutils import Vector

FINE = 0.5               # the fine net; the written one is twice as wide, as the game's
ABOVE = 0.2              # a point's height over the floor
RADIUS = 0.65            # room around a character: the game stops it 0.6 from a wall
LOW_RADIUS = 0.35        # the same for low things; less, because the next steps of a stair are in reach there
AROUND = [Vector((cos(i * pi / 6), 0, sin(i * pi / 6))) for i in range(12)]
HEADROOM = 1.6
CLIMB = 1.0              # rise over run a link may have
GROUPS = 16
NEIGHBOURS = [(1, 0), (0, 1), (1, 1), (1, -1)]
DOOR = 3                 # the flag of a point at the ground outside
MAX_DOORS = 64           # flagged points the game takes
ENTRANCE_REACH = 2.5     # how far an entrance may be from the net
UP = Vector((0, 1, 0))


class Net:
    def __init__(self, building):
        self.tree = building.tree
        self.floor = [f.floor for f in building.solid]
        self.low, self.high = building.low(), building.high()
        self.points = []             # places, 0.2 above the floor
        self.columns = {}            # (i, k) -> numbers of the points in that column
        self.links = []              # per point: {other point: length}

    def surfaces(self, x, z):
        """The heights of every floor under the sky at x, z, also the ones under other floors."""
        result = []
        y = self.high.y + 1
        while True:
            place, _normal, index, _distance = self.tree.ray_cast(Vector((x, y, z)), -UP, y - self.low.y + 1)
            if place is None:
                return result
            if self.floor[index] and (not result or result[-1] - place.y > 0.3):
                result.append(place.y)
            y = place.y - 0.01

    def too_near(self, point):
        """How far and where to a point has to be pushed to get away from what is around it; None: far enough."""
        worst, push = 0.01, None
        for height in (0.75, 1.1, 1.5):
            start = point + UP * (height - ABOVE)
            for way in AROUND:
                place, _normal, _index, distance = self.tree.ray_cast(start, way, RADIUS)
                if place is not None and RADIUS - distance > worst:
                    worst, push = RADIUS - distance, way * (distance - RADIUS)
        return push

    def standing(self, point):
        """The place next to a point of the fine net where somebody can stand (the point itself where there is room,
        else pushed away from the walls, at most half way to the next point), or None."""
        place = point.copy()
        for _try in range(4):
            push = self.too_near(place)
            if push is None:
                break
            place += push
        else:
            if self.too_near(place) is not None:
                return None
        if place != point:
            if max(abs(place.x - point.x), abs(place.z - point.z)) > FINE / 2 + 0.01:
                return None
            ground, _normal, index, _distance = self.tree.ray_cast(place + UP * 0.4, -UP, 1.2)
            if ground is None or not self.floor[index]:
                return None
            place.y = ground.y + ABOVE
        if self.tree.ray_cast(place, UP, HEADROOM)[0] is not None:
            return None
        if self.tree.find_nearest(place + UP * (0.55 - ABOVE), LOW_RADIUS)[0] is not None:
            return None
        return place

    def free(self, a, b):
        """Whether somebody can walk from a to b: no wall between (looked for at the knees and the chest, and on
        both sides), and floor under the middle."""
        way = b - a
        flat = Vector((way.x, 0, way.z))
        if abs(way.y) > CLIMB * flat.length + 0.05:
            return False
        side = Vector((-flat.z, 0, flat.x)).normalized() * (RADIUS * 0.8)
        for height in (0.35, 1.0):
            for offset in (Vector(), side, -side):
                start = a + UP * height + offset
                if self.tree.ray_cast(start, way.normalized(), way.length)[0] is not None:
                    return False
        place, _normal, index, _distance = self.tree.ray_cast((a + b) / 2 + UP * 0.4, -UP, 1.0)
        return place is not None and self.floor[index]

    def build(self):
        for i in range(int(self.low.x // FINE), int(self.high.x // FINE) + 2):
            for k in range(int(self.low.z // FINE), int(self.high.z // FINE) + 2):
                x, z = i * FINE + 0.01, k * FINE + 0.01     # a little off, so as not to look along the walls' faces
                for y in self.surfaces(x, z):
                    point = self.standing(Vector((x, y + ABOVE, z)))
                    if point is not None:
                        self.columns.setdefault((i, k), []).append(len(self.points))
                        self.points.append(point)
        self.links = [{} for _ in self.points]
        for (i, k), numbers in self.columns.items():
            for di, dk in NEIGHBOURS:
                for a in numbers:
                    for b in self.columns.get((i + di, k + dk), ()):
                        if self.free(self.points[a], self.points[b]):
                            self.join(a, b)

    def join(self, a, b):
        self.links[a][b] = self.links[b][a] = (self.points[a] - self.points[b]).length


def islands(points, links):
    """Number of the connected piece each of the points is in."""
    piece, count = {}, 0
    for start in points:
        if start in piece:
            continue
        count += 1
        number = piece[start] = count
        work = [start]
        while work:
            for other in links.get(work.pop(), ()):
                if other not in piece:
                    piece[other] = number
                    work.append(other)
    return piece


def coarse(net):
    """The net that is written: {point: set of linked points}. Every second point of the fine one, its links
    where the way over the fine one is free, and the shortest ways that hold it together."""
    chosen = {}
    place = {n: column for column, numbers in net.columns.items() for n in numbers}
    for n, (i, k) in place.items():
        if i % 2 == 0 and k % 2 == 0:
            chosen[n] = set()
    for n in list(chosen):
        i, k = place[n]
        for di, dk in NEIGHBOURS:
            for middle in net.links[n]:
                if place[middle] != (i + di, k + dk):
                    continue
                for other in net.links[middle]:
                    if other in chosen and place[other] == (i + 2 * di, k + 2 * dk):
                        chosen[n].add(other)
                        chosen[other].add(n)
    # Pieces of it that hang together in the fine net are joined by the shortest ways between them.
    while True:
        piece = islands(chosen, chosen)
        distance = {n: 0.0 for n in chosen}
        source = {n: n for n in chosen}
        before = {}
        queue = [(0.0, n) for n in chosen]
        heapq.heapify(queue)
        best = None
        while queue:
            d, n = heapq.heappop(queue)
            if d > distance[n]:
                continue
            for other, length in net.links[n].items():
                if other in source and piece[source[other]] != piece[source[n]]:
                    total = d + length + distance[other]
                    if best is None or total < best[0]:
                        best = (total, n, other)
                if d + length < distance.get(other, 1e30):
                    distance[other] = d + length
                    source[other] = source[n]
                    before[other] = n
                    heapq.heappush(queue, (d + length, other))
        if best is None:
            return chosen
        _total, a, b = best
        path = [a]
        while path[-1] in before:
            path.append(before[path[-1]])
        path.reverse()
        path.append(b)
        while path[-1] in before:
            path.append(before[path[-1]])
        for a, b in zip(path, path[1:]):
            chosen.setdefault(a, set()).add(b)
            chosen.setdefault(b, set()).add(a)


def lines(building):
    """The .bld's lines for the walk points, and a line for the report."""
    net = Net(building)
    net.build()
    chosen = coarse(net)
    flags = {}
    for name, place in building.entrances:
        point = place + UP * ABOVE
        near = sorted((n for n in range(len(net.points)) if (net.points[n] - point).length < ENTRANCE_REACH),
                      key=lambda n: (net.points[n] - point).length)
        joined = [n for n in near[:24] if n in chosen and entrance_free(net, point, net.points[n])][:3]
        if not joined:     # the written net has nothing near: the nearest fine point, and the way from it
            joined = [n for n in near if entrance_free(net, point, net.points[n])][:1]
            if joined:
                attach(net, chosen, joined[0])
        if not joined:
            building.warnings.append(f'the entrance "{name}" is further than {ENTRANCE_REACH} from any floor a creature can stand on, '
                                     "or a wall is between: creatures will not come in there")
            continue
        number = len(net.points)
        net.points.append(point)
        net.links.append({})
        chosen[number] = set(joined)
        for n in joined:
            chosen[n].add(number)
        flags[number] = DOOR
    if len(flags) > MAX_DOORS:
        building.warnings.append(f"{len(flags)} entrances are marked; the game takes {MAX_DOORS} a building")
    # A piece without an entrance is of no use to the game, unless nothing has one.
    piece = islands(chosen, chosen)
    if flags:
        reached = {piece[n] for n in flags}
        lost = [n for n in chosen if piece[n] not in reached]
        chosen = {n: others for n, others in chosen.items() if piece[n] in reached}
        for height in building.floors:
            here = [n for n in lost if abs(net.points[n].y - ABOVE - height) < 0.5]
            if len(here) >= 8 and not any(abs(net.points[n].y - ABOVE - height) < 0.5 for n in chosen):
                building.warnings.append(f"creatures cannot reach the floor at {height:.2f} from any entrance (no stairs they can walk, or "
                                         "a way narrower than 1.4)")
    chosen = {n: others for n, others in chosen.items() if others}
    if not chosen:
        building.warnings.append("no walk points: there is no floor wide enough for a creature to stand on")
        return [], "no walk points"
    return text(net, chosen, flags), (f"{len(chosen)} walk points, {sum(map(len, chosen.values())) // 2} ways between them, "
                                      f"{len(flags)} entrance{'' if len(flags) == 1 else 's'}")


def entrance_free(net, a, b):
    """Whether the way from an entrance on the ground to a point of the net is free (the ground itself is not
    part of the building, so only walls are looked for)."""
    for height in (0.6, 1.2):
        start, end = a + UP * height, b + UP * height
        if net.tree.ray_cast(start, (end - start).normalized(), (end - start).length)[0] is not None:
            return False
    return True


def attach(net, chosen, start):
    """Adds a point of the fine net to the written one with the shortest way to it."""
    distance, before, queue = {start: 0.0}, {}, [(0.0, start)]
    chosen_before = set(chosen)
    chosen.setdefault(start, set())
    while queue:
        d, n = heapq.heappop(queue)
        if n in chosen_before:
            while n in before:
                chosen.setdefault(n, set()).add(before[n])
                chosen.setdefault(before[n], set()).add(n)
                n = before[n]
            return
        for other, length in net.links[n].items():
            if d + length < distance.get(other, 1e30):
                distance[other] = d + length
                before[other] = n
                heapq.heappush(queue, (d + length, other))


def text(net, chosen, flags):
    places = {n: net.points[n] for n in chosen}
    low = [min(p[a] for p in places.values()) for a in range(3)]
    high = [max(p[a] for p in places.values()) for a in range(3)]

    def cell(value, axis):
        width = (high[axis] - low[axis]) / GROUPS or 1.0
        return min(GROUPS - 1, max(0, int((value - low[axis]) / width)))

    groups = {}
    for n, place in places.items():
        groups.setdefault(cell(place.z, 2) * GROUPS + cell(place.x, 0), []).append(n)
    order = [n for group in sorted(groups) for n in sorted(groups[group], key=lambda n: (places[n].z, places[n].x, places[n].y))]
    number = {n: i for i, n in enumerate(order)}
    result = [f"build_start_ways {len(order)} {max(map(len, groups.values()))}",
              "build_ways_box 16 " + " ".join(f"{v:.6f}" for v in low + high)]
    for group in range(GROUPS * GROUPS):
        result.append(f"build_ways_group {group}")
        for n in sorted(groups.get(group, ()), key=number.get):
            p = places[n]
            result.append(f"build_waypoint {number[n]} {p.x:.6f} {p.y:.6f} {p.z:.6f} {flags.get(n, 0)}")
    most = max(len(others) for others in chosen.values())
    result += ["", f"build_waylink_start {sum(map(len, chosen.values()))} {max(1, most - 1)}"]
    for n in order:
        result += [f"build_waylink {number[n]} {other}" for other in sorted(number[o] for o in chosen[n])]
    return result + ["build_end_ways", ""]
