import bpy
import bmesh
import numpy as np
from math import radians
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree
from bpy_extras.view3d_utils import region_2d_to_vector_3d, region_2d_to_origin_3d, location_3d_to_region_2d

from . import PickPreview


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

# (space, saved show_gizmo) while a pick tool is armed. Hiding the gizmos
# keeps them from competing with element clicks and signals the armed state.
_gizmo_state = None

_ZERO = (0.0, 0.0, 0.0)

# True while a falloff tool is running. The placement tools then work inside it,
# as part of its single undo step.
falloff_running = False


def placement_result():
    """What a placement operator that has done its job should return."""
    # Without FINISHED there's no undo step of its own, which would otherwise
    # record the half-finished falloff
    return {'CANCELLED'} if falloff_running else {'FINISHED'}


def _arm_tool(context, tag):
    global _gizmo_state
    PickPreview.stop()  # another tool's, if we're taking over from it
    context.window_manager.mondo_interactive_running = tag
    space = context.space_data
    if _gizmo_state is None:  # switching tools keeps the original saved value
        _gizmo_state = (space, space.show_gizmo)
    space.show_gizmo = False
    context.area.tag_redraw()


def _disarm_tool(context):
    global _gizmo_state
    PickPreview.stop()
    context.window_manager.mondo_interactive_running = ''
    if _gizmo_state is not None:
        space, value = _gizmo_state
        _gizmo_state = None
        try:
            space.show_gizmo = value
        except ReferenceError:
            pass  # viewport was closed while armed
    if context.area:
        context.area.tag_redraw()


def _ensure_gizmo_visible(context):
    """Show the gizmo after a successful pick.

    Drop Transform may have hidden it, and a freshly placed transform is
    meant to be used with the gizmo. If no object gizmo type is active,
    default to move + scale so something actually appears.
    """
    space = context.space_data
    if space is None or space.type != 'VIEW_3D':
        return
    space.show_gizmo = True
    if not (space.show_gizmo_object_translate or space.show_gizmo_object_rotate
            or space.show_gizmo_object_scale):
        space.show_gizmo_object_translate = True
        space.show_gizmo_object_scale = True


def _event_in_region(region, event):
    """True when the event's window position lies inside the given region."""
    return (region.x <= event.mouse_x < region.x + region.width
            and region.y <= event.mouse_y < region.y + region.height)


def _is_xray(space):
    """True when the viewport shows through surfaces.

    Wireframe has its own x-ray toggle, and in Material Preview / Rendered the
    solid-mode flag can be left on without having any effect."""
    shading = space.shading
    if shading.type == 'WIREFRAME':
        return shading.show_xray_wireframe
    return shading.type == 'SOLID' and shading.show_xray


def _visible_ray_cast(context, ray_origin, ray_direction, skip=None):
    """scene.ray_cast that ignores objects hidden in this viewport.

    The scene BVH can include objects the viewport doesn't show — most
    notably everything isolated away by local view (/) — so a straight
    ray_cast can land on an invisible object and swallow the click. Step
    just past any hit whose object isn't visible in this viewport and cast
    again. Returns the same tuple as Scene.ray_cast.

    skip - optional function given such a tuple; True steps past that hit too.
    """
    depsgraph = context.evaluated_depsgraph_get()
    viewport = context.space_data
    origin = ray_origin
    for _ in range(64):  # sanity bound on stacked invisible surfaces
        hit = context.scene.ray_cast(depsgraph, origin, ray_direction)
        result, location, _, _, hit_obj, _ = hit
        if not result:
            return hit
        if hit_obj.original.visible_get(view_layer=context.view_layer,
                                        viewport=viewport) and not (skip and skip(hit)):
            return hit
        origin = location + ray_direction * 1e-4
    return False, Vector(_ZERO), Vector(_ZERO), -1, None, None


def _edit_modifiers(obj):
    """Modifiers whose result is shown while editing the object."""
    return [m for m in obj.modifiers if m.show_viewport and m.show_in_editmode]


def _is_modifier_copy(obj, bm, center, local_co, face_index):
    """True when a hit on an Edit Mode object's evaluated mesh is on geometry
    duplicated by a modifier, rather than on the surface being edited."""
    modifiers = _edit_modifiers(obj)
    # Mirror and Array append their copies after the original faces
    if all(m.type in {'MIRROR', 'ARRAY'} for m in modifiers):
        return face_index >= len(bm.faces)
    # Anything else reshuffles the faces, but a mirrored half is still
    # recognisable by being on the other side of the mirror plane
    return any(m.use_axis[axis] and local_co[axis] * center[axis] < 0.0
               for m in modifiers if m.type == 'MIRROR' and m.mirror_object is None
               for axis in range(3))


