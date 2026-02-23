import bpy
from . import utilities
from .utilities import calculate_bounds_and_center, set_origin, set_origin_to_selection
from .MeshCopyAndPaste import MESH_OT_copy_selected, MESH_OT_paste_selected
import importlib

importlib.reload(utilities)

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
        
        layout.operator(RemoveSharpFaceAttributeOperator.bl_idname, icon='MOD_NORMALEDIT')
        layout.operator("object.rename_with_child", icon='FONT_DATA')

        layout.separator(factor=1)
        
        if obj and obj.type == 'MESH':
            bounds_min, bounds_max, center = utilities.calculate_bounds_and_center(obj)
            
            layout.label(text="Set Object Origin:", icon='OBJECT_ORIGIN')
            
            col = layout.column(align=True)
            
            # Top row
            row = col.row(align=True)
            max_xz_op = row.operator("object.set_origin", text="Max XZ")
            max_xz_op.location = (bounds_max[0], obj.location.y, bounds_max[2])
            max_xz_op.axis = 'XZ'
            
            max_z_op = row.operator("object.set_origin", text="Max Z")
            max_z_op.location = (center[0], obj.location.y, bounds_max[2])
            max_z_op.axis = 'Z'
            
            min_xz_op = row.operator("object.set_origin", text="Min XZ")
            min_xz_op.location = (bounds_min[0], obj.location.y, bounds_max[2])
            min_xz_op.axis = 'XZ'
            
            # Middle row
            row = col.row(align=True)
            max_x_op = row.operator("object.set_origin", text="Max X")
            max_x_op.location = (bounds_max[0], obj.location.y, center[2])
            max_x_op.axis = 'X'
            
            center_op = row.operator("object.set_origin", text="Center")
            center_op.location = center
            center_op.axis = 'ALL'
            
            min_x_op = row.operator("object.set_origin", text="Min X")
            min_x_op.location = (bounds_min[0], obj.location.y, center[2])
            min_x_op.axis = 'X'
            
             # Bottom row
            row = col.row(align=True)
            max_xz_op = row.operator("object.set_origin", text="Max X-Z")
            max_xz_op.location = (bounds_max[0], obj.location.y, bounds_min[2])
            max_xz_op.axis = 'XZ'
            
            min_z_op = row.operator("object.set_origin", text="Min Z")
            min_z_op.location = (center[0], obj.location.y, bounds_min[2])
            min_z_op.axis = 'Z'
            
            min_xz_op = row.operator("object.set_origin", text="Min X-Z")
            min_xz_op.location = (bounds_min[0], obj.location.y, bounds_min[2])
            min_xz_op.axis = 'XZ'
            
            # Separator before adding Copy and Paste buttons
            col.separator(factor=1.5)
            
            # Separate row for Y-axis controls
            row = col.row(align=True)
            min_y_op = row.operator("object.set_origin", text="Min Y")
            min_y_op.location = (obj.location.x, bounds_min[1], obj.location.z)
            min_y_op.axis = 'Y'
            
            center_y_op = row.operator("object.set_origin", text="Center Y")
            center_y_op.location = (obj.location.x, center[1], obj.location.z)
            center_y_op.axis = 'Y'
            
            max_y_op = row.operator("object.set_origin", text="Max Y")
            max_y_op.location = (obj.location.x, bounds_max[1], obj.location.z)
            max_y_op.axis = 'Y'
            
            col.separator(factor=2.0)
            row = col.row(align=True)
            row.operator("object.set_origin_to_selection", text="Origin to Selected")
            
            col.separator(factor=1.0)
            row = col.row(align=True)
            row.operator("object.origin_to_world_zero", text="Origin to World Zero")
            
            # Separator before adding Copy and Paste buttons
            col.separator(factor=2.0)

            # Row for Copy and Paste buttons
            row = col.row(align=True)
            row.operator("mesh.copy_selected", text="Copy Mesh", icon='COPYDOWN')
            row.operator("mesh.paste_selected", text="Paste Mesh", icon='PASTEDOWN')
            
            col.separator(factor=1.5)
            wm = context.window_manager
            row = col.row(align=True)
            op = row.operator("mondo.set_transform_interactively", text="Set + Align Transform",
                              icon='ORIENTATION_NORMAL', depress=(wm.mondo_interactive_running == 'align'))
            op.align_orientation = True
            op2 = row.operator("mondo.set_transform_interactively", text="Set Transform",
                               icon='ORIENTATION_LOCAL', depress=(wm.mondo_interactive_running == 'no_align'))
            op2.align_orientation = False
            
        else:
            layout.label(text="Select a mesh object.")

