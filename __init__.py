bl_info = {
    "name": "Mondo Tools",
    "author": "Colin Cody-Waters",
    "version": (0, 91),
    "blender": (2, 93, 0),
    "location": "View3D > Sidebar > Mondo Tab",
    "description": "Utilities to make your workflow more Mondo",
    "warning": "",
    "wiki_url": "",
    "category": "3D View",
}

from . import utilities, ui, MeshCopyAndPaste

def register():
    ui.register()
    
def unregister():
    ui.unregister()

if __name__ == "__main__":
    register()
