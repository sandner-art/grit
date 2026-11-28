# SPDX-License-Identifier: GPL-3.0-or-later
"""v0.6 decal library: one list of everything that can be placed as a decal.

Sources, in this order:
  * the bundled sample atlas (ids = the cell names, e.g. 'warning_stripes'),
  * the user's decal folder (preference 'Decal Folder'): atlas .json files ('<atlas>/<cell>') and loose images
    ('file:<name>'), where files that share a stem are one decal: sign.png, sign_normal.png, sign_height.png,
    sign_roughness.png, sign_alpha.png,
  * images imported into the .blend with 'Import Decals' ('img:<image>' or 'img:<image>#<n>' for grid cells). These
    are packed, so they travel with the file.

An image without an alpha channel still works: the alpha mode says where the decal is (image alpha, white, black,
or everywhere). AUTO looks at the pixels. Imported decals are cropped to their content.
"""
import json
import os

import bpy
import numpy as np

from . import library as texlib

ATLAS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "textures", "decals")
ATLAS_JSON = os.path.join(ATLAS_DIR, "grit_decal_atlas.json")
LIB_PROP = "grit_decal_lib"          # json on an Image: {"alpha_mode", "cells": [{name, rect, aspect}], "maps": {}}
INFO_PROP = "grit_decal_info"        # cached analysis of a folder image
ROLES = ("color", "normal", "height", "roughness", "alpha")
ROLE_SUFFIX = {
    "color": ("_color", "_colour", "_albedo", "_basecolor", "_base_color", "_diffuse", "_diff", "_col"),
    "normal": ("_normal", "_normal_gl", "_nrm", "_nor"),
    "height": ("_height", "_displacement", "_disp", "_bump"),
    "roughness": ("_roughness", "_rough"),
    "alpha": ("_alpha", "_mask", "_opacity"),
}
ALPHA_MODES = [
    ("AUTO", "Auto", "Image alpha if it has one; a black-and-white image becomes a mask; anything else is opaque"),
    ("ALPHA", "Image Alpha", "The alpha channel says where the decal is"),
    ("LUMA", "White = Decal", "Bright pixels are the decal, black is transparent (masks, white-on-black art)"),
    ("LUMA_INV", "Black = Decal", "Dark pixels are the decal, white is transparent (scans, black-on-white art)"),
    ("OPAQUE", "Opaque", "The whole rectangle is the decal"),
]
_previews = None
_cache = {"key": None, "entries": [], "items": []}
_atlas_cache = {}


# ------------------------------------------------------------------------------------------------ helpers
def _prefs():
    return texlib._prefs()


def user_dir():
    p = _prefs()
    d = bpy.path.abspath(getattr(p, "user_decal_dir", "") or "") if p else ""
    return d if d and os.path.isdir(d) else ""


def split_role(stem):
    """'sign_normal' -> ('sign', 'normal'); a stem without a known suffix is the colour map."""
    low = stem.lower()
    best = None
    for role, sufs in ROLE_SUFFIX.items():
        for s in sufs:
            if low.endswith(s) and len(low) > len(s) and (best is None or len(s) > len(best[1])):
                best = (role, s)
    if best:
        return stem[:-len(best[1])], best[0]
    return stem, "color"


def load_atlas(path=ATLAS_JSON):
    """Atlas description: {'maps': {albedo, normal, height}, 'cells': [{name, rect [u0 v0 u1 v1], aspect}], 'dir'}."""
    path = os.path.abspath(path)
    mtime = os.path.getmtime(path)
    hit = _atlas_cache.get(path)
    if hit is None or hit[0] != mtime:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data["dir"] = os.path.dirname(path)
        data["path"] = path
        _atlas_cache[path] = (mtime, data)
    return _atlas_cache[path][1]


def pixels(img):
    """RGBA float array (h, w, 4), row 0 at the bottom (the same way up as UVs)."""
    w, h = img.size
    a = np.empty(w * h * 4, np.float32)
    if w and h:
        img.pixels.foreach_get(a)
    return a.reshape(h, w, 4)


