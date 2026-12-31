"""Assemble the standalone page and the OrcaSlicer plugin file from src/.

  npm install                -> fetches three.js r147 into node_modules/
  python build.py            -> dist/playback.html (standalone) and dist/orca_playback.py (plugin)
  python build.py --local    -> dist/orca_playback_local.py only: the same plugin under its own name
                                ("Real-time G-code Monitor Local", tab "Playback Local"), so it can be installed
                                next to the published one and told apart from it
"""
import argparse
import base64
import pathlib
import sys
import zlib

_args = argparse.ArgumentParser(description=__doc__.split("\n")[0])
_args.add_argument("--local", action="store_true", help="build the separately named local copy of the plugin")
ARGS = _args.parse_args()
VARIANT_ID = "local" if ARGS.local else ""            # shows up in the page (preferences key, about line)
VARIANT_LABEL = " Local" if ARGS.local else ""        # appended to the plugin, tab and capture names
# A local build carries a build number so it is easy to recognise. The number is written by hand in src/local_build.txt, next to the
# version in src/changelog.json, and is raised whenever the code changes. Building only READS it: compiling never changes it, so
# building twice gives the same number and the number always says which state of the code a build is.
BUILD_FILE = pathlib.Path(__file__).parent / "src" / "local_build.txt"


def _build_number():
    try:
        lines = [ln.strip() for ln in BUILD_FILE.read_text(encoding="utf-8").splitlines()]
    except OSError as exc:
        sys.exit(f"build.py --local needs the build number in {BUILD_FILE} ({exc})")
    for ln in lines:
        if ln and not ln.startswith("#"):
            if ln.isdigit() and int(ln) > 0:
                return str(int(ln))
            break
    sys.exit(f"{BUILD_FILE} must hold the build number: a whole number above 0 on a line of its own (lines starting with # are notes)")


BUILD = _build_number() if ARGS.local else ""
VARIANT_NOTE = (" Local build: also follows a running print on a Bambu Lab printer (Live). Build " + BUILD + "." if ARGS.local else "")
OUT_NAME = "orca_playback_local.py" if ARGS.local else "orca_playback.py"

ROOT = pathlib.Path(__file__).parent
SRC = ROOT / "src"
DIST = ROOT / "dist"
DIST.mkdir(exist_ok=True)

THREE = ROOT / "node_modules" / "three"   # npm install (three@0.147.0, pinned in package.json)
VENDOR_FILES = [
    THREE / "build/three.min.js",
    THREE / "examples/js/lines/LineSegmentsGeometry.js",
    THREE / "examples/js/lines/LineMaterial.js",
    THREE / "examples/js/lines/LineSegments2.js",
]
vendor = "\n;\n".join(p.read_text(encoding="utf-8") for p in VENDOR_FILES)
vendor = "/* three.js r147 (MIT License, Copyright 2010-2022 Three.js Authors) */\n" + vendor

# export: video muxers and encoders, the GIF encoder (see README for licences)
NM = ROOT / "node_modules"
gifenc = (NM / "gifenc/dist/gifenc.js").read_text(encoding="utf-8")   # CommonJS: give it an exports object
def strip_map(js):
    return "\n".join(l for l in js.split("\n") if not l.startswith("//# sourceMappingURL="))
