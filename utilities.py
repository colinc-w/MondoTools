import bpy
import bmesh
from mathutils import Vector

def remove_sharp_face_attribute(obj):
    if obj and obj.type == 'MESH' and "sharp_face" in obj.data.attributes:
        obj.data.attributes.remove(obj.data.attributes["sharp_face"])
        print("Attribute 'sharp_face' removed.")
    else:
        print("No 'sharp_face' attribute found.")

def add_modifier_with_node_group(obj):
    if "Smooth by Angle" in obj.modifiers:
        print("Modifier 'Smooth by Angle' already exists.")
        return
    bpy.ops.object.modifier_add_node_group(
        asset_library_type='ESSENTIALS',
        asset_library_identifier="",
        relative_asset_identifier="geometry_nodes\\smooth_by_angle.blend\\NodeTree\\Smooth by Angle"
    )
    if "Smooth by Angle" in obj.modifiers:
        obj.modifiers["Smooth by Angle"]["Input_1"] = 1.13446  # Assuming radians; adjust if needed.
        print("Modifier 'Smooth by Angle' added and configured.")
    else:
        print("Failed to add 'Smooth by Angle' modifier.")

def add_weighted_normal_modifier(obj):
    if "WeightedNormal" in obj.modifiers:
        print("Weighted Normal modifier already exists.")
        return
    bpy.ops.object.modifier_add(type='WEIGHTED_NORMAL')
    if "WeightedNormal" in obj.modifiers:
        mod = obj.modifiers["WeightedNormal"]
        mod.weight = 100
        mod.keep_sharp = True
        mod.use_face_influence = True
        print("Weighted Normal modifier added and configured.")
    else:
        print("Failed to add Weighted Normal modifier.")

def set_origin(context, location):
    """Set the origin of the active object to the specified location."""
    obj = context.object
    if obj is None:
        return {'CANCELLED'}

    # Store current mode and switch to object mode if necessary
    current_mode = obj.mode
    if current_mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    
    # Set the 3D cursor to the desired location
    context.scene.cursor.location = location
    
    # Set object origin to 3D cursor
    bpy.ops.object.origin_set(type='ORIGIN_CURSOR', center='MEDIAN')
    
    # Restore previous mode
    if current_mode != 'OBJECT':
        bpy.ops.object.mode_set(mode=current_mode)

    return {'FINISHED'}

def calculate_bounds_and_center(obj):
    """Calculate and return the min and max bounds and center of the object."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)  # Apply the object's transformation matrix

    bounds_min = [float('inf'), float('inf'), float('inf')]
    bounds_max = [-float('inf'), -float('inf'), -float('inf')]
    
    for v in bm.verts:
        for i in range(3):
            bounds_min[i] = min(bounds_min[i], v.co[i])
            bounds_max[i] = max(bounds_max[i], v.co[i])
    
    # Calculate center
    center = [(bounds_max[i] + bounds_min[i]) / 2 for i in range(3)]

    bm.free()
    return bounds_min, bounds_max, center

def set_origin_to_selection(context):
    obj = context.object
    if obj.mode != 'EDIT':
        return {'CANCELLED'}

    # Get the active mesh
    mesh = bmesh.from_edit_mesh(obj.data)
    selected_verts = [v.co for v in mesh.verts if v.select]

    if not selected_verts:
        return {'CANCELLED'}

    # Calculate the median point of selected vertices
    median = [sum(axis) / len(selected_verts) for axis in zip(*selected_verts)]
    
    # Convert local to world coordinates
    median_world = obj.matrix_world @ Vector(median)

    # Set the origin to this median point
    set_origin(context, median_world)
    
    # Return to Edit Mode
    bpy.ops.object.mode_set(mode='EDIT')

    return {'FINISHED'}
