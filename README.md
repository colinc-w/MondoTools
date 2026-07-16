# MondoTools

A Blender add-on that enables some Modo-inspired features in the Blender workflow. Most notably: Nimble gizmo placement similar to Modo's, allowing you to snap the gizmo to any element without modifying your selection, and a one-click face weighting solution that is both better and easier to understand than Blender's native modifier.

![The Mondo Tools sidebar panel](images/mondo_panel.jpg)

## Installation

1. Download this repository as a `.zip` (or zip the folder yourself).
2. In Blender: **Edit > Preferences > Add-ons > Install…** and pick the zip.
3. Enable **Mondo Tools** in the add-on list. The tools appear in the sidebar under the **Mondo** tab.

Requires Blender 4.0 or newer.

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

![Set Object Origin buttons](images/set-object-origin.png)

A grid of one-click origin placements based on the object's bounding box: **Max/Min/Center** along X and Z, a separate row for Y, plus:

- **Origin to Selected** — in Edit Mode, moves the origin to the median of the selected geometry.
- **Origin to World Zero** — moves the object to the world origin and centers its origin.
- **Alt-click** any of the grid buttons to also zero the object's position on that axis — handy for snapping trim pieces back to the floor or wall.

The section header collapses if you want it out of the way.

### Cut / Copy / Paste Mesh

A geometry clipboard for Edit Mode. Copy (or cut) the selected verts/edges/faces from one mesh, enter Edit Mode on another object, and paste — the new geometry arrives selected and ready to move. Great for moving details between objects without leaving Edit Mode.

### Set Transform / Set + Align Transform

![Gizmo snapped and aligned to a clicked face](images/set-align-transform.png)

Click-to-place working axes. Arm the tool, then click anywhere on your model:

- **Set Transform** places the 3D cursor snapped to the nearest vertex, edge midpoint, or face center, and sets the pivot to the cursor.
- **Set + Align Transform** does the same and also aligns the transform orientation to the surface you clicked — so your gizmo sits flat on an angled face, or runs along an edge.

After a click, `F9` opens a rich set of options: snap target (vertex/edge/face/exact surface point), which element the orientation reads from, which direction becomes the gizmo's Z axis, twist anchoring (world, edge, longest edge, view), flipping, and 90° steps. In Object Mode it works on whole objects (Alt-click to target unselected ones); in Edit Mode, Alt-click searches every object you're editing. Right-click or `Esc` disarms the tool.

The add-on also quietly mirrors your first transform-orientation slot to the second one, so orientation-switching pie menus and scripts always see a consistent pair.

### Reload Addon
Developer convenience: reloads all MondoTools modules from disk without restarting Blender.

## Scripts folder

`Scripts/` contains standalone utilities meant to be run from Blender's Text Editor (open the file, press **Run Script**) — they are not part of the installed add-on.

## License

See [LICENSE](LICENSE).

## Connect

<p align="left">
  <a href="https://www.linkedin.com/in/colin-c-967bb2165/"><img src="images/Icons/Linkedin_Low.png" alt="LinkedIn" width="50" height="50"></a>
  <a href="https://colincw.artstation.com/"><img src="images/Icons/Artstation_Low.png" alt="ArtStation" width="50" height="50"></a>
  <a href="https://bsky.app/profile/lechooga.bsky.social"><img src="images/Icons/BlueSky_Low.png" alt="BlueSky" width="50" height="50"></a>
</p>
