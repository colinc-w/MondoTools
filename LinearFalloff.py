"""Modo-style linear falloff: the effect fades along an adjustable line, from
full at its start to none at its end. The tool itself is in Falloff.py."""

from math import atan2, degrees

import bpy
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

from . import Falloff
from . import PickPreview

_ALIGN_DEGREES = 5.0  # how close to an axis a dragged line has to be to follow it


def falloff_weights(points, start, end, shape='LINEAR', reverse=False, mirror=False):
    """Weight of each point: 1 at (and beyond) start, 0 at (and beyond) end.
    Mirrored it's 1 at both ends and 0 halfway. Reverse swaps the 1s and 0s."""
    start = np.array(start, dtype=np.float64)
    line = np.array(end, dtype=np.float64) - start
    length_sq = max(float(line @ line), 1e-18)
    x = 1.0 - np.clip((points - start) @ line / length_sq, 0.0, 1.0)
    if mirror:
        x = np.abs(2.0 * x - 1.0)
    return Falloff.shape_weights(1.0 - x if reverse else x, shape)


class MONDO_OT_linear_falloff(Falloff.FalloffTool, bpy.types.Operator):
    """Move, rotate and scale the selection with an effect that fades along an adjustable line"""
    bl_idname = "mesh.mondo_linear_falloff"
    bl_label = "Linear Falloff"
    bl_options = {'REGISTER', 'UNDO'}

    # The field is [start, end]
    tool = 'LINEAR'
    settings_name = 'mondo_falloff'
    _first = 'START'
    _small = {'MIDDLE'}
    _pickable = {'START', 'END', 'MIDDLE'}
    _behind_gizmo = {'MIDDLE'}
    _keys_hint = "Click Point: Point Gizmo  |  X/Y/Z: Auto Size  |  M: Mirror"
    _redo_props = ("mirror", "length", "start")

    mirror: bpy.props.BoolProperty(
        name="Mirror at Midpoint",
        description="Fade between the ends of the line and its middle",
        default=False,
        options={'SKIP_SAVE'}
    )
    length: bpy.props.FloatProperty(
        name="Length",
        description="Distance over which the effect fades, measured from the start of the line",
        subtype='DISTANCE',
        default=1.0,
        min=1e-5,
        options={'SKIP_SAVE'}
    )
    start: bpy.props.FloatVectorProperty(
        name="Start",
        description="Where the falloff line begins",
        subtype='TRANSLATION',
        size=3,
        options={'SKIP_SAVE'}
    )
    # Hidden from the redo panel
    direction: bpy.props.FloatVectorProperty(
        size=3, default=(0.0, 0.0, -1.0), options={'HIDDEN', 'SKIP_SAVE'})

    @staticmethod
    def span_description(axis):
        return ("Span the falloff line over the selection along this axis of the current "
                "orientation, centered on the other two. Click again to flip it")

    @staticmethod
    def draw_field_options(layout, settings):
        layout.prop(settings, "mirror")

    def _fit(self, context, axis=None, affected=False):
        """Span the selection along an axis, by default the longest, centered on
        the other two. If the line is already there, flip it."""
        axes, lo, hi, all_lo, all_hi = self._bounds(context)
        if affected:
            lo, hi = all_lo, all_hi
        if axis is None:
            axis = int((all_hi - all_lo).argmax())
        start, end = (lo + hi) / 2, (lo + hi) / 2
        start[axis], end[axis] = hi[axis], lo[axis]
        if hi[axis] - lo[axis] < 1e-6:
            # Flat along this axis, e.g. a single ring: span what's affected
            start[axis], end[axis] = all_hi[axis], all_lo[axis]
            if start[axis] - end[axis] < 1e-6:  # still give a usable line
                start[axis] += 0.5
                end[axis] -= 0.5
        line = [Vector(axes @ start), Vector(axes @ end)]
        if self._field is not None:
            tolerance = 1e-4 * (line[1] - line[0]).length
            if all((a - b).length <= tolerance for a, b in zip(line, self._field)):
                self._flip()
                return
        self._field = line

    def _store_field(self):
        start, end = self._field
        self.start = start
        self.direction = (end - start).normalized()
        self.length = (end - start).length
        self.mirror = self._settings.mirror

    def _stored_field(self):
        start = Vector(self.start)
        return [start, start + Vector(self.direction) * self.length]

    def _weights_at(self, points, field, options, reverse):
        return falloff_weights(points, *field, options.shape, reverse, options.mirror)

    def _swaps(self, options):
        return not options.mirror  # both ends are the same then

    def _set_points(self, context, start, end):
        self._field = [start.copy(), end.copy()]

    def _handles(self):
        start, end = self._field
        # Off center, where it would sit under the gizmo
        return {'START': start, 'END': end, 'MIDDLE': start.lerp(end, 0.75)}

    def _move_handle(self, context, drag, event, snap):
        name, (start, end) = drag['handle'], drag['field']
        point = self._dragged_point(context, drag, snap)
        if name == 'MIDDLE':
            offset = point - drag['depth']
            return [start + offset, end + offset]
        moving, fixed = (start, end) if name == 'START' else (end, start)
        if event.shift and drag['axis'] is None:
            # Slide along the line: the length changes, the direction can't
            along = (moving - fixed).normalized()
            point = fixed + along * max((point - fixed).dot(along), 1e-4)
        elif drag['axis'] is None and self._snap_shape is None:
            # A slightly tilted line weighs the two sides of the geometry
            # differently, which twists it when rotating
            offset = point - fixed
            _, axis, angle = self._nearest_axis(context, offset)
            if angle <= _ALIGN_DEGREES:
                point = fixed + axis * offset.dot(axis)
        if (point - fixed).length <= 1e-5:
            return None
        return [point, fixed] if name == 'START' else [fixed, point]

    def _nearest_axis(self, context, line):
        """(name, direction, angle in degrees) of the axis of the current
        orientation that's closest to parallel to a line."""
        orientation, matrix = Falloff._orientation(context, self._rv3d)
        direction = line.normalized()
        index = max(range(3), key=lambda i: abs(matrix.col[i].dot(direction)))
        axis = matrix.col[index].copy()
        angle = degrees(atan2(axis.cross(direction).length, abs(axis.dot(direction))))
        return f"{orientation} {'XYZ'[index]}", axis, angle

    def _full(self):
        settings = self._settings
        # Only ever inverted if mirrored
        return {'START': not settings.inverted,
                'END': settings.mirror and not settings.inverted}

    def _extra_axes(self):
        return [(self._field[1] - self._field[0]).normalized()]

    def _key_event(self, context, event):
        if event.type == 'M':
            self._settings.mirror = not self._settings.mirror

    def _drag_hint(self):
        return "  |  Shift: Change Length Only" if self._drag['axis'] is None else ""

    def _size_label(self):
        mirrored = "Mirrored  |  " if self._settings.mirror else ""
        line = self._field[1] - self._field[0]
        name, _, angle = self._nearest_axis(bpy.context, line)
        tilt = f"along {name}" if angle < 0.05 else f"{angle:.1f}° off {name}"
        return f"{mirrored}Length {line.length:.4g}, {tilt}"

    def _placing_label(self, has_start):
        if self._settings.mirror:
            return "Click the other end" if has_start else "Click one end of the falloff"
        return "Click where the effect ends" if has_start else "Click where the effect is full"

    def _draw_field(self, region, rv3d, scale, points):
        """A wedge, thick where the effect is full, or two when mirrored."""
        full = self._full()
        ends = [('START', points['END'])]
        if self._settings.mirror:
            halfway = location_3d_to_region_2d(region, rv3d, self._field[0].lerp(self._field[1], 0.5))
            ends = [('START', halfway), ('END', halfway)]
            if halfway is not None:
                PickPreview._draw_text(region, "0%" if full['START'] else "100%",
                                       halfway + Vector((14.0, 8.0)) * scale, scale)
        for name, thin in ends:
            thick = points[name]
            if thick is None or thin is None:
                continue
            if not full[name]:
                thick, thin = thin, thick
            along = thin - thick
            if along.length > 1.0:
                side = Vector((-along.y, along.x)).normalized() * 9.0 * scale
                PickPreview._draw_tris([(*(thick + side), 0.0), (*(thick - side), 0.0),
                                        (*thin, 0.0)], (*PickPreview.SNAP_COLOR, 0.35))
                PickPreview._draw_lines(region, [(*thick, 0.0), (*thin, 0.0)],
                                        (*PickPreview.SNAP_COLOR, 1.0), 2.0 * scale)


def draw_button(layout, context):
    Falloff.draw_tool(layout, context, MONDO_OT_linear_falloff, 'SMOOTHCURVE')


def register():
    Falloff.register_tool(MONDO_OT_linear_falloff)


def unregister():
    Falloff.unregister_tool(MONDO_OT_linear_falloff)
