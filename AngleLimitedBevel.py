import math

import bpy
import bmesh

DIRECTION_ITEMS = [
    ('CONVEX', "Convex", "Bevel edges whose faces fold outward",
     'FULLSCREEN_ENTER', 0),
    ('CONCAVE', "Concave", "Bevel edges whose faces fold inward",
     'FULLSCREEN_EXIT', 1),
]


class MESH_OT_angle_limited_bevel(bpy.types.Operator):
    """Bevel selected edges whose faces meet at more than the angle limit, keeping only convex or concave edges"""
    bl_idname = "mesh.angle_limited_bevel"
    bl_label = "Angle Limited Bevel"
    bl_options = {'REGISTER', 'UNDO'}

    direction: bpy.props.EnumProperty(
        name="Direction",
        items=DIRECTION_ITEMS,
        default='CONVEX'
    )
    angle: bpy.props.FloatProperty(
        name="Angle",
        description="Only bevel edges whose faces meet at more than this angle",
        subtype='ANGLE',
        default=math.radians(45.0),
        min=0.0,
        max=math.pi
    )

    @classmethod
    def poll(cls, context):
        return (context.mode == 'EDIT_MESH'
                and context.active_object is not None
                and context.active_object.type == 'MESH')

    def execute(self, context):
        """Reduce the edge selection to edges matching the angle criteria."""
        me = context.active_object.data
        bm = bmesh.from_edit_mesh(me)
        bm.normal_update()

        want_convex = self.direction == 'CONVEX'
        qualifying = []
        for edge in bm.edges:
            if not edge.select or len(edge.link_faces) != 2:
                continue
            try:
                # Positive when the faces fold outward (convex)
                signed = edge.calc_face_angle_signed()
            except ValueError:
                continue  # degenerate face
            if abs(signed) < self.angle - 1e-6:
                continue
            if (signed > 0.0) != want_convex:
                continue
            qualifying.append(edge)

        if not qualifying:
            self.report({'INFO'},
                        f"No selected {self.direction.lower()} edges over "
                        f"{math.degrees(self.angle):.0f}°.")
            return {'CANCELLED'}

        # Edge select mode: in vertex mode, flushing would re-select any edge
        # whose endpoints touch qualifying edges (e.g. an excluded concave
        # edge between two selected convex ones)
        context.tool_settings.mesh_select_mode = (False, True, False)

        for face in bm.faces:
            face.select = False
        for edge in bm.edges:
            edge.select = False
        for vert in bm.verts:
            vert.select = False
        for edge in qualifying:
            edge.select_set(True)
        bm.select_flush_mode()
        bmesh.update_edit_mesh(me, loop_triangles=False, destructive=False)

        self.report({'INFO'}, f"{len(qualifying)} edge(s) match.")
        return {'FINISHED'}

    def invoke(self, context, event):
        if self.execute(context) == {'CANCELLED'}:
            return {'CANCELLED'}
        # Hand off to Blender's interactive bevel (drag to set width, F9 to
        # adjust) on the filtered selection
        bpy.ops.mesh.bevel('INVOKE_DEFAULT', affect='EDGES')
        return {'FINISHED'}


def register():
    bpy.utils.register_class(MESH_OT_angle_limited_bevel)

    # Scene-level copies of the operator settings, so the panel remembers the
    # last used direction/angle between clicks
    bpy.types.Scene.mondo_bevel_direction = bpy.props.EnumProperty(
        name="Direction",
        items=DIRECTION_ITEMS,
        default='CONVEX'
    )
    bpy.types.Scene.mondo_bevel_angle = bpy.props.FloatProperty(
        name="Angle",
        description="Only bevel edges whose faces meet at more than this angle",
        subtype='ANGLE',
        default=math.radians(45.0),
        min=0.0,
        max=math.pi
    )


def unregister():
    for prop in ("mondo_bevel_direction", "mondo_bevel_angle"):
        if hasattr(bpy.types.Scene, prop):
            delattr(bpy.types.Scene, prop)
    bpy.utils.unregister_class(MESH_OT_angle_limited_bevel)
