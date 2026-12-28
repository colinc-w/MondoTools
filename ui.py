import bpy
import math
import os
import sys
from . import utilities
from . import FaceWeightedNormals
from . import LinearFalloff
from . import RadialFalloff
from . import MeshCleanup
from .utilities import set_origin, set_origin_to_selection

# The Reload Addon developer button only exists when running from a git
# checkout; release zips carry no .git folder, so users never see it
_DEV_MODE = os.path.isdir(os.path.join(os.path.dirname(__file__), ".git"))


class MONDO_PT_main_panel(bpy.types.Panel):
    """Creates a Panel in the 3D View Tool Shelf"""
    bl_label = "Mondo Tools"
    bl_idname = "MONDO_PT_main"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mondo"

    def draw(self, context):
        layout = self.layout
        obj = context.object

        layout.operator("object.remove_sharp_face_attribute_add_modifiers", icon='MOD_NORMALEDIT')
        layout.operator("object.rename_with_child", icon='FONT_DATA')

        layout.separator(factor=0.5)

        if obj and obj.type == 'MESH':
            scene = context.scene
            wm = context.window_manager

            # Collapsible origin section (skipping it also skips the
            # per-redraw bounds calculation). Header and button grid share
            # one aligned column: separate sub-layouts would get the panel's
            # default vertical spacing between them, which reads as padding
            # around the flyout.
            col = layout.column(align=True)
            col.prop(wm, "mondo_show_origin",
                     icon='TRIA_DOWN' if wm.mondo_show_origin else 'TRIA_RIGHT',
                     text="Set Object Origin", emboss=False)

            if wm.mondo_show_origin:
                bounds_min, bounds_max, center = utilities.calculate_bounds_and_center(obj)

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

                col.separator(factor=1.0)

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

                col.separator(factor=1.0)
                row = col.row(align=True)
                row.operator("object.set_origin_to_selection", text="To Selected",
                             icon='OBJECT_ORIGIN')
                row.operator("object.origin_to_world_zero", text="To World Zero",
                             icon='OBJECT_ORIGIN')

            layout.separator(factor=0.5)

            col = layout.column(align=True)
            op = col.operator("mesh.angle_limited_bevel",
                              icon='MOD_BEVEL')
            op.direction = scene.mondo_bevel_direction
            op.angle = scene.mondo_bevel_angle
            row = col.row(align=True)
            row.prop(scene, "mondo_bevel_angle")
            row.prop(scene, "mondo_bevel_direction", expand=True, icon_only=True)

            col = layout.column(align=True)
            col.separator(factor=1.0)

            # Row for Cut, Copy, and Paste buttons
            row = col.row(align=True)
            row.operator("mesh.cut_selected", text="Cut Mesh", icon='PASTEFLIPUP')
            row.operator("mesh.copy_selected", text="Copy Mesh", icon='COPYDOWN')
            row.operator("mesh.paste_selected", text="Paste Mesh", icon='PASTEDOWN')
            row = col.row(align=True)
            row.operator("mesh.mondo_reflect", text="Reflect", icon='MOD_MIRROR',
                         depress=(wm.mondo_interactive_running == 'reflect'))
            LinearFalloff.draw_button(col, context)
            RadialFalloff.draw_button(col, context)
            MeshCleanup.draw_button(col, context)

            col.separator(factor=1.5)
            row = col.row(align=True)
            row.operator("mesh.set_transform_align", text="Set + Align Transform",
                         icon='ORIENTATION_NORMAL', depress=(wm.mondo_interactive_running == 'align'))
            row.operator("mesh.set_transform_no_align", text="Set Transform",
                         icon='ORIENTATION_LOCAL', depress=(wm.mondo_interactive_running == 'no_align'))
            row = col.row(align=True)
            row.operator("mondo.drop_transform", text="Drop Transform", icon='PIVOT_MEDIAN')

        else:
            layout.label(text="Select a mesh object.")

        if _DEV_MODE:
            layout.separator(factor=1.5)
            layout.operator("object.reload_mondo_tools", icon='FILE_REFRESH', text="Reload Addon")


