# Handoff: state of version 2.0.0 (local build 76, 4 Dec 2026)

This picks up where a long Claude session left off. It worked in builds: each one a tested change Matt deployed to OrcaSlicer 2.5.1 on
his Mac and tried on his printers. Read `CLAUDE.md` first for how to build, test and ship a change.

## Matt's setup

- **Printers:** Bambu Lab **A1** (`p1`, serial `039…3470`, AMS Lite, JPEG camera on port 6000) and **X2D** (`p2`, serial `20P…0281`: two
  nozzles, heated chamber, air duct heating/cooling modes, H.264 camera over RTSPS port 322, needs *LAN Only Liveview* on).
- **OrcaSlicer 2.5.1** on macOS (Apple Silicon); the plugin runs inside it (Python 3.12). The local build `orca_playback_local.py`
  installs as **Playback Local** with its own tab, next to the published plugin.
- **Repo on the Mac:** `~/Documents/Documents - MacBook Pro (3)/sandbox/real-gcode-playback` (iCloud Drive). It started as a clone of
  `Chungchiyu/real-gcode-playback`; version 2.0.0 is an independent continuation (no pull requests upstream) named **Real-time G-code Monitor**, to live in Matt's own
  GitHub repository `real-time-gcode-monitor`. Keep NickChung's MIT notice in LICENSE.

## What 2.0.0 adds (builds 57-73, on top of the original v1.6.0)

