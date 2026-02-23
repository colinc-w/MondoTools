bl_info = {
    "name": "Mondo Tools",
    "author": "Colin Cody-Waters",
    "version": (0, 96),
    "blender": (4, 00, 0),
    "location": "View3D > Sidebar > Mondo Tab",
    "description": "Utilities to make your workflow more Mondo",
    "warning": "",
    "wiki_url": "",
    "category": "3D View",
}

from . import utilities, ui, MeshCopyAndPaste, TransformOrientationSync, SetClickedElementActive

def register():
    ui.register()
    TransformOrientationSync.register()
    SetClickedElementActive.register()
    
def unregister():
    ui.unregister()
    TransformOrientationSync.unregister()
    SetClickedElementActive.unregister()

if __name__ == "__main__":
    try:
        unregister()
    except Exception as e:
        print(f"Unregister error: {e}")

    register()
