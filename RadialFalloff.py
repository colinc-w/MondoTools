"""Modo-style radial falloff: the effect fades from full at a center to none at
the surface of an adjustable ellipsoid. The tool itself is in Falloff.py."""

from math import cos, pi, sin

import bpy
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

from . import Falloff
from . import PickPreview

_MIN_RADIUS = 1e-4
# Handles at both ends of each axis: name -> (axis index, side)
_RIMS = {f"{axis}{sign}": (i, side) for i, axis in enumerate('XYZ')
         for sign, side in (('+', 1.0), ('-', -1.0))}


def radial_weights(points, field, shape='LINEAR', reverse=False):
    """Weight of each point: 1 at the center, 0 at (and beyond) the surface of
    the ellipsoid. Reverse swaps the 1s and 0s."""
    center, *radii = (np.array(v, dtype=np.float64) for v in field)
    inverse = np.array([v / max(float(v @ v), 1e-18) for v in radii])
    distance = np.linalg.norm((points - center) @ inverse.T, axis=1)
    x = 1.0 - np.minimum(distance, 1.0)
    return Falloff.shape_weights(1.0 - x if reverse else x, shape)


class MONDO_OT_radial_falloff(Falloff.FalloffTool, bpy.types.Operator):
    """Move, rotate and scale the selection with an effect that fades outward from a center"""
    bl_idname = "mesh.mondo_radial_falloff"
    bl_label = "Radial Falloff"
    bl_options = {'REGISTER', 'UNDO'}

    # The field is [center, x, y, z], the last three from the center to the
    # surface along each axis
    tool = 'RADIAL'
    settings_name = 'mondo_radial_falloff'
    _first = 'CENTER'
    _small = set(_RIMS)
    _pickable = {'CENTER'}
    _keys_hint = "Click Center: Center Gizmo  |  X/Y/Z: Sphere  |  B: Fit Bounds"
    _redo_props = ("center", "radius")

    center: bpy.props.FloatVectorProperty(
        name="Center",
        description="Where the falloff is centered",
        subtype='TRANSLATION',
        size=3,
        options={'SKIP_SAVE'}
    )
    radius: bpy.props.FloatVectorProperty(
        name="Radius",
        description="Distance from the center over which the effect fades, along each axis",
        subtype='XYZ_LENGTH',
        size=3,
        default=(1.0, 1.0, 1.0),
        min=_MIN_RADIUS,
        options={'SKIP_SAVE'}
    )
    # Hidden from the redo panel: the X, Y and Z axes in a row
    axes: bpy.props.FloatVectorProperty(
        size=9, default=(1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0),
        options={'HIDDEN', 'SKIP_SAVE'})

    @staticmethod
    def span_description(axis):
        if axis == 'ALL':
            return ("Fit the falloff around the bounds of the selection, along all three axes of "
                    "the current orientation")
        return ("Center a round falloff on the selection, as wide as the selection is along "
                "this axis of the current orientation")

    @staticmethod
    def draw_fit_options(layout):
        fit = layout.operator(Falloff.MONDO_OT_falloff_span.bl_idname, text="Fit Bounds",
                              icon='SHADING_BBOX')
        fit.tool, fit.axis = 'RADIAL', 'ALL'

    def _fit(self, context, axis=None, affected=False):
        """Fit the bounds of the selection, or make a sphere that spans it along
        an axis."""
        axes, lo, hi, all_lo, all_hi = self._bounds(context)
        if affected:
            lo, hi = all_lo, all_hi
        center = (lo + hi) / 2
        radii = (hi - lo) / 2
        # Too small to use, e.g. a single vert: reach to the end of what's
        # affected instead
        reach = np.maximum(all_hi - center, center - all_lo)
        if axis is not None:
            radius = next((r for r in (radii[axis], reach[axis]) if r > 1e-6), 0.5)
            radii = np.full(3, radius)
        else:
            if radii.max() < 1e-6:
                radii = reach
            largest = radii.max() if radii.max() > 1e-6 else 0.5
            flat = radii <= 1e-3 * largest
            if not flat.any() and (hi - lo).max() > 1e-6:
                # Enclose the corners: the surface of a solid shape would
                # otherwise all be about where the effect ends
                radii = radii * 3 ** 0.5
            radii = np.where(flat, largest, radii)
        self._field = [Vector(axes @ center),
                       *(Vector(axes[:, i] * max(radii[i], _MIN_RADIUS)) for i in range(3))]

    def _store_field(self):
        center, *radii = self._field
        self.center = center
        self.radius = [v.length for v in radii]
        self.axes = [x for v in radii for x in v.normalized()]

    def _stored_field(self):
        return [Vector(self.center), *(Vector(self.axes[i * 3:i * 3 + 3]) * self.radius[i]
                                       for i in range(3))]

    def _weights_at(self, points, field, options, reverse):
        return radial_weights(points, field, options.shape, reverse)

    def _set_points(self, context, start, end):
        _, axes = Falloff._orientation(context, self._rv3d)
        radius = max((end - start).length, _MIN_RADIUS)
        self._field = [start.copy(), *(axes.col[i] * radius for i in range(3))]

    def _handles(self):
        center, *radii = self._field
        return {'CENTER': center,
                **{name: center + radii[i] * side for name, (i, side) in _RIMS.items()}}

    def _handle_points(self, region, rv3d, scale):
        points = super()._handle_points(region, rv3d, scale)
        center, *radii = self._field
        if rv3d.is_perspective:
            view = (rv3d.view_matrix.inverted().translation - center).normalized()
        else:
            view = rv3d.view_rotation @ Vector((0.0, 0.0, 1.0))
        dragged = self._drag['handle'] if self._drag is not None else None
        for name, (i, _) in _RIMS.items():
            # Seen end-on they'd cover the center and couldn't be dragged anyway
            if name != dragged and abs(radii[i].normalized().dot(view)) > 0.98:
                points[name] = None

        # The center is usually where the gizmo is: step out from under it
        co = points['CENTER']
        if (co is not None and self._picked is None and self._drag is None
                and self._active is None and self._placing is None):
            pivot = location_3d_to_region_2d(region, rv3d, self._placement[0])
            if pivot is not None and (pivot - co).length < 24.0 * scale:
                points['CENTER'] = pivot + Vector((-32.0, -32.0)) * scale
        return points

    def _move_handle(self, context, drag, event, snap):
        center, *radii = drag['field']
        if drag['handle'] == 'CENTER':
            point = self._dragged_point(context, drag, snap)
            if drag['axis'] is None and self._snap_shape is None:
                # The handle may have been drawn beside the center
                point = drag['depth'] + self._mouse_offset(drag['depth'], None, False,
                                                           drag['mouse'])
            return [point, *radii]

        index, side = _RIMS[drag['handle']]
        old = radii[index].length
        outward = radii[index].normalized() * side
        point = self._point_at_mouse(context, drag['depth'], snap)
        if self._snap_shape is not None:
            new = (point - center).dot(outward)
        else:
            new = old + self._mouse_offset(drag['depth'], outward, False,
                                           drag['mouse']).dot(outward)
        factor = max(new, _MIN_RADIUS) / old
        if event.shift:
            factor = max(factor, _MIN_RADIUS / min(v.length for v in radii))
        return [center, *(v * factor if event.shift or i == index else v.copy()
                          for i, v in enumerate(radii))]

    def _full(self):
        inverted = self._settings.inverted
        return {'CENTER': not inverted, **dict.fromkeys(_RIMS, inverted)}

    def _labelled(self, points):
        rim = next((name for name in _RIMS if points[name] is not None), None)
        return ['CENTER'] if rim is None else ['CENTER', rim]

    def _key_event(self, context, event):
        if event.type == 'B' and self._placing is None:
            self.span(context)

    def _drag_hint(self):
        return "  |  Shift: Scale All Axes" if self._drag['handle'] in _RIMS else ""

    def _size_label(self):
        lengths = [v.length for v in self._field[1:]]
        if self._drag is not None and self._drag['handle'] in _RIMS:
            index = _RIMS[self._drag['handle']][0]
            return f"Radius {'XYZ'[index]} {lengths[index]:.4g}"
        if max(lengths) - min(lengths) < 1e-4 * max(lengths):
            return f"Radius {lengths[0]:.4g}"
        return "Radius " + " × ".join(f"{length:.4g}" for length in lengths)

    def _placing_label(self, has_start):
        if not has_start:
            return "Click the center of the falloff"
        return ("Click where the effect is full" if self._settings.inverted
                else "Click where the effect ends")

    def _draw_field(self, region, rv3d, scale, points):
        """A ring around each axis, and a line to the center handle if it's
        drawn beside the center."""
        center, *radii = self._field
        for i in range(3):
            u, v = radii[(i + 1) % 3], radii[(i + 2) % 3]
            ring = [location_3d_to_region_2d(region, rv3d,
                                             center + u * cos(pi * j / 32) + v * sin(pi * j / 32))
                    for j in range(65)]
            segments = [(*co, 0.0) for a, b in zip(ring, ring[1:])
                        if a is not None and b is not None for co in (a, b)]
            if segments:
                PickPreview._draw_lines(region, segments, (*PickPreview.SNAP_COLOR, 0.7),
                                        1.5 * scale)
        co = location_3d_to_region_2d(region, rv3d, center)
        if co is not None and points['CENTER'] is not None and points['CENTER'] != co:
            PickPreview._draw_lines(region, [(*co, 0.0), (*points['CENTER'], 0.0)],
                                    (*PickPreview.SNAP_COLOR, 1.0), 1.5 * scale)


def draw_button(layout, context):
    Falloff.draw_tool(layout, context, MONDO_OT_radial_falloff, 'PROP_ON')


def register():
    Falloff.register_tool(MONDO_OT_radial_falloff)


def unregister():
    Falloff.unregister_tool(MONDO_OT_radial_falloff)
