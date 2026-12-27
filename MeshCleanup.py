"""Modo-style Mesh Cleanup: one button, with a popover of per-operation toggles.

Modo's dialog has two more options with nothing to act on in Blender: One Point
Polygons (those are just floating vertices here) and Disco Weight Values
(Blender weights are always per vertex).
"""

from math import cos, radians

import bpy
import bmesh
from mathutils import Vector
from mathutils.kdtree import KDTree

# Corners straighter than this count as colinear
_COLINEAR_DOT = cos(radians(0.1))
# UVs closer than this are treated as welded by Blender's own UV tools
_UV_WELD = 1e-4


class _CleanupOptions:
    """Toggles shared by the saved settings and the operator."""

    floating_verts: bpy.props.BoolProperty(
        name="Remove Floating Vertices",
        description="Delete vertices that aren't connected to anything",
        default=True
    )
    loose_edges: bpy.props.BoolProperty(
        name="Remove Two Point Polygons",
        description="Delete loose edges that aren't part of any face",
        default=True
    )
    duplicate_points: bpy.props.BoolProperty(
        name="Fix Duplicate Points in Polygons",
        description="Collapse zero-length edges and zero-area faces",
        default=True
    )
    colinear_verts: bpy.props.BoolProperty(
        name="Remove Colinear Vertices",
        description="Remove vertices that sit partway along a straight edge "
                    "and that no other edge connects to",
        default=True
    )
    face_normals: bpy.props.BoolProperty(
        name="Fix Face Normals",
        description="Recalculate normals to consistently face outside",
        default=False
    )
    merge_verts: bpy.props.BoolProperty(
        name="Merge Vertices",
        description="Combine vertices that are in the same place",
        default=True
    )
    merge_uvs: bpy.props.BoolProperty(
        name="Merge Disco UVs",
        description="Weld UVs of the same vertex that are split but in the same place",
        default=True
    )
    unify: bpy.props.BoolProperty(
        name="Unify Polygons",
        description="Delete duplicate faces that lie on top of each other, face the "
                    "same way, and have matching material, UVs and colors",
        default=True
    )
    force_unify: bpy.props.BoolProperty(
        name="Force Unify",
        description="Also delete duplicate faces whose direction, material, UVs or "
                    "colors differ",
        default=False
    )
    fix_gaps: bpy.props.BoolProperty(
        name="Fix Gaps",
        description="Where a vertex lies on the open edge of a neighbouring face, "
                    "add it to that face so the two connect",
        default=True
    )
    distance: bpy.props.FloatProperty(
        name="Distance",
        description="How close together things must be to count as in the same place",
        subtype='DISTANCE',
        default=0.001,
        min=0.0,
        soft_max=0.1,
        precision=5,
        step=0.01
    )


_OPTION_NAMES = tuple(_CleanupOptions.__annotations__)


def _draw_options(layout, options):
    col = layout.column(align=True)
    for name in ('floating_verts', 'loose_edges', 'duplicate_points', 'colinear_verts',
                 'face_normals', 'merge_verts', 'merge_uvs', 'unify'):
        col.prop(options, name)
    row = col.row(align=True)
    row.enabled = options.unify
    row.separator(factor=2.0)
    row.prop(options, "force_unify")
    col.prop(options, "fix_gaps")
    layout.prop(options, "distance")


# ---------------------------------------------------------------------------
# Operations
#
# Each takes the bmesh and an in_scope(vert) test, and returns how many things
# it fixed. Elements are in scope when all of their verts are.
# ---------------------------------------------------------------------------

def _scoped(elems, in_scope):
    return [elem for elem in elems if all(in_scope(v) for v in elem.verts)]


def _merge_verts(bm, in_scope, dist):
    before = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=[v for v in bm.verts if in_scope(v)], dist=dist)
    return before - len(bm.verts)


def _fix_duplicate_points(bm, in_scope, dist):
    before = len(bm.verts), len(bm.faces)
    # Only edges of faces: loose ones have their own option
    edges = [e for e in _scoped(bm.edges, in_scope) if e.link_faces]
    bmesh.ops.dissolve_degenerate(bm, dist=dist, edges=edges)
    return max(before[0] - len(bm.verts), before[1] - len(bm.faces), 0)


