bl_info = {
    "name": "Mondo Tools",
    "author": "Colin Cody-Waters",
    "version": (0, 6),
    "blender": (2, 93, 0),  # Update to your Blender version
    "location": "View3D > Sidebar > Mondo Tab",
    "description": "Utilities to make your workflow more Mondo",
    "warning": "",
    "wiki_url": "",
    "category": "3D View",
}

from . import utilities, ui

def register():
    ui.register()

def unregister():
    ui.unregister()

if __name__ == "__main__":
    register()