class RemoveSharpFaceAttributeOperator(bpy.types.Operator):
    """Apply face weighted normals and auto smoothing, preserving hard edges"""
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
    """Click to set object origin along given axis, hold Alt and click to also zero out position"""
    bl_idname = "object.set_origin"
    bl_label = "Set Origin"
    bl_options = {'REGISTER', 'UNDO'}

    location: bpy.props.FloatVectorProperty(size=3)
    axis: bpy.props.StringProperty(default="")  # Axis to zero out on Alt-click ("X", "Y", "Z", "XZ", or "ALL")

    def invoke(self, context, event):
        # Check if Alt key is pressed
        if event.alt:
            # Set origin to the specified location
            set_origin(context, self.location)
            
            # Zero out the position based on the axis specified
            for obj in context.selected_objects:
                if self.axis == 'X':
                    obj.location.x = 0
                elif self.axis == 'Y':
                    obj.location.y = 0
                elif self.axis == 'Z':
                    obj.location.z = 0
                elif self.axis == 'XZ':
                    obj.location.x = 0
                    obj.location.z = 0
                elif self.axis == 'ALL':
                    obj.location = (0, 0, 0)
                    
            return {'FINISHED'}
        else:
            # Regular click, just set the origin
            return self.execute(context)

    def execute(self, context):
        # Set origin to the specified location
        set_origin(context, self.location)
        return {'FINISHED'}
    
class OBJECT_OT_SetOriginToSelection(bpy.types.Operator):
    """Set object origin to selected geometry in Edit Mode"""
    bl_idname = "object.set_origin_to_selection"
    bl_label = "Origin to Selection"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        return set_origin_to_selection(context)
        
class OBJECT_OT_OriginToWorldZero(bpy.types.Operator):
    """Set object origin to world zero (0, 0, 0)"""
    bl_idname = "object.origin_to_world_zero"
    bl_label = "Origin to World Zero"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        obj = context.active_object
        if obj:
            obj.location = (0, 0, 0)
            bpy.ops.object.origin_set(type='ORIGIN_GEOMETRY', center='BOUNDS')
        return {'FINISHED'}


class OBJECT_OT_rename_with_child(bpy.types.Operator):
    """Rename the active object, its data block, and optionally its first child mesh"""
    bl_idname = "object.rename_with_child"
    bl_label = "Rename Object & Mesh"
    bl_options = {'REGISTER', 'UNDO'}

    new_name: bpy.props.StringProperty(name="New Name", default="")

    def invoke(self, context, event):
        obj = context.active_object
        if obj:
            self.new_name = obj.name
        return context.window_manager.invoke_props_dialog(self, width=300)

    def draw(self, context):
        layout = self.layout
        layout.activate_init = True
        layout.prop(self, "new_name", text="Name")

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({'WARNING'}, "No active object selected.")
            return {'CANCELLED'}

        obj.name = self.new_name
        if obj.data:
            obj.data.name = self.new_name

        for child in obj.children:
            if child.type == 'MESH':
                child.name = self.new_name
                if child.data:
                    child.data.name = self.new_name
                break

        return {'FINISHED'}


def register():
    classes = [
        RemoveSharpFaceAttributeOperator,
        ATTRIBUTE_PT_custom_panel,
        OBJECT_OT_SetOrigin,
        OBJECT_OT_SetOriginToSelection,
        OBJECT_OT_OriginToWorldZero,
        OBJECT_OT_rename_with_child,
        MESH_OT_copy_selected,
        MESH_OT_paste_selected,
    ]

    for cls in classes:
        bpy.utils.register_class(cls)

def unregister():
    classes = [
        RemoveSharpFaceAttributeOperator,
        ATTRIBUTE_PT_custom_panel,
        OBJECT_OT_SetOrigin,
        OBJECT_OT_SetOriginToSelection,
        OBJECT_OT_OriginToWorldZero,
        OBJECT_OT_rename_with_child,
        MESH_OT_copy_selected,
        MESH_OT_paste_selected,
    ]

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    try:
        unregister()
    except Exception as e:
        print(f"Unregister error: {e}")

    register()