def _scene_occluders(context):
    """Everything besides the edit cages that can block a ray in Edit Mode, as
    ([(object, matrix, show object, BVHTree or None)], world bounds min, world
    bounds max)."""
    entries, lows, highs = [], [], []
    depsgraph = context.evaluated_depsgraph_get()
    for inst in depsgraph.object_instances:
        obj = inst.object
        if obj.type not in {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}:
            continue
        original = obj.original
        editing = original.type == 'MESH' and original.mode == 'EDIT'
        if editing and not inst.is_instance and not _edit_modifiers(original):
            continue  # fully covered by its cage
        matrix = inst.matrix_world.copy()
        bvh = None
        corners = np.array([(matrix @ Vector(c))[:] for c in obj.bound_box])
        if editing:
            # Object.ray_cast and bound_box only know the unmodified mesh here
            bvh = BVHTree.FromObject(original, depsgraph)
            corners = np.array([[-np.inf] * 3, [np.inf] * 3])
        entries.append((original, matrix,
                        inst.parent.original if inst.is_instance else original, bvh))
        lows.append(corners.min(axis=0) - 1e-4)
        highs.append(corners.max(axis=0) + 1e-4)
    return entries, np.array(lows).reshape(-1, 3), np.array(highs).reshape(-1, 3)


def _object_caster(context):
    """Return cast(origin, direction, solid_only=False), which finds the first
    surface along a world-space ray as (object, face index, location) or None.

    solid_only ignores objects displayed as wire or bounds, which can be seen
    through."""
    def see_through(hit):
        return hit[4].display_type in {'WIRE', 'BOUNDS'}

    def cast(origin, direction, solid_only=False):
        result, location, _, face_index, hit_obj, _ = _visible_ray_cast(
            context, origin, direction, see_through if solid_only else None)
        return (hit_obj.original, face_index, location) if result else None

    return cast


def _edit_caster(context):
    """Like _object_caster, for Edit Mode.

    Meshes being edited are tested by their actual edit geometry: the evaluated
    mesh's face indices don't match it once modifiers are involved, and e.g.
    Solidify would bury it. Modifier copies still block the ray, with a face
    index of -1. Scene.ray_cast isn't used because recent Blender versions are
    slow at it when the scene has a dense mesh in Edit Mode.
    """
    depsgraph = context.evaluated_depsgraph_get()
    viewport = context.space_data
    cages = {}
    for obj in context.objects_in_mode:
        if obj.type == 'MESH':
            bm = bmesh.from_edit_mesh(obj.data)
            bm.faces.ensure_lookup_table()
            cages[obj.name] = (obj, bm, *PickPreview.cached_cage(bm, obj))
    entries, lows, highs = PickPreview.cached('occluders', lambda: _scene_occluders(context))

    def ray_cast(matrix, origin, direction, local_cast, skip):
        """First (location, distance, face index) not skipped, world space."""
        inverse = matrix.inverted_safe()
        local_dir = (inverse.to_3x3() @ direction).normalized()
        start = inverse @ origin
        for _ in range(64):  # sanity bound on stacked skipped surfaces
            location, face_index = local_cast(start, local_dir)
            if location is None:
                return None
            if not skip(location, face_index):
                world = matrix @ location
                return world, (world - origin).length, face_index
            start = location + local_dir * 1e-4
        return None

    def in_path(origin, direction):
        """Indices of occluders whose bounds the ray passes through."""
        if not entries:
            return ()
        d = np.array(direction, dtype=np.float64)
        d[np.abs(d) < 1e-12] = 1e-12
        t1, t2 = (lows - origin) / d, (highs - origin) / d
        enter = np.minimum(t1, t2).max(axis=1)
        leave = np.maximum(t1, t2).min(axis=1)
        return np.nonzero((leave >= enter) & (leave >= 0.0))[0]

    def cast(origin, direction, solid_only=False):
        best, best_dist = None, float('inf')

        for obj, bm, bvh, _ in cages.values():
            def local_cast(start, local_dir):
                location, _, face_index, _ = bvh.ray_cast(start, local_dir)
                return location, face_index

            hit = ray_cast(obj.matrix_world, origin, direction, local_cast,
                           lambda _, face_index: bm.faces[face_index].hide)
            if hit is not None and hit[1] < best_dist:
                best, best_dist = (obj, hit[2], hit[0]), hit[1]

        for i in in_path(origin, direction):
            obj, matrix, shown_by, tree = entries[i]
            if not shown_by.visible_get(view_layer=context.view_layer, viewport=viewport):
                continue
            if solid_only and obj.display_type in {'WIRE', 'BOUNDS'}:
                continue
            evaluated = obj.evaluated_get(depsgraph)
            # An instance of an edited object is a separate thing in the scene
            cage = cages.get(obj.name) if matrix == obj.matrix_world else None

            def local_cast(start, local_dir):
                if tree is not None:
                    location, _, face_index, _ = tree.ray_cast(start, local_dir)
                    return location, face_index
                try:
                    found, location, _, face_index = evaluated.ray_cast(start, local_dir)
                except RuntimeError:  # e.g. a curve without any surface
                    return None, -1
                return (location if found else None), face_index

            hit = ray_cast(matrix, origin, direction, local_cast,
                           lambda location, face_index: cage is not None
                           and not _is_modifier_copy(obj, cage[1], cage[3], location, face_index))
            if hit is not None and hit[1] < best_dist:
                best, best_dist = (obj, -1 if obj.name in cages else hit[2], hit[0]), hit[1]
        return best

    return cast