| Build | What |
|---|---|
| 57 | **Cam view** is a normal view (a camera pose matching the printer's camera), not an inset |
| 58 | One read grant for OrcaSlicer's temp folder (no repeated prompts); learned timing transfers between speed modes; view buttons light only for the view shown |
| 59 | Multi-plate projects: the plate sent is the one shown (no "ghost" of another plate) |
| 60 | **Several printers**: a picker beside Live; learned timing, Cam view and settings kept per printer |
| 61 | HMS levels: only fatal/serious (or serious while halted) raise the error overlay; the badge tooltip lists notices |
| 62 | **Video cameras** (X1/H2/P2/X2D): RTSPS + H.264, decoded in the page with WebCodecs |
| 63 | **Two printers at once**: sends tied to the printer they went to; Live picks that printer's print |
| 64 | **Memory leak fixed**: camera data moved off OrcaSlicer's message channel onto a local stream server (`CameraHub`) |
| 65 | **Background learning**: every print on every saved printer is recorded while OrcaSlicer runs and learned from when the tab is next open (option to turn it off) |
| 66 | End of print: the clock waits at the last printed line until the printer reports finished; a percent with no marker in the file no longer pins the clock to the end |
| 67 | G-code OrcaSlicer exports to its temp folder is saved at once (opened G-code files, projects without the capture step); a send no slice fits is tied to nothing rather than to another printer's print |
| 68 | **X2D timing**: the slicer's estimate leaves out the X2D's end-of-print air purification waits, and aligning to it squeezed the last ~40% of every X2D print into seconds; fixed. J1/J2 flag blocks timed once. The X2D's start learned |
| 69 | Chamber temperature on the printer card (X2D/H2 `device.ctc`, X1 `chamber_temper`) |
| 70 | The last slice sent to *each* printer is kept; a project sliced over and over keeps only its newest slicing; a recording finds its slice by what was sent to its printer just before it started |
| 71 | X2D fan names follow its air duct mode (Part, Left (heating) / Left aux, Right (filter) / Right aux, Exhaust); its right fan read from `device.airduct.parts` id 160 |
| 72 | **X2D two nozzles**: left/right nozzle temperatures (bold = printing); nozzle switches shown and timed as switches (machine_tool_change_time), not filament changes |

Build 73 only raised the version to 2.0.0. Build 74 renamed the project **Real-time G-code Monitor** (plugin names "Real-time G-code
Monitor" / "… Local", page title, about line, package.json, docs). On purpose it did **not** rename the dist files
(`orca_playback*.py`: OrcaSlicer keys a local plugin's saved config by the entry file's stem, so a new stem would lose saved printers,
access codes, learned timing and settings), the tab and capture capability names ("Playback", "Playback capture": process presets
refer to the capture step by name) or the localStorage key. `tools/deploy_local.py` also accepts an install still named
"Real G-code Playback Local". User-facing notes are in `CHANGELOG.md` and `src/changelog.json` (v2.0.0).

## Since 2.0.0 (unreleased)

| Build | What |
|---|---|
| 75 | **G-code over the local server.** `transfer` reads the file, hands the bytes to `CameraHub.share_data` (served from memory, once, then dropped) and posts `gcode_begin` with a `url`; the page reads it (`gcodeRead`: size check, 20 s stall limit) and on any failure sends `gcode_fallback`, and the plugin re-sends that file in chunks the old way. Reports: "G-code from the plugin" (tab), "G-code to the tab" (plugin). Tests: `gcode_stream_page_test.py` (new), `camera_hub_test.py`, `live_capture_test.py`; every page test that loads G-code from the real plugin (`sent_page_test`, `model_page_test`, `shell_pieces_page_test`, `plugin_harness`, `harness2`, `plugin_export_e2e`) now launches Chromium with the local-network flags |
| 76 | **Prints sent from Bambu Studio** (or Bambu Handy, Bambu's cloud, the printer's screen): OrcaSlicer never sees them, so the G-code comes from the printer over FTPS (`fetch_from_printer`). It now lists every folder (`/cache` for cloud prints, `/` for LAN sends, `/sdcard/cache`) with LIST (`printer_files`, `parse_list_line`: sizes and times; NLST when LIST fails), matches names the printer's way (`_file_key`, `job_keys`: an X1/X2D cloud print's `gcode_file` is `/data/Metadata/plate_1.gcode`, which names no file), reads the named files newest first until one has the job's layers, else the printer's 2 newest files keeping only a plate with the job's layers. A file not there yet (X1-class printers write it seconds into the print) is asked again after `FETCH_SOON` (20 s), and the tab re-asks when the pick result carries `retry` (6 times at most). The printer's copy wins once read (`printer_copy`, in `pick_worker` and `match_recording`). Matt saw build 75 replay the last OrcaSlicer slice for a Bambu Studio print. Now a slice with the printer's layer count is checked against the printer's file (`foreign_print`) when OrcaSlicer sent no slice to that printer around the print's start (`started`: the printer's `gcode_start_time`, else the plugin's recording start `rec_at`; window 30 min before to 2 min after). It is never checked when it was sent to that printer and is named like the job, so a printer clock that is off cannot undo OrcaSlicer's own sends. With no start time, the check runs when the slice was never sent there, is named unlike the job, and OrcaSlicer sent nothing in the last 30 min. When the printer's file is not there yet, the slice stays for now, marked `recheck`. Background learning reads the printer's copy for a recording no slice fits (`fetch_for_recording`, only when the tab asks). Live status carries `origin` (`print_type`). Reports: "printer's job" (tab), "the last look on the printer" (plugin). Tests: `bambu_studio_print_test.py`, `bambu_studio_page_test.py` |

`CHANGELOG.md` has an *Unreleased* section; `src/changelog.json` gets the line when Matt asks for the next release.

Build 75 was tested on Matt's Mac (Playwright + Chromium in a Python 3.12 venv, with Pillow and numpy). Three tests also fail there on an
unchanged v2.0.0 (HEAD `c5f345b`), so build 75 did not cause them, but they need a look:
- `debug_page_test.py`: the "errors at the crossings" check, always 3.4-5.9 s against its 2.5 s median limit.
- `rtsp_camera_test.py`: 20 of 30 video pictures arrive, every time, under Python 3.12 and 3.14.
- `sent_page_test.py` section 7 (flaky, about 4 runs in 5): the real plugin's own "no slice found" answer for the 57-layer job can arrive
  after the test's injected "searching" message, so the badge already says "no saved slice". The test should wait for that answer first.

## Open items

Things Matt still has to confirm on the X2D (each was taken from the Home Assistant Bambu Lab integration, `greghesp/ha-bambulab`, and could
not be checked against his printer):
1. **Nozzle sides.** `filament_map` 1 = left, 2 = right; firmware nozzle 0 = right. If the X2D prints the "right" filament on the left,
   swap `NOZZLE_SIDES` in core.js and the `(1, "left"), (0, "right")` pairs in `LiveFeed.status()`.
2. **Fans.** `big_fan1_speed` = left fan, `device.airduct.parts[id 160].state` = right fan, `big_fan2_speed` = exhaust. In heating mode
   the left fan showed 100% while the printer screen said "Auto": confirm it is not the right fan's value.
3. **Chamber temperature** from `device.ctc.info.temp` (low 16 bits reading, high 16 target): confirm it shows.

Known gaps and ideas:
- **X2D per-layer lead.** Before build 68 the replay ran a steady ~30 s ahead of the X2D at each layer change. Build 68's alignment fix
  removed most of the error on the one recorded print (rms 12 s → 4.5 s); if a lead remains, get a Live debug recording
  (Options → Record Live debug data) and replay it with `node tools/replay_debug.js LOG GCODE --layers`.
- **Prints from Bambu Studio** (build 76): to confirm on the A1 and the X2D, with a print sent from Bambu Studio both over the cloud and
  over LAN: Live finds the print (badge shows its name, not "no saved slice"), and the plugin's report has "-- the last look on the printer"
  ending in "read". The LIST format of Bambu's FTP server was taken from `ls -l` style listings (ha-bambulab parses the same); if a printer
  answers LIST differently the plugin falls back to names only (NLST), which still finds a file named like the job but cannot pick the
  newest file when none is. If it still fails, ask for the problem report: the "plate files" section lists what was looked at.
- **G-code over messages:** done in build 75 (see above). Still to confirm on Matt's Mac: the problem report's "G-code from the plugin"
  line should say "over the local server". If it says "over messages", the reason is on the same line.
- **Time left while Live** could use the measured pace (the tracker's `k`) rather than the plan's remaining time.
- **Stage numbers on the X2D** are its `gcode_claim_action` codes (2 heat bed, 13 homing, 11/73/74 plate checks, 4 loading filament in the
  start, 54 bed leveling, 39 nozzle offset calibration, 51 load line, 0/255 printing). `STAGES` in plugin.py names the A1's; the X2D's
  show as "stage 73" etc.
- **Air purification** ("print finish air filt") is an X2D option the tab assumes off; with it on the print ends ~3 min later.
- A small cosmetic nit Matt raised around build 57 (in the Cam view work) was noted in chat only and is lost: ask him.

## Where things are

**core.js**
- Parsing: `parseGcode` (flags: `FL_EXTRUDE`, `FL_TRAVEL`, `FL_DWELL`, `FL_SKIP`...; Bambu `M1002 judge_flag` / `M622 J0/J1/J2` blocks:
  J2 is never timed, see build 68); changes `M620 … T … M621` → `changes`, `markChanges`, `nozzleSwitches` (two nozzles), `timeChanges`.
- Timing: `planJob` → planner, then `applyTiming` aligns to the slicer's `M73 P` markers in stretches (`sums`, `tightAt`: skipped
  waits the slicer left out; the stretch after the last marker gets its own time).
- Live: `liveWindow` (layer and percent windows; `printEnd` cap while printing), `liveSpeed`, `liveTracker` / `liveObserve` (anchors,
  pace, line numbers), `liveClock`, `liveCoast`, `liveAlarm`, `liveNotices`.
- Learned timing: `tmPrep`, `tmRow`, `tmWatch` (start and filament-change episodes), `tmFold` (per print: `pid`), `tmSolve`,
  `tmModelFor` / `tmTransfer` (speed modes), `applyLearned`.
- Background learning: `recReports`, `replayRecording`, `learnFromRecording` (also run in a Web Worker built from the page's own core
  script, `var window = self` prefix).

**app.js**
- Live: `liveSet`, `onLiveStatus`, `liveRecompute`, `liveLearningSay` (tells the plugin when the tab learns itself), `learnFlush`,
  `livePrintCheck` (`rec_at` from the plugin), `onLivePick`, `renderLiveBadge`, `renderPrinter` (the card: nozzles, chamber, fans).
- Printers: `printerId`, `printerName`, `renderPrinters`, `onPrinterChanged`, `timeStore` (per-printer keys).
- Camera: `camStreamRead` (fetch + ReadableStream of records: kind, sizes, JSON header, data), `vidFeed` / `vidDecoder` (WebCodecs).
- Background learning: `bgKick`, `bgAsk`, `onRecItem`, `bgRun` (worker), `onRecNone`.
- Report: `reportText`. Test hooks: `window.PlaybackApp` (`_bgl`, `_bgKick`, `_cs`, `onHostMessage`, `loadText`, `liveSet`...).

**plugin.py**
- `PlaybackPage.dispatch`: every page command. `live_start`/`_live_post` (the tab's feed, teed to the recorder), `live_pick` /
  `pick_worker` (which slice the printer is printing), `send_capture` / `transfer`, `camera_start`.
- Printers: `printers_of`, `active_printer`, `live_settings`, `live_save` / `live_select` / `live_remove`.
- Feeds: `LiveFeed` (MQTT via `MiniMqtt`; `absorb` keeps the `device` block's chamber, air duct, nozzles; `status`), `CameraFeed`,
  `RtspCamera`, `H264Depacketizer`, `CameraHub` (local stream + `share` for one-off files), `fan_labels`.
- Slices: `store_capture`, `list_captures`, `prune_captures` / `drop_capture`, `tag_sent`, `sent_to`, `elsewhere`, `current_capture`,
  `pick_capture`, `identified_send`, `capture_misfit`, plate files (`import_sent_plates`, `import_temp_plates`, `fetch_from_printer`).
- Background learning: `Recorder` (one per printer; `own` feed or the tab's), `match_recording`, `list_recordings`, `rec_next` /
  `rec_done`, `bg_sync` / `_bg_loop`; files in `<plugin>/.recordings/<printer>/`.
- Reports: `report_text`, `PlaybackPage.activity`, `PlaybackDiagnostics` (local build only).

## Data Matt can give you

- **Problem report** (Options → Problem report → Copy): the tab's and the plugin's state; the first thing to ask for.
- **Live debug recording** (`rgp-debug-*.jsonl.gz`, saved to the folder set in Options, Matt uses ~/Downloads): every printer report
  and the clock; replay offline with `tools/replay_debug.js` (pass the G-code to re-plan with changed code).
- **The G-code:** OrcaSlicer's temp folder (`/var/folders/…/T/orcaslicer_501/orcaslicer_model/<day>/<time>#<pid>#<n>/Metadata/`) holds
  the session's slices until the project closes; saved slices are in the plugin's `.captures/` inside OrcaSlicer's data folder.

## Verified facts worth keeping

- OrcaSlicer's plugin permission prompts are per path; a tree grant `"<dir>/*"` can be requested in `register_capabilities`
  (`orca.request_permissions(fs_read=[...])`), and if that request is refused the plugin does not load.
- Plugin pages load from `file://…/resources/web/`, a secure context (WebCodecs works); fetch to 127.0.0.1 works from there.
- `PrintJobStarted` carries `device_id` (the printer's serial), `job_id`, `index`. `GCodeExportFinished` carries the temp path in `msg`.
- Bambu HMS: the third group of the code is the level (1 fatal, 2 serious, 3 common, 4 info).
- X2D (OrcaSlicer 2.5.3 profiles): the start is ~17 min of the estimate; `M73 P` markers end before the end G-code; `machine_tool_change_time = 5`,
  load/unload 29 s each; `; NOZZLE_CHANGE_START OF<old filament> NF<new> ON<old nozzle> NN<new>` comments mark nozzle changes.
