"""Where the game and its DomRenderer folders are.

The game folder is the add-on preference "Game folder" when it is set; otherwise it is looked for: GOG's registry
entry for Dawn of Magic 2 (id 1839978015), then the usual install places. A folder counts when it holds
dawnofmagic2.exe.
"""
import os

import bpy

GAME_EXE = "dawnofmagic2.exe"
GOG_ID = "1839978015"
CANDIDATES = (
    r"C:\Program Files (x86)\GOG Galaxy\Games\Dawn of Magic 2",
    r"C:\Program Files\GOG Galaxy\Games\Dawn of Magic 2",
    r"C:\GOG Games\Dawn of Magic 2",
    r"C:\Program Files (x86)\Steam\steamapps\common\Dawn of Magic 2",
    r"C:\Program Files\Steam\steamapps\common\Dawn of Magic 2",
    r"D:\GOG Games\Dawn of Magic 2",
    r"D:\SteamLibrary\steamapps\common\Dawn of Magic 2",
)

_found = None


def is_game_folder(folder):
    return bool(folder) and os.path.isfile(os.path.join(folder, GAME_EXE))


def _from_registry():
    try:
        import winreg
    except ImportError:
        return ""
    for view in (r"SOFTWARE\WOW6432Node\GOG.com\Games", r"SOFTWARE\GOG.com\Games"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, view + "\\" + GOG_ID) as key:
                return winreg.QueryValueEx(key, "path")[0]
        except OSError:
            continue
    return ""


def find_game_folder():
    """The game folder found on this computer ("" when none), looked for once per Blender session."""
    global _found
    if _found is None:
        _found = ""
        for folder in (_from_registry(),) + CANDIDATES:
            if is_game_folder(folder):
                _found = folder
                break
    return _found


def prefs():
    """The add-on's preferences, or None (e.g. registered by a script without enabling the add-on)."""
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def game_folder():
    p = prefs()
    if p and p.game_folder:
        return os.path.normpath(bpy.path.abspath(p.game_folder))
    return find_game_folder()


def renderer_folder(kind):
    """<game>\\mods\\DomRenderer\\<kind> (shaders, materials, models, textures), or "" without a game folder."""
    game = game_folder()
    return os.path.join(game, "mods", "DomRenderer", kind) if game else ""


def shader_folders():
    """Where shaders are looked for, in order: the game's shaders folder, then the preference "Extra shader
    folder"."""
    folders = [renderer_folder("shaders")]
    p = prefs()
    if p and p.shader_folder:
        folders.append(os.path.normpath(bpy.path.abspath(p.shader_folder)))
    return [f for f in folders if f]