def _surface_caster(context):
    return _edit_caster(context) if context.mode == 'EDIT_MESH' else _object_caster(context)


def _occlusion_test(cast, obj, region, rv3d, mouse_co):
    """Return visible(world_co, face_indices): whether a point on obj can be
    seen, where face_indices are the faces it belongs to."""
    view_origin = region_2d_to_origin_3d(region, rv3d, mouse_co)
    view_dir = region_2d_to_vector_3d(region, rv3d, mouse_co)

    def visible(world_co, face_indices):
        if rv3d.is_perspective:
            origin = view_origin
            direction = (world_co - origin).normalized()
        else:
            direction = view_dir
            origin = world_co - direction * (world_co - view_origin).dot(direction)
        hit = cast(origin, direction, solid_only=True)
        if hit is None:
            return True
        hit_obj, face_index, location = hit
        # Rays aimed at a vert or edge land on one of its own faces
        if hit_obj == obj and face_index in face_indices:
            return True
        depth = (world_co - origin).length
        return (location - origin).length >= depth - 1e-5 * depth - 1e-4 * rv3d.view_distance

    return visible


def _screen_dist_fn(region, rv3d, mouse_co):
    """Distance in pixels from the click to a world-space point."""
    def screen_dist(world_co):
        s = location_3d_to_region_2d(region, rv3d, world_co)
        if s is None:
            return float('inf')
        return (Vector(mouse_co) - s).length
    return screen_dist


def _candidate_elements(bm, region, rv3d, mouse_co, context, obj=None, hit_face_index=None):
    """Return (verts, edges, faces, hit_location, hit_face) to search, or None
    on a miss.

    With x-ray on the whole mesh is fair game. Otherwise a raycast narrows the
    search to the face under the cursor plus its one-ring of neighbours. Some
    of those can still be out of sight, which is up to the caller to check.

    obj            – object whose mesh bm belongs to; used to validate the
                     internal raycast. Defaults to context.active_object.
    hit_face_index – when provided, skip the internal raycast and use this face
                     index directly (caller already has a raycast result).
    """
    hit_location = None

    if hit_face_index is not None:
        bm.faces.ensure_lookup_table()
        if not 0 <= hit_face_index < len(bm.faces):
            return None
        hit_face = bm.faces[hit_face_index]
    elif _is_xray(context.space_data):
        return bm.verts, bm.edges, bm.faces, None, None
    else:
        ray_origin = region_2d_to_origin_3d(region, rv3d, mouse_co)
        ray_direction = region_2d_to_vector_3d(region, rv3d, mouse_co)
        hit = _surface_caster(context)(ray_origin, ray_direction)
        target_obj = obj if obj is not None else context.active_object
        if hit is None or hit[0] != target_obj:
            return None
        _, face_index, location = hit
        bm.faces.ensure_lookup_table()
        if not 0 <= face_index < len(bm.faces):
            return None
        hit_face = bm.faces[face_index]
        hit_location = location

    adjacent_faces = set()
    for v in hit_face.verts:
        adjacent_faces.update(v.link_faces)
    verts = {v for f in adjacent_faces for v in f.verts}
    edges = {e for f in adjacent_faces for e in f.edges}
    return verts, edges, adjacent_faces, hit_location, hit_face


def _nearest_index(coords, mw, region, rv3d, mouse_co):
    """Index and pixel distance of the local-space point nearest the mouse.

    Vectorized location_3d_to_region_2d, for searching whole meshes."""
    if not len(coords):
        return -1, float('inf')
    matrix = np.array(rv3d.perspective_matrix @ mw, dtype=np.float64)
    prj = coords @ matrix[[0, 1, 3], :3].T + matrix[[0, 1, 3], 3]
    in_front = prj[:, 2] > 0.0
    w = np.where(in_front, prj[:, 2], 1.0)
    x = region.width / 2 * (1.0 + prj[:, 0] / w) - mouse_co[0]
    y = region.height / 2 * (1.0 + prj[:, 1] / w) - mouse_co[1]
    dist = np.where(in_front, np.hypot(x, y), np.inf)
    index = int(dist.argmin())
    return index, float(dist[index])


