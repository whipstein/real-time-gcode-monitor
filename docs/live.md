# Live in detail

How Live keeps the replay on the printer's real position, which G-code it shows, and how to record a print for study.
For setting Live up and what it shows, see [Live in the README](../README.md#live-follow-a-print-on-a-bambu-lab-printer).

- [How the clock follows the printer](#how-the-clock-follows-the-printer)
- [Which G-code Live shows](#which-g-code-live-shows)
- [Live debug recording](#live-debug-recording)

## How the clock follows the printer

The plugin listens to the printer's status over its local (LAN) MQTT connection and sends the tab the layer counter and the whole percent.

**The basic rule**

- Each layer or percent report pins the print to a stretch of the timeline.
- The clock runs inside that stretch at the printer's own speed, and waits at the end of the printer's layer. So it never gets ahead of the printer, and heating and pauses (which the plan does not time) cannot make it drift.
- **The printer's speed** is its speed mode as it reports it, as a share of the Standard speed the G-code's times are made for:

  | Mode | Speed |
  |---|---|
  | Silent | 50 % |
  | Standard | 100 % |
  | Sport | 124 % |
  | Ludicrous | 166 % |

  The badge shows what the clock follows, for example `Sport ×1.24`.

On top of that, the tab works out where in the file the printer is as closely as it can, from everything the printer reports:

**1. Report age**

- A report is already old when it arrives: the printer sampled it, the network carried it, and what changed in it changed some time since the last one.
- The tab learns how often reports come and puts the clock where the printer already is, not where it was when it said so. This removes the replay running about a second behind.

**2. Real pace**

- Every time the layer or the percent moves on, the printer has just crossed a known place in the file at a known time.
- The tab fits the printer's real speed through the file from the last few minutes of these crossings (a middle value, so one late report or one slow layer hardly moves it), and runs the clock at that pace.
- It learns only while the printer prints normally: never while it heats, changes filament or is paused. Its crossings start again for every print and every speed change.
- **Where it starts:** a print starts at the pace this printer's earlier prints settled on (for the same speed mode and timing), not at ×1, so the printer card has it from the first report. A print teaches it once it has been followed printing for ten minutes. The first few prints count in full, then each new one moves it 30 %, so a printer that changes is followed. *Don't learn from this print* takes that print's part back, and *Forget what was learned* clears it. On the kept prints this doesn't make the clock itself closer, because the layer and percent the printer reports hold it in place anyway; it makes the numbers right from the start, and the guess while the tab is away better. The problem report shows it as `started at`.
- A report after a silence of more than six seconds (the tab was away, the link dropped) is not taken for a crossing, because the printer may have crossed that place long ago.
- The tab also keeps the pace averaged over the last several minutes, which a short stretch hardly moves. The problem report shows it as `over minutes`.

**2b. Coming back to the tab**

- While the tab is out of view nothing runs, and the printer goes on printing.
- If the printer was printing normally and had been heard from just before you left, then on return the clock moves on by the time you were away, at that slow average. The printer's first report (its layer and percent) then puts the clock inside that stretch.
- If you leave again before that first report arrives (a quick flick between tabs), the clock goes on from where it was put, at the same pace, for up to half an hour without a report. One recording had a 13 s error from exactly that.
- Before this, the clock restarted at the beginning of the printer's current layer or percent step, so it was behind by however far into it the printer already was (45 s in a 66 s percent step, in one recording).

**3. The G-code line**

- If the printer reports the G-code line it is executing (`mc_print_line_number`), the tab looks that line up in the file and steers the clock to it. That keeps the replay within a second or so of the printer, even where layers differ a lot from the slicer's times.
- A line number is used only once it has proved itself. It must keep agreeing with the printer's layer, move forward, belong to this file, and keep a steady distance from the layer and percent changes (any steady lead over the real motion is measured and allowed for).
- It is dropped again if it stops doing so, and the replay falls back to 1 and 2.
- Whether your printer sends it is shown in the Problem report and in **Test the link**.

**Holds and stops**

- While the printer says it is changing filament, the clock is held to that filament change.
- While it gets ready (heating, cleaning the nozzle, loading filament, levelling), the clock waits and the time left is marked *after setup*.
- A paused printer stops the clock. A printer that goes silent freezes it, and the badge says so.

**Where to see it:** the badge's tooltip and the Problem report (line `live clock`) give the pace, how many crossings it has, how old reports are on arrival, and whether the line number is reported and trusted. The printer card's **Replay speed** section shows the same live (see the README).

## Which G-code Live shows

Live shows the G-code of the print that is on the printer, not whatever was sliced last.

**What is kept**

- Every slice is kept (the last 12, and always the last one sent to each printer), with its layer count.
- The plugin remembers which slice each print or send used. The model for the ghost is kept with the slice when it is sent.
- A print or send started in OrcaSlicer is tied to the newest slice.

**When it looks again**

- Whenever a new print starts on the printer: after one that finished, stopped or was idle, or when the printer reports a different job id. This happens even if the name and layer count are the same as the last one's.

**Picking the slice**

1. Live takes the saved slices whose layer count is the printer's.
2. The plates of one project often share a layer count and a job name. So when several slices have it, the printer's percent and minutes left are held against each slice's own M73 timeline (its percent and minutes-left markers, or its header's total time). Only the slices within about a minute of the best fit stay in the running. If none fits (another speed mode, a long pause), the minutes are not used.
3. Of those left, it prefers one named like the job, then one that was sent, then the newest.
4. If the printer has not reported its minutes yet, the tab looks again once it has (up to three times, and only while it still shows what the last look chose).

The Problem report says how many slices had the layer count, what the printer showed, and how far each timeline was off (under "the printer's job when the tab last looked").

**Plate files (`.gcode.3mf`) sent as they are**

OrcaSlicer does not slice when a plate file is sent, so its G-code never reaches the capture step and nothing of it is left in OrcaSlicer's temp folder. When the printer's job has a layer count no saved slice has:

- The plugin reads the plate G-code from the plate file itself, found through OrcaSlicer's project and export events and its list of recent files (a file named like the printer's job first), and saves each plate as a slice of its own.
- It does this as soon as the printer names the job, before the layer count arrives (while the printer prepares), from plate files on disk only. Meanwhile the tab says it is looking, instead of saying that no slice matches.
- Failing that, once the layer count is known, it reads the printer's own copy of the file over FTPS (with the address and access code Live uses), once per file, up to 1 GB.
- The slice made earlier, and the model kept with it, are not touched.

**Guarding against the wrong plate**

- A slice that is an earlier send's plate G-code is not taken for a later print sent to the same printer. (A plate file sent as it is writes no plate file of its own, and while the printer prepares it still shows the last print's 100 %, which no slice's time rules out.)
- Within 30 minutes of a send, when the printer reports a running job whose layer count is another saved slice's, or whose minutes rule out the slice the send was tied to while another with the same layer count fits, the send is tied to that slice instead. The job's name, which holds the plate's name, is kept with the send.
- A slice with no model of its own takes the model of an earlier slice that fits it exactly.

**When nothing matches**

If no saved slice has the printer's layer count (the print was sliced before the plugin captured it, or on another computer), the badge turns amber and only the percent is used. Open the file you sent with **Open…**.

## Live debug recording

Options → **Record Live debug data**: for studying how well the replay follows a print.

**What it records**

- Every report from the printer with the moment it arrived, and from the plugin, what each message from the printer held and when it arrived.
- The replay clock, twice a second.
- What the tracker believed after each report: its pace, the crossings it has seen, whether it trusts the line number.
- How far off the replay was at each layer or percent crossing.
- When the tab was away, and the clock position it was moved to on return.
- The print in numbers (each layer's start and end in the plan, the percent markers, a coarse map from time to G-code line, and hashes that identify the file), and the Problem report.

Switching it on starts the tracker afresh, so the log holds everything the tracker was told.

**Saving it**

- **Save…** (in Options) writes one `rgp-debug-<print>-<date>.jsonl.gz` file, by default in the plugin's `exports` folder inside OrcaSlicer's data folder. The message and Options say where.
- **Save debug recordings in** (just below) puts it in a folder of your choosing instead. Give the full path of a folder on the computer (`~` is your home folder). It is made if missing, and a file is never overwritten: the name gets " (2)".
- It is always written to `exports` first, then copied to your folder in the background, because the first use of a folder makes OrcaSlicer ask for permission. Answer **Yes** to each prompt; the tab keeps working and says it is waiting, for up to about 90 s.
- If the folder can't be used, or you answer No, the recording stays in `exports` and the message says why, so a recording is never lost. The Problem report lists what happened to each saved file (tries, time taken, the first refusal's error).
- The folder setting applies to debug recordings only, not to exported videos and pictures.
- It is also saved by itself when the print ends (finished or failed, once at least 20 reports are recorded), and starting a new recording saves an unsaved one first.

**Limits:** the tab must stay in view while it records, like all of Live. It stops at about 40 MB of text (some fifteen hours of printing). Send the file with the G-code.

**Replaying a recording offline**

```
node tools/replay_debug.js LOG [GCODE] [--layers] [--csv FILE] [--core FILE] [--as-recorded]
```

- Runs the log through the tracker in `src/core.js` and shows the replay's error at each crossing, grouped by the length of the stretch since the last one.
- Given the G-code, it checks that it is the one that was printing. Without it, it uses the plan stored in the log (the layers and percent markers), which is all the tracker needs unless the printer reports G-code line numbers.
- `--core FILE` runs the log through another `core.js`, for example a copy of the one that made the log (with `--as-recorded`), to compare it with the current one.
- Change the tracker and run it again on the same log to see what the change would have done to that print.