def _luma(a):
    return a[..., 0] * 0.2126 + a[..., 1] * 0.7152 + a[..., 2] * 0.0722


def guess_alpha_mode(a):
    """ALPHA if the alpha channel is used, LUMA / LUMA_INV for a black-and-white image (by its border colour),
    otherwise OPAQUE."""
    if a.size == 0:
        return "OPAQUE"
    if float(a[..., 3].min()) < 0.98:
        return "ALPHA"
    gray = float(np.abs(a[..., 0] - a[..., 1]).mean() + np.abs(a[..., 1] - a[..., 2]).mean()) < 0.02
    lum = _luma(a)
    two_tone = float(np.minimum(lum, 1.0 - lum).mean()) < 0.2 and float(lum.std()) > 0.05
    if gray and two_tone:
        border = np.concatenate([lum[0], lum[-1], lum[:, 0], lum[:, -1]])
        return "LUMA_INV" if float(np.median(border)) > 0.5 else "LUMA"
    return "OPAQUE"


def content_mask(a, mode):
    if mode == "ALPHA":
        return a[..., 3] > 0.02
    if mode == "LUMA":
        return _luma(a) > 0.04
    if mode == "LUMA_INV":
        return _luma(a) < 0.96
    return np.ones(a.shape[:2], bool)


def content_rect(a, mode, rect=(0.0, 0.0, 1.0, 1.0), pad=2):
    """UV rectangle of the visible content inside `rect` (None if that part of the image is empty)."""
    h, w = a.shape[:2]
    x0, x1 = int(round(rect[0] * w)), int(round(rect[2] * w))
    y0, y1 = int(round(rect[1] * h)), int(round(rect[3] * h))
    m = content_mask(a[y0:y1, x0:x1], mode)
    if not m.any():
        return None
    ys, xs = np.where(m.any(axis=1))[0], np.where(m.any(axis=0))[0]
    cx0, cx1 = max(x0 + int(xs[0]) - pad, x0), min(x0 + int(xs[-1]) + 1 + pad, x1)
    cy0, cy1 = max(y0 + int(ys[0]) - pad, y0), min(y0 + int(ys[-1]) + 1 + pad, y1)
    return (cx0 / w, cy0 / h, cx1 / w, cy1 / h)


def rect_aspect(img, rect):
    w, h = img.size
    return (w * (rect[2] - rect[0])) / max(h * (rect[3] - rect[1]), 1e-9) if w and h else 1.0


def analyse(img, alpha_mode="AUTO", cols=1, rows=1, crop=True, name=None):
    """Alpha mode and cells of an image: {'alpha_mode', 'cells': [{name, rect, aspect}]}. Grid cells are numbered
    in reading order (left to right, top to bottom); empty cells are dropped."""
    a = pixels(img)
    mode = guess_alpha_mode(a) if alpha_mode == "AUTO" else alpha_mode
    base = name or os.path.splitext(img.name)[0]
    cells = []
    for r in range(rows):
        for c in range(cols):
            rect = (c / cols, 1.0 - (r + 1) / rows, (c + 1) / cols, 1.0 - r / rows)
            if crop or cols * rows > 1:
                found = content_rect(a, mode, rect)
                if found is None:
                    if cols * rows > 1:
                        continue
                    found = rect
                rect = found if crop else rect
            n = base if cols * rows == 1 else f"{base} {len(cells) + 1:02d}"
            cells.append({"name": n, "rect": [round(float(v), 6) for v in rect],
                          "aspect": round(rect_aspect(img, rect), 4)})
    return {"alpha_mode": mode, "cells": cells}


# ------------------------------------------------------------------------------------------------ entries
def _entry(id_, label, source, **kw):
    e = {"id": id_, "label": label, "source": source, "kind": "image", "alpha_mode": "ALPHA",
         "rect": (0.0, 0.0, 1.0, 1.0), "aspect": 1.0, "maps": {}}
    e.update(kw)
    return e