def _pick_nearest(bm, mw, region, rv3d, mouse_co, context, obj=None, hit_face_index=None):
    """Return (nearest_vert, nearest_edge, nearest_face, hit_location) as
    (elem, world_co, screen_dist) triples, or None on a miss. Any of the three
    may be (None, None, inf) when that element type has no candidates.

    Outside of x-ray only elements that can actually be seen are returned."""
    cands = _candidate_elements(bm, region, rv3d, mouse_co, context, obj, hit_face_index)
    if cands is None:
        return None
    verts, edges, faces, hit_location, hit_face = cands

    if isinstance(verts, bmesh.types.BMVertSeq):  # x-ray: too many candidates to loop over per hover
        result = []
        for seq, coords in zip((bm.verts, bm.edges, bm.faces),
                               PickPreview.element_positions(bm, obj)):
            i, d = _nearest_index(coords, mw, region, rv3d, mouse_co)
            if d == float('inf'):
                result.append((None, None, d))
                continue
            seq.ensure_lookup_table()
            result.append((seq[i], mw @ Vector(coords[i]), d))
        return (*result, None)

    dist = _screen_dist_fn(region, rv3d, mouse_co)
    editing = context.mode == 'EDIT_MESH'
    visible = None
    if not _is_xray(context.space_data):
        bm.faces.index_update()
        visible = _occlusion_test(_surface_caster(context), obj or context.active_object,
                                  region, rv3d, mouse_co)

    def nearest(elems, local_co, faces_of):
        found = []
        for elem in elems:
            if editing and elem.hide:
                continue
            co = mw @ local_co(elem)
            d = dist(co)
            if d < float('inf'):
                found.append((elem, co, d))
        found.sort(key=lambda t: t[2])
        for entry in found:
            # The face under the mouse is in view even if its center isn't
            if (visible is None or entry[0] == hit_face
                    or visible(entry[1], {f.index for f in faces_of(entry[0])})):
                return entry
        return None, None, float('inf')

    return (
        nearest(verts, lambda v: v.co, lambda v: v.link_faces),
        nearest(edges, lambda e: (e.verts[0].co + e.verts[1].co) / 2, lambda e: e.link_faces),
        nearest(faces, lambda f: f.calc_center_median(), lambda f: (f,)),
        hit_location,
    )


def _gather_click_data(bm, mw, region, rv3d, mouse_co, context, obj=None,
                       hit_face_index=None, hit_location=None, hit_normal=None):
    """Capture every frame the click could plausibly mean, in world space.

    The redo panel re-runs execute() long after the mouse has moved, so
    anything that depends on where the click landed has to be resolved now and
    stored. Returns a dict of vectors/indices (no bmesh references, so the
    caller is free to free the bmesh), or None on a miss.
    """
    picked = _pick_nearest(bm, mw, region, rv3d, mouse_co, context, obj, hit_face_index)
    if picked is None:
        return None
    (v_elem, v_co, v_dist), (e_elem, e_co, e_dist), (f_elem, f_co, f_dist), ray_loc = picked
    if v_elem is None and e_elem is None and f_elem is None:
        return None
    if hit_location is None:
        hit_location = ray_loc

    bm.verts.index_update()
    bm.edges.index_update()
    bm.faces.index_update()

    dist = _screen_dist_fn(region, rv3d, mouse_co)
    normal_matrix = mw.to_3x3().inverted().transposed()

    def edge_dir(e):
        return (mw @ e.verts[1].co - mw @ e.verts[0].co).normalized()

    def edge_len(e):
        return (mw @ e.verts[1].co - mw @ e.verts[0].co).length

    def nearest_edge(edges):
        best, best_d = None, float('inf')
        for e in edges:
            d = dist(mw @ ((e.verts[0].co + e.verts[1].co) / 2))
            if d < best_d:
                best, best_d = e, d
        return best

    data = {k: None for k in (
        'pos_vert', 'pos_edge', 'pos_face', 'pos_surface',
        'n_face', 'e_face_near', 'e_face_long',
        'n_edge', 'd_edge', 'n_vert', 'e_vert_near', 'n_surface',
    )}
    data.update(idx_vert=-1, idx_edge=-1, idx_face=-1, avail='')
    data['shapes'] = shapes = {}  # kind -> world coords, for the hover preview

    if v_elem is not None:
        data['avail'] += 'V'
        data['pos_vert'] = v_co
        data['idx_vert'] = v_elem.index
        shapes['VERT'] = [v_co]
        data['n_vert'] = (normal_matrix @ v_elem.normal).normalized()
        e = nearest_edge(v_elem.link_edges)
        data['e_vert_near'] = edge_dir(e) if e else None

    if e_elem is not None:
        data['avail'] += 'E'
        data['pos_edge'] = e_co
        data['idx_edge'] = e_elem.index
        shapes['EDGE'] = [mw @ v.co for v in e_elem.verts]
        data['d_edge'] = edge_dir(e_elem)
        if e_elem.link_faces:
            raw = Vector(_ZERO)
            for f in e_elem.link_faces:
                raw += normal_matrix @ f.normal
            data['n_edge'] = raw.normalized() if raw.length > 1e-6 else Vector((0, 0, 1))
        else:
            data['n_edge'] = Vector((0, 0, 1))

    if f_elem is not None:
        data['avail'] += 'F'
        data['pos_face'] = f_co
        data['idx_face'] = f_elem.index
        shapes['FACE'] = [mw @ v.co for v in f_elem.verts]
        data['n_face'] = (normal_matrix @ f_elem.normal).normalized()
        e = nearest_edge(f_elem.edges)
        data['e_face_near'] = edge_dir(e) if e else None
        longest = max(f_elem.edges, key=edge_len, default=None)
        data['e_face_long'] = edge_dir(longest) if longest else None

    if hit_location is not None:
        data['avail'] += 'S'
        data['pos_surface'] = hit_location
    data['n_surface'] = hit_normal if hit_normal is not None else data['n_face']

    # Which element the click landed on, matching the old single-winner pick
    winner = min(((v_dist, 'VERT', v_co, data['idx_vert']),
                  (e_dist, 'EDGE', e_co, data['idx_edge']),
                  (f_dist, 'FACE', f_co, data['idx_face'])),
                 key=lambda t: t[0])
    data['auto_dist'] = winner[0]
    data['auto_kind'] = winner[1]
    data['pos_auto'] = winner[2]
    data['auto_index'] = winner[3]
    return data


