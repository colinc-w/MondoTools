"""The base of the falloff tools (Linear Falloff, Radial Falloff): move, rotate
and scale with an effect that fades over a field the user adjusts.

A tool stays active until it's applied. Everything is recalculated from the
vertex positions it started with, so the field and its options can be changed
after transforming and the result follows.

FalloffTool has everything but the field itself, which subclasses define.
"""

import json
from math import atan2, cos, degrees, pi, radians, sin

import bpy
import bmesh
import gpu
import numpy as np
from bpy_extras.view3d_utils import (
    location_3d_to_region_2d,
    region_2d_to_location_3d,
    region_2d_to_origin_3d,
    region_2d_to_vector_3d,
)
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector
from mathutils.geometry import intersect_line_line, intersect_line_plane

from . import PickPreview
from . import TransformTools
from .TransformTools import (
    _arm_tool,
    _disarm_tool,
    _event_in_region,
    _is_xray,
    _pick_at,
)

_TAG = 'falloff'
# Tools that reposition the pivot and axes, usable while the falloff runs
_PLACEMENT_TAGS = {'align', 'no_align'}
_PLACEMENT_IDNAMES = {
    'mesh.set_transform_align', 'mesh.set_transform_no_align', 'mondo.drop_transform',
}

tools = {}        # name -> operator class, added by the modules of the tools
_session = None   # the running operator
_kept = {}        # tool name -> its field, where it was last left
_kept_for = {}    # tool name -> (selection, affect, automatic field) it was left with
_next_timer = None  # waits to start a tool after another, see _start_next()
_last = None      # (token, _Geometry) of the last applied falloff, for F9

SHAPE_ITEMS = [
    ('LINEAR', "Linear", "Fades evenly"),
    ('EASE_IN', "Ease In", "Fades quickly from the full end, then levels off"),
    ('EASE_OUT', "Ease Out", "Holds near the full end, then drops off quickly"),
    ('SMOOTH', "Smooth", "Eases in and out"),
]
AFFECT_ITEMS = [
    ('SELECTED', "Selected", "Only the selection, or everything visible if nothing is selected"),
    ('CONNECTED', "Connected", "Everything connected to the selection"),
]
GIZMO_ITEMS = [
    ('MOVE', "Move / Scale", "Arrows to move and boxes to scale", 'GIZMO', 0),
    ('ROTATE', "Rotate", "Rings to rotate", 'ORIENTATION_GIMBAL', 1),
]
_AFFECT_NAMES = {item[0]: item[1] for item in AFFECT_ITEMS}
_SHAPE_NAMES = {item[0]: item[1] for item in SHAPE_ITEMS}
_KIND_NAMES = {'MOVE': "Move", 'ROTATE': "Rotate", 'SCALE': "Scale"}

_HANDLE_PIXELS = 14.0  # how close to a handle the mouse has to be to grab it
_DRAG_PIXELS = 4.0     # how far to drag before a click counts as a drag
_GIZMO_PIXELS = 85.0   # length of the gizmo's arrows
_LINE_AXIS = 3         # index of the falloff line in the list of lockable axes

_DIGITS = {name: str(i) for i, name in enumerate(
    ('ZERO', 'ONE', 'TWO', 'THREE', 'FOUR', 'FIVE', 'SIX', 'SEVEN', 'EIGHT', 'NINE'))}
_DIGITS.update({f'NUMPAD_{i}': str(i) for i in range(10)})
_DIGITS.update({'PERIOD': '.', 'NUMPAD_PERIOD': '.', 'MINUS': '-', 'NUMPAD_MINUS': '-'})

# Passed through while nothing is being dragged, so the view stays usable
_NAVIGATION = {
    'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'WHEELINMOUSE', 'WHEELOUTMOUSE',
    'TRACKPADPAN', 'TRACKPADZOOM', 'MOUSEROTATE', 'MOUSESMARTZOOM', 'HOME',
    'EQUAL', 'MINUS', 'NUMPAD_PERIOD', 'NUMPAD_PLUS', 'NUMPAD_MINUS', 'NUMPAD_SLASH',
    *(f'NUMPAD_{i}' for i in range(10)),
}
_MOUSE_BUTTONS = {'LEFTMOUSE', 'MIDDLEMOUSE', 'RIGHTMOUSE'}


# ---------------------------------------------------------------------------
# Falloff math
# ---------------------------------------------------------------------------

def shape_weights(x, shape):
    """Apply a SHAPE_ITEMS choice to weights that fade evenly."""
    if shape == 'EASE_IN':
        return x * x
    if shape == 'EASE_OUT':
        return 1.0 - (1.0 - x) ** 2
    if shape == 'SMOOTH':
        return x * x * (3.0 - 2.0 * x)
    return x


def apply_transforms(points, weights, transforms):
    """Run a list of transforms, scaling the amount of each by the weights.

    Weighting the angle and factor rather than blending between the old and new
    positions is what makes rotations twist and bend without squashing.

    Transforms are plain lists, so they can be stored on the operator as JSON:
        ['MOVE', offset]
        ['ROTATE', axis, angle, pivot]
        ['SCALE', factors, basis as rows of axes, pivot]
    """
    active = np.nonzero(weights > 0.0)[0]
    result = points.copy()
    co = points[active]
    w = weights[active][:, None]
    for kind, *args in transforms:
        if kind == 'MOVE':
            co = co + np.array(args[0]) * w
            continue
        pivot = np.array(args[2])
        rel = co - pivot
        if kind == 'ROTATE':
            axis, angle = np.array(args[0]), args[1] * w
            c, s = np.cos(angle), np.sin(angle)
            rel = (rel * c + np.cross(axis, rel) * s
                   + axis * (rel @ axis)[:, None] * (1.0 - c))
        else:
            basis = np.array(args[1])
            rel = (rel @ basis.T * (1.0 + (np.array(args[0]) - 1.0) * w)) @ basis
        co = pivot + rel
    result[active] = co
    return result


