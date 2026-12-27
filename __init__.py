bl_info = {
    "name": "Mondo Tools",
    "author": "Colin Cody-Waters",
    "version": (1, 0, 0),
    "blender": (4, 00, 0),
    "location": "View3D > Sidebar > Mondo Tab",
    "description": "Utilities to make your workflow more Mondo",
    "warning": "",
    "wiki_url": "",
    "category": "3D View",
}

from . import (
    ui,
    MeshCopyAndPaste,
    MeshCleanup,
    AngleLimitedBevel,
    TransformOrientationSync,
    TransformTools,
    Reflect,
    preferences,
    GizmoControl,
    SelectionTools,
)

# Every feature module owns its classes/properties and exposes its own
# register()/unregister(); this file just walks the list. preferences must
# come before GizmoControl and SelectionTools, whose register() reads the
# saved hotkey toggles.
_modules = (
    ui,
    MeshCopyAndPaste,
    MeshCleanup,
    AngleLimitedBevel,
    TransformOrientationSync,
    TransformTools,
    Reflect,
    preferences,
    GizmoControl,
    SelectionTools,
)


def register():
    for module in _modules:
        module.register()


def unregister():
    for module in reversed(_modules):
        module.unregister()
