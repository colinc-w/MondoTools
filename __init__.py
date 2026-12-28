bl_info = {
    "name": "Mondo Tools",
    "author": "Colin Cody-Waters",
    "version": (1, 0, 0),
    "blender": (5, 0, 0),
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
    Falloff,
    LinearFalloff,
    RadialFalloff,
    preferences,
    GizmoControl,
    SelectionTools,
)

# Every feature module owns its classes/properties and exposes its own
# register()/unregister(); this file just walks the list. preferences must
# come before GizmoControl and SelectionTools, whose register() reads the
# saved hotkey toggles, and Falloff before the tools built on it.
_modules = (
    ui,
    MeshCopyAndPaste,
    MeshCleanup,
    AngleLimitedBevel,
    TransformOrientationSync,
    TransformTools,
    Reflect,
    Falloff,
    LinearFalloff,
    RadialFalloff,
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