# an ES module: drop the export line, keep the factory it defines
webm_glue = strip_map((NM / "webm-wasm/dist/webm-wasm.js").read_text(encoding="utf-8")).replace("export default Module;", "")
EXPORT_LIBS = [
    "/* mp4-muxer 5.2.2 (MIT License, Copyright (c) 2023 Vanilagy) */\n" + (NM / "mp4-muxer/build/mp4-muxer.js").read_text(encoding="utf-8"),
    "/* webm-muxer 5.1.4 (MIT License, Copyright (c) 2022 Vanilagy) */\n" + (NM / "webm-muxer/build/webm-muxer.js").read_text(encoding="utf-8"),
    "/* gifenc 1.0.3 (MIT License, Copyright (c) 2017 Matt DesLauriers) */\n"
    "window.gifenc = (function () { var exports = {}, module = { exports: exports };\n" + gifenc + "\nreturn module.exports; })();",
]
# The video encoders are big (~2 MB). OrcaSlicer loads the page with WebView2's NavigateToString,
# which takes at most 2 MB of HTML, so in the plugin they are not part of the page: the page asks
# the plugin for them the first time an MP4/WebM is exported. The standalone page has them inline.
ENCODER_LIBS = [
    # H.264 MP4 without WebCodecs (OrcaSlicer's page): minih264 (public domain) + libmp4v2 (MPL 1.1)
    "/* h264-mp4-encoder 1.0.12 (MIT License, Copyright (c) 2020 Trevor Sundberg); includes minih264 (CC0/public domain)"
    " and libmp4v2 (Mozilla Public License 1.1, source: https://github.com/TrevorSundberg/libmp4v2) */\n"
    + strip_map((NM / "h264-mp4-encoder/embuild/dist/h264-mp4-encoder.web.js").read_text(encoding="utf-8")),
    # VP8 WebM without WebCodecs: libvpx (BSD) + libwebm (BSD), wrapped by webm-wasm (Apache-2.0)
    "/* webm-wasm 0.4.1 (Apache License 2.0, Copyright 2018 Google Inc.); includes libvpx and libwebm (BSD-3-Clause) */\n"
    "window.webmWasmFactory = (function () {\n" + webm_glue + "\nreturn Module; })();\n"
    "window.WEBM_WASM_B64 = '" + base64.b64encode((NM / "webm-wasm/dist/webm-wasm.wasm").read_bytes()).decode("ascii") + "';",
]
vendor = vendor + "\n;\n" + "\n;\n".join(EXPORT_LIBS)
encoders = "\n;\n".join(ENCODER_LIBS)
assert "</script" not in encoders.lower(), "encoders contain a closing script tag"
import json as _json
core = (SRC / "core.js").read_text(encoding="utf-8")
core = "window.PLAYBACK_VARIANT = " + _json.dumps(VARIANT_ID) + ";\nwindow.PLAYBACK_BUILD = " + _json.dumps(BUILD) + ";\nwindow.PLAYBACK_ABOUT = " + _json.dumps(_json.loads((SRC / "changelog.json").read_text(encoding="utf-8")), ensure_ascii=False) + ";\n" + core
app = (SRC / "app.js").read_text(encoding="utf-8")
page = (SRC / "page.html").read_text(encoding="utf-8")

for name, text in (("vendor", vendor), ("core", core), ("app", app)):
    assert "</script" not in text.lower(), f"{name} contains a closing script tag"


def assemble(vendor_js):
    return (page.replace("/*@@VENDOR@@*/", vendor_js)
                .replace("/*@@CORE@@*/", core)
                .replace("/*@@APP@@*/", app))


if not ARGS.local:
    (DIST / "playback.html").write_text(assemble(vendor + "\n;\n" + encoders), encoding="utf-8")

# ---- plugin: the page template and app code stay readable; three.js ships compressed
template = page.replace("/*@@CORE@@*/", core).replace("/*@@APP@@*/", app)
assert "'''" not in template and '"""' not in template
vendor_b64 = base64.b64encode(zlib.compress(vendor.encode("utf-8"), 9)).decode("ascii")
vendor_wrapped = "\n".join(vendor_b64[i:i + 100] for i in range(0, len(vendor_b64), 100))
enc_b64 = base64.b64encode(zlib.compress(encoders.encode("utf-8"), 9)).decode("ascii")
enc_wrapped = "\n".join(enc_b64[i:i + 100] for i in range(0, len(enc_b64), 100))
page_bytes = len(template.replace("/*@@VENDOR@@*/", vendor, 1).encode("utf-8"))
PAGE_LIMIT = 1_900_000      # WebView2 NavigateToString refuses more than 2 MB; keep a margin
assert page_bytes < PAGE_LIMIT, f"the plugin page is {page_bytes} bytes; WebView2 loads at most 2 MB"

import json
log = json.loads((SRC / "changelog.json").read_text(encoding="utf-8"))
log_text = "\n".join(f"{e['version']} ({e['date']})\n" + "\n".join(f"  - {c}" for c in e["changes"]) for e in log["entries"])
plugin = (SRC / "plugin.py").read_text(encoding="utf-8")
plugin = (plugin.replace("@@VERSION@@", log["version"])
                .replace("@@VARIANT@@", VARIANT_LABEL)
                .replace("@@DESC_TAIL@@", VARIANT_NOTE)
                .replace("@@BUILD@@", BUILD)
                .replace("@@TAB_ICON@@", (SRC / "tab_icon.svg").read_text(encoding="utf-8").strip())
                .replace("@@CHANGELOG_TEXT@@", log_text)
                .replace("@@CHANGELOG_JSON@@", json.dumps(log, ensure_ascii=False, indent=1)))
plugin = plugin.replace("@@PAGE_TEMPLATE@@", template).replace("@@VENDOR_B64@@", vendor_wrapped).replace("@@ENCODERS_B64@@", enc_wrapped)
out = DIST / OUT_NAME
out.write_text(plugin, encoding="utf-8")
if not ARGS.local:
    print("wrote", DIST / "playback.html", (DIST / "playback.html").stat().st_size, "bytes")
print("wrote", out, out.stat().st_size, "bytes; its page is", page_bytes, "bytes (limit 2 MB)" + ("; local build number " + BUILD if ARGS.local else ""))