def _evaluated_bmesh(context, obj):
    """New BMesh of the object's evaluated mesh."""
    eval_obj = obj.evaluated_get(context.evaluated_depsgraph_get())
    bm = bmesh.new()
    bm.from_mesh(eval_obj.to_mesh())
    eval_obj.to_mesh_clear()
    bm.normal_update()
    return bm


def _gather_object_mode(context, hit_obj, face_index, hit_location, hit_normal,
                        region, rv3d, mouse_co):
    """Click data for an object-mode hit, read off the evaluated mesh."""
    bm = PickPreview.cached_bmesh(hit_obj, lambda: _evaluated_bmesh(context, hit_obj))
    return _gather_click_data(
        bm, hit_obj.matrix_world, region, rv3d, mouse_co, context, obj=hit_obj,
        hit_face_index=face_index, hit_location=hit_location, hit_normal=hit_normal,
    )


def _pick_at(context, region, rv3d, mouse_co, alt):
    """What a click at mouse_co would land on: (click data, object), or None.

    Shared by hover and click so the preview always matches the result. Alt
    widens the search to unselected objects, or in Edit Mode to every object
    being edited.
    """
    if context.mode == 'OBJECT':
        ray_origin = region_2d_to_origin_3d(region, rv3d, mouse_co)
        ray_direction = region_2d_to_vector_3d(region, rv3d, mouse_co)
        result, location, normal, face_index, hit_obj, _ = _visible_ray_cast(
            context, ray_origin, ray_direction
        )
        if not result:
            return None
        obj = hit_obj.original
        if not alt and obj not in set(context.selected_objects):
            return None
        data = _gather_object_mode(context, obj, face_index, location, normal,
                                   region, rv3d, mouse_co)
        if data is None:
            return None
        # Indices belong to the evaluated mesh, which has no editable
        # elements to make active
        for key in ('idx_vert', 'idx_edge', 'idx_face', 'auto_index'):
            data[key] = -1
        return data, obj

    if context.mode == 'EDIT_MESH':
        best = None
        for obj in (context.objects_in_mode if alt else [context.active_object]):
            if obj is None or obj.type != 'MESH':
                continue
            data = _gather_click_data(bmesh.from_edit_mesh(obj.data), obj.matrix_world,
                                      region, rv3d, mouse_co, context, obj=obj)
            if data is not None and (best is None
                                     or data['auto_dist'] < best[0]['auto_dist']):
                best = data, obj
        return best

    return None


def _make_active(obj, kind, index):
    """Make an element of an Edit Mode object the active one."""
    bm = bmesh.from_edit_mesh(obj.data)
    seq = {'VERT': bm.verts, 'EDGE': bm.edges, 'FACE': bm.faces}.get(kind)
    if seq is None:
        return
    seq.ensure_lookup_table()
    if 0 <= index < len(seq):
        bm.select_history.clear()
        bm.select_history.add(seq[index])
        bmesh.update_edit_mesh(obj.data)


def _world_anchored_tangent(normal):
    """In-plane projection of world up (world X near vertical normals)."""
    up = Vector((0, 0, 1))
    if abs(normal.dot(up)) > 0.999:
        up = Vector((1, 0, 0))
    return (up - normal * normal.dot(up)).normalized()


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

_KIND_NAMES = {'VERT': "Vertex", 'EDGE': "Edge", 'FACE': "Face", 'SURFACE': "Surface"}


def _element_label(kind, index):
    return _KIND_NAMES[kind] + (f" {index}" if index >= 0 else "")