def _atlas_entries(path, bundled):
    try:
        at = load_atlas(path)
    except (OSError, ValueError, KeyError):
        return []
    stem = os.path.splitext(os.path.basename(path))[0]
    maps = {}
    for role, key in (("color", "albedo"), ("normal", "normal"), ("height", "height"), ("roughness", "roughness"),
                      ("alpha", "alpha")):
        if at.get("maps", {}).get(key):
            maps[role] = os.path.join(at["dir"], at["maps"][key])
    out = []
    for c in at.get("cells", []):
        out.append(_entry(c["name"] if bundled else f"{stem}/{c['name']}",
                          c["name"].replace("_", " ").title(), "bundled" if bundled else "atlas",
                          kind=c.get("kind", "image"), rect=tuple(c["rect"]), aspect=c.get("aspect", 1.0),
                          maps=dict(maps), alpha_mode=at.get("alpha_mode", "ALPHA"), atlas=at["path"]))
    return out


def _folder_entries(folder):
    out, used, groups = [], set(), {}
    names = sorted(os.listdir(folder))
    for f in names:
        if f.lower().endswith(".json"):
            got = _atlas_entries(os.path.join(folder, f), bundled=False)
            out += got
            for e in got:
                used.update(os.path.abspath(p) for p in e["maps"].values())
    for f in names:
        p = os.path.join(folder, f)
        if not f.lower().endswith(texlib.IMAGE_EXT) or os.path.abspath(p) in used or not os.path.isfile(p):
            continue
        base, role = split_role(os.path.splitext(f)[0])
        groups.setdefault(base, {}).setdefault(role, p)
    for base, maps in groups.items():
        out.append(_entry(f"file:{base}", base.replace("_", " ").strip().title() or base, "folder", maps=maps,
                          alpha_mode="AUTO", kind="detail" if "color" not in maps else "image"))
    return out


def _blend_entries():
    out = []
    for img in bpy.data.images:
        raw = img.get(LIB_PROP)
        if not raw:
            continue
        try:
            info = json.loads(raw)
        except ValueError:
            continue
        maps = {info.get("role", "color"): img}
        for role in ROLES:
            other = bpy.data.images.get(info.get("maps", {}).get(role, ""))
            if other is not None:
                maps[role] = other
        cells = info.get("cells", [])
        for i, c in enumerate(cells):
            out.append(_entry(f"img:{img.name}" if len(cells) == 1 else f"img:{img.name}#{i + 1}", c["name"],
                              "blend", rect=tuple(c["rect"]), aspect=c.get("aspect", 1.0), maps=dict(maps),
                              alpha_mode=info.get("alpha_mode", "ALPHA"),
                              kind="detail" if "color" not in maps else "image", image=img.name))
    return out


def _key():
    d = user_dir()
    try:
        stamp = tuple((f, os.path.getmtime(os.path.join(d, f))) for f in sorted(os.listdir(d))) if d else ()
    except OSError:
        stamp = ()
    return (d, stamp, tuple((i.name, i.get(LIB_PROP)) for i in bpy.data.images if i.get(LIB_PROP)))


def entries(refresh=False):
    """Every decal that can be placed. Cached until the folder or the imported images change."""
    key = _key()
    if refresh or _cache["key"] != key:
        out = _atlas_entries(ATLAS_JSON, bundled=True)
        d = user_dir()
        if d:
            out += _folder_entries(d)
        out += _blend_entries()
        seen, uniq = set(), []
        for e in out:
            if e["id"] not in seen:
                seen.add(e["id"])
                uniq.append(e)
        _cache.update(key=key, entries=uniq, items=[])
    return _cache["entries"]


def get(key):
    """Entry by id, or by index into the bundled atlas (the 0.3 API: cell=0)."""
    es = entries()
    if isinstance(key, int):
        bundled = [e for e in es if e["source"] == "bundled"]
        return bundled[key % len(bundled)]
    for e in es:
        if e["id"] == key:
            return e
    raise KeyError(f"no decal '{key}' in the library")


