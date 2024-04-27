import bpy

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
