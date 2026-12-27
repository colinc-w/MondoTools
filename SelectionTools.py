import bpy
import bmesh


class MONDO_OT_smart_double_click(bpy.types.Operator):
    """Modo-style double-click: edge loop in Edge mode, select connected in Vertex/Face mode (or deselect them)"""
    bl_idname = "mondo.smart_double_click"
    bl_label = "Smart Double-Click Select"
    bl_options = {'REGISTER', 'UNDO'}

    extend: bpy.props.BoolProperty(
        name="Extend",
        description="Add to the current selection instead of replacing it",
        default=False,
    )
    deselect: bpy.props.BoolProperty(
        name="Deselect",
        description="Remove the loop / connected island from the selection instead of selecting it",
        default=False,
    )

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH'

    def invoke(self, context, event):
        result = self._select(context)
        if 'FINISHED' not in result:
            return result
        # Hold on until the button comes up and swallow that release, so the
        # double-click's release can't also fire a click-select binding
        # (e.g. the 3D View's LMB click select) that would replace the loop
        # with the single clicked element.
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            return {'FINISHED'}
        if event.value == 'PRESS' or event.type in {'ESC', 'WINDOW_DEACTIVATE'}:
            # Release never arrived (e.g. focus lost): stop waiting, and let
            # this event through untouched
            return {'FINISHED', 'PASS_THROUGH'}
        return {'PASS_THROUGH'}

    def _select(self, context):
        vert_mode, edge_mode, face_mode = context.tool_settings.mesh_select_mode

        loop_mode = edge_mode and not (vert_mode or face_mode)

        if self.deselect:
            # Pure Edge mode -> deselect the loop; Vertex/Face -> the island
            if loop_mode:
                return bpy.ops.mesh.loop_select('INVOKE_DEFAULT', extend=False,
                                                deselect=True, toggle=False)
            return bpy.ops.mesh.select_linked_pick('INVOKE_DEFAULT',
                                                   deselect=True, delimit=set())

        # Pure Edge mode -> edge loop (Modo: double-click an edge = L)
        if loop_mode:
            return bpy.ops.mesh.loop_select('INVOKE_DEFAULT', extend=self.extend,
                                            deselect=False, toggle=False)

        # Vertex / Face mode -> select connected (Modo: double-click = ]).
        # No delimit, so the whole island is taken even across UV seams.
        if self.extend:
            return bpy.ops.mesh.select_linked_pick('INVOKE_DEFAULT',
                                                   deselect=False, delimit=set())

        # Replace the selection, but put it back if nothing was under the cursor
        obj = context.edit_object
        bm = bmesh.from_edit_mesh(obj.data)
        saved = [g for seq in (bm.verts, bm.edges, bm.faces) for g in seq if g.select]
        saved_active = bm.select_history.active

        bpy.ops.mesh.select_all(action='DESELECT')
        result = bpy.ops.mesh.select_linked_pick('INVOKE_DEFAULT',
                                                 deselect=False, delimit=set())
        if 'FINISHED' in result:
            return {'FINISHED'}

        bm = bmesh.from_edit_mesh(obj.data)
        for g in saved:
            if g.is_valid:
                g.select_set(True)
        if saved_active is not None and saved_active.is_valid:
            bm.select_history.add(saved_active)
        bmesh.update_edit_mesh(obj.data)
        return {'CANCELLED'}


# ---------------------------------------------------------------------------
# Opt-in keymap (managed by the toggle in preferences.py)
# ---------------------------------------------------------------------------

# (keymap, keymap_item) pairs currently registered
_selection_keymap_items = []


def enable_selection_keys():
    """Add the double-click items. Only adds items to the addon keyconfig:
    the user's own keymap is never edited, and disabling removes exactly
    what was added."""
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None or _selection_keymap_items:
        return

    # The 'Mesh' keymap only applies in mesh Edit Mode, and addon items win
    # over Blender's double-click loop select there. Tool keymaps (e.g.
    # circle select) bind single presses only, so double-clicks reach it.
    km = kc.keymaps.new(name='Mesh', space_type='EMPTY')
    for shift, ctrl in ((False, False), (True, False), (False, True)):
        kmi = km.keymap_items.new(MONDO_OT_smart_double_click.bl_idname,
                                  type='LEFTMOUSE', value='DOUBLE_CLICK',
                                  shift=shift, ctrl=ctrl)
        kmi.properties.extend = shift
        kmi.properties.deselect = ctrl
        _selection_keymap_items.append((km, kmi))


def disable_selection_keys():
    for km, kmi in _selection_keymap_items:
        km.keymap_items.remove(kmi)
    _selection_keymap_items.clear()


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

_classes = (
    MONDO_OT_smart_double_click,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)

    # Re-apply the saved toggle; the addon entry may not exist yet on the
    # very first enable, and the toggle defaults to off then
    addon = bpy.context.preferences.addons.get(__package__)
    if addon is not None and addon.preferences.enable_selection_hotkeys:
        enable_selection_keys()


def unregister():
    disable_selection_keys()
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
