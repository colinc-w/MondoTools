import bpy

# Synchronization Preferences and Logic
class TransformOrientationSyncPreferences(bpy.types.AddonPreferences):
    bl_idname = __name__.split(".")[0]

    enable_sync: bpy.props.BoolProperty(
        name="Enable Transform Orientation Sync",
        description="Enable or disable synchronization of transform orientation between slots.",
        default=True
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "enable_sync")


# Update callback for the custom proxy property
def update_slot_0_type(self, context):
    addon_prefs = bpy.context.preferences.addons[__name__.split(".")[0]].preferences
    if addon_prefs.enable_sync:
        # Synchronize slot 1 with slot 0
        slot_0_type = self.slot_0_proxy
        context.scene.transform_orientation_slots[1].type = slot_0_type


# Function to initialize the proxy property
def init_proxy_property():
    if not hasattr(bpy.types.Scene, "slot_0_proxy"):
        bpy.types.Scene.slot_0_proxy = bpy.props.EnumProperty(
            name="Slot 0 Proxy",
            description="Proxy for monitoring changes to Slot 0 type",
            items=[
                ('GLOBAL', "Global", ""),
                ('LOCAL', "Local", ""),
                ('NORMAL', "Normal", ""),
                ('GIMBAL', "Gimbal", ""),
                ('VIEW', "View", ""),
                ('CURSOR', "Cursor", ""),
            ],
            update=update_slot_0_type
        )


# Function to initialize the proxy property for existing scenes
def initialize_proxy_for_existing_scenes():
    for scene in bpy.data.scenes:
        if not hasattr(scene, "slot_0_proxy") or scene.slot_0_proxy != scene.transform_orientation_slots[0].type:
            scene.slot_0_proxy = scene.transform_orientation_slots[0].type


# Function to synchronize the proxy with the real property
def sync_proxy_with_slot_0(scene, depsgraph):
    slot_0_type = scene.transform_orientation_slots[0].type
    if hasattr(scene, "slot_0_proxy") and scene.slot_0_proxy != slot_0_type:
        scene.slot_0_proxy = slot_0_type


# Operator to toggle the sync functionality
class ToggleSyncOperator(bpy.types.Operator):
    bl_idname = "scene.toggle_transform_sync"
    bl_label = "Toggle Transform Sync"

    def execute(self, context):
        addon_prefs = context.preferences.addons[__name__.split(".")[0]].preferences

        if addon_prefs.enable_sync:
            # Add the handler if it's not already added
            if sync_proxy_with_slot_0 not in bpy.app.handlers.depsgraph_update_post:
                bpy.app.handlers.depsgraph_update_post.append(sync_proxy_with_slot_0)
                self.report({'INFO'}, "Transform Sync Enabled")
        else:
            # Remove the handler if it exists
            if sync_proxy_with_slot_0 in bpy.app.handlers.depsgraph_update_post:
                bpy.app.handlers.depsgraph_update_post.remove(sync_proxy_with_slot_0)
                self.report({'INFO'}, "Transform Sync Disabled")
        return {'FINISHED'}


# Delayed initialization function
def delayed_initialize(scene, depsgraph):
    initialize_proxy_for_existing_scenes()
    # Remove the handler after initialization
    if delayed_initialize in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(delayed_initialize)


# Register and unregister functions
def register():
    bpy.utils.register_class(TransformOrientationSyncPreferences)
    bpy.utils.register_class(ToggleSyncOperator)

    # Initialize the proxy property
    init_proxy_property()

    # Delay initialization for existing scenes to ensure Blender's data is ready
    bpy.app.handlers.depsgraph_update_post.append(delayed_initialize)

    # Automatically start syncing
    bpy.app.handlers.depsgraph_update_post.append(sync_proxy_with_slot_0)


def unregister():
    # Remove handlers
    if sync_proxy_with_slot_0 in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(sync_proxy_with_slot_0)

    if delayed_initialize in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(delayed_initialize)

    # Remove the proxy property
    if hasattr(bpy.types.Scene, "slot_0_proxy"):
        del bpy.types.Scene.slot_0_proxy

    bpy.utils.unregister_class(ToggleSyncOperator)
    bpy.utils.unregister_class(TransformOrientationSyncPreferences)
