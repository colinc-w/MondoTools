"""Hover preview for the click-to-place tools (library module, no operators).

While a pick tool is armed it calls show() with what a click would do right
now; a pair of viewport draw handlers paints that until hide() or stop().
Only plain world-space data is stored for drawing, never bmesh elements, which
can be invalidated between events.

It also owns the caches that keep per-mouse-move picking cheap. They only fill
while a preview is running and are dropped whenever the scene changes.
"""

import bpy
import blf
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from math import cos, sin, pi
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import tessellate_polygon
from bpy_extras.view3d_utils import location_3d_to_region_2d

SNAP_COLOR = (0.1, 0.85, 1.0)
ALIGN_COLOR = (0.8, 0.45, 1.0)   # also the mirror plane
GHOST_COLOR = (0.4, 1.0, 0.45)
AXIS_PIXELS = 60.0

_draw_handles = []
_region_ptr = 0   # region the tool is armed in; other viewports stay clean
# (draw_3d, draw_2d) of a tool that other pick tools can run on top of, called as
# func(region, rv3d, scale). Survives start()/stop(); its owner clears it.
background = None
_preview = None   # dict passed to show(), or None when nothing is hovered
_bmesh_cache = None      # (object name, BMesh of its evaluated mesh)
_positions_cache = {}    # object name -> (element counts, position arrays)
_scene_cache = {}        # see cached()
_cage_cache = {}         # object name -> (element counts, (BVHTree, center))


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def start(region):
    """Begin previewing in the given viewport region."""
    global _region_ptr
    stop()
    _region_ptr = region.as_pointer()
    view = bpy.types.SpaceView3D
    _draw_handles.append(view.draw_handler_add(_draw_3d, (), 'WINDOW', 'POST_VIEW'))
    _draw_handles.append(view.draw_handler_add(_draw_2d, (), 'WINDOW', 'POST_PIXEL'))
    for handlers, func in _scene_handlers():
        if func not in handlers:
            handlers.append(func)


def stop():
    """Remove the preview entirely. Safe to call when nothing is running."""
    global _region_ptr
    hide()
    drop_caches()
    _region_ptr = 0
    while _draw_handles:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handles.pop(), 'WINDOW')
    for handlers, func in _scene_handlers():
        if func in handlers:
            handlers.remove(func)


def show(**preview):
    """Display a preview.

    position     - world position the cursor would be placed at
    snap_shape   - (kind, world coords) of the element being snapped to
    align_shape  - same for the orientation source, or None to not draw one
    rotation     - 3x3 orientation to draw as axes, or None
    label        - text shown next to the mouse
    mouse_co     - region-space mouse position
    mode         - context.mode the preview was made in
    xray         - draw the shapes through other surfaces

    and optionally, for Reflect:

    plane        - the four world-space corners of a mirror plane
    ghost        - (Ghost, matrix) to draw transformed by the matrix

    A tool that draws itself through the background passes only label, mouse_co
    and mode.
    """
    global _preview
    _preview = preview
    _redraw()


def hide():
    global _preview
    if _preview is not None:
        _preview = None
        _redraw()


def shown_mode():
    """context.mode of the preview on screen, or None when there is none."""
    return _preview['mode'] if _preview is not None else None


def _redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


# ---------------------------------------------------------------------------
# Caches
# ---------------------------------------------------------------------------

def _scene_handlers():
    h = bpy.app.handlers
    return ((h.depsgraph_update_post, _on_scene_change),
            (h.frame_change_post, _on_scene_change),
            (h.undo_post, _on_scene_change),
            (h.redo_post, _on_scene_change),
            (h.load_pre, _on_load_pre))


def _on_scene_change(*_args):
    drop_caches()


def _on_load_pre(*_args):
    global background
    # The modal operator dies with the old file, so nothing else cleans up
    background = None
    stop()


def drop_caches():
    global _bmesh_cache
    _scene_cache.clear()
    if _bmesh_cache is not None:
        _bmesh_cache[1].free()
        _bmesh_cache = None
    _positions_cache.clear()
    _cage_cache.clear()


def cached_bmesh(obj, build):
    """BMesh from build(), kept until the scene changes or another object is
    asked for. Owned by the cache: callers must not free it."""
    global _bmesh_cache
    if _bmesh_cache is None or _bmesh_cache[0] != obj.name:
        drop_caches()
        _bmesh_cache = (obj.name, build())
    return _bmesh_cache[1]


def _cached(cache, bm, obj, build):
    """build(), remembered per Edit Mode object while a preview is running."""
    counts = (len(bm.verts), len(bm.edges), len(bm.faces))
    if _draw_handles and obj is not None:
        entry = cache.get(obj.name)
        if entry is None or entry[0] != counts:
            entry = cache[obj.name] = (counts, build())
        return entry[1]
    return build()


