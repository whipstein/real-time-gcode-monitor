# /// script
# requires-python = ">=3.12"
#
# [tool.orcaslicer.plugin]
# name = "Real-time G-code Monitor@@VARIANT@@"
# description = "Real-time playback of the sliced G-code in its own tab: a motion-planned, accelerations-and-corners timeline of the print, synced to the slicer's own time estimate. Vibe coded: written by Claude, Anthropic's AI, at whipstein's direction.@@DESC_TAIL@@"
# author = "whipstein and Claude (Anthropic)"
# version = "@@VERSION@@"
# ///
"""Real-time G-code Monitor — watch the sliced G-code print in real time, in an OrcaSlicer tab.

Changelog
---------
@@CHANGELOG_TEXT@@

Two capabilities:

  * "Playback" (Pages) — the tab. A self-contained HTML page with a G-code parser, a motion planner
    (trapezoidal accel/decel with jerk or junction-deviation corners, lookahead) and a Three.js
    viewer. Timing is synced to the slicer's estimate using the M73 progress markers OrcaSlicer
    writes, so the playback clock matches the time OrcaSlicer shows.

  * "Playback capture" (Slicing pipeline) — optional, recommended. When it is selected under
    Process > Others > Slicing Pipeline Plugin, it copies the G-code at the post-processing step into
    this plugin's folder so the tab can load it without any permission prompt. For Bambu Lab
    printers that step runs on every slice; for other printers it runs when you export or send.
    It never changes the G-code.

Without the capture capability the tab falls back to finding OrcaSlicer's temporary G-code for
the last slice. When the plugin loads it asks OrcaSlicer (2.5 and later), once, to read OrcaSlicer's
own temp folder as a whole, so the new folders OrcaSlicer makes there for each slice and send are not
asked about one by one.

  * Live (optional) — follows a running print on a Bambu Lab printer in LAN mode. The plugin listens
    to the printer's status (layer, percent, state) and the tab keeps its playback clock on that
    point of the print. Read-only: the only message it sends is the request for a full status report.

  * Camera (optional) — a picture-in-picture of the printer's camera over the 3D view. The plugin reads the camera
    stream of A1 / P1 series Bambu Lab printers (a TLS connection that sends JPEG pictures) with the address and access
    code saved for Live, and sends the pictures to the tab. Read-only.

  * "Playback Local diagnostics" (Script, local build only) — opens a window that shows what OrcaSlicer lets
    this plugin see (API names, the printer preset's connection-looking keys, device and print events) and
    can test the link to the printer. Read-only; secrets are never displayed.

Files this plugin writes: only inside its own folder (.captures/<id>.gcode + <id>.json for each of the last slices, and
<id>.model, the model's triangles saved with that slice when the tab's shadow is on; latest.json pointing at the newest, and
exports/ for videos and pictures when OrcaSlicer's page can't show a Save dialog).
Files it reads besides those: OrcaSlicer's temp folder and recent projects (above), and Bambu's explanations of the printers' error codes, which
OrcaSlicer keeps in its data folder and its resources (hms/hms_en_<model>.json), to say what an error means.
Network access: none, unless you turn Live on; then only the connection to the printer address you
entered (OrcaSlicer asks first). No processes started.
"""

import base64
import ftplib
import glob
import gzip
import hashlib
import html
import itertools
import json
import math
import os
import platform
import re
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
import zlib
from array import array

import orca

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
# What the plugin keeps between runs (the G-code sent to each printer, the recordings, the kept prints, exports, the windows' claims on
# the printers) lives in DATA_DIR: OrcaSlicer's storage folder for the plugin (orca.host.plugin.storage(), orca_plugins/plugin_data/...),
# which an update leaves alone. An update from Orca Cloud deletes the plugin's own folder and installs the new version afresh, and
# everything kept beside the plugin went with it: the print being followed, the recordings (build 130, Matt: "When updating the plugin
# mid-print, it loses all the settings and the print it was following. That didn't happen with my local copy": deploy_local.py only
# swaps the file). Until OrcaSlicer says where that folder is (use_storage, when the plugin loads) it is the plugin's own folder.
DATA_DIR = PLUGIN_DIR
DATA_NAMES = (".captures", ".recordings", ".recordings_kept", ".feeds", "exports")      # what moves to DATA_DIR
# dot-prefixed so OrcaSlicer's plugin scanner never treats it as a plugin folder
CAPTURE_DIR = os.path.join(DATA_DIR, ".captures")
CAPTURE_FILE = os.path.join(CAPTURE_DIR, "latest.gcode")
CAPTURE_META = os.path.join(CAPTURE_DIR, "latest.json")
CHUNK_CHARS = 384 * 1024            # per message; each is one RunScript call into the page
# " Local" in the local build (python3 build.py --local): the plugin, its tab and its capture step then carry
# their own names, so that build can sit next to the published one in OrcaSlicer without being mistaken for it
VARIANT = "@@VARIANT@@"
BUILD = "@@BUILD@@"                  # the number of a local build (empty in the published build)
# The tab's label, and the name OrcaSlicer files the tab's saved settings under (orca_plugins/config.json, with the plugin's
# key). A new name starts with no settings: build 123 renamed the tab and every printer seemed gone. Since build 125 the
# tab is "G-code Monitor" (Matt: a name that says real-time G-code monitor), and its settings are carried over once from
# the names in OLD_TAB_NAMES (carry_over). Add the current name there before any later rename.
TAB_NAME = "G-code Monitor" + VARIANT
OLD_TAB_NAMES = ("Playback" + VARIANT,)
CARRIED_KEY = "carried_from"       # in the tab's config: the old name its settings were copied from (so it happens once)
# The released plugin installed from Orca Cloud has its own key (the listing's UUID), so it starts with no settings. On a
# machine that also has the local build (Matt's: python3 build.py --local), it takes that build's settings the first time.
LOCAL_BUILD_KEY, LOCAL_BUILD_TABS = "orca_playback_local", ("G-code Monitor Local", "Playback Local")
CAPTURE_NAME = "Playback" + VARIANT + " capture"
# videos and pictures from the Export dialog, when the page can't open the system's Save dialog
EXPORT_DIR = os.path.join(DATA_DIR, "exports")
EXPORT_EXTS = {".mp4", ".webm", ".gif", ".png", ".jpg", ".jpeg", ".webp", ".gz", ".json", ".jsonl"}      # the last three: the Live debug recording
EXPORT_MAX = 4 * 1024 * 1024 * 1024
DEBUG_PREFIX, DEBUG_EXTS = "rgp-debug-", {".gz", ".json", ".jsonl"}       # the Live debug recording: the one thing that may be saved in a folder of the user's choosing


def open_new(folder, stem, ext):
    """A new file in `folder` that does not overwrite one: (open handle, path). The name gets " (2)", " (3)" ... when it is taken."""
    inner, inner_ext = os.path.splitext(stem)
    if ext.lower() == ".gz" and inner_ext.lower() in (".json", ".jsonl"):      # "x.jsonl.gz" is numbered "x (2).jsonl.gz", still a name the tools know
        stem, ext = inner, inner_ext + ext
    path, n = os.path.join(folder, stem + ext), 2
    while True:
        try:
            return open(path, "xb"), path               # "x": never replaces a file that is there, even if one appeared just now
        except FileExistsError:
            path = os.path.join(folder, f"{stem} ({n}){ext}"); n += 1


def folder_for(wanted):
    """The folder the user typed in Options, as a full path: (folder, note). `~` is the home folder, quotes around a pasted path are dropped.
    A path that is not a full one gives folder None and the reason in the note."""
    folder = os.path.expanduser(str(wanted).strip().strip("\"'"))
    if not os.path.isabs(folder):
        return None, f"\u201c{wanted}\u201d is not a full folder path, so it is in the plugin's exports folder"
    return folder, ""


def copy_into_folder(src, folder, stem, ext):
    """Copies the finished file `src` into `folder` (made only if it is not there) under a name that is not taken: the new path. Raises OSError,
    and a half-written copy is removed."""
    try:
        handle, dest = open_new(folder, stem, ext)            # the folder is there: opening the file is the only thing done in it (each different thing can make OrcaSlicer ask again)
    except FileNotFoundError:
        os.makedirs(folder, exist_ok=True)
        handle, dest = open_new(folder, stem, ext)
    try:
        with open(src, "rb") as source:
            while True:
                part = source.read(1 << 20)
                if not part:
                    break
                handle.write(part)
        handle.close()
    except BaseException:
        try:
            handle.close()
            os.remove(dest)
        except OSError:
            pass
        raise
    return dest


SAVE_GATE_TRIES, SAVE_GATE_WAIT, SAVE_GATE_MAX = 15, 2.0, 10.0      # about 95 s, with longer and longer waits, for the user to answer OrcaSlicer's permission prompts for a folder (few attempts: each may ask again; the page is told to wait)
def save_gate_wait(attempt):
    """Seconds to wait after the `attempt`th refusal (0, 1, ...): longer and longer, up to SAVE_GATE_MAX."""
    return min(SAVE_GATE_MAX, SAVE_GATE_WAIT * (1 + 0.4 * attempt))


_SAVES = []                                     # the latest saves: (clock time, what happened), for the problem report


def note_save(text):
    _SAVES.append((time.time(), str(text)[:700]))
    del _SAVES[:-10]


DEFAULT_PREFS = {"speed": 10, "color": "feature", "travel": False, "layerOnly": False, "follow": False,
                 "motion": "auto", "lines": "fat", "timing": "aligned", "head": True, "gantry": True, "shade": "tube", "flags": {}, "pauseOnLeave": True, "pip": {}, "fixed": False, "printerCard": True, "shadow": False, "swapMouse": False, "drag": {}, "reverseWheel": False, "aa": "browser", "soften": False, "softenMode": "off", "dbgDir": "", "learn": True, "timeModel": {}, "pastLook": "ghost", "timeShow": "elapsed", "view": {}, "viewDefault": "iso", "camView": {}, "camViewBy": {}, "learnBackground": True, "viewBy": {}, "learnSkip": {}}
# Settings of the tab with no default here: kept when the tab sends them and handed back only once kept, so a default never overwrites what the
# tab holds (the ghost's opacity, say, which the tab reads over from an older setting when nothing is kept). Before, only the tab's own storage
# held them, and OrcaSlicer may not keep that over a restart.
EXTRA_PREFS = {"ghostOpacity": float, "layersOpacity": float, "boxClosed": dict}


def _extra_pref_ok(key, value):
    if EXTRA_PREFS[key] is float:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return isinstance(value, EXTRA_PREFS[key])

SETUP_HINT = {
    "title": "One-time setup for automatic loading",
    "steps": [
        "Open the <b>Process</b> settings and switch to <b>Advanced</b> mode.",
        f"Go to <b>Others</b> → <b>Slicing Pipeline Plugin</b> and add <b>{CAPTURE_NAME}</b>.",
        "Slice again. Bambu Lab printers are captured on every slice; other printers when you export or send.",
    ],
}

CHANGELOG = @@CHANGELOG_JSON@@

# The live page capability, so the capture capability can tell the tab a new slice arrived.
_PAGE = None
_PAGE_HTML = None
_CAPTURE_SEEN = {"t": 0.0}          # when the capture capability last ran
_ORCA_VERSION = {"v": ""}          # OrcaSlicer's version, as the slicing context reports it at the first capture
SESSION_START = time.time()         # a capture older than this OrcaSlicer session is not "new"


# --------------------------------------------------------------------------- #
# page
# --------------------------------------------------------------------------- #
PAGE_TEMPLATE = r'''@@PAGE_TEMPLATE@@'''

VENDOR_B64 = """
@@VENDOR_B64@@
"""


# MP4/WebM encoders (WebAssembly), sent to the page on request: they would push the page past the
# 2 MB that WebView2's NavigateToString accepts
ENCODERS_B64 = """
@@ENCODERS_B64@@
"""


def page_html():
    """Three.js ships compressed in this file; the page template and app code stay readable."""
    global _PAGE_HTML
    if _PAGE_HTML is None:
        vendor = zlib.decompress(base64.b64decode("".join(VENDOR_B64.split()))).decode("utf-8")
        _PAGE_HTML = PAGE_TEMPLATE.replace("/*@@VENDOR@@*/", vendor, 1)
    return _PAGE_HTML


# --------------------------------------------------------------------------- #
# finding the G-code of the last slice
# --------------------------------------------------------------------------- #
HISTORY_MAX = 12                     # captures kept: the newest ones, and always the one most recently sent to a printer
HISTORY_BYTES = 1_500_000_000        # and no more than this much on disk (the newest and the last sent always stay)
_LAYER_RE = re.compile(rb"^;[ \t]*(?:LAYER_CHANGE|CHANGE_LAYER)[ \t]*\r?$", re.M)          # what core.js counts as a layer
_DECLARED_RES = (re.compile(rb"layer num/total_layer_count:[ \t]*\d+/(\d+)"), re.compile(rb"total layer number:[ \t]*(\d+)", re.I))


def capture_path(meta):
    return os.path.join(CAPTURE_DIR, meta.get("file") or "latest.gcode")      # an older capture has no file name: latest.gcode


def read_capture_meta():
    """The newest capture (latest.json points at it), with its file's mtime, size and path."""
    try:
        with open(CAPTURE_META, "r", encoding="utf-8") as handle:
            meta = json.load(handle)
        path = capture_path(meta)
        if os.path.isfile(path):
            meta["mtime"] = os.path.getmtime(path)
            meta["size"] = os.path.getsize(path)
            meta["path"] = path
            return meta
    except Exception:
        pass
    return None


def write_json(path, data):
    with open(path + ".part", "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    os.replace(path + ".part", path)


def list_captures():
    """Every capture still on disk, newest first: each one's meta plus its path, mtime and size."""
    out = []
    try:
        names = os.listdir(CAPTURE_DIR)
    except OSError:
        return out
    for fname in names:
        if not fname.endswith(".json") or fname == "latest.json":
            continue
        try:
            with open(os.path.join(CAPTURE_DIR, fname), "r", encoding="utf-8") as handle:
                meta = json.load(handle)
            meta.setdefault("id", fname[:-5])
            meta.setdefault("file", fname[:-5] + ".gcode")
            path = capture_path(meta)
            if os.path.isfile(path):
                meta.update(path=path, mtime=os.path.getmtime(path), size=os.path.getsize(path))
                out.append(meta)
        except Exception:
            continue
    newest = read_capture_meta()
    if newest and "id" not in newest:                    # a capture from before there was a history
        newest["id"] = "legacy"
        out.append(newest)
    out.sort(key=lambda m: m.get("time") or m.get("mtime") or 0, reverse=True)
    return out


def _norm(text):
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _names_match(a, b):
    return bool(a and b and (a == b or (min(len(a), len(b)) >= 3 and (a in b or b in a))))


def _last_sent(meta, dev=None):
    """When the slice was last sent (to the printer with serial `dev`, when given)."""
    return max([float(x.get("t") or 0) for x in meta.get("sent") or [] if dev is None or _dev(x.get("dev")) == _dev(dev)] or [0.0])


def _dev(serial):
    return str(serial or "").strip().upper()


def sent_to(meta):
    """The printers (serial numbers) a slice was sent to, as far as OrcaSlicer said (its print events name the printer)."""
    return {_dev(x.get("dev")) for x in meta.get("sent") or [] if _dev(x.get("dev"))}


def elsewhere(meta, dev):
    """The slice was sent only to other printers than `dev` (not known when no send of it named a printer)."""
    to = sent_to(meta)
    return bool(dev) and bool(to) and _dev(dev) not in to


_M73_LINE_RE = re.compile(rb"^M73[ \t]+([^\r\n;]*)", re.M)
_M73_P_RE, _M73_R_RE = re.compile(rb"(?:^|[ \t])P(\d+)"), re.compile(rb"(?:^|[ \t])R(\d+)")
_TOTAL_TIME_RE = re.compile(rb"total estimated time:[ \t]*([0-9dhms \t]+)", re.I)
_TIMELINES = {}                      # (path, size, mtime) -> [(percent, minutes left)]: what a slice says the printer shows


def _duration_s(text):
    """'1d 2h 3m 4s' -> seconds (0 when it says none)."""
    unit = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(n) * unit[u] for n, u in re.findall(r"(\d+)\s*([dhms])", str(text).lower()))


def capture_timeline(meta):
    """[(percent, minutes left)] of a slice: its M73 markers, in order (the printer shows the percent and the minutes of the last one it
    ran); a slice with none falls back to its header's total time; [] when it says neither."""
    path = meta.get("path")
    if not path:
        return []
    try:
        key = (path, os.path.getsize(path), os.path.getmtime(path))
    except OSError:
        return []
    got = _TIMELINES.get(key)
    if got is None:
        points = []
        try:
            with open(path, "rb") as handle:
                data = handle.read()
            for found in _M73_LINE_RE.finditer(data):
                p, r = _M73_P_RE.search(found.group(1)), _M73_R_RE.search(found.group(1))
                if p and r:
                    points.append((int(p.group(1)), int(r.group(1))))
            if not points:
                total = _TOTAL_TIME_RE.search(data[:200000])
                seconds = _duration_s(total.group(1).decode("ascii", "replace")) if total else 0
                if seconds > 0:
                    points = [(0, seconds / 60.0), (100, 0)]
        except OSError:
            points = []
        points.sort(key=lambda pr: pr[0])                # stable: the markers of one percent stay in the order they run
        if len(_TIMELINES) > 40:
            _TIMELINES.clear()
        got = _TIMELINES[key] = points
    return got


def timeline_gap(points, pct, remain):
    """How many minutes the printer's remaining time is off from what this timeline says it shows at `pct` percent. None if the
    timeline says nothing."""
    if not points:
        return None
    same = [r for p, r in points if p == pct]
    if same:
        return min(abs(r - remain) for r in same)
    below = [(p, r) for p, r in points if p < pct]
    above = [(p, r) for p, r in points if p > pct]
    if below and above:
        (p0, r0), (p1, r1) = below[-1], above[0]
        return abs(r0 + (r1 - r0) * (pct - p0) / float(p1 - p0) - remain)
    return abs((below[-1] if below else above[0])[1] - remain)


FIT_SLACK_MIN = 1.0                  # slices whose timeline is this close to the best one are as good as it
FIT_TOLERANCE_MIN = (2.0, 0.05)      # a timeline is "the printer's" when it is within this many minutes (+ this share of the time left)
MISFIT_SHARE = 0.30                  # a timeline is "not the printer's" when it is further off than those minutes + this share of the time left


def timeline_misfit(points, pct, remain, speed=0.0):
    """True when the printer's percent and minutes left contradict a slice's timeline: further off than the slack and MISFIT_SHARE of the
    minutes left, whether the printer's minutes are the slicer's (as they stand) or are in its own speed mode (`speed`, the share of the
    Standard speed: its minutes times that are the slicer's). False when either side says nothing or the print is over. This is more than
    "does not fit best" (time_filter): a speed mode or a pause moves the minutes some way, but not this far."""
    if not points or not (isinstance(pct, (int, float)) and isinstance(remain, (int, float))) or pct < 0 or remain < 0 or pct > 99.5:
        return False
    gaps = [timeline_gap(points, pct, remain)]
    if isinstance(speed, (int, float)) and math.isfinite(speed) and speed > 0:
        gaps.append(timeline_gap(points, pct, remain * speed))
    return min(gaps) > FIT_TOLERANCE_MIN[0] + MISFIT_SHARE * remain


def capture_misfit(meta, pct, remain, speed=0.0):
    """The printer's percent and minutes left contradict this slice's own timeline: it is not the print (see timeline_misfit)."""
    return timeline_misfit(capture_timeline(meta), pct, remain, speed)


def time_filter(cands, pct, remain, note=None):
    """Of slices with the printer's layer count, those that also agree with the printer's percent and minutes left (when one does):
    several plates of one project often have the same layer count, and their times differ. -> the candidates to rank. `note` gets the
    gaps found, for the report."""
    if not (isinstance(pct, (int, float)) and isinstance(remain, (int, float))) or pct < 0 or remain < 0 or pct > 99.5 or len(cands) < 2:
        return cands
    gaps = {}
    for m in cands:
        gap = timeline_gap(capture_timeline(m), pct, remain)
        if gap is not None:
            gaps[m["id"]] = gap
    if note is not None:
        note["gaps"] = {str(k): round(v, 1) for k, v in gaps.items()}
    if not gaps:
        return cands
    best = min(gaps.values())
    if best > FIT_TOLERANCE_MIN[0] + FIT_TOLERANCE_MIN[1] * remain:
        return cands                                     # none of them agrees (another speed, a pause): no evidence either way
    keep = [m for m in cands if m["id"] in gaps and gaps[m["id"]] <= best + FIT_SLACK_MIN]
    if note is not None:
        note["timed"] = True
        note["out"] = [str(m["id"]) for m in cands if m not in keep]
    return keep


def fit_text(best, note, pct, remain):
    """One line for the report: how the slice shown was chosen among those with the printer's layer count."""
    same = int(note.get("same") or 0)
    if note.get("identified") and str(best.get("id")) == note["identified"]:
        return (f"{same} saved slice(s) have the printer's layer count; shown: {best.get('id')}, whose G-code is the plate file OrcaSlicer wrote "
                f"when the print was sent (at {time.strftime('%H:%M', time.localtime(float(best.get('send_mtime') or 0)))}), so it is the print")
    late = (f"; its timeline does not fit what the printer shows ({pct:g}% and {remain:g} min left), and no plate file or printer copy "
            f"with this print's G-code was found" if note.get("misfit") else "")
    if same < 2:
        return f"{same} saved slice(s) have the printer's layer count: " + ("this one" if same else "none") + late
    seen = f"the printer shows {pct:g}% and {remain:g} min left" if pct >= 0 and remain >= 0 else "the printer's percent and minutes left are not known yet"
    gaps = note.get("gaps") or {}
    text = f"{same} saved slices have the printer's layer count; {seen}"
    if gaps:
        text += "; minutes off (smaller fits): " + ", ".join(f"{k} {v:g}" for k, v in sorted(gaps.items(), key=lambda kv: kv[1])[:6])
    text += ("; the ones that do not fit are left out" if note.get("timed") and note.get("out") else
             "; none stood out, so the name, the send and recency decide" if gaps else "")
    return text + f"; shown: {best.get('id')}" + late


def pick_capture(metas, job, total, pct=-1, remain=-1, note=None, prefer=None, dev=None):
    """The capture that is the print on the printer: its layer count has to be the printer's, then (when the printer's percent and minutes
    left are known) the timeline of the slice has to agree with them, then a name like the job's wins, then one that was sent to a printer,
    then the newest. Returns (meta or None, why not). `note`, a dict, gets how many slices had the count (`same`), whether the printer's
    time told them apart (`timed`) and which it ruled out (`out`). `prefer`: the slice that is the G-code of the plate file a send wrote
    (see identified_send); it is the print when it is among those with the printer's layer count. `dev`: the serial number of the printer
    whose print this is: a slice sent to it wins, one sent only to other printers loses (with two printers busy, the other's print is not
    this one's)."""
    want = _norm(job)
    cands = []
    for m in metas:
        counts = {m.get("layers"), m.get("layers_declared")} - {None}
        if total > 0 and total not in counts:
            continue
        cands.append(m)
    if note is not None:
        note.update(same=len(cands), timed=False, out=[], gaps={})
    if not cands:
        why = f"none of the {len(metas)} saved slice(s) has {total} layers" if total > 0 and metas else "no sliced G-code has been saved yet"
        return None, why
    kept = time_filter(cands, pct, remain, note)
    if prefer is not None and any(m["id"] == prefer["id"] for m in cands):
        if note is not None:
            note["identified"] = str(prefer["id"])
        return next(m for m in cands if m["id"] == prefer["id"]), ""
    ranked = []
    for m in kept:
        score = (50 if _names_match(want, _norm(m.get("name"))) else 0) + (30 if m.get("sent") else 0)
        if dev:
            score += 40 if _dev(dev) in sent_to(m) else -90 if elsewhere(m, dev) else 0
        ranked.append((score, _last_sent(m, dev if dev and _dev(dev) in sent_to(m) else None), m.get("time") or m.get("mtime") or 0, m))
    ranked.sort(key=lambda r: r[:3], reverse=True)
    return ranked[0][3], ""


def current_capture(metas=None, dev=None):
    """The print that was last sent to a printer (the slice a print or send job started with), or None. That is the tab's
    current print: it stays so until another print is sent, whatever is sliced or opened in OrcaSlicer meanwhile. With `dev` (the serial
    of the printer the tab follows), the last one sent to that printer; failing that, the last one not known to have gone elsewhere."""
    sent = [m for m in (metas if metas is not None else list_captures()) if m.get("sent")]
    if dev:
        mine = [m for m in sent if _dev(dev) in sent_to(m)]
        if mine:
            return max(mine, key=lambda m: _last_sent(m, dev))
        sent = [m for m in sent if not elsewhere(m, dev)]
    return max(sent, key=_last_sent) if sent else None


def current_needed(cur, have, dev=None, metas=None):
    """Whether the print last sent to a printer (`cur`, from current_capture) has to be sent to the tab, which keeps `have` for that printer
    (a stamp: "k" + the slice's id; "" when it keeps nothing). Not when it is that print, nor when the tab's print came after that send (the
    printer's own copy of a print sent from Bambu Studio, say, or a slice opened while following it): what is shown stays until another
    print is sent, as on the printer it was left on."""
    if not cur or not cur.get("id"):
        return False
    have = str(have or "")
    if not have:
        return True
    if have == "k" + _clean_cid(cur["id"]):
        return False
    kept = next((m for m in (metas if metas is not None else list_captures()) if "k" + _clean_cid(m.get("id")) == have), None)
    return not (kept is not None and float(kept.get("mtime") or 0) > (_last_sent(cur, dev) or _last_sent(cur)))


def _pid(value):
    """A printer's id as the tab names it ('p1', 'p2' ...), or ''."""
    value = str(value or "")
    return value if re.fullmatch(r"p\d{1,3}", value) else ""


_LIVE_JOB = {"time": 0.0, "job": "", "file": "", "total": 0, "fit": "", "origin": ""}      # the printer's job the last time the tab looked for its slice
_SENT_EVENTS = []                  # (time, source, the job's name, the slice it was tied to, why, the printer's serial): what each print or send
                                   # job was tied to. A move by the printer's job ("printer") carries the serial of the send it moved: with two
                                   # printers busy, each printer's sends are its own (retie_sent)


def _write_meta(meta):
    """Write a slice's facts back (and latest.json too when it is the newest)."""
    if meta["id"] != "legacy":
        write_json(os.path.join(CAPTURE_DIR, meta["id"] + ".json"), meta)
    newest = read_capture_meta()
    if newest is not None and newest.get("id", "legacy") == meta["id"]:
        write_json(CAPTURE_META, meta)


def _bare(meta):
    return {k: v for k, v in meta.items() if k not in ("path", "mtime", "size")}


def tag_sent(event_name, source="", imported=0, prefer=None, dev=""):
    """A print or send job started: remember which capture it was (the newest one with the project's name, else the newest).
    `imported` is how many plate G-codes were just saved from OrcaSlicer's temp folder, for the report. `prefer`: the id of the slice whose
    G-code is the plate file the send wrote (see import_sent_plates), which is the print whatever the names say."""
    metas = list_captures()
    if not metas:
        return None
    want = _norm(event_name)
    chosen = next((m for m in metas if prefer and str(m.get("id")) == str(prefer)), None)
    how = "its G-code is what the send's plate file holds" if chosen is not None else ""
    if chosen is None:
        chosen = next((m for m in metas if _names_match(want, _norm(m.get("name")))), None)
        how = "its name is like the job's" if chosen is not None else "the newest slice (the job's name does not say which plate)"
    if chosen is None:
        newest = metas[0]
        to = sent_to(newest)
        if dev and newest.get("sent") and (not to or to != {_dev(dev)}):
            # the newest slice was sent already (to another printer, or to this one and another): the print just sent is not it. (A G-code
            # file opened and sent, or a project sliced without the capture step, is no slice here.) Better tied to nothing than to another
            # printer's print: the tab then looks for the printer's job by its layer count instead.
            where = ", ".join(_mask(d) for d in sorted(to)) or "a printer"
            _SENT_EVENTS.append((time.time(), str(source)[:20], str(event_name)[:200], "-",
                                 f"not tied: no saved slice is named like the job, and the newest ({newest['id']}) was already sent to {where}; to printer {_mask(dev)}",
                                 _dev(dev)))
            del _SENT_EVENTS[:-8]
            return None
        chosen = newest
    if imported:
        how += f"; {imported} plate G-code(s) were saved from OrcaSlicer's temp folder just before"
    meta = _bare(chosen)
    meta["sent"] = list(meta.get("sent") or [])[-4:] + [{"t": time.time(), "source": str(source)[:30], "job": str(event_name)[:200], "dev": str(dev or "")[:40]}]
    _write_meta(meta)
    _SENT_EVENTS.append((time.time(), str(source)[:20], str(event_name)[:200], str(meta["id"]), how + (f"; to printer {_mask(dev)}" if dev else ""), _dev(dev)))
    del _SENT_EVENTS[:-8]
    return meta


RETIE_WINDOW = 1800.0                      # s after a send in which the printer's job can show which slice that was
_RETIE_STATES = ("running", "prepare", "paused")


BLANK_RETRY_S = 60.0                      # nothing is shown for the printer's print: the tab looks again this much later (a few times)
SLICED_BEFORE_SEND_S = 1800.0             # a plate sliced this long before a send may be the plate that send printed


def sent_plate(metas, total, started, dev=None):
    """The printer's print started just after OrcaSlicer sent it something (`started`: the printer's start time; the send at most
    REC_SENT_BEFORE_S before it): that send is the print. OrcaSlicer ties a send to the newest slice, whichever plate that was (a plate
    file's G-code is no slice); when that slice does not have the printer's layer count, the plate sent is the newest slice made shortly
    before the send that has it. Unlike retie_sent this needs no memory of the send: the slices' records say it, after a restart too.
    -> (the slice that is the print, or None; the slice the send was tied to; the send's mark)"""
    if total <= 0 or started <= 0:
        return None, None, None
    here = lambda x: not dev or not _dev(x.get("dev")) or _dev(x.get("dev")) == _dev(dev)
    near = [(float(x.get("t") or 0), m, x) for m in metas for x in m.get("sent") or []
            if here(x) and started - REC_SENT_BEFORE_S <= float(x.get("t") or 0) <= started + 120.0]
    if not near:
        return None, None, None
    t, tied, mark = max(near, key=lambda r: r[0])
    counts = lambda m: {m.get("layers"), m.get("layers_declared")} - {None}
    if total in counts(tied):
        return tied, tied, mark
    when = lambda m: float(m.get("time") or m.get("mtime") or 0)
    fits = [m for m in metas if total in counts(m) and t - SLICED_BEFORE_SEND_S <= when(m) <= t + 5.0 and not (dev and elsewhere(m, dev))
            and not _from_printer(m)]
    return (max(fits, key=when) if fits else None), tied, mark


def tie_send_to(plate, tied, mark, total):
    """The send `mark` (on `tied`, which has another layer count) printed `plate`: move it there, so that what the printer was last
    sent (current_capture) is that plate too. -> `plate`'s facts as they are now."""
    if plate is None or tied is None or mark is None or str(plate["id"]) == str(tied["id"]) or tied.get("id") == "legacy":
        return plate
    gone = _bare(tied)
    gone["sent"] = [x for x in (tied.get("sent") or []) if x != mark]
    _write_meta(gone)
    meta = _bare(plate)
    moved = dict(mark, source="printer's job", timed=True,
                 why=f"the printer's print has {total} layers and this plate's time, as this plate has; the send was first tied to slice {tied['id']}")
    meta["sent"] = list(meta.get("sent") or [])[-4:] + [moved]
    _write_meta(meta)
    _SENT_EVENTS.append((time.time(), "printer", str(mark.get("job") or "")[:90], str(plate["id"]), moved["why"], _dev(mark.get("dev"))))
    del _SENT_EVENTS[:-8]
    return next((m for m in list_captures() if str(m["id"]) == str(plate["id"])), plate)


def _sends_for(dev):
    """The remembered sends (and the moves of them) that may be the print of the printer with serial `dev`: those sent to it, and those
    OrcaSlicer did not name a printer for. All of them when `dev` is not known."""
    return [r for r in _SENT_EVENTS if not dev or not r[5] or r[5] == _dev(dev)]


def retie_sent(best, total, state="", job="", out=(), exact=False, dev=None):
    """A print was sent from OrcaSlicer a short while ago, and the printer is on a job whose layer count is `best`'s but not that of
    the slice the send was tied to, or is that of it too but the printer's time rules it out (`out`: the slices that time ruled out).
    (A plate file's G-code is no slice, and a job's name says no plate, so such a send was tied to the newest slice, whichever plate
    that was.) The send was `best`: tie it there. `exact`: `best` is known to hold the G-code of the send's plate file, so the layer counts
    are no evidence either way. `dev`: the serial of the printer whose job this is. Only a send to that printer is moved: with two printers
    busy, the other printer's send is its own print (the same model sent to both, say, as many layers but another printer's time), and moving
    it here would show this printer's slice on the other one too. -> True when it was moved."""
    if best is None or best.get("id") == "legacy" or total <= 0 or state not in _RETIE_STATES:
        return False
    mine = _sends_for(dev)
    sends = [r for r in mine if r[1] != "printer"]
    if not sends or time.time() - sends[-1][0] > RETIE_WINDOW:
        return False
    cid = str(mine[-1][3])                               # what the send is tied to now
    if str(best["id"]) == cid:
        return False
    sent_dev = sends[-1][5]                              # the printer the send went to ("" when OrcaSlicer did not say)
    counts = lambda m: {m.get("layers"), m.get("layers_declared")} - {None}
    tied = next((m for m in list_captures() if str(m["id"]) == cid), None)
    if not exact and (total not in counts(best) or (tied is not None and total in counts(tied) and cid not in {str(o) for o in out})):
        return False
    carried = ""
    if tied is not None and tied["id"] != "legacy":      # the slice it was wrongly tied to is not "sent" any more
        marks = list(tied.get("sent") or [])
        # this send's mark: the newest one made since the send, to the same printer (the slice may also carry the other printer's send)
        ours = [i for i, x in enumerate(marks) if float(x.get("t") or 0) >= sends[-1][0] - 2.0 and _dev(x.get("dev")) == sent_dev]
        if ours:
            carried = str(marks[ours[-1]].get("model") or "")    # the project kept when it was sent is the print's, whichever slice it was tied to
            gone = _bare(tied)
            gone["sent"] = marks[:ours[-1]] + marks[ours[-1] + 1:]
            _write_meta(gone)
    meta = _bare(best)
    mark = {"t": time.time(), "source": "printer's job", "job": str(sends[-1][2])[:200]}
    if sent_dev:
        mark["dev"] = sent_dev                           # still that printer's send: its print, not the other printer's
    if carried:
        mark["model"] = carried
    meta["sent"] = list(meta.get("sent") or [])[-4:] + [mark]
    _write_meta(meta)
    ruled_out = tied is not None and total in counts(tied)
    _SENT_EVENTS.append((time.time(), "printer", str(job)[:90], str(best["id"]),
                         f"its G-code is what the send's plate file holds; the send was first tied to slice {cid}" if exact else
                         f"the printer's job has {total} layers, as this slice has"
                         + (f"; so has slice {cid}, which the send was first tied to, but the printer's percent and minutes left do not fit it"
                            if ruled_out else f"; slice {cid}, which the send was first tied to, has {(tied or {}).get('layers', '?')}"),
                         sent_dev))
    del _SENT_EVENTS[:-8]
    return True


def mark_sent_from_file(meta, job=""):
    """A slice is the G-code of the plate file of a send that nothing in memory remembers (the plugin was restarted since): it is the print
    that was last sent, so it gets that mark, and no other slice is left as the print sent after it. -> its facts."""
    out = _bare(meta)
    out["sent"] = list(out.get("sent") or [])[-4:] + [{"t": time.time(), "source": "plate file of the send", "job": str(job)[:200]}]
    _write_meta(out)
    return next((m for m in list_captures() if str(m["id"]) == str(out["id"])), meta)


def prune_captures():
    """Keep the newest HISTORY_MAX captures within the byte budget, and always: the newest, the one last sent to each printer (what each
    may be printing now, however many slices were made since), and the ones a recording waiting for the tab was printed from."""
    metas = list_captures()
    protected = {metas[0]["id"]} if metas else set()
    sent = [m for m in metas if m.get("sent")]
    if sent:
        protected.add(max(sent, key=_last_sent)["id"])
        for dev in set().union(*(sent_to(m) for m in sent)):
            protected.add(max(sent, key=lambda m, d=dev: _last_sent(m, d))["id"])
    try:
        protected.update(str(r.get("cid")) for r in list_recordings() if r.get("cid"))
    except Exception:
        pass
    keep, used = set(), 0
    for i, m in enumerate(metas):                        # newest first
        if m["id"] in protected or (i < HISTORY_MAX and used + m.get("size", 0) <= HISTORY_BYTES):
            keep.add(m["id"])
            used += m.get("size", 0)
    for m in metas:
        if m["id"] not in keep:
            drop_capture(m)
    prune_snapshots()


def drop_capture(m):
    """A saved slice removed: its G-code, its facts, its model and its sends' project copies. (A slice's facts as store_capture returns
    them have no path yet: its G-code is found by its file name. Before build 82 such a slice's G-code was left behind.)"""
    copies = [model_path(_clean_cid(mk.get("model"))) for mk in (m.get("sent") or []) if _clean_cid(mk.get("model"))]
    gcode = m.get("path") or (os.path.join(CAPTURE_DIR, os.path.basename(str(m["file"]))) if m.get("file") else "")
    for path in (gcode, os.path.join(CAPTURE_DIR, str(m["id"]) + ".json"), model_path(_clean_cid(m["id"]) or "-"), *copies):
        try:
            if path:
                os.remove(path)
        except OSError:
            pass
    fix_latest()


def _from_printer(m):
    return str((m or {}).get("from_file") or "").startswith("printer:")


def fix_latest():
    """latest.json says which slice is the newest (the Latest slice button loads it). It must be one OrcaSlicer made and that is still
    saved: not the printer's own copy of a print, read to find what it prints (before build 82 one of those took its place, and stayed
    there after it was dropped as not the print). Otherwise it is pointed at the newest slice OrcaSlicer made, or removed."""
    try:
        with open(CAPTURE_META, "r", encoding="utf-8") as handle:
            cur = json.load(handle)
    except Exception:
        return
    if not isinstance(cur, dict) or "id" not in cur:
        return                                            # (a capture from before there was a history)
    if os.path.isfile(os.path.join(CAPTURE_DIR, str(cur["id"]) + ".json")) and not _from_printer(cur):
        return
    best = next((m for m in list_captures() if m.get("id") != "legacy" and not _from_printer(m)), None)
    try:
        if best is not None:
            write_json(CAPTURE_META, _bare(best))
        else:
            os.remove(CAPTURE_META)
    except OSError:
        pass


ORPHAN_GCODE_S = 600.0             # a saved G-code with no facts beside it is removed after this long (one being saved has none for a moment)


def untie_guesses():
    """Build 83 moved a send to the plate sliced just before it by its layer count alone, without the printer's time (Matt's A1: a plate of
    8 h for a print of 23.6 h). Put those moves back on the slice the send was first tied to; moves made since say they were timed."""
    for m in list_captures():
        marks = list(m.get("sent") or [])
        bad = [x for x in marks if x.get("source") == "printer's job" and not x.get("timed") and str(x.get("why") or "").startswith("the printer's print has")]
        for x in bad:
            found = re.search(r"first tied to slice (\d+)", str(x.get("why") or ""))
            back = next((t for t in list_captures() if found and str(t["id"]) == found.group(1)), None)
            if back is not None:
                meta = _bare(back)
                meta["sent"] = list(meta.get("sent") or []) + [dict({k: v for k, v in x.items() if k != "why"}, source="print_job")]
                meta["sent"].sort(key=lambda r: float(r.get("t") or 0))
                _write_meta(meta)
            marks.remove(x)
            here = _bare(next(t for t in list_captures() if str(t["id"]) == str(m["id"])))
            here["sent"] = marks
            _write_meta(here)


def tidy_captures():
    """Remove saved G-code that no slice's facts point to (left by dropping a slice before build 82), and mend latest.json."""
    try:
        names = os.listdir(CAPTURE_DIR)
    except OSError:
        return
    now = time.time()
    for fname in names:
        if not fname.endswith(".gcode") or fname == os.path.basename(CAPTURE_FILE) or os.path.exists(os.path.join(CAPTURE_DIR, fname[:-6] + ".json")):
            continue
        path = os.path.join(CAPTURE_DIR, fname)
        try:
            if now - os.path.getmtime(path) > ORPHAN_GCODE_S:
                os.remove(path)
        except OSError:
            pass
    try:
        untie_guesses()
    except Exception:
        pass
    fix_latest()


SNAP_FRESH = 300.0                 # s after a send in which the open project is still the one that was sent
SNAP_KEEP = 4                      # copies of sent projects kept (the newest sends')
SNAP_ORPHAN_S = 600.0              # a copy that no send points to is removed after this long (one being written is not yet pointed to)


def snap_id(t):
    """The name a send's copy of its project is kept under (model_path of it): `s` and the send's time in ms. No slice has such an id."""
    return "s" + str(int(float(t) * 1000))


def prune_snapshots(metas=None):
    """Keep the copies of the projects sent that the last send of a saved slice points to (the newest SNAP_KEEP), and drop the rest."""
    metas = metas if metas is not None else list_captures()
    refs = []
    for m in metas:
        marks = m.get("sent") or []
        if marks and marks[-1].get("model"):
            refs.append((float(marks[-1].get("t") or 0), _clean_cid(marks[-1]["model"])))
    keep = {sid for _, sid in sorted(refs, reverse=True)[:SNAP_KEEP]}
    older = {sid for _, sid in refs} - keep                  # sends that have been followed by newer ones: their copies go at once
    try:
        names = os.listdir(CAPTURE_DIR)
    except OSError:
        return
    now = time.time()
    for name in names:
        hit = re.fullmatch(r"(s\d+)\.model", name)
        if not hit or hit.group(1) in keep:
            continue
        path = os.path.join(CAPTURE_DIR, name)
        try:
            if hit.group(1) in older or now - os.path.getmtime(path) > SNAP_ORPHAN_S:
                os.remove(path)
        except OSError:
            pass


def link_snapshot(meta, sid):
    """Point the slice's last send at the copy `sid` of the project it was sent from (and no older send at one: only the latest is kept)."""
    marks = [dict(mk) for mk in (meta.get("sent") or [])]
    for mk in marks[:-1]:
        old = _clean_cid(mk.pop("model", ""))
        if old and old != sid:                           # the copy of an earlier send of this slice is not wanted any more
            try:
                os.remove(model_path(old))
            except OSError:
                pass
    marks[-1]["model"] = sid
    out = _bare(meta)
    out["sent"] = marks
    _write_meta(out)
    return out


def capture_facts():
    """Lines for the diagnostics: what is saved."""
    metas = list_captures()
    out = [f"saved slices: {len(metas)} (the newest {HISTORY_MAX}, and the one last sent to a printer, are kept)"]
    for m in metas[:HISTORY_MAX + 1]:
        age = max(0, time.time() - (m.get("time") or m.get("mtime") or 0))
        out.append(f"  {str(m.get('id')):<15} {str(m.get('name'))[:34]:<34} layers {m.get('layers')}"
                   f"{'/' + str(m['layers_declared']) if m.get('layers_declared') not in (None, m.get('layers')) else ''}"
                   f"  {m.get('size', 0) / 1e6:6.1f} MB  {age / 60:6.0f} min ago" + (f"  sent x{len(m['sent'])}" if m.get("sent") else "")
                   + ("  model saved" if os.path.isfile(model_path(_clean_cid(m.get("id")) or "-")) else "")
                   + ("  sent project kept" if m.get("sent") and os.path.isfile(model_path(_clean_cid((m["sent"][-1] or {}).get("model")) or "-")) else ""))
    return out


_TEMP_SEEN = set()                 # folders OrcaSlicer's own paths showed its temp files to be under (the part before /orcaslicer_model/)
_MODEL_DIR_RE = re.compile(r"^(.+?)[/\\]orcaslicer_model[/\\]")


def note_temp_path(text):
    """OrcaSlicer named a file in its temp folder (a slice's path, an export event): that is where the temp folder is, whatever this
    Python thinks the temp folder is (inside OrcaSlicer, tempfile.gettempdir() can be another folder altogether)."""
    found = _MODEL_DIR_RE.match(str(text or ""))
    if found and os.path.isabs(found.group(1)):
        _TEMP_SEEN.add(found.group(1))
        return found.group(1)
    return None


def _user_temp_dir():
    """The operating system's temp folder for the user (macOS: /var/folders/../T), which an environment variable cannot move."""
    try:
        return os.confstr("CS_DARWIN_USER_TEMP_DIR")
    except (AttributeError, ValueError, OSError):
        return ""


def temp_roots():
    """The folders OrcaSlicer's temp files may be under (each holds orcaslicer_model/): the ones its own paths showed, then the usual places."""
    roots = []
    try:
        for meta in list_captures()[:HISTORY_MAX]:
            note_temp_path(meta.get("name"))
    except Exception:
        pass
    roots.extend(sorted(_TEMP_SEEN))
    for base in (_user_temp_dir(), tempfile.gettempdir()):
        if not base:
            continue
        if hasattr(os, "getuid"):
            roots.append(os.path.join(base, f"orcaslicer_{os.getuid()}"))
        roots.append(base)
    return list(dict.fromkeys(os.path.normpath(r) for r in roots if r))


def temp_tree_grants():
    """The folders OrcaSlicer keeps its own temp files in (each slice's G-code, the plate files of a send), as whole-folder grants ("<folder>/*").
    OrcaSlicer makes a new folder there for each session and file, so a grant of one file or folder at a time would ask again for every slice
    and every send."""
    out = []
    for base in (_user_temp_dir(), tempfile.gettempdir()):
        if not base:
            continue
        folder = os.path.join(base, f"orcaslicer_{os.getuid()}") if hasattr(os, "getuid") else os.path.join(base, "orcaslicer_model")
        grant = os.path.join(os.path.normpath(folder), "*")
        if os.path.isabs(grant) and grant not in out:
            out.append(grant)
    return out


_GRANTS = {"asked": [], "how": "not asked yet"}   # what declare_read_grants asked OrcaSlicer for, and how that went (for the report)


def declare_read_grants():
    """Asks OrcaSlicer (2.5 and later), once, while the plugin loads, to let it read its temp folder as a whole: one question instead of one for
    every new file or folder there. Read only. OrcaSlicer keeps the answer; one it already has is not asked again. An OrcaSlicer without the call
    asks per file as before."""
    ask = getattr(orca, "request_permissions", None)
    grants = temp_tree_grants()
    _GRANTS["asked"] = grants
    if not callable(ask) or not grants:
        _GRANTS["how"] = "this OrcaSlicer has no way to ask for a whole folder" if not callable(ask) else "no temp folder known"
        return False
    try:
        ask(fs_read=grants)
        _GRANTS["how"] = "asked when the plugin loaded (OrcaSlicer loads it only once that is answered Yes, or was already granted)"
        return True
    except Exception as exc:       # (a call this OrcaSlicer does not take as written: it asks per file, as before)
        _GRANTS["how"] = f"OrcaSlicer did not take the request ({type(exc).__name__}: {str(exc)[:120]})"
        return False


def find_temp_gcode():
    """OrcaSlicer keeps each plate's sliced G-code at
    <temp>/orcaslicer_model/<day>/<time>#<pid>#<model>/Metadata/.<pid>.<n>.gcode
    (see PartPlate::get_tmp_gcode_path). The plugin runs inside that same process, so the pid
    narrows it to this session. Reading there makes OrcaSlicer ask once for permission."""
    pid = os.getpid()
    best = None
    for root in temp_roots():
        pattern = os.path.join(root, "orcaslicer_model", "*", f"*#{pid}#*", "Metadata", f".{pid}.*.gcode")
        for path in glob.glob(pattern):
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            if best is None or mtime > best[1]:
                best = (path, mtime)
    return best


IMPORT_MAX_BYTES = 1024 * 1024 * 1024      # a plate's G-code bigger than this is not saved (from the temp folder or the printer): a day-long print's is hundreds of MB
IMPORT_MAX_FILES = 6
_IMPORT_LOG = []                            # (time, text): what was found in the temp folder and what became of it
_IMPORT_LOCK = threading.Lock()             # two imports at once would save a plate twice


def import_note(text):
    text = str(text)[:300]
    _IMPORT_LOG[:] = [row for row in _IMPORT_LOG if row[1] != text]       # the same thing said again moves to the end
    _IMPORT_LOG.append((time.time(), text))
    del _IMPORT_LOG[:-24]


def temp_plate_files():
    """Every plate's G-code OrcaSlicer holds in its temp folder for this session (see find_temp_gcode): [(path, mtime, size)],
    newest first. A plate file that is opened has its G-code put there too, though nothing was sliced."""
    pid = os.getpid()
    found = {}
    for root in temp_roots():
        for pattern in (f".{pid}.*.gcode", "plate_*.gcode"):          # (plate_<n>.gcode: a G-code file OrcaSlicer opened, ready to send)
            for path in glob.glob(os.path.join(root, "orcaslicer_model", "*", f"*#{pid}#*", "Metadata", pattern)):
                try:
                    found[path] = (path, os.path.getmtime(path), os.path.getsize(path))
                except OSError:
                    continue
    return sorted(found.values(), key=lambda row: -row[1])


def pending_temp_plates(metas=None):
    """The plate G-code in the temp folder that no saved slice is a copy of. A slice is a copy when its name is the file's path and it
    was saved after the file was last written, or (the file being touched after it was captured) is the same size and not much older."""
    metas = list_captures() if metas is None else metas
    saved = {}
    for m in metas:
        saved.setdefault(str(m.get("name") or ""), []).append((float(m.get("time") or m.get("mtime") or 0), int(m.get("size") or 0)))
    out = []
    for path, mtime, size in temp_plate_files():
        copies = saved.get(path[:-6] if path.lower().endswith(".gcode") else path, [])
        if size > 0 and not any(t >= mtime - 2.0 or (s == size and t >= mtime - 900.0) for t, s in copies):
            if _slice_with_content(metas, size, _md5_file(path)) is None:        # a plate file's plate saved under its own name is the same G-code
                out.append((path, mtime, size))
    return out


def import_temp_plates(limit=IMPORT_MAX_FILES):
    """Save a slice for each plate G-code in the temp folder that has none (the print of a plate file that was opened and sent, which
    the slicing step never saw). The slice is dated when the file was written. -> the new slices' facts, newest first."""
    made = []
    with _IMPORT_LOCK:
        try:
            pending = pending_temp_plates()
        except Exception as exc:
            import_note(f"could not look in the temp folder: {type(exc).__name__}: {str(exc)[:100]}")
            return made
        for path, mtime, size in pending[:limit]:
            made.extend(_import_one(path, mtime, size))
    return made


def _import_one(path, mtime, size):
    """One plate G-code of the temp folder saved as a slice. -> [its facts] or []."""
    tail = "/".join(path.replace("\\", "/").split("/")[-3:])
    try:
        if size > IMPORT_MAX_BYTES:
            import_note(f"{tail}: {size / 1e6:.0f} MB, too big to save")
            return []
        if time.time() - mtime < 5 and not stable(path, 3.0):
            import_note(f"{tail}: still being written, left for now")
            return []
        meta = store_capture(path, path, "File", when=mtime)
        # the same temp file saved before, from an earlier slicing of the project (sliced again and again while it is tuned): only the newest
        # is kept, unless the earlier one was sent (a print may be running from it), so they do not push the other slices out
        old = [m for m in list_captures() if m["id"] != meta["id"] and m.get("name") == meta.get("name") and not m.get("sent") and not m.get("send_file")]
        for m in old:
            drop_capture(m)
        import_note(f"{tail}: not saved before, so it was saved as slice {meta['id']} ({meta['layers']} layers)"
                    + (f", in place of {len(old)} earlier slicing(s) of it never sent" if old else ""))
        return [meta]
    except Exception as exc:
        import_note(f"{tail}: could not be saved ({type(exc).__name__}: {str(exc)[:100]})")
        return []


# ---- the plate file a send wrote ------------------------------------------------------------------------------------------------------
# When a plate is sent (or printed), OrcaSlicer packs it into <temp>/orcaslicer_model/<day>/<time>#<pid>#<model>/Metadata/.<pid>.<n>.3mf:
# the plate's G-code (Metadata/plate_<k>.gcode, the very text the printer is sent), the plate's name and the rest of what a .gcode.3mf holds.
# So the G-code of the print is known for certain, whichever plate of a project it is, and whether or not it was ever sliced where the
# capture step could see it. It is saved as a slice (or, when a saved slice holds the same G-code, that slice is the print), and marked
# as what a send wrote, so the tab shows it for the printer's job instead of another plate of the project that has the same layer count.
EXPORT_SETTLE_S = 2.0              # after OrcaSlicer says it wrote G-code, before it is looked at
SEND_FILE_MAX = 3                  # plate files a send wrote that are looked at (the newest)
SEND_FILE_AGE_S = 7 * 86400.0      # older ones are not the print
SEND_FILE_NEW_S = 120.0            # a plate file written this long before the send was started is the send's
_SEND_SEEN = {}                    # (path, written) -> [ids of the slices its plates are]: plate files looked at already
_SEND_LOCK = threading.Lock()
_SEND_STATE = {"refused": 0.0}     # when OrcaSlicer's permission gate last refused reading a plate file of a send


def _md5_file(path):
    digest = hashlib.md5()
    try:
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
    except OSError:
        return ""
    return digest.hexdigest()


def _slice_with_content(metas, size, digest):
    """The saved slice whose G-code is exactly this (the same size and md5), or None."""
    if not digest:
        return None
    for m in metas:
        if int(m.get("size") or 0) == int(size) and m.get("path") and _md5_file(m["path"]) == digest:
            return m
    return None


def temp_send_files():
    """The plate files OrcaSlicer wrote for this session's sends: [(path, written, size)], newest first."""
    pid = os.getpid()
    found = {}
    for root in temp_roots():
        for path in glob.glob(os.path.join(root, "orcaslicer_model", "*", f"*#{pid}#*", "Metadata", f".{pid}.*.3mf")):
            try:
                found[path] = (path, os.path.getmtime(path), os.path.getsize(path))
            except OSError:
                continue
    return sorted(found.values(), key=lambda row: -row[1])


def _plate_names(zf):
    """{plate number: the plate's name} from a plate file's model_settings.config."""
    try:
        text = zf.read("Metadata/model_settings.config").decode("utf-8", "replace")
    except Exception:
        return {}
    out = {}
    for block in re.findall(r"<plate>(.*?)</plate>", text, re.S):
        number, name = re.search(r'key="plater_id"\s+value="(\d+)"', block), re.search(r'key="plater_name"\s+value="([^"]*)"', block)
        if number and name and name.group(1).strip():
            out[int(number.group(1))] = html.unescape(name.group(1)).strip()
    return out


def _plate_count(zf):
    """How many plates the project in a plate file has (model_settings.config lists each), 0 when it does not say."""
    try:
        return len(re.findall(r"<plate>", zf.read("Metadata/model_settings.config").decode("utf-8", "replace")))
    except Exception:
        return 0


def _import_send_file(path, written):
    """The plates in one plate file a send wrote, each as a saved slice that is marked as what a send wrote. -> [slice ids]"""
    tail = "/".join(path.replace("\\", "/").split("/")[-3:])
    ids = []
    with zipfile.ZipFile(path) as zf:
        names, count = _plate_names(zf), _plate_count(zf)
        for number, entry, size in plate_entries(zf)[:IMPORT_MAX_FILES]:
            if size > IMPORT_MAX_BYTES:
                import_note(f"{tail} {entry}: {size / 1e6:.0f} MB, too big to save")
                continue
            digest = hashlib.md5()
            with zf.open(entry) as reader:
                for block in iter(lambda: reader.read(1024 * 1024), b""):
                    digest.update(block)
            same = _slice_with_content(list_captures(), size, digest.hexdigest())
            if same is not None:                              # the plate was sliced here and saved: that slice is the print
                meta = _bare(same)
                meta["send_file"], meta["send_mtime"] = path, written
                meta["plate"], meta["plates"] = int(number), max(int(count), int(number))      # which plate of the project was sent (see find_group)
                _write_meta(meta)
                import_note(f"{tail} {entry}: the G-code of slice {same['id']} ({same.get('layers')} layers)")
                ids.append(str(same["id"]))
                continue
            os.makedirs(CAPTURE_DIR, exist_ok=True)
            tmp = os.path.join(CAPTURE_DIR, "send.part")
            try:
                with zf.open(entry) as reader, open(tmp, "wb") as writer:
                    for block in iter(lambda: reader.read(1024 * 1024), b""):
                        writer.write(block)
                meta = store_capture(tmp, names.get(number) or f"{path}#plate_{number}", "File", when=written,
                                     extra={"from_file": path, "from_mtime": written, "from_entry": entry, "send_file": path, "send_mtime": written,
                                            "plate": int(number), "plates": max(int(count), int(number))})
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            import_note(f"{tail} {entry}: not saved before, so it was saved as slice {meta['id']} ({meta['layers']} layers)")
            ids.append(str(meta["id"]))
    return ids


def import_sent_plates(since=0.0):
    """Look at the plate files the sends of this session wrote (the newest SEND_FILE_MAX, each once) and make sure every plate in them is a
    saved slice marked as what a send wrote. `since`: only files written after that. -> [slice ids], the newest file's first."""
    ids, now = [], time.time()
    with _SEND_LOCK:
        try:
            files = temp_send_files()
        except Exception as exc:
            import_note(f"could not look for the plate files of sends: {type(exc).__name__}: {str(exc)[:100]}")
            return ids
        for path, written, size in files[:SEND_FILE_MAX]:
            if written < since or now - written > SEND_FILE_AGE_S or size <= 0:
                continue
            key = (path, written)
            if key in _SEND_SEEN:
                ids.extend(_SEND_SEEN[key])
                continue
            if now - written < 2.0 and not stable(path, 2.0):
                continue                                      # still being written: next time
            tail = "/".join(path.replace("\\", "/").split("/")[-3:])
            try:
                got = _import_send_file(path, written)
            except PermissionError:
                _SEND_STATE["refused"] = time.time()
                import_note(f"{tail}: OrcaSlicer's permission gate refused reading it; answer its prompt and it will be tried again")
                break
            except Exception as exc:
                import_note(f"{tail}: could not be read ({type(exc).__name__}: {str(exc)[:80]})")
                got = []
            _SEND_SEEN[key] = got
            ids.extend(got)
    return ids


SENT_AFTER_START_S = 120.0           # a send this long after a print started (the printer's clock against the Mac's) is not that print
SENT_BEFORE_SEND_S = 120.0           # a plate file written this long before a later send to the same printer is an older print's
_NOT_SENDS = ("printer's job", "plate file of the send")      # marks that move a send or find its slice again: not a send of their own


def last_send_to(dev, metas):
    """When a print was last sent to the printer with serial `dev`, as far as anything says: the sends heard of since OrcaSlicer started
    (one tied to no slice too) and the send marks the slices keep. 0 when no send named that printer."""
    if not dev:
        return 0.0
    d = _dev(dev)
    times = [r[0] for r in _SENT_EVENTS if r[1] != "printer" and r[5] == d]
    for m in metas:
        times += [float(x.get("t") or 0) for x in m.get("sent") or [] if _dev(x.get("dev")) == d and x.get("source") not in _NOT_SENDS]
    return max(times or [0.0])


def identified_send(metas, total, pct=-1, remain=-1, speed=0.0, dev=None, started=0.0):
    """Of the slices that are the G-code of a plate file a send wrote, the one sent last that is the printer's: its layer count is the
    printer's and its timeline does not contradict the printer's percent and minutes left, and (`started`: when the printer's print started)
    it was not sent after the print had started. One sent to this printer (`dev`, as OrcaSlicer said) comes before one whose printer is not
    known, however new: with two printers on the same model, the other printer's plate may have lost its printer (moved under build 91), and
    once a print has finished the printer may not say when it started (Matt's X2D, 15 Dec, picked again after its print: the A1's plate).
    A plate written before the printer's latest send is not it either: a plate file (.gcode.3mf) sent as it is writes no plate file of its own,
    and the A1's 13:08 plate, sent to it hours before and as many layers, was taken for the plate file Matt sent at 16:45 (16 Dec; the printer
    still showed the last print's 100% while it prepared, which no slice's time contradicts), so Live showed that print and its model.
    None when there is none."""
    best, named = None, None
    latest = last_send_to(dev, metas)
    for m in metas:
        sent = float(m.get("send_mtime") or 0)
        if sent <= 0 or m.get("id") == "legacy" or elsewhere(m, dev):        # (a plate sent to the other printer is not this one's print)
            continue
        if latest and sent < latest - SENT_BEFORE_SEND_S:
            continue        # this printer was sent something since: the plate an older print's (a plate file sent as it is writes no new one)
        if started > 0 and sent > started + SENT_AFTER_START_S:
            continue        # sent after this print had started: another printer's print (the same model on both, its send's printer not known)
        if total > 0 and total not in ({m.get("layers"), m.get("layers_declared")} - {None}):
            continue
        if total > 0 and capture_misfit(m, pct, remain, speed):
            continue
        if best is None or sent > best[0]:
            best = (sent, m)
        if dev and _dev(dev) in sent_to(m) and (named is None or sent > named[0]):
            named = (sent, m)
    return named[1] if named else best[1] if best else None


def temp_plate_report():
    """Lines for the problem report: the plate G-code in the temp folder, and what was done with it."""
    out = []
    try:
        pending = {path for path, _, _ in pending_temp_plates()}
        files = temp_plate_files()
    except Exception as exc:
        return [f"  could not look ({type(exc).__name__}: {str(exc)[:100]})"]
    for path, mtime, size in files[:10]:
        tail = "/".join(path.replace("\\", "/").split("/")[-3:])
        out.append(f"  {tail}  {size / 1e6:.1f} MB, written {time.strftime('%H:%M:%S', time.localtime(mtime))}  "
                   + ("NOT SAVED AS A SLICE" if path in pending else "saved as a slice"))
    try:
        for path, written, size in temp_send_files()[:SEND_FILE_MAX]:
            tail = "/".join(path.replace("\\", "/").split("/")[-3:])
            ids = _SEND_SEEN.get((path, written))
            out.append(f"  {tail}  {size / 1e6:.1f} MB, written {time.strftime('%H:%M:%S', time.localtime(written))}: the plate file of a send; "
                       + ("not looked at yet" if ids is None else ("its plate(s) are slice " + ", ".join(ids)) if ids else "no plate G-code taken from it"))
    except Exception as exc:
        out.append(f"  could not look for the plate files of sends ({type(exc).__name__}: {str(exc)[:100]})")
    out.extend(f"  {time.strftime('%H:%M:%S', time.localtime(when))}  {text}" for when, text in _IMPORT_LOG)
    return out or ["  (no plate G-code found there for this OrcaSlicer session)"]


# ---- the plate file that was sent ---------------------------------------------------------------------------------------------------
# OrcaSlicer opens a plate file (.gcode.3mf) without slicing, so the capture step never sees its G-code, and nothing of it is left in
# its temp folder. The G-code is in the file itself: it is read from the file on disk when OrcaSlicer's events or its list of recent files
# say where that is, else from the printer's own copy of the file (its storage, over FTPS, with the access code Live uses).
_FILE_EVENTS = []                  # (time, event, name, msg): what OrcaSlicer said about projects, exports and uploads
_FILE_EVENT_NAMES = ("NewProject", "ProjectOpened", "ProjectAfterSave", "ProjectClosed", "GCodeExportFinished", "UploadStarted", "UploadFinished")
_PLATE_ENTRY_RE = re.compile(r"(?:^|/)plate_(\d+)\.gcode$", re.I)
_3MF_END_RE = re.compile(r"(\.gcode)?\.3mf$", re.I)
FILE_LOOKS = 6                     # plate files opened to see whether they hold the print
FTPS_PORT = 990
FTPS_USER = "bblp"
FETCH_MAX_BYTES = 1024 * 1024 * 1024          # a printer file bigger than this is not read (up to build 83: 160 MB, too small for a day-long print)
FETCH_RETRY = 300.0                # s before a fetch from the printer that did not work is tried again
FETCH_SOON = 20.0                  # s before the printer is asked again for a job's file it did not have (yet): an X1-class printer writes the
                                   # file of a print sent from Bambu Studio or Bambu's cloud some seconds after the print has started
FETCH_TRIES = 4                    # files read from the printer at most in one look
FETCH_ANY_MAX = 2                  # when no file there is named like the job: its newest files, kept only for a plate with the job's layers
NAMED_RETRY = 60.0                 # s before the plate files are looked at again for a job whose layer count is not known yet
_NAMED_LOOKED = {}
_FETCH_FAILED = {}                 # job -> time before which the printer is not asked again for it
_FETCH_SEEN = set()                # (file on the printer, its size): read already, whatever was kept of it
_FETCH_LAST = {"key": "", "what": "", "time": 0.0}       # how the last look at the printer ended: read, missing, unmatched, failed, busy
_FETCH_LOCK = threading.Lock()     # one read from the printer at a time
_PRINTER_FOLDERS = ("/cache", "/", "/sdcard/cache")      # where printers keep the files they print (a cloud print's in /cache)


def note_file_event(event, ctx):
    """Remember what OrcaSlicer says about projects, exports and uploads: the names (sometimes paths) of the files it works with."""
    name = _enum_name(event)
    if name in _FILE_EVENT_NAMES:
        note_temp_path(getattr(ctx, "msg", ""))
        note_temp_path(getattr(ctx, "name", ""))
        _FILE_EVENTS.append((time.time(), name, str(getattr(ctx, "name", "") or "")[:300], str(getattr(ctx, "msg", "") or "")[:300]))
        del _FILE_EVENTS[:-20]


def config_files():
    """Where OrcaSlicer's own settings file may be: beside the plugins folder, and the usual places."""
    out, folder = [], PLUGIN_DIR
    for _ in range(5):
        folder = os.path.dirname(folder)
        out.append(os.path.join(folder, "OrcaSlicer.conf"))
    home = os.path.expanduser("~")
    out += [os.path.join(home, "Library", "Application Support", "OrcaSlicer", "OrcaSlicer.conf"),
            os.path.join(home, ".config", "OrcaSlicer", "OrcaSlicer.conf"),
            os.path.join(os.environ.get("APPDATA") or home, "OrcaSlicer", "OrcaSlicer.conf")]
    return list(dict.fromkeys(out))


def recent_files():
    """The .3mf files OrcaSlicer lists as recently opened, newest first, and the settings file they came from: ([paths], file)."""
    for path in config_files():
        try:
            if not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
            data = json.JSONDecoder().raw_decode(text.lstrip())[0]       # the file ends with a checksum comment
        except PermissionError:
            raise
        except Exception:
            continue
        found = []

        def walk(node):
            if isinstance(node, dict):
                for key in sorted(node, key=lambda k: (0, int(k), "") if str(k).isdigit() else (1, 0, str(k))):
                    walk(node[key])
            elif isinstance(node, list):
                for item in node:
                    walk(item)
            elif isinstance(node, str) and node.lower().endswith(".3mf") and os.path.isabs(node):
                found.append(node)
        walk(data)
        return list(dict.fromkeys(found))[:40], path
    return [], ""


def _stem(text):
    return _norm(_3MF_END_RE.sub("", os.path.basename(str(text or ""))))


def plate_file_candidates(hint=""):
    """The .3mf files that may be the plate file that was sent: [(path, mtime, size, where)], best first. A name like the hint (the printer's
    file) comes first; then the files OrcaSlicer opened, saved or exported since the plugin started, newest first; then its recent files."""
    seen = {}

    def add(path, where):
        path = str(path or "").strip()
        if path in seen or not (path.lower().endswith(".3mf") and os.path.isabs(path)):
            return
        try:
            info = os.stat(path)
        except OSError:
            return
        seen[path] = (path, info.st_mtime, info.st_size, where)
    for _, event, name, msg in reversed(_FILE_EVENTS):
        add(name, event)
        add(msg, event)
    for path in recent_files()[0]:
        add(path, "recent files")
    rows = list(seen.values())
    want = _stem(hint)
    if want:
        rows.sort(key=lambda r: 0 if _names_match(want, _stem(r[0])) else 1)      # stable: recency stays
    return rows


def plate_entries(zf):
    """[(plate number, entry name, size)] of the plate G-code a .3mf holds."""
    out = []
    for info in zf.infolist():
        m = _PLATE_ENTRY_RE.search(info.filename)
        if m:
            out.append((int(m.group(1)), info.filename, info.file_size))
    return sorted(out)


def _saved_from(label, stamp, entry):
    return any(m.get("from_file") == label and m.get("from_mtime") == stamp and m.get("from_entry") == entry for m in list_captures())


def save_plates(zf, label, stamp, when=None):
    """Save the plate G-code held by an open .3mf as slices, each once (a plate already saved from this file, as it is now, is left).
    `label` and `stamp` say where it came from. -> [new slices' facts]"""
    made = []
    for number, entry, size in plate_entries(zf)[:IMPORT_MAX_FILES]:
        if _saved_from(label, stamp, entry):
            continue
        if size > IMPORT_MAX_BYTES:
            import_note(f"{os.path.basename(label)} {entry}: {size / 1e6:.0f} MB, too big to save")
            continue
        os.makedirs(CAPTURE_DIR, exist_ok=True)
        tmp = os.path.join(CAPTURE_DIR, "import.part")
        try:
            with zf.open(entry) as reader, open(tmp, "wb") as writer:
                while True:
                    block = reader.read(1024 * 1024)
                    if not block:
                        break
                    writer.write(block)
            meta = store_capture(tmp, f"{label}#plate_{number}", "File", when=when,
                                 extra={"from_file": label, "from_mtime": stamp, "from_entry": entry})
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        made.append(meta)
        import_note(f"{os.path.basename(label)} {entry}: saved as slice {meta['id']} ({meta['layers']} layers)")
    return made


def _have_layers(label, total):
    return total <= 0 or any(m.get("from_file") == label and total in ({m.get("layers"), m.get("layers_declared")} - {None})
                             for m in list_captures())


def import_from_files(hint="", total=0, named_only=False):
    """The printer is on a job whose G-code no saved slice has: look in the plate files OrcaSlicer works with (the one named like the
    printer's file first; with `named_only`, only those) and save the plates they hold. -> the new slices' facts."""
    made = []
    with _IMPORT_LOCK:
        try:
            rows = plate_file_candidates(hint)
        except PermissionError:
            import_note("OrcaSlicer's permission gate refused reading its recent files; answer its prompt and it will be tried again")
            return made
        except Exception as exc:
            import_note(f"could not list the plate files ({type(exc).__name__}: {str(exc)[:100]})")
            return made
        want = _stem(hint)
        named = [r for r in rows if want and _names_match(want, _stem(r[0]))]
        rows = named if named_only else (named or rows)      # a file named like the printer's is the one; else any
        if not rows:
            import_note(f"no plate file named like {os.path.basename(str(hint))} is known" if named_only
                        else "no .3mf file is known: OrcaSlicer's events and recent files name none that exists")
        for path, mtime, size, where in rows[:FILE_LOOKS]:
            try:
                with zipfile.ZipFile(path) as zf:
                    plates = plate_entries(zf)
                    if not plates:
                        import_note(f"{os.path.basename(path)} ({where}): no plate G-code in it")
                        continue
                    new = save_plates(zf, path, mtime, when=mtime)
                made.extend(new)
                if not new:
                    import_note(f"{os.path.basename(path)} ({where}): {len(plates)} plate(s), all saved already")
            except PermissionError:
                import_note(f"{os.path.basename(path)} ({where}): OrcaSlicer's permission gate refused reading it; answer its prompt and it will be tried again")
                break
            except Exception as exc:
                import_note(f"{os.path.basename(path)} ({where}): could not be read ({type(exc).__name__}: {str(exc)[:80]})")
                continue
            if _have_layers(path, total):
                break
    return made


class _ImplicitFTPS(ftplib.FTP_TLS):
    """FTP over TLS from the first byte (port 990), the way Bambu printers speak it."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._sock = None

    @property
    def sock(self):
        return self._sock

    @sock.setter
    def sock(self, value):
        if value is not None and not isinstance(value, ssl.SSLSocket):
            value = self.context.wrap_socket(value)
        self._sock = value

    # ftplib ends each transfer by shutting the TLS layer of the data connection down, and fails when the server just closes it (some
    # do): the data has all arrived by then, so that failure is of no interest.
    @staticmethod
    def _end_tls(conn):
        if isinstance(conn, ssl.SSLSocket):
            try:
                conn.unwrap()
            except (ssl.SSLError, OSError):
                pass

    def retrbinary(self, cmd, callback, blocksize=8192, rest=None):
        self.voidcmd("TYPE I")
        with self.transfercmd(cmd, rest) as conn:
            while True:
                data = conn.recv(blocksize)
                if not data:
                    break
                callback(data)
            self._end_tls(conn)
        return self.voidresp()

    def retrlines(self, cmd, callback=None):
        callback = callback or print
        self.sendcmd("TYPE A")
        with self.transfercmd(cmd) as conn, conn.makefile("r", encoding=self.encoding) as lines:
            while True:
                line = lines.readline(self.maxline + 1)
                if len(line) > self.maxline:
                    raise ftplib.Error("got more than %d bytes" % self.maxline)
                if not line:
                    break
                callback(line.rstrip("\r\n"))
            self._end_tls(conn)
        return self.voidresp()


def _ftps_open(host, code, port=None):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE                 # the printer's certificate is self-signed
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    ftp = _ImplicitFTPS(context=ctx, timeout=15)
    ftp.connect(host, port or FTPS_PORT)
    ftp.login(FTPS_USER, code)
    ftp.prot_p()
    return ftp


_FTP_OPEN = _ftps_open             # replaced by the tests


def printer_file_names(file, job):
    """The names the printer's copy of the plate file may have."""
    out = []
    for base in (file, job):
        base = os.path.basename(str(base or "").strip())
        if not base:
            continue
        stem = _3MF_END_RE.sub("", base)
        for name in (base, stem + ".gcode.3mf", stem + ".3mf"):
            if name not in out:
                out.append(name)
    return out


def _file_key(name):
    """A file's or a job's name the way the printer's and the slicers' spellings of it compare: no folder, no .gcode.3mf / .3mf / .gcode,
    letters and digits only (Bambu Studio, Bambu's cloud and the printer write spaces and some other characters of a name as others)."""
    base = os.path.basename(str(name or "").replace("\\", "/").strip())
    stem = re.sub(r"(\.gcode)?\.3mf$|\.gcode$", "", base, flags=re.I)
    return _norm(stem) or stem.lower()


def job_keys(file, job):
    """The keys (_file_key) of the names the printer gives its job. A file name that is the plate's G-code inside the file (an X1 or X2D on a
    print sent from Bambu Studio or the cloud says /data/Metadata/plate_1.gcode) names no file on its storage."""
    out = []
    for text in (file, job):
        text = str(text or "").strip()
        if text and not _PLATE_ENTRY_RE.search(text.replace("\\", "/")):
            key = _file_key(text)
            if key and key not in out:
                out.append(key)
    return out


_LIST_RE = re.compile(r"^[-dl][-rwxsStT]{9}\S*\s+\d+\s+\S+\s+\S+\s+(\d+)\s+([A-Za-z]{3})\s+(\d{1,2})\s+(\d{1,2}:\d{2}|\d{4})\s+(.+)$")
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def parse_list_line(line, now=None):
    """One line of the printer's folder listing (LIST, as `ls -l` writes it) -> (name, size, time) or None. The time is the printer's clock,
    good for telling its files' order only. A date without a year is in the last twelve months."""
    found = _LIST_RE.match(str(line or "").rstrip("\r\n"))
    if not found or found.group(2).lower() not in _MONTHS:
        return None
    size, month, day, when, name = int(found.group(1)), _MONTHS[found.group(2).lower()], int(found.group(3)), found.group(4), found.group(5)
    now = time.time() if now is None else now
    year, hour, minute = time.localtime(now).tm_year, 0, 0
    if ":" in when:
        hour, minute = (int(v) for v in when.split(":"))
    else:
        year = int(when)
    try:
        stamp = time.mktime((year, month, day, hour, minute, 0, 0, 0, -1))
        if ":" in when and stamp > now + 2 * 86400:
            stamp = time.mktime((year - 1, month, day, hour, minute, 0, 0, 0, -1))
    except (OverflowError, ValueError):
        stamp = 0.0
    return name, size, float(stamp)


def printer_files(ftp):
    """The .3mf files in the printer's folders: [(path, size or None, time or 0)]. The listing (LIST) gives their sizes and times; a printer
    that does not give it is asked for the names alone (NLST)."""
    out, seen, now = [], set(), time.time()
    for folder in _PRINTER_FOLDERS:
        rows = []
        try:
            lines = []
            ftp.retrlines("LIST " + folder, lines.append)
            rows = [row for row in (parse_list_line(line, now) for line in lines[:3000]) if row]
        except Exception:
            rows = []
        if not rows:
            try:
                rows = [(name, None, 0.0) for name in ftp.nlst(folder)[:3000]]
            except Exception:
                continue
        for name, size, stamp in rows:
            if not str(name).lower().endswith(".3mf"):
                continue
            path = name if "/" in name else folder.rstrip("/") + "/" + name
            if path not in seen:
                seen.add(path)
                out.append((path, size, stamp))
    return out


def _layer_counts(meta):
    return {meta.get("layers"), meta.get("layers_declared")} - {None}


def fetch_from_printer(cfg, file, job, total, wait=0.0):
    """The printer is on a job whose G-code no saved slice has, and no plate file on disk held it: read the printer's own copy of the job's
    file (FTPS, as Live reads its status: the same address and access code) and save its plates. That is how a print sent from Bambu Studio,
    Bambu Handy or Bambu's cloud is found: OrcaSlicer never had its G-code. The files named like the job are read first, newest first, in every
    folder the printer keeps them in; when none is, its newest files, of which only a plate with the job's layer count is kept. A file not
    there yet is asked for again soon (FETCH_SOON). `wait`: s to wait for another read from the printer to end. -> the new slices' facts."""
    host, code = str(cfg.get("host") or ""), str(cfg.get("code") or "")
    keys = job_keys(file, job)
    key = f"{file}|{job}|{total}"
    if not (host and code and (keys or total > 0)) or time.time() < _FETCH_FAILED.get(key, 0.0):
        return []
    got_lock = _FETCH_LOCK.acquire(timeout=wait) if wait > 0 else _FETCH_LOCK.acquire(blocking=False)
    if not got_lock:
        _FETCH_LAST.update(key=key, what="busy", time=time.time())
        return []
    clean = lambda text: str(text).replace(host, "<printer>").replace(code, "<code>")
    said = ", ".join(printer_file_names(file, job)[:2]) or "the job"
    tmp = os.path.join(CAPTURE_DIR, "fetch.part")
    ftp = None

    def ended(what, retry=0.0, note=""):
        if note:
            import_note(note)
        if retry:
            _FETCH_FAILED[key] = time.time() + retry
        _FETCH_LAST.update(key=key, what=what, time=time.time())
    try:
        os.makedirs(CAPTURE_DIR, exist_ok=True)
        ftp = _FTP_OPEN(host, code)
        files = printer_files(ftp)
        named = sorted((f for f in files if _file_key(f[0]) in keys), key=lambda f: -f[2])      # (stable: /cache first when no times)
        others = sorted((f for f in files if f not in named and f[2] > 0), key=lambda f: -f[2])[:FETCH_ANY_MAX] if total > 0 else []
        if not named and not others:
            ended("missing", FETCH_SOON, f"the printer's storage has no file named like {said} (yet: asked again in {FETCH_SOON:.0f} s)")
            return []
        made, tries, fresh = [], 0, False
        for path, size, _, is_named in [f + (True,) for f in named] + [f + (False,) for f in others]:
            if tries >= FETCH_TRIES or (made and (total <= 0 or any(total in _layer_counts(m) for m in made))):
                break
            if size is None:
                try:
                    ftp.voidcmd("TYPE I")
                    size = ftp.size(path)
                except Exception:
                    size = None
            label, stamp = "printer:" + path, float(size or 0)
            if size is not None and ((label, stamp) in _FETCH_SEEN or any(m.get("from_file") == label and m.get("from_mtime") == stamp for m in list_captures())):
                continue                                # this very file was read before
            if size is not None and size > FETCH_MAX_BYTES:
                import_note(f"{os.path.basename(path)} on the printer: {size / 1e6:.0f} MB, too big to read")
                continue
            tries, fresh = tries + 1, True
            got = [0]
            with open(tmp, "wb") as out:
                def block(data):
                    got[0] += len(data)
                    if got[0] > FETCH_MAX_BYTES:
                        raise ValueError("more than the limit")
                    out.write(data)
                ftp.retrbinary("RETR " + path, block, 65536)
            if stamp == 0:
                stamp = float(got[0])
            _FETCH_SEEN.add((label, stamp))
            with _IMPORT_LOCK:
                with zipfile.ZipFile(tmp) as zf:
                    new = save_plates(zf, label, stamp)
            if not is_named:                            # not named like the job: only a plate with its layer count is the print
                for meta in [m for m in new if total not in _layer_counts(m)]:
                    drop_capture(meta)
                new = [m for m in new if total in _layer_counts(m)]
                import_note(f"{os.path.basename(path)} on the printer (one of its newest files; none is named like {said}): "
                            + (f"plate with {total} layers saved" if new else f"no plate with {total} layers"))
            elif not new:
                import_note(f"{os.path.basename(path)} on the printer: read ({got[0] / 1e6:.1f} MB), no new plate G-code in it")
            made.extend(new)
        if made:
            ended("read")
        elif fresh:                                     # read, and not the print: the printer may not have written the job's own file yet
            ended("unmatched", FETCH_SOON)
        else:
            _FETCH_LAST.update(key=key, what="read before", time=time.time())
        return made
    except PermissionError:
        _FETCH_LAST.update(key=key, what="refused", time=time.time())
        import_note("OrcaSlicer's permission gate refused the connection to the printer's file storage; answer its prompt and it will be tried again")
        return []
    except Exception as exc:
        ended("failed", FETCH_RETRY, "could not read the plate file from the printer: " + clean(f"{type(exc).__name__}: {str(exc)[:100]}"))
        return []
    finally:
        if ftp is not None:
            try:
                ftp.quit()
            except Exception:
                try:
                    ftp.close()
                except Exception:
                    pass
        try:
            os.remove(tmp)
        except OSError:
            pass
        _FETCH_LOCK.release()


def foreign_print(meta, job, file, dev="", started=0.0):
    """A slice picked for the printer's job by its layer count may not be the print: the print may have been sent from Bambu Studio, Bambu
    Handy or Bambu's cloud (OrcaSlicer never saw it), of another model with as many layers or of the same project sliced there. Never when the
    slice is the G-code of a send's plate file or was read from the printer, nor when it was sent to this printer and is named like the job.
    When the printer says when its print started (`started`, s): when OrcaSlicer sent neither it nor any other slice to this printer around
    then (REC_SENT_BEFORE_S before to two minutes after). Otherwise: when it was never sent to this printer and is named unlike the job, and
    OrcaSlicer sent no print a short while ago (then the job is that send's, and its name is often not the slice's).
    -> True when the printer's own file of the job should be looked for."""
    keys = job_keys(file, job)
    if not (keys or started > 0) or float(meta.get("send_mtime") or 0) > 0 or str(meta.get("from_file") or "").startswith("printer:"):
        return False
    here = lambda x: not dev or not _dev(x.get("dev")) or _dev(x.get("dev")) == _dev(dev)     # (sent to this printer, or to one OrcaSlicer did not name)
    marks = meta.get("sent") or []
    names = [_norm(os.path.basename(str(meta.get("name") or "")))] + [_norm(x.get("job")) for x in marks]
    named = any(_names_match(k, n) for k in keys for n in names)
    if named and any(here(x) for x in marks):
        return False                                     # (a printer whose clock is off cannot make OrcaSlicer's own send look foreign)
    if started > 0:
        around = lambda m: any(here(x) and started - REC_SENT_BEFORE_S <= float(x.get("t") or 0) <= started + 120.0 for x in m.get("sent") or [])
        return not around(meta) and not any(around(m) for m in list_captures())
    sends = [r for r in _sends_for(dev) if r[1] != "printer"]
    if sends and time.time() - sends[-1][0] <= RETIE_WINDOW:
        return False                                     # OrcaSlicer sent a print a short while ago: that is the job (retie_sent moves its tie)
    return not named and not any(here(x) for x in marks)


def fetch_again_in(file, job, total):
    """When the tab should look again for a job the printer did not have the file of (s), 0 when looking again would not help."""
    if _FETCH_LAST["key"] != f"{file}|{job}|{total}" or _FETCH_LAST["what"] not in ("missing", "unmatched", "busy"):
        return 0.0
    return max(5.0, _FETCH_FAILED.get(_FETCH_LAST["key"], 0.0) - time.time()) + 2.0


def printer_copy(metas, job, file, total, pct=-1, remain=-1, speed=0.0):
    """The slice read from the printer's own file of this job (see fetch_from_printer): the file is named like the job and the plate has the
    printer's layer count, and a timeline the printer's percent and minutes left do not contradict. That is what the printer prints, whatever
    else was sent or sliced. The newest such, None when there is none."""
    keys = job_keys(file, job)
    if not keys or total <= 0:
        return None
    for meta in metas:
        src = str(meta.get("from_file") or "")
        if src.startswith("printer:") and _file_key(src[8:]) in keys and total in _layer_counts(meta) and not capture_misfit(meta, pct, remain, speed):
            return meta
    return None


def temp_scan_lines(limit=15, scan_max=4000):
    """What OrcaSlicer keeps in its temp folder (the newest files), for the report: whether it can be looked at, and what is there."""
    out = []
    for root in temp_roots():
        base = os.path.join(root, "orcaslicer_model")
        try:
            if not os.path.isdir(base):
                out.append(f"  {root}: no orcaslicer_model folder")
                continue
            rows, errors = [], []
            for folder, dirs, files in os.walk(base, onerror=errors.append):
                if folder[len(base):].count(os.sep) > 4:
                    dirs[:] = []
                    continue
                for name in files:
                    path = os.path.join(folder, name)
                    try:
                        info = os.stat(path)
                        rows.append((info.st_mtime, info.st_size, path))
                    except OSError:
                        pass
                if len(rows) > scan_max:
                    break
            rows.sort(reverse=True)
            out.append(f"  {root}: {len(rows)} file(s) under orcaslicer_model" + (f"; {len(errors)} folder(s) could not be read: {errors[0]}" if errors else ""))
            for mtime, size, path in rows[:limit]:
                out.append(f"    {os.path.relpath(path, base)}  {size / 1e6:.2f} MB  {(time.time() - mtime) / 60:.0f} min ago")
        except Exception as exc:
            out.append(f"  {root}: could not look ({type(exc).__name__}: {str(exc)[:80]})")
    return out


def plate_file_report():
    """Lines for the problem report: where a plate file's G-code was looked for, and what became of it."""
    out = []
    now = time.time()
    out.append("  OrcaSlicer's project, export and upload events (newest last):")
    out.extend([f"    {time.strftime('%H:%M:%S', time.localtime(when))}  {event}  name={name!r}" + (f"  msg={msg!r}" if msg else "")
                for when, event, name, msg in _FILE_EVENTS] or ["    (none seen since the plugin started)"])
    try:
        recent, source = recent_files()
        out.append(f"  recent files in OrcaSlicer's settings ({'found' if source else 'settings file not found'}): {len(recent)}")
        rows = plate_file_candidates()
    except PermissionError:
        return out + ["  OrcaSlicer's permission gate refused reading its settings or the files"]
    except Exception as exc:
        return out + [f"  could not look ({type(exc).__name__}: {str(exc)[:100]})"]
    for path, mtime, size, where in rows[:8]:
        try:
            with zipfile.ZipFile(path) as zf:
                plates = [f"plate {n}" for n, _, _ in plate_entries(zf)]
        except Exception as exc:
            plates = [f"not readable as a zip: {type(exc).__name__}"]
        out.append(f"    {path}  {size / 1e6:.1f} MB, {(now - mtime) / 60:.0f} min old ({where}): " + (", ".join(plates) or "no plate G-code"))
    out.append("  what was done about it:")
    out.extend([f"    {time.strftime('%H:%M:%S', time.localtime(when))}  {text}" for when, text in _IMPORT_LOG] or ["    (nothing yet)"])
    return out


def stable(path, wait=4.0):
    """Wait until a file stops growing (the slicer may still be writing it)."""
    deadline = time.time() + wait
    last = -1
    while time.time() < deadline:
        try:
            size = os.path.getsize(path)
        except OSError:
            return False
        if size == last and size > 0:
            return True
        last = size
        time.sleep(0.25)
    return last > 0


def when_text(mtime):
    age = max(0, time.time() - mtime)
    if age < 90:
        return "sliced just now"
    if age < 3600:
        return f"sliced {int(age // 60)} min ago"
    return "sliced " + time.strftime("%H:%M", time.localtime(mtime))


# --------------------------------------------------------------------------- #
# live: follow the printer
# --------------------------------------------------------------------------- #
LIVE_KEY = "live"                    # key of the capability config that holds the printer settings
PRINTERS_MAX = 8
_NAME_RE = re.compile(r"^[^\x00-\x1f<>]{1,40}$")


def printers_of(raw):
    """The printers saved under LIVE_KEY: ([{"id", "name", "host", "serial", "code"}], the active one's id). The settings of the one printer
    the plugin used to keep ({host, serial, code}) are the first printer, "p1"."""
    if not isinstance(raw, dict):
        return [], ""
    if "printers" not in raw:
        if raw.get("host") or raw.get("serial") or raw.get("code"):
            return [{"id": "p1", "name": "Printer 1", "host": str(raw.get("host") or ""), "serial": str(raw.get("serial") or ""),
                     "code": str(raw.get("code") or "")}], "p1"
        return [], ""
    out = []
    for p in raw.get("printers") or []:
        if isinstance(p, dict) and re.match(r"^p\d{1,3}$", str(p.get("id") or "")) and not any(q["id"] == p["id"] for q in out):
            out.append({"id": str(p["id"]), "name": str(p.get("name") or p["id"])[:40], "host": str(p.get("host") or ""),
                        "serial": str(p.get("serial") or ""), "code": str(p.get("code") or "")})
    active = str(raw.get("active") or "")
    if not any(p["id"] == active for p in out):
        active = out[0]["id"] if out else ""
    return out[:PRINTERS_MAX], active


def active_printer(raw):
    """The settings ({host, serial, code, id, name}) of the printer Live and the camera use, {} when none is saved."""
    printers, active = printers_of(raw)
    return next((dict(p) for p in printers if p["id"] == active), {})
BAMBU_PORT = 8883
# A printer that is not printing is let go of: its connection closed, looked at again now and then. An A1 or P1 answers only a few
# connections, and a printer held for days by idle feeds (Live in two windows, the background recorders, the camera) is one OrcaSlicer
# could not reach to send a print: Matt rebooted his X2D twice for it (28 Dec).
REST_STATES = ("idle", "finished", "failed")      # not printing (a paused print is printing; a state not known yet is not let go of)
REST_AFTER_S = 120.0                 # not printing for this long: the connection is closed (the feed "rests"; the finish is seen first)
REST_CHECK_S = 120.0                 # a resting Live feed looks again this often (a look: connect, one report, close)
REST_CHECK_BG_S = 300.0              # a resting background recorder's feed
REST_WAKE_HOLD_S = 300.0             # a print sent from OrcaSlicer: the feeds to that printer connect at once and stay at least this long
CHECK_WAIT_S = 20.0                  # a look with no state from the printer in this long ends (and the feed rests again)
RETRY_SLOW_AFTER = 10                # a printer unreachable this many times in a row is tried every RETRY_SLOW_S (not every 30 s)
RETRY_SLOW_S = 120.0
LIVE_HEARTBEAT = 2.0                 # the page treats a feed that is silent for longer as offline
LIVE_REQUEST_EVERY = 120.0           # ask for a full status report now and then (the printer sends changes)
# the Live debug recording: what each message from the printer carried, and when it arrived (the page keeps it, see "debug" in app.js)
RAW_SKIP = {"ams", "xcam", "ipcam", "lights_report", "upgrade_state", "vt_tray", "net", "hms", "command", "msg", "sequence_id",
            "reason", "result", "cfg", "fun", "aux", "stat", "online", "device", "flag3", "mess_production_state"}      # too big or no use: only their names are noted
RAW_KEEP = 400                       # messages kept between two posts to the page
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?$")
_SERIAL_RE = re.compile(r"^[A-Za-z0-9]{6,32}$")
LIVE_STATES = {"RUNNING": "running", "PAUSE": "paused", "FINISH": "finished", "FAILED": "failed",
               "IDLE": "idle", "PREPARE": "prepare", "SLICING": "prepare", "INIT": "idle"}
# Fans a model does not have. A printer still reports all three fan slots, and on some the fans that are not there show a
# copy of another fan's speed (an A1 reports its part fan's value as its chamber fan), so the slicer decides what to show from
# the model, and so do we. The model is the code a serial number starts with (Bambu's own list: wiki.bambulab.com/general/find-sn).
# Only what is known to be missing is listed; any other model shows all three fans as reported.
NO_FANS = {"030": ("aux", "chamber"),     # A1 mini
           "039": ("chamber",)}           # A1
# what the printer is doing (its stg_cur code), from the lists the community keeps for these printers; -1, 0 and 255 mean
# idle or plain printing and give no text, an unknown code is shown as "stage N"
STAGES = {1: "Auto bed leveling", 2: "Heating the bed", 3: "Sweeping the XY mechanism", 4: "Changing filament", 5: "Paused (M400)",
          6: "Paused: filament ran out", 7: "Heating the nozzle", 8: "Calibrating extrusion", 9: "Scanning the bed",
          10: "Inspecting the first layer", 11: "Identifying the build plate", 12: "Calibrating micro lidar",
          13: "Homing the toolhead", 14: "Cleaning the nozzle tip", 15: "Checking the nozzle temperature",
          16: "Paused by the user", 17: "The front cover fell", 18: "Calibrating the lidar", 19: "Calibrating extrusion flow",
          20: "Paused: nozzle temperature fault", 21: "Paused: bed temperature fault", 22: "Unloading filament", 24: "Loading filament", 29: "Cooling the chamber",
          39: "Nozzle offset calibration", 49: "Heating the chamber", 51: "Printing calibration lines", 54: "Waiting for the heatbed temperature", 73: "Build plate alignment detection",
          74: "Heated bed foreign object detection"}     # (29, 39, 49, 51, 54, 73, 74: the X2D's names for them, as Matt read them on its screen)


# Bambu's speed modes (spd_lvl) and the speed each one runs at, as a percentage of the Standard speed the slicer's times are for;
# the printer also reports that percentage itself (spd_mag), which wins when it is there
SPEED_LEVELS = {1: 50, 2: 100, 3: 124, 4: 166}
SPEED_NAMES = {1: "Silent", 2: "Standard", 3: "Sport", 4: "Ludicrous"}
# stages the printer is stopped at because something is wrong (stg_cur), with what to tell the user
FAULT_STAGES = {6: "Filament ran out", 17: "The front cover fell", 20: "Nozzle temperature fault", 21: "Bed temperature fault"}


def hms_entries(items):
    """The printer's HMS list ([{attr, code}, ...] of integers) as [{code: '0300-0100-0001-0007', level: 2}, ...]. Bambu's on-screen
    form is the four 16-bit groups of attr and code in hex; the level is the top half of code (1 fatal, 2 serious, 3 common, 4 info)."""
    out = []
    if not isinstance(items, (list, tuple)):
        return out
    for it in items[:8]:
        try:
            attr, code = int(it["attr"]), int(it["code"])
        except (KeyError, TypeError, ValueError):
            continue
        out.append({"code": "%04X-%04X-%04X-%04X" % ((attr >> 16) & 0xFFFF, attr & 0xFFFF, (code >> 16) & 0xFFFF, code & 0xFFFF),
                    "level": (code >> 16) & 0xFFFF})
    return out


def error_code_text(code):
    """print_error as the printer shows it: two groups of four hex digits (0 means no error)."""
    return "%04X-%04X" % ((code >> 16) & 0xFFFF, code & 0xFFFF) if code > 0 else ""


def error_text_dirs():
    """The folders OrcaSlicer keeps Bambu's explanations of the printers' codes in, newest first: the one in its data folder (it downloads a file there for
    each printer model it has been connected to), then the one it came with. A plugin may read both without asking (docs/HLSD/plugin-permissions.md in its
    source: the data folder and the resources folder are allowed roots). The resources folder is found by walking up from its own Python's library."""
    out, folder = [], _data_dir()
    if folder:
        out.append(os.path.join(folder, "hms"))
    folder = os.path.dirname(os.path.abspath(os.__file__))
    for _ in range(6):
        folder = os.path.dirname(folder)
        out += [os.path.join(folder, "hms"), os.path.join(folder, "resources", "hms")]
    found = {}
    for path in out:
        if os.path.isdir(path):
            info = os.stat(path)
            found.setdefault((info.st_dev, info.st_ino) if info.st_ino else path, path)       # (a Mac finds "resources" where "Resources" is: one folder)
    return list(found.values())


def read_error_texts(path):
    """One of those files as {code: explanation}: {"data": {"device_hms": {"en": [{"ecode", "intro"}, ...]}, "device_error": {...}}}. The codes are
    in hex without dashes, 8 digits for print_error and 16 for an HMS message. Some have no explanation; those are left out."""
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)["data"]
    out = {}
    for part in ("device_hms", "device_error"):
        rows = (data.get(part) or {}).get("en")
        for row in rows if isinstance(rows, list) else ():
            text = " ".join(str(row.get("intro") or "").split())
            if text:
                out.setdefault(str(row.get("ecode") or "").upper(), text[:500])
    return out


ERROR_TEXT_RETRY = 600.0             # a code not found is looked for again after this long: OrcaSlicer may download the file only once it is connected
_ERROR_TEXTS = {}                    # (model, code) -> (explanation, when it was looked up)


def error_explanation(serial, code):
    """What a code such as '0300-400C' means, in Bambu's own words, or "" when no file says. The file of the printer's own model comes first (named by the
    first three characters of the serial number); the other models' files stand in for it, as a code means the same on all of them."""
    model, key = str(serial or "")[:3].upper(), str(code or "").replace("-", "").upper()
    if not key:
        return ""
    known = _ERROR_TEXTS.get((model, key))
    if known and (known[0] or time.time() - known[1] < ERROR_TEXT_RETRY):
        return known[0]
    text = ""
    try:
        names = [f"hms_en_{m}.json" for m in (model, "039", "20P", "093", "094", "22E", "239", "26A", "31B")]
        dirs = error_text_dirs()
        for path in dict.fromkeys(os.path.join(d, n) for n in names for d in dirs):
            if not os.path.isfile(path):
                continue
            try:
                text = read_error_texts(path).get(key, "")
            except Exception:            # (half written, or not laid out as expected: the next one)
                continue
            if text:
                break
    except Exception:                    # an explanation is an extra: the status must go out without it
        text = ""
    _ERROR_TEXTS[(model, key)] = (text, time.time())
    return text


def error_explanations(serial, codes):
    """{code: explanation} for the codes that have one."""
    return {c: t for c, t in ((c, error_explanation(serial, c)) for c in codes if c) if t}


class MqttError(Exception):
    pass


class MqttAuthError(MqttError):
    pass


class MqttPermissionError(MqttError):
    """A refusal while connecting. `os_level` is True when the operating system said no (the exception carries an
    errno, for example macOS's Local Network privacy), False when it came without one, which is how OrcaSlicer's plugin
    permission gate refuses a call (it raises a bare PermissionError)."""

    def __init__(self, stage, exc):
        self.stage = stage
        self.errno = getattr(exc, "errno", None)
        self.strerror = getattr(exc, "strerror", None)
        self.os_level = self.errno is not None
        self.detail = f"{type(exc).__name__}: {exc}"
        super().__init__(self.detail)


def permission_message(exc):
    if exc.os_level:
        return (f"The operating system refused the connection while {exc.stage} (error {exc.errno}: {exc.strerror}). On a Mac, allow"
                " OrcaSlicer under System Settings \u2192 Privacy & Security \u2192 Local Network, then try again.")
    return (f"OrcaSlicer's plugin permission system refused the connection while {exc.stage}. When its permission prompt appears,"
            " answer Yes (a Yes is remembered); then try again.")


def _mqtt_str(text):
    raw = text.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


def _mqtt_len(n):
    out = bytearray()
    while True:
        digit, n = n % 128, n // 128
        out.append(digit | (0x80 if n else 0))
        if not n:
            return bytes(out)


def open_socket(host, port, timeout):
    """TCP connect in separate steps (look up, create, connect), so that a refusal can say which step it was."""
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except PermissionError as exc:
        raise MqttPermissionError("looking up the printer's address", exc) from exc
    last = None
    for family, kind, proto, _canon, addr in infos:
        try:
            sock = socket.socket(family, kind, proto)
        except PermissionError as exc:
            raise MqttPermissionError("creating a network socket", exc) from exc
        try:
            sock.settimeout(timeout)
            sock.connect(addr)
            return sock
        except PermissionError as exc:
            sock.close()
            raise MqttPermissionError("connecting to the printer", exc) from exc
        except OSError as exc:
            sock.close()
            last = exc
    raise last or OSError("no address to connect to")


# The connections to a printer that are open from this computer, by program: said in the Live badge's tooltip when the printer does not
# answer. An A1 or P1 answers only about four at once, and OrcaSlicer itself holds some in each window (two in each of Matt's, 26 Dec: a
# second window that sent a print opened one more to the A1, and the A1 window's Live had no place left). Counted with lsof on a Mac or
# Linux and with PowerShell on Windows; nothing is said when they cannot be listed.
LINKS_EVERY_S = 15.0                 # the count is made at most this often (lsof takes a few hundredths of a second, PowerShell about one)


def parse_lsof_links(text, port=BAMBU_PORT):
    """lsof -Fpcn output -> [(pid, program)], one per connection whose far end is the printer's port (lsof also lists a connection
    whose own end has that address and port, which a printer's never has)."""
    links, pid, name = [], 0, ""
    for line in str(text or "").splitlines():
        tag, rest = line[:1], line[1:]
        if tag == "p":
            pid, name = int(rest) if rest.isdigit() else 0, ""
        elif tag == "c":
            name = rest
        elif tag == "n" and pid and "->" in rest and rest.split("->", 1)[1].endswith(f":{int(port)}"):
            links.append((pid, name))
    return links


def parse_ps_links(text):
    """The PowerShell lines "<pid> <program>" -> [(pid, program)], one per connection."""
    links = []
    for line in str(text or "").splitlines():
        pid, _, name = line.strip().partition(" ")
        if pid.isdigit():
            links.append((int(pid), name.strip()))
    return links


def printer_links(host, port=BAMBU_PORT):
    """[(pid, program)] for each connection open from this computer to the printer; None when they cannot be listed."""
    host = str(host or "").strip()
    if not re.fullmatch(r"[0-9A-Za-z.:\-]+", host):          # (only an address or a name: it goes on a command line)
        return None
    try:
        if os.name == "nt":
            ip = socket.gethostbyname(host)
            ps = (f"Get-NetTCPConnection -RemoteAddress {ip} -RemotePort {int(port)} -State Established -ErrorAction SilentlyContinue | "
                  "ForEach-Object { \"$($_.OwningProcess) $((Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName)\" }")
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                                 timeout=10, creationflags=0x08000000)       # (CREATE_NO_WINDOW: no console flashes up)
            return parse_ps_links(out.stdout)
        where = f"[{host}]" if ":" in host else host
        out = subprocess.run(["lsof", "-nP", "-w", f"-iTCP@{where}:{int(port)}", "-sTCP:ESTABLISHED", "+c", "0", "-Fpcn"],
                             capture_output=True, text=True, timeout=5)
        return parse_lsof_links(out.stdout, port)                 # (lsof says 1 when there is none: the output is empty then)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def links_text(links, printer="", me=None):
    """The connections printer_links found, in words, or "" when there are none."""
    if not links:
        return ""
    me = os.getpid() if me is None else me
    counts = {}
    for pid, name in links:
        counts.setdefault(pid, [name, 0])[1] += 1

    def who(pid, name):
        if pid == me:
            return "this OrcaSlicer window (OrcaSlicer's own, not Live's)"
        low = name.lower()
        return "another OrcaSlicer window" if "orca" in low else "Bambu Studio" if "bambu" in low else (name or f"program {pid}")
    order = sorted(counts.items(), key=lambda kv: (kv[0] != me, -kv[1][1], kv[0]))
    n = len(links)
    return (f"From this computer, {n} connection{'s' if n != 1 else ''} to {printer or 'the printer'} {'are' if n != 1 else 'is'} open: "
            + ", ".join(f"{c} in {who(pid, name)}" for pid, (name, c) in order)
            + ". An A1 or P1 answers only about 4 at once: Live connects by itself once one of them closes (closing another OrcaSlicer"
              " window's project, or Bambu Studio, frees its places; a phone running Bambu Handy is not counted here).")


class MiniMqtt:
    """Just enough MQTT 3.1.1 to listen to a printer: connect with a user name and password, subscribe
    at QoS 0, publish at QoS 0, keep the connection alive. No third-party package needed."""

    def __init__(self, host, port, username, password, client_id, tls=True, keepalive=30):
        self.host, self.port, self.tls, self.keepalive = host, port, tls, keepalive
        self.username, self.password, self.client_id = username, password, client_id
        self.sock = None
        self.buf = bytearray()
        self.last_rx = self.last_tx = time.time()

    def _open_socket(self, timeout):
        return open_socket(self.host, self.port, timeout)

    def connect(self, timeout=10.0):
        sock = self._open_socket(timeout)
        try:
            self._sign_in(sock, timeout)
        except BaseException:
            # a printer that took the connection but never answered (an A1 with no place left, Matt 26 Dec): close it here and now, so
            # that it does not hold one of the printer's few places, or show as this window's in printer_links, until Python frees it
            for s in (self.sock, sock):           # (the TLS one, which took the connection over from the plain one, and the plain one)
                try:
                    if s is not None:
                        s.close()
                except Exception:
                    pass
            self.sock = None
            raise

    def _sign_in(self, sock, timeout):
        if self.tls:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE        # the printer's certificate is self-signed
            sock = ctx.wrap_socket(sock, server_hostname=self.host)
        sock.settimeout(1.0)
        self.sock, self.buf = sock, bytearray()
        self.last_rx = self.last_tx = time.time()
        body = (_mqtt_str("MQTT") + bytes([4, 0xC2]) + struct.pack(">H", self.keepalive) +
                _mqtt_str(self.client_id) + _mqtt_str(self.username) + _mqtt_str(self.password))
        self._send(0x10, body)
        deadline = time.time() + timeout
        while time.time() < deadline:
            pkt = self.take()
            if pkt:
                if pkt[0] >> 4 != 2 or len(pkt[1]) < 2:
                    raise MqttError("unexpected reply from the printer")
                code = pkt[1][1]
                if code in (4, 5):
                    raise MqttAuthError("The printer refused the access code")
                if code:
                    raise MqttError(f"the printer refused the connection (code {code})")
                return
            self.read_some()
        raise MqttError("the printer did not answer")

    def close(self):
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass
        self.sock = None

    def _send(self, first, body):
        self.sock.sendall(bytes([first]) + _mqtt_len(len(body)) + body)
        self.last_tx = time.time()

    def subscribe(self, topic):
        self._send(0x82, struct.pack(">H", 1) + _mqtt_str(topic) + b"\x00")

    def publish(self, topic, payload):
        self._send(0x30, _mqtt_str(topic) + payload)

    def tick(self):
        """Keep-alive ping, sent when nothing has gone out for half the keep-alive interval."""
        if time.time() - self.last_tx > self.keepalive / 2:
            self._send(0xC0, b"")

    def read_some(self):
        """One receive with a one second timeout; False when nothing arrived."""
        try:
            data = self.sock.recv(65536)
        except (socket.timeout, ssl.SSLWantReadError):
            return False
        if not data:
            raise MqttError("the printer closed the connection")
        self.buf += data
        self.last_rx = time.time()
        return True

    def take(self):
        """Pop one complete packet from the buffer: (first byte, body), or None."""
        buf = self.buf
        if len(buf) < 2:
            return None
        n, mult, i = 0, 1, 1
        while True:
            if i >= len(buf):
                return None
            digit = buf[i]
            i += 1
            n += (digit & 0x7F) * mult
            if not digit & 0x80:
                break
            mult *= 128
            if mult > 128 ** 3:
                raise MqttError("bad packet length")
        if len(buf) < i + n:
            return None
        first, body = buf[0], bytes(buf[i:i + n])
        del buf[:i + n]
        return first, body

    @staticmethod
    def publish_parts(first, body):
        """(topic, payload) of a PUBLISH packet."""
        qos = (first >> 1) & 3
        (tlen,) = struct.unpack(">H", body[:2])
        topic = body[2:2 + tlen].decode("utf-8", "replace")
        start = 2 + tlen + (2 if qos else 0)
        return topic, body[start:]


AIRDUCT_MODES = {0: "cooling", 1: "heating", 2: "laser"}
X2D_SERIALS = ("20P",)


def fan_labels(serial, mode):
    """What the printer's own screen calls its fans, by the report's names (part: cooling_fan_speed, aux: big_fan1_speed, chamber: big_fan2_speed,
    right: the second aux fan). The X2D's fans do other work in its heating mode: the left one heats the chamber's air (the printer runs it by
    itself) and the right one draws it through the filter; in cooling mode both are aux fans. Its chamber fan is the exhaust."""
    if str(serial or "")[:3] in X2D_SERIALS:
        heating = mode == "heating"
        return {"part": "Part fan", "aux": "Left (heating)" if heating else "Left aux fan", "chamber": "Exhaust fan",
                "right": "Right (filter)" if heating else "Right aux fan", "mode": mode or ""}
    return {"part": "Part fan", "aux": "Aux fan", "chamber": "Chamber fan", "right": "2nd aux fan", "mode": mode or ""}


def print_started(value):
    """The printer's gcode_start_time (s since 1970, as text) -> a time, or 0 when it is missing or makes no sense (an unset clock says 0 or 1970)."""
    try:
        t = float(value)
    except (TypeError, ValueError):
        return 0
    return int(t) if 1.5e9 < t < time.time() + 86400 else 0


class LiveFeed(threading.Thread):
    """Reads a Bambu Lab printer's status over its LAN-mode MQTT and posts a normalised version to the
    page: {state, layer, total, percent, remaining_min, job}. Reconnects by itself."""

    RETRY_START = 2.0                # seconds before the first reconnect; doubles up to 30
    PERMISSION_RETRY = 4.0           # seconds between attempts while OrcaSlicer's permission prompt may be open
    PERMISSION_TRIES = 12

    def __init__(self, cfg, post, tls=True, port=BAMBU_PORT, rest_check=REST_CHECK_S):
        super().__init__(daemon=True, name="playback-live")
        self.cfg, self.post, self.tls, self.port = dict(cfg), post, tls, port
        self.stop_event = threading.Event()
        self.rest_check = float(rest_check)         # how often a resting feed looks again (see REST_STATES)
        self.wake_event = threading.Event()         # a print was sent to the printer: look now
        self.hold_until = 0.0                       # (and stay connected until then)
        self.resting = False                        # no connection: the printer is not printing
        self.rest_since = 0.0
        self.looks = 0                              # looks made while resting (for the diagnostics and the tests)
        self.report = {}
        self._last, self._last_post = None, 0.0
        self.debug = False                          # the page is recording: each post carries what the messages since the last one held
        self._raw = []
        self._crowd = (0.0, "")                     # (when, what) the last count of the printer's connections from this computer said
        self.chamber = None                         # (current, target) of the chamber, as the newer printers report it (see absorb)
        self.duct = {"mode": None, "right": None}   # the air duct's mode (0 cooling, 1 heating, 2 laser) and the right fan's speed (%), likewise
        self.nozzles = {}                           # a two-nozzle printer's nozzles (H2, X2D): id (0 right, 1 left) -> (current, target)
        self.active_nozzle = None                   # the one printing (0 right, 1 left; None while it switches or when not reported)

    def stop(self):
        self.stop_event.set()
        self.wake_event.set()

    def wake(self, hold=REST_WAKE_HOLD_S):
        """A print is on its way to the printer: a resting feed connects now, and no feed lets go of the printer for `hold` seconds."""
        self.hold_until = max(self.hold_until, time.time() + hold)
        self.wake_event.set()

    def _rest(self):
        """Wait, with no connection, until it is time to look again (or the feed is woken or stopped). -> True when woken."""
        end = time.time() + self.rest_check
        while not self.stop_event.is_set() and time.time() < end:
            if self.wake_event.wait(min(1.0, max(0.0, end - time.time()))):
                break
        woken = self.wake_event.is_set() and not self.stop_event.is_set()
        self.wake_event.clear()
        return woken

    def _post(self, message):
        if not self.stop_event.is_set():          # a stopped feed says nothing more, even if it was mid-connect
            self.post(message)

    def note_raw(self, body, when):
        """One message from the printer, as the page's debug recording wants it: when it arrived (epoch seconds) and the values it
        carried, the plain ones as they were, the big ones only by name."""
        keys, skipped = {}, []
        for key, value in body.items():
            if key in RAW_SKIP or isinstance(value, dict):
                skipped.append(str(key))
            elif isinstance(value, (list, tuple)):
                if len(value) <= 8 and all(isinstance(x, (int, float, str)) for x in value):
                    keys[key] = list(value)
                else:
                    skipped.append(str(key))
            elif isinstance(value, str):
                keys[key] = value[:60]
            else:
                keys[key] = value
        entry = {"t": round(when, 3), "k": keys}
        if skipped:
            entry["x"] = skipped
        self._raw.append(entry)
        del self._raw[:-RAW_KEEP]

    def absorb(self, body):
        """One message's values into the report. The newer printers (H2, X2D, P2S) also put some readings in a "device" block, each sent
        only when it changes and packed in one number (the low 16 bits the reading, the high 16 its target): the chamber's is kept here, because
        a message whose "device" block lacks it would otherwise replace the one that had it."""
        dev = body.get("device")
        ctc = dev.get("ctc") if isinstance(dev, dict) else None
        info = ctc.get("info") if isinstance(ctc, dict) else None
        temp = info.get("temp") if isinstance(info, dict) else None
        if isinstance(temp, int) and not isinstance(temp, bool) and temp >= 0:
            self.chamber = (temp & 0xFFFF, (temp >> 16) & 0xFFFF)
        ext = dev.get("extruder") if isinstance(dev, dict) else None
        if isinstance(ext, dict):
            for e in ext.get("info") or []:
                if not isinstance(e, dict) or e.get("id") not in (0, 1):
                    continue
                t = e.get("temp")
                if isinstance(t, int) and not isinstance(t, bool) and t >= 0:
                    self.nozzles[e["id"]] = (t & 0xFFFF, (t >> 16) & 0xFFFF)
            state = ext.get("state")
            if isinstance(state, int) and not isinstance(state, bool):
                idx = (state >> 4) & 0xF                           # (15 while it switches: the last one stands)
                if idx in (0, 1):
                    self.active_nozzle = idx
        duct = dev.get("airduct") if isinstance(dev, dict) else None
        if isinstance(duct, dict):
            mode = duct.get("modeCur")
            if isinstance(mode, int) and not isinstance(mode, bool):
                self.duct["mode"] = mode
            for part in duct.get("parts") or []:                  # the second aux fan (the X2D's right one): id 160, its speed in percent
                state = part.get("state") if isinstance(part, dict) and part.get("id") == 160 else None
                if isinstance(state, int) and not isinstance(state, bool) and 0 <= state <= 100:
                    self.duct["right"] = state
        self.report.update(body)

    def status(self):
        r = self.report

        def num(key, default):
            try:
                return int(float(r.get(key)))
            except (TypeError, ValueError):
                return default
        def real(key):                                        # a temperature, to a tenth of a degree; None when not reported
            try:
                return round(float(r.get(key)), 1)
            except (TypeError, ValueError):
                return None

        # The printer reports its fans twice: in 16 steps (0 to 15, rounded down: a fan at 10% reads 1, which is 7%), and exactly, all three
        # packed in one number ("fan_gear", a byte each, 0 to 255, as the G-code's M106 S has them). The exact one is used when there is one.
        # After a failed print an X2D was seen to leave the steps at 14 of 15 with the fan off; its exact number said 0, which was right.
        gear = r.get("fan_gear")
        exact = isinstance(gear, int) and not isinstance(gear, bool) and gear >= 0
        fan_byte = {"cooling_fan_speed": 0, "big_fan1_speed": 8, "big_fan2_speed": 16}

        def raw(key):                                         # a fan's number as the printer sent it (for tooltips)
            v = (gear >> fan_byte[key]) & 0xFF if exact else r.get(key)
            return None if v is None else str(v)[:8]

        def fan(key):                                         # a fan's speed as a percentage
            try:
                return max(0, min(100, round(float(raw(key)) / (255 if exact else 15) * 100)))
            except (TypeError, ValueError):
                return None
        state = LIVE_STATES.get(str(r.get("gcode_state", "")).upper()) if r.get("gcode_state") else None
        stage = num("stg_cur", -1)
        error_text, hms = error_code_text(num("print_error", 0)), hms_entries(r.get("hms"))
        absent = NO_FANS.get(str(self.cfg.get("serial", ""))[:3], ())          # fans this model does not have: no value for them
        return {"cmd": "live_status", "link": "online", "state": state or "unknown",
                "layer": num("layer_num", -1), "total": num("total_layer_num", 0), "percent": num("mc_percent", -1),
                "remaining_min": num("mc_remaining_time", -1), "line": num("mc_print_line_number", -1),
                "job": str(r.get("subtask_name") or r.get("gcode_file") or "")[:120], "file": str(r.get("gcode_file") or "")[:120],
                "task": "".join(str(r.get(k) or "") for k in ("task_id", "subtask_id") if str(r.get(k) or "") not in ("", "0"))[:60],
                "origin": str(r.get("print_type") or "")[:20],       # how the print reached the printer: "cloud" (Bambu Studio, Handy), "local" (LAN)...
                "started": print_started(r.get("gcode_start_time")),        # when the print started, by the printer's clock (s), 0 when not said
                "nozzle": real("nozzle_temper"), "nozzle_target": real("nozzle_target_temper"),
                # a two-nozzle printer's: each one's temperature and target, and which one prints (the top-level nozzle_temper is that one's)
                "nozzles": ({side: ([float(v) for v in self.nozzles[i]] if i in self.nozzles else None) for i, side in ((1, "left"), (0, "right"))}
                            if self.nozzles else None),
                "nozzle_active": {0: "right", 1: "left"}.get(self.active_nozzle) if self.nozzles else None,
                # the chamber: from the "device" block (H2, X2D), else chamber_temper (X1, X1E); the A1 and P1 have no sensor (an A1 sends a number all the same)
                "chamber": (float(self.chamber[0]) if self.chamber else None if str(self.cfg.get("serial", ""))[:3] in JPEG_CAMERA_SERIALS else real("chamber_temper")),
                "chamber_target": (float(self.chamber[1]) if self.chamber else None),
                "bed": real("bed_temper"), "bed_target": real("bed_target_temper"),
                "fan_part": fan("cooling_fan_speed"), "fan_aux": None if "aux" in absent else fan("big_fan1_speed"),
                "fan_chamber": None if "chamber" in absent else fan("big_fan2_speed"),
                "fan_part_raw": raw("cooling_fan_speed"), "fan_aux_raw": None if "aux" in absent else raw("big_fan1_speed"),
                "fan_chamber_raw": None if "chamber" in absent else raw("big_fan2_speed"), "fans_absent": list(absent),
                "fan_scale": 255 if exact else 15,           # what the raw numbers count to
                "stage": stage, "stage_text": "" if stage in (-1, 0, 255) else STAGES.get(stage, f"stage {stage}"),
                "error": num("print_error", 0), "error_text": error_text,
                "hms": hms, "explain": error_explanations(self.cfg.get("serial", ""), [error_text] + [h["code"] for h in hms]), "fault": FAULT_STAGES.get(stage, ""),
                "airduct": AIRDUCT_MODES.get(self.duct["mode"]), "fan_right": self.duct["right"],
                "fan_labels": fan_labels(self.cfg.get("serial", ""), AIRDUCT_MODES.get(self.duct["mode"])),
                "speed_level": num("spd_lvl", 0), "speed_mag": num("spd_mag", 0),
                "speed_pct": (num("spd_mag", 0) if num("spd_mag", 0) > 0 else SPEED_LEVELS.get(num("spd_lvl", 0), 0)),
                "speed_name": SPEED_NAMES.get(num("spd_lvl", 0), "")}

    def emit(self, force=False):
        status = self.status()
        now = time.time()
        if force or status != self._last or now - self._last_post >= LIVE_HEARTBEAT:
            self._last, self._last_post = status, now
            if self.debug:
                raw, self._raw = self._raw, []
                self._post(dict(status, dbg=raw))
            else:
                self._raw = []
                self._post(status)

    def run(self):
        delay = self.RETRY_START
        refused, fails, look = 0, 0, False
        while not self.stop_event.is_set():
            if not look:                                   # (a look while resting is not shown: the page keeps "not printing")
                self._post({"cmd": "live_status", "link": "connecting"})
            try:
                try:
                    ended = self.session(look=look)
                except PermissionError as exc:             # a refusal outside the connect steps (talking to the printer)
                    raise MqttPermissionError("talking to the printer", exc) from exc
                delay, refused, fails = self.RETRY_START, 0, 0
                if ended == "rest":
                    # not printing: the connection is closed (session's finally). The page keeps the last report; looked at again later
                    if not self.resting:
                        self.resting, self.rest_since = True, time.time()
                    self._post(dict(self.status(), link="resting", every=int(self.rest_check)))
                    look = not self._rest()                # (woken by a send: connect for real, and stay)
                    if look:
                        self.looks += 1
                    else:
                        self.resting = False
                    continue
                look = False
            except MqttAuthError as exc:
                self._post({"cmd": "live_error", "fatal": True, "message": str(exc)})
                return
            except MqttPermissionError as exc:
                if exc.os_level:                           # the system said no: retrying does not help
                    self._post({"cmd": "live_error", "fatal": True, "message": permission_message(exc)})
                    return
                # OrcaSlicer's permission gate. Off the main thread it denies the first attempt while its prompt is
                # still open and remembers a Yes, so the next attempt can succeed: keep trying for a while.
                refused += 1
                if refused >= self.PERMISSION_TRIES:
                    self._post({"cmd": "live_error", "fatal": True,
                                "message": permission_message(exc) + f" ({refused} attempts were refused.)"})
                    return
                self._post({"cmd": "live_status", "link": "permission", "detail": exc.stage})
                self.stop_event.wait(self.PERMISSION_RETRY)
                continue
            except Exception as exc:
                if self.stop_event.is_set():
                    return
                msg = {"cmd": "live_status", "link": "offline", "detail": str(exc)[:160]}
                crowd = self.crowd()               # (counted once this feed's own connection is closed: it is not one of them)
                if crowd:
                    msg["crowd"] = crowd
                self._post(msg)
                fails += 1
                look, self.resting = False, False
            self.stop_event.wait(delay)
            delay = min(30.0 if fails < RETRY_SLOW_AFTER else RETRY_SLOW_S, delay * 1.7)

    def crowd(self):
        """Who else holds the printer's connections from this computer, in words (see printer_links): made at most every LINKS_EVERY_S."""
        now = time.time()
        if now - self._crowd[0] >= LINKS_EVERY_S:
            self._crowd = (now, links_text(printer_links(self.cfg.get("host"), self.port), str(self.cfg.get("name") or "")))
        return self._crowd[1]

    def session(self, look=False):
        """One connection to the printer, until it fails, the feed is stopped, or the printer has not printed for REST_AFTER_S
        (-> "rest"). A look (`look`, while resting) says nothing to the page unless the printer prints: it ends -> "rest" as soon as
        the printer's state says it does not (or none came in CHECK_WAIT_S)."""
        cfg = self.cfg
        mqtt = MiniMqtt(cfg["host"], self.port, "bblp", cfg["code"], "playback-" + uuid.uuid4().hex[:10], tls=self.tls)
        mqtt.connect()
        try:
            report_topic = f"device/{cfg['serial']}/report"
            request_topic = f"device/{cfg['serial']}/request"
            ask = json.dumps({"pushing": {"sequence_id": "0", "command": "pushall"}}).encode()
            mqtt.subscribe(report_topic)
            mqtt.publish(request_topic, ask)
            asked = time.time()
            self.report, self.chamber, self.duct = {}, None, {"mode": None, "right": None}
            self.nozzles, self.active_nozzle = {}, None
            began = time.time()
            idle_since = None
            if not look:
                self.emit(force=True)
            while not self.stop_event.is_set():
                mqtt.read_some()
                while True:
                    pkt = mqtt.take()
                    if pkt is None:
                        break
                    if pkt[0] >> 4 != 3:
                        continue                      # PINGRESP, SUBACK ...
                    topic, payload = MiniMqtt.publish_parts(*pkt)
                    if topic != report_topic:
                        continue
                    try:
                        data = json.loads(payload.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    body = data.get("print") if isinstance(data, dict) else None
                    if isinstance(body, dict):
                        if self.debug:
                            self.note_raw(body, time.time())
                        self.absorb(body)
                        if not look:
                            self.emit()
                mqtt.tick()
                now = time.time()
                state = self.status()["state"]
                if look:
                    if state in REST_STATES or (state == "unknown" and now - began > CHECK_WAIT_S):
                        return "rest"
                    if state != "unknown":                 # it prints: an ordinary connection from here on
                        look, self.resting = False, False
                        self.emit(force=True)
                if state in REST_STATES:
                    idle_since = idle_since or now
                else:
                    idle_since = None
                if idle_since and now - idle_since >= REST_AFTER_S and now >= self.hold_until:
                    return "rest"
                if now - asked > LIVE_REQUEST_EVERY:
                    mqtt.publish(request_topic, ask)
                    asked = now
                if now - mqtt.last_rx > mqtt.keepalive * 3:
                    raise MqttError("no data from the printer")
                if not look:
                    self.emit()                       # heartbeat
        finally:
            mqtt.close()


# --------------------------------------------------------------------------- #
# background learning: every print on every saved printer is recorded, with or without the tab
# --------------------------------------------------------------------------- #
# While OrcaSlicer runs, the plugin keeps a feed to each saved printer (the tab's own Live feed, for the printer the tab follows) and writes
# what each print reports to a file of its own: the few values the tab's tracker reads, one line per report. The G-code of the print is
# looked for among the saved slices while the print runs (the same choice the tab makes for Live). The next time the tab is open, it
# replays each finished recording through the same tracker it uses live, in the background, and adds what it shows to that printer's
# learned timing. Switched off with the "Learn from prints the tab does not show" option (or the learning option itself).
REC_DIR = os.path.join(DATA_DIR, ".recordings")
REC_FIELDS = ("t", "state", "layer", "total", "percent", "remaining_min", "stage", "line", "speed_level", "speed_pct", "fg")
REC_KEEP = 40                        # finished recordings kept waiting for the tab, all printers (the oldest go first)
REC_MAX_BYTES = 40_000_000           # one recording stops growing here (about 500 hours of reports)
REC_LOST_S = 6 * 3600                # an open recording with nothing new for this long: its print ended while nobody was watching
REC_RETRY_S = 600.0                  # a printer's feed that gave up is tried again after this
REC_META_EVERY = 60.0                # how often an open recording's facts are written down
REC_MIN_ROWS = 30                    # fewer reports than this (the tab not counted) teach nothing
REC_LOG = os.path.join(REC_DIR, "log.json")
# the last few prints of each printer, kept after they were learned from: the recording and the G-code (compressed), so that a change to the
# timing can be checked against real prints (tools/replay_kept.js) rather than one. Not used by the plugin itself.
REC_KEPT_DIR = os.path.join(DATA_DIR, ".recordings_kept")
REC_KEPT_N = 6
BG_FIRST_S = 8.0                     # after OrcaSlicer starts, before the printers' feeds start
BG_EVERY_S = 60.0                    # how often the recorders are checked against the settings (and a feed that gave up is tried again)
_REC_ACTIVE = ("running", "paused", "prepare")
_REC_ENDS = ("finished", "failed", "idle")

# Two OrcaSlicer windows are two programs on the Mac (a second project opens a second OrcaSlicer), each with its own copy of this plugin.
# Each copy kept a feed to every saved printer for background learning, so every printer had one per window and every print was recorded
# twice. An A1 or P1 answers only a few connections on the LAN (the slicers' own count too), and the next one is left unanswered: the window
# that then followed that printer live waited for it for ever (Matt, 26 Dec: two OrcaSlicers, four connections to the A1, its Live never
# came on). The copies now agree through a small file per printer and copy, in FEED_DIR, renewed while it holds: a printer that a window
# follows live is that copy's (the other copies' recorders let go of it, and it records the print from its Live feed); one that no window
# follows is recorded by one copy only. An open recording names the copy writing it (`holder`): one that lets go of it says so, and the
# copy that takes the printer over carries on in the same file, so a print handed over is still one recording.
FEED_DIR = os.path.join(DATA_DIR, ".feeds")
FEED_CHECK_S = 3.0                   # how often the other copies' files are looked at (a window that begins to follow a printer has it this soon)
FEED_RENEW_S = 15.0                  # how often a copy says again that it still holds a printer
FEED_STALE_S = 45.0                  # a claim not renewed for this long is of a copy that has gone (OrcaSlicer quit, or the plugin was reloaded)
INSTANCE = f"{os.getpid()}-{uuid.uuid4().hex[:6]}"      # this copy of the plugin (a reloaded plugin is a new copy)


def feed_key(cfg):
    """The printer, as every copy names it in FEED_DIR: its serial number (the same printer has another id in another copy's list)."""
    return re.sub(r"[^0-9A-Za-z]", "", str(cfg.get("serial") or ""))[:32] or re.sub(r"[^0-9A-Za-z]", "", str(cfg.get("id") or ""))[:12] or "x"


def feed_claim(key, kind, folder=None, me=None, now=None):
    """Say (again) that this copy holds the printer: kind "live" (a window here follows it) or "rec" (recorded here from a feed of its own)."""
    folder = folder or FEED_DIR
    me = me or INSTANCE
    try:
        os.makedirs(folder, exist_ok=True)
        write_json(os.path.join(folder, f"{key}@{me}.json"), {"printer": key, "kind": kind, "me": me, "at": time.time() if now is None else now})
    except OSError:
        pass


def feed_unclaim(key, folder=None, me=None):
    folder = folder or FEED_DIR
    try:
        os.remove(os.path.join(folder, f"{key}@{me or INSTANCE}.json"))
    except OSError:
        pass


def feed_others(key, folder=None, me=None, now=None):
    """The other copies' claims on the printer that are still renewed: [{kind, me, at}]. Long-dead ones are tidied away."""
    folder = folder or FEED_DIR
    me, now = me or INSTANCE, time.time() if now is None else now
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        if not (name.startswith(key + "@") and name.endswith(".json")) or name == f"{key}@{me}.json":
            continue
        path = os.path.join(folder, name)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                c = json.load(handle)
            at = float(c.get("at") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if now - at > FEED_STALE_S * 20:
            try:
                os.remove(path)
            except OSError:
                pass
        elif now - at <= FEED_STALE_S and c.get("kind") in ("live", "rec"):
            out.append({"kind": c["kind"], "me": str(c.get("me") or ""), "at": at})
    return out


def feed_wake(key, folder=None):
    """A print was sent to the printer from this OrcaSlicer: the other windows' feeds to it connect now (see LiveFeed.wake)."""
    folder = folder or FEED_DIR
    try:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, key + ".wake"), "w", encoding="utf-8") as handle:
            handle.write(str(time.time()))
    except OSError:
        pass


def feed_woken(key, folder=None):
    """When a print was last sent to the printer from any OrcaSlicer window (0 when never)."""
    folder = folder or FEED_DIR
    try:
        return os.path.getmtime(os.path.join(folder, key + ".wake"))
    except OSError:
        return 0.0


def feed_role(following, owning, others, me=None):
    """What this copy does with a printer, given the other copies' claims on it: "live" (a window here follows it live: always this
    copy's), "rec" (record it with a feed of its own) or "yield" (another copy has it: no connection from here). Of two copies that each
    record it with a feed of their own, the one whose name sorts first keeps it."""
    me = me or INSTANCE
    if following:
        return "live"
    if any(o["kind"] == "live" for o in others):
        return "yield"
    if any(o["kind"] == "rec" and (not owning or o["me"] < me) for o in others):
        return "yield"
    return "rec"


def _rec_key(cfg):
    return (str(cfg.get("host") or ""), str(cfg.get("serial") or ""), str(cfg.get("code") or ""))


def rec_row(st, t, fg=False):
    """One report as a recording keeps it: a list in REC_FIELDS order."""
    def num(key, default=-1):
        v = st.get(key)
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default
    return [round(float(t), 2), str(st.get("state") or "unknown")[:12], num("layer"), num("total", 0), num("percent"), num("remaining_min"),
            num("stage"), num("line"), num("speed_level", 0), num("speed_pct", 0), 1 if fg else 0]


def rec_same_print(meta, st, now):
    """Is this report of the print `meta` records? The printer's task when it says one; else the job's name and layer count (a count
    of 0, not known yet, fits any); never after the printer was seen idle or finished in between, or after a long silence."""
    if meta is None or meta.get("end") or now - float(meta.get("last") or meta.get("start") or 0) > REC_LOST_S:
        return False
    task, old = str(st.get("task") or ""), str(meta.get("task") or "")
    if task and old:
        return task == old
    if str(st.get("job") or "") != str(meta.get("job") or ""):
        return False
    a, b = int(st.get("total") or 0), int(meta.get("total") or 0)
    return a <= 0 or b <= 0 or a == b


REC_IGNORED = "you chose not to learn from it"     # (an object failed, say: its timing would teach the wrong thing)
REC_SENT_BEFORE_S = 1800.0          # a slice sent to the printer this long before a recorded print started may be that print


def match_recording(serial, job, total, pct=-1, remain=-1, speed=0.0, start=0.0, file=""):
    """The saved slice a recorded print printed: one read from the printer's own file of that job (see printer_copy); else the one sent to that
    printer last before the print started (within REC_SENT_BEFORE_S), when its layer count is the printer's; else chosen as the tab chooses for
    Live. Saved slices only: nothing is fetched or read outside the plugin's folder in the background (no permission prompts).
    -> (capture id or None, why not)"""
    metas = list_captures()
    own = printer_copy(metas, job, file, total, pct, remain, speed)
    if own is not None:
        return _clean_cid(own["id"]), ""
    if serial and start and total > 0:
        sends = [(t, m) for m in metas for t in [max([float(x.get("t") or 0) for x in m.get("sent") or []
                                                      if _dev(x.get("dev")) == _dev(serial) and float(x.get("t") or 0) <= start + 60.0] or [0.0])]
                 if t > 0 and start - t <= REC_SENT_BEFORE_S]
        if sends:
            last = max(sends, key=lambda row: row[0])[1]
            if total in ({last.get("layers"), last.get("layers_declared")} - {None}):
                return _clean_cid(last["id"]), ""
    ident = identified_send(metas, total, pct, remain, speed, dev=serial, started=start)
    best, why = pick_capture(metas, job, total, pct, remain, {}, prefer=ident, dev=serial)
    if best is None:
        return None, why or "no saved slice fits"
    exact = ident is not None and str(best["id"]) == str(ident["id"])
    if total > 0 and not exact and capture_misfit(best, pct, remain, speed):
        return None, f"the saved slice with {total} layers does not fit the printer's percent and minutes left"
    return _clean_cid(best["id"]), ""


def rec_log(entry):
    try:
        with open(REC_LOG, "r", encoding="utf-8") as handle:
            log = json.load(handle)
        if not isinstance(log, list):
            log = []
    except (OSError, ValueError):
        log = []
    log = (log + [entry])[-30:]
    try:
        os.makedirs(REC_DIR, exist_ok=True)
        write_json(REC_LOG, log)
    except OSError:
        pass
    return log


def rec_log_read():
    try:
        with open(REC_LOG, "r", encoding="utf-8") as handle:
            log = json.load(handle)
        return log if isinstance(log, list) else []
    except (OSError, ValueError):
        return []


def list_recordings(folder=None):
    """Every recording on disk, oldest first: its facts plus its folder and file paths."""
    folder = folder or REC_DIR
    out = []
    try:
        printers = sorted(os.listdir(folder))
    except OSError:
        return out
    for pid in printers:
        sub = os.path.join(folder, pid)
        if not os.path.isdir(sub):
            continue
        for name in os.listdir(sub):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(sub, name), "r", encoding="utf-8") as handle:
                    meta = json.load(handle)
            except (OSError, ValueError):
                continue
            if isinstance(meta, dict) and meta.get("id"):
                meta["meta_path"] = os.path.join(sub, name)
                meta["path"] = os.path.join(sub, name[:-5] + ".rec")
                out.append(meta)
    out.sort(key=lambda m: float(m.get("start") or 0))
    return out


def rec_remove(meta):
    for path in (meta.get("path"), meta.get("meta_path")):
        try:
            if path:
                os.remove(path)
        except OSError:
            pass


def rec_keep(meta, folder=None, keep=REC_KEPT_N):
    """Keep a finished print's recording and its G-code (gzipped) in folder/<printer>/, the newest `keep` of each printer. False when its
    G-code is not saved (nothing is kept then: the reports alone cannot be replayed)."""
    folder = folder or REC_KEPT_DIR
    cid = _clean_cid(meta.get("cid") or "")
    cap = next((m for m in list_captures() if _clean_cid(m.get("id")) == cid), None) if cid else None
    src, rec = (cap or {}).get("path") or "", meta.get("path") or ""
    if not cid or not os.path.isfile(src) or not os.path.isfile(rec):
        return False
    pid = re.sub(r"[^0-9A-Za-z_-]", "", str(meta.get("printer") or "p1"))[:12] or "p1"
    sub = os.path.join(folder, pid)
    os.makedirs(sub, exist_ok=True)
    base = os.path.join(sub, re.sub(r"[^0-9A-Za-z_-]", "", str(meta.get("id") or "")) or str(int(time.time() * 1000)))
    shutil.copyfile(rec, base + ".rec")
    with open(src, "rb") as fin, gzip.open(base + ".gcode.gz.part", "wb", compresslevel=5) as fout:
        shutil.copyfileobj(fin, fout, 1 << 20)
    os.replace(base + ".gcode.gz.part", base + ".gcode.gz")
    facts = {k: meta.get(k) for k in ("id", "printer", "name", "job", "file", "total", "start", "end", "cid")}     # (no address, serial or access code)
    facts.update(layers=cap.get("layers"), slice=os.path.basename(str(cap.get("name") or "")), kept=time.time())
    with open(base + ".json", "w", encoding="utf-8") as handle:
        json.dump(facts, handle)
    kept = []
    for name in os.listdir(sub):
        if name.endswith(".json"):
            try:
                with open(os.path.join(sub, name), "r", encoding="utf-8") as handle:
                    kept.append((float(json.load(handle).get("start") or 0), os.path.join(sub, name[:-5])))
            except (OSError, ValueError, AttributeError):
                kept.append((0.0, os.path.join(sub, name[:-5])))
    for _, old in sorted(kept)[:max(0, len(kept) - keep)]:
        for ext in (".json", ".rec", ".gcode.gz"):
            try:
                os.remove(old + ext)
            except OSError:
                pass
    return True


def rec_kept(folder=None):
    """How many prints are kept for each printer: {printer: n}."""
    folder = folder or REC_KEPT_DIR
    out = {}
    try:
        for pid in sorted(os.listdir(folder)):
            sub = os.path.join(folder, pid)
            if os.path.isdir(sub):
                out[pid] = sum(1 for n in os.listdir(sub) if n.endswith(".json"))
    except OSError:
        pass
    return out


def prune_recordings(folder=None, keep=REC_KEEP):
    folder = folder or REC_DIR
    done = [m for m in list_recordings(folder) if m.get("end")]
    for meta in done[:max(0, len(done) - keep)]:
        rec_remove(meta)
        rec_log({"t": time.time(), "printer": meta.get("printer"), "job": meta.get("job"), "what": "dropped", "why": "too many recordings waiting"})


class Recorder:
    """One printer's recordings. Reports come from its own feed (a LiveFeed), or from the tab's when the tab follows this printer live
    (then its own feed is stopped: one connection to the printer). Each print is a file of rows (rec_row) and a file of facts."""

    def __init__(self, cfg, folder=None, matcher=match_recording, clock=time.time, feeds=None, me=None):
        folder, feeds = folder or REC_DIR, feeds or FEED_DIR
        self.cfg, self.pid = dict(cfg), re.sub(r"[^0-9A-Za-z_-]", "", str(cfg.get("id") or "p1"))[:12] or "p1"
        self.key = _rec_key(cfg)
        self.folder, self.matcher, self.clock = os.path.join(folder, self.pid), matcher, clock
        self.lock = threading.Lock()
        self.feed, self.died, self.error, self.link = None, 0.0, "", ""
        self.rec, self.handle, self.idle_seen, self.reports, self.meta_at = None, None, True, 0, 0.0
        self.rec_at, self.before = 0.0, None
        # the other OrcaSlicer windows (see FEED_DIR): what this copy does with the printer, and whether it waits for another to let go
        self.feeds, self.me, self.fkey = feeds, me or INSTANCE, feed_key(cfg)
        self.role, self.claimed_at, self.passive, self.others = "", 0.0, False, []
        self._resume()

    # ---- the other OrcaSlicer windows ----
    def take_role(self, role, others):
        """Do what feed_role says: hold the printer for a window here that follows it live, record it with a feed of its own, or let
        another copy have it (no connection from here, and the print being recorded is left to that copy, in the same file)."""
        self.others = list(others)
        if role != self.role or time.time() - self.claimed_at > FEED_RENEW_S:
            if role == "yield":
                feed_unclaim(self.fkey, self.feeds, self.me)
            else:
                feed_claim(self.fkey, role, self.feeds, self.me)
            self.claimed_at = time.time()
        self.role = role
        if role == "live":
            self.own(False)
            # another copy still records it from a feed of its own: it lets go at its next look (FEED_CHECK_S), then this one carries on
            self.passive = any(o["kind"] == "rec" for o in self.others)
            if self.passive:
                self.release()
        elif role == "rec":
            self.passive = False
            self.own(True)
        else:
            self.own(False)
            self.release()
            self.passive = True

    def release(self):
        """Let go of the print being recorded without ending it: another copy goes on with it."""
        with self.lock:
            if self.rec is not None:
                self.rec["holder"] = ""
                try:
                    write_json(self._paths(self.rec["id"])[0], self.rec)
                except OSError:
                    pass
                self._close_handle()
                self.rec, self.rec_at, self.before = None, 0.0, None

    def _held_elsewhere(self, meta):
        holder = str(meta.get("holder") or "")
        return bool(holder) and holder != self.me and any(o["me"] == holder for o in feed_others(self.fkey, self.feeds, self.me))

    def _adopt(self, st, now):
        """A print another copy was recording and let go of (or a copy that has gone): go on in its file. -> True when taken."""
        try:
            open_ = [m for m in list_recordings(os.path.dirname(self.folder)) if m.get("printer") == self.pid and not m.get("end")]
        except Exception:
            return False
        for meta in reversed(open_):
            if rec_same_print(meta, st, now) and not self._held_elsewhere(meta):
                for k in ("meta_path", "path"):
                    meta.pop(k, None)
                self.rec, self.rec_at = meta, float(meta.get("start") or now)
                self._write_meta()
                return True
        return False

    # ---- the printer's own feed ----
    def own(self, on):
        if not on:
            feed, self.feed = self.feed, None
            if feed is not None:
                feed.stop()
            return
        if self.feed is not None and self.feed.is_alive():
            return
        if self.feed is not None:                                  # it gave up (a refused sign-in, a refused permission): later
            self.died = self.died or self.clock()
            if self.clock() - self.died < REC_RETRY_S:
                return
        self.died = 0.0
        self.feed = LiveFeed(self.cfg, self._feed_post)
        self.feed.rest_check = REST_CHECK_BG_S                     # (a recorder's feed looks less often than the tab's while resting)
        self.feed.name = "playback-rec-" + self.pid
        self.feed.start()

    def _feed_post(self, msg):
        if not isinstance(msg, dict):
            return
        if msg.get("cmd") == "live_error":
            self.error = str(msg.get("message") or "")[:160]
            self.died = self.clock()
        elif msg.get("cmd") == "live_status":
            self.link = str(msg.get("link") or "")
            if self.link == "online":
                self.error = ""
            self.note(msg)

    def close(self):
        self.own(False)
        if self.role:
            feed_unclaim(self.fkey, self.feeds, self.me)
            self.role = ""
        with self.lock:
            if self.rec is not None:
                self.rec["holder"] = ""                    # (OrcaSlicer closing mid-print: another window, or this one opened again, goes on with it)
            self._write_meta()
            self._close_handle()

    # ---- recording ----
    def _paths(self, rid):
        return os.path.join(self.folder, rid + ".json"), os.path.join(self.folder, rid + ".rec")

    def _resume(self):
        """An open recording from before OrcaSlicer was closed: the print may still be running (it goes on in the same file)."""
        try:
            open_ = [m for m in list_recordings(os.path.dirname(self.folder)) if m.get("printer") == self.pid and not m.get("end")]
        except Exception:
            open_ = []
        open_ = [m for m in open_ if not self._held_elsewhere(m)]      # (another OrcaSlicer window is recording it now)
        now = self.clock()
        for meta in open_[:-1]:
            self._end_meta(meta, "unseen")
        if open_:
            meta = open_[-1]
            if now - float(meta.get("last") or meta.get("start") or 0) > REC_LOST_S:
                self._end_meta(meta, "unseen")
            else:
                for k in ("meta_path", "path"):
                    meta.pop(k, None)
                self.rec, self.rec_at, self.idle_seen = meta, float(meta.get("start") or now), False

    def _end_meta(self, meta, state):
        meta = dict(meta)
        meta_path = meta.pop("meta_path", None)
        meta.pop("path", None)
        meta.update(end=float(meta.get("last") or meta.get("start") or self.clock()), state=state)
        try:
            write_json(meta_path or self._paths(meta["id"])[0], meta)
        except OSError:
            pass

    def _write_meta(self):
        if self.rec is not None:
            self.rec["holder"] = self.me
            try:
                os.makedirs(self.folder, exist_ok=True)
                write_json(self._paths(self.rec["id"])[0], self.rec)
            except OSError:
                pass
            self.meta_at = self.clock()

    def _close_handle(self):
        handle, self.handle = self.handle, None
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass

    def _open(self, st, now):
        os.makedirs(self.folder, exist_ok=True)
        rid = str(int(now * 1000))
        while os.path.exists(self._paths(rid)[0]):
            rid = str(int(rid) + 1)
        self.rec = {"v": 1, "id": rid, "printer": self.pid, "name": str(self.cfg.get("name") or "")[:40], "serial": str(self.cfg.get("serial") or ""),
                    "start": now, "last": now, "end": None, "state": "", "job": str(st.get("job") or "")[:120], "file": str(st.get("file") or "")[:120],
                    "task": str(st.get("task") or "")[:60], "total": int(st.get("total") or 0), "rows": 0, "fg_rows": 0, "bytes": 0,
                    "cid": None, "why": "", "probe": None}
        self.rec_at = now
        self._write_meta()

    def _end(self, state, now):
        rec = self.rec
        self.rec = None
        self._close_handle()
        rec.update(end=now, state=state)
        if not rec.get("cid") and rec.get("probe"):
            self._match(rec, write=False)
        try:
            write_json(self._paths(rec["id"])[0], rec)
        except OSError:
            pass
        try:
            prune_recordings(os.path.dirname(self.folder))
        except Exception:
            pass

    def _row(self, st, now, fg):
        rec = self.rec
        if rec["bytes"] > REC_MAX_BYTES:
            return
        line = json.dumps(rec_row(st, now, fg), separators=(",", ":")) + "\n"
        try:
            if self.handle is None:
                self.handle = open(self._paths(rec["id"])[1], "a", encoding="utf-8")
            self.handle.write(line)
            self.handle.flush()
        except OSError as exc:
            self.error = f"could not write the recording: {str(exc)[:100]}"
            return
        rec["rows"] += 1
        rec["bytes"] += len(line)
        rec["last"] = now
        if fg:
            rec["fg_rows"] += 1

    def _match(self, rec, write=True):
        p = rec.get("probe") or {}
        try:
            cid, why = self.matcher(rec.get("serial", ""), rec.get("job", ""), int(rec.get("total") or 0), p.get("pct", -1), p.get("remain", -1), p.get("speed", 0.0),
                                    float(rec.get("start") or 0))
        except Exception as exc:
            cid, why = None, f"could not look ({type(exc).__name__}: {str(exc)[:80]})"
        rec["cid"], rec["why"] = cid, why
        if write:
            self._write_meta()

    def note(self, st, fg=False):
        """One report (a live_status). -> the time the recorded print started, 0 when none is being recorded."""
        if not isinstance(st, dict) or st.get("cmd") != "live_status" or st.get("link") != "online":
            return self.rec_at if self.rec else 0.0
        if self.passive:                                   # another OrcaSlicer window still records this printer (see take_role)
            return 0.0
        with self.lock:
            now = self.clock()
            self.reports += 1
            state = str(st.get("state") or "")
            if state in _REC_ACTIVE:
                if self.rec is not None and (self.idle_seen or not rec_same_print(self.rec, st, now)):
                    self._end(self.rec.get("state") or "unseen", float(self.rec.get("last") or now))
                if self.rec is None and not self._adopt(st, now):
                    self._open(st, now)
                    if self.before is not None and now - self.before[1] < 120.0:
                        self._row(self.before[0], self.before[1], False)      # the printer idle just before: the start is timed from leaving it
                self.idle_seen = False
                rec = self.rec
                for key in ("job", "file", "task"):
                    if st.get(key) and not rec.get(key):
                        rec[key] = str(st.get(key))[:120]
                if int(st.get("total") or 0) > 0 and int(rec.get("total") or 0) != int(st.get("total")):
                    rec["total"] = int(st.get("total"))
                self._row(st, now, fg)
                pct, remain = st.get("percent", -1), st.get("remaining_min", -1)
                if rec.get("probe") is None and state == "running" and int(st.get("layer") or -1) >= 1 and rec["total"] > 0 \
                        and isinstance(pct, (int, float)) and pct >= 0 and isinstance(remain, (int, float)) and remain >= 0:
                    sp = st.get("speed_pct") or 0
                    rec["probe"] = {"pct": pct, "remain": remain, "speed": sp / 100.0 if sp > 0 else 0.0, "at": now}
                    snap = rec
                    threading.Thread(target=self._match_later, args=(snap,), daemon=True, name="playback-rec-match").start()
                if now - self.meta_at > REC_META_EVERY:
                    self._write_meta()
                return self.rec_at
            if state in _REC_ENDS:
                self.idle_seen = True
                if self.rec is None:
                    self.before = (dict(st), now)
                if self.rec is not None:
                    self._row(st, now, fg)                 # (the end of the print is a place in the file, at a known time)
                    self._end(state, now)
                return 0.0
            if self.rec is not None:                       # unknown / offline states inside a print: kept, the tracker reads them as it would live
                self._row(st, now, fg)
                return self.rec_at
            return 0.0

    def _match_later(self, rec):
        p = rec.get("probe") or {}
        try:
            cid, why = self.matcher(rec.get("serial", ""), rec.get("job", ""), int(rec.get("total") or 0), p.get("pct", -1), p.get("remain", -1), p.get("speed", 0.0),
                                    float(rec.get("start") or 0))
        except Exception as exc:
            cid, why = None, f"could not look ({type(exc).__name__}: {str(exc)[:80]})"
        with self.lock:
            if self.rec is rec:
                rec["cid"], rec["why"] = cid, why
                self._write_meta()
            else:                                          # (it ended meanwhile, perhaps by another recorder after a restart: its file has the facts)
                rec["cid"], rec["why"] = cid, why
                path = self._paths(rec["id"])[0]
                try:
                    with open(path, "r", encoding="utf-8") as handle:
                        meta = json.load(handle)
                    meta["cid"], meta["why"] = cid, why       # (only these: the rest on disk is newer than this copy)
                    write_json(path, meta)
                except (OSError, ValueError):
                    pass

    def ignore(self):
        """The tab was told not to learn from the print being recorded (an object failed, say): its recording is not learned from in the
        background, nor kept to check the timing against. -> True when a print was being recorded."""
        with self.lock:
            if self.rec is None:
                return False
            self.rec["ignore"] = True
            self._write_meta()
            return True

    def describe(self):
        with self.lock:
            own = self.feed is not None and self.feed.is_alive()
            rec = self.rec
            elsewhere = ("another OrcaSlicer window follows it live" if any(o["kind"] == "live" for o in self.others) else "another OrcaSlicer window records it")
            text = (f"{self.cfg.get('name') or self.pid} ({self.pid}): " + ("own feed " + ("resting: not printing, no connection (looked at every "
                                                                                   + f"{int(self.feed.rest_check // 60)} min)" if self.link == "resting" else self.link or "starting") if own else "no feed: " + elsewhere if self.role == "yield"
                                                                           else "via the tab's Live feed, once " + elsewhere.replace("records", "lets go of") if self.passive
                                                                           else "via the tab's Live feed" if self.link == "tab" else "no feed")
                    + (f", gave up: {self.error}" if self.error else "") + f", {self.reports} reports")
            if rec:
                text += f"; recording \"{rec.get('job', '')[:60]}\" since {time.strftime('%H:%M', time.localtime(rec['start']))}, {rec['rows']} rows" \
                        + (f" ({rec['fg_rows']} while the tab learned live)" if rec.get("fg_rows") else "") \
                        + (f", slice {rec['cid']}" if rec.get("cid") else f", no slice yet ({rec['why']})" if rec.get("why") else "") \
                        + (", not to be learned from (chosen in the tab)" if rec.get("ignore") else "")
            return text


# --------------------------------------------------------------------------- #
# camera: the printer's own picture, for the picture-in-picture
# --------------------------------------------------------------------------- #
CAMERA_PORT = 6000
CAMERA_IDLE_S = 300.0                # the camera of a printer that is not printing (Live resting) is stopped once it has run this long
CAMERA_STEADY_S = 60.0               # a camera stream that ran this long was steady: the next reconnect is quick again (else each waits longer)
CAMERA_MAX_FRAME = 4 * 1024 * 1024


class CameraError(Exception):
    pass


def camera_auth_packet(user, code):
    """The sign-in the A1 / P1 series camera expects: four little-endian words, then the user name and the access code,
    each padded to 32 bytes (80 bytes in all)."""
    return (struct.pack("<IIII", 0x40, 0x3000, 0, 0) + user.encode("ascii", "replace")[:32].ljust(32, b"\0")
            + code.encode("ascii", "replace")[:32].ljust(32, b"\0"))


def camera_connect(host, code, tls=True, port=CAMERA_PORT, timeout=10.0):
    sock = open_socket(host, port, timeout)
    try:
        if tls:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE            # the printer's certificate is self-signed
            sock = ctx.wrap_socket(sock, server_hostname=host)
        sock.settimeout(0.5)
        sock.sendall(camera_auth_packet("bblp", code))
        return sock
    except BaseException:
        sock.close()
        raise


class CameraStream:
    """The pictures the printer sends: a 16-byte header (its first three bytes are the size of the picture, little endian)
    followed by that many bytes of JPEG."""

    def __init__(self, sock):
        self.sock, self.buf, self.last_rx = sock, bytearray(), time.time()

    def read_some(self):
        try:
            data = self.sock.recv(65536)
        except (socket.timeout, ssl.SSLWantReadError):
            return False
        if not data:
            raise CameraError("the camera closed the connection")
        self.buf += data
        self.last_rx = time.time()
        return True

    def take(self):
        """One picture as bytes; b"" for a damaged one that was skipped; None when more data is needed."""
        buf = self.buf
        if len(buf) < 16:
            return None
        size = int.from_bytes(buf[0:3], "little")
        if size <= 0 or size > CAMERA_MAX_FRAME:
            raise CameraError(f"unexpected picture size {size}: is this an A1 / P1 series camera?")
        if len(buf) < 16 + size:
            return None
        frame = bytes(buf[16:16 + size])
        del buf[:16 + size]
        return frame if frame[:3] == b"\xff\xd8\xff" and frame[-2:] == b"\xff\xd9" else b""

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def jpeg_size(data):
    """(width, height) of a JPEG, or None."""
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return None


# ---- the camera's pictures and video to the tab without OrcaSlicer's message channel ------------------------------------------------------------------
# A message to the tab is a script OrcaSlicer runs in the web view, with the data written into its text: a picture or a second of 1080p video a
# few times a second is megabytes of script to compile on OrcaSlicer's main thread, and the web view keeps what it was given (memory grew to GBs
# over a long print). So the camera's bytes go over a stream the tab reads itself, from a server on this computer only (127.0.0.1, a path with a
# random key), and messages carry only what to connect to. A record on the stream: kind (1 byte: J a JPEG picture, V an H.264 picture), the
# size of the data (4 bytes), the size of a JSON header (2 bytes), the header, the data.
CAMERA_HUB_PORTS = tuple(range(47861, 47871))       # (a fixed port, so OrcaSlicer's permission for it is asked once)
CAMERA_HUB_QUEUE = 4_000_000                        # bytes waiting for a slow reader before pictures are dropped


class _HubClient:
    def __init__(self, conn):
        self.conn, self.q, self.size, self.need_key, self.alive = conn, [], 0, True, True
        self.cv = threading.Condition()
        self.dropped = 0
        threading.Thread(target=self.run, daemon=True, name="playback-camstream").start()

    def offer(self, kind, key, rec):
        with self.cv:
            if not self.alive:
                return
            if kind == b"V":
                if key:
                    self.need_key = False
                elif self.need_key:
                    self.dropped += 1
                    return
            if self.size + len(rec) > CAMERA_HUB_QUEUE:      # the tab is not keeping up: drop, and for video start again at a key picture
                self.dropped += 1
                if kind == b"V":
                    self.need_key = True
                return
            self.q.append(rec)
            self.size += len(rec)
            self.cv.notify()

    def run(self):
        try:
            while True:
                with self.cv:
                    while self.alive and not self.q:
                        self.cv.wait(0.5)
                        if self.alive and not self.q and self._gone():
                            self.alive = False         # the tab closed its end (the camera box closed, the tab hidden)
                    if not self.alive:
                        return
                    rec = self.q.pop(0)
                    self.size -= len(rec)
                self.conn.sendall(rec)
        except OSError:
            pass
        finally:
            self.close()

    def _gone(self):
        try:
            import select
            if select.select([self.conn], [], [], 0)[0]:
                return self.conn.recv(1024) == b""     # (anything else the tab sends is ignored)
        except (OSError, ValueError):
            return True
        return False

    def close(self):
        with self.cv:
            self.alive = False
            self.q, self.size = [], 0
            self.cv.notify()
        try:
            self.conn.close()
        except OSError:
            pass


class CameraHub:
    """The local stream the tab reads the camera from (see above). Started on first use; one per plugin."""

    def __init__(self, ports=CAMERA_HUB_PORTS):
        self.ports, self.srv, self.port, self.token = ports, None, 0, uuid.uuid4().hex
        self.clients, self.lock, self.error, self.served = [], threading.Lock(), "", 0
        # files the tab reads once (a recording and its G-code): key -> (path, expires, type); the path is bytes for a file held in memory
        self.files, self.files_served = {}, 0

    def share(self, path, ctype="text/plain; charset=utf-8", ttl=900.0):
        """A file of this plugin's the tab may read, for a while, at an address only it is told. -> the address, '' without a server."""
        base = self.url()
        if not base:
            return ""
        key = uuid.uuid4().hex
        now = time.time()
        with self.lock:
            self.files = {k: v for k, v in self.files.items() if v[1] > now}
            self.files[key] = (path, now + ttl, ctype)
        return f"http://127.0.0.1:{self.port}/file/{self.token}/{key}"

    def share_data(self, data, ctype="text/plain; charset=utf-8", ttl=120.0):
        """Bytes already read (the G-code the tab is to show), for the tab to read once: served from memory, so a slice that is replaced on
        disk meanwhile, or a temp folder only the main thread may read, makes no difference. Forgotten once read. -> the address, or ''."""
        return self.share(bytes(data), ctype, ttl)

    def unshare(self, url):
        with self.lock:
            self.files.pop(str(url or "").rsplit("/", 1)[-1], None)

    def url(self):
        """The address the tab reads from, '' when no server could be started (then the pictures go the old way, few of them)."""
        with self.lock:
            if self.srv is None:
                self._start()
            return f"http://127.0.0.1:{self.port}/cam/{self.token}" if self.srv is not None else ""

    def _start(self):
        last = None
        for port in self.ports:
            srv = None
            try:
                srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                srv.bind(("127.0.0.1", port))
                srv.listen(4)
                self.srv, self.port, self.error = srv, port, ""
                threading.Thread(target=self._accept, daemon=True, name="playback-camhub").start()
                return
            except OSError as exc:                         # (PermissionError too: OrcaSlicer's gate refused it)
                last = exc
                if srv is not None:
                    srv.close()
                if isinstance(exc, PermissionError):
                    break
        self.error = f"{type(last).__name__}: {str(last)[:120]}" if last else "no port"

    def _accept(self):
        srv = self.srv                                     # (stop() clears self.srv: this loop ends when its socket closes)
        while srv is not None:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=self._greet, args=(conn,), daemon=True, name="playback-camgreet").start()

    def _greet(self, conn):
        try:
            conn.settimeout(3.0)
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 8192:
                part = conn.recv(4096)
                if not part:
                    raise OSError("closed")
                head += part
            line = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
            cors = "Access-Control-Allow-Origin: *\r\nCache-Control: no-store\r\n"
            if len(line) >= 2 and line[0] == "OPTIONS":
                conn.sendall(("HTTP/1.1 204 No Content\r\n" + cors + "Access-Control-Allow-Methods: GET\r\nAccess-Control-Allow-Headers: *\r\n"
                              "Access-Control-Allow-Private-Network: true\r\nContent-Length: 0\r\n\r\n").encode())
                conn.close()
                return
            where = line[1].split("?")[0] if len(line) >= 2 else ""
            if line[0] == "GET" and where.startswith(f"/file/{self.token}/"):
                self._send_file(conn, where.rsplit("/", 1)[-1], cors)
                return
            if len(line) < 2 or line[0] != "GET" or where != f"/cam/{self.token}":
                conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                conn.close()
                return
            conn.sendall(("HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\n" + cors + "Connection: close\r\n\r\n").encode())
            conn.settimeout(10.0)
            client = _HubClient(conn)
            with self.lock:
                self.clients = [c for c in self.clients if c.alive] + [client]
                self.served += 1
        except OSError:
            try:
                conn.close()
            except OSError:
                pass

    def _send_file(self, conn, key, cors):
        with self.lock:
            entry = self.files.get(key)
        try:
            if entry is None or entry[1] < time.time():
                raise FileNotFoundError(key)
            if isinstance(entry[0], bytes):              # held in memory (share_data): read once, then let go of it
                with self.lock:
                    self.files.pop(key, None)
                conn.settimeout(30.0)
                conn.sendall((f"HTTP/1.1 200 OK\r\nContent-Type: {entry[2]}\r\nContent-Length: {len(entry[0])}\r\n" + cors + "Connection: close\r\n\r\n").encode())
                view = memoryview(entry[0])
                for at in range(0, len(view), 1 << 20):
                    conn.sendall(view[at:at + (1 << 20)])
                with self.lock:
                    self.files_served += 1
                return
            size = os.path.getsize(entry[0])
            with open(entry[0], "rb") as handle:
                conn.settimeout(30.0)
                conn.sendall((f"HTTP/1.1 200 OK\r\nContent-Type: {entry[2]}\r\nContent-Length: {size}\r\n" + cors + "Connection: close\r\n\r\n").encode())
                while True:
                    block = handle.read(1 << 20)
                    if not block:
                        break
                    conn.sendall(block)
            with self.lock:
                self.files_served += 1
        except OSError:
            try:
                conn.sendall(b"HTTP/1.1 404 Not Found\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def readers(self):
        with self.lock:
            self.clients = [c for c in self.clients if c.alive]
            return len(self.clients)

    def publish(self, kind, header, data, key=False):
        """A picture to every tab reading. -> how many were reading."""
        meta = json.dumps(header, separators=(",", ":")).encode()
        rec = kind + struct.pack(">IH", len(data), len(meta)) + meta + data
        with self.lock:
            clients = [c for c in self.clients if c.alive]
        for c in clients:
            c.offer(kind, key, rec)
        return len(clients)

    def drop_readers(self):
        with self.lock:
            clients, self.clients = self.clients, []
        for c in clients:
            c.close()

    def stop(self):
        self.drop_readers()
        with self.lock:
            srv, self.srv = self.srv, None
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass


_CAMERA_HUB = {"hub": None}
# A Reload in OrcaSlicer's Plugins list loads a fresh copy of this file into the same process. The server of the copy before held its port
# for good (it was never closed), so after ten reloads every port was taken and the tab had no local server at all. The plugin's server is
# now closed when the plugin unloads, and, should OrcaSlicer not say so, a new copy closes the one the copy before it left open: it is kept
# where every copy of this plugin (this variant only) can find it.
_HUB_SLOT = "_playback_hub" + re.sub(r"\W", "_", VARIANT)


def camera_hub():
    if _CAMERA_HUB["hub"] is None:
        old = getattr(sys, _HUB_SLOT, None)
        if old is not None:
            try:
                old.stop()                                 # an older copy's server, still holding a port
            except Exception:
                pass
        _CAMERA_HUB["hub"] = CameraHub()
        try:
            setattr(sys, _HUB_SLOT, _CAMERA_HUB["hub"])
        except Exception:
            pass
    return _CAMERA_HUB["hub"]


def stop_camera_hub():
    """The plugin unloads: its server closes and frees its port."""
    hub, _CAMERA_HUB["hub"] = _CAMERA_HUB["hub"], None
    if hub is not None:
        hub.stop()
        if getattr(sys, _HUB_SLOT, None) is hub:
            try:
                delattr(sys, _HUB_SLOT)
            except Exception:
                pass


class CameraFeed(threading.Thread):
    """Reads the camera and posts pictures to the page, at most max_fps a second (the newest one wins), none while the
    page is hidden. Reconnects by itself and says why when the camera will not talk."""

    RETRY_START = 2.0
    PERMISSION_RETRY = 4.0
    PERMISSION_TRIES = 12
    EMPTY_TRIES = 3                  # connections that ended without a single picture before it gives up

    FALLBACK_FPS = 1.0               # pictures a second over messages when the tab cannot read the local stream (see CameraHub)
    FALLBACK_KEY_S = 3.0             # and for video, a key picture at most this often

    def __init__(self, cfg, post, tls=True, port=None, max_fps=4.0, rtsp_port=None, kind=None, video_fps=15.0, hub=None):
        super().__init__(daemon=True, name="playback-camera")
        self.cfg, self.post, self.tls, self.max_fps, self.video_fps = dict(cfg), post, tls, max_fps, video_fps
        self.hub, self.fallback = hub, hub is None        # no stream: the old way, but few pictures (each is a script OrcaSlicer runs)
        self.port = CAMERA_PORT if port is None else port
        self.rtsp_port = CAMERA_RTSP_PORT if rtsp_port is None else rtsp_port
        self.kind = kind or camera_kind(self.cfg.get("serial"))     # A1/P1: pictures; X1, H2, P2, X2: H.264 video (see RtspCamera)
        self.switched, self.ever = False, 0
        self.stop_event = threading.Event()
        self.paused = False

    def stop(self):
        self.stop_event.set()

    def _post(self, message):
        if not self.stop_event.is_set():
            self.post(message)

    def run(self):
        if self.hub is not None:
            url = ""
            try:
                url = self.hub.url()
            except Exception as exc:
                self.hub.error = f"{type(exc).__name__}: {str(exc)[:120]}"
            self.fallback = not url
            self._post({"cmd": "camera_stream", "url": url, "why": "" if url else (self.hub.error or "no server")})
        delay, refused, empty, fails = self.RETRY_START, 0, 0, 0
        while not self.stop_event.is_set():
            self._post({"cmd": "camera_status", "link": "connecting"})
            began = time.time()
            try:
                try:
                    frames = self.session()
                except PermissionError as exc:
                    raise MqttPermissionError("talking to the camera", exc) from exc
                refused = 0
                if frames:
                    delay, empty = self.RETRY_START, 0
                else:
                    empty += 1
                    if empty >= self.EMPTY_TRIES:
                        self._post({"cmd": "camera_error", "fatal": True, "message":
                                    "The camera closed the connection right after signing in, every time. Check the access code and that the printer"
                                    " allows LAN live view, and that nothing else (the Device tab's camera view, for one) is using the camera."})
                        return
            except MqttPermissionError as exc:
                if exc.os_level:
                    self._post({"cmd": "camera_error", "fatal": True, "message": permission_message(exc)})
                    return
                refused += 1
                if refused >= self.PERMISSION_TRIES:
                    self._post({"cmd": "camera_error", "fatal": True, "message": permission_message(exc) + f" ({refused} attempts were refused.)"})
                    return
                self._post({"cmd": "camera_status", "link": "permission", "detail": exc.stage})
                self.stop_event.wait(self.PERMISSION_RETRY)
                continue
            except CameraError as exc:
                self._post({"cmd": "camera_error", "fatal": True, "message": str(exc)})
                return
            except Exception as exc:
                if self.stop_event.is_set():
                    return
                self._post({"cmd": "camera_status", "link": "offline", "detail": str(exc)[:160]})
                # A stream that ran steadily for a while and then broke is reconnected quickly. One that keeps dropping (Matt, 28 Dec: the X2D's
                # network locked up for everything) is tried less and less often, and after RETRY_SLOW_AFTER drops in a row every RETRY_SLOW_S.
                if time.time() - began >= CAMERA_STEADY_S:
                    delay, fails = self.RETRY_START, 0
                fails += 1
            self.stop_event.wait(delay)
            delay = min(30.0 if fails < RETRY_SLOW_AFTER else RETRY_SLOW_S, delay * 1.7)

    def session(self):
        """One connection, of the kind this printer's camera is: when its port refuses before any picture came, the other kind is tried once
        (a printer whose serial number does not say). Returns how many pictures it delivered."""
        try:
            got = self.session_rtsp() if self.kind == "rtsp" else self.session_jpeg()
        except ConnectionRefusedError:
            if self.switched or self.ever:
                raise
            self.switched, self.kind = True, "jpeg" if self.kind == "rtsp" else "rtsp"
            got = self.session_rtsp() if self.kind == "rtsp" else self.session_jpeg()
        self.ever += got
        return got

    def session_rtsp(self):
        """One connection to a camera that sends H.264 video: its pictures go to the page as they are (the page decodes them), a few at a
        time; none while the page is hidden (and then the page waits for the next key picture)."""
        cam = RtspCamera(self.cfg["host"], self.cfg["code"], tls=self.tls, port=self.rtsp_port)
        frames, batch, last_post, last_key = 0, [], 0.0, 0.0
        try:
            sps, pps = cam.start()
            dep = H264Depacketizer(sps, pps)
            self._post({"cmd": "camera_status", "link": "online", "kind": "rtsp"})
            while not self.stop_event.is_set():
                try:
                    cam.read_some()
                except CameraError:
                    if frames:
                        raise OSError("the camera closed the connection")
                    return 0
                while True:
                    item = cam.take()
                    if item is None:
                        break
                    if item[0] != "rtp" or item[1] != 0:
                        continue                              # replies to the keep-alive, RTCP
                    for ts, key, nals in dep.push(item[2]):
                        frames += 1
                        if self.paused:
                            dep.need_key, batch = True, []    # (when the page is back it starts from a key picture)
                            continue
                        if not self.fallback:
                            self.hub.publish(b"V", {"t": ts, "k": bool(key), "c": h264_codec(dep.sps)}, annexb(nals), key=bool(key))
                            continue
                        if not key or time.time() - last_key < self.FALLBACK_KEY_S:
                            continue                          # over messages: a key picture now and then only
                        last_key = time.time()
                        batch.append({"k": True, "t": ts, "d": base64.b64encode(annexb(nals)).decode("ascii"), "only": True})
                now = time.time()
                if batch and now - last_post >= 1.0 / self.video_fps:
                    self._post({"cmd": "camera_video", "codec": h264_codec(dep.sps), "frames": batch})
                    batch, last_post = [], now
                cam.keep_alive()
                if now - cam.last_rx > 15:
                    if frames:
                        raise OSError("the camera went quiet")
                    raise CameraError("The camera is connected but sent no video for 15 seconds. Check that the printer's \"LAN only liveview\" is on"
                                      " and that nothing else (the Device tab's camera view, for one) is using the camera.")
        finally:
            cam.close()
        return frames

    def session_jpeg(self):
        """One connection to a camera that sends pictures (A1, P1). Returns how many pictures it delivered."""
        stream = CameraStream(camera_connect(self.cfg["host"], self.cfg["code"], tls=self.tls, port=self.port))
        frames, pending, last_post = 0, None, 0.0
        self._post({"cmd": "camera_status", "link": "online", "kind": "jpeg"})
        try:
            while not self.stop_event.is_set():
                try:
                    stream.read_some()
                except CameraError:
                    if frames:
                        raise OSError("the camera closed the connection")      # it was working: reconnect
                    return 0                                                  # closed straight after sign-in, without a picture
                while True:
                    frame = stream.take()
                    if frame is None:
                        break
                    if frame:
                        frames += 1
                        pending = frame
                now = time.time()
                if self.paused:
                    pending = None                          # nothing is kept while the tab is hidden
                elif pending is not None and not self.fallback and now - last_post >= 1.0 / self.max_fps:
                    self.hub.publish(b"J", {}, pending)
                    pending, last_post = None, now
                elif pending is not None and self.fallback and now - last_post >= 1.0 / min(self.max_fps, self.FALLBACK_FPS):
                    self._post({"cmd": "camera_frame", "data": base64.b64encode(pending).decode("ascii")})
                    pending, last_post = None, now
                if now - stream.last_rx > 15:
                    if frames:
                        raise OSError("the camera went quiet")
                    raise CameraError("The camera is connected but sent no picture for 15 seconds. Check that the printer allows LAN live view"
                                      " and that nothing else (the Device tab's camera view, for one) is using the camera.")
        finally:
            stream.close()
        return frames


# ---- the camera of X1, H2, P2 and X2 series printers: H.264 video over RTSP in TLS (port 322) -----------------------------------------------------
CAMERA_RTSP_PORT = 322
JPEG_CAMERA_SERIALS = ("030", "039", "01S", "01P")      # A1 mini, A1, P1P, P1S: the picture stream on port 6000; the others send video


def camera_kind(serial):
    """'jpeg' (pictures on port 6000: A1 and P1 series) or 'rtsp' (H.264 video on port 322: the rest), by the serial number's model prefix."""
    return "jpeg" if str(serial or "").upper().startswith(JPEG_CAMERA_SERIALS) else "rtsp"


def h264_codec(sps):
    """The WebCodecs codec string ('avc1.PPCCLL') of an H.264 stream, from its SPS NAL unit (with its one-byte header)."""
    if not sps or len(sps) < 4:
        return "avc1.42E01E"
    return "avc1.%02X%02X%02X" % (sps[1], sps[2], sps[3])


class H264Depacketizer:
    """RTP packets of H.264 (RFC 6184: single NAL units, STAP-A, FU-A) -> access units, each the NAL units of one picture. A lost packet
    spoils the picture it is in and every picture after it until the next key picture (IDR), which is what a decoder can start from."""

    def __init__(self, sps=b"", pps=b""):
        self.sps, self.pps = bytes(sps), bytes(pps)
        self.nals, self.ts, self.fu, self.seq, self.broken, self.need_key = [], None, None, None, False, True
        self.lost = 0

    def push(self, packet):
        """One RTP packet. -> [(timestamp, is_key, [nal, ...])] of the access units it finished."""
        out = []
        if len(packet) < 12 or packet[0] >> 6 != 2:
            return out
        cc, ext, pad, marker = packet[0] & 0x0F, packet[0] & 0x10, packet[0] & 0x20, packet[1] & 0x80
        seq, ts = struct.unpack(">HI", packet[2:8])
        at = 12 + 4 * cc
        if ext:
            if len(packet) < at + 4:
                return out
            at += 4 + 4 * struct.unpack(">H", packet[at + 2:at + 4])[0]
        end = len(packet) - (packet[-1] if pad and packet[-1] else 0)
        payload = packet[at:end]
        if self.seq is not None and seq != (self.seq + 1) & 0xFFFF:
            self.lost += 1
            self.broken, self.fu = True, None              # the picture in progress is spoiled
        self.seq = seq
        if self.ts is not None and ts != self.ts:          # a new picture began without the last one's marker
            out += self._flush()
        self.ts = ts
        if payload:
            kind = payload[0] & 0x1F
            if 1 <= kind <= 23:
                self._nal(payload)
            elif kind == 24:                               # STAP-A: several NAL units, each with its size
                i = 1
                while i + 2 <= len(payload):
                    size = struct.unpack(">H", payload[i:i + 2])[0]
                    if size and i + 2 + size <= len(payload):
                        self._nal(payload[i + 2:i + 2 + size])
                    i += 2 + size
            elif kind == 28 and len(payload) >= 2:         # FU-A: one NAL unit in pieces
                start, stop = payload[1] & 0x80, payload[1] & 0x40
                if start:
                    self.fu = bytearray([(payload[0] & 0xE0) | (payload[1] & 0x1F)]) + payload[2:]
                elif self.fu is not None:
                    self.fu += payload[2:]
                if stop and self.fu is not None:
                    self._nal(bytes(self.fu))
                    self.fu = None
        if marker:
            out += self._flush()
        return out

    def _nal(self, nal):
        kind = nal[0] & 0x1F
        if kind == 7:
            self.sps = bytes(nal)
        elif kind == 8:
            self.pps = bytes(nal)
        self.nals.append(bytes(nal))

    def _flush(self):
        nals, broken = self.nals, self.broken
        self.nals, self.broken, self.fu = [], False, None
        ts, self.ts = self.ts, None
        if not nals:
            return []
        key = any(n[0] & 0x1F == 5 for n in nals)
        if broken:
            self.need_key = True
            return []
        if self.need_key and not key:
            return []                                      # nothing to decode it from
        if key:
            self.need_key = False
            kinds = {n[0] & 0x1F for n in nals}
            lead = ([self.sps] if 7 not in kinds and self.sps else []) + ([self.pps] if 8 not in kinds and self.pps else [])
            nals = lead + nals                             # a key picture carries its parameter sets, so a decoder can start there
        return [(ts, key, nals)]


def annexb(nals):
    return b"".join(b"\x00\x00\x00\x01" + n for n in nals)


class RtspError(CameraError):
    pass


class RtspCamera:
    """Just enough RTSP (over TLS, RTP interleaved on the same connection) to play the printer's live view: DESCRIBE, SETUP, PLAY,
    a keep-alive, and the video's RTP packets. Basic or digest sign-in as bblp with the access code."""

    PATH = "/streaming/live/1"

    def __init__(self, host, code, tls=True, port=CAMERA_RTSP_PORT, timeout=10.0):
        self.host, self.code, self.port, self.cseq = host, code, port, 0
        self.url = f"rtsps://{host}:{port}{self.PATH}" if tls else f"rtsp://{host}:{port}{self.PATH}"
        self.buf, self.session, self.timeout_s, self.auth, self.last_rx, self.last_tx = bytearray(), "", 60, None, time.time(), time.time()
        sock = open_socket(host, port, timeout)
        try:
            if tls:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE            # the printer's certificate is self-signed
                sock = ctx.wrap_socket(sock, server_hostname=host)
            sock.settimeout(timeout)
        except BaseException:
            sock.close()
            raise
        self.sock = sock

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    # -- requests
    def _authorization(self, method, uri):
        if not self.auth:
            return "Basic " + base64.b64encode(f"bblp:{self.code}".encode()).decode()
        realm, nonce = self.auth.get("realm", ""), self.auth.get("nonce", "")
        ha1 = hashlib.md5(f"bblp:{realm}:{self.code}".encode()).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
        return (f'Digest username="bblp", realm="{realm}", nonce="{nonce}", uri="{uri}", '
                f'response="{hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()}"')

    def send(self, method, uri, headers=None):
        self.cseq += 1
        lines = [f"{method} {uri} RTSP/1.0", f"CSeq: {self.cseq}", "User-Agent: RealGcodePlayback",
                 f"Authorization: {self._authorization(method, uri)}"]
        if self.session:
            lines.append(f"Session: {self.session}")
        lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        self.last_tx = time.time()
        return self.cseq

    def _recv(self):
        data = self.sock.recv(65536)
        if not data:
            raise RtspError("the camera closed the connection")
        self.buf += data
        self.last_rx = time.time()

    def take(self):
        """The next thing on the connection, if it is all there: ('rtp', channel, bytes), ('reply', status, headers, body) or None."""
        b = self.buf
        if not b:
            return None
        if b[0] == 0x24:                                   # '$': an interleaved packet
            if len(b) < 4:
                return None
            size = struct.unpack(">H", b[2:4])[0]
            if len(b) < 4 + size:
                return None
            item = ("rtp", b[1], bytes(b[4:4 + size]))
            del b[:4 + size]
            return item
        head = b.find(b"\r\n\r\n")
        if head < 0:
            if len(b) > 65536:
                raise RtspError("the camera sent something that is not RTSP")
            return None
        text = b[:head].decode("utf-8", "replace").split("\r\n")
        headers = {}
        for line in text[1:]:
            key, _, value = line.partition(":")
            headers[key.strip().lower()] = value.strip()
        size = int(headers.get("content-length", "0") or 0)
        if len(b) < head + 4 + size:
            return None
        body = bytes(b[head + 4:head + 4 + size])
        del b[:head + 4 + size]
        parts = text[0].split(" ", 2)
        status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        return ("reply", status, headers, body)

    def request(self, method, uri, headers=None, deadline=10.0):
        """A request and its reply (packets that come in between are dropped: nothing plays yet). Signs in again with digest when asked."""
        for attempt in (0, 1):
            self.send(method, uri, headers)
            end = time.time() + deadline
            while True:
                item = self.take()
                if item is None:
                    if time.time() > end:
                        raise RtspError(f"the camera did not answer {method}")
                    self._recv()
                    continue
                if item[0] == "reply":
                    break
            _, status, rh, body = item
            if status == 401 and attempt == 0 and "digest" in rh.get("www-authenticate", "").lower():
                self.auth = dict(re.findall(r'(\w+)="([^"]*)"', rh["www-authenticate"]))
                continue
            return status, rh, body
        return status, rh, body

    def start(self):
        """DESCRIBE, SETUP, PLAY. -> (sps, pps) from the stream's description (empty when it has none)."""
        status, rh, body = self.request("DESCRIBE", self.url, {"Accept": "application/sdp"})
        if status == 401:
            raise RtspError("The camera did not accept the access code. Check it under the printer's settings (LAN only mode).")
        if status != 200:
            raise RtspError(f"The camera refused to describe its video (RTSP {status}). Check that the printer's \"LAN only liveview\" is on.")
        sdp = body.decode("utf-8", "replace")
        base = rh.get("content-base") or self.url
        control, sps, pps, video = "", b"", b"", False
        for line in sdp.splitlines():
            line = line.strip()
            if line.startswith("m="):
                video = line.startswith("m=video")
            elif video and line.startswith("a=control:"):
                control = line[10:].strip()
            elif video and "sprop-parameter-sets=" in line:
                sets = line.split("sprop-parameter-sets=", 1)[1].split(";")[0].split(",")
                try:
                    found = [base64.b64decode(s + "=" * (-len(s) % 4)) for s in sets if s]
                except Exception:
                    found = []
                for n in found:
                    if n and n[0] & 0x1F == 7:
                        sps = n
                    elif n and n[0] & 0x1F == 8:
                        pps = n
        if control.startswith(("rtsp://", "rtsps://")):
            track = control
        elif control and control != "*":
            track = base.rstrip("/") + "/" + control
        else:
            track = base
        status, rh, _ = self.request("SETUP", track, {"Transport": "RTP/AVP/TCP;unicast;interleaved=0-1"})
        if status != 200:
            raise RtspError(f"The camera refused to set up its video (RTSP {status}).")
        session = rh.get("session", "")
        self.session = session.split(";")[0].strip()
        m = re.search(r"timeout=(\d+)", session)
        if m:
            self.timeout_s = max(10, int(m.group(1)))
        status, _, _ = self.request("PLAY", base, {"Range": "npt=0.000-"})
        if status != 200:
            raise RtspError(f"The camera refused to play its video (RTSP {status}).")
        self.sock.settimeout(0.5)
        return sps, pps

    def keep_alive(self):
        if time.time() - self.last_tx > min(25.0, self.timeout_s / 2):
            self.send("GET_PARAMETER", self.url)

    def read_some(self):
        try:
            self._recv()
            return True
        except (socket.timeout, ssl.SSLWantReadError):
            return False


def probe_video_camera(host, code, tls=True, port=CAMERA_RTSP_PORT, wait=10.0):
    """The X1/H2/P2/X2 camera (H.264 over RTSP): sign in, set the video up, play it, and describe the pictures that come."""
    out, t0 = [], time.time()

    def step(text):
        out.append(f"[{time.time() - t0:4.1f}s] {text}")
    cam = None
    try:
        step(f"connecting to {host}:{port} ({'RTSP in TLS' if tls else 'RTSP'}) as bblp")
        cam = RtspCamera(host, code, tls=tls, port=port)
        sps, pps = cam.start()
        step("signed in; the video is set up and playing (" + (h264_codec(sps) if sps else "parameter sets not in its description") + ")")
        dep, got, keys, first, deadline = H264Depacketizer(sps, pps), 0, 0, None, time.time() + wait
        while time.time() < deadline:
            cam.read_some()
            while True:
                item = cam.take()
                if item is None:
                    break
                if item[0] == "rtp" and item[1] == 0:
                    for _, key, nals in dep.push(item[2]):
                        got += 1
                        keys += 1 if key else 0
                        if first is None:
                            first = time.time() - t0
                            step(f"first picture after {first:.1f}s ({h264_codec(dep.sps)}, {sum(len(n) for n in nals) / 1000:.0f} KB)")
                            deadline = min(deadline, time.time() + 3.0)
            cam.keep_alive()
        if first is not None:
            step(f"{got - 1} more picture(s), {keys} key picture(s) in all, {dep.lost} lost packet(s), in the next 3 s")
            out.append("verdict: the camera works (its video is decoded in the tab)")
        else:
            step(f"no picture within {wait:.0f}s: check that the printer's \"LAN only liveview\" is on")
            out.append("verdict: no video")
    except Exception as exc:
        step(f"failed: {type(exc).__name__}: {str(exc)[:200]}")
        out.append("verdict: the camera could not be reached or refused (for X1, H2, P2 and X2 printers, switch on \"LAN only liveview\" on the printer)")
    finally:
        if cam is not None:
            cam.close()
    return "\n".join(out)


def probe_camera(host, code, tls=True, port=CAMERA_PORT, wait=10.0, permission_retry=4.0, permission_tries=6):
    """Connect to the camera once and describe what comes back (first picture, its size, pictures per second)."""
    out, t0 = [], time.time()

    def step(text):
        out.append(f"[{time.time() - t0:4.1f}s] {text}")
    stream, first, got = None, None, 0
    try:
        step(f"connecting to {host}:{port} ({'TLS' if tls else 'no TLS'}) and signing in as bblp")
        refused = 0
        while True:
            try:
                stream = CameraStream(camera_connect(host, code, tls=tls, port=port))
                break
            except MqttPermissionError as exc:
                refused += 1
                if exc.os_level or refused >= permission_tries:
                    raise
                step(f"refused while {exc.stage}, with no operating-system error code: OrcaSlicer's permission gate. Waiting"
                     f" {permission_retry:.0f}s for your answer to its prompt (attempt {refused} of {permission_tries})")
                time.sleep(permission_retry)
        step("connected; waiting for the first picture")
        deadline = time.time() + wait
        while time.time() < deadline:
            try:
                stream.read_some()
            except CameraError as exc:
                step(f"{exc}" + ("" if first else " before sending any picture: check the access code, that the printer allows LAN live view,"
                                 " and that nothing else (the Device tab's camera view) is using the camera"))
                break
            while True:
                frame = stream.take()
                if frame is None:
                    break
                if frame:
                    got += 1
                    if first is None:
                        first = (time.time() - t0, len(frame), jpeg_size(frame))
                        size = f"{first[2][0]}x{first[2][1]}" if first[2] else "unknown size"
                        step(f"first picture after {first[0]:.1f}s: {first[1] / 1000:.0f} KB, {size}")
                        deadline = min(deadline, time.time() + 3.0)          # count pictures for three more seconds
        if first:
            step(f"{got - 1} more picture(s) in the next 3 s")
            out.append("verdict: the camera works")
        elif not any("closed" in line for line in out):
            step(f"connected but no picture within {wait:.0f}s")
    except MqttPermissionError as exc:
        step(f"refused by {'the operating system' if exc.os_level else 'OrcaSlicer' + chr(39) + 's permission gate'} while {exc.stage}: {exc.detail}")
        step(permission_message(exc))
    except CameraError as exc:
        step(str(exc))
    except Exception as exc:
        step(f"failed: {type(exc).__name__}: {str(exc)[:140]}")
    finally:
        if stream:
            stream.close()
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# the tab
# --------------------------------------------------------------------------- #
# ---- the model's own mesh, for the shadow ---------------------------------------------------------------------------
# The shadow is the model as OrcaSlicer holds it (its real triangles), not something rebuilt from the toolpaths. The tab sends
# the size of the print it has loaded; the plugin finds the model parts that match it (the project may hold other objects,
# other plates, or another model altogether), puts them in the print's frame and sends one compact mesh. It reads through
# orca.host, so it has to run on the UI thread (the message handler does).
SUBSET_MAX = 12                         # up to this many instances, every combination of them is tried (4095)
MODEL_MAX_TRIANGLES = 800_000          # the print's own parts: past this the tab would take too long to build the shadow
SENT_MAX_TRIANGLES = 250_000           # the whole project, kept at once when a print is sent (which of it printed is not known yet)
READ_BUDGET_S = 8.0                    # reading a project gives up after this long (checked between parts: OrcaSlicer is waiting)
GROUPS_MAX = 20000                     # most sets of objects tried when looking for the print
_NOT_PARTS = ("negative", "modifier", "support", "blocker", "enforcer", "seam", "parameter", "interface")
_ROTATION_ORDERS = ("zyx", "xyz")      # OrcaSlicer's Euler composition first; the other is tried if the size does not match


def _tuple(obj, name, default):
    """A tuple accessor of a host object (a property or a method, depending on the binding) as a list of floats."""
    try:
        value = getattr(obj, name)
        if callable(value):
            value = value()
        out = [float(v) for v in value]
        return out if len(out) == len(default) else list(default)
    except Exception:
        return list(default)


def _matmul3(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _frame(obj, order):
    """(L, t) of an instance's or a volume's transformation: the 3x3 linear part and the offset. Scale and mirror, then the
    rotation (Euler angles), then the offset, as OrcaSlicer composes them."""
    off = _tuple(obj, "offset", (0.0, 0.0, 0.0))
    rot = _tuple(obj, "rotation", (0.0, 0.0, 0.0))
    if max(abs(a) for a in rot) > 2 * math.pi + 1e-6:          # degrees, if that is what the binding sends
        rot = [math.radians(a) for a in rot]
    scale = _tuple(obj, "scaling_factor", (1.0, 1.0, 1.0))
    mirror = _tuple(obj, "mirror", (1.0, 1.0, 1.0))
    diag = [scale[i] * (-1.0 if mirror[i] < 0 else 1.0) for i in range(3)]
    cx, cy, cz = (math.cos(a) for a in rot)
    sx, sy, sz = (math.sin(a) for a in rot)
    rx = [[1, 0, 0], [0, cx, -sx], [0, sx, cx]]
    ry = [[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]]
    rz = [[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]]
    r = _matmul3(rz, _matmul3(ry, rx)) if order == "zyx" else _matmul3(rx, _matmul3(ry, rz))
    return [[r[i][j] * diag[j] for j in range(3)] for i in range(3)], off


def _compose(outer, inner):
    """The frame that applies inner first, then outer."""
    (lo, to), (li, ti) = outer, inner
    return _matmul3(lo, li), [sum(lo[i][k] * ti[k] for k in range(3)) + to[i] for i in range(3)]


def _det3(m):
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def _is_model_part(vol):
    """A part of the printed model, not a modifier, negative volume, support blocker or the like. Where the binding does not
    say, a volume counts as a part."""
    fn = getattr(vol, "is_model_part", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            pass
    for name in ("type", "volume_type"):
        kind = getattr(vol, name, None)
        if callable(kind):
            try:
                kind = kind()
            except Exception:
                kind = None
        if kind is not None:
            text = str(kind).lower()
            return not any(word in text for word in _NOT_PARTS)
    return True


def _raw_part(mesh):
    """A mesh in its own frame as flat arrays (xyz floats, vertex indices), read one element at a time: no numpy needed."""
    verts, tris = array("f"), array("I")
    push = verts.append
    for i in range(mesh.vertex_count()):
        x, y, z = mesh.vertex(i)
        push(x), push(y), push(z)
    extend = tris.extend
    for i in range(mesh.triangle_count()):
        extend(mesh.triangle(i))
    return verts, tris


def _transformed(raw, frame):
    (l, t) = frame
    a, b, c, d, e, f, g, h, i = (l[0][0], l[0][1], l[0][2], l[1][0], l[1][1], l[1][2], l[2][0], l[2][1], l[2][2])
    src, out = raw[0], array("f")
    push = out.append
    for n in range(0, len(src), 3):
        x, y, z = src[n], src[n + 1], src[n + 2]
        push(a * x + b * y + c * z + t[0]), push(d * x + e * y + f * z + t[1]), push(g * x + h * y + i * z + t[2])
    tris = raw[1]
    if _det3(l) < 0:                                         # a mirrored part turns inside out: restore the winding
        tris = array("I", tris)
        for n in range(0, len(tris), 3):
            tris[n + 1], tris[n + 2] = tris[n + 2], tris[n + 1]
    return out, tris


def _numpy_world(np, raw, frame):
    """A part's mesh in the project's frame, with numpy."""
    v, t = raw
    lin = np.asarray(frame[0], dtype=np.float64)
    world = v @ lin.T + np.asarray(frame[1], dtype=np.float64)
    if np.linalg.det(lin) < 0:
        t = t[:, ::-1]
    verts_out, tris_out = array("f"), array("I")
    verts_out.frombytes(np.ascontiguousarray(world, dtype=np.float32).tobytes())
    tris_out.frombytes(np.ascontiguousarray(t, dtype=np.uint32).tobytes())
    return verts_out, tris_out


SIMPLIFY_READ_MAX = 5_000_000          # most triangles of different meshes read to make a lighter shadow of a model that has too many (see Project.simplify).
                                       # Thinning 1.2 million takes about 0.6 s in OrcaSlicer's Python; it stops at READ_BUDGET_S like the reading does
                                       # (the limit was 1.2 million, and one 1,207,624-triangle spool got no shadow and nothing saved)
SIMPLIFY_SAMPLES = 16                  # vertices and triangles compared to tell a copy of a mesh from another mesh of the same size


def _cluster(verts, tris, lo, cell):
    """A mesh with its vertices merged by the `cell` mm grid cell they are in (each cell's vertices become their average); the triangles
    that collapse, and the duplicates, go. -> (vertices, triangles) as flat arrays."""
    inv = 1.0 / cell
    x0, y0, z0 = lo
    ids, sums, remap = {}, [], []
    for n in range(0, len(verts), 3):
        x, y, z = verts[n], verts[n + 1], verts[n + 2]
        key = (int((x - x0) * inv), int((y - y0) * inv), int((z - z0) * inv))
        j = ids.get(key)
        if j is None:
            ids[key] = j = len(sums)
            sums.append([x, y, z, 1])
        else:
            s = sums[j]
            s[0] += x
            s[1] += y
            s[2] += z
            s[3] += 1
        remap.append(j)
    out_v = array("f")
    for sx, sy, sz, c in sums:
        out_v.extend((sx / c, sy / c, sz / c))
    seen, out_t = set(), array("I")
    for n in range(0, len(tris), 3):
        a, b, c = remap[tris[n]], remap[tris[n + 1]], remap[tris[n + 2]]
        if a == b or b == c or a == c:
            continue
        key = (b, c, a) if (b < a and b < c) else (c, a, b) if (c < a and c < b) else (a, b, c)      # the same triangle however it starts
        if key not in seen:
            seen.add(key)
            out_t.extend((a, b, c))
    return out_v, out_t


def _simplify(raw, keep, deadline=None):
    """The mesh `raw` (flat vertices, flat triangle indices) with at most about `keep` triangles: vertices merged on a grid whose cell is made
    coarser until it fits. Meant for a faint shadow, where fine detail does not show. Unchanged when it has no more than `keep`. Past
    `deadline` (a time.time()) it gives up with ReadTooLong, as the reading does: OrcaSlicer is waiting."""
    verts, tris = raw
    if hasattr(verts, "reshape"):                                 # numpy arrays
        verts, tris = verts.reshape(-1).tolist(), tris.reshape(-1).tolist()
    if len(tris) // 3 <= keep:
        return verts, tris
    box = _bbox(verts)
    lo, size = box[0], max(box[1][k] - box[0][k] for k in range(3)) or 1.0
    cell, out = size / max(4.0, math.sqrt(keep)), None
    for _ in range(10):
        if deadline is not None and time.time() > deadline:
            raise ReadTooLong()
        out = _cluster(verts, tris, lo, cell)
        if len(out[1]) // 3 <= keep:
            break
        cell *= 1.25
    return out


def _bbox(verts):
    return ([min(verts[k::3]) for k in range(3)], [max(verts[k::3]) for k in range(3)]) if len(verts) else None


def _union(boxes):
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return ([min(b[0][k] for b in boxes) for k in range(3)], [max(b[1][k] for b in boxes) for k in range(3)])


def _dims(box):
    return [box[1][k] - box[0][k] for k in range(3)]


def _want_dims(target):
    """The size the model should have: the outer wall runs half a line width inside the surface, so the model is one line width
    bigger than the print's walls in X and Y."""
    line = float(target.get("line", 0.45))
    return [target["dims"][0] + line, target["dims"][1] + line, target["dims"][2]]


def _tolerance(want, loose):
    return max(3.0, 0.08 * want) if loose else max(0.9, 0.025 * want)


def _miss(dims, target, loose=False):
    """How far a model of these sizes is from the print's, as a share of what is allowed (1.0 or less fits). The loose measure
    lets settings that resize the print (XY compensation, shrinkage, a first layer squashed out) through."""
    return max(abs(d - w) / _tolerance(w, loose) for d, w in zip(dims, _want_dims(target)))


def _size_matches(dims, target, loose=False):
    """Does a model of these sizes fit the print?"""
    return _miss(dims, target, loose) <= 1.0


def _candidate_groups(instances, bed, target=None):
    """Which instances might be the printed ones. All of them; those on one plate (plates sit side by side in the project's space,
    a little more than a bed apart, so a plate is a cell of a grid, but nothing here depends on that being exactly so); the
    objects that fit in a window the size of the print, wherever it is put (this finds a plate's worth of objects, or part of
    one, without knowing where the plates are); and every combination of a few."""
    groups, seen = [], set()
    clock = time.time() + 2.0

    def add(indices):
        key = tuple(sorted(indices))
        if key and key not in seen and len(groups) < GROUPS_MAX:
            seen.add(key)
            groups.append(list(key))
    add(range(len(instances)))
    boxes = [inst["box"] for inst in instances]
    if bed and bed[0] > 0 and bed[1] > 0:
        for stride in (1.2, 1.1, 1.0):
            cells = {}
            for n, box in enumerate(boxes):
                cx, cy = (box[0][0] + box[1][0]) / 2, (box[0][1] + box[1][1]) / 2
                cells.setdefault((math.floor(cx / (bed[0] * stride)), math.floor(cy / (bed[1] * stride))), []).append(n)
            for members in cells.values():
                add(members)
    if target is not None and len(instances) > 1:
        want = _want_dims(target)
        wx, wy = want[0] + _tolerance(want[0], True), want[1] + _tolerance(want[1], True)
        for x0 in sorted({b[0][0] for b in boxes}):
            column = sorted((n for n, b in enumerate(boxes) if b[0][0] >= x0 - 1e-6 and b[1][0] <= x0 + wx), key=lambda n: boxes[n][0][1])
            if not column:
                continue
            for first in range(len(column)):
                y0 = boxes[column[first]][0][1]
                if first and y0 == boxes[column[first - 1]][0][1]:
                    continue
                members = []
                for n in column[first:]:
                    if boxes[n][0][1] > y0 + wy:
                        break
                    if boxes[n][1][1] <= y0 + wy:
                        members.append(n)
                add(members)
            if time.time() > clock:
                break
    if len(instances) <= SUBSET_MAX:                      # any combination (one, two, ... all): an object may not be printed
        for size in range(1, len(instances) + 1):
            for combo in itertools.combinations(range(len(instances)), size):
                add(combo)
    return groups


class ReadTooLong(Exception):
    """Reading the project is taking too long for the UI thread to be kept waiting any more."""


def _axis_map(lin):
    """For a linear part that only turns by quarter turns and scales or mirrors: for each world axis, (the raw axis it takes,
    the factor). None for any other turn."""
    top = max(abs(v) for row in lin for v in row) or 1.0
    out = []
    for row in lin:
        hits = [(j, row[j]) for j in range(3) if abs(row[j]) > 1e-7 * top]
        if len(hits) != 1:
            return None
        out.append(hits[0])
    return out if sorted(j for j, _ in out) == [0, 1, 2] else None


class Project:
    """The model open in OrcaSlicer, read as little as the question needs. Every distinct part (an object's volume) is fetched
    once however many instances show it. Each instance's box is worked out without reading its triangles where it can (the
    box OrcaSlicer reports for the mesh and the instance's transformation are enough when it is only turned by quarter turns);
    the triangles of the objects that are the print, and no others, are read and moved into place afterwards (`realize`).
    Everything here runs on the UI thread, so it is kept short and it gives up (ReadTooLong) after READ_BUDGET_S."""

    def __init__(self, model, np=None, trust_native=True, budget=None):
        self.model, self.np, self.trust = model, np, trust_native
        self.deadline = time.time() + (READ_BUDGET_S if budget is None else budget)
        self.vols, self.layout, self.triangles, self.native_used, self.simplified = {}, [], 0, False, None
        for oi, obj in enumerate(model.objects()):
            vols = [(vi, vol) for vi, vol in enumerate(obj.volumes()) if _is_model_part(vol)]
            insts = list(obj.instances()) if vols else []
            self.layout.append((oi, obj, vols, insts))
            if insts:
                self.triangles += len(insts) * sum(self._volume(oi, vi, vol)["triangles"] for vi, vol in vols)

    def _volume(self, oi, vi, vol):
        rec = self.vols.get((oi, vi))
        if rec is None:
            mesh = vol.mesh()
            empty = bool(mesh.is_empty())
            rec = self.vols[(oi, vi)] = {"mesh": mesh, "empty": empty, "triangles": 0 if empty else int(mesh.triangle_count()),
                                         "box": None, "raw": None, "extent": {}}
            if self.trust and not empty:
                rec["box"] = _native_box(mesh)
                self.native_used = self.native_used or rec["box"] is not None
        return rec

    def _raw(self, rec):
        if rec["raw"] is None:
            if time.time() > self.deadline:
                raise ReadTooLong()
            mesh = rec["mesh"]
            if self.np is not None:
                rec["raw"] = (self.np.asarray(mesh.vertices(), dtype=self.np.float64), self.np.asarray(mesh.triangles()))
            else:
                rec["raw"] = _raw_part(mesh)
        return rec["raw"]

    def _own_box(self, rec):
        if rec["box"] is None:
            verts = self._raw(rec)[0]
            if self.np is not None:
                rec["box"] = (verts.min(axis=0).tolist(), verts.max(axis=0).tolist())
            else:
                rec["box"] = _bbox(verts)
        return rec["box"]

    def _extent(self, rec, lin):
        """The box of the part turned by `lin` (no offset): from its own box when the turn is a quarter turn, else from every vertex."""
        lo, hi = self._own_box(rec)
        axes = _axis_map(lin)
        if axes is not None:
            out_lo, out_hi = [], []
            for j, factor in axes:
                a, b = factor * lo[j], factor * hi[j]
                out_lo.append(min(a, b)), out_hi.append(max(a, b))
            return out_lo, out_hi
        key = tuple(round(v, 9) for row in lin for v in row)
        got = rec["extent"].get(key)
        if got is None:
            verts = self._raw(rec)[0]
            if self.np is not None:
                world = verts @ self.np.asarray(lin, dtype=self.np.float64).T
                got = (world.min(axis=0).tolist(), world.max(axis=0).tolist())
            else:
                xs, ys, zs = verts[0::3], verts[1::3], verts[2::3]
                got = ([], [])
                for row in lin:
                    vals = [row[0] * x + row[1] * y + row[2] * z for x, y, z in zip(xs, ys, zs)]
                    got[0].append(min(vals)), got[1].append(max(vals))
            rec["extent"][key] = got
        return got

    def _part_frame(self, inst, vol, order):
        if self.np is not None:
            m = self.np.asarray(inst.matrix(), dtype=self.np.float64) @ self.np.asarray(vol.matrix(), dtype=self.np.float64)
            return m[:3, :3].tolist(), m[:3, 3].tolist()
        return _compose(_frame(inst, order), _frame(vol, order))

    def scan(self, order):
        """Every instance of the project: {'object', 'instance', 'name', 'box', 'items', 'parts'}. The box is the instance's printed
        parts in the project's frame. `items` says what its parts are; `parts` (the triangles in place) stays None until `realize`."""
        out = []
        for oi, obj, vols, insts in self.layout:
            for ii, inst in enumerate(insts):
                items, boxes = [], []
                for vi, vol in vols:
                    rec = self._volume(oi, vi, vol)
                    if rec["empty"]:
                        continue
                    frame = self._part_frame(inst, vol, order)
                    lo, hi = self._extent(rec, frame[0])
                    items.append((rec, frame))
                    boxes.append(([lo[k] + frame[1][k] for k in range(3)], [hi[k] + frame[1][k] for k in range(3)]))
                box = _union(boxes)
                if box:
                    out.append({"object": oi, "instance": ii, "items": items, "parts": None, "box": box,
                                "name": str(getattr(obj, "name", "") or "")})
        return out

    def group_triangles(self, instances, group):
        return sum(rec["triangles"] for n in group for rec, _ in instances[n]["items"])

    def realize(self, instances, group):
        """Read the triangles of these instances and put them in the project's frame."""
        for n in group:
            inst = instances[n]
            if inst["parts"] is None:
                inst["parts"] = [_numpy_world(self.np, self._raw(rec), frame) if self.np is not None and not rec.get("simplified") else _transformed(self._raw(rec), frame)
                                 for rec, frame in inst["items"]]

    def _same_mesh(self, rec, other):
        """Are these two volumes one mesh? OrcaSlicer holds copies of a part (pasted, or arranged by the slicer) as separate objects with a mesh
        each. The same size and number of triangles, and the same vertices and triangles at SIMPLIFY_SAMPLES places, say they are."""
        ba, bb = rec["box"], other["box"]
        if rec["triangles"] != other["triangles"] or not ba or not bb or any(abs(a - b) > 1e-4 for x, y in zip(ba, bb) for a, b in zip(x, y)):
            return False
        ma, mb = rec["mesh"], other["mesh"]
        nv = int(ma.vertex_count())
        if nv != int(mb.vertex_count()):
            return False
        for i in range(0, nv, max(1, nv // SIMPLIFY_SAMPLES)):
            if any(abs(p - q) > 1e-4 for p, q in zip(ma.vertex(i), mb.vertex(i))):
                return False
        for i in range(0, rec["triangles"], max(1, rec["triangles"] // SIMPLIFY_SAMPLES)):
            if tuple(ma.triangle(i)) != tuple(mb.triangle(i)):
                return False
        return True

    def simplify(self, instances, group, cap):
        """These instances have more triangles than a shadow can have (`cap`): thin every distinct mesh among them (copies are read, and
        thinned, once, and placed as often as they stand) until they come to less. -> the triangles that are left, or None when that
        cannot be done: the distinct meshes alone are too much to read on the UI thread, or too many remain."""
        places, order = {}, []
        for n in group:
            for rec, _ in instances[n]["items"]:
                if id(rec) not in places:
                    order.append(rec)
                places[id(rec)] = places.get(id(rec), 0) + 1
        kinds = {}                                                  # (size) -> [[a mesh, its copies...]]
        for rec in order:
            row = kinds.setdefault((rec["triangles"], tuple(round(c, 3) for b in (rec["box"] or ()) for c in b)), [])
            for kind in row:
                if self._same_mesh(kind[0], rec):
                    kind.append(rec)
                    break
            else:
                row.append([rec])
        distinct = [kind for row in kinds.values() for kind in row]
        if sum(kind[0]["triangles"] for kind in distinct) > SIMPLIFY_READ_MAX:
            return None
        total = sum(rec["triangles"] * places[id(rec)] for rec in order)
        ratio = 0.85 * cap / max(1, total)
        for _ in range(5):
            made, after = [], 0
            for kind in distinct:
                raw = _simplify(self._raw(kind[0]), max(100, int(kind[0]["triangles"] * ratio)), self.deadline)
                made.append(raw)
                after += (len(raw[1]) // 3) * sum(places[id(rec)] for rec in kind)
            if after <= cap:
                for kind, raw in zip(distinct, made):
                    for rec in kind:
                        rec["raw"], rec["simplified"] = raw, True
                self.simplified = {"meshes": len(distinct), "of": len(order)}
                return after
            ratio *= 0.6
        return None

    def agrees(self, instances, group):
        """Do the triangles of these instances lie where their boxes said? (If not, the box OrcaSlicer reported is not to be trusted.)"""
        for n in group:
            inst = instances[n]
            if any(rec.get("simplified") for rec, _ in inst["items"]):       # thinned: its corners are a little in
                continue
            real = _union([_bbox(v) for v, _ in inst["parts"]])
            if not real or any(abs(real[i][k] - inst["box"][i][k]) > 0.3 for i in (0, 1) for k in range(3)):
                return False
        return True


def _native_box(mesh):
    """A mesh's box in its own frame, ([x, y, z] low, [x, y, z] high), as OrcaSlicer reports it; None when the binding does not
    say (or says things that do not agree with each other)."""
    try:
        bb = mesh.bounding_box()

        def get(name):
            value = getattr(bb, name)
            if callable(value):
                value = value()
            out = [float(v) for v in value]
            if len(out) != 3 or not all(math.isfinite(v) for v in out):
                raise ValueError(name)
            return out
        lo, hi = get("min"), get("max")
        if any(h < l for l, h in zip(lo, hi)):
            return None
        try:
            size = get("size")
        except Exception:
            size = None
        if size is not None and any(abs((h - l) - d) > 1e-3 + 1e-4 * abs(d) for l, h, d in zip(lo, hi, size)):
            return None
        return lo, hi
    except Exception:
        return None


def _any_rotation(model):
    """Is anything in the project rotated? Only then does the order the Euler angles are composed in matter."""
    for obj in model.objects():
        frames = list(obj.instances()) + list(obj.volumes())
        if any(abs(a) > 1e-9 for f in frames for a in _tuple(f, "rotation", (0.0, 0.0, 0.0))):
            return True
    return False


def _count_triangles(model):
    total = 0
    for obj in model.objects():
        vols = [vol for vol in obj.volumes() if _is_model_part(vol)]
        total += len(obj.instances()) * sum(vol.mesh().triangle_count() for vol in vols)
    return total


def _fit_scales(box, target):
    """How much to scale a model to reach the print's edges: ([x, y, z] factors, note). The print's shell runs along the middle of
    its outer walls, so the model should reach half a wall width past it on each side; the bottom and top are those of the lowest
    and highest line. An axis is left alone (1.0) when the target says nothing of the walls, or the two differ by more than an
    exact fit allows."""
    wall, bottom = target.get("wall"), target.get("bottom")
    if not wall or bottom is None or not (0.05 <= wall <= 3.0):
        return [1.0, 1.0, 1.0], ""
    want = [target["dims"][0] + wall, target["dims"][1] + wall, target["top"] - bottom]
    have = _dims(box)
    scales = []
    for w, h in zip(want, have):
        ok = h > 1e-6 and w > 0 and abs(w - h) <= _tolerance(w, False) and 0.9 <= w / h <= 1.1
        scales.append(w / h if ok else 1.0)
    note = (f"fitted to the print's edges: the model is {_fmt(have)} mm and the print {_fmt(want)} mm (the walls run through the middle of "
            f"the lines, {wall:.2f} mm wide), so it is scaled by {scales[0]:.4f}, {scales[1]:.4f}, {scales[2]:.4f} in x, y, z")
    return scales, note


def _fit(instances, group, target, scale=False):
    """One mesh from the chosen instances, moved so its bounding box sits where the print's shell does (centred in X and Y,
    top at the top of the print): the project's frame can be offset by the plate, and a raft lifts the print. With `scale` (an
    exact fit) it is also stretched, by the little that settings such as compensation make of the difference, so that its edges
    are where the print's are. Returns the vertices, the triangles and a note on the scaling."""
    box = _union([instances[n]["box"] for n in group])
    cx, cy, top = (box[0][0] + box[1][0]) / 2, (box[0][1] + box[1][1]) / 2, box[1][2]
    (sx, sy, sz), note = _fit_scales(box, target) if scale else ([1.0, 1.0, 1.0], "")
    tx, ty, tt = target["center"][0], target["center"][1], target["top"]
    verts, tris = array("f"), array("I")
    for n in group:
        for v, t in instances[n]["parts"]:
            base = len(verts) // 3
            for k in range(0, len(v), 3):
                verts.extend(((v[k] - cx) * sx + tx, (v[k + 1] - cy) * sy + ty, (v[k + 2] - top) * sz + tt))
            tris.extend(t if base == 0 else (base + i for i in t))
    return verts, tris, note


_MATCH_LOG = {"lines": [], "time": 0.0}       # the last attempt to find the print in a project (shown in the diagnostics)


def _fmt(dims):
    return " x ".join(f"{v:.1f}" for v in dims)


def _log_match(target, bed, instances, order, outcome, source, alts=None):
    lines = [f"from: {source}; the print's shell is {_fmt(_want_dims(target))} mm (model size, from {_fmt(target['dims'])} + one line), "
             f"centre {target['center'][0]:.1f}, {target['center'][1]:.1f}, top {target['top']:.2f}; bed {bed}",
             f"the project: {len(instances)} instance(s); Euler order {order}"]
    for n, inst in enumerate(instances[:60]):
        box = inst["box"]
        lines.append(f"  {n + 1}: {inst['name'][:30]!r} {_fmt(_dims(box))} mm at x {box[0][0]:.1f}..{box[1][0]:.1f} "
                     f"y {box[0][1]:.1f}..{box[1][1]:.1f}, {len(inst.get('items') or inst.get('parts') or [])} part(s)")
    if len(instances) > 60:
        lines.append(f"  ... and {len(instances) - 60} more")
    if alts:
        lines.append(f"other sizes tried when the whole shell fits nothing ({len(alts)}): the shell without its separate pieces")
        for n, alt in enumerate(alts[:8]):
            lines.append(f"  {n + 1}: {_fmt(_want_dims(alt))} mm, centre {alt['center'][0]:.1f}, {alt['center'][1]:.1f}; {alt.get('note', '')}")
        if len(alts) > 8:
            lines.append(f"  ... and {len(alts) - 8} more")
    lines.append(outcome)
    _MATCH_LOG["lines"], _MATCH_LOG["time"] = lines, time.time()


_JOB_HINT = {"text": "", "gcode": "", "plate": None}   # the name of the job that sent the print being matched, and its G-code (set by model_for): see _choose
TIE_MISS = 0.15                      # fits this much (of what is allowed) looser than the tightest are as good: the name and outline tell them apart


def _name_words(text):
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").lower()) if not w.isdigit()}


def _inst_triangles(inst):
    if inst.get("items"):
        return sum(rec["triangles"] for rec, _ in inst["items"])
    return sum(len(t) // 3 for _, t in inst.get("parts") or [])          # a saved copy has its parts, not the project's items


PLATE_STRIDE = 1.2                   # plates sit this many beds apart in the project's frame (OrcaSlicer's plate spacing)
PLATE_TOL = 2.0                      # mm: a set whose middle, on its own plate, is this near the print's middle is where the print is


def _arrangement(instances, group):
    """What a set of instances is: for each, its name, its size in triangles and where its box lies inside the set's own box."""
    box = _union([instances[n]["box"] for n in group])
    return [(instances[n]["name"], _inst_triangles(instances[n]), [instances[n]["box"][i][k] - box[0][k] for i in (0, 1) for k in range(3)])
            for n in group]


def _same_set(instances, a, b, tol=0.5):
    """Are these two sets of instances the same print? The same objects standing the same way to each other: a small part centred on a bucket
    is not the print of one that is flush with the bucket's end, though both are a bucket and a small part."""
    left, right = _arrangement(instances, a), _arrangement(instances, b)
    if len(left) != len(right):
        return False
    for name, tris, where in left:
        for j, (name2, tris2, where2) in enumerate(right):
            if name2 == name and tris2 == tris and all(abs(p - q) <= tol for p, q in zip(where, where2)):
                del right[j]
                break
        else:
            return False
    return True


def _plate_miss(instances, group, bed, target):
    """How far the middle of a set of instances is from the print's middle once the plate it stands on is taken away: the project puts the
    plates PLATE_STRIDE beds apart, and the print's own frame is its plate's. None when the bed is not known."""
    if not bed or not (bed[0] > 0 and bed[1] > 0):
        return None
    box = _union([instances[n]["box"] for n in group])
    miss = 0.0
    for k in (0, 1):
        stride = bed[k] * PLATE_STRIDE
        centre = (box[0][k] + box[1][k]) / 2
        miss = max(miss, abs(centre - math.floor(centre / stride) * stride - target["center"][k]))
    return miss


def _name_pick(instances, near):
    """Of these (miss, group), the one whose names are most in the name of the job that was sent (a plate's name), a word that few of them
    have counting more. -> (miss, group), or None when the name does not single one out."""
    words = _name_words(_JOB_HINT["text"])
    if not words:
        return None
    names = [_name_words(" ".join(instances[n]["name"] for n in g)) for _, g in near]
    shared = {}
    for ws in names:
        for w in ws:
            shared[w] = shared.get(w, 0) + 1
    scores = [sum(1.0 / shared[w] for w in ws & words) for ws in names]
    top = max(scores)
    if top <= 0 or sum(1 for sc in scores if sc >= top - 1e-9) == len(near):
        return None
    return min(((m, g) for (m, g), sc in zip(near, scores) if sc >= top - 1e-9), key=lambda mg: round(mg[0], 6))


def _choose(instances, fits, bed=None, target=None):
    """The instances that are the print among those that fit: (miss, group). Plates often hold parts of one size (variants of a design,
    or the same parts laid out another way), which no size can tell apart. Those that fit about as tightly as the best are kept as `ties`
    (for _by_outline, which compares their shapes with the print's). The pick is the set that stands where the print does on its plate (the
    print's own frame is its plate's), failing that the one the job's name points to (a plate's name), failing that the first.
    Otherwise the tightest."""
    tight = min(m for m, _ in fits)
    near = sorted(((m, g) for m, g in fits if m <= tight + TIE_MISS), key=lambda mg: round(mg[0], 6))      # equal fits keep the order they were found in
    _MATCH_LOG["alike"] = ""
    chosen = near[0]
    if len(near) > 1:
        unique = []
        for m, g in near:                                 # copies of one object, laid out the same way, are no doubt: one of them stands for all
            if not any(_same_set(instances, g, u) for _, u in unique):
                unique.append((m, g))
        if len(unique) > 1:
            pool = unique
            if target is not None:
                places = [_plate_miss(instances, g, bed, target) for _, g in unique]
                there = [mg for mg, p in zip(unique, places) if p is not None and p <= PLATE_TOL]
                if there and len(there) < len(unique):
                    pool = there
            named = _name_pick(instances, pool) if len(pool) > 1 else None
            chosen = named or pool[0]
            why = []
            if len(pool) < len(unique):
                why.append("by where the print stands on its plate it is " + " or ".join(str([n + 1 for n in g]) for _, g in pool))
            if len(pool) > 1:
                why.append(f"the job's name ({_JOB_HINT['text'][:60]!r}) points to {[n + 1 for n in chosen[1]]}" if named else
                           "the job's name does not tell them apart" if _JOB_HINT["text"] else "the job that sent this print is not known")
            _MATCH_LOG.setdefault("ties", {})[tuple(chosen[1])] = [g for _, g in unique]
            _MATCH_LOG["alike"] = (f"; {len(unique)} sets fit about as well ({', '.join(str([n + 1 for n in g]) for _, g in unique[:6])}); "
                                   + "; ".join(why) + ", unless their outlines say otherwise")
    return chosen


# ---- parts of one size, told apart by their first layer ------------------------------------------------------------------------------
OUTLINE_CELL = 0.5                   # mm: the outlines are compared on a grid of this
OUTLINE_REACH = 2                    # cells (1 mm): a wall is on the other outline when that has one this near
OUTLINE_SETS = 8                     # sets of instances compared at most
OUTLINE_TRIANGLES = 240_000          # and no more than this many triangles read for it
OUTLINE_MARGIN = 0.04                # the best outline has to beat the rest by this much (the score is 0 to 1)
OUTLINE_MIN = 0.5                    # and fit this well
OUTLINE_BORROW = 0.8                 # a model saved with another slice is only used for this print when its first layer matches this well
_WALL_FEATURES = (b"outer wall", b"overhang wall")


def gcode_outline(path):
    """The first layer's outer walls of a slice: ([(x, y), ...] a point about every half mm along them, the layer's height or 0)."""
    pts, height, layers, feature, rel_xy, rel_e = [], 0.0, 0, b"", False, False
    x = y = e = 0.0
    with open(path, "rb") as handle:
        for raw in handle:
            code, _, comment = raw.partition(b";")
            comment = comment.strip()
            if not code.strip():
                if comment in (b"CHANGE_LAYER", b"LAYER_CHANGE"):
                    layers += 1
                    if layers == 2:
                        break
                elif comment.startswith(b"FEATURE:") or comment.startswith(b"TYPE:"):
                    feature = comment.split(b":", 1)[1].strip().lower()
                elif layers == 1 and comment.startswith(b"Z_HEIGHT:"):
                    try:
                        height = float(comment.split(b":", 1)[1])
                    except ValueError:
                        pass
                continue
            words = code.split()
            cmd = words[0].upper()
            if cmd == b"G90":
                rel_xy = False
            elif cmd == b"G91":
                rel_xy = True
            elif cmd == b"M82":
                rel_e = False
            elif cmd == b"M83":
                rel_e = True
            elif cmd in (b"G0", b"G1", b"G2", b"G3"):
                nx, ny, ne = x, y, None
                for w in words[1:]:
                    try:
                        v = float(w[1:])
                    except ValueError:
                        continue
                    k = w[:1].upper()
                    if k == b"X":
                        nx = x + v if rel_xy else v
                    elif k == b"Y":
                        ny = y + v if rel_xy else v
                    elif k == b"E":
                        ne = v
                pushed = ne is not None and ((ne > 0) if rel_e else (ne > e + 1e-9))
                if ne is not None and not rel_e:
                    e = ne
                if layers == 1 and pushed and feature in _WALL_FEATURES and (nx != x or ny != y):
                    steps = max(1, int(math.hypot(nx - x, ny - y) / OUTLINE_CELL + 0.999))
                    for i in range(1, steps + 1):
                        pts.append((x + (nx - x) * i / steps, y + (ny - y) * i / steps))
                x, y = nx, ny
            elif cmd == b"G92":
                for w in words[1:]:
                    if w[:1].upper() == b"E":
                        try:
                            e = float(w[1:])
                        except ValueError:
                            pass
    return pts, height


def model_outline(parts, cut):
    """Where the surface of these parts (flat vertices and triangle indices, in the project's frame) crosses the plane z = cut: a point about
    every half mm along the crossing."""
    pts = []
    for verts, tris in parts:
        for n in range(0, len(tris), 3):
            cross = []
            for a, b in ((tris[n], tris[n + 1]), (tris[n + 1], tris[n + 2]), (tris[n + 2], tris[n])):
                za, zb = verts[a * 3 + 2], verts[b * 3 + 2]
                if (za - cut) * (zb - cut) < 0:
                    f = (cut - za) / (zb - za)
                    cross.append((verts[a * 3] + (verts[b * 3] - verts[a * 3]) * f, verts[a * 3 + 1] + (verts[b * 3 + 1] - verts[a * 3 + 1]) * f))
            if len(cross) == 2:
                (x0, y0), (x1, y1) = cross
                steps = max(1, int(math.hypot(x1 - x0, y1 - y0) / OUTLINE_CELL + 0.999))
                for i in range(steps + 1):
                    pts.append((x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps))
    return pts


def _cells(points, dx=0.0, dy=0.0):
    return {(int(math.floor((x + dx) / OUTLINE_CELL)), int(math.floor((y + dy) / OUTLINE_CELL))) for x, y in points}


def outline_score(want, have):
    """Two outlines as sets of grid cells -> 0 to 1: the lesser of the share of each that has the other within reach."""
    if not want or not have:
        return 0.0
    r = OUTLINE_REACH

    def reach(cells):
        return {(cx + i, cy + j) for cx, cy in cells for i in range(-r, r + 1) for j in range(-r, r + 1)}
    near_want, near_have = reach(want), reach(have)
    return min(sum(1 for c in want if c in near_have) / len(want), sum(1 for c in have if c in near_want) / len(have))


def _print_outline():
    """The outline of the print being matched (see model_for): (grid cells, first layer height), or None when its G-code is not known or its first
    layer has no outer walls."""
    path = _JOB_HINT.get("gcode")
    if not path or not os.path.isfile(path):
        return None
    wall, height = gcode_outline(path)
    return (_cells(wall), height) if len(wall) >= 40 else None


def _group_outline_score(instances, g, target, want, height):
    """How much the first layer of these instances (their parts in place) looks like the print's: 0 to 1, or None for a set with nothing in it."""
    parts = [pt for n in g for pt in instances[n]["parts"]]
    lows = [min(v[2::3]) for v, _ in parts if len(v)]
    xs = [x for v, _ in parts for x in (min(v[0::3]), max(v[0::3]))]
    ys = [y for v, _ in parts for y in (min(v[1::3]), max(v[1::3]))]
    if not lows or not xs:
        return None
    cut = min(lows) + (height or 0.2) / 2 + 0.0137
    have = _cells(model_outline(parts, cut), target["center"][0] - (min(xs) + max(xs)) / 2, target["center"][1] - (min(ys) + max(ys)) / 2)
    return outline_score(want, have)


def _outline_score_of(instances, group, used):
    """How much the first layer of `group` (parts in place) looks like the loaded print's: 0 to 1, or None when that cannot be told
    (the print's G-code is not known, or its first layer has no outer walls, or the parts cannot be cut)."""
    try:
        outline = _print_outline()
        return _group_outline_score(instances, group, used, *outline) if outline else None
    except Exception:
        return None


class _SavedParts:
    """What _by_outline needs of a project, for the parts of a saved copy (they are in place already)."""
    @staticmethod
    def group_triangles(instances, group):
        return sum(_inst_triangles(instances[n]) for n in group)

    @staticmethod
    def realize(instances, group):
        pass


def _by_outline(project, instances, group, target):
    """`group` was one of several sets of instances that fit the print about as well (see _choose). Compare each one's first layer with the
    print's first-layer outer walls, and take the one that matches: the same shape, wherever the plate puts it. When none stands out, or
    the G-code is not known, `group`. -> the set to take."""
    ties = _MATCH_LOG.get("ties", {}).get(tuple(group))
    if not ties:
        return group
    scored, spent = [], 0
    try:
        outline = _print_outline()
        if outline is None:
            return group
        want, height = outline
        order = [list(group)] + [g for g in ties if list(g) != list(group)]
        for g in order[:OUTLINE_SETS]:
            if project.group_triangles(instances, g) > OUTLINE_TRIANGLES:            # more than can be read for a comparison: not compared
                continue
            spent += project.group_triangles(instances, g)
            if scored and spent > OUTLINE_TRIANGLES:
                break
            project.realize(instances, g)
            score = _group_outline_score(instances, g, target, want, height)
            if score is not None:
                scored.append((score, list(g)))
    except ReadTooLong:
        pass
    except Exception:
        return group
    if len(scored) < 2:
        return group
    top = max(sc for sc, _ in scored)
    if top < OUTLINE_MIN:
        _MATCH_LOG["alike"] += f"; no outline fits the print's first layer well (best {top:.2f}): the pick stands"
        return group
    best = [g for sc, g in scored if sc >= top - OUTLINE_MARGIN]
    others = [sc for sc, g in scored if sc < top - OUTLINE_MARGIN]
    text = "; first-layer outlines (1 is the same): " + ", ".join(f"{[n + 1 for n in g]} {sc:.2f}" for sc, g in scored[:6])
    if not others:
        _MATCH_LOG["alike"] += text + " (all alike: the pick stands)"
        return group
    if list(group) in best:
        _MATCH_LOG["alike"] += text + " (the pick stands)"
        return group
    pick = _name_pick(instances, [(0.0, g) for g in best]) if len(best) > 1 else None
    pick_group = pick[1] if pick else best[0]
    _MATCH_LOG["alike"] += text + f" (taking {[n + 1 for n in pick_group]})"
    return pick_group


def _sent_plate(meta):
    """(the plate's number, how many plates the project has) when the plate file of a send said which plate this slice is, else None."""
    try:
        n, count = int((meta or {}).get("plate") or 0), int((meta or {}).get("plates") or 0)
    except (TypeError, ValueError):
        return None
    return (n, max(count, n)) if n >= 1 else None


def plate_cols(count):
    """How many plates OrcaSlicer puts in a row for this many (PartPlate.hpp, compute_colum_count): the rounded square root, one more when
    the root is above it."""
    value = math.sqrt(max(1, count))
    rounded = math.floor(value + 0.5)
    return int(rounded + 1 if value > rounded else rounded)


def plate_of(box, bed, count):
    """The number (from 1) of the plate an instance's box stands on, in a project of `count` plates: OrcaSlicer puts plate i (from 0) at
    column i % cols, row i // cols, PLATE_STRIDE beds apart, rows going toward -y. None when that is no plate."""
    if not bed or not (bed[0] > 0 and bed[1] > 0) or count < 1:
        return None
    cols = plate_cols(count)
    cx, cy = (box[0][0] + box[1][0]) / 2, (box[0][1] + box[1][1]) / 2
    col, row = math.floor(cx / (bed[0] * PLATE_STRIDE)), -math.floor(cy / (bed[1] * PLATE_STRIDE))
    if col < 0 or col >= cols or row < 0:
        return None
    return row * cols + col + 1


def _on_sent_plate(instances, fits, bed):
    """Of these (miss, group), those whose instances all stand on the plate the send's plate file named, when it named one and some do."""
    plate = _JOB_HINT.get("plate")
    if not plate or not fits:
        return fits
    number, count = plate
    there = [(m, g) for m, g in fits if all(plate_of(instances[n]["box"], bed, count) == number for n in g)]
    if there and len(there) < len(fits):
        _MATCH_LOG["plate"] = f"the send's plate file says plate {number} of {count}: " + ", ".join(str([n + 1 for n in g]) for _, g in there[:6])
    return there or fits


def find_group(instances, bed, target):
    """Which instances are the print: (group, approximate, closest). The tightest strict fit wins (among near-equal fits, the one
    the sent job's name points to); failing that the tightest loose one (approximate); closest is (miss, dims, group) of the nearest in
    size, whether it fits or not."""
    fits, closest = {False: [], True: []}, None
    groups = _candidate_groups(instances, bed, target)
    _MATCH_LOG["tried"] = len(groups)
    for group in groups:
        dims = _dims(_union([instances[n]["box"] for n in group]))
        strict, loose = _miss(dims, target), _miss(dims, target, True)
        if closest is None or strict < closest[0] - 1e-9:
            closest = (strict, dims, group)
        for key, miss in ((False, strict), (True, loose)):
            if miss <= 1.0:
                fits[key].append((miss, group))
    _MATCH_LOG["plate"] = ""
    for key in (False, True):
        if fits[key]:
            chosen = _choose(instances, _on_sent_plate(instances, fits[key], bed), bed, target)[1]
            if _MATCH_LOG["plate"]:
                _MATCH_LOG["alike"] = "; " + _MATCH_LOG["plate"] + _MATCH_LOG["alike"]
            return chosen, key, closest
    return None, False, closest


ALTS_MAX = 24                       # other sizes the shell may have, as many as the tab sends (see targetAlternatives in the tab)


def parse_alts(raw):
    """The alternative sizes the tab sent ('the shell without a separate piece'), the well formed ones."""
    out = []
    for a in (raw if isinstance(raw, list) else [])[:ALTS_MAX]:
        try:
            alt = {"dims": [float(v) for v in a["dims"]], "center": [float(v) for v in a["center"]], "top": float(a["top"]),
                   "line": float(a.get("line", 0.45)), "note": str(a.get("note", ""))[:300]}
            for field in ("bottom", "wall"):
                if a.get(field) is not None:
                    alt[field] = float(a[field])
            if len(alt["dims"]) == 3 and len(alt["center"]) == 2 and all(math.isfinite(v) for v in alt["dims"] + alt["center"] + [alt["top"], alt["line"], alt.get("bottom", 0.0), alt.get("wall", 0.0)]):
                out.append(alt)
        except Exception:
            continue
    return out


def find_group_alt(instances, bed, target, alts=None):
    """find_group, and when the print's shell as a whole fits nothing, the same with each of the alternative sizes (the shell
    without a prime tower or another piece printed apart from the model, which would stretch it). -> (group, approximate, closest,
    used): `used` is the target that fitted, the print's own or one of the alternatives. Exact fits come before approximate ones,
    then the tighter. `closest` is always the nearest to the print's own."""
    group, approx, closest = find_group(instances, bed, target)
    if group is not None or not alts:
        return group, approx, closest, target
    tried = _MATCH_LOG.get("tried", 0)
    pick = None
    for alt in alts:
        g, ap, _ = find_group(instances, bed, alt)
        if g is None:
            continue
        key = (ap, _miss(_dims(_union([instances[n]["box"] for n in g])), alt, ap))
        if pick is None or key < pick[0]:
            pick = (key, g, ap, alt)
    _MATCH_LOG["tried"] = tried
    if pick is not None:
        return pick[1], pick[2], closest, pick[3]
    return None, False, closest, target


def mesh_of(instances, group, target, how, started, approx=False):
    verts, tris, fit = _fit(instances, group, target, scale=not approx)
    if fit:
        _MATCH_LOG["lines"].append(fit)
    return {"verts": verts, "tris": tris, "parts": sum(len(instances[n]["parts"]) for n in group), "how": how,
            "ms": int((time.time() - started) * 1000), "approx": approx,
            "name": ", ".join(sorted({instances[n]["name"] for n in group if instances[n]["name"]}))[:80]}


def _not_it(closest, instances, target):
    dims, group = closest[1], closest[2]
    names = ", ".join(sorted({instances[n]["name"] for n in group if instances[n]["name"]}))[:40]
    return (f"The model open in OrcaSlicer ({_fmt(dims)} mm{', ' + names if names else ''}) is not the one in this print "
            f"(about {_fmt(_want_dims(target))} mm). Open that project to see its shadow.")


def build_model_mesh(model, target, bed=None, np=None, sink=None, trust_native=True, alts=None):
    """What the tab asked for: ({'verts', 'tris', 'parts', 'how', 'approx'}, None) or (None, reason). `target` is the loaded
    print: dims (X, Y, Z of its shell), center (X, Y), top (Z) and line (width). `alts` are other sizes the shell may have (without
    a separate piece), tried when the shell as a whole fits nothing. `sink`, a dict, gets the instances that were the print
    ('order', 'instances', 'approx') that were found, for the caller to save."""
    started = time.time()
    how = "numpy" if np is not None else "python"
    _MATCH_LOG["ties"] = {}
    try:
        project = Project(model, np, trust_native)
        if project.triangles == 0:
            return None, "OrcaSlicer has no model open."
        loose, closest = None, None
        orders = _ROTATION_ORDERS if np is None and _any_rotation(model) else _ROTATION_ORDERS[:1]
        for order in orders:
            instances = project.scan(order)
            group, approx, near, used = find_group_alt(instances, bed, target, alts)
            if closest is None or near[0] < closest[0][0]:
                closest = (near, instances, order)
            if group is not None and not approx:
                return _take(project, instances, group, order, target, bed, how, started, False, sink, model, np, trust_native, used, alts)
            if group is not None and loose is None:
                loose = (instances, group, order, used)
        if loose is not None:
            return _take(project, loose[0], loose[1], loose[2], target, bed, how, started, True, sink, model, np, trust_native, loose[3], alts)
        near, instances, order = closest
        _log_match(target, bed, instances, order, f"nothing fits: the closest set is instance(s) {[n + 1 for n in near[2]][:20]}, {_fmt(near[1])} mm, "
                   f"{near[0]:.1f}x the difference allowed; {_MATCH_LOG.get('tried', 0)} sets were tried", "the open project", alts)
        return None, _not_it(near, instances, target)
    except ReadTooLong:
        _log_match(target, bed, [], "", f"gave up: reading the project took more than {READ_BUDGET_S:.0f} s", "the open project")
        return None, (f"Reading the project took more than {READ_BUDGET_S:.0f} s, so the shadow was skipped (OrcaSlicer is kept waiting while it is read). "
                      "A project with fewer or lighter objects reads faster.")


def _take(project, instances, group, order, target, bed, how, started, approx, sink, model, np, trust_native, used=None, alts=None):
    """The instances found to be the print: read their triangles and make the mesh. A box that OrcaSlicer reported and the triangles
    do not bear out sends the whole thing round again without trusting the reported boxes. `used` is the size that fitted (the
    print's own, `target`, or one of the alternatives)."""
    used = used or target
    group = _by_outline(project, instances, group, used)         # several sets fitted about as well: the one with the print's first layer
    count, lighter = project.group_triangles(instances, group), ""
    if count > MODEL_MAX_TRIANGLES:                              # too many to draw: thin the meshes (copies of one are read once), if that is within reach
        after = project.simplify(instances, group, MODEL_MAX_TRIANGLES)
        if after is None:
            _log_match(target, bed, instances, order, f"fits: instances {[n + 1 for n in group]}, but {count:,} triangles are too many", "the open project")
            return None, f"The model has {count:,} triangles, which is too many to draw as a shadow."
        lighter = (f"; thinned for the shadow: {count:,} triangles drawn as {after:,} ({project.simplified['meshes']} different mesh(es) read and thinned "
                   f"for {project.simplified['of']} part(s))")
        count = after
    project.realize(instances, group)
    if trust_native and project.native_used and not project.agrees(instances, group):
        return build_model_mesh(model, target, bed, np, sink, trust_native=False, alts=alts)
    if approx and count <= OUTLINE_TRIANGLES:                    # close in size is not enough: a part of another shape can be about as big
        score = _outline_score_of(instances, group, used)
        if score is not None and score < OUTLINE_MIN:
            _log_match(target, bed, instances, order, f"close in size, but not this print's shape: instances {[n + 1 for n in group]}; their first layer "
                       f"looks {score:.2f} like the print's (1 is the same), so they are not used", "the open project", alts if used is not target else None)
            return None, ("The project open in OrcaSlicer has a part close in size to this print, but it is not this print's shape "
                          f"(its first layer is {score:.2f} like the print's, 1 is the same), so it is not drawn as the shadow. "
                          "Open the project this print was sliced from and the shadow finds it.")
    note = ("fits within a few mm only" if approx else "fits exactly") + (f" (taking the shell {used['note']})" if used is not target and used.get("note") else "") + f": instances {[n + 1 for n in group]}; read {count:,} triangle(s) of {project.triangles:,}" + lighter + ("; boxes as OrcaSlicer reports them" if project.native_used and trust_native else "; boxes from the triangles") + _MATCH_LOG.get("alike", "")
    _log_match(target, bed, instances, order, note, "the open project", alts if used is not target else None)
    if sink is not None:
        sink.update(order=order, instances=[instances[n] for n in group], approx=approx)
    return mesh_of(instances, group, used, how, started, approx), None


_NUMPY = {}


def _numpy():
    """numpy if it is installed (it is not part of OrcaSlicer's Python), else None."""
    if "np" not in _NUMPY:
        try:
            import numpy
            _NUMPY["np"] = numpy
        except Exception:
            _NUMPY["np"] = None
    return _NUMPY["np"]


def encode_model(result):
    """The mesh as bytes (float32 xyz, then uint32 vertex indices), little endian, in base64."""
    verts, tris = array("f", result["verts"]), array("I", result["tris"])
    if sys.byteorder != "little":
        verts.byteswap(), tris.byteswap()
    return base64.b64encode(verts.tobytes() + tris.tobytes()).decode("ascii")


# ---- the model, saved with the slice ----------------------------------------------------------------------------------
# A print can run for hours while another project is opened, so the parts the shadow is made from are kept beside the G-code of
# the slice (.captures/<id>.model), the way the G-code is. What is saved is the project as it was (every printed part of every
# instance, in the project's frame, with its box); the print's own size then picks the right ones, as it does for a live project.
MODEL_MAGIC = b"RGPM1\n"


def model_path(cid):
    return os.path.join(CAPTURE_DIR, cid + ".model")


def _clean_cid(value):
    return re.sub(r"[^0-9A-Za-z_-]", "", str(value or ""))[:40]


def _le(values):
    """An array's bytes, little endian whatever the machine."""
    if sys.byteorder != "little":
        values = array(values.typecode, values)
        values.byteswap()
    return values.tobytes()


def save_project(cid, order, instances, source):
    """Keep a project's parts with a capture. True when written. Never raises: a shadow is not worth a failed slice."""
    cid = _clean_cid(cid)
    if not cid or not instances:
        return False
    try:
        head = json.dumps({"order": order, "source": source, "saved": time.time(),
                           "instances": [{"name": i["name"], "box": i["box"], "object": i.get("object", 0), "instance": i.get("instance", 0),
                                          "parts": [[len(v) // 3, len(t) // 3] for v, t in i["parts"]]} for i in instances]}).encode("utf-8")
        os.makedirs(CAPTURE_DIR, exist_ok=True)
        path = model_path(cid)
        with open(path + ".part", "wb") as out:
            out.write(MODEL_MAGIC + struct.pack("<I", len(head)) + head)
            for inst in instances:
                for v, t in inst["parts"]:
                    out.write(_le(array("f", v)))
                    out.write(_le(array("I", t)))
        os.replace(path + ".part", path)
        return True
    except Exception:
        return False


def load_project(cid):
    """The parts saved with a capture: {'order', 'source', 'instances'} (instances as _model_instances gives them), or None when
    nothing is saved or what is there is damaged."""
    cid = _clean_cid(cid)
    if not cid:
        return None
    try:
        with open(model_path(cid), "rb") as handle:
            data = handle.read()
        if not data.startswith(MODEL_MAGIC):
            return None
        start = len(MODEL_MAGIC) + 4
        (size,) = struct.unpack_from("<I", data, len(MODEL_MAGIC))
        head = json.loads(data[start:start + size].decode("utf-8"))
        pos, instances = start + size, []
        for spec in head["instances"]:
            parts = []
            for nv, nt in spec["parts"]:
                v, t = array("f"), array("I")
                v.frombytes(data[pos:pos + nv * 12])
                pos += nv * 12
                t.frombytes(data[pos:pos + nt * 12])
                pos += nt * 12
                if sys.byteorder != "little":
                    v.byteswap(), t.byteswap()
                if len(v) != nv * 3 or len(t) != nt * 3 or (len(t) and max(t) >= nv):
                    return None
                parts.append((v, t))
            instances.append({"object": spec.get("object", 0), "instance": spec.get("instance", 0), "parts": parts,
                              "box": spec["box"], "name": str(spec.get("name", ""))})
        if pos != len(data) or not instances:
            return None
        return {"order": head.get("order", "zyx"), "source": head.get("source", ""), "instances": instances}
    except Exception:
        return None


def _read_with_fallback(model, target, bed, sink, alts=None):
    """build_model_mesh with numpy if there is any, the plain way if that does not work out."""
    np = _numpy()
    try:
        return build_model_mesh(model, target, bed, np, sink, alts=alts)
    except Exception:
        if np is None:
            raise
        sink.clear()
        return build_model_mesh(model, target, bed, None, sink, alts=alts)


INHERIT_MAX = 8                 # how many other slices' saved models are tried


def inherit_project(cid, target, bed, alts, started):
    """Neither this slice's own saved model nor the project open in OrcaSlicer is this print, but the model saved with an earlier slice
    may be: the same plate sliced again, or a plate file exported from it and sent from there (its G-code is a slice of its own, which
    leaves the earlier slice and its model alone). Only an exact fit is taken, and it is then kept with this slice too.
    -> the mesh as model_for gives it, or None."""
    tried = 0
    for meta in list_captures():                         # newest first
        sib = _clean_cid(meta.get("id"))
        if not sib or sib == cid or not os.path.isfile(model_path(sib)):
            continue
        tried += 1
        if tried > INHERIT_MAX:
            break
        kept = load_project(sib)
        if kept is None:
            continue
        group, approx, _, used = find_group_alt(kept["instances"], bed, target, alts)
        if group is None or approx:
            continue
        group = _by_outline(_SavedParts, kept["instances"], group, used)
        try:                                               # a model of the right size can still be another part: its first layer has to be the print's
            outline = _print_outline()
            score = _group_outline_score(kept["instances"], group, target, *outline) if outline else None
        except Exception:
            score = None
        if score is not None and score < OUTLINE_BORROW:
            _MATCH_LOG["borrow"] = _MATCH_LOG.get("borrow", "") + f" the copy saved with slice {sib} is the print's size but its first layer is not the print's ({score:.2f}), so it is not used;"
            continue
        _log_match(target, bed, kept["instances"], kept["order"], f"fits exactly: instances {[n + 1 for n in group]}"
                   + (f" (taking the shell {used['note']})" if used is not target and used.get("note") else "")
                   + (f"; its first layer is the print's ({score:.2f})" if score is not None else ""),
                   f"the copy saved with the earlier slice {sib}")
        save_project(cid, kept["order"], [kept["instances"][n] for n in group], "from " + sib)
        result = mesh_of(kept["instances"], group, used, "saved", started)
        result["saved"] = True
        return result
    return None


def _capture_of(cid):
    cid = _clean_cid(cid)
    return next((m for m in list_captures() if _clean_cid(m.get("id")) == cid), None) if cid else None


def job_hint(cid, meta=None):
    """The name of the job that sent this slice to a printer (it holds the plate's name), '' if it is not known."""
    for mark in reversed((meta or _capture_of(cid) or {}).get("sent") or []):
        if mark.get("job"):
            return str(mark["job"])
    return ""


def model_for(cid, target, bed, get_model, alts=None, hint=None):
    """_model_for, told the name of the job that sent the print (`hint`; by default the one saved with the slice), which tells apart parts of
    one size."""
    meta = _capture_of(cid)
    _JOB_HINT["text"], _JOB_HINT["gcode"], _MATCH_LOG["alike"], _MATCH_LOG["borrow"] = (job_hint(cid, meta) if hint is None else str(hint))[:200], (meta or {}).get("path") or "", "", ""
    _MATCH_LOG["ties"], _MATCH_LOG["prior"] = {}, ""
    _JOB_HINT["plate"] = _sent_plate(meta)
    try:
        result, reason = _model_for(cid, target, bed, get_model, alts)
        if _MATCH_LOG["prior"]:                          # what was passed over on the way (the match log itself is the last attempt's)
            _MATCH_LOG["lines"].append("before that:" + _MATCH_LOG["prior"].rstrip(";"))
        if _MATCH_LOG["borrow"]:
            _MATCH_LOG["lines"].append("models saved with other slices:" + _MATCH_LOG["borrow"].rstrip(";"))
            if result is None and reason:
                reason += " (A model saved with another slice was the right size but not this part, so it was not used.)"
        return result, reason
    finally:
        _JOB_HINT["text"] = _JOB_HINT["gcode"] = ""
        _JOB_HINT["plate"] = None


def _sent_copy(cid, target, bed, alts, started):
    """The copy of the project kept when this slice was sent (see save_model_now), if it holds this print: the exact fit, with the print's
    first layer. It is then kept as the slice's own model. -> the mesh as model_for gives it, or None."""
    for mark in reversed((_capture_of(cid) or {}).get("sent") or []):
        sid = _clean_cid(mark.get("model"))
        kept = load_project(sid) if sid else None
        if kept is None:
            continue
        group, approx, _, used = find_group_alt(kept["instances"], bed, target, alts)
        if group is None or approx:
            _MATCH_LOG["prior"] = _MATCH_LOG.get("prior", "") + " the project kept when this slice was sent does not hold this print;"
            continue
        group = _by_outline(_SavedParts, kept["instances"], group, used)
        score = _outline_score_of(kept["instances"], group, used)
        if score is not None and score < OUTLINE_MIN:
            _MATCH_LOG["prior"] = _MATCH_LOG.get("prior", "") + f" the project kept when this slice was sent has a part the print's size but its first layer is not the print's ({score:.2f}), so it is not used;"
            continue
        _log_match(target, bed, kept["instances"], kept["order"], f"fits exactly: instances {[n + 1 for n in group]}"
                   + (f" (taking the shell {used['note']})" if used is not target and used.get("note") else "")
                   + (f"; its first layer is the print's ({score:.2f})" if score is not None else ""), "the copy of the project kept when this slice was sent")
        save_project(cid, kept["order"], [kept["instances"][n] for n in group], "sent")
        result = mesh_of(kept["instances"], group, used, "saved", started)
        result["saved"] = True
        return result
    return None


def _model_for(cid, target, bed, get_model, alts=None):
    """The mesh of a print: from the copy saved with its slice if there is one that fits, else from the project open in
    OrcaSlicer (which is then saved with the slice, so it stays after another project is opened). `get_model()` gives the host's
    Model. -> (result or None, reason); result['saved'] says whether it came from the saved copy."""
    started = time.time()
    cid = _clean_cid(cid)
    kept = load_project(cid) if cid else None
    approx_saved = None
    if kept is not None:
        group, approx, near, used = find_group_alt(kept["instances"], bed, target, alts)
        if group is not None and not approx:
            group = _by_outline(_SavedParts, kept["instances"], group, used)
            _log_match(target, bed, kept["instances"], kept["order"], f"fits exactly: instances {[n + 1 for n in group]}"
                       + (f" (taking the shell {used['note']})" if used is not target and used.get("note") else "") + _MATCH_LOG.get("alike", ""),
                       "the copy saved with the slice")
            result = mesh_of(kept["instances"], group, used, "saved", started)
            result["saved"] = True
            return result, None
        _log_match(target, bed, kept["instances"], kept["order"], "the saved copy does not fit this print", "the copy saved with the slice", alts)
        if group is not None:
            approx_saved = (kept["instances"], group, used)
    sent = _sent_copy(cid, target, bed, alts, started) if cid else None      # what the slice was sent from beats a guess at the open project
    if sent is not None:
        return sent, None
    replace_bad = False
    if approx_saved is not None:                         # a copy that is only close in size has to be this print's shape too
        score = _outline_score_of(approx_saved[0], approx_saved[1], approx_saved[2])
        if score is not None and score < OUTLINE_MIN:
            _MATCH_LOG["prior"] = _MATCH_LOG.get("prior", "") + f" the copy saved with this slice is close in size but its first layer is not the print's ({score:.2f}), so it is not used;"
            approx_saved, replace_bad = None, True
    sink = {}
    try:
        result, reason = _read_with_fallback(get_model(), target, bed, sink, alts)
    except Exception as exc:
        result, reason = None, f"OrcaSlicer would not give the model ({type(exc).__name__}: {str(exc)[:120]})."
    if (result is None or result["approx"]) and cid and any(_clean_cid(m.get("id")) == cid for m in list_captures()):
        inherited = inherit_project(cid, target, bed, alts, started)
        if inherited is not None:
            return inherited, None
    if result is not None and (not result["approx"] or approx_saved is None):
        result["saved"] = False
        if cid and sink.get("instances"):
            if not result["approx"]:
                save_project(cid, sink["order"], sink["instances"], "matched")
            elif kept is None or replace_bad:   # only close in size: kept all the same when there is nothing else, and replaced by an exact one later
                save_project(cid, sink["order"], sink["instances"], "approx")
        return result, None
    if approx_saved is not None:
        result = mesh_of(approx_saved[0], approx_saved[1], approx_saved[2], "saved", started, True)
        result["saved"] = True
        return result, None
    if reason and cid:
        if reason.startswith("OrcaSlicer has no model open."):
            reason = ("OrcaSlicer has no project open, and no model was saved with this slice. Open the project it was sliced from, "
                      "then switch the shadow off and on: the model is kept with the slice from then on.")
        else:
            reason += " No model was saved with this slice: the tab keeps one the first time its shadow is on while the project is open."
    return None, reason



_TIMES = {}                      # message -> [how many, total ms, slowest ms]: what the tab made OrcaSlicer's UI thread do
_SLOW = []                       # the latest slow ones: (clock time, message, ms)
_SLOW_MS = 100.0
_SENT_LOG = {"line": "", "time": 0.0}      # what happened to the project the last time a print was sent


def _note_time(cmd, ms):
    row = _TIMES.setdefault(str(cmd)[:30], [0, 0.0, 0.0])
    row[0] += 1
    row[1] += ms
    row[2] = max(row[2], ms)
    if ms >= _SLOW_MS:
        _SLOW.append((time.time(), str(cmd)[:30], ms))
        del _SLOW[:-12]


class PlaybackPage(orca.pages.PagesPluginCapabilityBase):
    def __init__(self):
        super().__init__()
        threading.Thread(target=tidy_captures, daemon=True, name="playback-tidy").start()
        self.lock = threading.Lock()
        self.transfer_id = 0
        self.transfer_url, self.transfer_last = "", None             # the G-code the tab is reading from the local server, and how to send it again
        self.gcode_ways = {"server": 0, "unread": 0, "messages": 0, "why": ""}    # how the G-code reached the tab (diagnostics)
        self.slice_done_at = 0.0
        self.loading = False
        self.feed = None
        self.camera = None
        self.tab = {"away": False, "since": time.time(), "why": "", "log": []}       # is the tab in view? (the page says)
        self.recorders, self.bg_lock, self.bg_stop, self.bg_thread = {}, threading.RLock(), threading.Event(), None
        self.feed_pid, self.fg_learning, self.bg_state = "", False, "not started"
        self.live_key, self.live_claimed = "", 0.0        # the printer this window follows live, as claimed in FEED_DIR (see feed_claim)
        self.camera_at, self.cam_rested = 0.0, False      # when the camera was started; stopped because the printer is not printing
        self.woke_seen = {}                               # printer key -> the send (feed_woken) its feeds here were woken for
        global _PAGE
        _PAGE = self

    def get_name(self):
        return TAB_NAME

    def get_icon(self):
        return tab_icon_path()

    def get_ui(self):
        return page_html()

    def on_load(self):
        global _PAGE
        _PAGE = self
        use_storage()                     # (again, in case OrcaSlicer could not say when the plugin loaded)
        self.bg_begin()

    def on_unload(self):
        global _PAGE
        self.bg_end()
        self.live_stop()
        self.camera_stop()
        self.tab_state(True, "unloaded")
        stop_camera_hub()
        if _PAGE is self:
            _PAGE = None

    def get_default_config(self):
        return {"prefs": dict(DEFAULT_PREFS)}

    # ---- helpers ------------------------------------------------------------
    def post(self, payload):
        try:
            self.post_message(payload)
        except Exception:
            pass

    def stored_config(self):
        """The tab's saved settings (JSON text), carried over from its earlier name the first time (carry_over)."""
        if not getattr(self, "carry_checked", False):
            self.carry_checked = True
            self.carry_over()
        return self.get_config()

    def carry_over(self):
        """Once: a tab with no printers saved under its name takes the settings saved under its earlier name, so a rename
        keeps the printers and preferences. Never when it already has printers, or has carried them over before."""
        try:
            cfg = json.loads(self.get_config() or "{}")
            if not isinstance(cfg, dict) or LIVE_KEY in cfg or CARRIED_KEY in cfg:
                return
            name, old = old_tab_settings()
            if old is None:
                return
            new = dict(old)
            new[CARRIED_KEY] = name
            self.save_config(json.dumps(new))
        except Exception:
            pass

    def prefs(self):
        try:
            cfg = json.loads(self.stored_config() or "{}")
        except Exception:
            cfg = {}
        out = dict(DEFAULT_PREFS)
        stored = cfg.get("prefs") if isinstance(cfg, dict) else None
        if isinstance(stored, dict):
            for key, value in stored.items():
                if key in DEFAULT_PREFS and isinstance(value, type(DEFAULT_PREFS[key])):
                    out[key] = value
                elif key == "speed" and isinstance(value, (int, float)) and not isinstance(value, bool):
                    out[key] = value
                elif key in EXTRA_PREFS and _extra_pref_ok(key, value):
                    out[key] = value
        return out

    def config_dict(self):
        try:
            cfg = json.loads(self.stored_config() or "{}")
        except Exception:
            cfg = {}
        return cfg if isinstance(cfg, dict) else {}

    def save_config_part(self, key, value):
        """Update one key of the capability config and keep the others (prefs and printer settings
        live side by side)."""
        cfg = self.config_dict()
        cfg[key] = value
        self.save_config(json.dumps(cfg))

    # ---- live ---------------------------------------------------------------
    def live_settings(self):
        printers, active = printers_of(self.config_dict().get(LIVE_KEY))
        cfg = next((p for p in printers if p["id"] == active), {})
        return {"cmd": "live_settings", "host": cfg.get("host", ""), "serial": cfg.get("serial", ""),
                "has_code": bool(cfg.get("code")), "running": bool(self.feed and self.feed.is_alive()),
                "id": active, "name": cfg.get("name", ""),
                "printers": [{"id": p["id"], "name": p["name"], "host": p["host"], "serial": p["serial"], "has_code": bool(p["code"])} for p in printers]}

    def _save_printers(self, printers, active):
        self.save_config_part(LIVE_KEY, {"printers": printers, "active": active})

    def live_select(self, msg):
        """Another printer for Live and the camera: what runs for the old one stops (the page starts it again for the new one)."""
        printers, active = printers_of(self.config_dict().get(LIVE_KEY))
        want = str(msg.get("id") or "")
        if any(p["id"] == want for p in printers) and want != active:
            self.live_stop()
            self.camera_stop()
            self._save_printers(printers, want)
        threading.Thread(target=self.bg_sync, daemon=True, name="playback-rec-sync").start()
        self.post(self.live_settings())

    def live_remove(self, msg):
        printers, active = printers_of(self.config_dict().get(LIVE_KEY))
        want = str(msg.get("id") or "")
        if any(p["id"] == want for p in printers):
            if want == active:
                self.live_stop()
                self.camera_stop()
            printers = [p for p in printers if p["id"] != want]
            self._save_printers(printers, active if active != want else (printers[0]["id"] if printers else ""))
        threading.Thread(target=self.bg_sync, daemon=True, name="playback-rec-sync").start()
        self.post(self.live_settings())

    def live_save(self, msg):
        """Save a printer's settings: the one `id` names, a new one when `id` is "new" (or none is saved yet), else the active one."""
        printers, active = printers_of(self.config_dict().get(LIVE_KEY))
        want = str(msg.get("id") or "") or active
        old = next((p for p in printers if p["id"] == want), None) if want != "new" else None
        if old is None and want != "new" and printers:
            old = next(p for p in printers if p["id"] == active)
        old = old or {}
        host = str(msg.get("host") or "").strip()
        serial = str(msg.get("serial") or "").strip()
        code = str(msg.get("code") or "").strip() or old.get("code", "")
        if not _HOST_RE.match(host):
            self.post({"cmd": "live_error", "message": "Enter the printer's IP address (for example 192.168.1.50)."})
            return
        if not _SERIAL_RE.match(serial):
            self.post({"cmd": "live_error", "message": "The serial number is letters and digits only (find it on the printer's screen)."})
            return
        if not (4 <= len(code) <= 64):
            self.post({"cmd": "live_error", "message": "Enter the printer's access code (Settings → LAN on the printer)."})
            return
        name = str(msg.get("name") or "").strip() or old.get("name") or ""
        if name and not _NAME_RE.match(name):
            self.post({"cmd": "live_error", "message": "Give the printer a short name (up to 40 characters)."})
            return
        if old.get("id"):
            pid = old["id"]
        else:
            if len(printers) >= PRINTERS_MAX:
                self.post({"cmd": "live_error", "message": f"Up to {PRINTERS_MAX} printers can be saved: remove one first."})
                return
            used = {int(p["id"][1:]) for p in printers}
            pid = "p" + str(next(n for n in range(1, PRINTERS_MAX + 2) if n not in used))
        entry = {"id": pid, "name": name or f"Printer {pid[1:]}", "host": host, "serial": serial, "code": code}
        printers = [entry if p["id"] == pid else p for p in printers] if any(p["id"] == pid for p in printers) else printers + [entry]
        if pid != active:
            self.live_stop()
            self.camera_stop()
        self._save_printers(printers, pid)
        threading.Thread(target=self.bg_sync, daemon=True, name="playback-rec-sync").start()
        self.post(self.live_settings())

    def live_start(self, debug=False):
        cfg = active_printer(self.config_dict().get(LIVE_KEY))
        if not (isinstance(cfg, dict) and cfg.get("host") and cfg.get("serial") and cfg.get("code")):
            self.post(dict(self.live_settings(), need=True))
            return
        self.live_stop()
        self.feed_pid = str(cfg.get("id") or "")
        self.feed = LiveFeed(cfg, self._live_post)
        self.feed.debug = bool(debug)
        self.feed.start()
        self.bg_sync()                         # (the printer's own recording feed stops: the tab's feed records it)

    def live_stop(self):
        feed, self.feed = self.feed, None
        if feed is not None:
            feed.stop()
            self.bg_sync()

    def camera_rest(self, msg=None):
        """The camera while the printer the tab follows is not printing (the Live feed rests): stopped once it has run CAMERA_IDLE_S
        (a camera turned on to look at an idle printer runs that long), and started again when the printer prints."""
        link = (msg or {}).get("link") if msg is not None else ("resting" if self.feed is not None and self.feed.resting else "")
        if link == "resting" and self.camera is not None and time.time() - getattr(self, "camera_at", 0.0) >= CAMERA_IDLE_S:
            self.camera_stop()
            self.cam_rested = True
            self.post({"cmd": "camera_status", "link": "resting"})
        elif link == "online" and getattr(self, "cam_rested", False) and not self.tab["away"]:
            self.camera_start()

    def _live_post(self, msg):
        """The tab's Live feed: to the page, and to the printer's recorder (marked when the tab learns from it itself, so it is not learned twice)."""
        rec = getattr(self, "recorders", {}).get(getattr(self, "feed_pid", ""))
        if rec is not None and isinstance(msg, dict) and msg.get("cmd") == "live_status":
            try:
                rec.link = "tab"
                at = rec.note(msg, fg=self.fg_learning)
                if at:
                    msg = dict(msg, rec_at=int(at * 1000))
            except Exception:
                pass
        self.post(msg)
        if isinstance(msg, dict) and msg.get("cmd") == "live_status" and msg.get("link") in ("resting", "online") and (msg.get("link") == "resting" or getattr(self, "cam_rested", False)):
            try:
                self.camera_rest(msg)
            except Exception:
                pass

    # ---- background learning ------------------------------------------------
    def bg_begin(self):
        if self.bg_thread is None or not self.bg_thread.is_alive():
            self.bg_stop.clear()
            self.bg_thread = threading.Thread(target=self._bg_loop, daemon=True, name="playback-rec")
            self.bg_thread.start()

    def bg_end(self):
        self.bg_stop.set()
        with self.bg_lock:
            recs, self.recorders = self.recorders, {}
            if self.live_key:
                feed_unclaim(self.live_key)
                self.live_key = ""
        for rec in recs.values():
            rec.close()

    def _bg_loop(self):
        if self.bg_stop.wait(BG_FIRST_S):
            return
        full = 0.0
        while not self.bg_stop.is_set():
            try:
                if time.time() >= full:                    # the settings (they come from OrcaSlicer: not read more often than this)
                    self.bg_sync()
                    full = time.time() + BG_EVERY_S
                else:                                      # the other OrcaSlicer windows' claims (a folder listing: cheap)
                    self.feeds_tick()
            except Exception as exc:
                self.bg_state = f"failed: {type(exc).__name__}: {str(exc)[:100]}"
            self.bg_stop.wait(min(FEED_CHECK_S, BG_EVERY_S))

    def _following(self):
        return self.feed_pid if self.feed is not None and self.feed.is_alive() else ""

    def _feed_roles(self, following):
        """Each recorder against the other OrcaSlicer windows' claims, and this window's own Live feed claimed (call with bg_lock)."""
        for pid, rec in self.recorders.items():
            others = feed_others(rec.fkey, rec.feeds, rec.me)
            rec.take_role(feed_role(pid == following, rec.feed is not None and rec.feed.is_alive(), others, rec.me), others)
        # the Live feed of a printer that has no recorder here (background learning off) is claimed too, so that other copies let go of it
        key = feed_key(self.feed.cfg) if following and self.feed is not None else ""
        mine = {rec.fkey for rec in self.recorders.values()}
        if self.live_key and self.live_key != key and self.live_key not in mine:
            feed_unclaim(self.live_key)
        if key and key not in mine and (key != self.live_key or time.time() - self.live_claimed > FEED_RENEW_S):
            feed_claim(key, "live")
            self.live_claimed = time.time()
        self.live_key = key

    def feeds_tick(self):
        with self.bg_lock:
            if not self.bg_stop.is_set():
                self._feed_roles(self._following())
                self._wakes()
        try:
            self.camera_rest()
        except Exception:
            pass

    def _feeds_to(self, key):
        """This window's feeds to the printer: the tab's Live feed and the printer's recorder's own."""
        feeds = [r.feed for r in list(self.recorders.values()) if r.fkey == key and r.feed is not None]     # (no lock: also from the UI thread)
        if self.feed is not None and feed_key(self.feed.cfg) == key:
            feeds.append(self.feed)
        return feeds

    def wake_printer(self, dev):
        """A print was just sent to the printer (its serial): this window's feeds to it connect now, and the other windows' at their next look."""
        key = feed_key({"serial": dev})
        if not dev or key == "x":
            return
        feed_wake(key)
        self.woke_seen[key] = feed_woken(key)
        for feed in self._feeds_to(key):
            feed.wake()

    def _wakes(self):
        """Prints sent from another OrcaSlicer window: the feeds here to that printer wake too (call with bg_lock)."""
        keys = {r.fkey for r in self.recorders.values()} | ({feed_key(self.feed.cfg)} if self.feed is not None else set())
        for key in keys:
            at = feed_woken(key)
            if at and at != self.woke_seen.get(key):
                first = key not in self.woke_seen
                self.woke_seen[key] = at
                if first and time.time() - at > REST_WAKE_HOLD_S:
                    continue                        # (an old send, from before this window looked)
                for feed in self._feeds_to(key):
                    feed.wake(hold=max(0.0, REST_WAKE_HOLD_S - (time.time() - at)))

    def bg_on(self, prefs=None):
        prefs = prefs or self.prefs()
        return prefs.get("learn", True) is not False and prefs.get("learnBackground", True) is not False

    def bg_sync(self):
        """Recorders for the saved printers, as the settings say: one each while background learning is on, none when it is off. The
        printer the tab follows live records from the tab's feed; the others have a feed of their own."""
        with self.bg_lock:
            if self.bg_stop.is_set():
                return
            on = self.bg_on()
            printers, _ = printers_of(self.config_dict().get(LIVE_KEY))
            want = {p["id"]: p for p in printers if on and p.get("host") and p.get("serial") and p.get("code")}
            for pid in list(self.recorders):
                if pid not in want or self.recorders[pid].key != _rec_key(want[pid]):
                    self.recorders.pop(pid).close()
            for pid, cfg in want.items():
                if pid not in self.recorders:
                    self.recorders[pid] = Recorder(cfg)
            self._feed_roles(self._following())
            self.bg_state = ("on" if on else "off (the option is off)") + f", {len(self.recorders)} printer(s)"

    def rec_next(self):
        """The next finished recording for the tab to learn from: its rows and its G-code, at addresses on the local server."""
        try:
            if not self.bg_on():
                self.post({"cmd": "rec_none", "why": "off"})
                return
            open_n = 0
            for meta in list_recordings():
                if not meta.get("end"):
                    open_n += 1
                    continue
                if meta.get("ignore"):
                    self.rec_finish(meta, "skipped", REC_IGNORED)
                    continue
                live_rows = int(meta.get("rows") or 0) - int(meta.get("fg_rows") or 0)
                if live_rows < REC_MIN_ROWS:
                    self.rec_finish(meta, "skipped", "learned live in the tab" if meta.get("fg_rows") else "too short to learn from")
                    continue
                cid = meta.get("cid")
                p = meta.get("probe") or {}
                rematch = lambda: match_recording(meta.get("serial", ""), meta.get("job", ""), int(meta.get("total") or 0), p.get("pct", -1),
                                                  p.get("remain", -1), p.get("speed", 0.0), float(meta.get("start") or 0), meta.get("file", ""))
                if not cid and meta.get("probe"):
                    cid, why = rematch()
                    meta["why"] = why
                cap = next((m for m in list_captures() if _clean_cid(m.get("id")) == cid), None) if cid else None
                got = self.fetch_for_recording(meta) if cap is None and meta.get("probe") else False
                if got is None:
                    self.post({"cmd": "rec_none", "why": "the printer's files are being read for Live; tried again later", "waiting": 1})
                    return
                if got:
                    cid, why = rematch()                 # (a print sent from Bambu Studio or the cloud: its G-code was on the printer)
                    meta["why"] = why
                    cap = next((m for m in list_captures() if _clean_cid(m.get("id")) == cid), None) if cid else None
                if cap is None or not os.path.isfile(cap.get("path") or ""):
                    self.rec_finish(meta, "skipped", meta.get("why") or ("its slice is no longer saved" if cid else "no saved slice fits it"))
                    continue
                hub = camera_hub()
                gurl, rurl = hub.share(cap["path"]), hub.share(meta["path"], "application/x-ndjson")
                if not gurl or not rurl:
                    self.post({"cmd": "rec_none", "why": "no local server (" + (hub.error or "not started") + ")", "waiting": 1})
                    return
                self.post({"cmd": "rec_item", "id": meta["printer"] + "/" + meta["id"], "printer": meta.get("printer"), "pname": meta.get("name", ""),
                           "job": meta.get("job", ""), "name": cap.get("name", ""), "cid": cid, "start": meta.get("start"), "end": meta.get("end"),
                           "task": meta.get("task", ""), "total": meta.get("total", 0), "rows": meta.get("rows", 0), "fields": list(REC_FIELDS),
                           "gcode": gurl, "reports": rurl})
                return
            self.post({"cmd": "rec_none", "why": "", "open": open_n})
        except Exception as exc:
            self.post({"cmd": "rec_none", "why": f"could not look: {str(exc)[:160]}"})

    def fetch_for_recording(self, meta):
        """A recorded print no saved slice fits (sent from Bambu Studio, Bambu Handy or Bambu's cloud: OrcaSlicer never had its G-code): read
        the printer's own copy of the job's file, as Live does. Only while the tab asks for the next recording (it is open), never in the
        background. -> True when a plate with the print's layer count was saved, None when another read from the printer kept it waiting."""
        total = int(meta.get("total") or 0)
        cfg = next((c for c in printers_of(self.config_dict().get(LIVE_KEY))[0] if c["id"] == meta.get("printer")), None)
        if cfg is None or total <= 0:
            return False
        try:
            made = fetch_from_printer(cfg, meta.get("file", ""), meta.get("job", ""), total, wait=60.0)
        except Exception as exc:
            import_note(f"a look on the printer for a recorded print failed ({type(exc).__name__}: {str(exc)[:100]})")
            return False
        if not made and _FETCH_LAST["what"] == "busy":
            return None
        if not made and _FETCH_LAST["what"] in ("missing", "unmatched", "read before"):
            meta["why"] = (meta.get("why") or "no saved slice fits it") + "; the printer has no file of it with that layer count either"
        return any(total in _layer_counts(m) for m in made)

    def rec_finish(self, meta, what, why="", rows=0):
        if what == "learned" or why == "learned live in the tab":     # (a print that taught something: kept to check the timing against)
            try:
                rec_keep(meta)
            except (OSError, ValueError, EOFError):
                pass
        rec_remove(meta)
        rec_log({"t": time.time(), "printer": meta.get("printer"), "job": str(meta.get("job") or "")[:80], "start": meta.get("start"),
                 "what": what, "why": str(why or "")[:160], "rows": int(rows or 0)})

    def rec_done(self, msg):
        rid = str(msg.get("id") or "")
        meta = next((m for m in list_recordings() if f"{m.get('printer')}/{m.get('id')}" == rid), None)
        if meta is not None:
            self.rec_finish(meta, "learned" if msg.get("ok") else "skipped", msg.get("why") or "", msg.get("rows") or 0)
        for url in (msg.get("gcode"), msg.get("reports")):
            if _CAMERA_HUB["hub"] is not None and url:
                _CAMERA_HUB["hub"].unshare(url)

    def tab_state(self, away, why=""):
        """The page says whether the tab is in view. Out of view nothing of this plugin runs: the printer feeds are shut down (the
        page starts them again when it is back) and nothing is posted to the page."""
        was = self.tab["away"]
        self.tab.update(away=bool(away), since=time.time(), why=str(why)[:30])
        if bool(away) != was or why in ("hello", "unloaded"):
            self.tab["log"].append(f"{time.strftime('%H:%M:%S')} {'away' if away else 'in view'} ({why or 'no reason given'})")
            del self.tab["log"][:-10]
        if away:
            self.live_stop()
            self.camera_stop()

    def activity(self):
        """What is running on behalf of the tab, for the diagnostics."""
        out = [f"the tab is {'OUT of view' if self.tab['away'] else 'in view'} since {time.strftime('%H:%M:%S', time.localtime(self.tab['since']))}"
               + (f" ({self.tab['why']})" if self.tab["why"] else "")]
        out.extend("  " + line for line in self.tab["log"][-6:])
        for label, feed in (("Live feed (printer status)", self.feed), ("camera feed", self.camera)):
            out.append(f"{label}: " + ("running" if feed is not None and feed.is_alive() else "not running")
                       + (f" (resting since {time.strftime('%H:%M:%S', time.localtime(feed.rest_since))}: the printer is not printing, no connection;"
                          f" {feed.looks} looks since)" if getattr(feed, "resting", False) else ""))
        if getattr(self, "cam_rested", False):
            out.append("camera: stopped while the printer is not printing (it comes back when a print starts)")
        out.append("background learning: " + getattr(self, "bg_state", "not started"))
        recs = list(getattr(self, "recorders", {}).values())
        out.extend("  " + rec.describe() for rec in recs)
        try:
            waiting = [m for m in list_recordings() if m.get("end")]
            kept = rec_kept()
            out.append("  prints kept to check the timing against: " + (", ".join(f"{p} {n}" for p, n in kept.items()) if kept else "none"))
            out.append(f"  recordings waiting for the tab: {len(waiting)}" + (", ".join(f" {m.get('printer')} \"{str(m.get('job') or '')[:40]}\"" for m in waiting[-4:]) if waiting else ""))
            for e in rec_log_read()[-6:]:
                out.append(f"  {time.strftime('%m-%d %H:%M', time.localtime(float(e.get('t') or 0)))} {e.get('printer')} \"{e.get('job', '')}\": {e.get('what')}"
                           + (f", {e.get('rows')} stretches" if e.get("rows") else "") + (f" ({e.get('why')})" if e.get("why") else ""))
        except Exception as exc:
            out.append(f"  recordings: could not be listed ({type(exc).__name__})")
        ways = getattr(self, "gcode_ways", None) or {"server": 0, "unread": 0, "messages": 0, "why": ""}
        out.append(f"G-code to the tab: {ways['server'] - ways['unread']} over the local server, {ways['messages']} over messages"
                   + (f" (last time over messages: {ways['why']})" if ways["messages"] and ways["why"] else ""))
        hub = _CAMERA_HUB["hub"]
        if hub is not None:
            out.append(f"camera stream: {'port ' + str(hub.port) if hub.srv is not None else 'not started (' + (hub.error or 'not asked') + ')'}, "
                       f"{hub.readers()} reading now, {hub.served} served, {hub.files_served} files read, " + ", ".join(f"{c.dropped} dropped" for c in hub.clients)
                       + ("; pictures over messages (" + (getattr(self.camera, "why", "") or "no stream") + ")" if self.camera is not None and self.camera.fallback else ""))
        threads = [f"{t.name}{'' if t.daemon else ' (not a daemon)'}" for t in threading.enumerate() if t is not threading.main_thread()]
        out.append("threads in this Python: " + (", ".join(sorted(threads)) or "none besides the main one"))
        return out

    def camera_start(self):
        cfg = active_printer(self.config_dict().get(LIVE_KEY))
        if not (isinstance(cfg, dict) and cfg.get("host") and cfg.get("code")):
            self.post(dict(self.live_settings(), need=True))
            return
        self.camera_stop()
        self.camera = CameraFeed(cfg, self.post, hub=camera_hub())
        self.camera_at, self.cam_rested = time.time(), False
        self.camera.start()

    def camera_stop(self):
        cam, self.camera = self.camera, None
        if cam is not None:
            cam.stop()
        if _CAMERA_HUB["hub"] is not None:
            _CAMERA_HUB["hub"].drop_readers()

    def latest(self):
        """Identify the print the tab should show, without reading it: the one last sent to a printer. Before anything has been
        sent, the newest slice of this session (so a first look at a slice needs no button). The stamp is what the page compares
        with the G-code it shows."""
        cur = current_capture(dev=self.active_serial())
        if cur and cur.get("id"):
            return {"stamp": "k" + _clean_cid(cur["id"]), "name": cur.get("name", ""), "when": when_text(cur.get("mtime") or cur.get("time") or time.time())}
        meta = read_capture_meta()
        fresh_capture = meta and meta["mtime"] >= SESSION_START - 5 and \
            (not self.slice_done_at or meta["mtime"] >= self.slice_done_at - 30)
        if fresh_capture:
            return {"stamp": f"c{meta['mtime']:.3f}", "name": meta.get("name", ""), "when": when_text(meta["mtime"])}
        if self.slice_done_at:
            return {"stamp": f"s{self.slice_done_at:.3f}", "name": "", "when": when_text(self.slice_done_at)}
        return None

    def status(self, cmd="status"):
        meta = read_capture_meta()
        payload = {"cmd": cmd, "capture_enabled": bool(meta) or _CAPTURE_SEEN["t"] > 0, "hint": SETUP_HINT,
                   "latest": self.latest()}
        if cmd == "status":
            payload["prefs"] = self.prefs()
            payload["about"] = CHANGELOG
        return payload

    # ---- page messages (UI thread: keep quick) ------------------------------
    def on_message(self, msg):
        started = time.perf_counter()
        try:
            self.dispatch(msg)
        finally:
            _note_time(msg.get("cmd") if isinstance(msg, dict) else "?", (time.perf_counter() - started) * 1000.0)

    def dispatch(self, msg):
        if not isinstance(msg, dict):
            return
        cmd = msg.get("cmd")
        try:
            if cmd == "hello":
                self.tab_state(False, "hello")        # a page that has just loaded is in view and starts with nothing running
                self.live_stop()
                self.camera_stop()
                self.post(self.status())
            elif cmd == "tab_away":
                self.tab_state(True, msg.get("why"))
            elif cmd == "tab_back":
                self.tab_state(False, msg.get("why"))
            elif cmd == "check_latest":
                self.post(self.status("latest_info"))
            elif cmd == "load_latest":
                if not self.loading:
                    self.loading = True
                    threading.Thread(target=self.send_latest, args=(bool(msg.get("quiet")), bool(msg.get("auto"))), daemon=True).start()
            elif cmd == "load_current":                    # the printer the tab follows changed: its print (the last sent to it), unless the tab has it
                dev = self.active_serial()
                cur = current_capture(dev=dev)
                if current_needed(cur, str(msg.get("have") or "")[:60], dev):
                    threading.Thread(target=self.send_capture, args=(_clean_cid(cur["id"]), True, _pid(msg.get("for"))), daemon=True).start()
            elif cmd == "load_capture":
                threading.Thread(target=self.send_capture, args=(_clean_cid(msg.get("id")), bool(msg.get("quiet", True)), _pid(msg.get("for"))), daemon=True).start()
            elif cmd == "gcode_fallback":                  # the tab could not read the G-code from the local server
                threading.Thread(target=self.gcode_fallback, args=(msg,), daemon=True, name="playback-gcode").start()
            elif cmd == "load_encoders":
                threading.Thread(target=self.send_encoders, args=(str(msg.get("id", ""))[:40],), daemon=True).start()
            elif cmd in ("save_begin", "save_chunk", "save_end"):
                self.on_save(cmd, msg)
            elif cmd == "save_prefs":
                prefs = msg.get("prefs")
                if isinstance(prefs, dict):
                    clean = {k: prefs[k] for k in DEFAULT_PREFS if k in prefs}
                    clean.update({k: prefs[k] for k in EXTRA_PREFS if k in prefs and _extra_pref_ok(k, prefs[k])})
                    was = self.bg_on()
                    self.save_config_part("prefs", clean)
                    if self.bg_on() != was:
                        threading.Thread(target=self.bg_sync, daemon=True, name="playback-rec-sync").start()
            elif cmd == "rec_next":
                threading.Thread(target=self.rec_next, daemon=True, name="playback-rec-next").start()
            elif cmd == "rec_done":
                threading.Thread(target=self.rec_done, args=(msg,), daemon=True, name="playback-rec-done").start()
            elif cmd == "live_learning":                   # the tab learns from the print it follows live itself (or no longer does)
                self.fg_learning = bool(msg.get("on"))
            elif cmd == "learn_ignore":                    # not to be learned from: the print a printer is on now (the button on the printer card)
                rec = getattr(self, "recorders", {}).get(_pid(msg.get("printer")))      # (not under bg_lock: that can be held while feeds stop)
                marked = rec.ignore() if rec is not None else False             # (a small file written, under the recorder's own lock)
                self.post({"cmd": "learn_ignored", "printer": _pid(msg.get("printer")), "recording": marked})
            elif cmd == "live_settings_get":
                self.post(self.live_settings())
            elif cmd == "live_settings_save":
                self.live_save(msg)
            elif cmd == "live_select":
                self.live_select(msg)
            elif cmd == "live_remove":
                self.live_remove(msg)
            elif cmd == "live_pick":
                self.live_pick(msg)
            elif cmd == "camera_start":
                self.camera_start()
            elif cmd == "camera_stream_failed":          # the tab could not read the local stream: pictures over messages, few of them
                if self.camera is not None:
                    self.camera.fallback = True
                    self.camera.why = str(msg.get("why") or "")[:160]
            elif cmd == "camera_stop":
                self.camera_stop()
                self.cam_rested = False
                self.post({"cmd": "camera_status", "link": "off"})
            elif cmd in ("camera_pause", "camera_resume"):
                if self.camera is not None:
                    self.camera.paused = cmd == "camera_pause"
            elif cmd == "live_start":
                self.live_start(msg.get("debug"))
            elif cmd == "live_debug":                       # the page starts or stops its debug recording while Live is on
                if self.feed is not None:
                    self.feed.debug = bool(msg.get("on"))
            elif cmd == "live_stop":
                self.live_stop()
                self.post({"cmd": "live_status", "link": "off"})
            elif cmd == "get_model":
                self.send_model(msg)
            elif cmd == "report_get":
                self.post({"cmd": "report", "text": report_text(self)})
            elif cmd == "save_model":
                self.save_model_now(msg.get("id"))
        except Exception as exc:
            self.post({"cmd": "error", "message": str(exc)[:300]})

    # ---- the model's mesh, for the shadow (reads orca.host, so on the UI thread, like the rest of this handler) ----
    def send_model(self, msg):
        key = str(msg.get("key", ""))[:60]
        try:
            t = msg["target"]
            target = {"dims": [float(v) for v in t["dims"]], "center": [float(v) for v in t["center"]],
                      "top": float(t["top"]), "line": float(t.get("line", 0.45))}
            for field in ("bottom", "wall"):
                if t.get(field) is not None and math.isfinite(float(t[field])):
                    target[field] = float(t[field])
            bed = msg.get("bed")
            bed = [float(bed[0]), float(bed[1])] if bed else None
            if len(target["dims"]) != 3 or len(target["center"]) != 2:
                raise ValueError("shape")
        except Exception:
            self.post({"cmd": "model_result", "key": key, "ok": False, "reason": "The tab asked for the model in a way that was not understood."})
            return
        result, reason = model_for(msg.get("cid"), target, bed, lambda: orca.host.model(), parse_alts(msg.get("alts")))
        if result is None:
            self.post({"cmd": "model_result", "key": key, "ok": False, "reason": reason})
            return
        text = encode_model(result)
        parts = [text[i:i + CHUNK_CHARS] for i in range(0, len(text), CHUNK_CHARS)] or [""]
        approx = ("the model open in OrcaSlicer is close in size to this print, not exact (settings that resize a print can do that), "
                  "so the shadow may sit a little off." if result["approx"] else "")
        self.post({"cmd": "model_begin", "key": key, "chunks": len(parts), "vertices": len(result["verts"]) // 3,
                   "triangles": len(result["tris"]) // 3, "parts": result["parts"], "how": result["how"], "ms": result["ms"],
                   "name": result["name"], "saved": bool(result.get("saved")), "approx": approx})
        for index, part in enumerate(parts):
            self.post({"cmd": "model_chunk", "key": key, "i": index, "data": part})
        self.post({"cmd": "model_end", "key": key})

    def save_model_now(self, cid):
        """A print was sent: keep the project it was sent from, so the shadow still works when another project is opened while it prints
        (UI thread). Only when the shadow is on. The copy belongs to the send (the last send mark of the slice points at it, and the mark
        moves with it when the printer's job shows the send was another slice's), and the slice keeps it as its own model too when it has
        none. Which objects printed is not known yet, so the whole project is kept, if it is small enough to read without keeping
        OrcaSlicer waiting; a bigger one is kept by the tab when it matches the print (only the objects that printed are kept then)."""
        cid = _clean_cid(cid)
        if not cid or not self.prefs().get("shadow"):
            return
        metas = list_captures()
        meta = next((m for m in metas if _clean_cid(m.get("id")) == cid), None)
        if meta is None:
            return
        now = time.time()

        def fresh(m):                                    # a send of this slice a moment ago that has no copy yet
            marks = (m or {}).get("sent") or []
            return bool(marks) and now - float(marks[-1].get("t") or 0) <= SNAP_FRESH and not marks[-1].get("model") and m.get("id") != "legacy"
        owner = meta if fresh(meta) else next((m for m in [current_capture(metas)] if m is not None and fresh(m)), None)    # or the slice it was moved to
        own = not os.path.isfile(model_path(cid))
        if owner is None and not own:
            return
        sid = snap_id(owner["sent"][-1]["t"]) if owner is not None else ""
        started, np = time.time(), _numpy()

        def keep(use):
            project = Project(orca.host.model(), use)
            if project.triangles == 0:
                return "the project has nothing to print"
            if project.triangles > SENT_MAX_TRIANGLES:
                return (f"not kept: the project has {project.triangles:,} triangles, more than the {SENT_MAX_TRIANGLES:,} that are read at once "
                        "(the tab keeps the print's own objects when it shows the shadow)")
            order = _ROTATION_ORDERS[0]
            instances = project.scan(order)
            project.realize(instances, range(len(instances)))
            if sid:
                if not save_project(sid, order, instances, "sent"):
                    return "could not be written"
                link_snapshot(owner, sid)
                if own:                                  # the slice has no model of its own yet: this is it
                    try:
                        shutil.copyfile(model_path(sid), model_path(cid) + ".part")
                        os.replace(model_path(cid) + ".part", model_path(cid))
                    except OSError:
                        pass
            elif not save_project(cid, order, instances, "sent"):
                return "could not be written"
            return f"kept {len(instances)} instance(s), {project.triangles:,} triangles" + (f" with the send of slice {owner['id']}" if sid else "")
        try:
            try:
                note = keep(np)
            except ReadTooLong:
                raise
            except Exception:
                if np is None:
                    raise
                note = keep(None)
        except ReadTooLong:
            note = f"not kept: reading it took more than {READ_BUDGET_S:.0f} s"
        except Exception as exc:
            note = f"not kept: {type(exc).__name__}: {str(exc)[:80]}"
        _SENT_LOG["line"], _SENT_LOG["time"] = f"{note} ({(time.time() - started) * 1000:.0f} ms)", time.time()
        if sid:
            prune_snapshots()

    # ---- export: the video encoders, in parts (they are too big for the page itself)
    def send_encoders(self, rid):
        try:
            text = zlib.decompress(base64.b64decode("".join(ENCODERS_B64.split()))).decode("utf-8")
            parts = [text[i:i + CHUNK_CHARS] for i in range(0, len(text), CHUNK_CHARS)] or [""]
            self.post({"cmd": "lib_begin", "id": rid, "chunks": len(parts)})
            for index, part in enumerate(parts):
                self.post({"cmd": "lib_chunk", "id": rid, "i": index, "data": part})
            self.post({"cmd": "lib_end", "id": rid})
        except Exception as exc:
            self.post({"cmd": "lib_end", "id": rid, "error": str(exc)[:300]})

    # ---- export: the page sends a finished file in base64 chunks -------------
    def on_save(self, cmd, msg):
        saves = self.__dict__.setdefault("saves", {})
        sid = str(msg.get("id", ""))[:40]
        try:
            self._on_save(cmd, msg, saves, sid)
        except Exception as exc:                          # say what went wrong for this file, rather than leaving the page to ask for the rest
            sv = saves.pop(sid, None)
            if sv:
                try:
                    sv["f"].close()
                except Exception:
                    pass
            note_save(f"{cmd} {sid}: {exc.__class__.__name__}: {exc}")
            self.post({"cmd": "saved", "id": sid, "ok": False, "error": str(exc)[:300] or exc.__class__.__name__})

    def _on_save(self, cmd, msg, saves, sid):
        if cmd == "save_begin":
            name = os.path.basename(str(msg.get("name") or "export"))
            name = "".join(ch if ch.isalnum() or ch in "-_. ()" else "_" for ch in name).strip(" .") or "export"
            stem, ext = os.path.splitext(name)
            if ext.lower() not in EXPORT_EXTS:
                self.post({"cmd": "saved", "id": sid, "ok": False, "error": "Unsupported file type"})
                return
            if int(msg.get("size") or 0) > EXPORT_MAX:
                self.post({"cmd": "saved", "id": sid, "ok": False, "error": "File too large"})
                return
            # always written first in the plugin's own folder: no permission is needed there, so this never waits for anything. A folder of the
            # user's choosing (the Live debug recording only) is dealt with when the file is complete, off the UI thread (finish_save)
            want = str(msg.get("dir") or "").strip()
            if not (stem.startswith(DEBUG_PREFIX) and ext.lower() in DEBUG_EXTS):
                want = ""
            os.makedirs(EXPORT_DIR, exist_ok=True)
            handle, path = open_new(EXPORT_DIR, stem, ext)
            saves[sid] = {"path": path, "f": handle, "next": 0, "want": want, "stem": stem, "ext": ext}
        elif cmd == "save_chunk":
            sv = saves.get(sid)
            if not sv:
                return
            if int(msg.get("i", -1)) != sv["next"]:
                sv["f"].close(); saves.pop(sid, None)
                self.post({"cmd": "saved", "id": sid, "ok": False, "error": "Parts arrived out of order"})
                return
            sv["f"].write(base64.b64decode(msg.get("data") or ""))
            sv["next"] += 1
        else:
            sv = saves.pop(sid, None)
            if not sv:
                self.post({"cmd": "saved", "id": sid, "ok": False, "error": "Unknown export"})
                return
            sv["f"].close()
            if sv["want"]:
                threading.Thread(target=self.finish_save, args=(sid, sv), daemon=True, name="playback-save").start()
            else:
                note_save(f"{sid}: saved {sv['path']}")
                self.post({"cmd": "saved", "id": sid, "ok": True, "path": sv["path"]})

    def finish_save(self, sid, sv):
        """The finished debug recording goes to the folder the user chose (copied, then the first copy in the exports folder is removed). Runs on
        its own thread: the first use of a folder makes OrcaSlicer ask the user for permission, and on the UI thread that wait froze the window and
        lost the rest of the file. Off the UI thread the gate refuses (PermissionError) while its prompt is open, so it is tried again for a while
        (the page is told once that it is waiting, and how to answer). Whatever goes wrong, the file is still in the exports folder, and the answer
        says so and why."""
        path, note, folder, started, tries, first = sv["path"], "", None, time.time(), 0, ""
        try:
            folder, note = folder_for(sv["want"])
            if folder:
                for attempt in range(SAVE_GATE_TRIES):
                    tries = attempt + 1
                    try:
                        dest = copy_into_folder(sv["path"], folder, sv["stem"], sv["ext"])
                    except PermissionError as exc:
                        if not first:
                            first = f"{exc.__class__.__name__} errno {exc.errno}: {exc.strerror or exc}"
                            self.post({"cmd": "save_wait", "id": sid, "folder": folder})
                        if tries >= SAVE_GATE_TRIES:
                            raise
                        time.sleep(save_gate_wait(attempt))
                        continue
                    path, note = dest, ""
                    try:
                        os.remove(sv["path"])
                    except OSError:
                        pass
                    break
        except PermissionError:
            note = (f"{folder} was refused after {time.time() - started:.0f} s (answer each OrcaSlicer permission prompt for it with Yes, or allow OrcaSlicer in "
                    "System Settings \u2192 Privacy & Security \u2192 Files & Folders), so it is in the plugin's exports folder")
        except Exception as exc:
            note = (f"could not use {folder} ({getattr(exc, 'strerror', None) or exc.__class__.__name__}), so it is in the plugin's exports folder")
            first = first or f"{exc.__class__.__name__}: {exc}"
        note_save(f"{sid}: wanted {sv['want']!r}: {tries} tries over {time.time() - started:.1f} s" + (f", first refusal: {first}" if first else "")
                  + f"; saved {path}" + (f" ({note})" if note else ""))
        done = {"cmd": "saved", "id": sid, "ok": True, "path": path}
        if note:
            done["note"] = note
        self.post(done)

    # ---- lifecycle: a slice finished somewhere in OrcaSlicer ----------------
    def on_lifecycle_event(self, event, ctx):
        try:
            note_file_event(event, ctx)
        except Exception:
            pass
        try:
            if _enum_name(event) == "GCodeExportFinished" and _MODEL_DIR_RE.match(str(getattr(ctx, "msg", "") or "")):
                # G-code OrcaSlicer wrote in its temp folder: a slice the capture step did not see (a project whose process settings do not
                # have it), or a G-code file it opened. The folder goes when the project closes, often before the print is sent: save it now
                threading.Thread(target=self.import_export, daemon=True, name="playback-export").start()
        except Exception:
            pass
        try:
            if event == orca.LifecycleEvent.SlicingJobComplete and ctx.code == orca.LifecycleEvtCode.Ok:
                self.slice_done_at = time.time()
                threading.Thread(target=self.announce_slice, daemon=True).start()
        except Exception:
            pass
        try:
            if _enum_name(event) in ("PrintJobStarted", "SendJobStarted"):
                imported, plates, started = [], [], time.time()

                def look():
                    plates.extend(import_sent_plates(since=started - SEND_FILE_NEW_S))     # the plate file this send wrote: the print's own G-code
                    imported.extend(import_temp_plates())                                  # a plate file's G-code is in the temp folder and was never sliced
                worker = None
                try:
                    worker = threading.Thread(target=look, daemon=True, name="playback-import")
                    worker.start()
                    worker.join(4.0)                      # never longer: what is not saved yet is found when the tab looks for the printer's job
                except Exception:
                    pass
                job, dev = getattr(ctx, "name", ""), str(getattr(ctx, "device_id", "") or "")             # (device_id: the serial of the printer it went to)
                try:
                    self.wake_printer(dev)            # (a feed resting while the printer was idle: the print is coming, connect now)
                except Exception:
                    pass
                sent = tag_sent(job, getattr(ctx, "source", ""), len(imported), prefer=plates[0] if plates else None, dev=dev)     # this slice is what was sent: keep it
                if worker is not None and worker.is_alive():
                    threading.Thread(target=self.retie_when_found, args=(worker, plates, job, dev), daemon=True, name="playback-retie").start()
                if sent and sent.get("id") and sent["id"] != "legacy":
                    # and show it: whatever the tab shows is the last print's until it is told otherwise
                    self.post({"cmd": "print_sent", "id": str(sent["id"]), "name": sent.get("name", ""), "dev": dev,
                               "when": when_text(sent.get("time") or time.time()), "layers": sent.get("layers")})
        except Exception:
            pass

    def import_export(self):
        try:
            time.sleep(EXPORT_SETTLE_S)                    # (the capture step, when it runs, saves the slice first: then there is nothing to do)
            import_temp_plates()
        except Exception as exc:
            import_note(f"saving an export from the temp folder failed ({type(exc).__name__}: {str(exc)[:100]})")

    def retie_when_found(self, worker, plates, job, dev=""):
        """The plate file of a send took longer than the send handler could wait (OrcaSlicer's permission prompt, a slow disk): when it is
        read, the send belongs to the slice that holds its G-code."""
        try:
            worker.join(300.0)
            meta = next((m for m in list_captures() if plates and str(m["id"]) == str(plates[0])), None)
            if meta is not None and retie_sent(meta, int(meta.get("layers") or 0), "running", job, exact=True, dev=dev):
                self.post({"cmd": "print_sent", "id": str(meta["id"]), "name": meta.get("name", ""), "dev": dev,
                           "when": when_text(meta.get("time") or time.time()), "layers": meta.get("layers")})
        except Exception:
            pass

    def announce_slice(self):
        if self.tab["away"]:
            return                      # the tab asks when it is back (check_latest)
        # give the capture step a moment to finish copying (it runs on the slicing thread)
        deadline = time.time() + 3.0
        while time.time() < deadline:
            meta = read_capture_meta()
            if meta and meta.get("mtime", 0) >= self.slice_done_at - 30:
                break
            time.sleep(0.25)
        self.post(self.status("slice_ready"))

    # ---- sending G-code to the page (worker thread) --------------------------
    def pick_source(self, allow_temp=True, current=False):  # -> (path, mtime, name, how, stamp)
        """Return (path, mtime, name, how) for the newest G-code of the current session, or, with `current`, for the print last
        sent to a printer when there is one (what the tab shows by itself). The temp-folder fallback can raise OrcaSlicer's
        permission prompt, so it only runs when the user pressed the button, never for an automatic reload."""
        if current:
            cur = current_capture(dev=self.active_serial())
            if cur and cur.get("path") and cur.get("id"):
                return cur["path"], cur["mtime"], cur.get("name") or "Sent print", "capture", "k" + _clean_cid(cur["id"])
        meta = read_capture_meta()
        fresh_capture = meta and (not self.slice_done_at or meta["mtime"] >= self.slice_done_at - 30)
        if fresh_capture:
            return meta["path"], meta["mtime"], meta.get("name") or "Latest slice", "capture", f"c{meta['mtime']:.3f}"
        temp = None
        try:
            temp = find_temp_gcode() if allow_temp else None
        except Exception:
            temp = None          # permission declined or nothing there
        if temp and (not meta or temp[1] > meta["mtime"]):
            stamp = f"s{self.slice_done_at:.3f}" if self.slice_done_at else f"t{temp[1]:.3f}"
            return temp[0], temp[1], "Latest slice", "temp", stamp
        if meta:
            return meta["path"], meta["mtime"], meta.get("name") or "Latest slice", "capture", f"c{meta['mtime']:.3f}"
        return None

    def transfer(self, path, mtime, name, how, stamp, quiet, by_messages=False, pid=""):
        """Send one G-code file to the page; a newer transfer supersedes this one. The tab reads it from the local server (CameraHub):
        every message is a script OrcaSlicer's web view compiles and keeps, and a print of 50-100 MB sent that way stayed in its memory.
        Only when there is no server, or the tab could not read from it (it says so: gcode_fallback), does it go in chunks over messages.
        `pid`: the printer the tab asked for it for (it is not shown if the tab has gone on to another printer meanwhile)."""
        stable(path)
        with open(path, "rb") as handle:
            data = handle.read()
        with self.lock:
            self.transfer_id += 1
            tid = self.transfer_id
            old, self.transfer_url = self.transfer_url, ""
            self.transfer_last = (tid, path, mtime, name, how, stamp, quiet, pid)
        hub = _CAMERA_HUB["hub"] if by_messages else camera_hub()
        if old and hub is not None:
            hub.unshare(old)                                      # the one before was never read (or was read already): let it go
        cid = ""
        if how == "capture" and os.path.dirname(os.path.abspath(path)) == os.path.abspath(CAPTURE_DIR):
            base = os.path.splitext(os.path.basename(path))[0]
            cid = "" if base == "latest" else _clean_cid(base)          # which saved slice this is (its model is kept under it)
        head = {"cmd": "gcode_begin", "id": tid, "name": name, "when": when_text(mtime), "source": how, "stamp": stamp, "cid": cid, "pid": pid}
        url = ""
        if not by_messages:
            try:
                url = hub.share_data(data)
            except Exception as exc:
                hub.error = f"{type(exc).__name__}: {str(exc)[:120]}"
            if not url:
                self.gcode_ways["why"] = "no local server (" + (hub.error or "not started") + ")"
        if url:
            with self.lock:
                if tid != self.transfer_id:
                    hub.unshare(url)
                    return                # a newer request superseded this one
                self.transfer_url = url
                self.gcode_ways["server"] += 1
            self.post(dict(head, url=url, size=len(data), chunks=0, reload=quiet))
            return
        text = data.decode("utf-8", errors="replace")
        del data
        chunks = [text[i:i + CHUNK_CHARS] for i in range(0, len(text), CHUNK_CHARS)] or [""]
        with self.lock:
            self.gcode_ways["messages"] += 1
        self.post(dict(head, size=len(text), chunks=len(chunks)))
        for index, part in enumerate(chunks):
            with self.lock:
                if tid != self.transfer_id:
                    return            # a newer request superseded this one
            self.post({"cmd": "gcode_chunk", "id": tid, "i": index, "data": part})
        self.post({"cmd": "gcode_end", "id": tid, "reload": quiet})

    def gcode_fallback(self, msg):
        """The tab could not read the G-code from the local server: send that same file the old way, in chunks over messages."""
        why = str(msg.get("why") or "")[:160]
        with self.lock:
            last = self.transfer_last
            if last is None or msg.get("id") != last[0]:
                return                                            # an older one: a newer G-code is on its way already
            url, self.transfer_url = self.transfer_url, ""
            self.gcode_ways["why"] = "the tab could not read it from the local server (" + (why or "no reason given") + ")"
            self.gcode_ways["unread"] += 1
        hub = _CAMERA_HUB["hub"]
        if url and hub is not None:
            hub.unshare(url)
        _, path, mtime, name, how, stamp, quiet, pid = last
        try:
            self.transfer(path, mtime, name, how, stamp, quiet, by_messages=True, pid=pid)
        except Exception as exc:
            self.post({"cmd": "error", "quiet": quiet, "message": f"Could not load the slice: {str(exc)[:240]}"})

    def send_capture(self, cid, quiet, pid=""):
        """One saved slice, by its id (a print was just sent: the tab asks for that slice)."""
        try:
            meta = next((m for m in list_captures() if _clean_cid(m.get("id")) == cid), None) if cid else None
            if meta is None:
                self.post({"cmd": "error", "quiet": True, "message": "The slice that was sent is no longer saved."})
                return
            self.transfer(meta["path"], meta["mtime"], meta.get("name") or "Sent print", "capture", "k" + cid, quiet, pid=pid)
        except Exception as exc:
            self.post({"cmd": "error", "quiet": quiet, "message": f"Could not load the slice that was sent: {str(exc)[:200]}"})

    # ---- live: the G-code of the print that is running on the printer ---------
    def live_pick(self, msg):
        try:
            total = int(msg.get("total") or 0)
        except (TypeError, ValueError):
            total = 0
        def number(key):
            try:
                value = float(msg.get(key))
                return value if math.isfinite(value) else -1.0
            except (TypeError, ValueError):
                return -1.0
        threading.Thread(target=self.pick_worker, args=(str(msg.get("job") or "")[:200], total, str(msg.get("have") or "")[:60],
                                                        str(msg.get("file") or "")[:200], str(msg.get("state") or "")[:20],
                                                        number("pct"), number("remain"), max(0.0, number("speed")), str(msg.get("origin") or "")[:20],
                                                        max(0.0, number("started"))),
                         kwargs={"pid": _pid(msg.get("for"))}, daemon=True, name="playback-pick").start()

    def find_plate_print(self, job, file, total, pct=-1, remain=-1, note=None, speed=0.0, unfit=False, other=None, dev=None):
        """The printer's job has a layer count no saved slice has, or (`unfit`) only slices whose timeline the printer's percent and minutes
        left contradict (another plate of the project with the same layer count), or (`other`) only a slice named otherwise that was never sent
        to this printer (a print sent from Bambu Studio or Bambu's cloud of a model with the same layer count). A plate file that is sent is
        never sliced, and a print sent from elsewhere never reached OrcaSlicer, so look for its G-code: in OrcaSlicer's temp folder, in the
        plate file itself on disk, and last on the printer. What a look saved wins. -> pick_capture's answer (`note["retry"]`: when the tab
        should ask again, because the printer did not have the job's file yet)."""
        what = (f"the saved slice with {total} layers does not fit the printer's percent and minutes left" if unfit
                else f"the saved slice with {total} layers is named \"{other.get('name', '')[:60]}\" and was not sent to this printer" if other is not None
                else f"none of the saved slices has {total} layers")
        self.post({"cmd": "live_pick_result", "found": False, "searching": True, "job": job, "total": total,
                   "reason": f"{what}; looking for this print's G-code in its plate file and on the printer..."})
        steps = (import_temp_plates, lambda: import_from_files(file or job, total),
                 lambda: fetch_from_printer(active_printer(self.config_dict().get(LIVE_KEY)), file, job, total))
        for step in steps:
            try:
                new = step()
                if new:
                    ids = {str(m.get("id")) for m in new} if isinstance(new, list) else set()
                    mine = next((m for m in list_captures() if str(m.get("id")) in ids and total in _layer_counts(m)
                                 and not capture_misfit(m, pct, remain, speed)), None)          # (the print's own file: it, not a namesake)
                    best, why = pick_capture(list_captures(), job, total, pct, remain, note, prefer=mine, dev=dev)
                    if best is not None and not (unfit and capture_misfit(best, pct, remain, speed)) and (other is None or mine is not None):
                        return best, ""
            except Exception as exc:
                import_note(f"a look for the plate file failed ({type(exc).__name__}: {str(exc)[:100]})")
        if note is not None:
            note["retry"] = fetch_again_in(file, job, total)
        own = printer_copy(list_captures(), job, file, total, pct, remain, speed)
        return pick_capture(list_captures(), job, total, pct, remain, note, prefer=own, dev=dev)

    def find_named_plate(self, job, file):
        """The printer is on a job but does not say its layer count yet (it is preparing). A plate file named like the job may be on disk:
        look there (no network), once a minute at most. -> True when a plate was saved."""
        key, now = f"{job}|{file}", time.time()
        if now - _NAMED_LOOKED.get(key, 0.0) < NAMED_RETRY:
            return False
        _NAMED_LOOKED[key] = now
        words = {_norm(_3MF_END_RE.sub("", os.path.basename(t))) for t in (file, job) if t} - {""}
        if not words or any(_names_match(w, _norm(m.get("name"))) for w in words for m in list_captures()):
            return False                                   # a saved slice carries the job's name already
        return bool(import_from_files(file or job, 0, named_only=True))

    def active_serial(self):
        try:
            return active_printer(self.config_dict().get(LIVE_KEY)).get("serial", "")
        except Exception:
            return ""

    def serial_of(self, pid):
        """The serial of the printer the tab names `pid` ('p1' ...), "" when there is no such printer."""
        try:
            printers, _ = printers_of(self.config_dict().get(LIVE_KEY))
            return next((p.get("serial", "") for p in printers if pid and p["id"] == pid), "")
        except Exception:
            return ""

    def pick_worker(self, job, total, have, file="", state="", pct=-1.0, remain=-1.0, speed=0.0, origin="", started=0.0, pid=""):
        dev = self.serial_of(pid) or self.active_serial()     # the printer the tab asked for (another may have been picked since it asked)
        if pct <= 0 and remain <= 0:
            # 0% done and 0 min left is not yet known, not a time: a printer says that for its first seconds, before it has worked the time
            # out (Matt's A1, 21 Dec: 16 s of it). Taken as a time, it contradicted the slice just sent, and the G-code was fetched from
            # the printer (about 45 s) instead. The tab asks again when the printer's numbers are in.
            pct = remain = -1.0
        try:
            _LIVE_JOB.update(time=time.time(), job=job, file=file, total=total, fit="", origin=origin)
            note = {}
            metas = list_captures()
            ident = None
            try:                                      # the plate file a send wrote holds the print's G-code: the plate is that one, not another of the project
                if import_sent_plates():
                    metas = list_captures()
                ident = identified_send(metas, total, pct, remain, speed, dev=dev, started=started)
            except Exception as exc:
                import_note(f"a look at the plate files of sends failed ({type(exc).__name__}: {str(exc)[:100]})")
            own = None if ident is not None else printer_copy(metas, job, file, total, pct, remain, speed)    # read from the printer's own file before
            # the print started just after OrcaSlicer sent this printer something: that send is the print, its plate the one with the layer count
            plate, tied, mark = (None, None, None) if ident is not None or own is not None else sent_plate(metas, total, started, dev)
            if plate is not None and capture_misfit(plate, pct, remain, speed):
                plate = None                              # its time is not the printer's: another plate with as many layers, not the print
            if plate is not None and tied is not None and str(plate["id"]) != str(tied["id"]):
                plate = tie_send_to(plate, tied, mark, total)
                metas = list_captures()
            best, why = pick_capture(metas, job, total, pct, remain, note, prefer=ident or own or plate, dev=dev)
            if best is not None and total > 0 and own is None and ident is None and foreign_print(best, job, file, dev, started):
                # the only slice with the printer's layer count is named otherwise and was never sent to this printer: the print was most likely
                # sent from Bambu Studio, Bambu Handy or Bambu's cloud (OrcaSlicer never saw it). The printer's own file says; failing that, it stays.
                best, why = self.find_plate_print(job, file, total, pct, remain, note, speed, other=best, dev=dev)
            elif best is not None and total > 0 and own is None and capture_misfit(best, pct, remain, speed):
                # the layer count fits but the printer's own time does not (another plate of the project, sliced earlier, has it too): the
                # print's G-code was never saved, a plate file's perhaps. Look for it; if there is none, the slice stays but is said to not fit
                # (the plate a send just before the print printed, when there was one: not another plate with as many layers)
                found, why = self.find_plate_print(job, file, total, pct, remain, note, speed, unfit=True)
                best = plate if plate is not None and (found is None or not found.get("from_file")) else found
                why = "" if best is not None else why
            elif best is None and total > 0:                       # nothing saved has the printer's layer count: a plate file's G-code, perhaps
                best, why = self.find_plate_print(job, file, total, pct, remain, note)
            elif total <= 0 and (job or file) and self.find_named_plate(job, file):      # not known yet: a plate file named like the job
                best, why = pick_capture(list_captures(), job, total, pct, remain, note, dev=dev)
            if best is None:
                self.post({"cmd": "live_pick_result", "found": False, "reason": why, "job": job, "total": total,
                           "retry": round(note.get("retry") or 0.0, 1)})
                return
            stamp = "k" + str(best["id"])
            exact = ident is not None and str(best["id"]) == str(ident["id"])
            misfit = total > 0 and not exact and capture_misfit(best, pct, remain, speed)
            note["misfit"] = misfit
            retied = False if misfit else retie_sent(best, total, state, job, note.get("out") or (), exact=exact, dev=dev)   # a send from a plate file was tied to the newest slice: it is this one
            if exact and not retied and float(best.get("send_mtime") or 0) > _last_sent(best):
                best = mark_sent_from_file(best, job)                    # (the plugin was restarted since the send: no memory of it, the file says it)
                retied = True
            _LIVE_JOB["fit"] = fit_text(best, note, pct, remain)
            if misfit:
                # no G-code that is this print: the slices with its layer count are other prints (their time is not the printer's), and neither
                # OrcaSlicer's plate file of a send nor the printer's own copy could be read. The tab shows nothing rather than another print.
                self.post({"cmd": "live_pick_result", "found": False, "blank": True, "job": job, "total": total,
                           "retry": round(note.get("retry") or BLANK_RETRY_S, 1),          # (the printer's file may be readable later: busy now, say)
                           "reason": f"no saved slice is this print: the {int(note.get('same') or 1)} with {total} layers do not fit the printer's time "
                                     f"({pct:g}% done, {remain:g} min left), and its file could not be read from OrcaSlicer or the printer"})
                return
            known = pct >= 0 and remain >= 0
            self.post({"cmd": "live_pick_result", "found": True, "same": stamp == have, "stamp": stamp, "name": best.get("name", ""),
                       "layers": best.get("layers"), "sent": bool(best.get("sent")) or retied, "when": when_text(best["mtime"]),
                       "alike": int(note.get("same") or 0), "timed": bool(note.get("timed")) or exact, "misfit": misfit,
                       "recheck": misfit or bool(note.get("retry"))                              # (the printer's own file of the job was not there yet)
                       or (not known and bool(capture_timeline(best)))        # look again when the printer's numbers are in / have changed
                       or (not exact and time.time() - _SEND_STATE["refused"] < 120.0)})        # or when OrcaSlicer's prompt for the plate file is answered
            if stamp != have:
                self.transfer(best["path"], best["mtime"], best.get("name") or "Print on the printer", "capture", stamp, True, pid=pid)
        except Exception as exc:
            self.post({"cmd": "live_pick_result", "found": False, "reason": f"could not look: {str(exc)[:160]}", "job": job, "total": total})

    def send_latest(self, quiet, auto=False):
        try:
            # every load is a direct result of the user opening the tab or pressing the button,
            # so the temp-folder fallback (which may show OrcaSlicer's permission prompt) is fine.
            # The tab asks for itself (auto) when it has nothing to show: that is the print last sent; the button is the newest slice
            src = self.pick_source(allow_temp=True, current=auto)
            if not src:
                self.post({"cmd": "error", "quiet": quiet, "setup": True, "capture_enabled": False, "hint": SETUP_HINT,
                           "message": "No sliced G-code found yet. Slice a plate first"
                                      f" (or set up {CAPTURE_NAME}, see the tab)."})
                return
            path, mtime, name, how, stamp = src
            self.transfer(path, mtime, name, how, stamp, quiet)
        except PermissionError:
            latest = self.latest() or {}
            self.post({"cmd": "error", "quiet": False, "setup": True, "capture_enabled": False, "hint": SETUP_HINT,
                       "stamp": latest.get("stamp"),
                       "message": "OrcaSlicer did not allow reading the temporary G-code."
                                  f" Set up {CAPTURE_NAME} to load slices without asking."})
        except Exception as exc:
            self.post({"cmd": "error", "quiet": quiet, "message": f"Could not load the slice: {str(exc)[:240]}"})
        finally:
            self.loading = False


# --------------------------------------------------------------------------- #
# the capture step
# --------------------------------------------------------------------------- #
def store_capture(src, name, host, when=None, extra=None):
    """Copy a sliced G-code into the history, with its layer count and the rest of what is known about it. `when` is the time the
    G-code was made when that is not now (a plate file's G-code, saved later). -> the slice's facts."""
    os.makedirs(CAPTURE_DIR, exist_ok=True)
    cid = str(int(time.time() * 1000))
    while os.path.exists(os.path.join(CAPTURE_DIR, cid + ".json")):       # two captures in one millisecond
        cid = str(int(cid) + 1)
    gfile = cid + ".gcode"
    path = os.path.join(CAPTURE_DIR, gfile)
    part = path + ".part"
    layers, declared, tail = 0, None, b""
    with open(src, "rb") as reader, open(part, "wb") as writer:
        while True:
            block = reader.read(1024 * 1024)
            if not block:
                break
            writer.write(block)
            data = tail + block
            cut = data.rfind(b"\n") + 1               # only whole lines are looked at; the rest joins the next block
            done, tail = data[:cut], data[cut:]
            layers += len(_LAYER_RE.findall(done))
            for rx in _DECLARED_RES:
                found = rx.findall(done)
                if found:
                    declared = int(found[-1])
    layers += len(_LAYER_RE.findall(tail))
    os.replace(part, path)
    name = str(name or "")
    for suffix in (".gcode.3mf", ".3mf", ".gcode"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
            break
    meta = {"id": cid, "file": gfile, "name": name, "host": host, "time": when or time.time(), "layers": layers,
            "layers_declared": declared, "sent": []}
    for key, value in (extra or {}).items():
        meta.setdefault(key, value)
    write_json(os.path.join(CAPTURE_DIR, cid + ".json"), meta)
    newest = read_capture_meta()
    if not _from_printer(meta) and (when is None or newest is None or float(newest.get("time") or newest.get("mtime") or 0) <= when):
        write_json(CAPTURE_META, meta)                  # latest.json: the newest capture (OrcaSlicer's: never a printer's copy)
    if os.path.isfile(CAPTURE_FILE):                    # the single file an older version kept
        try:
            os.remove(CAPTURE_FILE)
        except OSError:
            pass
    prune_captures()
    return meta


class PlaybackCapture(orca.slicing.SlicingPipelineCapabilityBase):
    """Copies the finished G-code into this plugin's folder. Read-only on the G-code itself."""

    def get_name(self):
        return CAPTURE_NAME

    def execute(self, ctx):
        if ctx.step != orca.slicing.Step.psGCodePostProcess:
            return orca.ExecutionResult.success()
        _ORCA_VERSION["v"] = getattr(ctx, "orca_version", "") or _ORCA_VERSION["v"]
        try:
            src = ctx.gcode_path
            if not src or not os.path.isfile(src):
                return orca.ExecutionResult.success("no G-code to capture")
            store_capture(src, ctx.output_name or os.path.basename(src), ctx.host)
            _CAPTURE_SEEN["t"] = time.time()
            page = _PAGE
            if page is not None and not page.tab["away"]:       # a tab out of view is told nothing; it asks when it is back
                # post_message is thread-safe; never call orca.host.ui from this slicing thread
                payload = page.status("slice_ready")
                page.post(payload)
            return orca.ExecutionResult.success("captured for Playback")
        except Exception as exc:
            # never fail the slice because of playback
            return orca.ExecutionResult.success(f"{CAPTURE_NAME} skipped: {str(exc)[:200]}")


# --------------------------------------------------------------------------- #
# diagnostics (local build only): what does OrcaSlicer let this plugin see?
# --------------------------------------------------------------------------- #
DIAG_NAME = "Playback" + VARIANT + " diagnostics"
# a key is "connection-ish" when one of its underscore-separated words is one of these ("support" is not "port")
_CONNECT_WORDS = {"host", "hostname", "ip", "addr", "address", "url", "webui", "serial", "sn", "access", "lan", "device",
                  "dev", "agent", "cloud", "bind", "user", "port", "connect", "connection", "network", "printhost",
                  "apikey", "auth", "cert", "cafile", "password", "token", "uuid", "mac"}
_SECRET_WORDS = {"password", "pass", "pwd", "code", "secret", "token", "apikey", "key", "cert", "cafile", "auth",
                 "authorization", "credential", "credentials"}
PROBE_KEYS = ("print_host", "print_host_webui", "printhost_port", "printhost_user", "printhost_password", "printhost_apikey",
              "printhost_authorization_type", "printhost_cafile", "host_type", "printer_agent", "printer_model",
              "printer_variant", "printer_technology", "inherits")
DIAG_EVENT_NAMES = {"PrintStateChanged", "DeviceOnline", "DeviceOffline", "DeviceDiscovered", "DeviceSelected",
                    "UploadStarted", "UploadFinished", "PrintJobStarted", "PrintJobFinished", "SendJobStarted",
                    "SendJobFinished", "PresetSelected"}
_EVENTS = []                         # newest last: the device, print, send, upload and preset events with their payload
_EVENT_COUNTS = {}
_EVENT_LOCK = threading.Lock()
_DIAG = {"cap": None}                # the live diagnostics capability, so events can be pushed to its window
LIVE_NEEDS = ("gcode_state", "layer_num", "total_layer_num", "mc_percent")      # what Live reads from a report


def _mask(text):
    """Serial numbers and device IDs are shown as 01P…0001."""
    text = str(text or "")
    return text[:3] + "…" + text[-4:] if re.fullmatch(r"[A-Za-z0-9]{10,32}", text) else text


def _enum_name(value):
    return getattr(value, "name", None) or (str(value).split(".")[-1] if value is not None else "")


def _words(key):
    return set(str(key).lower().split("_"))


def _show(key, value):
    """A value for the report; anything that could be a secret is only described, never shown."""
    low = str(key).lower()
    if _words(key) & _SECRET_WORDS or any(w in low for w in ("password", "apikey", "secret", "token")):
        if value is None:
            return "None"
        return "<empty>" if value == "" else f"<set, {len(str(value))} chars>"
    text = repr(value)
    return text if len(text) <= 90 else text[:87] + "..."


def _names(obj):
    return ", ".join(sorted(n for n in dir(obj) if not n.startswith("_"))) or "(nothing)"


def _try(lines, label, fn):
    try:
        lines.append(f"{label}: {fn()}")
    except Exception as exc:
        lines.append(f"{label}: unavailable ({type(exc).__name__}: {str(exc)[:110]})")


def model_report(model):
    """What OrcaSlicer says about the model the shadow is made from: what it offers, and what each part looks like."""
    out = ["numpy: " + ("installed (the shadow is read the fast way, with OrcaSlicer's own matrices)" if _numpy() is not None else
                       "not installed (the shadow is read a vertex at a time: fine up to a few hundred thousand triangles)")]
    objects = list(model.objects())
    out.append(f"{len(objects)} object(s); {_count_triangles(model):,} triangle(s) in the parts that print "
               f"(a shadow needs at most {MODEL_MAX_TRIANGLES:,})")
    for oi, obj in enumerate(objects[:8]):
        insts, vols = list(obj.instances()), list(obj.volumes())
        out.append(f"  object {oi + 1}: {len(insts)} instance(s), {len(vols)} volume(s)")
        if insts:
            inst = insts[0]
            have = [n for n in ("offset", "rotation", "scaling_factor", "mirror", "matrix") if hasattr(inst, n)]
            out.append("    instance 1 accessors: " + (", ".join(have) or "none"))
            out.append("    instance 1: offset {} rotation {} scale {} mirror {}".format(
                *(tuple(round(v, 3) for v in _tuple(inst, n, (0.0, 0.0, 0.0))) for n in ("offset", "rotation", "scaling_factor", "mirror"))))
        for vi, vol in enumerate(vols[:6]):
            mesh = vol.mesh()
            size = tuple(round(v, 1) for v in (mesh.bounding_box().size if not mesh.is_empty() else (0, 0, 0)))
            kind = next((f"{n} = {(getattr(vol, n)() if callable(getattr(vol, n)) else getattr(vol, n))}" for n in ("type", "volume_type")
                         if getattr(vol, n, None) is not None), "no type accessor, so it counts as a part")
            out.append(f"    volume {vi + 1}: {mesh.triangle_count():,} triangles, {size} mm, {kind}; prints: {_is_model_part(vol)}")
    if _SENT_LOG["line"]:
        out.append(f"the last time a print was sent ({max(0, time.time() - _SENT_LOG['time']):.0f} s ago): {_SENT_LOG['line']}")
    if _MATCH_LOG["lines"]:
        out.append(f"the last time the tab looked for the print's model ({max(0, time.time() - _MATCH_LOG['time']):.0f} s ago):")
        out.extend("  " + line for line in _MATCH_LOG["lines"])
    else:
        out.append("the tab has not looked for a print's model yet (turn the shadow on with a print loaded)")
    return out


def report_text(page):
    """What the tab's problem report says about the plugin's side: versions, the project OrcaSlicer holds, how the last search for
    the print's model went, what is running, how long requests took. Nothing secret (no access codes, no printer address)."""
    out = [f"{DIAG_NAME.replace(' diagnostics', '')}{', build ' + BUILD if BUILD else ''}; python {sys.version.split()[0]} on {platform.platform()}"]
    version = _ORCA_VERSION["v"] or next((str(getattr(orca, n)) for n in ("__version__", "version", "orca_version", "app_version")
                                          if getattr(orca, n, None)), "")
    out.append("OrcaSlicer: " + (version or "version not reported (it appears once a slice has been captured)"))
    out.append("numpy: " + ("installed" if _numpy() is not None else "not installed (fine: the plain way is used)"))
    out.append("reading OrcaSlicer's temp folder as a whole: " + (", ".join(_GRANTS["asked"]) or "nothing") + ": " + _GRANTS["how"])
    try:
        out.extend("  " + line for line in permission_facts() if line.startswith(("grants fs_read", "grants: none", "no .install_state", ".install_state.json unreadable")))
    except Exception:
        pass
    try:
        project = Project(orca.host.model(), None)
        objects = len(project.layout)
        instances = sum(len(insts) for _, _, _, insts in project.layout)
        out.append(f"the project open now: {objects} object(s), {instances} instance(s), {len(project.vols)} distinct printed part(s), "
                   f"{project.triangles:,} triangles in the parts that print")
    except Exception as exc:
        out.append(f"the project open now: could not be looked at ({type(exc).__name__}: {str(exc)[:100]})")
    out.append("")
    out.append("-- the last search for the print's model" + (f" ({max(0, time.time() - _MATCH_LOG['time']):.0f} s ago)" if _MATCH_LOG["lines"] else ""))
    out.extend(_MATCH_LOG["lines"] or ["(none yet)"])
    if _SENT_LOG["line"]:
        out.append(f"-- when a print was last sent ({max(0, time.time() - _SENT_LOG['time']):.0f} s ago): {_SENT_LOG['line']}")
    out.append("-- prints sent (newest last): the job's name, the slice it was tied to, and why")
    out.extend([f"  {time.strftime('%H:%M:%S', time.localtime(when))}  {src or 'job'}  \"{name[:110]}\"  ->  slice {cid}: {how}"
                for when, src, name, cid, how, _ in _SENT_EVENTS] or ["  (none yet)"])
    out.append("-- plate G-code in OrcaSlicer's temp folder (a plate file that is sent has its G-code there, not from a slice)")
    out.extend(temp_plate_report())
    out.append("-- what OrcaSlicer keeps in its temp folder")
    out.extend(temp_scan_lines())
    out.append("-- plate files (a plate file that is sent is not sliced: its G-code is read from the file, or from the printer's copy)")
    out.extend(plate_file_report())
    if _LIVE_JOB["time"]:
        out.append(f"-- the printer's job when the tab last looked for its slice ({max(0, time.time() - _LIVE_JOB['time']):.0f} s ago): "
                   f"name \"{_LIVE_JOB['job']}\", file \"{_LIVE_JOB['file']}\", {_LIVE_JOB['total']} layers"
                   + (f", the printer calls it a {_LIVE_JOB['origin']} print" if _LIVE_JOB.get("origin") else ""))
        if _LIVE_JOB.get("fit"):
            out.append("   " + _LIVE_JOB["fit"])
    if _FETCH_LAST["time"]:
        out.append(f"-- the last look on the printer for a print's file ({max(0, time.time() - _FETCH_LAST['time']):.0f} s ago): {_FETCH_LAST['what']}"
                   f" (job {_FETCH_LAST['key'].split('|')[1][:80]!r}, {_FETCH_LAST['key'].rsplit('|', 1)[-1]} layers)"
                   + (f"; asked again in {max(0.0, _FETCH_FAILED.get(_FETCH_LAST['key'], 0) - time.time()):.0f} s" if _FETCH_FAILED.get(_FETCH_LAST['key'], 0) > time.time() else ""))
    out.append("")
    out.append("-- running for the tab")
    out.extend(page.activity())
    if _TIMES:
        out.append("-- what the tab made OrcaSlicer's UI thread do (message: count, average, slowest ms)")
        for cmd, (n, total, worst) in sorted(_TIMES.items(), key=lambda kv: -kv[1][2])[:8]:
            out.append(f"  {cmd:<16} {n:>5}  avg {total / n:7.1f}  max {worst:8.1f}")
    for when, cmd, ms in _SLOW[-6:]:
        out.append(f"  slow: {cmd} took {ms:.0f} ms at {time.strftime('%H:%M:%S', time.localtime(when))}")
    if _SAVES:
        out.append("-- files saved through the plugin (newest last)")
        for when, text in _SAVES[-6:]:
            out.append(f"  {time.strftime('%H:%M:%S', time.localtime(when))}  {text}")
    out.append("")
    out.append("-- saved slices")
    try:
        out.extend(capture_facts())
    except Exception as exc:
        out.append(f"({type(exc).__name__}: {str(exc)[:100]})")
    return "\n".join(out)


def diag_snapshot():
    """What the host API shows right now. Must run on the UI thread. Returns (text, all printer keys, key count)."""
    out = []

    def section(title):
        out.extend(["", "== " + title])
    section("Plugin and runtime")
    out.append(DIAG_NAME + (f", build {BUILD}" if BUILD else "") + f"; report made {time.strftime('%Y-%m-%d %H:%M:%S')}")
    out.append(f"python {sys.version.split()[0]} on {platform.platform()}")
    version = _ORCA_VERSION["v"] or next((str(getattr(orca, n)) for n in ("__version__", "version", "orca_version", "app_version")
                                          if getattr(orca, n, None)), "")
    out.append("OrcaSlicer version: " + (version or "not reported (it appears once a slice has been captured)"))
    _try(out, "UI language", lambda: orca.host.app_language())

    section("What the plugin API offers (names only)")
    for label, obj in (("orca", orca), ("orca.host", getattr(orca, "host", None)), ("orca.host.ui", getattr(getattr(orca, "host", None), "ui", None)),
                       ("orca.host.plugin", getattr(getattr(orca, "host", None), "plugin", None)),
                       ("orca.printer_agent", getattr(orca, "printer_agent", None))):
        out.append(f"{label}: " + (_names(obj) if obj is not None else "not present"))

    section("OrcaSlicer's own settings: anything the API offers about them (names only)")
    setting_name = re.compile(r"conf|pref|setting|camera|mouse|canvas|view|option|navigat", re.I)

    def settings_like(label, get):
        try:
            names = sorted(n for n in dir(get()) if not n.startswith("_") and setting_name.search(n))
        except Exception as exc:
            out.append(f"{label}: unavailable ({type(exc).__name__}: {str(exc)[:80]})")
            return
        out.append(f"{label}: " + (", ".join(names) if names else "nothing about settings, preferences or the camera"))

    settings_like("orca", lambda: orca)
    settings_like("orca.host", lambda: orca.host)
    settings_like("orca.host.plater()", lambda: orca.host.plater())

    section("What is running for the tab (nothing should be, while it is out of view)")
    if _PAGE is not None:
        out.extend(_PAGE.activity())
    else:
        out.append("the Playback tab is not loaded")
    if _TIMES:
        out.append("what the tab made OrcaSlicer's UI thread do (messages: count, average and slowest, in ms):")
        for cmd, (n, total, worst) in sorted(_TIMES.items(), key=lambda kv: -kv[1][2])[:8]:
            out.append(f"  {cmd:<16} {n:>5}  avg {total / n:7.1f}  max {worst:8.1f}")
    for when, cmd, ms in _SLOW[-6:]:
        out.append(f"  slow: {cmd} took {ms:.0f} ms at {time.strftime('%H:%M:%S', time.localtime(when))}")

    section("Host entry points")
    _try(out, "model()", lambda: f"{len(orca.host.model().objects())} object(s) on the plate")
    _try(out, "plater()", lambda: type(orca.host.plater()).__name__)
    _try(out, "plugin.storage()", lambda: "folder " + os.path.basename(os.path.normpath(orca.host.plugin.storage())) + " (this plugin's private folder)")
    section("Model (for the shadow)")
    try:
        out.extend(model_report(orca.host.model()))
    except Exception as exc:
        out.append(f"model(): unavailable ({type(exc).__name__}: {str(exc)[:110]})")
    bundle = None
    try:
        bundle = orca.host.preset_bundle()
        out.append("preset_bundle(): ok; " + _names(bundle))
    except Exception as exc:
        out.append(f"preset_bundle(): unavailable ({type(exc).__name__}: {str(exc)[:110]})")

    keys = []
    section("Current printer preset")
    if bundle is not None:
        try:
            pre = bundle.current_printer_preset()
            flags = ", ".join(f"{n}={getattr(pre, n)}" for n in ("is_system", "is_external", "is_default") if hasattr(pre, n))
            out.append(f"name: {pre.name!r}   {flags}")
            _try(out, "user preset / from bundle", lambda: f"{pre.is_user()} / {pre.is_from_bundle()}")
            _try(out, "printers in the list", lambda: f"{bundle.printers.size()}, selected {bundle.printers.selected_preset_name()!r}")
            _try(out, "physical printers", lambda: "present: " + _names(bundle.physical_printers) if hasattr(bundle, "physical_printers") else "no such attribute on the bundle")
            keys = sorted(pre.config_keys())
            full = sorted(bundle.full_config_keys())
            out.append(f"keys set on this preset: {len(keys)}; keys in the full configuration: {len(full)}")
            section("Connection-looking keys (secret values are only described)")
            shown = set()
            for k in keys:
                if _words(k) & _CONNECT_WORDS:
                    out.append(f"{k:<34} preset: {_show(k, pre.config_value(k))}")
                    shown.add(k)
            extra = [k for k in full if k not in shown and _words(k) & _CONNECT_WORDS]
            for k in extra:
                try:
                    out.append(f"{k:<34} full:   {_show(k, bundle.full_config_value(k))}")
                except Exception:
                    pass
            if not shown and not extra:
                out.append("(no key whose name looks like a connection setting)")
            section("Probes for the usual connection keys (None = not set)")
            for k in PROBE_KEYS:
                def read(fn):
                    try:
                        return _show(k, fn(k))
                    except Exception as exc:
                        return f"error {type(exc).__name__}"
                out.append(f"{k:<34} preset: {read(pre.config_value):<24} full: {read(bundle.full_config_value)}")
        except Exception as exc:
            out.append(f"unavailable ({type(exc).__name__}: {str(exc)[:140]})")
    section("Saved slices (the G-code Live can pick from)")
    out.append("kept in: " + ("OrcaSlicer's storage folder for the plugin (an update leaves it alone)" if _STORAGE["root"] else _STORAGE["how"])
               + (f"; moved there from beside the plugin: {', '.join(_STORAGE['moved'][:8])}" if _STORAGE["moved"] else ""))
    out.extend(capture_facts())
    section("Permissions OrcaSlicer recorded for this plugin, and refusals it logged")
    out.extend(permission_facts())
    return "\n".join(out).strip("\n"), "\n".join(keys), len(keys)


def events_text():
    with _EVENT_LOCK:
        counts = sorted(_EVENT_COUNTS.items())
        rows = list(_EVENTS)[-40:]
    out = ["== Lifecycle events since this plugin loaded"]
    out.append("counts: " + (", ".join(f"{n} x{c}" for n, c in counts) if counts else "none yet"))
    if not rows:
        out.append("No device, print or preset events yet. Select your printer in the Device tab (and start or pause a print)."
                   " This list updates by itself.")
    for r in rows:
        extra = "".join(f"  {k}={r[k]}" for k in ("code", "name", "device_id", "job_id", "source", "msg") if r.get(k))
        out.append(f"{r['t']}  {r['event']:<18}{extra}")
    return "\n".join(out)


def probe_printer(host, serial, code, tls=True, port=BAMBU_PORT, wait=10.0, permission_retry=4.0, permission_tries=6):
    """Connect once the way Live does, ask for a full report and describe what came back (field names, the few values
    Live uses). A refusal says whether the operating system or OrcaSlicer's permission gate made it. The access code is
    never part of the text."""
    out, t0 = [], time.time()

    def step(text):
        out.append(f"[{time.time() - t0:4.1f}s] {text}")
    mqtt = MiniMqtt(host, port, "bblp", code, "playback-probe-" + uuid.uuid4().hex[:8], tls=tls)
    report, first = {}, None
    try:
        step(f"connecting to {host}:{port} ({'TLS' if tls else 'no TLS'})")
        refused = 0
        while True:
            try:
                mqtt.connect()
                break
            except MqttPermissionError as exc:
                refused += 1
                if exc.os_level or refused >= permission_tries:
                    raise
                step(f"refused while {exc.stage}, with no operating-system error code ({exc.detail}): this is OrcaSlicer's permission"
                     f" gate. Waiting {permission_retry:.0f}s for your answer to its prompt (attempt {refused} of {permission_tries})")
                time.sleep(permission_retry)
        step("connected; the access code was accepted")
        mqtt.subscribe(f"device/{serial}/report")
        mqtt.publish(f"device/{serial}/request", json.dumps({"pushing": {"sequence_id": "0", "command": "pushall"}}).encode())
        step("subscribed to the report topic and asked for a full status report")
        deadline = time.time() + wait
        while time.time() < deadline and not (first and report.get("gcode_state") is not None):
            mqtt.read_some()
            while True:
                pkt = mqtt.take()
                if pkt is None:
                    break
                if pkt[0] >> 4 != 3:
                    continue
                _topic, payload = MiniMqtt.publish_parts(*pkt)
                try:
                    body = json.loads(payload.decode("utf-8", "replace")).get("print")
                except (ValueError, AttributeError):
                    continue
                if isinstance(body, dict):
                    report.update(body)
                    first = first or time.time() - t0
            mqtt.tick()
    except MqttAuthError:
        step("the printer refused the access code")
    except (MqttPermissionError, PermissionError) as exc:
        if not isinstance(exc, MqttPermissionError):
            exc = MqttPermissionError("talking to the printer", exc)
        who = "the operating system" if exc.os_level else "OrcaSlicer's permission gate"
        step(f"refused by {who} while {exc.stage}: {exc.detail}")
        step(permission_message(exc))
    except Exception as exc:
        step(f"failed: {type(exc).__name__}: {str(exc)[:140]}")
    finally:
        mqtt.close()
    if first:
        step(f"first status report after {first:.1f}s with {len(report)} fields")
        out.append("fields: " + ", ".join(sorted(report)))
        out.append("values Live uses:")
        for k in ("gcode_state", "layer_num", "total_layer_num", "mc_percent", "mc_remaining_time", "mc_print_line_number", "subtask_name", "gcode_file",
                  "print_type", "stg_cur", "nozzle_temper", "nozzle_target_temper", "bed_temper", "bed_target_temper",
                  "cooling_fan_speed", "big_fan1_speed", "big_fan2_speed", "heatbreak_fan_speed", "print_error", "hms", "spd_lvl", "spd_mag"):
            out.append(f"  {k:<18} {report[k]!r}" if k in report else f"  {k:<18} (not in the report)")
        gear = report.get("fan_gear")
        if isinstance(gear, int) and not isinstance(gear, bool):         # the three fans packed in one number: a byte each, 0 to 255
            out.append(f"  fan_gear           {gear} = part {gear & 255}, aux {(gear >> 8) & 255}, chamber {(gear >> 16) & 255}"
                       " (each 0 to 255; the 0 to 15 values above are these divided by 17)")
        missing = [k for k in LIVE_NEEDS if k not in report]
        out.append("verdict: " + ("everything Live reads is there" if not missing else "missing " + ", ".join(missing)
                                  + (" (an idle printer may leave out the print fields; try again during a print)" if missing != ["gcode_state"] else "")))
    elif out and "connected;" in " ".join(out) and "failed" not in out[-1] and "refused" not in out[-1]:
        step("no status report arrived in time (is the printer in LAN mode, and is the serial number right?)")
    return "\n".join(out)


# The tab's icon: the logo (docs/logo.png) drawn simply, from src/tab_icon.svg. OrcaSlicer draws its tab icons with a small
# SVG reader (nanosvg) that ignores blur, CSS and gradients, so this one uses plain shapes and colours only.
TAB_ICON_SVG = r"""@@TAB_ICON@@"""
TAB_ICON_FALLBACK = "tab_preview_active"      # resources/images/tab_preview_active.svg, ships with OrcaSlicer


def tab_icon_path():
    """The full path of the tab's icon, written next to the plugin: OrcaSlicer takes a tab icon by name from its own
    images folder, or by full path from anywhere else. If the file can't be written, an icon that ships with OrcaSlicer.
    The name carries a fingerprint of the drawing: OrcaSlicer keeps every icon it loaded, by path, until it quits, so a
    changed icon needs a new path to show after a Reload. Icons of earlier builds are removed."""
    name = "tab_icon_" + hashlib.sha1(TAB_ICON_SVG.encode("utf-8")).hexdigest()[:8] + ".svg"
    path = os.path.join(PLUGIN_DIR, name)
    try:
        for old in glob.glob(os.path.join(PLUGIN_DIR, "tab_icon*.svg")):
            if os.path.basename(old) != name:
                try:
                    os.remove(old)
                except OSError:
                    pass
        try:
            with open(path, "r", encoding="utf-8") as handle:
                same = handle.read() == TAB_ICON_SVG
        except OSError:
            same = False
        if not same:
            with open(path + ".part", "w", encoding="utf-8") as handle:
                handle.write(TAB_ICON_SVG)
            os.replace(path + ".part", path)
        return path
    except Exception:
        return TAB_ICON_FALLBACK


def own_plugin_keys():
    """The keys OrcaSlicer may file this plugin's settings under: a local plugin's is its file name without .py, kept to
    letters, digits, _ - and . ; a plugin installed from Orca Cloud has its listing's UUID, a folder above it."""
    keys = [re.sub(r"[^A-Za-z0-9_.-]", "", os.path.splitext(os.path.basename(os.path.abspath(__file__)))[0])]
    parts = os.path.abspath(PLUGIN_DIR).split(os.sep)
    if "_subscribed" in parts:
        keys += [p for p in parts[parts.index("_subscribed") + 1:]
                 if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", p)]
    return keys


def old_tab_settings():
    """The settings this plugin's tab saved under an earlier name (OLD_TAB_NAMES), or for the released plugin, failing
    that, the local build's (LOCAL_BUILD_TABS), read from OrcaSlicer's config.json (read only; its data folder may be read
    without a permission prompt): (the name they were saved under, settings), or (None, None)."""
    root = _data_dir()
    if not root:
        return None, None
    try:
        with open(os.path.join(root, "orca_plugins", "config.json"), "r", encoding="utf-8") as handle:
            entries = (json.load(handle) or {}).get("config") or []
    except Exception:
        return None, None
    sources = [(own_plugin_keys(), OLD_TAB_NAMES)]
    if not VARIANT:                    # the released plugin: also the local build's settings, where that build is installed
        sources.append(([LOCAL_BUILD_KEY], LOCAL_BUILD_TABS))
    for keys, names in sources:
        for name in names:
            for entry in entries:
                if (isinstance(entry, dict) and entry.get("capability") == name and entry.get("plugin_key") in keys
                        and isinstance(entry.get("cap_config"), dict)):
                    return name, {k: v for k, v in entry["cap_config"].items() if k != CARRIED_KEY}
    return None, None


def set_data_dir(root):
    """Puts everything the plugin keeps between runs in root (see DATA_DIR)."""
    global DATA_DIR, CAPTURE_DIR, CAPTURE_FILE, CAPTURE_META, EXPORT_DIR, REC_DIR, REC_LOG, REC_KEPT_DIR, FEED_DIR
    DATA_DIR = root
    CAPTURE_DIR = os.path.join(root, ".captures")
    CAPTURE_FILE, CAPTURE_META = os.path.join(CAPTURE_DIR, "latest.gcode"), os.path.join(CAPTURE_DIR, "latest.json")
    EXPORT_DIR = os.path.join(root, "exports")
    REC_DIR = os.path.join(root, ".recordings")
    REC_LOG = os.path.join(REC_DIR, "log.json")
    REC_KEPT_DIR = os.path.join(root, ".recordings_kept")
    FEED_DIR = os.path.join(root, ".feeds")


def move_data(src, dst, names=DATA_NAMES):
    """What an earlier version kept beside the plugin goes to the storage folder: each folder moved whole when the storage folder has none
    yet, otherwise each file or folder in it that the storage folder lacks (the same name there is the newer: it is kept). The same disk, so
    a rename, however large the G-code. Returns what was moved, as names."""
    moved = []
    for name in names:
        a, b = os.path.join(src, name), os.path.join(dst, name)
        if not os.path.isdir(a):
            continue
        try:
            if not os.path.exists(b):
                os.replace(a, b); moved.append(name); continue
            for child in os.listdir(a):
                if not os.path.exists(os.path.join(b, child)):
                    os.replace(os.path.join(a, child), os.path.join(b, child)); moved.append(name + "/" + child)
            shutil.rmtree(a, ignore_errors=True)         # (what is left had a newer copy in the storage folder)
        except OSError:
            pass                                        # (another window moved it just now, or a file is in use: it stays, and is tried next time)
    return moved


_STORAGE = {"root": "", "how": "not asked yet", "moved": []}


def use_storage():
    """Asks OrcaSlicer for the plugin's storage folder (from a plugin callback: it knows then which plugin asks) and keeps the plugin's files
    there from now on. Outside OrcaSlicer, in an OrcaSlicer without the call, or a cloud copy before the user is signed in, they stay beside
    the plugin as before. Safe to call again: once it has the folder it does nothing."""
    if _STORAGE["root"]:
        return _STORAGE["root"]
    try:
        host = getattr(orca, "host", None)
        plugin = getattr(host, "plugin", None) if host is not None else None
        ask = getattr(plugin, "storage", None) if plugin is not None else None
        if not callable(ask):
            _STORAGE["how"] = "this OrcaSlicer has no storage folder for plugins: kept beside the plugin"
            return ""
        root = os.path.abspath(str(ask()))
        if not root or os.path.normcase(root) == os.path.normcase(PLUGIN_DIR):
            _STORAGE["how"] = "OrcaSlicer's storage folder is the plugin's own"
            return ""
        os.makedirs(root, exist_ok=True)
        _STORAGE["moved"] = move_data(PLUGIN_DIR, root)
        set_data_dir(root)
        _STORAGE["root"], _STORAGE["how"] = root, "OrcaSlicer's storage folder for the plugin"
        return root
    except Exception as exc:            # (a cloud copy before the user is signed in; anything else: as before)
        _STORAGE["how"] = f"kept beside the plugin: {type(exc).__name__}: {str(exc)[:120]}"
        return ""


def _data_dir():
    """OrcaSlicer's data folder: the parent of orca_plugins, which this plugin's folder sits under."""
    path = os.path.abspath(PLUGIN_DIR)
    while True:
        parent, name = os.path.split(path)
        if name == "orca_plugins":
            return parent
        if not name or parent == path:
            return None
        path = parent


def permission_facts():
    """What OrcaSlicer has recorded for this plugin (the grants in its sidecar file) and the latest refusals it logged."""
    out = []
    side = os.path.join(PLUGIN_DIR, ".install_state.json")
    try:
        with open(side, "r", encoding="utf-8") as handle:
            perms = (json.load(handle) or {}).get("permissions", {})
        if not perms:
            out.append("grants: none recorded")
        for key in sorted(perms):
            out.append(f"grants {key}: {perms[key] if perms[key] else '(none)'}")
    except FileNotFoundError:
        out.append("no .install_state.json in the plugin folder: nothing granted, or OrcaSlicer keeps it elsewhere")
    except Exception as exc:
        out.append(f".install_state.json unreadable ({type(exc).__name__}: {str(exc)[:100]})")
    root = _data_dir()
    try:
        logs = sorted(glob.glob(os.path.join(root, "log", "python_*.log")), key=os.path.getmtime, reverse=True) if root else []
        if not logs:
            out.append("Python log: not found")
        else:
            with open(logs[0], "rb") as handle:
                handle.seek(0, os.SEEK_END)
                handle.seek(max(0, handle.tell() - 400_000))
                text = handle.read().decode("utf-8", "replace")
            lines = [ln.strip()[:230] for ln in text.splitlines() if "AUDIT BLOCKED" in ln]
            out.append(f"refusals logged in {os.path.basename(logs[0])}: {len(lines)}" + (" (the last ones follow)" if lines else ""))
            out.extend("  " + ln for ln in lines[-8:])
    except Exception as exc:
        out.append(f"Python log unreadable ({type(exc).__name__}: {str(exc)[:100]})")
    return out


_DIAG_HTML = r"""<!doctype html><html><head><meta charset="utf-8"><style>
body { margin: 0; padding: 12px 14px 18px; font: 12.5px/1.45 var(--orca-font, system-ui, sans-serif); background: var(--orca-bg, #1e2023); color: var(--orca-fg, #e6e8ea); }
h3 { margin: 14px 0 4px; font-size: 12.5px; }
h3:first-of-type { margin-top: 4px; }
.bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 6px; }
input { background: var(--orca-bg, #1e2023); color: inherit; border: 1px solid var(--orca-border, #3a3e43); border-radius: 6px; padding: 4px 7px; width: 150px; font: inherit; }
button { font: inherit; padding: 4px 11px; border-radius: 7px; border: 1px solid var(--orca-border, #3a3e43); background: rgba(127,137,142,.15); color: inherit; cursor: pointer; }
button.primary { background: var(--orca-accent, #009688); color: var(--orca-accent-fg, #fff); border-color: transparent; }
button:disabled { opacity: .5; cursor: default; }
pre { white-space: pre-wrap; word-break: break-word; user-select: text; -webkit-user-select: text; font: 11.5px/1.45 ui-monospace, Menlo, Consolas, monospace;
      background: rgba(127,137,142,.12); border-radius: 8px; padding: 9px 11px; margin: 4px 0 6px; }
.muted { color: var(--orca-muted, #98a0a8); } #flash { margin-left: 4px; }
</style></head><body>
<div class="bar"><button id="refresh" class="primary">Refresh</button><button id="copy">Copy the report</button><span id="flash" class="muted"></span></div>
<div class="muted">Secret values are never shown and serial numbers are shortened. A copy of this report is also saved in the plugin's folder.</div>
<h3>What OrcaSlicer exposes</h3><pre id="snap">loading…</pre>
<h3>Events (select your printer in the Device tab, start or pause a print: new lines appear here)</h3><pre id="evs"></pre>
<h3>Printer link test</h3>
<div class="bar"><input id="host" placeholder="printer address"><input id="serial" placeholder="serial number"><input id="code" type="password" placeholder="access code">
<button id="probeBtn">Test the link</button><button id="camTest">Test the camera</button></div>
<div class="muted">Empty fields use the settings saved for Live. Nothing typed here is saved. The camera test needs only the address and the access code (close the camera view in the Device tab first).</div>
<pre id="probe">(not run)</pre>
<h3>Camera test</h3><pre id="cam">(not run)</pre>
<details><summary>All keys of the current printer preset (<span id="kc">0</span>)</summary><div class="bar"><button id="copyKeys">Copy the key names</button></div><pre id="keys"></pre></details>
<script>
const $ = (id) => document.getElementById(id), S = { snap: '', evs: '', probe: '', cam: '', keys: '' };
function render() { $('snap').textContent = S.snap; $('evs').textContent = S.evs; $('probe').textContent = S.probe || '(not run)'; $('cam').textContent = S.cam || '(not run)'; $('keys').textContent = S.keys; }
function flash(t) { $('flash').textContent = t; setTimeout(() => { $('flash').textContent = ''; }, 2500); }
function copy(t) {
  const fallback = () => { const a = document.createElement('textarea'); a.value = t; document.body.appendChild(a); a.select();
    try { document.execCommand('copy'); flash('Copied'); } catch (e) { flash('Select the text and copy it by hand'); } a.remove(); };
  try { navigator.clipboard.writeText(t).then(() => flash('Copied'), fallback); } catch (e) { fallback(); }
}
orca.onMessage((m) => {
  if (m.type === 'init') { $('host').value = m.host || ''; $('serial').placeholder = m.serial ? 'saved: ' + m.serial : 'serial number'; $('code').placeholder = m.has_code ? 'saved' : 'access code'; }
  else if (m.type === 'snapshot') { S.snap = m.text; S.keys = m.keys; $('kc').textContent = m.keycount; }
  else if (m.type === 'events') S.evs = m.text;
  else if (m.type === 'probe') { S.probe = m.text; $('probeBtn').disabled = !!m.busy; }
  else if (m.type === 'camera') { S.cam = m.text; $('camTest').disabled = !!m.busy; }
  render();
});
$('refresh').onclick = () => orca.postMessage({ cmd: 'refresh' });
$('probeBtn').onclick = () => orca.postMessage({ cmd: 'probe', host: $('host').value.trim(), serial: $('serial').value.trim(), code: $('code').value.trim() });
$('camTest').onclick = () => orca.postMessage({ cmd: 'probe_camera', host: $('host').value.trim(), serial: $('serial').value.trim(), code: $('code').value.trim() });
$('copy').onclick = () => copy([S.snap, S.evs, '== Printer link test\n' + (S.probe || '(not run)'), '== Camera test\n' + (S.cam || '(not run)')].join('\n\n'));
$('copyKeys').onclick = () => copy(S.keys);
orca.postMessage({ cmd: 'ready' });
</script></body></html>"""


class PlaybackDiagnostics(orca.script.ScriptPluginCapabilityBase):
    """Local build only. Run it from the Plugins window: opens a window that shows what OrcaSlicer lets this plugin
    see (API names, the current printer preset's connection-looking keys, device and print events) and can test the
    link to the printer. Read-only; secrets are never displayed."""

    def __init__(self):
        super().__init__()
        self.win = None
        self.path = None
        self.snap, self.keys, self.probe_text, self.camera_text = "", "", "", ""

    def get_name(self):
        return DIAG_NAME

    def on_load(self):
        _DIAG["cap"] = self

    def on_unload(self):
        if _DIAG["cap"] is self:
            _DIAG["cap"] = None

    def execute(self):
        try:
            try:
                self.path = os.path.join(orca.host.plugin.storage(), "diagnostics.txt")
            except Exception:
                self.path = None
            if self.win is not None and self.win.is_open():
                self.send_all()
                return orca.ExecutionResult.success("The diagnostics window is already open; it was refreshed.")
            self.win = orca.host.ui.create_window(html=_DIAG_HTML, title=DIAG_NAME, on_message=self.on_message, on_close=self.on_close)
            return orca.ExecutionResult.success("Diagnostics window opened.")
        except Exception as exc:
            return orca.ExecutionResult.failure(orca.PluginResult.RecoverableError, f"Could not open the diagnostics window: {str(exc)[:200]}")

    def on_close(self, *args):
        self.win = None

    def post(self, payload):
        try:
            if self.win is not None:
                self.win.post(payload)
        except Exception:
            pass

    def saved_live(self):
        page = _PAGE
        return active_printer(page.config_dict().get(LIVE_KEY)) if page is not None else {}

    def send_all(self):
        saved = self.saved_live()
        self.post({"type": "init", "host": saved.get("host", ""), "serial": _mask(saved.get("serial", "")), "has_code": bool(saved.get("code"))})
        self.snap, self.keys, count = diag_snapshot()
        self.post({"type": "snapshot", "text": self.snap, "keys": self.keys, "keycount": count})
        self.post({"type": "events", "text": events_text()})
        self.post({"type": "probe", "text": self.probe_text, "busy": False})
        self.post({"type": "camera", "text": self.camera_text, "busy": False})
        self.save_file()

    def save_file(self):
        if not self.path:
            return
        try:
            body = "\n\n".join([self.snap, events_text(), "== Printer link test\n" + (self.probe_text or "(not run)"),
                                "== Camera test\n" + (self.camera_text or "(not run)"),
                                "== All keys of the current printer preset\n" + self.keys])
            with open(self.path, "w", encoding="utf-8") as handle:
                handle.write(body + "\n")
        except Exception:
            pass

    def on_message(self, msg):
        if not isinstance(msg, dict):
            return
        cmd = msg.get("cmd")
        try:
            if cmd in ("ready", "refresh"):
                self.send_all()
            elif cmd == "probe":
                self.start_probe(msg)
            elif cmd == "probe_camera":
                self.start_camera_probe(msg)
        except Exception as exc:
            self.post({"type": "probe", "text": f"Diagnostics error: {type(exc).__name__}: {str(exc)[:160]}", "busy": False})

    def start_probe(self, msg):
        saved = self.saved_live()
        host = str(msg.get("host") or saved.get("host") or "").strip()
        serial = str(msg.get("serial") or saved.get("serial") or "").strip()
        code = str(msg.get("code") or saved.get("code") or "").strip()
        problems = []
        if not _HOST_RE.match(host):
            problems.append("no valid printer address (an IP like 192.168.1.50)")
        if not _SERIAL_RE.match(serial):
            problems.append("no valid serial number (letters and digits)")
        if not 4 <= len(code) <= 64:
            problems.append("no access code")
        if problems:
            self.probe_text = "Cannot test yet: " + "; ".join(problems) + "."
            self.post({"type": "probe", "text": self.probe_text, "busy": False})
            return
        self.probe_text = f"testing {host} (serial {_mask(serial)}) ..."
        self.post({"type": "probe", "text": self.probe_text, "busy": True})
        threading.Thread(target=self.probe_worker, args=(host, serial, code), daemon=True, name="playback-probe").start()

    def start_camera_probe(self, msg):
        saved = self.saved_live()
        host = str(msg.get("host") or saved.get("host") or "").strip()
        code = str(msg.get("code") or saved.get("code") or "").strip()
        problems = []
        if not _HOST_RE.match(host):
            problems.append("no valid printer address (an IP like 192.168.1.50)")
        if not 4 <= len(code) <= 64:
            problems.append("no access code")
        if problems:
            self.camera_text = "Cannot test yet: " + "; ".join(problems) + "."
            self.post({"type": "camera", "text": self.camera_text, "busy": False})
            return
        self.camera_text = f"testing the camera of {host} ..."
        self.post({"type": "camera", "text": self.camera_text, "busy": True})
        threading.Thread(target=self.camera_worker, args=(host, code), daemon=True, name="playback-camprobe").start()

    def camera_worker(self, host, code):
        try:
            serial = str(self.saved_live().get("serial") or "")
            text = probe_video_camera(host, code) if camera_kind(serial) == "rtsp" else probe_camera(host, code)
        except Exception as exc:
            text = f"failed: {type(exc).__name__}: {str(exc)[:160]}"
        self.camera_text = f"target {host} (access code not shown)\n" + text
        self.save_file()
        self.post({"type": "camera", "text": self.camera_text, "busy": False})

    def probe_worker(self, host, serial, code):
        try:
            text = probe_printer(host, serial, code)
        except Exception as exc:
            text = f"failed: {type(exc).__name__}: {str(exc)[:160]}"
        self.probe_text = f"target {host}, serial {_mask(serial)} (access code not shown)\n" + text
        self.save_file()                 # first, so that a finished test is always in the saved report
        self.post({"type": "probe", "text": self.probe_text, "busy": False})

    def on_lifecycle_event(self, event, ctx):
        try:
            name = _enum_name(event)
            with _EVENT_LOCK:
                _EVENT_COUNTS[name] = _EVENT_COUNTS.get(name, 0) + 1
                if name not in DIAG_EVENT_NAMES:
                    return
                _EVENTS.append({"t": time.strftime("%H:%M:%S"), "event": name, "code": _enum_name(getattr(ctx, "code", None)),
                                "name": _mask(getattr(ctx, "name", "")), "device_id": _mask(getattr(ctx, "device_id", "")),
                                "job_id": str(getattr(ctx, "job_id", "") or ""), "source": str(getattr(ctx, "source", "") or ""),
                                "msg": str(getattr(ctx, "msg", "") or "")[:80]})
                del _EVENTS[:-200]
            self.post({"type": "events", "text": events_text()})
        except Exception:
            pass


@orca.plugin
class PlaybackPlugin(orca.base):
    def register_capabilities(self):
        use_storage()                     # first: the G-code, recordings and kept prints of earlier runs are there
        declare_read_grants()
        orca.register_capability(PlaybackPage)
        orca.register_capability(PlaybackCapture)
        if VARIANT:                       # the diagnostics are for the local build only
            orca.register_capability(PlaybackDiagnostics)
