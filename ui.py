import bpy
from . import utilities
from .utilities import calculate_bounds_and_center, set_origin, set_origin_to_selection
from .MeshCopyAndPaste import MESH_OT_copy_selected, MESH_OT_paste_selected

class ATTRIBUTE_PT_custom_panel(bpy.types.Panel):
    """Creates a Panel in the 3D View Tool Shelf"""
    bl_label = "Mondo Tools"
    bl_idname = "VIEW3D_PT_custom"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mondo"

    def draw(self, context):
        layout = self.layout
        obj = context.object
        
        if obj and obj.type == 'MESH':
            bounds_min, bounds_max, center = utilities.calculate_bounds_and_center(obj)
            
            layout.label(text="Set Object Origin:", icon='OBJECT_ORIGIN')
            
            col = layout.column(align=True)
            
            # Top row
            row = col.row(align=True)
            row.operator("object.set_origin", text="Max XZ").location = (bounds_max[0], obj.location.y, bounds_max[2])
            row.operator("object.set_origin", text="Max Z").location = (center[0], obj.location.y, bounds_max[2])
            row.operator("object.set_origin", text="Min XZ").location = (bounds_min[0], obj.location.y, bounds_max[2])
            
            # Middle row
            row = col.row(align=True)
            row.operator("object.set_origin", text="Max X").location = (bounds_max[0], obj.location.y, center[2])
            row.operator("object.set_origin", text="Center").location = center
            row.operator("object.set_origin", text="Min X").location = (bounds_min[0], obj.location.y, center[2])
            
            # Bottom row
            row = col.row(align=True)
            row.operator("object.set_origin", text="Max X-Z").location = (bounds_max[0], obj.location.y, bounds_min[2])
            row.operator("object.set_origin", text="Min Z").location = (center[0], obj.location.y, bounds_min[2])
            row.operator("object.set_origin", text="Min X-Z").location = (bounds_min[0], obj.location.y, bounds_min[2])
            
            # Separate Y-axis controls
            col.separator(factor=2.0)
            row = col.row(align=True)
            row.operator("object.set_origin", text="Min Y").location = (obj.location.x, bounds_min[1], obj.location.z)
            row.operator("object.set_origin", text="Center Y").location = (obj.location.x, center[1], obj.location.z)
            row.operator("object.set_origin", text="Max Y").location = (obj.location.x, bounds_max[1], obj.location.z)
            
            col.separator(factor=2.0)
            row = col.row(align=True)
            row.operator("object.set_origin_to_selection", text="Origin to Selected")
            
            # Separator before adding Copy and Paste buttons
            col.separator(factor=2.0)

            # Row for Copy and Paste buttons
            row = col.row(align=True)
            row.operator("mesh.copy_selected", text="Copy Mesh", icon='COPYDOWN')
            row.operator("mesh.paste_selected", text="Paste Mesh", icon='PASTEDOWN')
            
        else:
            layout.label(text="Select a mesh object.")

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

class OBJECT_OT_SetOrigin(bpy.types.Operator):
    """Operator to set the origin to a specified location, with Alt-click also zeroing out the Z position"""
    bl_idname = "object.set_origin"
    bl_label = "Set Origin"
    bl_options = {'REGISTER', 'UNDO'}

    location: bpy.props.FloatVectorProperty(size=3)

    def invoke(self, context, event):
        # Check if Alt key is pressed
        if event.alt:
            # Set origin to the specified location
            set_origin(context, self.location)
            # Set Z position to 0
            for obj in context.selected_objects:
                obj.location.z = 0
            return {'FINISHED'}
        else:
            # Regular click, just set the origin
            return self.execute(context)

    def execute(self, context):
        # Set origin to the specified location
        set_origin(context, self.location)
        return {'FINISHED'}
    
class OBJECT_OT_SetOriginToSelection(bpy.types.Operator):
    """Operator to set the origin to the selection"""
    bl_idname = "object.set_origin_to_selection"
    bl_label = "Origin to Selection"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        return set_origin_to_selection(context)


def register():
    bpy.utils.register_class(RemoveSharpFaceAttributeOperator)
    bpy.utils.register_class(ATTRIBUTE_PT_custom_panel)
    bpy.utils.register_class(OBJECT_OT_SetOrigin)
    bpy.utils.register_class(OBJECT_OT_SetOriginToSelection)
    bpy.utils.register_class(MESH_OT_copy_selected)
    bpy.utils.register_class(MESH_OT_paste_selected)

def unregister():
    bpy.utils.unregister_class(RemoveSharpFaceAttributeOperator)
    bpy.utils.unregister_class(ATTRIBUTE_PT_custom_panel)
    bpy.utils.unregister_class(OBJECT_OT_SetOrigin)
    bpy.utils.unregister_class(OBJECT_OT_SetOriginToSelection)
    bpy.utils.unregister_class(MESH_OT_copy_selected)
    bpy.utils.unregister_class(MESH_OT_paste_selected)

if __name__ == "__main__":
    register()
