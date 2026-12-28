import bpy
import bmesh
import numpy as np
from mathutils import Vector, Matrix
from mathutils.kdtree import KDTree

from . import PickPreview
from .TransformTools import (
    _ZERO,
    _PickTool,
    _element_label,
    _world_anchored_tangent,
)


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

# Auto scoring looks at this many selected verts at most; beyond that a
# strided sample judges which side of a plane the selection sits on just as well
_SAMPLE_LIMIT = 20000
# Loose selected verts to draw as dots in the hover preview
_GHOST_DOT_LIMIT = 200

_PLANE_LABELS = {
    'NORMAL': "Surface", 'ACROSS': "Across Edge", 'ALONG': "Along Edge",
    'X': "X Axis", 'Y': "Y Axis", 'Z': "Z Axis",
}

# Auto tries these tiers in order and takes the best plane from the first
# tier that cleanly separates the selection. Each element's own plane gets
# first say, so a part floating above a face mirrors through that face even
# when some in-plane cut happens to sit closer.
_AUTO_TIERS = {
    'FACE': (('NORMAL',), ('ACROSS', 'ALONG')),
    'EDGE': (('ACROSS', 'ALONG'), ('NORMAL',)),
    'VERT': (('X', 'Y', 'Z'), ('ALONG', 'ACROSS', 'NORMAL')),
}


def _edit_objects(context):
    return [ob for ob in context.objects_in_mode_unique_data if ob.type == 'MESH']


def _selection_coords(context):
    """World positions of the selected verts across the meshes in Edit Mode as
    an Nx3 array, plus those on the selection's open boundary (edges with exactly one
    selected face). A wire or vert-only selection counts as all boundary."""
    coords, boundary = [], []
    for ob in _edit_objects(context):
        mw = ob.matrix_world
        bm = bmesh.from_edit_mesh(ob.data)
        coords.extend(mw @ v.co for v in bm.verts if v.select)
        rim = set()
        for e in bm.edges:
            if e.select and sum(f.select for f in e.link_faces) == 1:
                rim.update(e.verts)
        boundary.extend(mw @ v.co for v in rim)
    if not boundary:
        boundary = coords

    def sample(points):
        stride = len(points) // _SAMPLE_LIMIT + 1 if len(points) > _SAMPLE_LIMIT else 1
        return np.array([co[:] for co in points[::stride]], dtype=np.float64).reshape(-1, 3)

    return sample(coords), sample(boundary)


