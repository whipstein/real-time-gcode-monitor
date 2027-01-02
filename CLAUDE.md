# CLAUDE.md

Instructions for Claude Code working in this repository. Read `docs/HANDOFF.md` too: it has the state of the work, the history of the
recent builds, the open items and what each part of the code does.

## What this is

An OrcaSlicer (2.5.x) Python plugin that adds a **Playback** tab: a three.js player that replays sliced G-code in real time, follows a
print running on a Bambu Lab printer (**Live**, over the printer's LAN MQTT), shows the printer's camera, and learns how long the printer
really takes. Version 2 is **Real-time G-code Monitor** (repo `real-time-gcode-monitor`), Matt's independent continuation of NickChung's `Chungchiyu/real-gcode-playback` (MIT: keep the LICENSE notice), extended for his Bambu Lab **A1** and **X2D** (two nozzles, heated
chamber). Matt is an RF engineer who builds and tests everything on his Mac (Apple Silicon); he reads code but wants finished, tested builds.

## Layout

```
src/core.js        G-code parser, motion planner, slicer alignment, Live tracker, learned timing (no DOM; runs in node and in a worker)
src/app.js         the page: three.js scene, timeline, HUD, printer card, Live, camera, options, problem report, background learning
src/page.html      layout and CSS (the core and app are inlined into it by build.py)
src/plugin.py      the OrcaSlicer plugin: Pages tab, capture step, Live feed (MQTT), camera (JPEG and RTSPS/H.264), local stream server,
                   background recorders, slice history, plate files, diagnostics (local build)
src/changelog.json version + in-app changelog (changing "version" on main RELEASES: see below)
src/local_build.txt the local build number, raised by hand for every change
build.py           writes dist/orca_playback.py, dist/playback.html; --local writes dist/orca_playback_local.py (its own name and tab)
test/              node tests (core), Playwright page tests (mock `orca` in test/mock), plugin tests (stub MQTT broker, RTSP server)
tools/             replay_debug.js (replays a Live debug recording through core.js), deploy_local.py (installs the local build)
```

`plugin.py` is a template (placeholders filled by build.py): only `dist/*.py` can be byte-compiled. Never edit `dist/` by hand.

## Build and test

```
npm install                                   # once: three.js r147 and the export libraries (build time only)
python3 build.py && python3 build.py --local  # both builds
cd test && bash run_all.sh                    # everything; ~25 min. Needs node, python3, playwright + chromium
node test/<name>.js  /  cd test && python3 <name>.py     # one test
```

- Page tests run Chromium with `--use-gl=swiftshader --enable-webgl --ignore-gpu-blocklist`; tests that fetch the plugin's local server
  (127.0.0.1) also need `--disable-features=LocalNetworkAccessChecks,PrivateNetworkAccessSendPreflights,PrivateNetworkAccessRespectPreflightResults,BlockInsecurePrivateNetworkRequests`.
- `run_all.sh` stops at the first failure (`set -e`). A few page tests are timing-sensitive under load (coast_page_test, send_plate_test):
  rerun one alone before suspecting a change.
- `PLAYBACK_DIST=orca_playback_local.py python3 <plugin test>` runs a plugin test against the local build.

## How changes are made here (keep doing it this way)

1. Read the code you are changing; reuse the existing helpers (there are many: see HANDOFF).
2. Change `src/`, raise `src/local_build.txt` by one, rebuild both builds.
3. Add or extend a test for the change. Check the test bites: break the new line on purpose and see the test fail (a small "mutation"
   check), then restore it.
4. Run the full suite before handing over.
5. Matt deploys `dist/orca_playback_local.py` with `python3 tools/deploy_local.py --build` and a right-click **Reload** in OrcaSlicer's
   Plugins window. Tell him the build number and what to check on the printer.
6. Commit and push to `main` after every finished update, without waiting to be asked (Matt's standing instruction, 10 Dec 2026).
   Don't change the version in `src/changelog.json` while doing so (see Releasing below).

Style: comments and user-facing text are plain English, full sentences, no jargon (the existing code is the model: comments explain why,
in the printer's terms). Problem-report lines go in `reportText()` (app.js) and `report_text()` / `activity()` (plugin.py); add a line for
anything new that can go wrong. Never put access codes, printer addresses or full serial numbers in reports (`_mask()`).

## Things that bite

- **Releasing:** a push to `main` that changes `"version"` in `src/changelog.json` creates a GitHub release (if the `RELEASE_TOKEN`
  secret is set); publishing the release uploads it to the plugin's own Orca Cloud listing (`publish-orcacloud.yml`, once the
  repository variable `ORCA_CLOUD_PUBLISH_URL` is set; skipped until then). Change the version only when Matt asks for a release (2.1.0 is current); the build number in `src/local_build.txt` goes up with every change.
- **Where files go:** anything kept between runs (`.captures`, `.recordings`, `.recordings_kept`, `.feeds`, `exports`) lives in
  `DATA_DIR`, OrcaSlicer's storage folder for the plugin (`orca.host.plugin.storage()`, set by `use_storage` at load), never beside the
  plugin: an Orca Cloud update deletes the plugin's folder. New kept files get a path from `set_data_dir`, and a folder default is `None`.
- **OrcaSlicer's permission gate:** file and network access outside the plugin's folder prompts the user (off the main thread the first
  attempt is refused while the prompt is open). Background work must never touch paths that prompt. The temp folder tree is granted at load
  (`declare_read_grants`).
- **Messages to the page are scripts OrcaSlicer evaluates**: big payloads leak memory in the web view. Camera data, background-learning
  files and the G-code the tab shows go over the plugin's local stream server (`CameraHub`, 127.0.0.1, random token), not messages. The
  G-code falls back to chunked messages only when the tab cannot read the server (`gcode_fallback`). Page tests that load G-code from the
  real plugin need the local-network Chromium flags (see Build and test).
- **The UI thread:** `on_message` runs on OrcaSlicer's UI thread; anything slow goes to a thread. `_note_time` records how long each
  message took (diagnostics).
- **Two printers:** printers are saved as `p1`, `p2`...; learned timing is keyed `p1:a|2` (printer : aligned/planner | speed level).
  Sends carry the printer's serial (`device_id`); a slice is tied to the printer it was sent to.
- **The repo lives in iCloud Drive on Matt's Mac** (`~/Documents/Documents - MacBook Pro (3)/sandbox/real-gcode-playback`). iCloud
  offloads files and makes conflict copies (`file 2.py`). Prefer a clone outside iCloud.
