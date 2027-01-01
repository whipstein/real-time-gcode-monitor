<img src="docs/logo.png" alt="Real-time G-code Monitor logo" width="128" align="right">

# Real-time G-code Monitor

An [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer) plugin that adds a **G-code Monitor** tab. It plays your sliced G-code the way the printer will print it, in real time, and can follow a print that is running on a Bambu Lab printer.

> **Built on NickChung's [Real G-code Playback](https://github.com/Chungchiyu/real-gcode-playback)** (MIT License). The idea and the playback engine everything here grew from come from that project. Version 2 is an independent continuation, renamed and extended for Bambu Lab printers.

> **Vibe coded.** Version 2 was written by [Claude](https://www.anthropic.com/claude), Anthropic's AI, working in Claude Code at whipstein's direction. whipstein says what the plugin should do and tests it on real printers; Claude writes the code, the tests and the documentation. Claude is a main contributor, and its commits say so (`Co-Authored-By: Claude`).

**Contents:** [What it does](#what-it-does) · [Install](#install) · [Using the tab](#using-the-tab) · [Live](#live-follow-a-print-on-a-bambu-lab-printer) · [Camera](#camera) · [Privacy and limits](#privacy-and-limits) · [Getting help](#getting-help) · [Development](#development) · [Releasing](#releasing) · [License](#license)

## What it does

- **Plays the print in real time.** Every move is timed by a motion planner that models acceleration and cornering, and the clock is synced to OrcaSlicer's own time estimate, so what you watch lines up with the print time OrcaSlicer reports.
- **Follows a live print** (Bambu Lab). The preview stays on the layer the printer is printing, so you can watch it here instead of the camera.
- **Shows the printer's camera** beside the preview.
- **Learns your printer's real timing** from every print, so the next replay needs less correcting.
- **Handles several printers at once**, including two-nozzle printers such as the X2D.

**Which printers**

| Part | Works with |
|---|---|
| Playback, the view, the ghost, export | G-code for any printer (Marlin and Klipper limits are read from the G-code). Tested on Bambu Lab only |
| Live, the camera, the printer card, learned timing | Bambu Lab printers on your local network |

See [CHANGELOG.md](CHANGELOG.md) for what changed in each version.

## Install

**Requires** an OrcaSlicer build with the Python plugin system: a release after 2.4.2, or a nightly. Installing from Orca Cloud needs OrcaSlicer 2.5.0 or later.

**From Orca Cloud:** find **Real-time G-code Monitor** in OrcaSlicer's Plugin Hub and install it.

**From a file:**

1. Download [`dist/orca_playback.py`](dist/orca_playback.py).
2. In OrcaSlicer, open **Plugins → Install local plugin**, pick the file, and activate it.
3. A **G-code Monitor** tab appears in the top bar, with the logo as its icon.

**Recommended: add the capture step.** In the **Process** settings (Advanced mode), go to **Others → Slicing Pipeline Plugin** and add **Playback capture**.

- New slices then load with no permission prompts.
- Bambu Lab printers are captured on every slice; other printers when you export or send.
- Without it, **Latest slice** reads OrcaSlicer's temporary G-code instead, and OrcaSlicer asks once for permission to read it.

## Using the tab

### Playing a print

- **Play, pause, step** move by move or layer by layer, and scrub the timeline at any speed from 0.01× to 10000×.
- **The timeline** shows layer bands, with markers for filament changes, pauses and heating waits.
- **The info box** (upper left, 260 px wide) shows the layer being printed, large, with the total and a progress bar, and below it the line type, actual and set speed, volumetric flow, acceleration and the G-code line being run. A long G-code line is cut short; hover over it to see it.
- **The large timer** shows the time passed, with the total beside it. Click it (or Options → *Large timer shows*) to show the time left instead, such as *2:35 left of 4:43*.
- **The G-code panel** lists the whole file, follows playback, and jumps to a line's moment when you click it.
- **Filament changes** (Bambu Lab AMS) are played with the printer's own cut, unload and load, using the times the slicer books for them, so the clock agrees with the slicer's estimate. A card at the bottom of the view shows the colours being swapped, the step (cutting, unloading, loading, flushing, wiping, returning) and how far through it is. The timeline shows the change as a band from the old colour to the new. On a two-nozzle printer, a switch to the other nozzle when it already holds the filament wanted is shown and timed as a nozzle switch, not a filament change.
- **Print options** let you choose bed leveling, flow calibration, timelapse and the other flags in Bambu Lab G-code. Blocks the printer would skip are not drawn or timed.

**Keyboard shortcuts**

| Key | Does | Key | Does |
|---|---|---|---|
| Space | Play / pause | T | Travel moves on / off |
| ← → | Step one move | L | All Layers on / off |
| ↑ ↓ | Step one layer | F / X | Follow / Fixed camera |
| Home / End | Start / end of the print | C | Camera's own view (Cam) |
| + / − | Faster / slower | G | G-code panel |
| E | Export | V | Camera box |

### Which print it shows

- **The print you last sent.** When you send (or start) a print from OrcaSlicer, the tab switches to that slice, every time, without asking. The same model sliced with other settings is a different G-code, so the tab never assumes the one on screen is the one sent.
- **Nothing else moves it.** Slicing again, editing or opening another project doesn't change the tab, and the print is still there when you close and reopen it.
- **Latest slice** loads the newest slice when you want to look at it. A tab with nothing loaded opens the print that was sent (or, before any send, the newest slice).
- **Open…** opens `.gcode` and `.gcode.3mf` files directly.

### The view

The buttons at the right of the view sit in three boxes. Click a box's heading to fold it away, and again to open it; the tab remembers which are folded.

| Box | Buttons |
|---|---|
| **Camera** | Iso, Top, Front, Cam (the printer camera's own angle), Mine (your saved view), Fit |
| **Mouse** | L↔R: swaps the left and right mouse buttons; its tooltip says what each does now |
| **Model** | Color, Travel, All Layers and its Opacity, the camera drop-down, Ghost and its Opacity |

The top bar keeps **Export** and **Options**. The printer card sits to the left of the boxes.

- **The camera drop-down** sets how the camera moves with the print:
  - **Free** (default): it stays where you put it, and the printer's own motion shows.
  - **Follow** (F): it glides along with the nozzle.
  - **Fixed** (X): the camera, bed and print stay still and only the nozzle moves, even on a bed slinger.

  Switching never makes the print jump on screen.
- **Your own view.** Set the camera how you like it and press **Shift + Mine** (or Options → *Save the current view as mine*). **Mine** goes back to it at any time.
  - The first view you save is also the one new prints open in, and **Fit** frames the print in it. Options → *New prints open in* switches between your view and the isometric view; *Forget it* removes it.
  - It is kept relative to the print, so it suits prints of any size. One saved from **Cam** keeps the camera's lens.
- **All Layers** (L): lit, every layer printed so far is drawn; out, only the layer being printed. Its **Opacity** slider sets how solid the layers below the current one are, from 1.00 (solid) to 0.00 (gone); the current layer stays solid. It was called **Layer only**, the other way round; the setting carries over.
- **Opacity values can be typed:** click the number beside "Opacity", type 0 to 1 (or a percent, such as `45%`) and press Enter. Escape leaves it. Both Opacity values are kept with the plugin's settings, so they survive a restart.
- **A see-through plate from below.** Turn the view under the bed and the plate becomes see-through (its grid and outline stay, faintly), so you can see the bottom of the print.
- **Bed slingers** such as the A1 and A1 mini get a moving-bed view.
- **Mouse buttons like OrcaSlicer's.** A plugin can't read OrcaSlicer's preferences (its settings file holds account and printer access codes, so it is closed to plugins). Options has the same three settings as OrcaSlicer's **Preferences → Control** (Left, Middle and Right Mouse Drag, each None, Pan or Rotate) and **Reverse direction of zoom with mouse wheel**. Set them once to match yours. The rotate button pans while Shift, Ctrl or Cmd is held.

### Colours, shading and smoothing

- **Colour by** line type, actual speed, set speed, volumetric flow, line height, line width, layer time or filament.
- **Shading:** lit round lines, layer contrast, height shading or flat colours.
- **Lines at their real size:** each line is drawn as a rounded tube of its real width and height from the G-code, so scarf seams, Z contouring, variable-width walls and gap fill look as printed.
- **Anti-aliasing** (Options): *Browser default*, *Off*, *Multisample 4×*, *Supersample 2×*, or *Supersample, refined when still*. Only supersampling smooths the round ends and joins of lines.
- **Soften fine detail** (Options) calms the flicker and moiré of a zoomed-out view, and fades out as you zoom in.

Details: [docs/drawing.md](docs/drawing.md).

### The model's ghost

A faint, smooth ghost of the model itself, like OrcaSlicer's own, in the filament's colour. Only what is still to be printed is drawn, so it shrinks as the print grows.

- **Turn it on** with the **Ghost** button (Model box) or Options → **Model shadow**.
- **Its Opacity slider** runs from 0.00 (gone) to 1.00 (solid); 0.22 is the default. It also sets the ghosted supports and the faded layers below.
- **Greyed out** when there's no model to show: no print open, the page not running in OrcaSlicer, or no model found. The tooltip says which.
- **It's the real mesh**, found among the objects open in OrcaSlicer and matched to the print by size, position and first-layer outline. A different model open in OrcaSlicer is reported, not drawn wrong.
- **Kept with the slice** when the print is sent, so it still works after you open another project.
- **Supports** still to be printed show as a see-through ghost too.
- **With All Layers off**, Options → **Layers already printed** chooses how the layers below look: *Ghosted lines* (default), *Lines in colour*, or *The model's shape*.

Details (how the model is found, placed, kept and thinned): [docs/model-ghost.md](docs/model-ghost.md).

### Exporting videos and pictures

- **Videos** (MP4, WebM, GIF) of the whole print, the current layer, a range of layers, the time between two events, or any time span, at a chosen speed, size and frame rate.
- **Pictures** (PNG, JPEG, WebP) of the 3D view, or of the whole window with its panels.
- **Where they go:** OrcaSlicer's page can't open a Save dialog, so files go into the plugin's own `exports` folder. The Export dialog shows the full path with a Copy button.
- **Exact length:** videos are rendered frame by frame, so length, frame count and size are exactly what the dialog says, however fast the computer is. Inside OrcaSlicer the bundled encoders are used (about 10 frames a second at 1080p); in a browser with WebCodecs, the graphics card's.

### When you leave the tab

- **Idle when out of sight.** When you leave the tab (another OrcaSlicer tab, a minimised window, one covered by others; on Windows, another window too), playback pauses (optional) and the tab does nothing: no frames, timers or requests. The plugin closes the tab's connections to the printer (Live and the camera; background learning keeps its own). Coming back starts it all again and shows any print sent meanwhile.
- **On the Mac**, a window you can see stays live whether or not it has focus, so two OrcaSlicer windows side by side can each follow a printer.
- **On Windows**, a tab watched from a second monitor while OrcaSlicer's focus is elsewhere counts as out of view. Click into it to bring it back.
- **Brief focus losses are ignored.** A pop-up menu, dialog, notification or click elsewhere in the window counts as leaving only if focus hasn't come back within 4 seconds. The Problem report's *playback stops* line says why playback last stopped.

## Live: follow a print on a Bambu Lab printer

Live keeps the preview on the point of the print that is actually running on your printer.

### Setting it up

1. Slice and send the print as usual, then open the **G-code Monitor** tab.
2. Press **Live**. The first time, enter the printer's **address, serial number and access code** (all on the printer's screen) and press **Save and go live**. The gear beside **Live** reopens these settings.
3. When OrcaSlicer asks for permission to connect, answer **Yes** (it's remembered). Live keeps retrying while the prompt is open.

Scrubbing, stepping or pressing play leaves Live.

**If it won't connect**

- **"The operating system refused the connection"**: on a Mac, allow OrcaSlicer under **System Settings → Privacy & Security → Local Network**.
- **Some firmware needs LAN mode** switched on in the printer's settings.
- **Badge says *printer unreachable, retrying*:** its tooltip says why, and counts the connections open to the printer from this computer, by program. A printer answers only a few at a time, and each OrcaSlicer window, Bambu Studio and Bambu Handy take one.
- **Amber badge:** no saved slice matches the print (it was sliced before the plugin captured it, or on another computer), so only the percent is used. Open the file you sent with **Open…**.

### What you see

- **The badge** in the top bar shows what the printer reports: layer, percent, paused, finished, and the speed the clock follows (such as `Sport ×1.24`).
- **While the printer gets ready** (heating the bed or chamber, cleaning the nozzle, loading filament, levelling), the clock waits, because that varies from print to print. The time left is the printing itself, marked *after setup*, and counts down from layer 1. The same happens when the printer stops for such a thing mid-print.
- **The printer card** (top right, beside the view buttons; can be turned off in Options):
  - **Status:** printing, paused, heating, changing filament, an error, and the X2D's preparation stages by name. The card hides itself when the printer's data is old.
  - **Temperatures:** nozzle and bed against their targets, highlighted while warming up or cooling. Two-nozzle printers (X2D, H2D) show both nozzles, the printing one in bold, and the chamber.
  - **Fans:** part, aux and chamber, at the printer's exact speeds. A fan the model doesn't have shows a dash (an A1 has no chamber fan; an A1 mini has no aux or chamber fan). On the X2D the fans carry the printer's own names, which change with its heating or cooling mode. Each value's tooltip has the number the printer actually sent.
  - **Printer buttons:** with two or more printers, a button for each at the top. The one followed is outlined; press another to follow it.
  - **Replay speed:** how the replay clock adapts to the printer:

    | Reading | Means |
    |---|---|
    | Speed mode | The printer's mode as a multiple of the G-code's speed (×1.24 for Sport) |
    | Learned | How fast the printer really prints against its mode: the learned timing from earlier prints, times this print's pace (×1.000: the mode is right; highlighted past 2 %). It has a value from the first report; the tooltip splits it in two |
    | Replay at | The replay's multiple of the G-code's own times: mode × learned |
    | Error | How far the replay was from the printer at the last layer or percent change, and the RMS of the last ten (minus: behind; plus: ahead and waiting; orange above 5 s) |
    | Line no. | Whether the printer reports its G-code line, whether the tab trusts it, and how far ahead it runs |
    | Trace | The replay's multiple over the last ten minutes; dashed: the speed mode's own |

    If the replay is working, Learned settles and Error stays within a second or two.
  - **Don't learn from this print** (under the trace): for a print whose times aren't the printer's usual (an object failed, a stop and restart). What it taught so far is taken back, and nothing more is learned from it. Press again to learn from the rest.
- **The error overlay:** when the printer reports an error (an error code, a serious HMS message, a stop such as filament running out, or a failed print), a red overlay says what went wrong and what to do, in Bambu Lab's own words, such as *"AMS A Slot 1 filament has run out. Please insert a new filament."*
  - The printer's codes are shown small. The badge and the printer card say it in short.
  - **Dismiss** hides it for that error only; a different error, or the same one in a later print, brings it back.
  - A print somebody stopped is called *cancelled*, not an error.
  - It appears only while Live is on and the printer's data is fresh. An error that happens while the tab is out of view is shown when you come back.
  - The explanations come from the files OrcaSlicer keeps on your computer for each printer model (in English); nothing is looked up online.

### How the clock keeps up

In short: each layer and percent report pins the replay to a stretch of the timeline. The clock runs at the printer's speed mode inside that stretch, and never gets ahead of the printer. On top of that, the tab:

- allows for how old each report is when it arrives;
- learns the printer's real pace from the last few minutes of layer and percent changes;
- moves the clock on by the time you were away when you come back to the tab;
- steers to the exact G-code line, if the printer reports it and the line number proves reliable.

Details: [docs/live.md](docs/live.md#how-the-clock-follows-the-printer).

### Learned timing

Options → *Learn the printer's real timing* (on by default). With Live on, the tab tracks how long the printer really takes, and times the next print with what it learned.

- **What it learns:** for each speed mode (and separately for slicer-synced and motion-planner timing), how long each kind of line takes against the plan (walls, infill, surfaces, supports, purge tower, travel, waits, other), what a layer change costs, how long the printer takes to start (heating, leveling, purging) and the first layer, and how long a filament change takes.
- **When it's used:** once a model has seen about 40 stretches. It never changes a print's total to under half or over two and a half times the plan. A speed mode without a model of its own uses the Standard one. The badge then reads *Learned from your printer*, and its tooltip gives the plan's own estimate.
- **It keeps up with the printer:** older prints weigh a little less each time, so it follows the printer as it wears or is retuned.
- **Where a print's pace starts:** at the pace the earlier prints settled on, so the printer card's *Learned* and *Replay at* are right from the first report ([details](docs/live.md#how-the-clock-follows-the-printer)).
- **When it's saved:** what it learned is folded in when a print ends, when you leave the tab, and now and then during a long print. The models are kept with the plugin's settings.
- **Your control:** **Forget what was learned** clears it; unticking the option times prints with the plan again. Nothing leaves your computer. The Problem report's *learned timing* section shows each model.
- **The last 6 prints** of each printer are kept after they are learned from (compressed), to check timing changes against real prints (`tools/replay_kept.js`).

### Several printers and windows

- **Printers:** the picker beside **Live** switches between saved printers, or adds one. Live, the camera, learned timing, the Cam view and each printer's exact view are kept per printer.
- **Two printers at once:** each print sent from OrcaSlicer is tied to the printer it went to, so two printers can print at once (the same model on both included), and each shows its own print.
- **Background learning** (Options → *Also learn from prints the tab does not show*, on by default): while OrcaSlicer runs, the plugin records every print on each saved printer, even when the tab is closed or shows another printer. Next time the tab is open, it learns from each finished recording in the background. Prints whose slice isn't saved are skipped, and the problem report says why.
- **Two OrcaSlicer windows** (on the Mac, a second project opens a second OrcaSlicer): their copies of the plugin share the work. Each printer is recorded by one window only, and a window following a printer live takes it over; a print being recorded stays one recording when it's handed over. With two windows, OrcaSlicer alone can fill an A1's few connections; closing the other window's project frees them.

### Going easy on the printer's network

A Bambu printer answers only a few connections at a time, and OrcaSlicer needs one to send a print. So:

- **Idle printers are let go.** Two minutes after a print ends, Live and background learning close their connections. Live looks again every 2 minutes, background learning every 5, and sending a print reconnects at once. Meanwhile the badge says *not connected, looked at every 2 min*, the card shows the last report, and the camera is off (**Look now** in its box shows it for a few minutes). It all comes back when a print starts.
- **Video cameras pause when you're elsewhere.** The camera of an X1, H2, P2 or X2 streams only while its window is the one you're using. It pauses a few seconds after you click elsewhere and comes back when you click in the window. A stream that keeps dropping is tried less and less often. A1 and P1 cameras aren't limited.
- **Read-only:** the only message the plugin sends a printer is a request for a full status report.

## Camera

The **Camera** button (or **V**) shows the printer's camera in a box over the 3D view, so the plan and the real print are side by side. It uses the same address and access code as Live.

- **Move and size it:** drag the title bar, resize from the corner. It remembers where you put it.
- **The print moves out of the way:** when the box would cover the print, the view pans just far enough to clear it (sideways where it can), and goes back when the box closes. It's worked out when the box appears, moves or resizes, and when you pick a view, not while you turn or zoom. A view you save is saved without this shift. "The print" is the print itself, not the A1's purge line along the front of the bed.
- **Which printers:**
  - **A1 and P1 series:** JPEG pictures over TLS on port 6000, about 4 a second at most.
  - **X1, H2, P2 and X2D series:** H.264 video over RTSPS on port 322. Switch on **LAN Only Liveview** on the printer.
- **Few viewers at once:** close the camera view in OrcaSlicer's Device tab first. If the camera closes the connection right after signing in, the box says so.
- **Out of view, it's closed**, so the camera is free for the printer's screen or the Device tab.
- **Local only:** the pictures reach the tab through a stream on this computer (127.0.0.1), not OrcaSlicer's page messages.

## Privacy and limits

**Privacy and safety**

- **Read-only:** never changes your G-code or model.
- **No network access** until you save a printer. Live, the camera and background learning connect only to the printer addresses you entered (OrcaSlicer asks first). The camera's stream listens on 127.0.0.1 only.
- **Files** are written only in the plugin's own folder.
- **The access code** is stored in the plugin's settings, in OrcaSlicer's data folder on your computer.
- **No extra Python packages** to install.

**Known limits**

- **Live and the camera are Bambu Lab only.** Other printers' G-code plays, but untested.
- **Heating time isn't counted** in the plan (Live waits for it instead). Bed leveling counts as 260 s, as in OrcaSlicer's estimate.
- **Linux:** OrcaSlicer's plugin sandbox blocks paths containing `conf`, and its data folder is `~/.config/OrcaSlicer`, so **Playback capture** can't work there. Use **Latest slice** or open a file.
- **Large models** are thinned for the ghost past 800,000 triangles, and skipped if reading takes over 8 seconds.

## Getting help

- **Problem report** (Options → Problem report, or click an error message). The tab's messages vanish after a few seconds; the report keeps them, together with:
  - what the tab is showing and what it asked the plugin for;
  - how the last search for the print's model went;
  - which saved slice each print was tied to and why, and the printer's job;
  - what is running, and how long requests kept OrcaSlicer waiting.

  **Copy** puts it on the clipboard to paste where you're getting help. It holds no passwords or access codes.
- **Live debug recording** (Options → Record Live debug data) records how the replay followed a print, for study. See [docs/live.md](docs/live.md#live-debug-recording).
- **Issues:** [github.com/whipstein/real-time-gcode-monitor/issues](https://github.com/whipstein/real-time-gcode-monitor/issues).

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to make changes. Commit titles follow Conventional Commits (`feat: …`, `fix: …`).

**Layout**

```
src/
  core.js        G-code parser and motion planner (no DOM; runs in node)
  app.js         the player: Three.js scene, timeline, HUD, G-code panel, options
  page.html      page layout and styles
  plugin.py      the OrcaSlicer plugin: the tab, the capture step, Live, the camera
  tab_icon.svg   the tab's icon (plain shapes: OrcaSlicer's SVG reader ignores CSS and filters)
  changelog.json single source for the version number and the changelog
build.py         assembles dist/orca_playback.py and dist/playback.html
test/            G-code generators, node tests, Playwright tests with a mock `orca` module
tools/           deploy_local.py, replay_debug.js, replay_kept.js, make_logo.py
docs/            detail pages, the logo, and HANDOFF.md (a row per build)
```

**Build and test**

```
npm install          # once: three.js r147 and the export libraries, used only at build time
python3 build.py     # writes dist/orca_playback.py and dist/playback.html
test/run_all.sh      # needs node, Python 3 and: pip install playwright && playwright install chromium
```

`dist/playback.html` is the same player as a standalone page: open it in a browser and drop a G-code file on it.

### A local build beside the released one

To try changes next to the released plugin, build the local variant:

```
python3 build.py --local     # writes dist/orca_playback_local.py (git ignores it)
```

- **Its own names**, so OrcaSlicer treats it as a separate plugin: **Real-time G-code Monitor Local** in the Plugins window, a **G-code Monitor Local** tab, and **Playback Local capture** as the capture step.
- **Its own settings and captured G-code.** The first time the released plugin opens on a computer that has the local build, it copies the local build's printers and settings.
- **A build number**, set by hand in `src/local_build.txt` and raised with every change (building only reads it). It shows at the bottom left of the tab ("Local build 12"), on the about line in Options, and at the end of the plugin's description.
- **Install it once** with **Plugins → Install local plugin**.

**Updating it without reinstalling** (reinstalling makes OrcaSlicer forget the permissions it asked about):

```
python3 tools/deploy_local.py --build     # builds, finds the installed copy, overwrites it
```

Then in OrcaSlicer: **Plugins**, right-click **Real-time G-code Monitor Local**, **Reload** (or **Delete cache and reload** if it still behaves like the old build).

- It only ever replaces a plugin named exactly "Real-time G-code Monitor Local" (or "Real G-code Playback Local", its name before 2.0.0), never the released one.
- `--dry-run` shows what it would do; `--data-dir` or `--target` help when OrcaSlicer keeps its data somewhere unusual.

**Diagnostics** (local build only): Plugins window → expand the plugin → tick **Playback Local diagnostics** → **Run**. It shows what OrcaSlicer lets the plugin see (API names, the printer preset's connection keys with secrets only described, live device and print events), and tests the link to the printer and the camera with the saved settings. Serial numbers are shortened, and a copy is saved in the plugin's folder.

**The tab's name is permanent.** OrcaSlicer files a tab's saved settings under its name. To rename it, add the current name to `OLD_TAB_NAMES` in `src/plugin.py` first, so the settings are carried over.

## Releasing

The version in the plugin header, the in-app changelog and the plugin's docstring all come from `src/changelog.json`.

**Making a release**

1. Add the new version at the top of `src/changelog.json`, set `"version"` to it, and run `python3 build.py`.
2. Commit, including `dist/orca_playback.py`, and push to `main`.
3. Create the GitHub release `v<version>`:
   - **Automatically:** if the `RELEASE_TOKEN` secret is set, [`release-on-push.yml`](.github/workflows/release-on-push.yml) sees the version change and creates the release, with that version's changelog entry as its notes. It does nothing if the version already has a release (made by hand, say), and stops with an error if the version isn't higher than the latest or `dist/orca_playback.py` isn't rebuilt. Pushes that don't change the version release nothing. To release a version that was bumped earlier without a release, run **Release on push** by hand from the Actions tab.
   - **By hand** (no token needed): `gh release create v<version> --target main --title "v<version>" --notes ""`, or **Releases → Draft a new release** on GitHub. Without the token, the automatic workflow still checks the build on a version bump, then passes with a warning to release by hand.

**Publishing to Orca Cloud**

- Publishing a release runs [`publish-orcacloud.yml`](.github/workflows/publish-orcacloud.yml). It finds the commit whose `dist/orca_playback.py` has that version and uploads it to the plugin's Orca Cloud listing as `real_time_gcode_monitor_any.py`.
- Orca Cloud uses the tag as the version (it must be higher than the published one) and the release notes as that version's changelog. Leave the notes empty to use the entry from `src/changelog.json`.
- Until the listing is connected (below), releases skip the upload. Orca Cloud only accepts uploads from release runs. Earlier versions can be uploaded the same way, oldest first.

**One-time setup**

1. **The Orca Cloud listing.** On [Orca Cloud](https://cloud.orcaslicer.com), **Plugins → Shared → +**. Add `dist/orca_playback.py` renamed `real_time_gcode_monitor_any.py`, check the name, write the description (at least 100 characters for a public plugin), set the version and the minimum OrcaSlicer version, and turn on **Public plugin** to list it in the Plugin Hub. It goes live at once; there's no review.
2. **GitHub publishing.** In the listing, **Edit plugin → GitHub publishing**: enter `whipstein/real-time-gcode-monitor` and **Connect** (this gives Orca Cloud no access to the repository), then copy the **Release workflow URL**.
3. **The repository variable.** **Settings → Secrets and variables → Actions → Variables → New repository variable**: name `ORCA_CLOUD_PUBLISH_URL`, value the Release workflow URL. The upload needs no secret; it signs in with a GitHub OIDC token.
4. **Releases on push (optional).** Create a fine-grained personal access token for this repository with **Contents: Read and write**, and save it as the Actions secret `RELEASE_TOKEN`. (GitHub doesn't start the publish workflow for releases made with the built-in token.)

**Settings on a new install:** the listing is this plugin's own, separate from the original Real G-code Playback's, with its own ID in OrcaSlicer. A copy installed from Orca Cloud starts with empty printers, learned timing and settings, unless the local build is on the same computer: then those are copied over the first time.

## License

MIT, see [LICENSE](LICENSE). The original [Real G-code Playback](https://github.com/Chungchiyu/real-gcode-playback) is by NickChung, also MIT.

**Bundled libraries**

| Library | Version | License |
|---|---|---|
| [three.js](https://threejs.org) | r147 | MIT, Copyright 2010-2022 Three.js Authors |
| [mp4-muxer](https://github.com/Vanilagy/mp4-muxer) | 5.2.2 | MIT, Copyright 2022-2023 Vanilagy |
| [webm-muxer](https://github.com/Vanilagy/webm-muxer) | 5.1.4 | MIT, Copyright 2022-2023 Vanilagy |
| [gifenc](https://github.com/mattdesl/gifenc) | 1.0.3 | MIT, Copyright 2017 Matt DesLauriers |
| [h264-mp4-encoder](https://github.com/TrevorSundberg/h264-mp4-encoder) | 1.0.12 | MIT, Copyright 2020 Trevor Sundberg. Includes minih264 (public domain) and libmp4v2 (Mozilla Public License 1.1, source at https://github.com/TrevorSundberg/libmp4v2) |
| [webm-wasm](https://github.com/GoogleChromeLabs/webm-wasm) | 0.4.1 | Apache License 2.0, Copyright 2018 Google. Includes libvpx and libwebm (BSD-3-Clause) |