def element_positions(bm, obj):
    """Local-space (verts, edge midpoints, face centers) of an Edit Mode mesh
    as Nx3 arrays. Hidden elements are NaN so they can never be nearest."""
    hidden = (float('nan'),) * 3

    def array(elems, position):
        return np.array([hidden if e.hide else position(e)[:] for e in elems],
                        dtype=np.float64).reshape(-1, 3)

    return _cached(_positions_cache, bm, obj, lambda: (
        array(bm.verts, lambda v: v.co),
        array(bm.edges, lambda e: (e.verts[0].co + e.verts[1].co) / 2),
        array(bm.faces, lambda f: f.calc_center_median()),
    ))


def cached_cage(bm, obj):
    """(BVHTree, average vertex position) of an Edit Mode mesh, local space."""
    def build():
        bm.faces.index_update()  # the tree reports faces by this index
        center = sum((v.co for v in bm.verts), Vector()) / max(len(bm.verts), 1)
        return BVHTree.FromBMesh(bm), center

    return _cached(_cage_cache, bm, obj, build)


def cached(key, build):
    """build(), remembered until the scene changes while a preview is running."""
    if not _draw_handles:
        return build()
    if key not in _scene_cache:
        _scene_cache[key] = build()
    return _scene_cache[key]


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

class Ghost:
    """World-space copy of some geometry, drawn see-through.

    The GPU batches are built on first use and then reused, so following the
    mouse costs only a new matrix however dense the geometry is.

    lines - Nx3 float32 array, two points per edge
    tris  - Nx3 float32 array, three points per triangle
    verts - positions of verts without an edge to show them
    """

    def __init__(self, lines, tris, verts):
        self.lines, self.tris, self.verts = lines, tris, verts
        self._batches = {}

    def draw(self, region, scale, line_alpha, fill_alpha):
        if fill_alpha and len(self.tris):
            _draw_tris(self.tris, (*GHOST_COLOR, fill_alpha), self._batches)
        if len(self.lines):
            _draw_lines(region, self.lines, (*GHOST_COLOR, line_alpha), 1.5 * scale,
                        self._batches)


def _batch(shader, kind, coords, batches):
    """Batch for coords, kept in the batches dict when there is one."""
    if batches is None:
        return batch_for_shader(shader, kind, {"pos": coords})
    if kind not in batches:
        batches[kind] = batch_for_shader(shader, kind, {"pos": coords})
    return batches[kind]


def _draw_tris(coords, color, batches=None):
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    batch = _batch(shader, 'TRIS', coords, batches)
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_lines(region, coords, color, width, batches=None):
    """Draw coords as separate segments, two points each."""
    shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    batch = _batch(shader, 'LINES', coords, batches)
    shader.bind()
    shader.uniform_float("viewportSize", (region.width, region.height))
    shader.uniform_float("lineWidth", width)
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_dot(center, radius, color):
    steps = 20
    ring = [(center[0] + radius * cos(2 * pi * i / steps),
             center[1] + radius * sin(2 * pi * i / steps), 0.0)
            for i in range(steps + 1)]
    tris = []
    for a, b in zip(ring, ring[1:]):
        tris += ((center[0], center[1], 0.0), a, b)
    _draw_tris(tris, color)


def _outline(coords):
    """Segments around a polygon, two points each."""
    return [co for pair in zip(coords, coords[1:] + coords[:1]) for co in pair]


def _draw_text(region, text, position, scale):
    """Text with a shadow, kept inside the viewport."""
    font = 0
    blf.size(font, 12.0 * scale)
    x = max(0.0, min(position[0], region.width - blf.dimensions(font, text)[0] - 10.0 * scale))
    blf.enable(font, blf.SHADOW)
    blf.shadow(font, 3, 0.0, 0.0, 0.0, 1.0)
    blf.shadow_offset(font, 1, -1)
    blf.color(font, 1.0, 1.0, 1.0, 1.0)
    blf.position(font, x, position[1], 0.0)
    blf.draw(font, text)
    blf.disable(font, blf.SHADOW)


def _draw_label(region, scale):
    """The preview's label, next to the mouse."""
    _draw_text(region, _preview['label'],
               Vector(_preview['mouse_co']) + Vector((18.0, -26.0)) * scale, scale)


def _draw_shape(region, shape, color, scale, strength):
    kind, coords = shape
    if kind == 'EDGE':
        _draw_lines(region, coords, (*color, strength), 4.0 * scale)
    elif kind == 'FACE':
        tris = [coords[i] for tri in tessellate_polygon([coords]) for i in tri]
        if tris:
            _draw_tris(tris, (*color, 0.3 * strength))
        _draw_lines(region, _outline(coords), (*color, strength), 2.0 * scale)
    # Verts are dots, which are drawn in pixel space by _draw_2d


