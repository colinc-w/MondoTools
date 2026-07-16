# MondoTools

A Blender add-on that enables some Modo-inspired features in the Blender workflow. Most notably: Nimble gizmo placement similar to Modo's, allowing you to snap the gizmo to any element without modifying your selection, and a one-click face weighting solution that is both better and easier to understand than Blender's native modifier.

![The Mondo Tools sidebar panel](images/mondo_panel.jpg)

## Installation

1. Download this repository as a `.zip` (or zip the folder yourself).
2. In Blender: **Edit > Preferences > Add-ons > Install…** and pick the zip.
3. Enable **Mondo Tools** in the add-on list. The tools appear in the sidebar under the **Mondo** tab.

Requires Blender 4.0 or newer.

### Installation Options

MondoTools installs **no keybindings by default** — nothing about your keymap changes. Two opt-in hotkey groups live in **Edit > Preferences > Add-ons > Mondo Tools**, and both take effect immediately, no restart needed.

**Modo-style selection switching** — `1` for verts, `2` for edges, `3` for faces, `5` for Object Mode, each landing with the circle select tool with a very small size to simulate Modo's drag selection. On curves and other non-mesh editable objects, `1` enters Edit Mode and `5` returns to Object Mode.

The tool switching itself is a shared sub-option (on by default): when enabled, `Q` and the mode keys force the Modo-style tool — circle select in Edit Mode, tweak select in Object Mode — at the circle size you set (default 3; 0 leaves the tool's size alone). Turn it off and MondoTools never touches your active tool.

**Modo-style gizmo controls:**

- `Q` — drop the gizmo and restore the default state: pivot back to Median Point, orientation back to Local, gizmo hidden (plus circle select, when the shared sub-option above is on).
- `W` — show the move + scale gizmo.
- `E` — show the rotate gizmo.
- `R` — instant scale
- `Ctrl+W` / `Ctrl+E` — the Blender-style alternative: auto-activate the **Move** / **Rotate** tool. The gizmo belongs to the active tool (and you can drag anywhere in the viewport to transform), instead of the passive viewport gizmos the plain keys show.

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

### Set Transform / Set + Align Transform

Click-to-place working axes. Arm the tool, then click anywhere on your model:

- **Set Transform** places the 3D cursor snapped to the nearest vertex, edge midpoint, or face center, and sets the pivot to the cursor.
- **Set + Align Transform** does the same and also aligns the transform orientation to the surface you clicked — so your gizmo sits flat on an angled face, or runs along an edge.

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
