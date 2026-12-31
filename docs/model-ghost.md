# The model's ghost in detail

How the ghost (Options → **Model shadow**, or the **Ghost** button) finds, places and keeps the model, and its limits.
For what the ghost is and its controls, see [the README](../README.md#the-models-ghost).

- [What is drawn](#what-is-drawn)
- [Finding the model](#finding-the-model)
- [Placing it](#placing-it)
- [Keeping it with the slice](#keeping-it-with-the-slice)
- [Large models](#large-models)

## What is drawn

- **The real mesh**, as OrcaSlicer holds it, not something rebuilt from the toolpaths (that would show the layers). It is drawn in the filament's colour, faint and smooth, like OrcaSlicer's own.
- **Only what is above the layer being printed**, so the ghost shrinks as the print grows.
- **With All Layers off**, the model is cut at the layer being printed in the same way. The layers below are drawn from the printed lines themselves: the shell they made (outer and overhang walls, top and bottom surfaces, without infill or the purge tower). Options → **Layers already printed (All Layers off)** chooses how:
  - *Ghosted lines* (the default): the filament's colour faded into the background, so the current layer stands out.
  - *Lines in colour*: the colours of the view, as in the full view.
  - *The model's shape*: the earlier behaviour, the whole model as a ghost, with nothing under the layer but the supports printed so far.

  It applies when All Layers is off and the ghost is on. A print with no outer walls or surfaces marked in its G-code keeps the whole model.
- **Supports** are drawn apart from the shell, since the model has none. The ones printed so far (under the layer being printed) and the ones still to come (in the normal view as well) are a see-through ghost like the model. They are drawn as one see-through body, the nearest line coloured once, so dense supports (tree supports, say) do not pile up to solid. With *Lines in colour*, the printed supports are in the view's colours.
- **The ghost's Opacity slider** sets the ghosted lines too, evenly from nothing, through how they always looked (at 0.22), to solid: the see-through supports and the faded layers with All Layers off. It still works for those lines when there is no model.

## Finding the model

The tab tells the plugin the size and place of the print it has loaded. The plugin finds the model parts that match among the objects OrcaSlicer has open, puts them in the print's frame and sends the triangles.

**What is searched**

- A project can hold other objects, other plates or another model altogether. Any combination of the project's objects can be the print (an object may have been left out).
- Modifiers, negative volumes and support blockers are left out.

**When several sets fit about equally** (variants of a design on separate plates, say, which can't be told apart by size):

1. Sets of the same objects count as one only when they are laid out alike; the same parts arranged another way are different prints.
2. The set that stands where the print does on its own plate is favoured. The print's coordinates are its plate's, and the project puts plates 1.2 beds apart.
3. Then the first layer's outer walls in the G-code are compared with each candidate's outline cut just above the bed, and the one whose outline clearly matches best is taken (the same shape wherever the plate puts it).
4. Parts with the same outline are told apart by how well their names appear in the name of the job that was sent (which holds the plate's name).
5. Failing that, the first is taken.

The Problem report's "last search for the print's model" says which sets fitted, the outline scores and what was taken.

**Near misses**

- **A few mm off in size** (settings that resize a print): used, and the tab says so. Not saved.
- **Outline bigger than the model**, because something printed apart from it counts as part of the shell (a prime tower the G-code doesn't label as one, say): the tab also sends the outline's sizes without its separate pieces, and the plugin tries those, but only when the outline as a whole fits nothing.
- **A different model open in OrcaSlicer**: the tab says so, with both sizes, instead of drawing something wrong.
- **Nothing open and nothing kept**: the tab says to open the project the print was sliced from and switch the ghost off and on.

## Placing it

- The model is placed by the middle and the top of the print.
- For an exact fit only, it is stretched by the little that settings such as compensation make of the difference, so its edges are where the print's are. The walls run through the middle of the lines as drawn, so the model reaches half the walls' width past them. The scale used is in the problem report.
- The print is measured by its outer and overhang walls (the top and bottom surfaces lie inside them), so a stray line the slicer tagged as a surface, such as a skirt loop, cannot stretch the measure.

## Keeping it with the slice

- The model is kept with the slice, like the G-code: saved as `.captures/<id>.model` next to the slice's G-code, the moment the print is sent with the ghost on, or the first time the tab shows the ghost for it. It goes when that slice drops out of the history.
- So the ghost still works after you open another project while the print runs. Live and re-opening a saved slice use the saved copy. Without one, the project must still be open in OrcaSlicer.
- A model that matches only roughly is kept too, marked as rough; an exact match replaces it later. So a print is not left without its ghost.
- When a print is sent, the whole project is kept with its slice only if it is small (up to 250,000 triangles). A bigger one is kept when the tab shows its ghost, and then only the objects that printed.

## Large models

Reading the model keeps OrcaSlicer's interface waiting, so it is kept small:

- Each distinct part is fetched once, and boxes are taken from OrcaSlicer where it gives them.
- Only the objects that turn out to be the print (one plate's worth, in a project of several) have their triangles read.
- Reading gives up after 8 seconds.

**Thinning**

- A model over 800,000 triangles is thinned to fit: each different mesh is read once, thinned by merging its vertices on a grid, and placed as often as it stands. This suits a plate of many small parts, and one very detailed part (a spool, say).
- Up to 5 million triangles of different meshes are read for this (the limit was 1.2 million, and a 1.2-million-triangle spool got no ghost). Thinning 1.2 million takes about 0.6 s, and it gives up at the same 8 seconds. Past that, the ghost is skipped.
- The thinned model is what is kept with the slice. The Problem report says what was thinned.

**numpy:** OrcaSlicer does not ship it, so the mesh is read a vertex at a time, which takes a moment on a large model. With numpy installed, the plugin uses OrcaSlicer's own matrices.

**Diagnostics:** in the local build, **Playback Local diagnostics** shows what OrcaSlicer reports about the model.