class _PickTool:
    """Arm / hover / click lifecycle shared by the click-an-element tools.

    Subclasses set _tag and implement _hover(context, data, obj), returning the
    preview fields specific to them (None to show nothing), and
    _apply(context, data, obj), returning the operator result.
    """

    def _can_arm(self, context):
        """Last check before arming; report why when returning False."""
        return True

    def _usable(self, context):
        """Whether the tool still works in the current mode."""
        return True

    def _miss(self, context):
        """Modal result for a click that lands on nothing."""
        return {'PASS_THROUGH'} if _is_xray(context.space_data) else {'RUNNING_MODAL'}

    def _result(self):
        """Operator result for a click that did its job."""
        return placement_result()

    def _finished(self, context):
        """Called once the click is over and the tool has disarmed."""

    def invoke(self, context, event):
        if context.area.type != 'VIEW_3D':
            self.report({'ERROR'}, "Must be run from a 3D Viewport")
            return {'CANCELLED'}

        # Toggle off if already running
        if context.window_manager.mondo_interactive_running == self._tag:
            _disarm_tool(context)
            return {'CANCELLED'}

        if not self._can_arm(context):
            return {'CANCELLED'}

        self.region = context.region
        self.rv3d = context.space_data.region_3d
        self._finish = None
        _arm_tool(context, self._tag)
        PickPreview.start(self.region)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _capture_view(self, mouse_co):
        pass

    def _update_preview(self, context, event):
        if not (_event_in_region(self.region, event) and self._usable(context)):
            PickPreview.hide()
            return
        alt = event.alt
        if event.type in {'LEFT_ALT', 'RIGHT_ALT'}:
            alt = event.value == 'PRESS'

        mouse_co = (event.mouse_region_x, event.mouse_region_y)
        picked = _pick_at(context, self.region, self.rv3d, mouse_co, alt)
        preview = None
        if picked is not None:
            self._capture_view(mouse_co)
            preview = self._hover(context, *picked)
        if preview is None:
            PickPreview.hide()
            return
        PickPreview.show(mouse_co=mouse_co, mode=context.mode,
                         xray=_is_xray(context.space_data), **preview)

    def modal(self, context, event):
        # Exit cleanly if state was cleared externally (e.g. mode change, other
        # tool); the new owner keeps the saved gizmo state
        if context.window_manager.mondo_interactive_running != self._tag:
            return {'CANCELLED'}

        # Swallow the release of the click we handled so click/release
        # keymaps (selection, gizmos) never see any part of it
        if self._finish is not None:
            if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                _disarm_tool(context)
                self._finished(context)
                return self._result()

        elif event.type in {'MOUSEMOVE', 'LEFT_ALT', 'RIGHT_ALT'}:
            self._update_preview(context, event)
            return {'PASS_THROUGH'}

        elif PickPreview.shown_mode() not in {None, context.mode}:
            PickPreview.hide()  # e.g. Tab was pressed without moving the mouse

        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            # Clicks outside the armed viewport (sidebar, other editors)
            # behave normally so UI stays usable while armed
            if not _event_in_region(self.region, event):
                return {'PASS_THROUGH'}

            if not self._usable(context):
                _disarm_tool(context)
                return {'CANCELLED'}

            mouse_co = (event.mouse_region_x, event.mouse_region_y)
            PickPreview.drop_caches()  # the real pick always reads live data
            picked = _pick_at(context, self.region, self.rv3d, mouse_co, event.alt)
            if picked is None:
                return self._miss(context)

            self._capture_view(mouse_co)
            PickPreview.stop()
            if 'CANCELLED' in self._apply(context, *picked):
                _disarm_tool(context)
                return {'CANCELLED'}

            # Defer FINISHED until the matching release is swallowed
            self._finish = {'FINISHED'}
            return {'RUNNING_MODAL'}

        elif event.type in {'RIGHTMOUSE', 'ESC'}:
            _disarm_tool(context)
            return {'CANCELLED'}

        return {'PASS_THROUGH'}


