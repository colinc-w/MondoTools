import bpy
import bmesh
from math import radians
from mathutils import Vector, Matrix
from bpy_extras.view3d_utils import region_2d_to_vector_3d, region_2d_to_origin_3d, location_3d_to_region_2d


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

# (space, saved show_gizmo) while a pick tool is armed. Hiding the gizmos
# keeps them from competing with element clicks and signals the armed state.
_gizmo_state = None

_ZERO = (0.0, 0.0, 0.0)


def _arm_tool(context, tag):
    global _gizmo_state
    context.window_manager.mondo_interactive_running = tag
    space = context.space_data
    if _gizmo_state is None:  # switching tools keeps the original saved value
        _gizmo_state = (space, space.show_gizmo)
    space.show_gizmo = False
    context.area.tag_redraw()


def _disarm_tool(context):
    global _gizmo_state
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


def _visible_ray_cast(context, ray_origin, ray_direction):
    """scene.ray_cast that ignores objects hidden in this viewport.

    The scene BVH can include objects the viewport doesn't show — most
    notably everything isolated away by local view (/) — so a straight
    ray_cast can land on an invisible object and swallow the click. Step
    just past any hit whose object isn't visible in this viewport and cast
    again. Returns the same tuple as Scene.ray_cast.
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
                                        viewport=viewport):
            return hit
        origin = location + ray_direction * 1e-4
    return False, Vector(_ZERO), Vector(_ZERO), -1, None, None


def _screen_dist_fn(region, rv3d, mouse_co):
    """Distance in pixels from the click to a world-space point."""
    def screen_dist(world_co):
        s = location_3d_to_region_2d(region, rv3d, world_co)
        if s is None:
            return float('inf')
        return (Vector(mouse_co) - s).length
    return screen_dist


def _candidate_elements(bm, region, rv3d, mouse_co, context, obj=None, hit_face_index=None):
    """Return (verts, edges, faces, hit_location) to search, or None on a miss.

    With x-ray on the whole mesh is fair game. Otherwise a raycast narrows the
    search to the face under the cursor plus its one-ring of neighbours, so
    elements on the far side of the surface can't win.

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
    elif context.space_data.shading.show_xray:
        return bm.verts, bm.edges, bm.faces, None
    else:
        ray_origin = region_2d_to_origin_3d(region, rv3d, mouse_co)
        ray_direction = region_2d_to_vector_3d(region, rv3d, mouse_co)
        result, location, _, face_index, hit_obj, _ = _visible_ray_cast(
            context, ray_origin, ray_direction
        )
        target_obj = obj if obj is not None else context.active_object
        if not result or hit_obj.original != target_obj:
            return None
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
    return verts, edges, adjacent_faces, hit_location


def _pick_nearest(bm, mw, region, rv3d, mouse_co, context, obj=None, hit_face_index=None):
    """Return (nearest_vert, nearest_edge, nearest_face, hit_location) as
    (elem, world_co, screen_dist) triples, or None on a miss. Any of the three
    may be (None, None, inf) when that element type has no candidates."""
    cands = _candidate_elements(bm, region, rv3d, mouse_co, context, obj, hit_face_index)
    if cands is None:
        return None
    verts, edges, faces, hit_location = cands
    dist = _screen_dist_fn(region, rv3d, mouse_co)

    best_v = best_e = best_f = (None, None, float('inf'))
    for v in verts:
        co = mw @ v.co
        d = dist(co)
        if d < best_v[2]:
            best_v = (v, co, d)
    for e in edges:
        co = mw @ ((e.verts[0].co + e.verts[1].co) / 2)
        d = dist(co)
        if d < best_e[2]:
            best_e = (e, co, d)
    for f in faces:
        co = mw @ f.calc_center_median()
        d = dist(co)
        if d < best_f[2]:
            best_f = (f, co, d)

    return best_v, best_e, best_f, hit_location