def _fix_gaps(bm, in_scope, dist):
    """Insert verts into the open edges they lie on."""
    edges = [e for e in _scoped(bm.edges, in_scope) if e.is_boundary]
    verts = list({v for e in edges for v in e.verts})
    if not verts:
        return 0
    tree = KDTree(len(verts))
    for i, v in enumerate(verts):
        tree.insert(v.co, i)
    tree.balance()

    weld = {}
    for edge in edges:
        start, end = edge.verts
        origin = start.co.copy()
        along = end.co - origin
        length = along.length
        if length <= 2.0 * dist:
            continue
        along /= length
        own = set(edge.link_faces[0].verts)

        on_edge = []
        for co, i, _ in tree.find_range(origin + along * (length / 2), length / 2 + dist):
            offset = (co - origin).dot(along)
            if (verts[i] not in own and dist < offset < length - dist
                    and (origin + along * offset - co).length <= dist):
                on_edge.append((offset, i))
        on_edge.sort()

        done = 0.0
        for offset, i in on_edge:
            if offset - done <= dist:
                continue  # stacked verts; the first one claimed this spot
            _, new = bmesh.utils.edge_split(edge, start, (offset - done) / (length - done))
            weld[new] = verts[i]
            # Carry on with the piece between the new vert and the far end
            start, done = new, offset
            edge = next(e for e in new.link_edges if e.other_vert(new) == end)

    if weld:
        bmesh.ops.weld_verts(bm, targetmap=weld)
    return len(weld)


def _remove_colinear(bm, in_scope):
    removed = 0
    for v in [v for v in bm.verts if in_scope(v)]:
        if len(v.link_edges) != 2 or not v.link_faces:
            continue
        e1, e2 = v.link_edges
        # A change of seam or sharpness is a reason for the vert to be there
        if e1.seam != e2.seam or e1.smooth != e2.smooth:
            continue
        a, b = e1.other_vert(v), e2.other_vert(v)
        d1, d2 = v.co - a.co, b.co - v.co
        if d1.length < 1e-9 or d2.length < 1e-9:
            continue
        if d1.normalized().dot(d2.normalized()) < _COLINEAR_DOT:
            continue
        # Removing it would collapse a triangle or double up an edge
        if any(len(f.verts) <= 3 for f in v.link_faces) or bm.edges.get((a, b)):
            continue
        # Not vert_dissolve: that merges the two faces when the vert is between them
        bmesh.utils.vert_collapse_edge(v, e1)
        removed += 1
    return removed


def _unify(bm, in_scope, dist, force):
    """Delete all but the first of each set of collocated faces."""
    # Faces can overlap without sharing verts, so compare by merged position
    stand_in = bmesh.ops.find_doubles(
        bm, verts=[v for v in bm.verts if in_scope(v)], dist=dist)['targetmap']
    layers = [layer for group in (bm.loops.layers.uv, bm.loops.layers.color,
                                  bm.loops.layers.float_color)
              for layer in group.values()]

    def loop_values(loop):
        values = []
        for layer in layers:
            value = loop[layer]
            values.extend(getattr(value, 'uv', value))
        return values

    def corners(face):
        return {stand_in.get(loop.vert, loop.vert): loop for loop in face.loops}

    def matches(face, other):
        if face.material_index != other.material_index:
            return False
        face.normal_update()
        other.normal_update()
        if face.normal.dot(other.normal) <= 0.0:
            return False
        theirs = corners(other)
        return all(abs(x - y) <= _UV_WELD
                   for vert, loop in corners(face).items()
                   for x, y in zip(loop_values(loop), loop_values(theirs[vert])))

    kept = {}
    duplicates = []
    for face in _scoped(bm.faces, in_scope):
        others = kept.setdefault(frozenset(corners(face)), [])
        if any(force or matches(face, other) for other in others):
            duplicates.append(face)
        else:
            others.append(face)
    if duplicates:
        bmesh.ops.delete(bm, geom=duplicates, context='FACES')
    return len(duplicates)


def _remove_loose_edges(bm, in_scope):
    loose = [e for e in _scoped(bm.edges, in_scope) if not e.link_faces]
    for edge in loose:
        bm.edges.remove(edge)
    return len(loose)


def _remove_floating(bm, in_scope):
    floating = [v for v in bm.verts if not v.link_edges and in_scope(v)]
    for vert in floating:
        bm.verts.remove(vert)
    return len(floating)


def _merge_uvs(bm, in_scope):
    """Make nearly equal UVs of one vertex exactly equal."""
    merged = 0
    for layer in bm.loops.layers.uv.values():
        for v in bm.verts:
            if not in_scope(v):
                continue
            seen = []
            for loop in v.link_loops:
                uv = loop[layer].uv
                for other in seen:
                    if (uv - other).length <= _UV_WELD:
                        if uv != other:
                            loop[layer].uv = other
                            merged += 1
                        break
                else:
                    seen.append(Vector(uv))
    return merged


def _fix_normals(bm, in_scope):
    faces = _scoped(bm.faces, in_scope)
    before = []
    for face in faces:
        face.normal_update()
        before.append(face.normal.copy())
    bmesh.ops.recalc_face_normals(bm, faces=faces)
    return sum(face.normal.dot(normal) < 0.0 for face, normal in zip(faces, before))


