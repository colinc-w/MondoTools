import bpy
from . import utilities

class RemoveSharpFaceAttributeOperator(bpy.types.Operator):
    """Remove Sharp Face Attribute and Add Modifiers"""
    bl_idname = "object.remove_sharp_face_attribute_add_modifiers"
    bl_label = "Face Weight Normals"
    bl_options = {'REGISTER', 'UNDO'}
    
    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == 'MESH'
    
    def execute(self, context):
        # Manually push an undo state before making changes
        bpy.ops.ed.undo_push(message="Start Operation")

        utilities.remove_sharp_face_attribute(context.object)
        utilities.add_modifier_with_node_group(context.object)
        utilities.add_weighted_normal_modifier(context.object)

        # Optionally, push another state after execution if needed
        bpy.ops.ed.undo_push(message="Apply Modifiers")

        return {'FINISHED'}

class ATTRIBUTE_PT_custom_panel(bpy.types.Panel):
    """Creates a Panel in the 3D View Tool Shelf"""
    bl_label = "Mondo Tools"  # This is the title of the panel
    bl_idname = "VIEW3D_PT_custom"  # Unique identifier for Blender to track
    bl_space_type = 'VIEW_3D'  # Define the space where the panel is located
    bl_region_type = 'UI'  # Define the region within the space
    bl_category = "Mondo"  # Name of the tab under which the panel appears

    def draw(self, context):
        layout = self.layout
        row = layout.row()
        row.operator("object.remove_sharp_face_attribute_add_modifiers")

def register():
    bpy.utils.register_class(RemoveSharpFaceAttributeOperator)
    bpy.utils.register_class(ATTRIBUTE_PT_custom_panel)

def unregister():
    bpy.utils.unregister_class(RemoveSharpFaceAttributeOperator)
    bpy.utils.unregister_class(ATTRIBUTE_PT_custom_panel)
