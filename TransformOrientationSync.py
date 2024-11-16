import bpy

class TransformOrientationSync:
    @staticmethod
    def sync_transform_orientations(scene):
        # Ensure we have at least two custom orientations
        if len(bpy.context.scene.transform_orientation_slots) < 2:
            print("Error: Not enough transform orientation slots in this scene.")
            return

        # Get the transform orientation in slot 0 and slot 1
        slot_0 = bpy.context.scene.transform_orientation_slots[0]
        slot_1 = bpy.context.scene.transform_orientation_slots[1]

        # Copy transform orientation from slot 0 to slot 1
        slot_1.type = slot_0.type
        if slot_0.custom_orientation:
            slot_1.custom_orientation = slot_0.custom_orientation

def register():
    if TransformOrientationSync.sync_transform_orientations not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(TransformOrientationSync.sync_transform_orientations)
        print("TransformOrientationSync: Handler registered.")

def unregister():
    if TransformOrientationSync.sync_transform_orientations in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(TransformOrientationSync.sync_transform_orientations)
        print("TransformOrientationSync: Handler unregistered.")

# Handler for loading a new file to re-register
@bpy.app.handlers.persistent
def load_post_handler(dummy):
    unregister()
    register()
    print("TransformOrientationSync: Re-registered handler after loading new file.")

# Register the handler
register()

# Register the handler for new file loads
bpy.app.handlers.load_post.append(load_post_handler)

# To unregister, call unregister()
