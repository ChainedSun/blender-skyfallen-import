"""What stands in a building besides the house itself: lamps and doors (the "DoM Building" panel).

Both are the game's own ways, as its buildings write them in their .bld; nothing of ours runs for them.

A lamp is a Blender light: build_omnilight (place, reach, colour, how much it flickers), and, if it is a fire, the game's flame
(an emitter) and its crackling (a sound emitter).

A door is a mesh that the house does not contain: a model of its own with its own collision, which turns round its origin, the
hinge. In the .bld it is a "mover" with two states (shut, open) and a box around it (a "charzone trigger") that calls the one
or the other when a character comes into it or the last one leaves it.
"""
import os
from math import pi, radians

import numpy as np
from mathutils import Vector

from . import cms
from . import dds
from . import export_geometry as geometry_out

FLAMES = {"SMALL": ("fire_real01", "torch"), "LARGE": ("fire_city", "bonfire1")}     # the game's particles and sound
FLAME_UNDER = 0.4            # the flame starts this far under its light
DOOR_REACH = 2.0             # a door opens for who is this near
OPENS_IN, SHUTS_IN = 0.4, 0.6     # seconds


def is_door_name(name):
    """"door", "door 2", "door_front" ... but not "doorframe", "door frame", "doorway", "doorstep"."""
    rest = name.lower()[4:].lstrip(" _-.")
    return name.lower().startswith("door") and not rest.startswith(("frame", "way", "step", "post"))


def door_of(obj, roles):
    """The door an object belongs to: itself, or the one it hangs on (a handle, parented to it)."""
    while obj is not None:
        if roles.get(obj) == "DOOR":
            return obj
        obj = obj.parent
    return None


class Door:
    def __init__(self, obj, hinge):
        self.obj, self.hinge, self.faces = obj, hinge, []

    def box(self):
        points = [p for face in self.faces for p in face.points]
        return (Vector([min(p[a] for p in points) for a in range(3)]), Vector([max(p[a] for p in points) for a in range(3)]))

    def check(self, warnings):
        low, high = self.box()
        width = max(high.x - low.x, high.z - low.z)
        across = 0 if high.x - low.x >= high.z - low.z else 2
        from_edge = min(abs(self.hinge[across] - low[across]), abs(self.hinge[across] - high[across]))
        if from_edge > 0.25 * width:
            warnings.append(f'the door "{self.obj.name}" turns round its origin, which is not at its edge: put the 3D cursor on the hinge '
                            "and use Object > Set Origin > Origin to 3D Cursor")


def place(x, y, z, turn=0.0):
    return f"build_properties {x:.6f} {y:.6f} {z:.6f} 1.000000 {turn:.6f} 0.000000 0.000000"


def lamp_lines(lamps):
    """lamps: (Blender object, place)."""
    lines = []
    for number, (obj, at) in enumerate(lamps):
        settings = obj.dom_building
        red, green, blue = (min(1.0, max(0.0, c)) for c in dds.to_srgb(np.array(obj.data.color)))
        fire = FLAMES.get(settings.flame)
        flickers = settings.flicker or fire is not None
        lines += [f"build_omnilight {at.x:.6f} {at.y:.6f} {at.z:.6f} {settings.reach:.6f} {red:.6f} {green:.6f} {blue:.6f} 0 1 "
                  f"{0.2 if flickers else 0.0:.6f}",
                  f"build_omnilight_properties {4.0 if flickers else 1.0:.6f}", "build_objectflag 0"]
        if fire is None:
            continue
        particles, sound = fire
        lines += [f'build_start_emitter "{particles}.ptb"', "build_emitter_flags 1", place(at.x, at.y - FLAME_UNDER, at.z),
                  f'build_objectname "{particles}#{number:3d}" 0', "build_objectflag 0",
                  f'build_start_soundemitter "{sound}" 1.000000 1.000000 1.000000 20.000000 20.000000', "build_sound_flags 0",
                  place(at.x, at.y, at.z), f'build_objectname "{sound}#{number:3d}" 0', "build_objectflag 0"]
    return lines


def door_lines(doors, stems):
    lines = []
    for number, (door, stem) in enumerate(zip(doors, stems)):
        low, high = door.box()
        low, high = low - Vector((DOOR_REACH, 0.3, DOOR_REACH)), high + Vector((DOOR_REACH, 0, DOOR_REACH))
        size, hinge = high - low, door.hinge
        opens, shuts = f"dom_open_{number + 1}", f"dom_shut_{number + 1}"
        # Blender's turn to the left is the game's to the right. The game's own files write 0 to 2 pi.
        turn = -radians(door.obj.dom_building.opens) % (2 * pi)
        lines += ["build_start_trigger_charzone", "build_trigger_charzone_flags 1",
                  f'build_trigger_charzone_events "{opens}" "{shuts}" 1 1',
                  f"build_trigger_charzone_box {size.x:.6f} {size.y:.6f} {size.z:.6f}",
                  f"build_trigger_charzone_position {low.x:.6f} {low.y:.6f} {low.z:.6f}",
                  f'build_objectname "Char zone trigger#{number:3d}" 1', "build_end_trigger_charzone",
                  f'build_start_mover "{stem}.bms"', "build_objectflag 0",
                  f'build_mover_addhandler 1 "{opens}" 0 "EVENT_HANDLER_DOOR" 1',
                  f'build_mover_addhandler 0 "{shuts}" 0 "EVENT_HANDLER_DOOR" 1',
                  'build_mover_state_sounds "door_close2" "door_close1"',
                  f"build_mover_addstate 0.000000 0.000000 0.000000 0.000000 0.000000 0.000000 {SHUTS_IN:.6f}",
                  'build_mover_state_sounds "door_open2" "door_open1"',
                  f"build_mover_addstate 0.000000 0.000000 0.000000 {turn:.6f} 0.000000 0.000000 {OPENS_IN:.6f}",
                  place(hinge.x, hinge.y, hinge.z), f'build_objectname "{stem}#{number + 1:3d}" 0']
    return lines


def write_door(door, stem, folder, pictures, collision_name):
    """The door's model and collision, as it stands shut, seen from its hinge."""
    slots, triangles = {}, []
    for face in door.faces:
        corners = [(corner[0] - door.hinge, *corner[1:]) for corner in face.corners]
        triangles.append((slots.setdefault(face.material, len(slots)), corners))
    materials, names = list(slots), ["outdoor"] * len(slots)
    textures = [pictures.name(m) for m in materials]
    path = os.path.join(folder, stem)
    with open(path + ".bms", "wb") as file:
        if not geometry_out.write_bms(file, triangles, materials, names, textures):
            raise ValueError(f'The door "{door.obj.name}" has too many corners for one model of the game ({geometry_out.MAX_STATIC_VERTICES})')
    with open(path + ".vmsp", "w", encoding="cp1251", errors="replace", newline="\r\n") as file:
        file.write(geometry_out.static_vmsp_text(materials, names, textures))
    solid = [tuple(tuple(corner[0]) for corner in corners) for _slot, corners in triangles]
    with open(os.path.join(folder, collision_name(stem)), "wb") as file:
        file.write(cms.write(cms.build({cms.OUTDOOR: solid})))
