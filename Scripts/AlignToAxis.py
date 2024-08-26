import bpy
import bmesh
from mathutils import Vector, Matrix

class AlignFaceToNegativeZ(bpy.types.Operator):
    """Align Selected Face to Negative Z Axis"""
    bl_idname = "object.align_face_to_negative_z"
    bl_label = "Align Face to Negative Z"
    bl_options = {'REGISTER', 'UNDO'}

    apply_to_object: bpy.props.BoolProperty(
        name="Apply to Object",
        description="Apply rotation to the entire object",
        default=False
    )

    @classmethod
    def poll(cls, context):
        return context.object is not None and context.object.type == 'MESH' and context.mode == 'EDIT_MESH'

    def execute(self, context):
        obj = context.active_object
        bm = bmesh.from_edit_mesh(obj.data)

        if not bm.faces.active:
            self.report({'WARNING'}, "No active face selected")
            return {'CANCELLED'}

        face_normal = bm.faces.active.normal
        target_normal = Vector((0, 0, -1))
        rotation_matrix = face_normal.rotation_difference(target_normal).to_matrix().to_4x4()

        if self.apply_to_object:
            obj.matrix_world = obj.matrix_world @ rotation_matrix
        else:
            bmesh.ops.transform(bm, matrix=rotation_matrix, space=obj.matrix_world, verts=bm.verts)

        bmesh.update_edit_mesh(obj.data)
        return {'FINISHED'}

def menu_func(self, context):
    self.layout.operator(AlignFaceToNegativeZ.bl_idname)

def register():
    bpy.utils.register_class(AlignFaceToNegativeZ)
    bpy.types.VIEW3D_MT_edit_mesh.append(menu_func)

def unregister():
    bpy.utils.unregister_class(AlignFaceToNegativeZ)
    bpy.types.VIEW3D_MT_edit_mesh.remove(menu_func)

if __name__ == "__main__":
    register()
