import bpy
import bmesh

# Global variable to store copied mesh data
copied_mesh_data = None

def copy_selected_mesh_data():
    global copied_mesh_data

    obj = bpy.context.active_object
    if not obj:
        print("No active object found.")
        return

    if obj.type != 'MESH' or obj.mode != 'EDIT':
        print("Active object must be a mesh in edit mode.")
        return

    bm = bmesh.from_edit_mesh(obj.data)

    # Get selected geometry
    selected_verts = [v for v in bm.verts if v.select]
    selected_edges = [e for e in bm.edges if e.select]
    selected_faces = [f for f in bm.faces if f.select]

    # Clear previous copied mesh data if it exists
    if copied_mesh_data:
        copied_mesh_data.free()

    # Create a new BMesh to store the selected data
    copied_mesh_data = bmesh.new()

    # Copy selected vertices
    vert_map = {}
    for v in selected_verts:
        vert_map[v] = copied_mesh_data.verts.new(v.co)

    copied_mesh_data.verts.index_update()

    # Copy selected edges
    for e in selected_edges:
        try:
            copied_mesh_data.edges.new((vert_map[e.verts[0]], vert_map[e.verts[1]]))
        except ValueError:
            # Edge already exists, skip it
            continue

    copied_mesh_data.edges.index_update()

    # Copy selected faces
    for f in selected_faces:
        try:
            copied_mesh_data.faces.new([vert_map[v] for v in f.verts])
        except ValueError:
            # Face already exists, skip it
            continue

    copied_mesh_data.faces.index_update()

    print("Selected mesh data copied.")

def paste_selected_mesh_data():
    global copied_mesh_data

    if not copied_mesh_data:
        print("No copied mesh data to paste.")
        return

    obj = bpy.context.active_object
    if not obj:
        print("No active object found.")
        return

    if obj.type != 'MESH' or obj.mode != 'EDIT':
        print("Active object must be a mesh in edit mode.")
        return

    bm = bmesh.from_edit_mesh(obj.data)

    # Deselect all existing geometry
    for v in bm.verts:
        v.select = False
    for e in bm.edges:
        e.select = False
    for f in bm.faces:
        f.select = False

    # Create a map to track new vertices in the target mesh
    vert_map = {}
    new_verts = []
    for v in copied_mesh_data.verts:
        new_vert = bm.verts.new(v.co)
        vert_map[v] = new_vert
        new_verts.append(new_vert)

    bm.verts.index_update()

    # Create new edges in the target mesh
    new_edges = []
    for e in copied_mesh_data.edges:
        try:
            new_edge = bm.edges.new((vert_map[e.verts[0]], vert_map[e.verts[1]]))
            new_edges.append(new_edge)
        except ValueError:
            # Edge already exists, skip it
            continue

    bm.edges.index_update()

    # Create new faces in the target mesh
    new_faces = []
    for f in copied_mesh_data.faces:
        try:
            new_face = bm.faces.new([vert_map[v] for v in f.verts])
            new_faces.append(new_face)
        except ValueError:
            # Face already exists, skip it
            continue

    bm.faces.index_update()

    # Select the newly created geometry
    for v in new_verts:
        v.select = True
    for e in new_edges:
        e.select = True
    for f in new_faces:
        f.select = True

    # Recalculate normals to fix the display issue
    bm.normal_update()

    # Update the mesh
    bmesh.update_edit_mesh(obj.data)



    print("Selected mesh data pasted, and normals updated.")

class MESH_OT_copy_selected(bpy.types.Operator):
    """Copy Selected Mesh Data"""
    bl_idname = "mesh.copy_selected"
    bl_label = "Copy Selected Mesh Data"

    def execute(self, context):
        copy_selected_mesh_data()
        return {'FINISHED'}

class MESH_OT_paste_selected(bpy.types.Operator):
    """Paste Copied Mesh Data"""
    bl_idname = "mesh.paste_selected"
    bl_label = "Paste Copied Mesh Data"

    def execute(self, context):
        paste_selected_mesh_data()
        return {'FINISHED'}

def register():
    bpy.utils.register_class(MESH_OT_copy_selected)
    bpy.utils.register_class(MESH_OT_paste_selected)

def unregister():
    bpy.utils.unregister_class(MESH_OT_copy_selected)
    bpy.utils.unregister_class(MESH_OT_paste_selected)
