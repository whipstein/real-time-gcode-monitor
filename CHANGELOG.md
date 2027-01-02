# Changelog

## Unreleased

## v2.1.2 (2027-01-02)
- Updating the plugin from Orca Cloud no longer loses the print it was following: the G-code sent to each printer, the recordings, the kept prints and exports are kept in OrcaSlicer's storage folder for the plugin, which an update leaves alone (an update deletes the plugin's own folder, where they were). The first run moves what is already beside the plugin there. The update to this version still deletes what the version before it kept beside itself; from this version on, updates keep it.

## v2.1.1 (2027-01-02)
- The printer card's *Learned* and *Replay at* have what was learned from the first report, instead of ×1 until the print had crossed a layer or two: *Learned* is the learned timing's pace for the printing times this print's own, and this print's starts where the printer's earlier prints settled (kept for each printer, speed mode and timing, from prints followed for ten minutes or more). *Replay at* and the Live badge are multiples of the G-code's own times, also with a speed mode that has learned timing of its own (they said about ×1 there). *Error* is measured at each layer or percent change and still starts empty.

## v2.1.0 (2026-12-30)
- The tab is now called **G-code Monitor**. Its printers and preferences come with it: the first time, it copies the settings saved under the old **Playback** name by the same plugin.
- The tab's icon is the logo's printed layers (just the lines, which stay clear at that size). A changed icon shows after a Reload, without restarting OrcaSlicer.
- A logo (docs/logo.png, drawn by tools/make_logo.py): a play button made of printed layers, with the nozzle laying the current one and the layers still to come shown as a ghost.
- Released on Orca Cloud under its own listing (authors whipstein and Claude, Anthropic's AI: the plugin is vibe coded, and says so in its description, the README and its Options panel), separate from the original Real G-code Playback's: installed from there, it starts with its own settings.
- The camera of an X1, H2, P2 or X2 printer (video) is limited, to spare the printer's network: it streams only while its Playback window is the one you are using (a few seconds after you click elsewhere it pauses, and it comes back when you click in the window again); while you are using the window it runs as long as its box is open (build 118 also stopped it after 5 minutes unless you used the camera box: no longer). A camera stream that keeps dropping is tried less and less often, and after 10 drops in a row every 2 minutes. Live and the printer card are not limited, nor are A1 and P1 cameras. (The X2D's network had locked up for OrcaSlicer, Home Assistant and the plugin alike while a window in view streamed its camera all print long.)
- A printer that is not printing is let go of: two minutes after a print ends (or after Live starts on an idle printer), the plugin closes its connection to it, for Live and for background learning, and looks again every 2 minutes (Live) or 5 minutes (background), with a short connection that ends at once if it still is not printing. Sending a print from OrcaSlicer, from any window, connects again at once. The badge says *not connected, looked at every 2 min*, and the printer card keeps the last report. The camera of a printer Live has let go of is turned off too (the box says so, with *Look now*), and comes back when a print starts. A printer that cannot be reached is tried every 2 minutes after 10 tries, instead of every 30 s. Before, the plugin held each printer's connections day and night, and an X2D twice had to be restarted before OrcaSlicer could send it a print.
- Live that gets no answer from the printer says who holds its connections: the badge's tooltip and the problem report count the connections open to the printer from this computer, by program (for example *4 connections to A1: 2 in this OrcaSlicer window, 2 in another OrcaSlicer window*). OrcaSlicer itself keeps connections in each window, and a window that sends a print can open one more to every printer, so with two windows OrcaSlicer alone can fill an A1. A connection the printer took but never answered is now closed at once.
- Two OrcaSlicer windows, one following each printer: Live, the printer card and the replay work in both. Each window's copy of the plugin kept its own connection to every printer for background learning, and the A1, which answers only a few connections at a time, left the second window's Live unanswered ("connecting" for ever). The copies now share the printers: each is recorded by one copy only, and a window that follows a printer live has it, the other copy letting go within a few seconds. A print handed over between them is still one recording (it was recorded twice)
- On the Mac, a Playback window you can see but are not clicking in stays live (it went idle after 4 s, dropping Live and the camera). A hidden or minimised one still goes idle
- Live that cannot reach the printer says *printer unreachable, retrying*, with the reason in its tooltip and in the problem report, instead of *connecting…* for as long as the printer had not answered once
- The build plate turns see-through when the view is turned to look up from under it, so the bottom of the print shows (its grid and outline stay, faintly). Before, the solid bed hid the whole print from below. From above it is solid as always
- Ghost: the supports still to be printed follow the Ghost's Opacity slider again with dense supports (tree supports, say). Every one of their lines used to be blended in on top of the others, so they piled up to nearly solid at any opacity; they are now drawn as one see-through body, the way the model's ghost and the faded layers are.
- Live: a print just sent from OrcaSlicer is shown at once again. In its first seconds a printer can say 0% done and 0 minutes left, before it has worked out the time; that was taken as a time that did not fit the slice, and the G-code was fetched from the printer instead (about 45 s).
- Model shadow: a print made of one very detailed part (over 1.2 million triangles, a spool, say) now gets its ghost, thinned, and the ghost is kept with the slice. Before, it was refused as too many triangles and nothing was kept, so the ghost was missing even when the print was viewed straight after sending it.
- Switching printers: the replay speed readings on the printer card (the learned pace, the error, the trace) go on from where they were when a printer is picked again, instead of starting from nothing at every switch, and the replay moves on by the time the other printer was shown. Another print still starts anew
- Printer errors are explained: the red overlay says what is wrong and what to do about it, in Bambu Lab's own words, with the code small under it. The badge at the top and the printer card say it in short instead of showing a number (the card said, for example, `error 0x300400C`), and a print somebody stopped is called cancelled. The explanations come from the files OrcaSlicer keeps on the computer for each printer model
- Live: the clock waits while the printer gets ready (heating the bed or chamber, cleaning the nozzle, loading filament, levelling), instead of counting down through it on a guess of how long it takes. Until layer 1 begins, the time left is that of the printing itself ("after setup"), held still. The clock also waits when the printer stops for such a thing in the middle of a print
- Live: a print that started while the replay was still at the end of the one before no longer begins several minutes in (the clock went to the end of the setup), and the last print's layer and percent, which the printer goes on reporting while it prepares, are no longer taken for the new print's
- The **Follow** and **Fixed** buttons are one drop-down in the Model box: Free (the camera stays where you put it, as with both off before), Follow or Fixed. F and X still switch them
- **Layer only** is now **All Layers**, the other way round: lit, every layer printed so far is shown (as before with Layer only off); out, only the layer being printed. An **Opacity** slider under it sets how solid the layers under the one being printed are, from 1.00 (solid, the default) to 0.00 (not there); the layer being printed stays solid. Greyed out while All Layers is off; the value can be typed in, as the ghost's can
- Both Opacity values and the folded boxes are kept with the plugin's settings, not only in the web view's own storage, so they survive a restart of OrcaSlicer
- The boxes of buttons at the right of the view fold away with a click on their heading (and open again the same way); which are folded is remembered
- The printer card sits to the left of the boxes instead of over them
- An **Opacity** slider under the Ghost button sets the opacity of the ghost of the model, from 0.00 (not there at all) to 1.00 (solid); 0.22, the default, is how it always looked. Remembered, and greyed out while there is no ghost to see. It sets the ghosted lines too, evenly from nothing through how they always looked (at 0.22) to solid: the see-through supports (printed and still to come) and the faded layers already printed with All Layers off, so it stays usable for them when no model is found
- The Opacity value can be typed in: click the number beside "Opacity", type a value from 0 to 1 (or a percent, such as `45%`) and press Enter. Escape leaves it as it was
- The plugin's local server (it gives the tab the G-code and the camera) closes when the plugin unloads, and a reloaded plugin closes the one the copy before it left open. Before, each Reload in OrcaSlicer's Plugins list kept one of its ten ports taken until OrcaSlicer quit: after ten reloads the tab had no local server and fell back to sending G-code in messages, and the camera stream could not start
- The buttons at the right of the view are grouped in three small boxes: Camera (Iso, Top, Front, Cam, Mine, Fit), Mouse (L↔R) and Model. Color, Travel, Layer only, Follow and Fixed moved from the top bar into the Model box, with Ghost; the top bar keeps Export and Options. The legend stays clear of the boxes in a short window
- The Ghost button is greyed out when there is no model to show (no print open, the page not in OrcaSlicer, or none found for the print), and its tooltip says why
- A **Ghost** button (in the Model box at the right of the view) shows and hides the ghost of the model in one click (the same as the shadow option in Options; lit while it is on)
- A plate file (`.gcode.3mf`) sent to a printer as it is: Live no longer shows an older print sent to that printer with as many layers (and that print's model as the shadow) in its place
- A1: the views frame the print itself, and the print is moved over for the camera picture only as far as the print needs: the purge line the A1 draws along the front edge of the bed before every print was taken for part of the print, so the A1's views were centred in front of it and the print was pushed far over for the picture
- The G-code the tab shows is read from the plugin's local server instead of being sent through OrcaSlicer's page messages, so a large print no longer stays in the web view's memory each time it is loaded (if the tab cannot read the local server, it is sent the old way, and the problem report says why)
- Prints sent from Bambu Studio, Bambu Handy or Bambu's cloud: Live reads the print's G-code from the printer's own copy, wherever the printer keeps it and however it spells its name, and looks again when the printer writes it only after the print has started; the last print sent from OrcaSlicer (or another slice with the same number of layers) is no longer replayed in its place: the printer's start time shows OrcaSlicer did not send it; background learning reads the printer's copy for such prints too
- Switching printers: each printer keeps its own view (the angle and zoom it was left at), and a printer picked again shows its print straight away, where it was left, instead of loading and reading it again (Live then only checks it is still the print on the printer)
- A print found on the printer by reading its newest files no longer replaces the Latest slice, and the files read that were not the print no longer stay on disk (older leftovers are removed when OrcaSlicer starts)
- Following a print live, its model is shown only once the plugin has confirmed which G-code it is: while it looks (reading a large file from the printer can take minutes) the view says so instead of showing another print
- When no saved slice is the printer's print (none with its layer count also has its time) and its file cannot be read, Live shows nothing and says why, instead of another print's model
- Large prints: files of up to 1 GB are read from the printer and saved (was 160 MB), so a day-long print's G-code can be pulled from it
- A print sent from OrcaSlicer while another plate of the project had just been sliced: Live shows the plate the printer is printing (the one with its layer count and time, sliced just before the send), also after OrcaSlicer is restarted
- X2D stages named: nozzle offset calibration, heating the chamber, cooling the chamber, printing calibration lines, waiting for the heatbed temperature, build plate alignment detection, heated bed foreign object detection; the filament change card no longer stays up after the printer has moved on (at the start of a print it stayed on "Returning to the print" while the printer was cleaning the nozzle)
- Learned timing knows the first layer: how late the printer starts it and how much slower or faster it runs than the other layers are learned from print to print (what was learned before is kept), and the step from the start into layer 1 is now timed, so the first minutes of a print get closer with every print
- The last 6 prints of each printer are kept after they are learned from (the reports and the G-code, compressed), to check changes to the timing against real prints (`tools/replay_kept.js`)
- The Cam view, moved the way you like it, can be saved as Mine (Shift-click Mine); it comes back with the camera's lens, and Cam still goes to where the camera is
- Fan speeds on the printer card are the printer's exact ones, so a fan set to 10%, 20% or 30% shows 10%, 20% or 30% (it was read from the printer's 16 steps, which round down: 7%, 13-20%, 27%), and a fan that is off after a failed print no longer shows as running
- The same model printed on two printers at once: each printer now keeps its own slice. Following one printer could take the other printer's send of the same model (as many layers, another printer's time), so the other printer then showed this one's slice, and the model's shadow came in this printer's filament colour
- Switching printers puts each printer's view back exactly as you left it. It moved over (to the left, say) at every switch: the A1's bed slides with its print, Live moves the print on while the other printer is shown, and the room made for the camera picture was worked out again before the printer card was up
- The printer card has a button for each printer (with two or more), the one followed outlined: press one to follow that printer
- A printer no longer shows a print sent to another printer after its own print had started (the same model on both: the plate sent second was taken as the first printer's when that send's printer was not known)
- The filament change card no longer stays hidden after Live looks for the printer's print and finds it at once (it came back only at the next change)
- **Don't learn from this print**, on the printer card: a print whose times are not the printer's usual (an object failed, say) teaches the learned timing nothing. What it taught so far is taken back, and its recording is not learned from in the background
- A printer picked again after its print had finished no longer shows the other printer's print of the same model

