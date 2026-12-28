# MondoTools

A Blender add-on that enables some Modo-inspired features in the Blender workflow. Most notably: Nimble gizmo placement similar to Modo's, allowing you to snap the gizmo to any element without modifying your selection, and a one-click face weighting solution that is both better and easier to understand than Blender's native modifier.

![The Mondo Tools sidebar panel](images/mondo_panel.jpg)

## Installation

1. Download this repository as a `.zip` (or zip the folder yourself).
2. In Blender: **Edit > Preferences > Add-ons > Install…** and pick the zip.
3. Enable **Mondo Tools** in the add-on list. The tools appear in the sidebar under the **Mondo** tab.

Requires Blender 5.0 or newer.

### Installation Options

MondoTools installs **no keybindings by default** — nothing about your keymap changes. Three opt-in hotkey groups live in **Edit > Preferences > Add-ons > Mondo Tools**, and all take effect immediately, no restart needed.

**Modo-style selection switching** — `1` for verts, `2` for edges, `3` for faces, `5` for Object Mode, each landing with the circle select tool with a very small size to simulate Modo's drag selection. On curves and other non-mesh editable objects, `1` enters Edit Mode and `5` returns to Object Mode.

The tool switching itself is a shared sub-option (on by default): when enabled, `Q` and the mode keys force the Modo-style tool — circle select in Edit Mode, box select in Object Mode (click selects, a drag box-selects, so objects only move via the gizmo) — at the circle size you set (default 3; 0 leaves the tool's size alone). Turn it off and MondoTools never touches your active tool.

**Modo-style gizmo controls:**

- `Q` — drop the gizmo and restore the default state: pivot back to Median Point, orientation back to Local, gizmo hidden (plus circle select, when the shared sub-option above is on).
- `W` — show the move + scale gizmo.
- `E` — show the rotate gizmo.
- `R` — instant scale
- `Ctrl+W` / `Ctrl+E` — the Blender-style alternative: auto-activate the **Move** / **Rotate** tool. The gizmo belongs to the active tool (and you can drag anywhere in the viewport to transform), instead of the passive viewport gizmos the plain keys show.

**Modo-style selection keys** — in mesh Edit Mode, double-click selects the edge loop in Edge mode, or everything connected (the whole island, across UV seams) in Vertex and Face mode. `Shift`+double-click adds to the selection, `Ctrl`+double-click removes from it.

While a group is enabled it overrides Blender's defaults for those keys in the 3D View; untick the box to get them back instantly.

Set Transform and Set + Align Transform deliberately ship without shortcuts — right-click either button in the Mondo panel and choose **Assign Shortcut** to put them wherever you like.

![Installation options](images/InstallationOptions.jpg)

## The Tools

### Face Weight Normals

![Face Weight Normals modifier panel](images/faceweight_options.jpg)
![Face Weight Normals before and after](images/FWN_baseline.jpg)
![Face Weight Normals before and after](images/FWN_compare.jpg)

One click sets up clean face-weighted shading on the active object: it applies smooth shading with hard edges preserved, and adds a custom geometry-nodes modifier that points vertex normals at the largest surrounding faces. Unlike Blender's stock Weighted Normal modifier, coplanar faces are summed and compete **as a group** by total area, so a large flat region wins over a big single polygon even when it's cut into small pieces. Saves as a geometry node graph, so weighted normals transfer to files without the add-on installed.

- **Angle** — edges sharper than this split the shading.
- **Face Influence** — how strongly the dominant faces take over the normal.
- **Sum Coplanar Faces** — turn off for the classic "largest single face wins" behavior.

### Angle Limited Bevel

Bevels only the edges that matter. Select some geometry, choose an angle limit and whether you want **Convex** (outward) or **Concave** (inward) corners, and click the button — the selection is filtered down to qualifying edges and Blender's interactive bevel starts on just those. Drag to set the width, then fine-tune in the `F9` panel as usual.

### Set Object Origin

A grid of one-click origin placements based on the object's bounding box: **Max/Min/Center** along X and Z, a separate row for Y, plus:

- **Origin to Selected** — in Edit Mode, moves the origin to the median of the selected geometry.
- **Origin to World Zero** — moves the object to the world origin and centers its origin.
- **Alt-click** any of the grid buttons to also zero the object's position on that axis — handy for snapping trim pieces back to the floor or wall.

The section header collapses if you want it out of the way.

### Cut / Copy / Paste Mesh

A geometry clipboard for Edit Mode. Copy (or cut) the selected verts/edges/faces from one mesh, enter Edit Mode on another object, and paste — the new geometry arrives selected and ready to move. Great for moving details between objects without leaving Edit Mode.

### Reflect

Mirror a copy of your selection across any element. In Edit Mode, select the geometry, arm **Reflect**, then click a vertex, edge, or face — the copy appears on the other side, normals facing the right way, with seam vertices welded and the copy left selected.

The tool takes a best guess at the mirror plane from what you clicked and where your selection sits: a face mirrors through its surface, an edge folds geometry over itself, and a vertex picks the axis plane that your selection's open seam lies on — so clicking any vertex on the cut edge of a half-model mirrors it whole. `F9` lets you override the element, the plane (surface, across edge, along edge, or local/global X/Y/Z), mirror in place instead of copying, and toggle the seam merge or set its range (default 0.001). Selected vertices within that range of the mirror plane are snapped onto it and welded to their mirrored copies, so a seam modelled slightly off-center still closes cleanly. Alt-click picks from any object you're editing; right-click or `Esc` disarms the tool.

While the tool is armed, hovering previews the result before you click: the element you're over lights up in cyan, the mirror plane through it is drawn in purple, and a green ghost shows exactly where the mirrored geometry will land. The label by the mouse names the element and the plane that was chosen, and says whether you'll get a copy or mirror in place.

### Linear Falloff

Modo-style linear falloff for Edit Mode: move, rotate, or scale with an effect that fades along an adjustable line, for leans, twists, bends, and tapers. Edges are colored by how strongly they're affected (red is full, blue is none).

The first time, the tool fits a line to your geometry. After that the line stays where you left it, whether you applied or canceled, until you load another file. The tool stays active until you apply it. You can change the line, its length, or any option at any point, even after transforming, and the result updates.

The falloff starts out spanning the longest axis of the selection, or in Connected mode of everything connected to it, measured in the current orientation. Switching between the two spans it again unless you've adjusted it. Run the tool again on the same selection and it comes back where you left it; on a different selection it spans that instead.

The options open below the button while the tool is running and close when it ends. To keep them open, turn on the gear beside the button:

- **Selected / Connected** (`C`) — affect only the selection (or everything visible if nothing is selected), or everything connected to it.
- **Move / Scale** (`W`) or **Rotate** (`E`) — which gizmo is shown.
- **Shape** (`F`) — Linear, Ease In, Ease Out, or Smooth.
- **Mirror at Midpoint** (`M`) — full effect at both ends of the line, fading to none in the middle. Reverse turns that around, for a bulge or pinch in the middle.
- **Span X / Y / Z** — span the line across the selection along that axis of the current orientation, centered on the other two; click again to flip it. If the selection is flat along the axis, it spans the affected geometry instead. If the tool isn't running, this starts it.
- **Reverse** (`I`) — swap where the effect is full and where it's none.
- **Set Points on Click** (`P`) — click the model where the effect is full, then where it ends. Points snap to the nearest vertex, edge, or face; hold `Ctrl` to place them freely.

**Moving the line** — the points only move when you grab them: drag either end to adjust it, or the small handle between them to move the whole line. An end follows the current orientation's axes when it's within 5° of one, and the label by the mouse shows how the line is aligned: a line that's slightly off makes a bend twist. Hold `Shift` to change only the length, or `Ctrl` to snap to a vertex, edge, or face. For more control, click a handle without dragging: the gizmo moves to it, and its arrows and squares move the point along one axis or plane of the current orientation (with `Ctrl`, to line up with an element). Click the handle again, click empty space, or press `Esc` to put the gizmo back. `X` / `Y` / `Z` does the same as the Span buttons.

**Transforming** — drag the gizmo, or press `G` / `R` / `S` to move, rotate, or scale (with the Modo-style gizmo keys on, `R` scales and `E` shows the rotate rings). While transforming, `X` / `Y` / `Z` locks to an axis, `L` locks to the falloff line, `Shift` with any of them locks to the plane instead, and `Ctrl` snaps rotation and scale. Type a number for an exact amount. Right-click cancels.

**Placing the gizmo** — it follows Blender's pivot and orientation settings. Set Transform, Set + Align Transform, and Drop Transform all work while the falloff is running, from the panel or your own shortcuts, so you can twist or bend around any point.

**`Ctrl+Z`** undoes the last transform, **`Enter`** (or the panel button) applies everything as one undo step, and **`Esc`** cancels. After applying, `F9` still adjusts what's affected, the length, shape, mirroring, direction, and start point.

### Radial Falloff

Like Linear Falloff, but the effect fades outward from a center to the surface of an adjustable sphere or ellipsoid, for bulges, dents, and soft pulls. Transforming, placing the gizmo, undoing, and applying all work the same, and so do the options except for these:

- **Span X / Y / Z** (`X` / `Y` / `Z`) — center a sphere on the selection, as wide as the selection is along that axis.
- **Fit Bounds** (`B`) — fit an ellipsoid around the selection's bounds. The tool starts as a sphere spanning the longest axis, so this suits compact shapes, where the sphere would barely reach the surface.
- **Reverse** (`I`) — full effect outside, none at the center.
- **Set Points on Click** (`P`) — click the center, then where the effect ends.
- There is no Mirror at Midpoint, and no falloff line to lock to with `L`.

Drag a blue handle to change the radius along its axis, or hold `Shift` to scale all three. Drag the red handle to move the falloff, or click it to get a gizmo there. When the red handle would be under the gizmo, it's drawn beside the center with a line to it. Hold `Ctrl` while dragging any handle to snap to a vertex, edge, or face.

Only one falloff runs at a time: starting the other one applies the first. Each remembers its own options and position.

### Mesh Cleanup

Modo's Mesh Cleanup in one click. In Object Mode it cleans every selected mesh; in Edit Mode it works on the selected geometry, or on everything visible if nothing is selected. The status bar reports what was fixed.

The gear beside it shows the options below the button, where they stay until you click it again. They choose which operations run and are saved with the scene; `F9` changes them after the fact:

- **Remove Floating Vertices** — deletes vertices that aren't connected to anything.
- **Remove Two Point Polygons** — deletes loose edges with no face.
- **Fix Duplicate Points in Polygons** — collapses zero-length edges and zero-area faces.
- **Remove Colinear Vertices** — removes unneeded vertices along a straight edge (the edge itself stays), keeping any where a seam or sharp edge starts or stops.
- **Fix Face Normals** — recalculates normals to face outside. Off by default.
- **Merge Vertices** — combines vertices in the same place.
- **Merge Disco UVs** — welds UVs of one vertex that are split but in the same place.
- **Unify Polygons** — deletes duplicate faces on top of each other, if their direction, material, UVs, and colors match. **Force Unify** (off by default) deletes them even if those differ.
- **Fix Gaps** — where a vertex sits on the open edge of a neighboring face, adds it to that face so the two connect.
- **Distance** — how close together things must be to count as in the same place.

### Set Transform / Set + Align Transform

Click-to-place working axes. Arm the tool, then click anywhere on your model:

- **Set Transform** places the 3D cursor snapped to the nearest vertex, edge midpoint, or face center, and sets the pivot to the cursor.
- **Set + Align Transform** does the same and also aligns the transform orientation to the surface you clicked — so your gizmo sits flat on an angled face, or runs along an edge.

While a tool is armed, hovering previews the click: the vertex, edge, or face you would snap to lights up in cyan with a dot where the cursor will land. Set + Align also draws the resulting X/Y/Z axes, and highlights the element the orientation comes from in purple when it differs from the snap target. Only elements you can actually see are picked; turn on X-ray to reach the ones behind.

After a click, `F9` opens a rich set of options: snap target (vertex/edge/face/exact surface point), which element the orientation reads from, which direction becomes the gizmo's Z axis, twist anchoring (world, edge, longest edge, view), flipping, and 90° steps. In Object Mode it works on whole objects (Alt-click to target unselected ones); in Edit Mode, Alt-click searches every object you're editing. Right-click or `Esc` disarms the tool.

When you're done working with the aligned axes, **Drop Transform** puts everything back to a standard state in one click: pivot returns to Median Point, orientation to Local, and the gizmo is hidden. Using Set or Set + Align Transform again re-shows the gizmo automatically.

The add-on also quietly mirrors your first transform-orientation slot to the second one, so orientation-switching pie menus and scripts always see a consistent pair.

### Reload Addon
Developer convenience: reloads all MondoTools modules from disk without restarting Blender. Only appears when the addon is running from a git checkout — installed releases don't show it.

## Scripts folder

`Scripts/` contains standalone utilities meant to be run from Blender's Text Editor (open the file, press **Run Script**) — they are not part of the installed add-on.

## License

See [LICENSE](LICENSE).

## Connect

<p align="left">
  <a href="https://www.linkedin.com/in/colin-c-967bb2165/"><img src="images/Icons/LinkedIn_Low.png" alt="LinkedIn" width="50" height="50"></a>
  <a href="https://colincw.artstation.com/"><img src="images/Icons/Artstation_low.png" alt="ArtStation" width="50" height="50"></a>
  <a href="https://bsky.app/profile/lechooga.bsky.social"><img src="images/Icons/BlueSky_Low.png" alt="BlueSky" width="50" height="50"></a>
</p>