def _selection_ghost(context):
    """The selected geometry as a PickPreview.Ghost, in world space."""
    lines, tris, loose = [], [], []
    for ob in _edit_objects(context):
        bm = bmesh.from_edit_mesh(ob.data)
        world = {v: (ob.matrix_world @ v.co)[:] for v in bm.verts if v.select}
        lines.extend(world[v] for e in bm.edges if e.select for v in e.verts)
        if any(f.select for f in bm.faces):
            tris.extend(world[loop.vert] for tri in bm.calc_loop_triangles()
                        if tri[0].face.select for loop in tri)
        loose.extend(Vector(co) for v, co in world.items()
                     if not any(e.select for e in v.link_edges))

    def array(points):
        return np.array(points, dtype=np.float32).reshape(-1, 3)

    return PickPreview.Ghost(array(lines), array(tris),
                             loose[::len(loose) // _GHOST_DOT_LIMIT + 1])


def _reflection(origin, normal):
    """World-space matrix mirroring through a plane."""
    # Scaling by -1 along the normal is the reflection through the plane
    return (Matrix.Translation(origin) @ Matrix.Scale(-1.0, 4, normal)
            @ Matrix.Translation(-origin))


def _plane_corners(origin, normal, coords):
    """Corners of a rectangle on the plane, covering the picked point and the
    selection's footprint on it."""
    u = _world_anchored_tangent(normal)
    v = normal.cross(u)
    offsets = np.vstack((coords - np.array(origin), np.zeros((1, 3))))
    flat = offsets @ np.array((u, v)).T
    lo, hi = flat.min(axis=0), flat.max(axis=0)
    margin = max((hi - lo).max(), np.abs(offsets @ np.array(normal)).max(), 1e-3) * 0.1
    lo, hi = lo - margin, hi + margin
    return [origin + u * float(a) + v * float(b)
            for a, b in ((lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1]))]


def _selection_side_normal(edge, fallback):
    """Surface normal at an edge, taken from the selected side when there is one.

    Folding a face across a shared edge should reflect it within its own
    plane; the averaged normal of a 90° corner would instead fold it onto
    the neighbouring face.
    """
    faces = [f for f in edge.link_faces if f.select] or list(edge.link_faces)
    raw = Vector(_ZERO)
    for f in faces:
        raw += f.normal
    return raw if raw.length > 1e-6 else fallback


def _plane_score(coords, boundary, origin, normal, diag, seam_tol=0.0):
    """Sort key for a candidate plane, lower is better, or None when the
    reflection would land the selection on itself (every vert in the plane).

    Ranked by: does the selection stay on one side; how much of its open
    boundary lies on the plane (a modelling seam); how close it comes to
    the plane; how far it pokes through.
    """
    def distances(points):
        return (points - np.array(origin)) @ np.array(normal)

    dist = distances(coords)
    lo, hi, gap = float(dist.min()), float(dist.max()), float(np.abs(dist).min())
    eps = diag * 1e-4
    if hi - lo <= eps and gap <= eps:
        return None
    # How far the selection reaches onto the minor side of the plane
    straddle = max(0.0, min(hi, -lo)) / diag
    tol = max(eps, seam_tol)
    seam = float((np.abs(distances(boundary)) <= tol).mean())
    return straddle > 0.05, -round(seam, 3), round(gap / diag, 3), straddle


def _reflect_object(ob, origin, normal, keep_original, merge, merge_distance):
    """Mirror (a copy of) ob's selection across the world-space plane."""
    mw = ob.matrix_world
    bm = bmesh.from_edit_mesh(ob.data)
    sel_verts = [v for v in bm.verts if v.select]
    if not sel_verts:
        return False
    sel_edges = [e for e in bm.edges if e.select]
    sel_faces = [f for f in bm.faces if f.select]

    reflect_local = mw.inverted() @ _reflection(origin, normal) @ mw

    def plane_dist(v):
        return (mw @ v.co - origin).dot(normal)

    if merge:
        # Like the Mirror modifier's merge: verts within range of the plane
        # are pulled onto it, so they and their mirrored copies coincide
        # exactly and the seam closes even when it was modelled slightly off
        mw_inv = mw.inverted()
        for v in sel_verts:
            d = plane_dist(v)
            if abs(d) <= merge_distance:
                v.co = mw_inv @ (mw @ v.co - normal * d)

    if keep_original:
        dup = bmesh.ops.duplicate(bm, geom=sel_verts + sel_edges + sel_faces)['geom']
        verts = [e for e in dup if isinstance(e, bmesh.types.BMVert)]
        edges = [e for e in dup if isinstance(e, bmesh.types.BMEdge)]
        faces = [e for e in dup if isinstance(e, bmesh.types.BMFace)]
        # The copy takes over the selection, like Shift+D
        for elem in sel_verts + sel_edges + sel_faces:
            elem.select = False
        for elem in verts + edges + faces:
            elem.select = True
    else:
        verts, edges, faces = sel_verts, sel_edges, sel_faces

    bmesh.ops.transform(bm, matrix=reflect_local, verts=verts)
    # A reflection turns the winding inside out; flip it back so normals
    # still point away from the surface
    bmesh.ops.reverse_faces(bm, faces=faces)

    if merge:
        moved = set(verts)

        def near_plane(v):
            return abs(plane_dist(v)) <= merge_distance

        targets = [v for v in bm.verts if v not in moved and not v.hide and near_plane(v)]
        if targets:
            tree = KDTree(len(targets))
            for i, v in enumerate(targets):
                tree.insert(mw @ v.co, i)
            tree.balance()
            targetmap = {}
            for v in verts:
                if not near_plane(v):
                    continue
                hit = tree.find(mw @ v.co)
                if hit[1] is not None and hit[2] <= merge_distance:
                    targetmap[v] = targets[hit[1]]
            if targetmap:
                bmesh.ops.weld_verts(bm, targetmap=targetmap)
                # Seam verts were welded into unselected originals; reselect
                # them so the copy's selection stays whole
                for f in bm.faces:
                    if f.select:
                        for v in f.verts:
                            v.select = True
                for e in bm.edges:
                    if e.select:
                        e.verts[0].select = e.verts[1].select = True

    bm.select_history.clear()
    bm.select_flush_mode()
    bmesh.update_edit_mesh(ob.data)
    return True


# ---------------------------------------------------------------------------
# Operator
# ---------------------------------------------------------------------------

class MONDO_OT_reflect(_PickTool, bpy.types.Operator):
    """Click an element to mirror a copy of the selected geometry across it"""
    bl_idname  = "mesh.mondo_reflect"
    bl_label   = "Reflect"
    bl_options = {'REGISTER', 'UNDO'}

    _tag = 'reflect'

    element: bpy.props.EnumProperty(
        name="Element",
        description="Which clicked element the mirror plane passes through",
        items=[('AUTO', "Auto", "Whichever element was closest to the click"),
               ('VERT', "Vertex", "The nearest vertex"),
               ('EDGE', "Edge", "The midpoint of the nearest edge"),
               ('FACE', "Face", "The center of the nearest face")],
        default='AUTO'
    )
    plane: bpy.props.EnumProperty(
        name="Plane",
        description="Orientation of the mirror plane",
        items=[('AUTO', "Auto",
                "Best guess: the plane through the element that keeps the "
                "selection on one side, preferring ones it touches"),
               ('NORMAL', "Surface", "Lies flat on the element's surface"),
               ('ACROSS', "Across Edge",
                "Contains the edge and the surface normal, folding geometry over the edge"),
               ('ALONG', "Along Edge", "Perpendicular to the edge"),
               ('X', "X", "Perpendicular to the X axis"),
               ('Y', "Y", "Perpendicular to the Y axis"),
               ('Z', "Z", "Perpendicular to the Z axis")],
        default='AUTO'
    )
    axis_space: bpy.props.EnumProperty(
        name="Axes",
        description="Which axes X/Y/Z refer to",
        items=[('LOCAL', "Local", "The clicked object's axes"),
               ('GLOBAL', "Global", "World axes")],
        default='LOCAL'
    )
    keep_original: bpy.props.BoolProperty(
        name="Copy",
        description="Mirror a copy and keep the original; off mirrors the selection in place",
        default=True
    )
    merge: bpy.props.BoolProperty(
        name="Merge Seam",
        description="Snap selected vertices within range of the mirror plane onto it "
                    "and weld them to their mirrored copies",
        default=True
    )
    merge_distance: bpy.props.FloatProperty(
        name="Range",
        description="How close to the mirror plane a vertex must be to merge",
        subtype='DISTANCE',
        default=0.001,
        min=0.0,
        soft_max=0.1,
        precision=4
    )

    # Captured per click; hidden from the redo panel
    _hidden = {'HIDDEN', 'SKIP_SAVE'}
    avail: bpy.props.StringProperty(options=_hidden)
    auto_kind: bpy.props.StringProperty(default='FACE', options=_hidden)
    pos_vert: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    pos_edge: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    pos_face: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    n_face: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    e_face_near: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    n_edge: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    d_edge: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    n_vert: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    e_vert_near: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    obj_name: bpy.props.StringProperty(options=_hidden)
    # What Auto settled on, shown next to the Plane option
    auto_resolved: bpy.props.StringProperty(options=_hidden)

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (obj is not None and obj.type == 'MESH'
                and context.mode == 'EDIT_MESH')

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "element")
        layout.prop(self, "plane")
        if self.plane == 'AUTO' and self.auto_resolved:
            row = layout.row()
            row.alignment = 'RIGHT'
            row.label(text="Using: " + _PLANE_LABELS.get(self.auto_resolved, ""))
        if self.plane in {'X', 'Y', 'Z'} or (
                self.plane == 'AUTO' and self.auto_resolved in {'X', 'Y', 'Z'}):
            row = layout.row(align=True)
            row.prop(self, "axis_space", expand=True)
        layout.separator()
        layout.prop(self, "keep_original")
        row = layout.row(heading="Merge Seam")
        row.prop(self, "merge", text="")
        sub = row.row()
        sub.active = self.merge
        sub.prop(self, "merge_distance", text="")

    def store(self, data):
        """Copy a click-data dict onto the operator's hidden properties."""
        self.avail = data['avail']
        self.auto_kind = data['auto_kind']
        for key in ('pos_vert', 'pos_edge', 'pos_face', 'n_face', 'e_face_near',
                    'n_edge', 'd_edge', 'n_vert', 'e_vert_near'):
            value = data[key]
            setattr(self, key, _ZERO if value is None else value)

    def _element_frame(self):
        """Return (kind, origin, normal, reference edge direction) for the
        chosen element, falling back when it wasn't picked."""
        wanted = self.auto_kind if self.element == 'AUTO' else self.element
        for kind in (wanted, 'FACE', 'EDGE', 'VERT'):
            if kind == 'FACE' and 'F' in self.avail:
                return 'FACE', Vector(self.pos_face), Vector(self.n_face), Vector(self.e_face_near)
            if kind == 'EDGE' and 'E' in self.avail:
                return 'EDGE', Vector(self.pos_edge), Vector(self.n_edge), Vector(self.d_edge)
            if kind == 'VERT' and 'V' in self.avail:
                return 'VERT', Vector(self.pos_vert), Vector(self.n_vert), Vector(self.e_vert_near)
        return None

    def _axes(self):
        if self.axis_space == 'LOCAL':
            obj = bpy.data.objects.get(self.obj_name)
            if obj is not None:
                m = obj.matrix_world.to_3x3()
                return {'X': m.col[0], 'Y': m.col[1], 'Z': m.col[2]}
        return {'X': Vector((1, 0, 0)), 'Y': Vector((0, 1, 0)), 'Z': Vector((0, 0, 1))}

    def _candidate_normal(self, name, normal, ref_edge):
        """Plane normal for an orientation, or None when it's degenerate."""
        if name == 'NORMAL':
            vec = normal
        elif name == 'ACROSS':
            vec = normal.cross(ref_edge)
        elif name == 'ALONG':
            vec = ref_edge
        else:
            vec = self._axes()[name].copy()
        return vec.normalized() if vec.length > 1e-6 else None

    def _auto_plane(self, kind, origin, normal, ref_edge, coords, boundary):
        if not len(coords):
            return 'NORMAL'
        lo, hi = Vector(coords.min(axis=0)), Vector(coords.max(axis=0))
        # A lone vert has no size; measure against its distance to the plane origin
        diag = max((hi - lo).length, (origin - (lo + hi) / 2).length, 1e-6)

        best_overall = None
        for tier in _AUTO_TIERS[kind]:
            best_in_tier = None
            for name in tier:
                n = self._candidate_normal(name, normal, ref_edge)
                if n is None:
                    continue
                score = _plane_score(coords, boundary, origin, n, diag,
                                     self.merge_distance if self.merge else 0.0)
                if score is None:
                    continue
                if best_in_tier is None or score < best_in_tier[0]:
                    best_in_tier = (score, name)
            if best_in_tier is None:
                continue
            if not best_in_tier[0][0]:  # cleanly on one side
                return best_in_tier[1]
            if best_overall is None or best_in_tier[0] < best_overall[0]:
                best_overall = best_in_tier
        return best_overall[1] if best_overall else 'NORMAL'

    def _mirror_plane(self, context):
        """Return (element kind, origin, normal, plane name) of the mirror
        plane for the captured click, or None without a usable element."""
        frame = self._element_frame()
        if frame is None:
            return None
        kind, origin, normal, ref_edge = frame

        plane = self.plane
        if plane == 'AUTO':
            coords, boundary = PickPreview.cached(
                'selection', lambda: _selection_coords(context))
            plane = self._auto_plane(kind, origin, normal, ref_edge, coords, boundary)
            self.auto_resolved = plane

        n = self._candidate_normal(plane, normal, ref_edge)
        if n is None:
            # e.g. Across/Along on a vert with no edges; fall back to the surface
            plane = 'NORMAL'
            n = self._candidate_normal(plane, normal, ref_edge) or Vector((0, 0, 1))
        return kind, origin, n, plane

    def execute(self, context):
        """Mirror the selection from the captured click data.

        Also re-run by the redo (F9) panel when any option changes."""
        mirror = self._mirror_plane(context)
        if mirror is None:
            self.report({'WARNING'}, "No element was picked")
            return {'CANCELLED'}
        _, origin, n, _ = mirror

        changed = False
        for ob in _edit_objects(context):
            changed |= _reflect_object(ob, origin, n, self.keep_original,
                                       self.merge, self.merge_distance)
        if not changed:
            self.report({'WARNING'}, "Nothing selected to reflect")
            return {'CANCELLED'}
        return {'FINISHED'}

    def _can_arm(self, context):
        if any(v.select for ob in _edit_objects(context)
               for v in bmesh.from_edit_mesh(ob.data).verts):
            return True
        self.report({'WARNING'}, "Select the geometry to reflect first")
        return False

    def _result(self):
        return {'FINISHED'}

    def _usable(self, context):
        return context.mode == 'EDIT_MESH'

    def _miss(self, context):
        # Never let a missed click through: it would deselect the geometry
        # that's waiting to be reflected
        return {'RUNNING_MODAL'}

    def _capture(self, data, obj):
        """Take over a pick, for hover and click alike."""
        if data['idx_edge'] >= 0:
            bm = bmesh.from_edit_mesh(obj.data)
            bm.edges.ensure_lookup_table()
            raw = _selection_side_normal(bm.edges[data['idx_edge']], None)
            if raw is not None:
                data['n_edge'] = (obj.matrix_world.to_3x3().inverted().transposed()
                                  @ raw).normalized()
        self.store(data)
        self.obj_name = obj.name

    def _hover(self, context, data, obj):
        coords, _ = PickPreview.cached('selection', lambda: _selection_coords(context))
        if not len(coords):
            return None  # deselected while armed
        self._capture(data, obj)
        mirror = self._mirror_plane(context)
        if mirror is None:
            return None
        kind, origin, n, plane = mirror

        plane_label = _PLANE_LABELS[plane]
        if plane in {'X', 'Y', 'Z'}:
            plane_label = f"{self.axis_space.title()} {plane_label}"
        index = data[{'VERT': 'idx_vert', 'EDGE': 'idx_edge', 'FACE': 'idx_face'}[kind]]
        action = "Mirror copy" if self.keep_original else "Mirror in place"
        ghost = PickPreview.cached('ghost', lambda: _selection_ghost(context))
        return {
            'position': origin,
            'snap_shape': (kind, data['shapes'][kind]),
            'align_shape': None,
            'rotation': None,
            'plane': _plane_corners(origin, n, coords),
            'ghost': (ghost, _reflection(origin, n)),
            'label': f"{action} across {_element_label(kind, index)}  |  Plane: {plane_label}",
        }

    def _apply(self, context, data, obj):
        self._capture(data, obj)
        return self.execute(context)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

_classes = (MONDO_OT_reflect,)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