## v2.0.0 (2026-12-01)
- New name: Real-time G-code Monitor, an independent continuation of NickChung's Real G-code Playback. The tab (Playback), the capture step in process presets and the plugin files keep their names, so saved printers, learned timing and settings carry over
- Several printers: pick the printer beside Live; settings, learned timing and the Cam view are kept for each, and two printers can print at once (each send is tied to the printer it went to)
- Video cameras (X1, H2, P2 and X2D series) shown alongside the A1 / P1 picture cameras; camera data no longer goes through OrcaSlicer's page messages (fixes memory growing to many GB over a long print)
- Background learning (Options, on by default): every print on every saved printer is recorded while OrcaSlicer runs, and learned from the next time the tab is open
- The Cam view is a normal view; the view buttons light only for the view shown
- One permission for OrcaSlicer's temp folder instead of a prompt per file
- The plate that was sent is the one shown in multi-plate projects; G-code OrcaSlicer writes to its temp folder (opened G-code files, projects without the capture step) is saved before the folder goes
- A send no saved slice fits is tied to nothing rather than to another printer's print; the last slice sent to each printer is always kept
- End of a print: the replay waits at the last printed line until the printer says it has finished
- X2D: timing fixed (the last part of each print was squeezed into seconds), its start is learned, chamber temperature, fan names by heating or cooling mode, left and right nozzle temperatures, nozzle switches shown and timed as switches rather than filament changes
- The error overlay is raised only for fatal and serious HMS messages
- The problem report shows the printer's own layer, total, percent and time left, background learning, and the camera stream