def _find_best_element(bm, mw, region, rv3d, mouse_co, context, obj=None, hit_face_index=None):
    """Nearest element of any type. Returns (best_elem, best_cursor, best_dist)."""
    picked = _pick_nearest(bm, mw, region, rv3d, mouse_co, context, obj, hit_face_index)
    if picked is None:
        return None, None, float('inf')
    best_v, best_e, best_f, _ = picked
    # Ties favour the more specific element: vert, then edge, then face
    elem, co, dist = min((best_v, best_e, best_f), key=lambda t: t[2])
    return elem, co, dist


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

    if v_elem is not None:
        data['avail'] += 'V'
        data['pos_vert'] = v_co
        data['idx_vert'] = v_elem.index
        data['n_vert'] = (normal_matrix @ v_elem.normal).normalized()
        e = nearest_edge(v_elem.link_edges)
        data['e_vert_near'] = edge_dir(e) if e else None

    if e_elem is not None:
        data['avail'] += 'E'
        data['pos_edge'] = e_co
        data['idx_edge'] = e_elem.index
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
    data['auto_kind'] = winner[1]
    data['pos_auto'] = winner[2]
    data['auto_index'] = winner[3]
    return data


def _gather_object_mode(context, hit_obj, face_index, hit_location, hit_normal,
                        region, rv3d, mouse_co):
    """Click data for an object-mode hit, read off the evaluated mesh."""
    depsgraph = context.evaluated_depsgraph_get()
    eval_obj = hit_obj.evaluated_get(depsgraph)
    temp_mesh = eval_obj.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(temp_mesh)
    bm.normal_update()

    data = _gather_click_data(
        bm, hit_obj.matrix_world, region, rv3d, mouse_co, context,
        hit_face_index=face_index, hit_location=hit_location, hit_normal=hit_normal,
    )

    bm.free()
    eval_obj.to_mesh_clear()
    return data


def _world_anchored_tangent(normal):
    """In-plane projection of world up (world X near vertical normals)."""
    up = Vector((0, 0, 1))
    if abs(normal.dot(up)) > 0.999:
        up = Vector((1, 0, 0))
    return (up - normal * normal.dot(up)).normalized()


