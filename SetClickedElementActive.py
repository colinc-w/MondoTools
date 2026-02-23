import bpy
import bmesh
from mathutils import Vector, Matrix
from bpy_extras.view3d_utils import region_2d_to_vector_3d, region_2d_to_origin_3d, location_3d_to_region_2d


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------

def _find_best_element(bm, mw, region, rv3d, mouse_co, context):
    """Raycast + screen-distance picking. Returns (best_elem, best_cursor) or (None, None)."""

    def screen_dist(world_co):
        s = location_3d_to_region_2d(region, rv3d, world_co)
        if s is None:
            return float('inf')
        return (Vector(mouse_co) - s).length

    show_xray = context.space_data.shading.show_xray

    if show_xray:
        verts = bm.verts
        edges = bm.edges
        faces = bm.faces
    else:
        depsgraph = context.evaluated_depsgraph_get()
        ray_origin = region_2d_to_origin_3d(region, rv3d, mouse_co)
        ray_direction = region_2d_to_vector_3d(region, rv3d, mouse_co)
        result, _, _, face_index, hit_obj, _ = context.scene.ray_cast(
            depsgraph, ray_origin, ray_direction
        )
        obj = context.active_object
        if not result or hit_obj.original != obj:
            return None, None
        bm.faces.ensure_lookup_table()
        if face_index < 0 or face_index >= len(bm.faces):
            return None, None
        hit_face = bm.faces[face_index]
        verts = set(hit_face.verts)
        edges = set(hit_face.edges)
        faces = {hit_face}

    best_dist = float('inf')
    best_elem = None
    best_cursor = None

    for v in verts:
        world_co = mw @ v.co
        d = screen_dist(world_co)
        if d < best_dist:
            best_dist, best_elem, best_cursor = d, v, world_co

    for e in edges:
        world_co = mw @ ((e.verts[0].co + e.verts[1].co) / 2)
        d = screen_dist(world_co)
        if d < best_dist:
            best_dist, best_elem, best_cursor = d, e, world_co

    for f in faces:
        world_co = mw @ f.calc_center_median()
        d = screen_dist(world_co)
        if d < best_dist:
            best_dist, best_elem, best_cursor = d, f, world_co

    return best_elem, best_cursor


def _align_cursor_to_element(context, best_elem, mw):
    """Sets cursor rotation quaternion aligned to best_elem and switches orientation to CURSOR."""
    normal_matrix = mw.to_3x3().inverted().transposed()

    if isinstance(best_elem, bmesh.types.BMEdge):
        y_axis = (mw @ best_elem.verts[1].co - mw @ best_elem.verts[0].co).normalized()
        if best_elem.link_faces:
            raw = Vector((0, 0, 0))
            for f in best_elem.link_faces:
                raw += normal_matrix @ f.normal
            normal = raw.normalized()
        else:
            normal = Vector((0, 0, 1))
        x_axis = y_axis.cross(normal).normalized()
        normal = x_axis.cross(y_axis).normalized()  # re-orthogonalise Z
        rot_matrix = Matrix([x_axis, y_axis, normal]).transposed()
    else:
        if isinstance(best_elem, bmesh.types.BMFace):
            normal = (normal_matrix @ best_elem.normal).normalized()
        else:  # BMVert
            normal = (normal_matrix @ best_elem.normal).normalized()
        up = Vector((0, 0, 1))
        if abs(normal.dot(up)) > 0.999:
            up = Vector((1, 0, 0))
        x_axis = up.cross(normal).normalized()
        y_axis = normal.cross(x_axis).normalized()
        rot_matrix = Matrix([x_axis, y_axis, normal]).transposed()

    context.scene.cursor.rotation_mode = 'QUATERNION'
    context.scene.cursor.rotation_quaternion = rot_matrix.to_quaternion()
    context.scene.transform_orientation_slots[0].type = 'CURSOR'


