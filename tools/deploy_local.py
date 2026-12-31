#!/usr/bin/env python3
"""Update the local plugin in OrcaSlicer without uninstalling and reinstalling it.

Overwrites the installed copy of "Real-time G-code Monitor Local" with the freshly built one (dist/orca_playback_local.py).
Then, in OrcaSlicer, right-click the plugin in the Plugins window and choose Reload ("Delete cache and reload" if it
still shows the old behaviour). OrcaSlicer only clears the permissions it remembers for a plugin when the plugin is
installed again, so nothing has to be allowed twice.

  python3 tools/deploy_local.py              find the installed copy and update it
  python3 tools/deploy_local.py --build      build it first (python3 build.py --local), then update
  python3 tools/deploy_local.py --dry-run    only say what would happen
  python3 tools/deploy_local.py --data-dir DIR   OrcaSlicer's data folder, when it is not in the usual place
  python3 tools/deploy_local.py --target FILE    the installed file, when there is more than one candidate
  python3 tools/deploy_local.py --source FILE    the file to install (default: dist/orca_playback_local.py)

Only a plugin whose name is exactly "Real-time G-code Monitor Local" (or "Real G-code Playback Local", its name before
version 2.0.0) is ever replaced: the published plugin, and anything else in the plugin folder, is left alone.
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys

NAME = "Real-time G-code Monitor Local"
OLD_NAMES = ("Real G-code Playback Local",)   # earlier names of the local plugin: an install made under one is still ours
NAMES = (NAME,) + OLD_NAMES
ROOT = pathlib.Path(__file__).resolve().parent.parent


def data_dirs():
    """Where OrcaSlicer keeps its data, by platform."""
    home = pathlib.Path.home()
    if sys.platform == "darwin":
        return [home / "Library" / "Application Support" / "OrcaSlicer"]
    if sys.platform.startswith("win"):
        return [pathlib.Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming"))) / "OrcaSlicer"]
    return [home / ".config" / "OrcaSlicer", home / ".var" / "app" / "io.github.softfever.OrcaSlicer" / "config" / "OrcaSlicer"]


def header(path):
    """(name, version, description) from the plugin's PEP 723 block, None for a field that is missing."""
    fields = {"name": None, "version": None, "description": None}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for number, line in enumerate(handle):
                if number > 60 or (number and line.startswith("# ///")):
                    break
                m = re.match(r'^#\s*(name|version|description)\s*=\s*"(.*)"\s*$', line)
                if m:
                    fields[m.group(1)] = m.group(2)
    except OSError:
        pass
    return fields["name"], fields["version"], fields["description"]


def find_installed(data_dir, names=NAMES):
    """The installed plugin files with one of `names`: orca_plugins/<folder>/<entry>.py (not the cloud-subscribed ones, not plugin data)."""
    base = pathlib.Path(data_dir) / "orca_plugins"
    found = []
    if not base.is_dir():
        return found
    for folder in sorted(base.iterdir()):
        if not folder.is_dir() or folder.name.startswith((".", "_")) or folder.name == "plugin_data":
            continue
        for entry in sorted(folder.glob("*.py")):
            if header(entry)[0] in names:
                found.append(entry)
    return found


def build_number(description):
    """The build number a local build puts at the end of its description, or None for a copy made before there were numbers."""
    m = re.search(r"Build (\d+)\.?\s*$", description or "")
    return int(m.group(1)) if m else None


def describe(path):
    _name, version, description = header(path)
    n = build_number(description)
    return f"v{version or '?'}, " + (f"build {n}" if n is not None else "no build number (an older copy)")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Update the installed local plugin in place.", epilog=__doc__.split("\n\n")[1])
    ap.add_argument("--build", action="store_true", help="run `python3 build.py --local` first")
    ap.add_argument("--dry-run", action="store_true", help="say what would happen, change nothing")
    ap.add_argument("--data-dir", help="OrcaSlicer's data folder")
    ap.add_argument("--target", help="the installed plugin file to replace")
    ap.add_argument("--source", help="the plugin file to install (default: dist/orca_playback_local.py)")
    args = ap.parse_args(argv)

    source = pathlib.Path(args.source) if args.source else ROOT / "dist" / "orca_playback_local.py"
    if args.build:
        print("building ...")
        if subprocess.call([sys.executable, str(ROOT / "build.py"), "--local"], cwd=str(ROOT)) != 0:
            print("The build failed (has `npm install` been run?).")
            return 3
    if not source.is_file():
        print(f"{source} does not exist. Build it first: python3 build.py --local (or use --build).")
        return 3
    if header(source)[0] != NAME:
        print(f'{source} is not "{NAME}" (its name is {header(source)[0]!r}); refusing to install it as the local plugin.')
        return 3

    if args.target:
        targets = [pathlib.Path(args.target)]
        if header(targets[0])[0] not in NAMES:
            print(f'{targets[0]} is not an installed "{NAME}"; refusing to overwrite it.')
            return 1
    else:
        roots = [pathlib.Path(args.data_dir)] if args.data_dir else data_dirs()
        targets = [t for root in roots for t in find_installed(root)]
        if not targets:
            print(f'No installed "{NAME}" found under: ' + ", ".join(str(r / "orca_plugins") for r in roots))
            print("Install it once (Plugins > Install local plugin, pick dist/orca_playback_local.py), then run this again.")
            print("If OrcaSlicer keeps its data somewhere else, use --data-dir, or --target with the installed file (right-click the plugin > Show in folder).")
            return 1
    if len(targets) > 1:
        print(f'More than one installed "{NAME}"; say which with --target:')
        for t in targets:
            print("  ", t, f"({describe(t)})")
        return 2

    target = targets[0]
    new, old = source.read_bytes(), target.read_bytes() if target.exists() else b""
    print(f"installed: {target}  ({describe(target)})")
    print(f"new:       {source}  ({describe(source)})")
    if new == old:
        print("The installed plugin is already this build. Nothing to do.")
        return 0
    if args.dry_run:
        print("Dry run: would replace the installed file with the new build.")
        return 0
    tmp = target.with_name("." + target.name + ".tmp")          # hidden, and not a plugin file, so OrcaSlicer never takes it for one
    try:
        tmp.write_bytes(new)
        try:
            os.chmod(tmp, os.stat(target).st_mode & 0o777)
        except OSError:
            pass
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    print(f"Updated. Now in OrcaSlicer: Plugins > right-click \"{NAME}\" > Reload")
    print('(or "Delete cache and reload" if it still shows the old behaviour). The build number is at the bottom left of the G-code Monitor tab.')
    return 0


if __name__ == "__main__":
    sys.exit(main())