def _snap_object_mode(context, hit_obj, face_index, region, rv3d, mouse_co):
    """Nearest vert/edge-mid/face-center on hit_obj at the given face, or None."""
    depsgraph = context.evaluated_depsgraph_get()
    eval_obj = hit_obj.evaluated_get(depsgraph)
    temp_mesh = eval_obj.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(temp_mesh)
    bm.normal_update()

    _, snap_pos, _ = _find_best_element(
        bm, hit_obj.matrix_world, region, rv3d, mouse_co, context,
        hit_face_index=face_index,
    )

    bm.free()
    eval_obj.to_mesh_clear()
    return snap_pos


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class MONDO_OT_set_transform_align(bpy.types.Operator):
    """Click to place 3D cursor and align transform orientation to the surface"""
    bl_idname  = "mesh.set_transform_align"
    bl_label   = "Set + Align Transform"
    bl_options = {'REGISTER', 'UNDO'}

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
                bm = bmesh.from_edit_mesh(obj.data)
                seq = {'VERT': bm.verts, 'EDGE': bm.edges,
                       'FACE': bm.faces}.get(active_kind)
                if seq is not None:
                    seq.ensure_lookup_table()
                    if active_index < len(seq):
                        bm.select_history.clear()
                        bm.select_history.add(seq[active_index])
                        bmesh.update_edit_mesh(obj.data)

        context.scene.cursor.location = position
        context.scene.cursor.rotation_mode = 'QUATERNION'
        context.scene.cursor.rotation_quaternion = self._build_rotation().to_quaternion()
        context.scene.transform_orientation_slots[0].type = 'CURSOR'
        context.scene.tool_settings.transform_pivot_point = 'CURSOR'
        return {'FINISHED'}

    def invoke(self, context, event):
        if context.area.type != 'VIEW_3D':
            self.report({'ERROR'}, "Must be run from a 3D Viewport")
            return {'CANCELLED'}

        # Toggle off if already running
        if context.window_manager.mondo_interactive_running == 'align':
            _disarm_tool(context)
            return {'CANCELLED'}

        self.region = context.region
        self.rv3d = context.space_data.region_3d
        self._finish = None
        _arm_tool(context, 'align')
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        # Exit cleanly if state was cleared externally (e.g. mode change, other
        # tool); the new owner keeps the saved gizmo state
        if context.window_manager.mondo_interactive_running != 'align':
            return {'CANCELLED'}

        # Swallow the release of the click we handled so click/release
        # keymaps (selection, gizmos) never see any part of it
        if (self._finish is not None and event.type == 'LEFTMOUSE'
                and event.value == 'RELEASE'):
            _disarm_tool(context)
            _ensure_gizmo_visible(context)
            return self._finish

        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            # Clicks outside the armed viewport (sidebar, other editors)
            # behave normally so UI stays usable while armed
            if not _event_in_region(self.region, event):
                return {'PASS_THROUGH'}

            mouse_co = (event.mouse_region_x, event.mouse_region_y)
            xray = context.space_data.shading.show_xray
            miss = {'PASS_THROUGH'} if xray else {'RUNNING_MODAL'}

            # The view can be orbited before F9 is pressed, so the view-relative
            # options resolve against the view as it was at click time
            self.view_dir = region_2d_to_vector_3d(self.region, self.rv3d, mouse_co)
            self.view_up = self.rv3d.view_rotation @ Vector((0.0, 1.0, 0.0))

            if context.mode == 'OBJECT':
                ray_origin = region_2d_to_origin_3d(self.region, self.rv3d, mouse_co)
                ray_direction = region_2d_to_vector_3d(self.region, self.rv3d, mouse_co)
                result, location, normal, face_index, hit_obj, _ = _visible_ray_cast(
                    context, ray_origin, ray_direction
                )
                if not result:
                    return miss
                if not event.alt and hit_obj.original not in set(context.selected_objects):
                    return miss
                data = _gather_object_mode(
                    context, hit_obj.original, face_index, location, normal,
                    self.region, self.rv3d, mouse_co,
                )
                if data is None:
                    return miss
                self.store(data)
                # Indices belong to the evaluated mesh, which has no editable
                # elements to make active
                self.idx_vert = self.idx_edge = self.idx_face = -1
                self.auto_index = -1
                self.is_edit = False
                self.obj_name = ""
                self.execute(context)

            elif context.mode == 'EDIT_MESH':
                # Alt: search across all objects currently in edit mode
                objects_to_search = list(context.objects_in_mode) if event.alt else [context.active_object]

                best_dist = float('inf')
                best_data = None
                best_obj = None

                for ob in objects_to_search:
                    if ob is None or ob.type != 'MESH':
                        continue
                    bm = bmesh.from_edit_mesh(ob.data)
                    elem, _, dist = _find_best_element(
                        bm, ob.matrix_world, self.region, self.rv3d, mouse_co, context, obj=ob
                    )
                    if elem is None or dist >= best_dist:
                        continue
                    data = _gather_click_data(
                        bm, ob.matrix_world, self.region, self.rv3d, mouse_co, context, obj=ob
                    )
                    if data is not None:
                        best_dist, best_data, best_obj = dist, data, ob

                if best_data is None:
                    return miss

                self.store(best_data)
                self.obj_name = best_obj.name
                self.is_edit = True
                self.execute(context)

            # Defer FINISHED until the matching release is swallowed
            self._finish = {'FINISHED'}
            return {'RUNNING_MODAL'}

        elif event.type in {'RIGHTMOUSE', 'ESC'}:
            _disarm_tool(context)
            return {'CANCELLED'}

        return {'PASS_THROUGH'}