## v1.6.0 (2026-10-11)
- Export videos (MP4, WebM, GIF) of the whole print, the current layer, a range of layers, the time between two events or any time span, at a chosen speed, size and frame rate
- Export pictures (PNG, JPEG, WebP) of the 3D view or of the whole window with its panels
- The Export dialog shows the expected file size, and where the file was saved

## v1.5.0 (2026-10-10)
- Lines are drawn with their actual width and height from the G-code, so scarf seams, Z contouring and variable-width walls look as they print
- Colour by line height or line width; the readout shows the current line's width × height
- Rotating turns about the middle of the screen, at the print straight ahead, and can go straight overhead without flickering; the wheel zooms toward the cursor
- Fixed zooming sometimes getting stuck until you clicked
- A new slice keeps the camera and the time

## v1.4.3 (2026-10-09)
- Fixed playback running far too fast in the first part of Bambu Lab prints with bed leveling (since 1.3.0)

## v1.4.2 (2026-10-09)
- Pausing when you click another tab now works in OrcaSlicer

## v1.4.1 (2026-10-09)
- Clearer setup instructions on the start screen

## v1.4.0 (2026-10-09)
- Custom playback speed, including slow motion (0.1×, 0.25×, 0.5× or any value)
- Option to keep playing when you leave the Playback tab