def _clean(bm, in_scope, options, counts):
    """Run the enabled operations. Order matters: merging first lets the later
    steps see connected geometry, and removals leave loose parts behind for the
    last ones to pick up."""
    dist = options.distance

    def run(enabled, label, func, *args):
        if enabled:
            counts[label] = counts.get(label, 0) + func(bm, in_scope, *args)

    run(options.merge_verts, "merged vertices", _merge_verts, dist)
    run(options.duplicate_points, "degenerate polygons", _fix_duplicate_points, dist)
    run(options.fix_gaps, "gaps", _fix_gaps, dist)
    run(options.colinear_verts, "colinear vertices", _remove_colinear)
    run(options.unify, "duplicate polygons", _unify, dist, options.force_unify)
    run(options.loose_edges, "loose edges", _remove_loose_edges)
    run(options.floating_verts, "floating vertices", _remove_floating)
    run(options.merge_uvs, "split UVs", _merge_uvs)
    run(options.face_normals, "flipped normals", _fix_normals)


# ---------------------------------------------------------------------------
# Operator and UI
# ---------------------------------------------------------------------------

class MONDO_PG_mesh_cleanup(_CleanupOptions, bpy.types.PropertyGroup):
    """The popover's settings, saved with the scene"""


class MONDO_OT_mesh_cleanup(_CleanupOptions, bpy.types.Operator):
    """Clean up the selected meshes. In Edit Mode, only the selected geometry, or everything visible if nothing is selected"""
    bl_idname = "mesh.mondo_mesh_cleanup"
    bl_label = "Mesh Cleanup"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode == 'EDIT_MESH':
            return True
        return (context.mode == 'OBJECT'
                and any(ob.type == 'MESH' for ob in context.selected_objects))

    def draw(self, context):
        _draw_options(self.layout, self)

    def execute(self, context):
        editing = context.mode == 'EDIT_MESH'
        objects = context.objects_in_mode if editing else context.selected_objects
        # Objects can share a mesh; linked library meshes can't be edited
        meshes = {ob.data.name: ob.data for ob in objects
                  if ob.type == 'MESH' and ob.data.library is None}
        if not meshes:
            self.report({'WARNING'}, "No editable mesh selected")
            return {'CANCELLED'}

        counts = {}
        if editing:
            bms = [(me, bmesh.from_edit_mesh(me)) for me in meshes.values()]
            if any(v.select for _, bm in bms for v in bm.verts):
                def in_scope(v):
                    return v.select
            else:
                def in_scope(v):
                    return not v.hide
            for me, bm in bms:
                _clean(bm, in_scope, self, counts)
                bm.select_flush_mode()
                bm.normal_update()
                bmesh.update_edit_mesh(me)
        else:
            for me in meshes.values():
                bm = bmesh.new()
                bm.from_mesh(me)
                _clean(bm, lambda v: True, self, counts)
                bm.to_mesh(me)
                bm.free()
                me.update()

        fixed = [f"{count} {label}" for label, count in counts.items() if count]
        self.report({'INFO'}, "Cleaned up " + ", ".join(fixed) if fixed
                    else "Mesh Cleanup: nothing to fix")
        return {'FINISHED'}


class MONDO_PT_mesh_cleanup(bpy.types.Panel):
    """Choose what Mesh Cleanup does"""
    bl_label = "Mesh Cleanup Options"
    bl_idname = "MONDO_PT_mesh_cleanup"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'HEADER'
    bl_options = {'INSTANCED'}  # only ever opened as a popover
    bl_ui_units_x = 13

    def draw(self, context):
        self.layout.label(text="Mesh Cleanup")
        _draw_options(self.layout, context.scene.mondo_mesh_cleanup)


def draw_button(layout, context):
    """The cleanup button with its options popover beside it."""
    row = layout.row(align=True)
    op = row.operator(MONDO_OT_mesh_cleanup.bl_idname, icon='BRUSH_DATA')
    settings = context.scene.mondo_mesh_cleanup
    for name in _OPTION_NAMES:
        setattr(op, name, getattr(settings, name))
    row.popover(panel=MONDO_PT_mesh_cleanup.bl_idname, text="", icon='PREFERENCES')


_classes = (MONDO_PG_mesh_cleanup, MONDO_OT_mesh_cleanup, MONDO_PT_mesh_cleanup)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.mondo_mesh_cleanup = bpy.props.PointerProperty(type=MONDO_PG_mesh_cleanup)


def unregister():
    del bpy.types.Scene.mondo_mesh_cleanup
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