class MONDO_OT_set_transform_no_align(bpy.types.Operator):
    """Click to place 3D cursor without changing transform orientation"""
    bl_idname  = "mesh.set_transform_no_align"
    bl_label   = "Set Transform"
    bl_options = {'REGISTER', 'UNDO'}

    def invoke(self, context, event):
        if context.area.type != 'VIEW_3D':
            self.report({'ERROR'}, "Must be run from a 3D Viewport")
            return {'CANCELLED'}

        # Toggle off if already running
        if context.window_manager.mondo_interactive_running == 'no_align':
            _disarm_tool(context)
            return {'CANCELLED'}

        self.region = context.region
        self.rv3d = context.space_data.region_3d
        self._finish = None
        _arm_tool(context, 'no_align')
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        # Exit cleanly if state was cleared externally (e.g. mode change, other
        # tool); the new owner keeps the saved gizmo state
        if context.window_manager.mondo_interactive_running != 'no_align':
            return {'CANCELLED'}

        # Swallow the release of the click we handled so click/release
        # keymaps (selection, gizmos) never see any part of it
        if (self._finish is not None and event.type == 'LEFTMOUSE'
                and event.value == 'RELEASE'):
            _disarm_tool(context)
            _ensure_gizmo_visible(context)
            return self._finish

        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            # Clicks outside the armed viewport (sidebar, other editors)
            # behave normally so UI stays usable while armed
            if not _event_in_region(self.region, event):
                return {'PASS_THROUGH'}

            mouse_co = (event.mouse_region_x, event.mouse_region_y)
            xray = context.space_data.shading.show_xray
            miss = {'PASS_THROUGH'} if xray else {'RUNNING_MODAL'}

            if context.mode == 'OBJECT':
                ray_origin = region_2d_to_origin_3d(self.region, self.rv3d, mouse_co)
                ray_direction = region_2d_to_vector_3d(self.region, self.rv3d, mouse_co)
                result, location, normal, face_index, hit_obj, _ = _visible_ray_cast(
                    context, ray_origin, ray_direction
                )
                if not result:
                    return miss
                if not event.alt and hit_obj.original not in set(context.selected_objects):
                    return miss
                snap_pos = _snap_object_mode(
                    context, hit_obj.original, face_index, self.region, self.rv3d, mouse_co
                )
                context.scene.cursor.location = snap_pos if snap_pos is not None else location
                context.scene.transform_orientation_slots[0].type = 'LOCAL'
                context.scene.tool_settings.transform_pivot_point = 'CURSOR'

            elif context.mode == 'EDIT_MESH':
                # Alt: search across all objects currently in edit mode
                objects_to_search = list(context.objects_in_mode) if event.alt else [context.active_object]

                best_dist = float('inf')
                best_elem = None
                best_cursor = None
                best_obj = None

                for ob in objects_to_search:
                    if ob is None or ob.type != 'MESH':
                        continue
                    bm = bmesh.from_edit_mesh(ob.data)
                    elem, cursor, dist = _find_best_element(
                        bm, ob.matrix_world, self.region, self.rv3d, mouse_co, context, obj=ob
                    )
                    if elem is not None and dist < best_dist:
                        best_dist, best_elem, best_cursor, best_obj = dist, elem, cursor, ob

                if best_elem is None:
                    return miss

                bm = bmesh.from_edit_mesh(best_obj.data)
                bm.select_history.clear()
                bm.select_history.add(best_elem)
                context.scene.cursor.location = best_cursor
                bmesh.update_edit_mesh(best_obj.data)
                context.scene.transform_orientation_slots[0].type = 'LOCAL'
                context.scene.tool_settings.transform_pivot_point = 'CURSOR'

            # Defer FINISHED until the matching release is swallowed
            self._finish = {'FINISHED'}
            return {'RUNNING_MODAL'}

        elif event.type in {'RIGHTMOUSE', 'ESC'}:
            _disarm_tool(context)
            return {'CANCELLED'}

        return {'PASS_THROUGH'}


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

_classes = (MONDO_OT_set_transform_align, MONDO_OT_set_transform_no_align)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.mondo_interactive_running = bpy.props.StringProperty(default='')


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.WindowManager.mondo_interactive_running
