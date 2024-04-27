import bpy
from . import utilities

class RemoveSharpFaceAttributeOperator(bpy.types.Operator):
    """Operator to remove sharp face attribute and add modifiers with adjustable parameters"""
    bl_idname = "object.remove_sharp_face_attribute_add_modifiers"
    bl_label = "Face Weight Normals"
    bl_options = {'REGISTER', 'UNDO'}

    # Properties to adjust the modifiers
    angle: bpy.props.FloatProperty(
        name="Angle",
        description="Angle for smoothing in degrees",
        default=60.0,
        min=0.0,
        max=360.0
    )
    weight: bpy.props.IntProperty(
        name="Weight",
        description="Weight for Weighted Normal",
        default=100,
        min=0,
        max=100
    )
    threshold: bpy.props.FloatProperty(
        name="Threshold",
        description="Threshold for Weighted Normal",
        default=1.00,
        min=0.0,
        max=10.0
    )

    def execute(self, context):
        obj = context.active_object
        utilities.remove_sharp_face_attribute(obj)
        if "Smooth by Angle" not in obj.modifiers:
            utilities.add_modifier_with_node_group(obj)
        obj.modifiers["Smooth by Angle"]["Input_1"] = self.angle * (3.14159 / 180)  # Convert angle to radians

        if "WeightedNormal" not in obj.modifiers:
            utilities.add_weighted_normal_modifier(obj)
        mod = obj.modifiers.get("WeightedNormal", None)
        if mod:
            mod.weight = self.weight
            mod.thresh = self.threshold
        return {'FINISHED'}

class ATTRIBUTE_PT_custom_panel(bpy.types.Panel):
    """Creates a Panel in the 3D View Tool Shelf"""
    bl_label = "Mondo Tools"
    bl_idname = "VIEW3D_PT_custom"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mondo"

    def draw(self, context):
        layout = self.layout
        layout.operator(RemoveSharpFaceAttributeOperator.bl_idname)

def register():
    bpy.utils.register_class(RemoveSharpFaceAttributeOperator)
    bpy.utils.register_class(ATTRIBUTE_PT_custom_panel)

def unregister():
    bpy.utils.unregister_class(RemoveSharpFaceAttributeOperator)
    bpy.utils.unregister_class(ATTRIBUTE_PT_custom_panel)

if __name__ == "__main__":
    register()