def _place_cursor_object_mode(context, location, normal, align):
    """Place cursor in Object Mode. align=True rotates cursor to surface normal and sets CURSOR orientation."""
    context.scene.cursor.location = location

    if align:
        normal = normal.normalized()
        up = Vector((0, 0, 1))
        if abs(normal.dot(up)) > 0.999:
            up = Vector((1, 0, 0))
        x_axis = up.cross(normal).normalized()
        y_axis = normal.cross(x_axis).normalized()
        rot_matrix = Matrix([x_axis, y_axis, normal]).transposed()
        context.scene.cursor.rotation_mode = 'QUATERNION'
        context.scene.cursor.rotation_quaternion = rot_matrix.to_quaternion()
        context.scene.transform_orientation_slots[0].type = 'CURSOR'
    else:
        context.scene.transform_orientation_slots[0].type = 'LOCAL'

    context.scene.tool_settings.transform_pivot_point = 'CURSOR'


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class MONDO_OT_set_transform_align(bpy.types.Operator):
    """Click to place 3D cursor and align transform orientation to the surface"""
    bl_idname  = "mesh.set_transform_align"
    bl_label   = "Set + Align Transform"
    bl_options = {'REGISTER', 'UNDO'}

    def invoke(self, context, event):
        if context.area.type != 'VIEW_3D':
            self.report({'ERROR'}, "Must be run from a 3D Viewport")
            return {'CANCELLED'}

        self.region = context.region
        self.rv3d = context.space_data.region_3d
        context.window_manager.mondo_interactive_running = 'align'
        context.area.tag_redraw()
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            mouse_co = (event.mouse_region_x, event.mouse_region_y)

            if context.mode == 'OBJECT':
                ray_origin = region_2d_to_origin_3d(self.region, self.rv3d, mouse_co)
                ray_direction = region_2d_to_vector_3d(self.region, self.rv3d, mouse_co)
                depsgraph = context.evaluated_depsgraph_get()
                result, location, normal, _, _, _ = context.scene.ray_cast(
                    depsgraph, ray_origin, ray_direction
                )
                if not result:
                    return {'CANCELLED'}
                _place_cursor_object_mode(context, location, normal, align=True)

            elif context.mode == 'EDIT_MESH':
                obj = context.active_object
                if obj is None or obj.type != 'MESH':
                    return {'CANCELLED'}
                bm = bmesh.from_edit_mesh(obj.data)
                mw = obj.matrix_world
                best_elem, best_cursor = _find_best_element(
                    bm, mw, self.region, self.rv3d, mouse_co, context
                )
                if best_elem is None:
                    return {'CANCELLED'}
                bm.select_history.clear()
                bm.select_history.add(best_elem)
                context.scene.cursor.location = best_cursor
                bmesh.update_edit_mesh(obj.data)
                _align_cursor_to_element(context, best_elem, mw)
                context.scene.tool_settings.transform_pivot_point = 'CURSOR'

            context.window_manager.mondo_interactive_running = ''
            if context.area:
                context.area.tag_redraw()
            return {'FINISHED'}

        elif event.type in {'RIGHTMOUSE', 'ESC'}:
            context.window_manager.mondo_interactive_running = ''
            if context.area:
                context.area.tag_redraw()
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

        self.region = context.region
        self.rv3d = context.space_data.region_3d
        context.window_manager.mondo_interactive_running = 'no_align'
        context.area.tag_redraw()
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            mouse_co = (event.mouse_region_x, event.mouse_region_y)

            if context.mode == 'OBJECT':
                ray_origin = region_2d_to_origin_3d(self.region, self.rv3d, mouse_co)
                ray_direction = region_2d_to_vector_3d(self.region, self.rv3d, mouse_co)
                depsgraph = context.evaluated_depsgraph_get()
                result, location, normal, _, _, _ = context.scene.ray_cast(
                    depsgraph, ray_origin, ray_direction
                )
                if not result:
                    return {'CANCELLED'}
                _place_cursor_object_mode(context, location, normal, align=False)

            elif context.mode == 'EDIT_MESH':
                obj = context.active_object
                if obj is None or obj.type != 'MESH':
                    return {'CANCELLED'}
                bm = bmesh.from_edit_mesh(obj.data)
                mw = obj.matrix_world
                best_elem, best_cursor = _find_best_element(
                    bm, mw, self.region, self.rv3d, mouse_co, context
                )
                if best_elem is None:
                    return {'CANCELLED'}
                bm.select_history.clear()
                bm.select_history.add(best_elem)
                context.scene.cursor.location = best_cursor
                bmesh.update_edit_mesh(obj.data)
                # No alignment — just set LOCAL orientation
                context.scene.transform_orientation_slots[0].type = 'LOCAL'
                context.scene.tool_settings.transform_pivot_point = 'CURSOR'

            context.window_manager.mondo_interactive_running = ''
            if context.area:
                context.area.tag_redraw()
            return {'FINISHED'}

        elif event.type in {'RIGHTMOUSE', 'ESC'}:
            context.window_manager.mondo_interactive_running = ''
            if context.area:
                context.area.tag_redraw()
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