class _Geometry:
    """The visible verts of the meshes in Edit Mode, as world-space arrays.

    Holds indices rather than bmesh elements, which other tools can invalidate.

    rest     - Nx3 positions before the falloff
    selected - mask of the selected verts, or of all if nothing is selected
    edges    - Mx2 indices into rest
    """

    def __init__(self, context):
        self.parts = []
        rest, selected, edges = [], [], []
        total = 0
        for ob in context.objects_in_mode_unique_data:
            if ob.type != 'MESH':
                continue
            bm = bmesh.from_edit_mesh(ob.data)
            verts = [v for v in bm.verts if not v.hide]
            if not verts:
                continue
            bm.verts.index_update()
            order = {v.index: total + i for i, v in enumerate(verts)}
            local = np.array([v.co[:] for v in verts], dtype=np.float64)
            matrix = np.array(ob.matrix_world, dtype=np.float64)
            self.parts.append({
                'name': ob.name, 'count': len(bm.verts), 'indices': list(order),
                'slice': slice(total, total + len(verts)), 'local': local,
                'inverse': np.array(ob.matrix_world.inverted_safe(), dtype=np.float64),
                'written': local,
            })
            rest.append(local @ matrix[:3, :3].T + matrix[:3, 3])
            selected.extend(v.select for v in verts)
            edges.extend((order[e.verts[0].index], order[e.verts[1].index])
                         for e in bm.edges if not e.hide)
            total += len(verts)
        self.rest = np.concatenate(rest) if rest else np.zeros((0, 3))
        self.edges = np.array(edges, dtype=np.int64).reshape(-1, 2)
        self.selected = np.array(selected, dtype=bool)
        if not self.selected.any():
            self.selected[:] = True
        self._connected = None

    def mask(self, affect):
        """Which verts the falloff applies to, for an AFFECT_ITEMS choice."""
        if affect == 'SELECTED':
            return self.selected
        if self._connected is None:
            self._connected = self._find_connected()
        return self._connected

    def selection(self):
        """Identifies which verts are selected, to compare with another time."""
        return [(part['name'], part['count'],
                 np.array(part['indices'])[self.selected[part['slice']]].tobytes())
                for part in self.parts]

    def _find_connected(self):
        parent = list(range(len(self.rest)))

        def root(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for a, b in self.edges.tolist():
            a, b = root(a), root(b)
            if a != b:
                parent[a] = b
        islands = np.array([root(i) for i in range(len(parent))])
        return np.isin(islands, islands[self.selected])

    def _bmesh(self, part):
        """The part's mesh, or None if it's not the one that was captured."""
        ob = bpy.data.objects.get(part['name'])
        if ob is None or ob.mode != 'EDIT':
            return None, None
        bm = bmesh.from_edit_mesh(ob.data)
        if len(bm.verts) != part['count']:
            return None, None
        bm.verts.ensure_lookup_table()
        return ob, bm

    def sync(self):
        """Catch up with positions changed from outside, e.g. by undo. Returns
        False if a mesh is no longer the one that was captured."""
        for part in self.parts:
            _, bm = self._bmesh(part)
            if bm is None:
                return False
            part['written'] = np.array([bm.verts[i].co[:] for i in part['indices']],
                                       dtype=np.float64)
        return True

    def write(self, world):
        """Move the verts. Returns False if a mesh is no longer the one that
        was captured, without touching it."""
        intact = True
        for part in self.parts:
            ob, bm = self._bmesh(part)
            if bm is None:
                intact = False
                continue
            co, inverse = world[part['slice']], part['inverse']
            # Verts that didn't move get their exact original position back,
            # free of any rounding from the trip through world space
            moved = (co != self.rest[part['slice']]).any(axis=1)
            local = np.where(moved[:, None], co @ inverse[:3, :3].T + inverse[:3, 3],
                             part['local'])
            changed = np.nonzero((local != part['written']).any(axis=1))[0]
            if not len(changed):
                continue
            indices = part['indices']
            for i, position in zip(changed.tolist(), local[changed].tolist()):
                bm.verts[indices[i]].co = position
            part['written'] = local
            bmesh.update_edit_mesh(ob.data, destructive=False)
        return intact


# ---------------------------------------------------------------------------
# View helpers
# ---------------------------------------------------------------------------

def _orientation(context, rv3d):
    """(name, 3x3 matrix) of the scene's current transform orientation."""
    slot = context.scene.transform_orientation_slots[0]
    kind = slot.type
    if slot.custom_orientation is not None:
        kind, matrix = slot.custom_orientation.name, slot.custom_orientation.matrix
    elif kind == 'GLOBAL':
        kind, matrix = "Global", Matrix.Identity(3)
    elif kind == 'CURSOR':
        kind, matrix = "Cursor", context.scene.cursor.matrix.to_3x3()
    elif kind == 'VIEW':
        kind, matrix = "View", rv3d.view_rotation.to_matrix()
    else:
        kind, matrix = "Local", context.active_object.matrix_world.to_3x3()
    # Object matrices can carry scale or shear; the axes have to be clean
    return kind, matrix.to_quaternion().to_matrix()


def _over_other_region(area, event):
    """True over the sidebar, header or toolbar, which overlap the viewport."""
    return any(region.type != 'WINDOW' and region.width > 1 and region.height > 1
               and _event_in_region(region, event) for region in area.regions)


def _weight_colors(weights):
    """Blue at 0 through green to red at 1, like weight paint."""
    colors = np.ones((len(weights), 4), dtype=np.float32)
    stops = (0.0, 0.25, 0.5, 0.75, 1.0)
    for channel, values in enumerate(((0.1, 0.0, 0.1, 1.0, 1.0),
                                      (0.2, 0.9, 1.0, 0.9, 0.15),
                                      (1.0, 0.9, 0.1, 0.0, 0.05))):
        colors[:, channel] = np.interp(weights, stops, values)
    return colors


def _segment_distance(point, a, b):
    """2D distance from a point to a line segment."""
    along = b - a
    t = max(0.0, min(1.0, (point - a).dot(along) / max(along.length_squared, 1e-9)))
    return (point - a - along * t).length


def _is_placement_key(context, event):
    """True for a shortcut the user has bound to one of the placement tools."""
    for keymap in context.window_manager.keyconfigs.user.keymaps:
        item = keymap.keymap_items.match_event(event)
        if item is not None and item.active and item.idname in _PLACEMENT_IDNAMES:
            return True
    return False


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def _is_running(settings):
    return _session is not None and _session._settings == settings


def _setting_changed(self, context):
    if _is_running(self):
        _session.settings_changed(context)


def _gizmo_changed(self, context):
    if _is_running(self):
        _session.pick_handle(None)  # its gizmo would be in the way
        _session.settings_changed(context)


def _mirror_changed(self, context):
    self.inverted = False  # so the start of the line stays at full effect
    _setting_changed(self, context)


def _show_options_changed(self, context):
    if _is_running(self):
        _session.opened_options = False  # the user's choice from here on


# Kept on the window manager: unlike scene properties, changing those doesn't
# add undo steps in the middle of a running falloff
class MONDO_PG_falloff(bpy.types.PropertyGroup):
    """Options of a falloff tool, which also apply live while the tool runs"""

    affect: bpy.props.EnumProperty(
        name="Affect", description="Which geometry the falloff applies to",
        items=AFFECT_ITEMS, default='SELECTED', update=_setting_changed
    )
    shape: bpy.props.EnumProperty(
        name="Shape", description="How the effect fades",
        items=SHAPE_ITEMS, default='LINEAR', update=_setting_changed
    )
    mirror: bpy.props.BoolProperty(
        name="Mirror at Midpoint",
        description="Fade from both ends of the line to its middle. Reverse puts the full "
                    "effect in the middle instead",
        default=False, update=_mirror_changed
    )
    # Whether full and no effect trade places, where swapping the ends of the
    # field can't do that
    inverted: bpy.props.BoolProperty(default=False, options={'HIDDEN'})
    gizmo: bpy.props.EnumProperty(
        name="Gizmo", description="Which handles are shown at the pivot",
        items=GIZMO_ITEMS, default='MOVE', update=_gizmo_changed
    )
    set_points: bpy.props.BoolProperty(
        name="Set Points on Click",
        description="Click twice on the model to set where the effect starts, then where "
                    "it ends. Turns itself off once both points are set",
        default=False, update=_setting_changed
    )
    show_options: bpy.props.BoolProperty(
        name="Falloff Options", description="Show the options below the button",
        default=False, update=_show_options_changed
    )


# ---------------------------------------------------------------------------
# Operator
# ---------------------------------------------------------------------------

class FalloffTool:
    """Mix-in for the falloff operators.

    The field is a list of world-space vectors in _field. Subclasses define what
    they mean, through the methods under "Field" and these:
    """

    tool = ''                # name in tools
    settings_name = ''       # window manager property with its options
    _first = ''              # handle set by the first click when setting points
    _small = set()           # minor handles, hidden while setting points
    _pickable = set()        # handles that get the gizmo when clicked
    _behind_gizmo = set()    # handles the gizmo wins over
    _keys_hint = ""          # status bar text for its own keys
    _redo_props = ()         # its properties in the F9 panel

    affect: bpy.props.EnumProperty(
        name="Affect",
        description="Which geometry the falloff applies to",
        items=AFFECT_ITEMS,
        default='SELECTED'
    )
    shape: bpy.props.EnumProperty(
        name="Shape",
        description="How the effect fades",
        items=SHAPE_ITEMS,
        default='LINEAR'
    )
    reverse: bpy.props.BoolProperty(
        name="Reverse",
        description="Swap where the effect is full and where it's none",
        default=False,
        options={'SKIP_SAVE'}
    )
    # Hidden from the redo panel
    inverted: bpy.props.BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})
    transforms: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    token: bpy.props.IntProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return (context.mode == 'EDIT_MESH' and context.active_object is not None
                and context.active_object.type == 'MESH')

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        for name in ("affect", "shape", *self._redo_props, "reverse"):
            layout.prop(self, name)

    def execute(self, context):
        """Apply the stored transforms; re-run by the redo (F9) panel."""
        transforms = json.loads(self.transforms) if self.transforms else []
        if not transforms:
            self.report({'WARNING'}, f"Nothing to apply: run {self.bl_label} from the 3D Viewport")
            return {'CANCELLED'}
        field = self._stored_field()
        swaps = self._swaps(self)
        reverse = self.reverse if swaps else self.reverse != self.inverted
        geometry = None
        if self.options.is_repeat and _last is not None and _last[0] == self.token:
            # Adjusting in the F9 panel: start over from the original positions
            # rather than from whatever undo went back to, which can be partway
            # through if something else added an undo step meanwhile
            geometry = _last[1] if _last[1].sync() else None
            _kept[self.tool] = field[::-1] if swaps and self.reverse else field
            settings = getattr(context.window_manager, self.settings_name)
            if not swaps and not self._swaps(settings):
                settings.inverted = reverse
        if geometry is None:
            geometry = _Geometry(context)
        weights = self._weights_at(geometry.rest, field, self, reverse)
        weights = weights * geometry.mask(self.affect)
        geometry.write(apply_transforms(geometry.rest, weights, transforms))
        return {'FINISHED'}

    # -- Options ------------------------------------------------------------

    @staticmethod
    def span_description(axis):
        """Tooltip for the span buttons."""
        raise NotImplementedError

    @staticmethod
    def draw_field_options(layout, settings):
        """Draw the tool's own options."""

    @staticmethod
    def draw_fit_options(layout):
        """Draw buttons below the ones to span an axis."""

    # -- Session ------------------------------------------------------------

    def invoke(self, context, event):
        if context.area.type != 'VIEW_3D':
            self.report({'ERROR'}, "Must be run from a 3D Viewport")
            return {'CANCELLED'}

        # Pressing the button again applies, as does switching to the other tool
        if _session is not None:
            _session._apply_requested = True
            if not isinstance(_session, type(self)):
                _start_next(context, type(self))
            return {'CANCELLED'}

        self._settings = getattr(context.window_manager, self.settings_name)
        self._apply_requested = False
        self._geometry = _Geometry(context)
        if not len(self._geometry.rest):
            self.report({'WARNING'}, "No visible geometry to transform")
            return {'CANCELLED'}

        self._area = context.area
        self._region = context.region
        self._rv3d = context.space_data.region_3d
        self._done = []         # finished transforms, see apply_transforms()
        self._active = None     # transform in progress, see _begin_transform()
        self._drag = None       # handle being dragged, see _begin_drag()
        self._picked = None     # clicked handle, which has the gizmo for now
        self._placing = None    # setting points by click, see _begin_placing()
        self._snap_shape = None  # element being snapped to
        self._hover = None
        self._mouse = Vector((event.mouse_region_x, event.mouse_region_y))
        self._field = None
        self._batch = None

        # W and E switch the gizmo and R scales right away, like the add-on's
        # Modo-style hotkeys; without those R is Blender's rotate
        addon = context.preferences.addons.get(__package__)
        modo_keys = addon is not None and addon.preferences.enable_gizmo_hotkeys
        self._keys = {'G': 'MOVE', 'S': 'SCALE', 'R': 'SCALE' if modo_keys else 'ROTATE'}
        self._key_hint = ("W/E: Move/Rotate Gizmo  |  "
                          + ("G/R: Move/Scale" if modo_keys else "G/R/S: Move/Rotate/Scale"))

        # Back where it was left, unless something else is selected now
        self.fitted = True
        if self.tool in _kept and self.tool in _kept_for:
            selection, affect, automatic = _kept_for[self.tool]
            self.fitted = selection != self._geometry.selection()
        if self.fitted:
            self._fit_longest(context)
        else:
            self._field = [co.copy() for co in _kept[self.tool]]
            self._affect, self._automatic = affect, automatic
            self._follow_affect(context)

        # Open the options for as long as the tool runs
        self.opened_options = not self._settings.show_options
        self._settings.show_options = True
        self._area.tag_redraw()

        self._arm(context)
        context.window_manager.modal_handler_add(self)
        _set_session(self)
        PickPreview.background = (self._draw_3d, self._draw_2d)
        if self._settings.set_points:
            self._begin_placing()
        self._update(context)
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        """Called by Blender when it shuts the tool down, e.g. on closing the
        viewport."""
        self._keep_field()
        _set_session(None)
        self._close_options()
        PickPreview.stop()

    def _close_options(self):
        """Close the options again, unless they were open before or the user
        has toggled them since."""
        if self.opened_options:
            self._settings.show_options = False

    def _arm(self, context):
        _arm_tool(context, _TAG)
        PickPreview.start(self._region)

    def settings_changed(self, context):
        """An option was changed, in the panel or by a key."""
        self._area.tag_redraw()  # the panel shows them too
        if self._settings.set_points and self._placing is None:
            self._active = self._drag = self._picked = None
            self._begin_placing()
        elif not self._settings.set_points and self._placing is not None:
            self._field = self._placing['field']
            self._placing = self._snap_shape = None
        if self._placing is None:
            self._follow_affect(context)
        self._update(context)

    def _affected_rest(self):
        return self._geometry.rest[self._geometry.mask(self._settings.affect)]

    def _keep_field(self):
        """Remember the field, so the tool comes back where it was left."""
        if self._placing is not None:  # unfinished points don't count
            self._field = self._placing['field']
        _kept[self.tool] = [co.copy() for co in self._field]
        _kept_for[self.tool] = self._geometry.selection(), self._affect, self._automatic

    def _finish(self, context, restore=False):
        """End the session, keeping or undoing the result."""
        global _last
        self._keep_field()
        context.workspace.status_text_set(None)
        self._active = None
        if context.mode == 'EDIT_MESH':
            self._geometry.write(self._geometry.rest if restore else self._result())
        settings = self._settings
        self.affect, self.shape = settings.affect, settings.shape
        self.inverted = settings.inverted
        self.reverse = False  # the field itself is already the right way around
        _set_session(None)
        self._close_options()
        self._area.tag_redraw()
        settings.set_points = False
        # Another tool may have taken over, in which case the shared armed
        # state is no longer ours to reset
        if context.window_manager.mondo_interactive_running == _TAG:
            _disarm_tool(context)
        if restore or not self._done:
            return {'CANCELLED'}
        if not self._intact:
            self.report({'WARNING'}, "The mesh was changed by something else; "
                                     f"{self.bl_label} stopped")
        self._store_field()
        self.transforms = json.dumps(self._done)
        _last = ((_last[0] if _last is not None else 0) + 1, self._geometry)
        self.token = _last[0]
        return {'FINISHED'}

    def _result(self):
        transforms = list(self._done)
        if self._active is not None and self._active['transform'] is not None:
            transforms.append(self._active['transform'])
        self._weigh()
        return apply_transforms(self._geometry.rest, self._weights, transforms)

    def _weigh(self):
        settings = self._settings
        self._weights = self._weights_at(self._geometry.rest, self._field, settings,
                                         settings.inverted)
        self._weights *= self._geometry.mask(self._settings.affect)
        self._batch = None  # drawn in the weights' colors

    def _update(self, context):
        """Recalculate the mesh and redraw."""
        self._coords = self._result()
        self._intact = self._geometry.write(self._coords)
        self._show(context)

    def _show(self, context):
        self._xray = _is_xray(self._area.spaces.active)
        self._placement = self._gizmo_placement(context)
        if context.window_manager.mondo_interactive_running != _TAG:
            PickPreview._redraw()  # a placement tool has the label and status bar
            return
        PickPreview.show(mouse_co=self._mouse.copy(), mode=context.mode, label=self._label())
        if self._active is not None:
            line = "L: Falloff Line  |  " if len(self._active['axes']) > _LINE_AXIS else ""
            hint = (f"X/Y/Z: Axis  |  {line}Shift: Plane  |  0-9: Type Amount  |  "
                    "Ctrl: Snap  |  Click: Confirm  |  Right-click: Cancel")
        elif self._drag is not None:
            hint = "Ctrl: Snap to Vertex, Edge or Face" + self._drag_hint()
        elif self._placing is not None:
            hint = "Click: Set Point  |  Ctrl: Don't Snap  |  Right-click: Cancel"
        elif self._picked is not None:
            hint = ("Drag Arrow or Square: Move Point along Axis or Plane  |  "
                    "Click Point or Empty Space, Esc: Done")
        else:
            hint = (f"{self._key_hint}  |  {self._keys_hint}  |  P: Set Points  |  "
                    f"C: Affect ({_AFFECT_NAMES[self._settings.affect]})  |  "
                    f"F: Shape ({_SHAPE_NAMES[self._settings.shape]})  |  I: Reverse  |  "
                    "Ctrl+Z: Undo Last  |  Enter: Apply  |  Esc: Cancel")
        context.workspace.status_text_set(f"{self.bl_label}    {hint}")

    def _label(self):
        if self._active is not None:
            return self._active['label']
        if self._placing is not None:
            return self._placing_label(self._placing['start'] is not None)
        if self._drag is not None and self._drag['axis'] is not None:
            lock = "Perpendicular to " if self._drag['plane'] else ""
            return (f"{self._size_label()}  |  "
                    f"{lock}{self._drag['orientation']} {'XYZ'[self._drag['axis']]}")
        return (f"{_AFFECT_NAMES[self._settings.affect]}  |  "
                f"{_SHAPE_NAMES[self._settings.shape]}  |  {self._size_label()}")

    # -- Field ---------------------------------------------------------------

    def _fit(self, context, axis=None, affected=False):
        """Fit the field to the selection, or to everything affected, for an
        axis index or as a whole."""
        raise NotImplementedError

    def _fit_longest(self, context):
        """Span everything affected along its longest axis."""
        *_, lo, hi = self._bounds(context)
        self._field = None
        self._fit(context, int((hi - lo).argmax()), affected=True)
        self._affect = self._settings.affect
        self._automatic = [co.copy() for co in self._field]

    def _follow_affect(self, context):
        """Fit again if what's affected has changed, unless the user has
        adjusted the field. Reversing it doesn't count."""
        if self._affect == self._settings.affect:
            return
        self._affect = self._settings.affect
        swapped = self._swaps(self._settings) and self._field == self._automatic[::-1]
        if swapped or self._field == self._automatic:
            self._fit_longest(context)
            if swapped:
                self._field = self._field[::-1]

    def _store_field(self):
        """Copy the field to the operator's properties."""
        raise NotImplementedError

    def _stored_field(self):
        """The field in the operator's properties."""
        raise NotImplementedError

    def _weights_at(self, points, field, options, reverse):
        """Weight of each point. The options are the settings or, for F9, the
        operator itself."""
        raise NotImplementedError

    def _swaps(self, options):
        """True if reversing swaps the ends of the field. Otherwise it changes
        the inverted option."""
        return False

    def _set_points(self, context, start, end):
        """Define the field by two points."""
        raise NotImplementedError

    def _handles(self):
        """Handle name -> position in world space."""
        raise NotImplementedError

    def _handle_points(self, region, rv3d, scale):
        """Handle name -> position on screen, or None behind the viewer."""
        return {name: location_3d_to_region_2d(region, rv3d, co)
                for name, co in self._handles().items()}

    def _move_handle(self, context, drag, event, snap):
        """The field for the current mouse position, or None if unusable."""
        raise NotImplementedError

    def _full(self):
        """Handle name -> whether the effect is full there."""
        raise NotImplementedError

    def _labelled(self, points):
        """Names of the handles to show the percentage at."""
        return self._full()

    def _extra_axes(self):
        """Axes transforms can be locked to besides X, Y and Z."""
        return []

    def _key_event(self, context, event):
        """Handle the tool's own keys."""

    def _drag_hint(self):
        return ""

    def _size_label(self):
        raise NotImplementedError

    def _placing_label(self, has_start):
        raise NotImplementedError

    def _draw_field(self, region, rv3d, scale, points):
        """Draw the field below its handles, with points as in _handle_points()."""
        raise NotImplementedError

    def _bounds(self, context):
        """(axes as columns, low, high) of the selection in the current
        orientation, and low and high of everything affected."""
        _, axes = _orientation(context, self._rv3d)
        axes = np.array(axes)
        selected = self._geometry.rest[self._geometry.selected] @ axes
        affected = self._affected_rest() @ axes
        return (axes, selected.min(axis=0), selected.max(axis=0),
                affected.min(axis=0), affected.max(axis=0))

    # -- Handles ------------------------------------------------------------

    def _flip(self):
        if self._swaps(self._settings):
            self._field = self._field[::-1]
            # Keep the gizmo on the same spot
            self._picked = {'START': 'END', 'END': 'START'}.get(self._picked, self._picked)
        else:
            self._settings.inverted = not self._settings.inverted

    def _interrupt(self):
        """Drop whatever is in progress, for a button in the options."""
        self._active = self._drag = self._snap_shape = None
        if self._placing is not None:
            self._settings.set_points = False

    def reverse_field(self, context):
        """Swap where the effect is full and where it's none."""
        self._interrupt()
        self._flip()
        self._update(context)

    def span(self, context, axis=None, flip=True):
        """Fit to the selection from the options. Doing that again can flip the
        field."""
        self._interrupt()
        if not flip:
            self._field = None
        self._fit(context, axis)
        self._update(context)

    def _target_at(self, mouse, scale):
        """What's under the mouse: a handle name, a gizmo part's
        (kind, axis, plane), or None."""
        points = self._handle_points(self._region, self._rv3d, scale)

        def nearest(names):
            distances = [((points[name] - mouse).length, name) for name in names
                         if points[name] is not None]
            distance, name = min(distances, default=(float('inf'), None))
            return name if distance <= _HANDLE_PIXELS * scale else None

        return (nearest(points.keys() - self._behind_gizmo)
                or self._gizmo_part_at(mouse, scale)
                or nearest(points.keys() & self._behind_gizmo))

    def pick_handle(self, name):
        """Show the gizmo at a handle, or for None back at the pivot."""
        self._picked = name

    def _begin_drag(self, context, name, axis=None, plane=False):
        """Start dragging a handle, optionally along an axis or its plane."""
        orientation, _ = _orientation(context, self._rv3d)
        self._drag = {
            'handle': name, 'depth': self._handles()[name],
            'field': [co.copy() for co in self._field],
            'axis': axis, 'plane': plane, 'orientation': orientation,
            'axes': self._placement[1], 'mouse': self._mouse.copy(), 'moved': False,
        }

    def _point_at_mouse(self, context, depth, snap):
        """World position under the mouse: the nearest visible element, or
        failing that a point facing the view at the given depth."""
        self._snap_shape = None
        if snap:
            picked = _pick_at(context, self._region, self._rv3d, self._mouse, True)
            if picked is not None:
                data = picked[0]
                self._snap_shape = (data['auto_kind'], data['shapes'][data['auto_kind']])
                return Vector(data['pos_auto'])
        return region_2d_to_location_3d(self._region, self._rv3d, self._mouse, depth)

    def _begin_placing(self):
        """Start setting the field by clicking twice."""
        self._placing = {
            'field': [co.copy() for co in self._field],
            'start': None, 'point': None, 'pressed': None,
        }

    def _placing_event(self, context, event):
        """Events while setting points. The mesh is left alone until both are
        set, so it doesn't move away from under the mouse."""
        placing = self._placing
        if event.type in {'MOUSEMOVE', 'LEFT_CTRL', 'RIGHT_CTRL'}:
            depth = placing['start'] or Vector(self._affected_rest().mean(axis=0))
            snap = not event.ctrl
            if event.type != 'MOUSEMOVE':
                snap = event.value != 'PRESS'
            placing['point'] = self._point_at_mouse(context, depth, snap)
            if (placing['start'] is not None
                    and (placing['point'] - placing['start']).length > 1e-5):
                self._set_points(context, placing['start'], placing['point'])
                self._weigh()
            self._show(context)
            return
        if event.type != 'LEFTMOUSE':
            return

        if event.value == 'PRESS':
            depth = placing['start'] or Vector(self._affected_rest().mean(axis=0))
            point = self._point_at_mouse(context, depth, not event.ctrl)
            if placing['start'] is None:
                placing['start'], placing['pressed'] = point, self._mouse.copy()
                self._show(context)
                return
        elif (event.value == 'RELEASE' and placing['pressed'] is not None
              and (self._mouse - placing['pressed']).length >= _DRAG_PIXELS):
            # Dragging from one point to the other works too
            point = self._point_at_mouse(context, placing['start'], not event.ctrl)
        else:
            placing['pressed'] = None
            return
        if (point - placing['start']).length > 1e-5:
            self._set_points(context, placing['start'], point)
            self._placing = self._snap_shape = None
            self._settings.set_points = False  # also updates the result

    def _update_drag(self, context, event):
        drag = self._drag
        if not drag['moved']:
            if (self._mouse - drag['mouse']).length < _DRAG_PIXELS:
                return  # could still be a click
            drag['moved'] = True
        snap = event.ctrl
        if event.type in {'LEFT_CTRL', 'RIGHT_CTRL'}:
            snap = event.value == 'PRESS'
        field = self._move_handle(context, drag, event, snap)
        if field is not None:
            self._field = field
            self._update(context)

    def _dragged_point(self, context, drag, snap):
        """Where the handle being dragged goes, following its axis lock."""
        point = self._point_at_mouse(context, drag['depth'], snap)
        if drag['axis'] is None:
            return point
        axis = drag['axes'][drag['axis']]
        if self._snap_shape is not None:  # line up with the element
            offset = point - drag['depth']
            along = axis * offset.dot(axis)
            offset = offset - along if drag['plane'] else along
        else:
            offset = self._mouse_offset(drag['depth'], axis, drag['plane'], drag['mouse'])
        return drag['depth'] + offset

    # -- Gizmo --------------------------------------------------------------

    def _pivot(self, context, coords):
        """Pivot for the scene's setting; Set Transform makes it the cursor."""
        mode = context.scene.tool_settings.transform_pivot_point
        if mode == 'CURSOR':
            return context.scene.cursor.location.copy()
        coords = coords[self._geometry.selected]
        if mode == 'BOUNDING_BOX_CENTER':
            return Vector((coords.min(axis=0) + coords.max(axis=0)) / 2)
        return Vector(coords.mean(axis=0))

    def _gizmo_placement(self, context):
        """(pivot, axes) to draw the gizmo at."""
        _, matrix = _orientation(context, self._rv3d)
        return self._pivot(context, self._coords), [matrix.col[i].copy() for i in range(3)]

    def _gizmo_parts(self, region, rv3d, scale):
        """The gizmo in screen space: (id, style, points) tuples, where the id
        is the (kind, axis, plane) of the transform the part starts. A picked
        handle has just the parts to move it."""
        pivot, axes = self._placement
        if self._picked is not None:
            pivot = self._handles()[self._picked]
        center = location_3d_to_region_2d(region, rv3d, pivot)
        if center is None:
            return []
        size = _GIZMO_PIXELS * scale * PickPreview._world_per_pixel(region, rv3d, pivot)
        if rv3d.is_perspective:
            view = (rv3d.view_matrix.inverted().translation - pivot).normalized()
        else:
            view = rv3d.view_rotation @ Vector((0.0, 0.0, 1.0))

        def project(co):
            return location_3d_to_region_2d(region, rv3d, co) or center

        parts = []
        if self._settings.gizmo == 'ROTATE' and self._picked is None:
            def ring(normal, radius, front_only):
                u = normal.orthogonal().normalized()
                v = normal.cross(u)
                points = []
                for i in range(65):
                    angle = 2 * pi * i / 64
                    offset = u * cos(angle) + v * sin(angle)
                    hidden = front_only and offset.dot(view) < -0.02
                    points.append(None if hidden else project(pivot + offset * size * radius))
                return points

            for i, axis in enumerate(axes):
                parts.append((('ROTATE', i, False), 'RING', ring(axis, 0.85, True)))
            parts.append((('ROTATE', None, False), 'RING', ring(view, 1.05, False)))
            return parts

        for i, axis in enumerate(axes):
            tip = project(pivot + axis * size)
            if (tip - center).length > 0.2 * _GIZMO_PIXELS * scale:  # not end-on
                if self._picked is None:
                    parts.append((('SCALE', i, False), 'BOX',
                                  [project(pivot + axis * size * 0.62)]))
                parts.append((('MOVE', i, False), 'ARROW',
                              [project(pivot + axis * size * 0.2), tip]))
            if abs(axis.dot(view)) > 0.2:  # not edge-on
                a, b = axes[(i + 1) % 3] * size, axes[(i + 2) % 3] * size
                parts.append((('MOVE', i, True), 'PLANE', [
                    project(pivot + a * s + b * t)
                    for s, t in ((0.3, 0.3), (0.45, 0.3), (0.45, 0.45), (0.3, 0.45))]))
        if self._picked is None:
            parts.append((('MOVE', None, False), 'CENTER', [center]))
        return parts

    def _gizmo_part_at(self, mouse, scale):
        """Id of the gizmo part under the mouse."""
        reach = {'BOX': 9.0, 'PLANE': 9.0, 'CENTER': 11.0, 'ARROW': 8.0, 'RING': 8.0}
        best = {}
        for part, style, points in self._gizmo_parts(self._region, self._rv3d, scale):
            if style == 'PLANE':
                distance = (sum(points, Vector((0.0, 0.0))) / 4 - mouse).length
            elif len(points) == 1:
                distance = (points[0] - mouse).length
            else:
                distance = min((_segment_distance(mouse, a, b)
                                for a, b in zip(points, points[1:])
                                if a is not None and b is not None), default=float('inf'))
            if distance <= reach[style] * scale:
                best[style] = min(best.get(style, (float('inf'), None)), (distance, part),
                                  key=lambda entry: entry[0])
        # Small parts win over the long ones they sit on
        for style in reach:
            if style in best:
                return best[style][1]
        return None

    def _draw_gizmo(self, region, rv3d, scale):
        theme = bpy.context.preferences.themes[0].user_interface
        colors = [color[:3] for color in (theme.axis_x, theme.axis_y, theme.axis_z)]
        for part, style, points in self._gizmo_parts(region, rv3d, scale):
            axis = part[1]
            color = (1.0, 1.0, 1.0) if axis is None else colors[axis]
            hovered = part == self._hover
            if hovered:
                color = (1.0, 0.9, 0.3)
            width = (4.0 if hovered else 2.5) * scale

            if style == 'RING':
                segments = [(*co, 0.0) for a, b in zip(points, points[1:])
                            if a is not None and b is not None for co in (a, b)]
                if segments:
                    PickPreview._draw_lines(region, segments, (*color, 0.9), width)
            elif style == 'ARROW':
                base, tip = points
                along = (tip - base).normalized()
                side = Vector((-along.y, along.x)) * 6.0 * scale
                neck = tip - along * 15.0 * scale
                PickPreview._draw_lines(region, [(*base, 0.0), (*neck, 0.0)], (*color, 0.9), width)
                PickPreview._draw_tris([(*tip, 0.0), (*(neck + side), 0.0), (*(neck - side), 0.0)],
                                       (*color, 1.0))
            elif style == 'PLANE':
                a, b, c, d = [(*co, 0.0) for co in points]
                PickPreview._draw_tris([a, b, c, a, c, d], (*color, 0.8 if hovered else 0.45))
            elif style == 'BOX':
                x, y = points[0]
                half = (7.0 if hovered else 5.0) * scale
                a, b, c, d = [(x + half * i, y + half * j, 0.0)
                              for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
                PickPreview._draw_tris([a, b, c, a, c, d], (*color, 1.0))
            else:
                ring = [points[0] + Vector((cos(pi * i / 12), sin(pi * i / 12))) * 9.0 * scale
                        for i in range(25)]
                PickPreview._draw_lines(region, [(*co, 0.0) for pair in zip(ring, ring[1:])
                                                 for co in pair], (*color, 0.9), width)

    # -- Transforms ---------------------------------------------------------

    def _begin_transform(self, context, kind, axis=None, plane=False, dragging=False):
        """Start following the mouse; dragging ends on button release."""
        self._active = self._picked = None
        coords = self._result()
        pivot = self._pivot(context, coords)
        name, matrix = _orientation(context, self._rv3d)
        self._active = {
            'kind': kind, 'pivot': pivot, 'orientation': name,
            'axes': [matrix.col[i].copy() for i in range(3)]
            + self._extra_axes(),
            'axis': axis, 'plane': plane, 'typed': "", 'dragging': dragging,
            'mouse': self._mouse.copy(), 'last': self._mouse.copy(), 'angle': 0.0,
            'transform': None, 'label': _KIND_NAMES[kind],
        }

    def _screen_point(self, co):
        center = location_3d_to_region_2d(self._region, self._rv3d, co)
        return center or Vector((self._region.width / 2, self._region.height / 2))

    def _mouse_offset(self, pivot, axis, plane, start):
        """World-space offset for dragging the pivot from the start position of
        the mouse, along an axis or perpendicular to it if there is one."""
        region, rv3d = self._region, self._rv3d
        view = rv3d.view_rotation @ Vector((0.0, 0.0, 1.0))

        def project(mouse):
            if axis is None:
                return region_2d_to_location_3d(region, rv3d, mouse, pivot)
            origin = region_2d_to_origin_3d(region, rv3d, mouse)
            ray = region_2d_to_vector_3d(region, rv3d, mouse)
            if plane:
                return intersect_line_plane(origin, origin + ray, pivot, axis)
            hit = intersect_line_line(pivot, pivot + axis, origin, origin + ray)
            return hit[0] if hit else None

        # Dragging along an axis that points at the viewer, or over a plane
        # seen edge-on, would send things off to infinity
        facing = abs(view.dot(axis)) if axis is not None else 0.0
        if axis is not None and (facing < 0.05 if plane else facing > 0.995):
            return Vector()
        # Measured from where the pivot is on screen, so perspective doesn't
        # make the geometry run ahead of the mouse
        center = self._screen_point(pivot)
        a, b = project(center), project(center + self._mouse - start)
        return b - a if a is not None and b is not None else Vector()

    def _update_transform(self, context, event):
        active = self._active
        kind, axis, plane = active['kind'], active['axis'], active['plane']
        try:
            typed = float(active['typed'])
        except ValueError:
            typed = None
        lock = ""
        if axis is not None:
            name = ("Falloff Line" if axis == _LINE_AXIS
                    else f"{active['orientation']} {'XYZ'[axis]}")
            lock = f"  |  {'Perpendicular to ' if plane and kind != 'ROTATE' else ''}{name}"
        entry = f"  [{active['typed']}]" if active['typed'] else ""
        pivot = list(active['pivot'])

        if kind == 'MOVE':
            if typed is not None:
                offset = active['axes'][axis] * typed
            else:
                offset = self._mouse_offset(
                    active['pivot'], active['axes'][axis] if axis is not None else None,
                    plane, active['mouse'])
            transform = ['MOVE', list(offset)]
            amount = f"{typed if typed is not None else offset.length:.4g}"

        elif kind == 'ROTATE':
            center = self._screen_point(active['pivot'])
            old, new = active['last'] - center, self._mouse - center
            if old.length > 1e-3 and new.length > 1e-3:
                turn = atan2(old.x * new.y - old.y * new.x, old.dot(new))
                active['angle'] += (turn + pi) % (2 * pi) - pi
            active['last'] = self._mouse.copy()
            view = self._rv3d.view_rotation @ Vector((0.0, 0.0, 1.0))
            around = active['axes'][axis] if axis is not None else view
            if typed is not None:
                angle = radians(typed)
            else:
                # Counter-clockwise on screen, whichever way the axis points
                angle = active['angle'] * (1.0 if around.dot(view) >= 0.0 else -1.0)
                if event.ctrl:
                    angle = round(angle / radians(5.0)) * radians(5.0)
            transform = ['ROTATE', list(around), angle, pivot]
            amount = f"{degrees(angle):.2f}°"

        else:
            if typed is not None:
                factor = typed
            else:
                center = self._screen_point(active['pivot'])
                factor = ((self._mouse - center).length
                          / max((active['mouse'] - center).length, 1.0))
                if event.ctrl:
                    factor = round(factor, 1)
            if axis == _LINE_AXIS:
                # Any frame with the line as its third axis will do
                basis = active['axes'][axis].to_track_quat('Z', 'Y').to_matrix().transposed()
                index = 2
            else:
                basis, index = Matrix(active['axes'][:3]), axis
            factors = [factor] * 3
            if axis is not None:
                factors = [factor if (i == index) != plane else 1.0 for i in range(3)]
            transform = ['SCALE', factors, [list(row) for row in basis], pivot]
            amount = f"{factor:.4g}"

        active['transform'] = transform
        active['label'] = f"{_KIND_NAMES[kind]} {amount}{entry}{lock}"
        self._update(context)

    def _transform_event(self, context, event):
        """Events while a transform follows the mouse."""
        active = self._active
        if event.type == 'MOUSEMOVE' or event.type in {'LEFT_CTRL', 'RIGHT_CTRL'}:
            self._update_transform(context, event)
            return
        if active['dragging'] and event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            pass  # let go of the gizmo: same as confirming
        elif event.value != 'PRESS':
            return

        if event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER', 'SPACE'}:
            if active['transform'] is not None:
                self._done.append(active['transform'])
            self._active = None
            self._update(context)
        elif event.type in {'RIGHTMOUSE', 'ESC'}:
            self._active = None
            self._update(context)
        elif event.type in {'X', 'Y', 'Z', 'L'}:
            axis = 'XYZL'.index(event.type)
            if axis >= len(active['axes']):
                return
            plane = event.shift and active['kind'] != 'ROTATE'
            if (active['axis'], active['plane']) == (axis, plane):
                axis, plane = None, False  # again releases the lock
                if active['kind'] == 'MOVE':
                    active['typed'] = ""  # an amount needs a direction
            active['axis'], active['plane'] = axis, plane
            self._update_transform(context, event)
        elif event.type in _DIGITS or event.type == 'BACK_SPACE':
            typed = active['typed']
            char = _DIGITS.get(event.type)
            if char is None:
                typed = typed[:-1]
            elif char == '-':
                typed = typed[1:] if typed.startswith('-') else '-' + typed
            elif char != '.' or '.' not in typed:
                typed += char
            active['typed'] = typed
            if active['kind'] == 'MOVE' and (active['axis'] is None or active['plane']):
                active['axis'], active['plane'] = active['axis'] or 0, False
            self._update_transform(context, event)
        elif event.type in self._keys:
            self._begin_transform(context, self._keys[event.type])
            self._update_transform(context, event)

    # -- Events -------------------------------------------------------------

    def modal(self, context, event):
        running = context.window_manager.mondo_interactive_running
        if (self._apply_requested or context.mode != 'EDIT_MESH' or not self._intact
                or running not in {_TAG, ''} | _PLACEMENT_TAGS):
            return self._finish(context)
        if running in _PLACEMENT_TAGS:
            return {'PASS_THROUGH'}  # wait for it to be done
        if running == '':
            # A placement tool just finished; pick up its pivot and axes
            self._arm(context)
            self.pick_handle(None)
            self._show(context)

        self._mouse = Vector((event.mouse_region_x, event.mouse_region_y))

        if self._active is not None:
            self._transform_event(context, event)
            return {'RUNNING_MODAL'}

        if self._drag is not None:
            if event.type in {'MOUSEMOVE', 'LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_SHIFT', 'RIGHT_SHIFT'}:
                self._update_drag(context, event)
            elif event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                name = self._drag['handle']
                if not self._drag['moved'] and self._drag['axis'] is None:  # just a click
                    if name in self._pickable:
                        self.pick_handle(name if name != self._picked else None)
                self._drag = self._snap_shape = None
                self._show(context)
            elif event.type in {'RIGHTMOUSE', 'ESC'} and event.value == 'PRESS':
                self._field = self._drag['field']
                self._drag = self._snap_shape = None
                self._update(context)
            return {'RUNNING_MODAL'}

        if event.type == 'MOUSEMOVE':
            if self._placing is not None:
                self._placing_event(context, event)
                return {'PASS_THROUGH'}
            self._hover = self._target_at(self._mouse, context.preferences.system.ui_scale)
            self._show(context)
            return {'PASS_THROUGH'}

        # The rest of the interface stays usable
        if (not _event_in_region(self._region, event)
                or _over_other_region(self._area, event)):
            return {'PASS_THROUGH'}
        # So does navigation, including the Alt + mouse button kind
        if (event.type in _NAVIGATION or event.alt and event.type in _MOUSE_BUTTONS
                or event.type.startswith(('TIMER', 'NDOF', 'WINDOW'))):
            return {'PASS_THROUGH'}
        if event.value == 'PRESS' and _is_placement_key(context, event):
            return {'PASS_THROUGH'}

        if self._placing is not None:
            if event.type in {'RIGHTMOUSE', 'ESC'} and event.value == 'PRESS':
                self._settings.set_points = False  # also puts the line back
                return {'RUNNING_MODAL'}
            if event.type in {'LEFTMOUSE', 'LEFT_CTRL', 'RIGHT_CTRL'}:
                self._placing_event(context, event)
                return {'RUNNING_MODAL'}
        if event.value != 'PRESS':
            return {'RUNNING_MODAL'}

        settings = self._settings
        if event.type == 'LEFTMOUSE':
            target = self._target_at(self._mouse, context.preferences.system.ui_scale)
            if isinstance(target, str):
                self._begin_drag(context, target)
            elif target is None:
                self.pick_handle(None)
                self._show(context)
            elif self._picked is not None:
                self._begin_drag(context, self._picked, *target[1:])
            else:
                self._begin_transform(context, *target, dragging=True)
                self._show(context)
        elif event.type in {'RET', 'NUMPAD_ENTER'}:
            return self._finish(context)
        elif event.type == 'TAB':
            return self._finish(context) | {'PASS_THROUGH'}
        elif self._picked is not None and event.type in {'ESC', 'RIGHTMOUSE'}:
            self.pick_handle(None)
            self._show(context)
        elif event.type == 'ESC':
            return self._finish(context, restore=True)
        elif event.type == 'Z' and (event.ctrl or event.oskey):
            if self._done:
                self._done.pop()
                self._update(context)
        elif event.ctrl or event.oskey:
            pass
        elif self._placing is None and event.type in {'X', 'Y', 'Z'}:
            self._fit(context, 'XYZ'.index(event.type))
            self._update(context)
        elif event.type == 'F':
            # Changing a setting updates the result, see settings_changed()
            names = list(_SHAPE_NAMES)
            step = -1 if event.shift else 1
            settings.shape = names[(names.index(settings.shape) + step) % len(names)]
        elif self._placing is None and event.type == 'I':
            self.reverse_field(context)
        elif event.type == 'C':
            settings.affect = 'CONNECTED' if settings.affect == 'SELECTED' else 'SELECTED'
        elif event.type == 'P':
            settings.set_points = not settings.set_points
        elif event.type in {'W', 'E'}:
            settings.gizmo = 'MOVE' if event.type == 'W' else 'ROTATE'
        elif self._placing is None and event.type in self._keys:
            self._begin_transform(context, self._keys[event.type])
            self._update_transform(context, event)
        else:
            self._key_event(context, event)
        return {'RUNNING_MODAL'}

    # -- Drawing ------------------------------------------------------------

    def _draw_3d(self, region, rv3d, scale):
        """The affected edges, colored by weight."""
        if self._snap_shape is not None:
            PickPreview._draw_shape(region, self._snap_shape, PickPreview.SNAP_COLOR, scale, 1.0)
        mask = self._geometry.mask(self._settings.affect)
        edges = self._geometry.edges
        edges = edges[mask[edges].all(axis=1)] if self._batch is None else edges
        if not len(edges):
            return
        shader = gpu.shader.from_builtin('POLYLINE_SMOOTH_COLOR')
        if self._batch is None:
            order = edges.ravel()
            self._batch = batch_for_shader(shader, 'LINES', {
                "pos": self._coords[order].astype(np.float32),
                "color": _weight_colors(self._weights)[order],
            })
        if not self._xray:
            gpu.state.depth_test_set('LESS_EQUAL')
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(PickPreview._toward_viewer(rv3d))
            shader.bind()
            shader.uniform_float("viewportSize", (region.width, region.height))
            shader.uniform_float("lineWidth", 1.5 * scale)
            self._batch.draw(shader)
        gpu.state.depth_test_set('NONE')

    def _draw_axis(self, region, rv3d, scale, drag, origin):
        """A line through the origin along the axis a drag is locked to."""
        if drag['axis'] is None:
            return

        def end(direction):
            # Shorter if that would end up behind the viewer
            reach = rv3d.view_distance * 2.0
            for _ in range(8):
                co = location_3d_to_region_2d(region, rv3d, origin + direction * reach)
                if co is not None:
                    return co
                reach /= 2
            return None

        axis = drag['axes'][drag['axis']]
        a, b = end(-axis), end(axis)
        if a is None or b is None:
            return
        color = (1.0, 1.0, 1.0)
        if drag['axis'] != _LINE_AXIS:
            theme = bpy.context.preferences.themes[0].user_interface
            color = (theme.axis_x, theme.axis_y, theme.axis_z)[drag['axis']][:3]
        PickPreview._draw_lines(region, [(*a, 0.0), (*b, 0.0)], (*color, 0.8), 1.5 * scale)

    def _draw_2d(self, region, rv3d, scale):
        """The gizmo, the field and its handles."""
        red, blue = (1.0, 0.25, 0.1, 1.0), (0.15, 0.35, 1.0, 1.0)
        full = self._full()
        # Out of the way while something else is being placed or dragged
        if (self._active is None and self._drag is None and self._placing is None
                and bpy.context.window_manager.mondo_interactive_running not in _PLACEMENT_TAGS):
            self._draw_gizmo(region, rv3d, scale)
        placing = self._placing
        if placing is not None and placing['start'] is None:
            # No field yet, just where the first point would go
            co = placing['point'] and location_3d_to_region_2d(region, rv3d, placing['point'])
            if co:
                PickPreview._draw_dot(co, 8.5 * scale, (0.0, 0.0, 0.0, 0.8))
                PickPreview._draw_dot(co, 7.0 * scale, red if full[self._first] else blue)
            return
        points = self._handle_points(region, rv3d, scale)

        # Locked axis of the drag or transform in progress
        active = self._active
        if self._drag is not None:
            self._draw_axis(region, rv3d, scale, self._drag, self._drag['depth'])
        if active is not None:
            pivot = active['pivot']
            self._draw_axis(region, rv3d, scale, active, pivot)
            center = location_3d_to_region_2d(region, rv3d, pivot)
            if center is not None:
                PickPreview._draw_dot(center, 3.0 * scale, (1.0, 1.0, 1.0, 0.9))

        self._draw_field(region, rv3d, scale, points)

        grabbed = {self._drag['handle'] if self._drag is not None else self._hover, self._picked}
        for name, co in points.items():
            if co is None or placing is not None and name in self._small:
                continue
            radius = (5.0 if name in self._small else 7.0) * scale
            if name in grabbed:
                radius *= 1.4
            PickPreview._draw_dot(co, radius + 1.5 * scale, (0.0, 0.0, 0.0, 0.8))
            fill = (*PickPreview.SNAP_COLOR, 1.0)
            if name in full:
                fill = red if full[name] else blue
            PickPreview._draw_dot(co, radius, fill)
        for name in self._labelled(points):
            co = points.get(name)
            if co is not None and (placing is None or name not in self._small):
                PickPreview._draw_text(region, "100%" if full[name] else "0%",
                                       co + Vector((14.0, 8.0)) * scale, scale)


def _run(cls, how):
    getattr(bpy.ops.mesh, cls.bl_idname.partition('.')[2])(how)


def _start_next(context, cls):
    """Start a tool once the running one, asked to apply, is gone."""
    global _next_timer
    _cancel_next()
    window, area, region = context.window, context.area, context.region

    def start():
        global _next_timer
        if _session is not None:
            return 0.02
        _next_timer = None
        if (window in bpy.context.window_manager.windows[:]
                and area in window.screen.areas[:] and region in area.regions[:]):
            with bpy.context.temp_override(window=window, area=area, region=region):
                if cls.poll(bpy.context):
                    _run(cls, 'INVOKE_DEFAULT')
        return None

    _next_timer = start
    bpy.app.timers.register(start, first_interval=0.02)


def _cancel_next():
    global _next_timer
    if _next_timer is not None and bpy.app.timers.is_registered(_next_timer):
        bpy.app.timers.unregister(_next_timer)
    _next_timer = None


def _ensure_session(tool):
    """Start the tool if it isn't running, so an option that moves the field has
    something to show. Returns False if it can't start."""
    if _session is None:
        _run(tools[tool], 'INVOKE_REGION_WIN')
    return _session is not None and _session.tool == tool


class _FieldButton:
    """Mix-in for the buttons in the options that change the field."""
    bl_options = {'INTERNAL'}

    tool: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return _session is not None or FalloffTool.poll.__func__(cls, context)


class MONDO_OT_falloff_span(_FieldButton, bpy.types.Operator):
    """Fit the falloff to the selection"""
    bl_idname = "mesh.mondo_falloff_span"
    bl_label = "Span Selection"

    axis: bpy.props.EnumProperty(
        name="Axis",
        items=[('X', "X", ""), ('Y', "Y", ""), ('Z', "Z", ""), ('ALL', "All", "")],
        default='X'
    )

    @classmethod
    def description(cls, context, properties):
        return tools[properties.tool].span_description(properties.axis)

    def execute(self, context):
        starting = _session is None
        if _ensure_session(self.tool):
            # The tool may have just fitted itself to the same axis
            _session.span(context, None if self.axis == 'ALL' else 'XYZ'.index(self.axis),
                          flip=not (starting and _session.fitted))
        # No undo step: the falloff adds its own once it's applied
        return {'CANCELLED'}


class MONDO_OT_falloff_reverse(_FieldButton, bpy.types.Operator):
    """Swap where the effect is full and where it's none"""
    bl_idname = "mesh.mondo_falloff_reverse"
    bl_label = "Reverse"

    def execute(self, context):
        if _ensure_session(self.tool):
            _session.reverse_field(context)
        return {'CANCELLED'}


def draw_tool(layout, context, cls, icon):
    """A tool's button, with a toggle beside it for the options below."""
    settings = getattr(context.window_manager, cls.settings_name)
    running = _is_running(settings)
    row = layout.row(align=True)
    row.operator(cls.bl_idname, icon=icon, depress=running)
    # In the panel rather than a popup, which would close on the first click
    # in the viewport
    row.prop(settings, "show_options", text="", icon='PREFERENCES', toggle=True)
    if not settings.show_options:
        return

    layout = layout.box().column()
    layout.row(align=True).prop(settings, "affect", expand=True)
    layout.row(align=True).prop(settings, "gizmo", expand=True)
    layout.prop(settings, "shape")
    cls.draw_field_options(layout, settings)
    # These act on the running tool, so not while that's the other one
    layout = layout.column()
    layout.enabled = running or _session is None
    row = layout.row(align=True)
    for axis in 'XYZ':
        span = row.operator(MONDO_OT_falloff_span.bl_idname, text=f"Span {axis}")
        span.tool, span.axis = cls.tool, axis
    cls.draw_fit_options(layout)
    layout.operator(MONDO_OT_falloff_reverse.bl_idname, icon='ARROW_LEFTRIGHT').tool = cls.tool
    layout.prop(settings, "set_points", toggle=True, icon='RESTRICT_SELECT_OFF')


def _set_session(session):
    global _session
    _session = session
    TransformTools.falloff_running = session is not None
    if session is None:
        PickPreview.background = None


@bpy.app.handlers.persistent
def _on_load_pre(*_args):
    # The running operator dies with the old file without being told
    global _last
    _last = None
    _kept.clear()
    _kept_for.clear()
    _cancel_next()
    if _session is not None:
        _set_session(None)
        bpy.context.window_manager.mondo_interactive_running = ''


def register_tool(cls):
    """Register a tool's operator and its options."""
    bpy.utils.register_class(cls)
    setattr(bpy.types.WindowManager, cls.settings_name,
            bpy.props.PointerProperty(type=MONDO_PG_falloff))
    tools[cls.tool] = cls


def unregister_tool(cls):
    _cancel_next()
    if isinstance(_session, cls):
        _set_session(None)
    _kept.pop(cls.tool, None)
    _kept_for.pop(cls.tool, None)
    del tools[cls.tool]
    delattr(bpy.types.WindowManager, cls.settings_name)
    bpy.utils.unregister_class(cls)


_classes = (MONDO_PG_falloff, MONDO_OT_falloff_span, MONDO_OT_falloff_reverse)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    global _last
    _last = None
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