class MONDO_OT_set_transform_align(_PickTool, bpy.types.Operator):
    """Click to place 3D cursor and align transform orientation to the surface"""
    bl_idname  = "mesh.set_transform_align"
    bl_label   = "Set + Align Transform"
    bl_options = {'REGISTER', 'UNDO'}

    _tag = 'align'

    snap_to: bpy.props.EnumProperty(
        name="Snap To",
        description="Which element the cursor is placed on",
        items=[('AUTO', "Auto", "Whichever element was closest to the click"),
               ('VERT', "Vertex", "The nearest vertex"),
               ('EDGE', "Edge", "The midpoint of the nearest edge"),
               ('FACE', "Face", "The center of the nearest face"),
               ('SURFACE', "Surface", "The exact point under the cursor, unsnapped")],
        default='AUTO'
    )
    align_to: bpy.props.EnumProperty(
        name="Align To",
        description="Which element the orientation is read from. Independent of "
                    "Snap To, so you can sit on a vertex but stay flat on its face",
        items=[('AUTO', "Auto", "Whichever element was closest to the click"),
               ('FACE', "Face", "The nearest face"),
               ('EDGE', "Edge", "The nearest edge"),
               ('VERT', "Vertex", "The nearest vertex")],
        default='AUTO'
    )
    primary: bpy.props.EnumProperty(
        name="Primary Axis",
        description="Which direction of the aligned element becomes gizmo Z",
        items=[('NORMAL', "Normal", "Z along the surface normal"),
               ('EDGE', "Edge", "Z along the reference edge"),
               ('BITANGENT', "In-Plane", "Z in the surface, perpendicular to the reference edge"),
               ('VIEW', "View", "Z faces the viewer")],
        default='NORMAL'
    )
    twist: bpy.props.EnumProperty(
        name="Twist",
        description="What anchors the rotation around the primary axis",
        items=[('AUTO', "Auto",
                "Edges follow the edge direction; faces and verts anchor to the world"),
               ('WORLD', "World", "Anchor to the nearest world axis"),
               ('EDGE', "Edge", "Follow the reference edge nearest the click"),
               ('LONGEST', "Longest Edge",
                "Follow the face's longest edge, regardless of where it was clicked"),
               ('VIEW', "View", "Anchor to screen up")],
        default='AUTO'
    )
    flip: bpy.props.BoolProperty(
        name="Flip",
        description="Reverse the primary axis",
        default=False
    )
    twist_step: bpy.props.EnumProperty(
        name="Step",
        description="Extra rotation around the primary axis",
        items=[('0', "0°", ""), ('90', "90°", ""), ('180', "180°", ""), ('270', "270°", "")],
        default='0'
    )

    # Captured per click; hidden from the redo panel
    _hidden = {'HIDDEN', 'SKIP_SAVE'}
    avail: bpy.props.StringProperty(options=_hidden)
    auto_kind: bpy.props.StringProperty(default='FACE', options=_hidden)
    auto_index: bpy.props.IntProperty(default=-1, options=_hidden)
    pos_auto: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    pos_vert: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    pos_edge: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    pos_face: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    pos_surface: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    idx_vert: bpy.props.IntProperty(default=-1, options=_hidden)
    idx_edge: bpy.props.IntProperty(default=-1, options=_hidden)
    idx_face: bpy.props.IntProperty(default=-1, options=_hidden)
    n_face: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    e_face_near: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    e_face_long: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    n_edge: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    d_edge: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    n_vert: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    e_vert_near: bpy.props.FloatVectorProperty(size=3, options=_hidden)
    n_surface: bpy.props.FloatVectorProperty(size=3, default=(0.0, 0.0, 1.0), options=_hidden)
    view_dir: bpy.props.FloatVectorProperty(size=3, default=(0.0, 0.0, -1.0), options=_hidden)
    view_up: bpy.props.FloatVectorProperty(size=3, default=(0.0, 0.0, 1.0), options=_hidden)
    obj_name: bpy.props.StringProperty(options=_hidden)
    is_edit: bpy.props.BoolProperty(options=_hidden)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "snap_to")
        layout.prop(self, "align_to")
        layout.separator()
        layout.prop(self, "primary")
        layout.prop(self, "twist")
        layout.prop(self, "flip")
        row = layout.row(align=True)
        row.prop(self, "twist_step", expand=True)

    def store(self, data):
        """Copy a click-data dict onto the operator's hidden properties."""
        for key in ('avail', 'auto_kind', 'auto_index',
                    'idx_vert', 'idx_edge', 'idx_face'):
            setattr(self, key, data[key])
        for key in ('pos_auto', 'pos_vert', 'pos_edge', 'pos_face', 'pos_surface',
                    'n_face', 'e_face_near', 'e_face_long', 'n_edge', 'd_edge',
                    'n_vert', 'e_vert_near', 'n_surface'):
            value = data[key]
            setattr(self, key, _ZERO if value is None else value)

    def _snap_target(self):
        """Return (position, element kind, element index) for the cursor."""
        table = {'VERT': ('V', self.pos_vert, 'VERT', self.idx_vert),
                 'EDGE': ('E', self.pos_edge, 'EDGE', self.idx_edge),
                 'FACE': ('F', self.pos_face, 'FACE', self.idx_face),
                 # An unsnapped point has no element of its own; the face it
                 # sits on is the closest thing to make active
                 'SURFACE': ('S', self.pos_surface, 'FACE', self.idx_face)}
        entry = table.get(self.snap_to)
        if entry is not None and entry[0] in self.avail:
            return Vector(entry[1]), entry[2], entry[3]
        return Vector(self.pos_auto), self.auto_kind, self.auto_index

    def _frame_source(self):
        """Return (kind, normal, reference edge, longest edge) for the
        orientation, falling back when the requested element wasn't picked."""
        wanted = self.auto_kind if self.align_to == 'AUTO' else self.align_to
        for kind in (wanted, 'FACE', 'EDGE', 'VERT'):
            if kind == 'FACE' and 'F' in self.avail:
                return ('FACE', Vector(self.n_face),
                        Vector(self.e_face_near), Vector(self.e_face_long))
            if kind == 'EDGE' and 'E' in self.avail:
                d = Vector(self.d_edge)
                return 'EDGE', Vector(self.n_edge), d, d
            if kind == 'VERT' and 'V' in self.avail:
                e = Vector(self.e_vert_near)
                return 'VERT', Vector(self.n_vert), e, e
        zero = Vector(_ZERO)
        return 'SURFACE', Vector(self.n_surface), zero, zero

    def _build_rotation(self):
        kind, normal, ref_edge, long_edge = self._frame_source()

        if normal.length < 1e-6:
            normal = Vector((0.0, 0.0, 1.0))
        normal.normalize()

        if self.primary == 'EDGE' and ref_edge.length > 1e-6:
            primary = ref_edge.normalized()
        elif self.primary == 'BITANGENT' and ref_edge.length > 1e-6:
            primary = normal.cross(ref_edge)
            primary = primary.normalized() if primary.length > 1e-6 else normal
        elif self.primary == 'VIEW' and Vector(self.view_dir).length > 1e-6:
            primary = -Vector(self.view_dir).normalized()
        else:
            primary = normal
        if self.flip:
            primary = -primary

        if self.twist == 'EDGE':
            tangent = ref_edge
        elif self.twist == 'LONGEST':
            tangent = long_edge if long_edge.length > 1e-6 else ref_edge
        elif self.twist == 'VIEW':
            tangent = Vector(self.view_up)
        elif self.twist == 'WORLD':
            tangent = Vector(_ZERO)
        else:  # AUTO: only edges have a twist reference worth trusting
            tangent = ref_edge if kind == 'EDGE' else Vector(_ZERO)

        # Anything parallel to the primary axis says nothing about the twist
        tangent = tangent - primary * primary.dot(tangent)
        if tangent.length < 1e-6:
            tangent = _world_anchored_tangent(primary)

        # Right-handed frame with the primary axis on Z and the twist
        # reference on Y (matching the original edge behavior)
        z_axis = primary
        y_axis = tangent.normalized()
        x_axis = y_axis.cross(z_axis).normalized()

        step = radians(float(self.twist_step))
        if step:
            rot = Matrix.Rotation(step, 3, z_axis)
            x_axis = rot @ x_axis
            y_axis = rot @ y_axis

        return Matrix((x_axis, y_axis, z_axis)).transposed()

    def execute(self, context):
        """Apply cursor position + orientation from the captured click data.

        Also re-run by the redo (F9) panel when any option changes."""
        position, active_kind, active_index = self._snap_target()

        # Redo undoes the click's select-history change; re-apply it
        if self.is_edit and active_index >= 0:
            obj = bpy.data.objects.get(self.obj_name)
            if obj is not None and obj.mode == 'EDIT':
                _make_active(obj, active_kind, active_index)

        context.scene.cursor.location = position
        context.scene.cursor.rotation_mode = 'QUATERNION'
        context.scene.cursor.rotation_quaternion = self._build_rotation().to_quaternion()
        context.scene.transform_orientation_slots[0].type = 'CURSOR'
        context.scene.tool_settings.transform_pivot_point = 'CURSOR'
        return {'FINISHED'}

    def _capture_view(self, mouse_co):
        # The view can be orbited before F9 is pressed, so the view-relative
        # options resolve against the view as it was at click time
        self.view_dir = region_2d_to_vector_3d(self.region, self.rv3d, mouse_co)
        self.view_up = self.rv3d.view_rotation @ Vector((0.0, 1.0, 0.0))

    def _finished(self, context):
        _ensure_gizmo_visible(context)

    def _hover(self, context, data, obj):
        # Goes through the same properties and methods as the click, so the
        # preview also honours options kept from the last use
        self.store(data)
        position, snap_kind, snap_index = self._snap_target()
        align_kind = self._frame_source()[0]
        shapes = data['shapes']

        on_surface = self.snap_to == 'SURFACE' and 'S' in self.avail
        label = _element_label('SURFACE' if on_surface else snap_kind,
                               -1 if on_surface else snap_index)
        align_shape = None
        if align_kind != snap_kind and align_kind in shapes:
            align_shape = (align_kind, shapes[align_kind])
        align_index = {'VERT': self.idx_vert, 'EDGE': self.idx_edge,
                       'FACE': self.idx_face}.get(align_kind, -1)
        return {
            'position': position,
            'snap_shape': (snap_kind, shapes[snap_kind]),
            'align_shape': align_shape,
            'rotation': self._build_rotation(),
            'label': f"{label}  |  Align: {_element_label(align_kind, align_index)}",
        }

    def _apply(self, context, data, obj):
        self.store(data)
        self.is_edit = context.mode == 'EDIT_MESH'
        self.obj_name = obj.name if self.is_edit else ""
        return self.execute(context)


