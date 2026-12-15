# Handoff: state of version 2.0.0 (local build 90, 12 Dec 2026)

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
| 77 | Stage names Matt read on the X2D's screen: 73 "Build plate alignment detection", 74 "Heated bed foreign object detection"; also 22 "Unloading filament", 24 "Loading filament" (community list). The filament change card goes when, following live, the printer reports a stage other than printing / changing / loading / unloading filament (`CHG_STAGES`, `printerElsewhere`): at the start of an X2D print the replay waited at the end of the first filament load with the card on "Returning to the print" while the printer was cleaning the nozzle. Tests: `change_page_test.py`, `live_feed_test.py` |
| 78 | Stage 54 named "Waiting for the heatbed temperature" (Matt read "Wait Heatbed Temperature" on the X2D's screen). Test: `live_feed_test.py` |
| 79 | Stage 51 named "Printing calibration lines" (Matt's name from the X2D's screen). Test: `live_feed_test.py` |
| 80 | Switching printers keeps each printer's print and view (app.js, `held`, `heldKeep`, `viewNow`/`viewApply`, `prefs.viewBy`). Leaving a printer, its parsed job, text, stamp and moment are kept in memory (at most 2 other printers) and its view is saved to `prefs.viewBy[id]` relative to the print, like My view. Picking it again calls `showJob` (the second half of `loadText`) with no `load_current` and no parsing; `loadedStamp` is restored, so Live's `live_pick` gets `have` and the plugin answers `same` and sends nothing. A printer not held gets `load_current` as before, and its saved view is applied to what is on screen and to the first print that arrives (`viewAfter`, cleared when the view is moved by hand). A `print_sent` to another printer drops what was held for it; removed printers are pruned. `viewBy` is added to `DEFAULT_PREFS` on both sides, since the plugin only keeps known keys. Test: `printer_switch_page_test.py` |
| 81 | Fix for build 80: Matt saw a wrong print for a new print sent to his A1. Two holes are closed. (1) A held print was trusted without asking: now, on picking a held printer, the tab still sends `load_current` with `have` (the held stamp), and the plugin sends the printer's last send unless it is that print or the held print came later (`current_needed`: its mtime is newer than the last send, e.g. a printer copy of a Bambu Studio print). (2) A G-code asked for one printer could land on another after a switch: `load_current`, `load_capture` and `live_pick` now carry `for` (the tab's printer id), the plugin echoes it as `pid` in `gcode_begin` (`transfer(..., pid=)`, also kept for `gcode_fallback`), and the tab drops a G-code for a printer it no longer follows, both on arrival and after reading it (`forOther`; it also lets go of what was held for that printer). The problem report counts those. Tests: `printer_switch_page_test.py`, `two_printers_test.py` |
| 82 | Bug from build 76, found in Matt's capture folder: when no file on the printer is named like the job, `fetch_from_printer` reads the printer's 2 newest files and saves their plates. `store_capture` made each one the newest slice (`latest.json`), and `drop_capture` on a plate with the wrong layer count left its G-code behind, because store_capture's facts have no `path`. So the Latest slice became a printer file that is not the print (Matt's A1: Cell_Spool_Winder), and every look left about 28 MB behind. Now: printer copies never become `latest.json` (`_from_printer`); `drop_capture` finds the G-code by its file name and calls `fix_latest`; `tidy_captures` runs when the plugin starts, removes G-code with no facts that is older than 10 min, and points `latest.json` back at OrcaSlicer's newest slice. Test: `bambu_studio_print_test.py` 4/4b |
| 83 | Matt's A1 showed another plate of the same project. His send at 07:49 was tied to the newest slice (plate 12, 877 layers, sliced as he sent). The printer printed the 829-layer plate sliced at 07:48. No plate's time fits the printer's, so ranking fell to "sent to this printer", which picked the previous day's 829-layer plate. `retie_sent` handles this case only within 30 min, from `_SENT_EVENTS` (lost on restart), and not for a misfit. New: `sent_plate(metas, total, started, dev)`. When the printer's start time (`started`) is just after a send to that printer (within `REC_SENT_BEFORE_S`), that send is the print: the slice it is tied to if it has the layer count, else the newest slice with the layer count sliced up to `SLICED_BEFORE_SEND_S` before the send. `tie_send_to` moves the send's mark there, which `current_capture` follows. `pick_worker` prefers it after a plate-file send and a printer copy, and keeps it over a misfit look that finds nothing better. Checked read-only against Matt's records: it picks 1796564906608. Test: `two_printers_test.py` (last section) |
| 84 | Matt: the A1's 23.6 h is right, so neither 829-layer plate (8 h) is his print, and build 83 had moved a send onto the wrong one. He asked for nothing to be shown when the geometry is not known. Changes: (1) a pick whose best slice misfits the printer's time posts `found: false, blank: true` and sends no G-code; the tab blanks the view on any not-found (`liveBlank`: the `#unknown` overlay says why; the HUD, legend and change card are hidden; learning is off) and unblanks on a found print, a file opened by hand, or Live off. (2) `sent_plate`'s plate is used only when its time fits the printer's; moves are marked `timed`. (3) `untie_guesses` (in `tidy_captures`, which runs when the plugin starts) puts back build 83's untimed moves. (4) `FETCH_MAX_BYTES` and `IMPORT_MAX_BYTES` raised to 1 GB (were 160 and 128 MB): a day-long print's file was probably skipped as "too big", which would explain why the A1's own file was never saved (not confirmed: the A1 was not listed). Tests: `two_printers_test.py`, `bambu_studio_page_test.py`, `bambu_studio_print_test.py` |
| 85 | Matt still saw the wrong plate on build 84. The pick answers only after the plugin has read the printer's file (minutes for a large one), and the tab kept the old plate meanwhile. Now, while following live, the tab shows a print only once the plugin has said which G-code it is: a pick for a new print blanks the view ("Looking for…"); found and not on screen gives "Loading…" until the G-code with that stamp arrives (another G-code that arrives does not end the blank: `meta.stamp`); not found gives "not here". `live.okBy[printer]` keeps the last confirmed `{key, stamp}`, so a confirmed print still on screen is not blanked again (Live off and on, a printer picked again). Test: `bambu_studio_page_test.py` (last section) |
| 86 | Stage 49 named "Heating the chamber" (Matt's name from the X2D's screen). Test: `live_feed_test.py` |
| 87 | Stage 39 named "Nozzle offset calibration" (Matt's name from the X2D's screen). Test: `live_feed_test.py` |
| 88 | Stage 29 named "Cooling the chamber" (Matt's name from the X2D's screen). Test: `live_feed_test.py` |
| 89 | Matt: a new print still starts 10+ s off; the timing should get closer from print to print. Replayed his X2D print (Spool A Insert, 9 Dec) offline: the saved learning (114 prints) does carry over (early rms 19 s with the plan, 12 s with it); the live pace `k` starting at x1 makes no difference (12.0-12.7 s with any start value). What it could not learn: (1) the step from the start G-code into layer 1 came in one report with "printing" (stage 0 and layer 1 together), so it was never a crossing, and the first minutes of layer 1 were never a timed stretch; now `liveObserve` makes it an anchor and a stretch when the report before was in the start (`trk.startWall`), but not an error reading. (2) The model had no first layer: two terms added, `TM_L1_A` (fixed seconds at layer 1's first move that takes time, `tmPrep` `l1`) and `TM_L1_B` (extra share of layer 1's plan seconds, scaled with the speed mode in `tmTransfer`). Stored 13-term models are upgraded in place (`tmUpgrade`, from `tmTheta`, `tmFold`, `tmModelFor`, and `timeStore`): kept, new terms from nothing. On that print, learned from it: delay 18.6 s, extra -0.02; early rms from layer 1 9.6 → 8.0 s (in-sample). Left: within layer 1 the walls ran faster and the bottom surface slower than the model (5%: -14.5 s, 7%: +13.7 s); one print cannot say whether that repeats. (3) `rec_keep` keeps the last `REC_KEPT_N` (6) learned prints per printer in `.recordings_kept/<printer>/` (rows, G-code gzipped, facts without address, serial or code); `tools/replay_kept.js` replays them with the saved learning (`--core` to compare a change, `--plan`). Tests: `first_layer_test.js` (new), `background_record_test.py` 3b, `time_model_test.js` |
| 90 | Matt: the Cam view, modified, could not be saved as Mine (`viewSave` refused it on purpose). Now saved with `prefs.view.cam`, which brings the lens's field of view back (`camV.own`: Mine with the lens; it is not put back at the camera when the bed starts sliding, the camera's settings change or the printer is switched). On a plate that is not the A1's size it uses the usual lens from further or nearer. Saved close-ups below 0.05 print distances were also dropped silently: the range is wider. Test: `cam_view_page_test.py` |
| 91 | Matt: his X2D's part fan showed 7%, 17%, 27% where the G-code set 10%, 20%, 30%. The card read the 16 steps (`cooling_fan_speed` and the like), which the printer rounds down. `LiveFeed.status()` now reads `fan_gear` (a byte each: part, aux, chamber from the lowest up; checked against OrcaSlicer's logs of his A1 and X2D: 26, 51 and 77 for `M106 S26`, `S51`, `S77`) and falls back to the steps when it is not reported; `fan_scale` (255 or 15) is for the tooltips. After a failed print the X2D left the part fan's step at 14-15 with the fan off: `fan_gear` and `device.airduct` both said 0. The A1 sends only changed values, so the last `fan_gear` stands. Tests: `live_feed_test.py`, `fan_labels_test.py` |
| 92 | Matt: printing the same model on both printers, the model's shadow took the colour of the printer printed with last. His records (15 Dec, Overhang_Test_tomi3d, 273 layers: grey PETG sent to the X2D at 07:54, orange PLA to the A1 at 07:56) showed the A1's send moved by "printer's job" at 08:03 and its serial lost. `retie_sent` took the last send in `_SENT_EVENTS` whatever printer it went to: the X2D's Live found the A1's send tied to the A1's slice, whose time is not the X2D's, so it moved that send to the X2D's slice, without the serial; the A1's Live then showed the X2D's slice (`sent_plate` took the moved mark, which names no printer), and moving back and forth followed. Now `_SENT_EVENTS` rows carry the printer's serial (a move carries the serial of the send it moved), `retie_sent(dev=)` and `foreign_print` look only at sends to that printer or to none named (`_sends_for`), the moved mark keeps the serial, and only that send's mark leaves the slice it was first tied to. `pick_worker` uses the serial of the printer the tab asked for (`for`, `serial_of`), not the one picked when the thread runs. Records already moved stay as they are: they name no printer, so they count for either. Test: `two_printers_test.py` (last section) |
| 93 | Matt: (1) at every printer switch the view moved (the plate over to the left); it should come back exactly as it was left. `viewNow` kept the view relative to the print (`frameOf`), whose place depends on the moment shown on a bed slinger (`bedGroup.position.y`), and Live moves the held print on (to the printer's moment) right after it is put back; `place` also worked the room for the camera picture out again (`pipAvoid`) before the printer card was up. Reproduced in a page test with Live, the picture over the print and the prints moving on. Now `viewNow` also keeps `x`: the camera's position and target in the scene without the room for the picture, that room (`shift`), whether the picture was up (`pip`) and the bed (`bedKey`); `viewApply` puts it back exactly (`placeExact`) on the same bed, its view button still lit (Mine with the Cam lens included), and falls back to the relative view for an older saved view or another bed. The picture taking another camera's shape (`pipAvoid(keepCut)`, from the two `pip.ratio` changes) moves the print only if the picture now covers more of it (`pipCut`). (2) The printer card's heading is a button for each printer with two or more (`#prnBtns`, built in `renderPrinters`, `printerPick` sends `live_select` and outlines at once; `aria-pressed`). (3) Asked whether build 92 fixed the wrong G-code: yes, the colour was the symptom of it. Test: `printer_switch_page_test.py` (two new sections) |
| 94 | Matt, after deploying 93: the X2D still showed the A1's G-code. Replayed his records (a copy) through 93: `identified_send` (a slice that is the G-code of a send's plate file) took the A1's slice, the newest plate not known to be another printer's (its mark had lost the A1's serial at 08:03, under build 91) with 273 layers and a time that fits at 43%. It was sent at 07:56, two minutes after the X2D's print started (07:54). Now `identified_send(started=)` skips a plate sent more than `SENT_AFTER_START_S` (120 s) after the print started (`pick_worker`: the printer's start; `match_recording`: the recording's). On his records the X2D now gets its slice, from the A1's too. Left as it is: that damaged mark makes the A1's `load_current` offer the slice last sent to it by serial (the day before) until Live finds its print. Test: `two_printers_test.py` (last part) |
| 95 | `change_page_test` failed about one run in five (on build 92 too). The cause was in the page: `liveBlank` hid `#chg` without letting go of `chgShown`, so when the plugin's answer ended the look before a frame ran `updateChangeCard` (which lets go of it while `live.blank` is set), the frames after took the card as still shown and left it hidden until the next change. `liveBlank` now sets `chgShown = null`. The test also has a look that starts and ends in one turn, so it no longer depends on frame timing (fails 3 of 3 without the fix; 15 of 15 pass with it). Test: `change_page_test.py` |
| 96 | Matt: (1) an object failed; wants a button so a print's timing is not learned from. **Don't learn from this print** (`#learnSkip`, always on the printer card so it keeps its shape, greyed out when there is nothing to learn from). The model forgets older prints with each new one (`TM_FORGET`), so a print's stretches cannot be subtracted: `learnUndoKeep` keeps each model entry as it was before the print's first stretches went into it (`timeModel.undo[printer]`, one print per printer), and `learnSkipSet` puts those back (not an entry another print was learned into since), drops `trk.tm`'s waiting rows, keeps the print's key in `prefs.learnSkip[printer]` (new pref, in `DEFAULT_PREFS` too) so `learnFlush` learns nothing more from it, says `live_learning` off, and sends `learn_ignore`: the plugin marks the open recording `ignore` (`Recorder.ignore`), and `rec_next` skips it (`REC_IGNORED`), not kept. Pressed again: the rest is learned from live; the recording stays ignored. (2) After his X2D's print finished, picking it showed the A1's G-code: no start time then (the recording is closed; the printer may not say), so build 94's guard did not apply, and the damaged A1 mark let `identified_send` take the A1's plate. Now a plate sent to this printer comes before a newer one whose printer is not known. Replayed on his records: both printers get their own slice, printing or finished. Tests: `learn_skip_page_test.py` (new), `background_record_test.py` 3c, `two_printers_test.py` (3) `rtsp_camera_test`'s hidden-page step failed every time under load (also on build 95): the page came back just as the fake camera's clip started over, which the plugin reads as lost packets, so it restarted at a key picture whatever the pause did, and skipping exactly one round of the clip left no jump in the times to find. The hidden time now ends mid-clip, and the gap is found by when pictures came out; removing the plugin's own wait for a key picture now fails it. |

`CHANGELOG.md` has an *Unreleased* section; `src/changelog.json` gets the line when Matt asks for the next release.

Build 75 was tested on Matt's Mac (Playwright + Chromium in a Python 3.12 venv, with Pillow and numpy). Three tests also failed there on an
unchanged v2.0.0 (HEAD `c5f345b`). They are fixed since build 91; all were faults of the test, not of the plugin:
- `debug_page_test.py` (errors at the crossings 3.4-5.9 s against a 2.5 s limit): the test moved `performance.now()` on but not the time
  `requestAnimationFrame` gives each frame, so the page's clock hardly ran. It now moves both, holds the time still in between and goes on by
  0.2 s for each frame drawn (the page counts at most 0.25 s for one), so a slow computer gives the same numbers. The limits are tighter
  (rms 0.6 s, median 1 s, worst 2 s; it gets about 0.1, 0.1 and 0.3). It also waits for each save to finish: the page ignores Save while one is running.
- `rtsp_camera_test.py` (20 of 30 pictures): the stub camera sent its first key picture before the test's reader had connected, and a reader
  that comes late starts at the next key picture, as it should. The stub (`h264_stub.py`, `Camera.go`) now waits for the reader.
- `sent_page_test.py` (flaky, sections 7 and 9): the real plugin answers each look from a thread, and its answer could land after the one the test gives
  in its place. `settle()` now waits until the plugin has answered every look. It passes with the answers delayed by up to 3 s and with every core busy.

## Open items
- **Matt's A1, 6 Dec (root cause found):** the print is plate 12 of "/Dry_Filament_Rack.gcode.3mf" in the A1's top folder (829 layers, 23 h 44 min). Its plate G-code is 134,685,211 bytes, just over the old `IMPORT_MAX_BYTES` (134,217,728), so every look until build 84 skipped it as "too big to save" and fell back to other files. Build 84 saved it (slice 1796592605283). Oddity not looked into: OrcaSlicer's 07:49 send was named "..._plate_12", but the slice it was tied to had 877 layers.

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
- **The first layer** (build 89): once a few prints are kept (`.recordings_kept/`), run `node tools/replay_kept.js` and look at the first
  15 min. If layer 1's walls and bottom surface keep going opposite ways (they did on the one X2D print), the first layer's extra could be
  per kind of line instead of one share. Compare with `--core` on a copy of core.js before changing it.
- **Prints from Bambu Studio** (build 76): to confirm on the A1 and the X2D, with a print sent from Bambu Studio both over the cloud and
  over LAN: Live finds the print (badge shows its name, not "no saved slice"), and the plugin's report has "-- the last look on the printer"
  ending in "read". The LIST format of Bambu's FTP server was taken from `ls -l` style listings (ha-bambulab parses the same); if a printer
  answers LIST differently the plugin falls back to names only (NLST), which still finds a file named like the job but cannot pick the
  newest file when none is. If it still fails, ask for the problem report: the "plate files" section lists what was looked at.
- **G-code over messages:** done in build 75 (see above). Still to confirm on Matt's Mac: the problem report's "G-code from the plugin"
  line should say "over the local server". If it says "over messages", the reason is on the same line.
- **Time left while Live** could use the measured pace (the tracker's `k`) rather than the plan's remaining time.
- **Stage numbers on the X2D** are its `gcode_claim_action` codes (2 heat bed, 13 homing, 11/73/74 plate checks, 4 loading filament in the
  start, 54 waiting for the heatbed temperature, 39 nozzle offset calibration, 51 printing calibration lines, 0/255 printing). `STAGES` in plugin.py names the A1's, 73/74 since
  build 77, 54 since build 78, 51 since build 79, 49 since build 86, 39 since build 87 and 29 since build 88 (Matt's names from the X2D's screen); any other new stage shows as "stage N". Ask Matt for the names his screen shows.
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
  `tmModelFor` / `tmTransfer` (speed modes), `applyLearned`, `tmUpgrade` (a model from before the first layer's two terms).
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
- **Kept prints** (`.recordings_kept/<printer>/` in the plugin's folder, build 89): the last 6 learned prints of each printer, with their
  G-code; `node tools/replay_kept.js` replays them all with the saved learning.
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