def _toward_viewer(rv3d):
    """Matrix nudging things off the surface they lie on, without moving them
    on screen, so depth testing doesn't make the two flicker through each other."""
    view = rv3d.view_matrix.inverted()
    if rv3d.is_perspective:
        eye = view.translation
        return (Matrix.Translation(eye) @ Matrix.Diagonal((0.998, 0.998, 0.998, 1.0))
                @ Matrix.Translation(-eye))
    return Matrix.Translation(view.col[2].to_3d() * rv3d.view_distance * 0.002)


def _world_per_pixel(region, rv3d, position):
    """World-space size of one pixel at the given depth."""
    w = (rv3d.perspective_matrix @ position.to_4d()).w
    return 2.0 * abs(w) / (rv3d.window_matrix[0][0] * region.width)


def _active_region():
    """The region to draw in, or None if this redraw isn't for us."""
    region = bpy.context.region
    if (_preview is None and background is None or region is None
            or region.as_pointer() != _region_ptr):
        return None
    return region


def _draw_3d():
    region = _active_region()
    if region is None:
        return
    rv3d = bpy.context.region_data
    scale = bpy.context.preferences.system.ui_scale

    gpu.state.blend_set('ALPHA')
    # Our own see-through shapes shouldn't hide each other, and a mirror plane
    # lying flat on the picked face would flicker against its highlight
    depth_mask = gpu.state.depth_mask_get()
    gpu.state.depth_mask_set(False)
    if background is not None:
        background[0](region, rv3d, scale)
    if _preview is None or 'snap_shape' not in _preview:
        gpu.state.depth_mask_set(depth_mask)
        gpu.state.blend_set('NONE')
        return

    nudge = _toward_viewer(rv3d)
    plane, ghost = _preview.get('plane'), _preview.get('ghost')

    # The plane and the mirrored result often end up inside or behind the
    # model, so a faint version of their outlines shows through everything
    if plane is not None:
        _draw_lines(region, _outline(plane), (*ALIGN_COLOR, 0.3), 1.5 * scale)
    if ghost is not None:
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(ghost[1])
            ghost[0].draw(region, scale, 0.15, 0.0)

    # An element can be partly behind something else; only x-ray shows that part
    if not _preview['xray']:
        gpu.state.depth_test_set('LESS_EQUAL')
    with gpu.matrix.push_pop():
        gpu.matrix.multiply_matrix(nudge)
        if ghost is not None:
            with gpu.matrix.push_pop():
                gpu.matrix.multiply_matrix(ghost[1])
                ghost[0].draw(region, scale, 0.8, 0.12)
        if plane is not None:
            _draw_shape(region, ('FACE', plane), ALIGN_COLOR, scale, 0.7)
        if _preview['align_shape'] is not None:
            _draw_shape(region, _preview['align_shape'], ALIGN_COLOR, scale, 0.7)
        _draw_shape(region, _preview['snap_shape'], SNAP_COLOR, scale, 1.0)
    gpu.state.depth_test_set('NONE')
    gpu.state.depth_mask_set(depth_mask)

    rotation = _preview['rotation']
    if rotation is not None:
        origin = _preview['position']
        length = AXIS_PIXELS * scale * _world_per_pixel(region, rv3d, origin)
        theme = bpy.context.preferences.themes[0].user_interface
        for i, color in enumerate((theme.axis_x, theme.axis_y, theme.axis_z)):
            # Z is the axis being aligned, so it reads strongest
            _draw_lines(region, [origin, origin + rotation.col[i] * length],
                        (*color[:3], 1.0), (5.0 if i == 2 else 3.0) * scale)
    gpu.state.blend_set('NONE')


def _draw_2d():
    region = _active_region()
    if region is None:
        return
    rv3d = bpy.context.region_data
    scale = bpy.context.preferences.system.ui_scale

    def dot(world_co, radius, color):
        center = location_3d_to_region_2d(region, rv3d, world_co)
        if center is not None:
            _draw_dot(center, (radius + 1.5) * scale, (0.0, 0.0, 0.0, 0.8))
            _draw_dot(center, radius * scale, (*color, 1.0))

    gpu.state.blend_set('ALPHA')
    if background is not None:
        background[1](region, rv3d, scale)
    if _preview is None or 'snap_shape' not in _preview:
        if _preview is not None:
            _draw_label(region, scale)
        gpu.state.blend_set('NONE')
        return

    ghost = _preview.get('ghost')
    if ghost is not None:
        for co in ghost[0].verts:
            dot(ghost[1] @ co, 3.0, GHOST_COLOR)
    align_shape = _preview['align_shape']
    if align_shape is not None and align_shape[0] == 'VERT':
        dot(align_shape[1][0], 4.0, ALIGN_COLOR)
    dot(_preview['position'], 6.0 if _preview['snap_shape'][0] == 'VERT' else 4.0, SNAP_COLOR)

    _draw_label(region, scale)
    gpu.state.blend_set('NONE')