def _load(path_or_img, noncolor):
    if isinstance(path_or_img, bpy.types.Image):
        return path_or_img
    img = bpy.data.images.load(bpy.path.abspath(path_or_img), check_existing=True)
    if noncolor:
        img.colorspace_settings.name = "Non-Color"
    return texlib.keep_portable(img)


def resolve(entry):
    """Load an entry's images. Returns {'images': {role: Image}, 'rect', 'aspect', 'alpha_mode', 'label', 'kind'}."""
    images = {role: _load(src, role != "color") for role, src in entry["maps"].items()}
    rect, aspect, mode = tuple(entry["rect"]), entry["aspect"], entry["alpha_mode"]
    if entry["source"] == "folder":
        main = images.get("alpha") or images.get("color") or next(iter(images.values()))
        raw = main.get(INFO_PROP)
        info = json.loads(raw) if raw else None
        if info is None:
            if "color" in images or "alpha" in images:
                info = analyse(main, "LUMA" if "alpha" in images and main == images["alpha"] else "AUTO")
            else:
                info = {"alpha_mode": "OPAQUE", "cells": [{"rect": [0, 0, 1, 1], "aspect": rect_aspect(main, rect)}]}
            main[INFO_PROP] = json.dumps(info)
        c = info["cells"][0] if info["cells"] else {"rect": [0, 0, 1, 1], "aspect": 1.0}
        rect, aspect = tuple(c["rect"]), c["aspect"]
        mode = "ALPHA" if "alpha" in images and info["alpha_mode"] != "OPAQUE" and main != images.get("alpha") \
            else info["alpha_mode"]
        if "alpha" in images:
            mode = "MAP"
    elif "alpha" in images:
        mode = "MAP"
    return {"images": images, "rect": rect, "aspect": aspect, "alpha_mode": mode, "label": entry["label"],
            "kind": entry["kind"]}


# ------------------------------------------------------------------------------------------------ import
def import_images(paths, alpha_mode="AUTO", cols=1, rows=1, crop=True, pack=True):
    """Add image files to the .blend's decal library. Files that share a stem (sign.png + sign_normal.png ...) are
    one decal; companions lying next to a picked file are found on their own. cols/rows > 1 cut every colour image
    into a grid of decals. Returns the new library ids."""
    groups = {}
    for p in paths:
        p = bpy.path.abspath(p)
        if not os.path.isfile(p) or not p.lower().endswith(texlib.IMAGE_EXT):
            continue
        base, role = split_role(os.path.splitext(os.path.basename(p))[0])
        groups.setdefault((os.path.dirname(p), base), {})[role] = p
    for (folder, base), maps in groups.items():      # companions the user did not pick
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for f in names:
            b, role = split_role(os.path.splitext(f)[0])
            if b == base and role not in maps and f.lower().endswith(texlib.IMAGE_EXT):
                maps[role] = os.path.join(folder, f)
    ids = []
    for (folder, base), maps in sorted(groups.items()):
        imgs = {}
        for role, p in maps.items():
            img = bpy.data.images.load(p, check_existing=True)
            if role != "color":
                img.colorspace_settings.name = "Non-Color"
            img.use_fake_user = True
            if pack and img.packed_file is None:
                try:
                    img.pack()
                except RuntimeError:
                    pass
            imgs[role] = img
        main_role = "color" if "color" in imgs else ("alpha" if "alpha" in imgs else next(iter(imgs)))
        main = imgs[main_role]
        if main_role == "color" and "alpha" in imgs:
            info = analyse(imgs["alpha"], "LUMA", cols, rows, crop, name=base)
        elif main_role in ("color", "alpha"):
            info = analyse(main, "LUMA" if main_role == "alpha" and alpha_mode == "AUTO" else alpha_mode,
                           cols, rows, crop, name=base)
        else:                                             # normal / height only: a detail decal
            info = analyse(main, "OPAQUE", cols, rows, False, name=base)
        info["role"] = main_role
        info["maps"] = {role: i.name for role, i in imgs.items() if i != main}
        main[LIB_PROP] = json.dumps(info)
        n = len(info["cells"])
        ids += [f"img:{main.name}" if n == 1 else f"img:{main.name}#{i + 1}" for i in range(n)]
    entries(refresh=True)
    return ids


