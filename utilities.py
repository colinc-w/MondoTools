import bpy
import bmesh
from mathutils import Vector


def set_gn_socket(mod, socket_name, value):
    """Set a geometry-node modifier input by socket name.

    The socket identifier is looked up in node_group.interface (Blender 4.2+),
    then the value is written via whichever API this Blender supports:
    - 5.2+: sockets are RNA properties — mod.properties.inputs.<id>.value
    - 4.2–5.1: sockets are ID properties — mod[identifier] = value
    - older: legacy "Input_1" style key
    Returns True if the value was set.
    """
    if mod is None or mod.node_group is None:
        return False
    identifier = None
    if hasattr(mod.node_group, 'interface'):
        for item in mod.node_group.interface.items_tree:
            if (getattr(item, 'item_type', None) == 'SOCKET'
                    and getattr(item, 'in_out', None) == 'INPUT'
                    and item.name == socket_name):
                identifier = item.identifier
                break
    if identifier is not None:
        # Blender 5.2+ path
        inputs = getattr(getattr(mod, 'properties', None), 'inputs', None)
        if inputs is not None:
            socket = getattr(inputs, identifier, None)
            if socket is not None:
                socket.value = value
                return True
        # Blender 4.2–5.1 path
        try:
            mod[identifier] = value
            return True
        except TypeError:
            pass
    # Legacy fallback (Blender 4.1 and earlier)
    try:
        mod["Input_1"] = value
        return True
    except Exception:
        pass
    return False

def remove_sharp_face_attribute(obj):
    if obj and obj.type == 'MESH' and "sharp_face" in obj.data.attributes:
        obj.data.attributes.remove(obj.data.attributes["sharp_face"])
        print("Attribute 'sharp_face' removed.")
    else:
        print("No 'sharp_face' attribute found.")

def set_origin(context, location):
    """Set the origin of the active object to the specified location."""
    obj = context.object
    if obj is None:
        return {'CANCELLED'}

    # Store current mode and switch to object mode if necessary
    current_mode = obj.mode
    if current_mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    # origin_set only works through the 3D cursor, so move it there and
    # restore it afterwards — the user's cursor placement should survive
    cursor = context.scene.cursor
    saved_cursor_location = cursor.location.copy()

    cursor.location = location
    bpy.ops.object.origin_set(type='ORIGIN_CURSOR', center='MEDIAN')
    cursor.location = saved_cursor_location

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
    if obj is None or obj.mode != 'EDIT':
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