## v1.3.0 (2026-10-09)
- Print options: choose bed leveling, flow calibration, timelapse and the other printer flags in the G-code; blocks the printer would skip are not drawn or timed
- Bed leveling counts as 260 s, as in OrcaSlicer's estimate

## v1.2.1 (2026-10-09)
- G-code panel keeps the running line centred while playing
- G-code panel button moved to the front of the current line

## v1.2.0 (2026-10-09)
- G-code panel: expand the current-line readout to scroll through the whole file; it follows playback, and clicking a line jumps to that moment

## v1.1.1 (2026-10-09)
- Packaging aligned with the OrcaSlicer plugin rules for Orca Cloud upload

## v1.1.0 (2026-10-08)
- Opening the tab loads a new slice automatically when nothing is loaded, and asks before replacing one that is
- Playback pauses when you leave the tab
- Shading options: round lit lines, layer contrast, height shading, flat colours
- Hot end and gantry can be shown or hidden separately
- Playback controls centred in the bottom bar

## v1.0.0 (2026-10-08)
- Playback tab: real-time playback of the sliced G-code
- Motion planner with acceleration and cornering, synced to the slicer's time estimate
- Timeline with layer bands and filament change, pause and heating markers
- Colour by line type, actual speed, set speed, volumetric flow, layer time or filament
- Moving-bed view for bed slingers such as the A1 mini
- Loads the latest slice, or a .gcode / .gcode.3mf file
- Playback capture step for loading slices without permission prompts
