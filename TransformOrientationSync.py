import bpy


def sync_transform_orientations(scene, depsgraph=None):
    """Mirror the transform orientation in slot 0 onto slot 1.

    Runs after every depsgraph update, so it only writes when the slots
    actually differ (a write here would itself trigger another update).
    """
    slots = scene.transform_orientation_slots
    if len(slots) < 2:
        return

    slot_0, slot_1 = slots[0], slots[1]
    if slot_1.type != slot_0.type:
        slot_1.type = slot_0.type
    if slot_0.custom_orientation and slot_1.custom_orientation != slot_0.custom_orientation:
        slot_1.custom_orientation = slot_0.custom_orientation


# Handlers are cleared when a new .blend is loaded, so re-add ours afterwards.
# @persistent keeps this function itself alive across file loads.
@bpy.app.handlers.persistent
def load_post_handler(dummy):
    if sync_transform_orientations not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(sync_transform_orientations)


def register():
    if sync_transform_orientations not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(sync_transform_orientations)
    if load_post_handler not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(load_post_handler)


def unregister():
    if sync_transform_orientations in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(sync_transform_orientations)
    if load_post_handler in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(load_post_handler)
