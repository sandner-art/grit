# SPDX-License-Identifier: GPL-3.0-or-later
"""Imperfection / pattern map library: bundled textures + optional user folder (e.g. the repo's imperfections/)."""

import os
import bpy

ADDON_DIR = os.path.dirname(os.path.abspath(__file__))
BUNDLED_DIR = os.path.join(ADDON_DIR, "textures")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".exr", ".webp")

_previews = None
_items_cache = {"key": None, "items": []}


def _prefs():
    try:
        return bpy.context.preferences.addons[__package__].preferences
    except (KeyError, AttributeError):
        return None


def search_dirs():
    dirs = [BUNDLED_DIR]
    p = _prefs()
    if p and p.user_texture_dir:
        d = bpy.path.abspath(p.user_texture_dir)
        if os.path.isdir(d):
            dirs.append(d)
    return dirs


def list_maps(kind=None):
    """[(path, display_name)]. kind='ornament' keeps only ornament/pattern masks."""
    out, seen = [], set()
    for d in search_dirs():
        for root, dirs, files in os.walk(d):
            if os.path.abspath(d) == os.path.abspath(BUNDLED_DIR):
                dirs[:] = [x for x in dirs if x not in ("decals", "base")]   # v0.3 decal atlas / base textures
            for f in sorted(files):
                if not f.lower().endswith(IMAGE_EXT) or f in seen:
                    continue
                is_orn = f.startswith("ornament")
                if kind == "ornament" and not is_orn:
                    continue
                if kind == "imperfection" and is_orn:
                    continue
                seen.add(f)
                out.append((os.path.join(root, f), os.path.splitext(f)[0]))
    return out


def _preview(path):
    global _previews
    if bpy.app.background:
        return 0
    if _previews is None:
        from bpy.utils import previews
        _previews = previews.new()
    if path not in _previews:
        try:
            _previews.load(path, path, "IMAGE")
        except Exception:
            return 0
    return _previews[path].icon_id


def enum_items(kind):
    key = (kind, tuple(search_dirs()))
    items = []
    for i, (path, name) in enumerate(list_maps(kind)):
        label = name.replace("imperf_", "").replace("ornament_", "").replace("_", " ")
        items.append((path, label, path, _preview(path), i))
    if not items:
        items = [("NONE", "No maps found", "", 0, 0)]
    _items_cache[key] = items  # keep a reference (Blender enum callback requirement)
    return items


def default_map(name_part, kind="imperfection"):
    for path, name in list_maps(kind):
        if name_part in name:
            return path
    maps = list_maps(kind)
    return maps[0][0] if maps else None


def keep_portable(img):
    """Pack an image that lives inside the add-on folder into the .blend (preference 'Pack Bundled Textures'), so
    the file still renders on a machine without Grit or after the extension moves. User-folder images stay linked."""
    p = _prefs()
    if img is None or img.packed_file is not None or (p is not None and not getattr(p, "pack_bundled", True)):
        return img
    try:
        path = os.path.normpath(bpy.path.abspath(img.filepath))
        if os.path.commonpath([path, ADDON_DIR]) == ADDON_DIR and os.path.exists(path):
            img.pack()
    except (ValueError, RuntimeError):
        pass
    return img


def load_image(path, colorspace="Non-Color"):
    if not path or path == "NONE" or not os.path.exists(path):
        return None
    for img in bpy.data.images:
        if img.filepath and os.path.normpath(bpy.path.abspath(img.filepath)) == os.path.normpath(path):
            return keep_portable(img)
    img = bpy.data.images.load(path, check_existing=True)
    try:
        img.colorspace_settings.name = colorspace
    except TypeError:
        pass
    return keep_portable(img)


def unregister():
    global _previews
    if _previews is not None:
        from bpy.utils import previews
        previews.remove(_previews)
        _previews = None
