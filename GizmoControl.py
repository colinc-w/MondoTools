import bpy

from .TransformTools import _disarm_tool, placement_result


def _apply_circle_select_size(context):
    """Set the circle select tool's radius from the addon preference.

    A size of 0 means "leave the tool's current radius alone"."""
    addon = context.preferences.addons.get(__package__)
    if addon is None or addon.preferences.circle_select_size == 0:
        return
    tool = context.workspace.tools.from_space_view3d_mode(context.mode,
                                                          create=False)
    if tool is None or tool.idname != "builtin.select_circle":
        return
    props = tool.operator_properties("view3d.select_circle")
    props.radius = addon.preferences.circle_select_size


def _activate_tool(context, name):
    """Switch the active tool; circle select also gets the preferred size."""
    try:
        bpy.ops.wm.tool_set_by_id(name=name)
    except RuntimeError:
        return  # no toolbar in this context (e.g. background mode)
    if name == "builtin.select_circle":
        _apply_circle_select_size(context)


def _modo_tool_switching(context):
    """True when MondoTools keys should also force the Modo-style tool
    (circle select in edit modes, box select in Object Mode). Off means
    the user's active tool is never touched."""
    addon = context.preferences.addons.get(__package__)
    return addon is None or addon.preferences.force_circle_select


class MONDO_OT_gizmo_setter(bpy.types.Operator):
    """Show the object gizmo with the chosen handles, or activate a tool"""
    bl_idname = "mondo.gizmo_setter"
    bl_label = "Set Gizmo"
    bl_options = {'REGISTER', 'UNDO'}

    show_translate: bpy.props.BoolProperty(default=False)
    show_rotate: bpy.props.BoolProperty(default=False)
    show_scale: bpy.props.BoolProperty(default=False)
    # When set (e.g. "builtin.move"), activate this tool instead of the
    # passive object gizmos — the Blender-style workflow where the gizmo
    # belongs to the active tool
    tool: bpy.props.StringProperty(default="")

    @classmethod
    def poll(cls, context):
        return (context.space_data is not None
                and context.space_data.type == 'VIEW_3D')

    def execute(self, context):
        space = context.space_data
        space.show_gizmo = True  # tool gizmos also need the master toggle
        space.show_gizmo_object_translate = self.show_translate
        space.show_gizmo_object_rotate = self.show_rotate
        space.show_gizmo_object_scale = self.show_scale
        if self.tool:
            _activate_tool(context, self.tool)
        return {'FINISHED'}


class MONDO_OT_drop_transform(bpy.types.Operator):
    """Return to a standard transform state: median pivot, local orientation, gizmo hidden"""
    bl_idname = "mondo.drop_transform"
    bl_label = "Drop Transform"
    bl_options = {'REGISTER', 'UNDO'}

    switch_tool: bpy.props.BoolProperty(
        name="Switch to Circle Select",
        description="Also activate the circle select tool (Modo-style Q)",
        default=False
    )

    def execute(self, context):
        # A pick tool armed by Set/Set + Align holds saved gizmo state; let it
        # restore that first so we don't fight over show_gizmo
        if context.window_manager.mondo_interactive_running:
            _disarm_tool(context)

        space = context.space_data
        if space is not None and space.type == 'VIEW_3D':
            space.show_gizmo = False
        context.scene.tool_settings.transform_pivot_point = 'MEDIAN_POINT'
        context.scene.transform_orientation_slots[0].type = 'LOCAL'

        if self.switch_tool:
            _activate_tool(context, "builtin.select_circle")
        return placement_result()


class MONDO_OT_mode_switch(bpy.types.Operator):
    """Switch to the given select mode (or Object Mode) with the circle select tool"""
    bl_idname = "mondo.mode_switch"
    bl_label = "Mode Switch"

    mode: bpy.props.EnumProperty(
        name="Mode",
        items=[('VERT', "Vertex", "Edit Mode; vertex select on meshes"),
               ('EDGE', "Edge", "Edit Mode; edge select on meshes"),
               ('FACE', "Face", "Edit Mode; face select on meshes"),
               ('OBJECT', "Object", "Object Mode")],
        default='OBJECT'
    )

    def execute(self, context):
        obj = context.active_object
        if self.mode == 'OBJECT':
            if obj is not None and obj.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            if _modo_tool_switching(context):
                # Box select, not Tweak: click still selects, but a drag
                # box-selects instead of moving objects (gizmo-only moves)
                _activate_tool(context, "builtin.select_box")
            return {'FINISHED'}

        if obj is None:
            self.report({'WARNING'}, "No active object")
            return {'CANCELLED'}
        if obj.mode != 'EDIT':
            try:
                bpy.ops.object.mode_set(mode='EDIT')
            except (RuntimeError, TypeError):
                # Object type has no Edit Mode (camera, light, empty, ...)
                self.report({'WARNING'},
                            f"{obj.type.capitalize()} objects have no Edit Mode")
                return {'CANCELLED'}
        # Vert/edge/face select modes only exist for meshes; other editable
        # types (curves, lattices, ...) just land in Edit Mode
        if obj.type == 'MESH':
            bpy.ops.mesh.select_mode(type=self.mode)
        if _modo_tool_switching(context):
            _activate_tool(context, "builtin.select_circle")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Opt-in keymaps (managed by the toggles in preferences.py)
