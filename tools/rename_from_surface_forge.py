#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""One-off migration: rewrite Surface Forge identifiers to Grit in text files and file names.

    python tools/rename_from_surface_forge.py tests docs          # rewrite in place
    python tools/rename_from_surface_forge.py --dry-run tests     # only list what would change

The same rules were applied to the add-on source for 0.4.0. Run it on anything that still uses the old names
(tests, docs, example scripts). It does not touch .blend files: scenes saved with Surface Forge 0.3 keep their
"SF ..." node groups and sf_* attributes, which Grit does not recognise.
"""
import argparse
import os
import re

RULES = [
    (re.compile(r"surface_forge"), "grit"),
    (re.compile(r"SURFACE_FORGE"), "GRIT"),
    (re.compile(r"Surface Forge"), "Grit"),
    (re.compile(r"\b_SFPanel\b"), "_GritPanel"),
    (re.compile(r"\bSF_"), "GRIT_"),                    # SF_OT_..., SF_PT_..., SF_Preferences
    (re.compile(r"\bSF\b"), "Grit"),                    # "SF Edge Distance", "SF Bump", "SF bake"
    (re.compile(r"(?<![A-Za-z0-9])sf_"), "grit_"),      # sf_edge_d, __sf_bake, sf_decal_atlas.json
]
TEXT_EXT = {".py", ".toml", ".json", ".txt", ".md", ".rst", ".yml", ".yaml", ".cfg", ".ini"}
SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules"}
SELF = os.path.abspath(__file__)


def convert(text):
    for rx, repl in RULES:
        text = rx.sub(repl, text)
    return text


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    changed = renamed = 0
    for top in args.paths:
        walk = [(os.path.dirname(top) or ".", [], [os.path.basename(top)])] if os.path.isfile(top) else os.walk(top, topdown=False)
        for root, dirs, files in walk:
            if any(part in SKIP_DIRS for part in root.split(os.sep)):
                continue
            for name in files:
                path = os.path.join(root, name)
                if os.path.abspath(path) == SELF:
                    continue
                if os.path.splitext(name)[1].lower() in TEXT_EXT:
                    with open(path, encoding="utf-8") as f:
                        old = f.read()
                    new = convert(old)
                    if new != old:
                        changed += 1
                        print("edit  ", path)
                        if not args.dry_run:
                            with open(path, "w", encoding="utf-8") as f:
                                f.write(new)
                new_name = convert(name)
                if new_name != name:
                    renamed += 1
                    print("rename", path, "->", new_name)
                    if not args.dry_run:
                        os.rename(path, os.path.join(root, new_name))
    print(f"{changed} file(s) edited, {renamed} renamed" + (" (dry run)" if args.dry_run else ""))


if __name__ == "__main__":
    main()
