# How the lines are drawn

How the tab draws each line of the print, and what the anti-aliasing options do.
For the options themselves, see [the README](../README.md#colours-shading-and-smoothing).

## Each line at its real size

- Lines are drawn with their actual cross-section from the G-code. Scarf seams, Z contouring (Z anti-aliasing), variable-width walls and gap fill show their real width and height.
- Every line is an exact rounded tube: a capsule, the line thickened by its real width and height, round at both ends.
- Each pixel is worked out from where the view ray really meets it, for its shape, its lighting and its depth.

So where a line runs on into the next move, the surfaces simply meet as they do in the print:

- a curve made of short moves is one smooth line;
- a corner of any angle is round;
- a speck of a loop is one smooth blob, and tight text strokes have no spikes;
- a wide layer fully covers the one below it, from any angle.

**Unretracts:** an extruder-only move is never drawn as a blob, even after a travel to a spot a 32-bit position can't hold exactly. The parser keeps the head position in double precision. (Before, a `G1 E1` after a travel to X98.72 counted as an extrusion a few microns long, drawn as a disc three nozzles wide.)

## Anti-aliasing

Options → **Anti-aliasing**, changeable on the fly:

| Choice | What it does |
|---|---|
| *Browser default* | As before: whatever the browser does |
| *Off* | No smoothing |
| *Multisample 4×* | Smooths the straight edges of each line |
| *Supersample 2×* | Draws at twice the width and height and averages: smooths everything, at about four times the drawing work |
| *Supersample, refined when still* | Draws cheaply while anything moves; once the view is still for a moment, sharpens it over eight slightly shifted supersampled passes (32 samples per pixel), then draws nothing more |

**Why supersampling matters:** the browser's multisampling smooths only the straight edges of each line. The round ends and joins are decided per pixel in the shader, so they stay hard whatever the browser does; only supersampling smooths them.

- *Refined when still* never runs while the tab is out of view.
- Exported pictures and videos follow the choice. A saved picture is always fully refined.
- The caption under the choice says how many samples this screen gives, which tells whether *Browser default* smooths anything at all.

## Soften fine detail

Options → **Soften fine detail** gives what is finer than a few screen pixels flat, steady shading. That calms the flicker and moiré of a zoomed-out view. It fades out as you zoom in, so close-ups are not changed, and it costs no extra drawing time.

- *Off*
- *Thin lines*: goes by the width of a line.
- *Thin lines and layer lines*: goes by how thick a line looks from where you are. That is what matters for a wall seen from the side, where each layer is only a pixel or so tall and the layer lines would otherwise beat against the pixel grid. Zoomed out, the wall looks smooth; the layer lines fade back in as you zoom in.