def remove(key):
    """Take an imported decal out of the library (its images stay in the file while something uses them).
    Returns False for bundled and folder decals, which are not stored in the .blend."""
    try:
        e = get(key)
    except KeyError:
        return False
    if e["source"] != "blend":
        return False
    img = bpy.data.images.get(e["image"])
    if img is None:
        return False
    for other in [img] + [bpy.data.images.get(n) for n in json.loads(img[LIB_PROP]).get("maps", {}).values()]:
        if other is not None:
            other.use_fake_user = False
    del img[LIB_PROP]
    entries(refresh=True)
    return True


# ------------------------------------------------------------------------------------------------ thumbnails
def write_thumb(src, rect, dst, size=128):
    """Save the `rect` part of an image (path or Image) as a small PNG. Used for atlas and grid cells."""
    own = not isinstance(src, bpy.types.Image)
    img = bpy.data.images.load(src, check_existing=False) if own else src
    try:
        a = pixels(img)
        h, w = a.shape[:2]
        x0, x1 = int(rect[0] * w), max(int(rect[2] * w), int(rect[0] * w) + 1)
        y0, y1 = int(rect[1] * h), max(int(rect[3] * h), int(rect[1] * h) + 1)
        crop = a[y0:y1, x0:x1]
        step = max(1, int(np.ceil(max(crop.shape[0], crop.shape[1]) / size)))
        crop = np.ascontiguousarray(crop[::step, ::step])
        out = bpy.data.images.new("__grit_thumb", crop.shape[1], crop.shape[0], alpha=True)
        out.pixels.foreach_set(crop.ravel())
        out.filepath_raw = dst
        out.file_format = "PNG"
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        out.save()
        bpy.data.images.remove(out)
    finally:
        if own:
            bpy.data.images.remove(img)
    return dst


def _icon(entry):
    global _previews
    if bpy.app.background:
        return 0
    try:
        src = entry["maps"].get("color") or entry["maps"].get("alpha") or next(iter(entry["maps"].values()))
        whole = tuple(round(v, 4) for v in entry["rect"]) == (0.0, 0.0, 1.0, 1.0)
        if isinstance(src, bpy.types.Image) and whole:
            return src.preview_ensure().icon_id
        if _previews is None:
            from bpy.utils import previews
            _previews = previews.new()
        if entry["id"] in _previews:
            return _previews[entry["id"]].icon_id
        path = src if not isinstance(src, bpy.types.Image) else None
        if not whole or path is None:
            safe = "".join(ch if ch.isalnum() else "_" for ch in entry["id"])
            path = write_thumb(src, entry["rect"], os.path.join(bpy.app.tempdir, "grit_decal_thumbs", safe + ".png"))
        return _previews.load(entry["id"], path, "IMAGE").icon_id
    except Exception:
        return 0


def enum_items(self=None, context=None):
    """Enum items for the whole library (cached: Blender needs the strings to stay referenced)."""
    es = entries()
    if not _cache["items"]:
        tag = {"bundled": "Bundled", "atlas": "Decal folder atlas", "folder": "Decal folder", "blend": "This file"}
        items = [(e["id"], e["label"], f"{tag[e['source']]}: {e['id']}", _icon(e), i) for i, e in enumerate(es)]
        _cache["items"] = items or [("NONE", "No decals", "", 0, 0)]
    return _cache["items"]


def clear_previews():
    global _previews
    if _previews is not None:
        from bpy.utils import previews
        previews.remove(_previews)
        _previews = None
    _cache.update(key=None, entries=[], items=[])