class MONDO_OT_set_transform_no_align(_PickTool, bpy.types.Operator):
    """Click to place 3D cursor without changing transform orientation"""
    bl_idname  = "mesh.set_transform_no_align"
    bl_label   = "Set Transform"
    bl_options = {'REGISTER', 'UNDO'}

    _tag = 'no_align'

    def _finished(self, context):
        _ensure_gizmo_visible(context)

    def _hover(self, context, data, obj):
        kind = data['auto_kind']
        return {
            'position': data['pos_auto'],
            'snap_shape': (kind, data['shapes'][kind]),
            'align_shape': None,
            'rotation': None,
            'label': _element_label(kind, data['auto_index']),
        }

    def _apply(self, context, data, obj):
        if context.mode == 'EDIT_MESH':
            _make_active(obj, data['auto_kind'], data['auto_index'])
        context.scene.cursor.location = data['pos_auto']
        context.scene.transform_orientation_slots[0].type = 'LOCAL'
        context.scene.tool_settings.transform_pivot_point = 'CURSOR'
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

_classes = (MONDO_OT_set_transform_align, MONDO_OT_set_transform_no_align)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.mondo_interactive_running = bpy.props.StringProperty(default='')


def unregister():
    PickPreview.stop()
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.WindowManager.mondo_interactive_running
