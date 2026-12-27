import bpy

from . import GizmoControl, SelectionTools


def _update_gizmo_hotkeys(self, context):
    # Rebuild rather than toggle: the Q item bakes in the circle-select
    # sub-option, so changing either preference needs fresh keymap items
    GizmoControl.disable_gizmo_keys()
    if self.enable_gizmo_hotkeys:
        GizmoControl.enable_gizmo_keys()


def _update_selection_hotkeys(self, context):
    if self.enable_selection_hotkeys:
        SelectionTools.enable_selection_keys()
    else:
        SelectionTools.disable_selection_keys()


def _update_mode_switch_hotkeys(self, context):
    if self.enable_mode_switch_hotkeys:
        GizmoControl.enable_mode_keys()
    else:
        GizmoControl.disable_mode_keys()


class MondoToolsPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    # Toggling takes effect immediately: the update callbacks add/remove the
    # keymap items, so no addon restart is needed
    enable_gizmo_hotkeys: bpy.props.BoolProperty(
        name="Modo-style gizmo keys — Q: drop transform, W: move/scale gizmo, E: rotate gizmo, R: interactive scale",
        description="Q resets pivot/orientation and switches to circle select; "
                    "W/E show the object gizmos; R starts an interactive "
                    "scale; Ctrl+W / Ctrl+E activate Blender's Move / Rotate "
                    "tools. Overrides Blender's defaults for these keys in "
                    "the 3D View",
        default=False,
        update=_update_gizmo_hotkeys,
    )
    force_circle_select: bpy.props.BoolProperty(
        name="Keys also switch the active tool (Modo-style selection)",
        description="Q and the mode switch keys force the Modo-style tool: "
                    "circle select in Edit Mode, box select in Object Mode "
                    "(click selects, drag never moves objects). "
                    "Disable to leave the user's active tool untouched. The "
                    "Drop Transform panel button never switches tools",
        default=True,
        update=_update_gizmo_hotkeys,
    )
    circle_select_size: bpy.props.IntProperty(
        name="Circle Select Size",
        description="Radius applied whenever a MondoTools key activates "
                    "circle select; 0 leaves the tool's current size alone",
        default=3,
        min=0,
        soft_max=200,
    )
    enable_mode_switch_hotkeys: bpy.props.BoolProperty(
        name="Mode switch keys — 1: vertex/points, 2: edge, 3: face, 5: object mode",
        description="Number keys switch edit select modes and object mode with "
                    "the circle select tool; 1 also enters Edit Mode on curves "
                    "and other editable types. Overrides Blender's defaults for "
                    "these keys in the 3D View",
        default=False,
        update=_update_mode_switch_hotkeys,
    )
    enable_selection_hotkeys: bpy.props.BoolProperty(
        name="Selection keys — double-click: loop (Edge) / connected (Vert, Face); Shift adds, Ctrl removes",
        description="In mesh Edit Mode, double-click selects the edge loop in "
                    "Edge mode or the whole connected island in Vertex/Face "
                    "mode; Shift+double-click adds it, Ctrl+double-click "
                    "removes it. Overrides Blender's double-click loop select",
        default=False,
        update=_update_selection_hotkeys,
    )

    def draw(self, context):
        layout = self.layout
        box = layout.box()
        box.label(text="Optional Hotkeys (all off by default):")
        box.prop(self, "enable_gizmo_hotkeys")
        box.prop(self, "enable_mode_switch_hotkeys")
        box.prop(self, "enable_selection_hotkeys")

        # Shared by both hotkey groups, so only meaningful when one is on
        sub = box.column()
        sub.active = self.enable_gizmo_hotkeys or self.enable_mode_switch_hotkeys
        row = sub.row()
        row.separator(factor=2.0)
        row.prop(self, "force_circle_select")
        row = sub.row()
        row.active = sub.active and self.force_circle_select
        row.separator(factor=2.0)
        row.prop(self, "circle_select_size")
        col = layout.column(align=True)
        col.label(text="Set Transform / Set + Align Transform ship without shortcuts —")
        col.label(text="right-click either button in the Mondo panel and choose 'Assign Shortcut'.")


def register():
    bpy.utils.register_class(MondoToolsPreferences)


def unregister():
    bpy.utils.unregister_class(MondoToolsPreferences)