# ---------------------------------------------------------------------------

# (keymap, keymap_item) pairs currently registered, per group
_gizmo_keymap_items = []
_mode_keymap_items = []


def _view3d_keymap():
    """The addon '3D View' keymap, or None when unavailable (background mode)."""
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None:
        return None
    return kc.keymaps.new(name='3D View', space_type='VIEW_3D')


def enable_gizmo_keys():
    km = _view3d_keymap()
    if km is None or _gizmo_keymap_items:
        return

    kmi = km.keymap_items.new(MONDO_OT_drop_transform.bl_idname,
                              type='Q', value='PRESS')
    kmi.properties.switch_tool = _modo_tool_switching(bpy.context)
    _gizmo_keymap_items.append((km, kmi))

    # Plain W/E show the passive object gizmos; Ctrl+W / Ctrl+E activate
    # Blender's Move / Rotate tools instead (tool-owned gizmo, drag anywhere)
    for key, ctrl, translate, rotate, scale, tool in (
            ('W', False, True, False, True, ""),
            ('E', False, False, True, False, ""),
            ('W', True, False, False, False, "builtin.move"),
            ('E', True, False, False, False, "builtin.rotate")):
        kmi = km.keymap_items.new(MONDO_OT_gizmo_setter.bl_idname,
                                  type=key, value='PRESS', ctrl=ctrl)
        kmi.properties.show_translate = translate
        kmi.properties.show_rotate = rotate
        kmi.properties.show_scale = scale
        kmi.properties.tool = tool
        _gizmo_keymap_items.append((km, kmi))

    # R starts an immediate interactive scale — the W gizmo already carries
    # scale handles, so a dedicated scale gizmo would be redundant
    kmi = km.keymap_items.new('transform.resize', type='R', value='PRESS')
    _gizmo_keymap_items.append((km, kmi))


def disable_gizmo_keys():
    for km, kmi in _gizmo_keymap_items:
        km.keymap_items.remove(kmi)
    _gizmo_keymap_items.clear()


# Which keys to bind in which mode keymap. Blender's own number keys live in
# the mode keymaps ('Object Mode' binds 1-9 to collection visibility, 'Mesh'
# binds 1/2/3 to select modes), and mode keymaps are matched before the
# generic '3D View' keymap — items registered there would never fire.
# Registering in the same mode keymaps works: addon items win over Blender's
# defaults within a keymap. Each editing context needs its own entry; add a
# row here to cover another one (deliberately no 'Font' row — number keys
# must keep typing text there).
_MODE_KEY_TABLE = (
    ('Object Mode', (('ONE', 'VERT'), ('TWO', 'EDGE'), ('THREE', 'FACE'),
                     ('FIVE', 'OBJECT'))),
    ('Mesh',        (('ONE', 'VERT'), ('TWO', 'EDGE'), ('THREE', 'FACE'),
                     ('FIVE', 'OBJECT'))),
    # Splines: 1 (re)enters Edit Mode, 5 returns to Object Mode
    ('Curve',       (('ONE', 'VERT'), ('FIVE', 'OBJECT'))),
)


def enable_mode_keys():
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None or _mode_keymap_items:
        return

    for name, bindings in _MODE_KEY_TABLE:
        km = kc.keymaps.new(name=name, space_type='EMPTY')
        for key, mode in bindings:
            kmi = km.keymap_items.new(MONDO_OT_mode_switch.bl_idname,
                                      type=key, value='PRESS')
            kmi.properties.mode = mode
            _mode_keymap_items.append((km, kmi))


def disable_mode_keys():
    for km, kmi in _mode_keymap_items:
        km.keymap_items.remove(kmi)
    _mode_keymap_items.clear()


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

_classes = (
    MONDO_OT_gizmo_setter,
    MONDO_OT_drop_transform,
    MONDO_OT_mode_switch,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)

    # Re-apply keymaps saved in the addon preferences. The addon entry may not
    # exist yet on the very first enable; both toggles default to off then.
    addon = bpy.context.preferences.addons.get(__package__)
    if addon is not None:
        if addon.preferences.enable_gizmo_hotkeys:
            enable_gizmo_keys()
        if addon.preferences.enable_mode_switch_hotkeys:
            enable_mode_keys()


def unregister():
    disable_gizmo_keys()
    disable_mode_keys()
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
