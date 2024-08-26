import bpy
import bmesh

# Global variable to store copied mesh data
copied_mesh_data = None

def copy_selected_mesh_data():
    global copied_mesh_data

    obj = bpy.context.active_object
    if obj and obj.type == 'MESH' and obj.mode == 'EDIT':
        bm = bmesh.from_edit_mesh(obj.data)
        
        # Get selected geometry
        selected_verts = [v for v in bm.verts if v.select]
        selected_edges = [e for e in bm.edges if e.select]
        selected_faces = [f for f in bm.faces if f.select]
        
        # Create a new BMesh to store the selected data
        copied_mesh_data = bmesh.new()
        
        # Copy selected vertices
        vert_map = {}
        for v in selected_verts:
            vert_map[v] = copied_mesh_data.verts.new(v.co)
        
        copied_mesh_data.verts.index_update()
        
        # Copy selected edges
        for e in selected_edges:
            copied_mesh_data.edges.new((vert_map[e.verts[0]], vert_map[e.verts[1]]))
        
        copied_mesh_data.edges.index_update()
        
        # Copy selected faces
        for f in selected_faces:
            copied_mesh_data.faces.new([vert_map[v] for v in f.verts])
        
        copied_mesh_data.faces.index_update()
        
        print("Selected mesh data copied.")

def paste_selected_mesh_data():
    global copied_mesh_data

    obj = bpy.context.active_object
    if copied_mesh_data and obj and obj.type == 'MESH' and obj.mode == 'EDIT':
        bm = bmesh.from_edit_mesh(obj.data)
        
        # Create a map to track new vertices in the target mesh
        vert_map = {}
        for v in copied_mesh_data.verts:
            vert_map[v] = bm.verts.new(v.co)
        
        bm.verts.index_update()
        
        # Create new edges in the target mesh
        for e in copied_mesh_data.edges:
            bm.edges.new((vert_map[e.verts[0]], vert_map[e.verts[1]]))
        
        bm.edges.index_update()
        
        # Create new faces in the target mesh
        for f in copied_mesh_data.faces:
            bm.faces.new([vert_map[v] for v in f.verts])
        
        bm.faces.index_update()
        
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