class OBJECT_OT_ReloadAddon(bpy.types.Operator):
    """Reload all MondoTools modules from disk — use after editing source files"""
    bl_idname = "object.reload_mondo_tools"
    bl_label = "Reload Addon"
    bl_options = {'REGISTER'}

    def execute(self, context):
        addon_name = __package__  # 'MondoToolsRepo'

        # addon_disable discards the addon's preference values along with its
        # entry, so snapshot them now and restore after the re-enable
        saved_prefs = {}
        addon = context.preferences.addons.get(addon_name)
        if addon is not None:
            for prop in addon.preferences.bl_rna.properties:
                if not prop.is_readonly:
                    saved_prefs[prop.identifier] = getattr(
                        addon.preferences, prop.identifier)

        def do_reload():
            # Purge every cached submodule so Python re-reads from disk.
            # Without this, addon_enable hits sys.modules and uses stale bytecode.
            cached = [name for name in sys.modules if name.startswith(addon_name)]
            for name in cached:
                del sys.modules[name]
            bpy.ops.preferences.addon_enable(module=addon_name)

            addon = bpy.context.preferences.addons.get(addon_name)
            if addon is not None:
                for key, value in saved_prefs.items():
                    # setattr fires the prefs update callbacks, re-applying
                    # any opt-in keymaps
                    setattr(addon.preferences, key, value)
            return None  # don't repeat

        # Disable first (unregisters all classes), then purge + re-enable on
        # the next timer tick so the current operator finishes cleanly before
        # its class is torn down.
        bpy.ops.preferences.addon_disable(module=addon_name)
        bpy.app.timers.register(do_reload, first_interval=0.05)
        return {'FINISHED'}


class MONDO_OT_face_weighted_normals(bpy.types.Operator):
    """Apply face weighted normals and auto smoothing, preserving hard edges"""
    bl_idname = "object.remove_sharp_face_attribute_add_modifiers"
    bl_label = "Face Weight Normals"
    bl_options = {'REGISTER', 'UNDO'}

    # Properties to adjust the modifier
    angle: bpy.props.FloatProperty(
        name="Angle",
        description="Edges whose faces meet at more than this angle split the shading",
        subtype='ANGLE',
        default=math.radians(55.0),
        min=0.0,
        max=math.pi
    )
    face_influence: bpy.props.FloatProperty(
        name="Face Influence",
        description="How strongly the largest coplanar face group dominates the normal",
        subtype='FACTOR',
        default=1.0,
        min=0.0,
        max=1.0
    )
    sum_coplanar: bpy.props.BoolProperty(
        name="Sum Coplanar Faces",
        description="Coplanar faces compete as a group by total area; disable for classic largest-single-face weighting",
        default=True
    )

    @classmethod
    def poll(cls, context):
        # Modifier stack edits require Object Mode; grays the button out in Edit Mode
        obj = context.active_object
        return (obj is not None and obj.type == 'MESH'
                and obj.mode == 'OBJECT')

    def execute(self, context):
        obj = context.active_object
        utilities.remove_sharp_face_attribute(obj)

        # The FWN group handles smooth-by-angle itself; migrate off the old
        # two-modifier stack (stock WeightedNormal ranked faces individually
        # and never summed coplanar areas)
        for legacy_name in ("WeightedNormal", "Smooth by Angle"):
            legacy = obj.modifiers.get(legacy_name)
            if legacy is not None:
                obj.modifiers.remove(legacy)

        FaceWeightedNormals.add_fwn_modifier(
            obj, angle_radians=self.angle, face_influence=self.face_influence,
            sum_coplanar=self.sum_coplanar)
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


classes = [
    MONDO_OT_face_weighted_normals,
    MONDO_PT_main_panel,
    OBJECT_OT_SetOrigin,
    OBJECT_OT_SetOriginToSelection,
    OBJECT_OT_OriginToWorldZero,
    OBJECT_OT_rename_with_child,
]
if _DEV_MODE:
    # Keep the reload operator out of release builds entirely, so it doesn't
    # even show up in operator search
    classes.append(OBJECT_OT_ReloadAddon)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.WindowManager.mondo_show_origin = bpy.props.BoolProperty(
        name="Set Object Origin",
        description="Show the origin placement tools",
        default=True
    )


def unregister():
    if hasattr(bpy.types.WindowManager, "mondo_show_origin"):
        delattr(bpy.types.WindowManager, "mondo_show_origin")

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
