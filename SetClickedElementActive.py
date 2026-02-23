import bpy
import bmesh
from mathutils import Vector, Matrix
from bpy_extras.view3d_utils import region_2d_to_vector_3d, region_2d_to_origin_3d, location_3d_to_region_2d


class MONDO_OT_set_transform_interactively(bpy.types.Operator):
    """Click to place 3D cursor on surface and optionally align transform orientation"""
    bl_idname = "mondo.set_transform_interactively"
    bl_label = "Set Transform Interactively"
    bl_options = {'REGISTER', 'UNDO'}

    align_orientation: bpy.props.BoolProperty(
        name="Align Orientation",
        description="Align transform orientation to the clicked surface normal (Object Mode) or active element (Edit Mode)",
        default=True,
    )

    def invoke(self, context, event):
        if context.area.type != 'VIEW_3D':
            self.report({'ERROR'}, "Must be run from a 3D Viewport")
            return {'CANCELLED'}

        self.region = context.region
        self.rv3d = context.space_data.region_3d
        context.window_manager.mondo_interactive_running = 'align' if self.align_orientation else 'no_align'
        context.area.tag_redraw()
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            mouse_co = (event.mouse_region_x, event.mouse_region_y)
            ray_origin = region_2d_to_origin_3d(self.region, self.rv3d, mouse_co)
            ray_direction = region_2d_to_vector_3d(self.region, self.rv3d, mouse_co)

            depsgraph = context.evaluated_depsgraph_get()
            result, location, normal, face_index, hit_obj, matrix = context.scene.ray_cast(
                depsgraph, ray_origin, ray_direction
            )

            if context.mode == 'OBJECT':
                if not result:
                    return {'CANCELLED'}
                self._apply_object_mode(context, location, normal)
            elif context.mode == 'EDIT_MESH':
                self._apply_edit_mode(context, mouse_co)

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

    def _apply_object_mode(self, context, location, normal):
        context.scene.cursor.location = location

        if self.align_orientation:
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

    def _apply_edit_mode(self, context, mouse_co):
        obj = context.active_object
        if obj is None or obj.type != 'MESH':
            return

        bm = bmesh.from_edit_mesh(obj.data)
        region = self.region
        rv3d = self.rv3d
        mw = obj.matrix_world
        show_xray = context.space_data.shading.show_xray

        def screen_dist(world_co):
            s = location_3d_to_region_2d(region, rv3d, world_co)
            if s is None:
                return float('inf')
            return (Vector(mouse_co) - s).length

        if show_xray:
            verts = bm.verts
            edges = bm.edges
            faces = bm.faces
        else:
            # Raycast once to find the visible surface, then restrict candidates
            # to the hit face and its immediate edge-adjacent neighbours.
            depsgraph = context.evaluated_depsgraph_get()
            ray_origin = region_2d_to_origin_3d(region, rv3d, mouse_co)
            ray_direction = region_2d_to_vector_3d(region, rv3d, mouse_co)
            result, _, _, face_index, hit_obj, _ = context.scene.ray_cast(
                depsgraph, ray_origin, ray_direction
            )
            if not result or hit_obj.original != obj:
                return
            bm.faces.ensure_lookup_table()
            if face_index < 0 or face_index >= len(bm.faces):
                return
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

        if best_elem is None:
            return

        bm.select_history.clear()
        bm.select_history.add(best_elem)
        context.scene.cursor.location = best_cursor

        bmesh.update_edit_mesh(obj.data)

        if self.align_orientation:
            normal_matrix = mw.to_3x3().inverted().transposed()
            if isinstance(best_elem, bmesh.types.BMEdge):
                # Y along edge; Z from averaged adjacent face normals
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
        else:
            context.scene.transform_orientation_slots[0].type = 'LOCAL'

        context.scene.tool_settings.transform_pivot_point = 'CURSOR'


addon_keymaps = []


def register():
    bpy.utils.register_class(MONDO_OT_set_transform_interactively)
    bpy.types.WindowManager.mondo_interactive_running = bpy.props.StringProperty(default='')
    wm = bpy.context.window_manager
    kc = wm.keyconfigs.addon
    if not kc:
        return
    km = kc.keymaps.new(name='3D View', space_type='VIEW_3D')
    kmi_align = km.keymap_items.new(
        'mondo.set_transform_interactively', type='Q', value='PRESS', shift=True
    )
    kmi_align.properties.align_orientation = True
    kmi_no_align = km.keymap_items.new(
        'mondo.set_transform_interactively', type='Q', value='PRESS', alt=True
    )
    kmi_no_align.properties.align_orientation = False
    addon_keymaps.append(km)


def unregister():
    bpy.utils.unregister_class(MONDO_OT_set_transform_interactively)
    del bpy.types.WindowManager.mondo_interactive_running
    for km in addon_keymaps:
        if km in bpy.context.window_manager.keyconfigs.addon.keymaps:
            bpy.context.window_manager.keyconfigs.addon.keymaps.remove(km)
    addon_keymaps.clear()
