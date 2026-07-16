import bpy
import bmesh

# Module-level clipboard. Holds a standalone BMesh copy of the last cut or
# copied selection; must be freed before being replaced (and on unregister)
# to avoid leaking the BMesh.
copied_mesh_data = None


def _selected_geometry(bm):
    """Return the (verts, edges, faces) currently selected in bm."""
    verts = [v for v in bm.verts if v.select]
    edges = [e for e in bm.edges if e.select]
    faces = [f for f in bm.faces if f.select]
    return verts, edges, faces


def _store_in_clipboard(verts, edges, faces):
    """Replace the clipboard with a standalone copy of the given geometry."""
    global copied_mesh_data

    if copied_mesh_data:
        copied_mesh_data.free()
    copied_mesh_data = bmesh.new()

    vert_map = {}
    for v in verts:
        vert_map[v] = copied_mesh_data.verts.new(v.co)
    copied_mesh_data.verts.index_update()

    for e in edges:
        try:
            copied_mesh_data.edges.new((vert_map[e.verts[0]], vert_map[e.verts[1]]))
        except ValueError:
            continue  # edge already exists
    copied_mesh_data.edges.index_update()

    for f in faces:
        try:
            copied_mesh_data.faces.new([vert_map[v] for v in f.verts])
        except ValueError:
            continue  # face already exists
    copied_mesh_data.faces.index_update()


def _poll_edit_mesh(context):
    """Shared poll: an active mesh object in Edit Mode."""
    obj = context.active_object
    return obj is not None and obj.type == 'MESH' and obj.mode == 'EDIT'


class MESH_OT_copy_selected(bpy.types.Operator):
    """Copy the selected geometry to the mesh clipboard"""
    bl_idname = "mesh.copy_selected"
    bl_label = "Copy Selected Mesh Data"

    @classmethod
    def poll(cls, context):
        return _poll_edit_mesh(context)

    def execute(self, context):
        bm = bmesh.from_edit_mesh(context.active_object.data)
        verts, edges, faces = _selected_geometry(bm)
        if not (verts or edges or faces):
            self.report({'WARNING'}, "No geometry selected to copy")
            return {'CANCELLED'}

        _store_in_clipboard(verts, edges, faces)
        self.report({'INFO'}, "Selection copied")
        return {'FINISHED'}


class MESH_OT_cut_selected(bpy.types.Operator):
    """Cut the selected geometry (copy to the mesh clipboard, then delete)"""
    bl_idname = "mesh.cut_selected"
    bl_label = "Cut Selected Mesh Data"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return _poll_edit_mesh(context)

    def execute(self, context):
        obj = context.active_object
        bm = bmesh.from_edit_mesh(obj.data)
        verts, edges, faces = _selected_geometry(bm)
        if not (verts or edges or faces):
            self.report({'WARNING'}, "No geometry selected to cut")
            return {'CANCELLED'}

        _store_in_clipboard(verts, edges, faces)

        # Delete only the highest-priority element type. Running all three
        # passes in sequence was a bug: after 'FACES' removes a face, its
        # shared boundary verts are still marked selected; a subsequent
        # 'VERTS' pass then cascades into every adjacent face owning them.
        if faces:
            # 'FACES': removes face polygons + any edges/verts that become
            # isolated after deletion; shared boundary geometry is preserved.
            bmesh.ops.delete(bm, geom=faces, context='FACES')
        elif edges:
            # 'EDGES_FACES': removes edges and any connected faces.
            bmesh.ops.delete(bm, geom=edges, context='EDGES_FACES')
        else:
            # 'VERTS': removes verts and all connected topology.
            bmesh.ops.delete(bm, geom=verts, context='VERTS')

        bm.normal_update()
        bmesh.update_edit_mesh(obj.data)
        self.report({'INFO'}, "Selection cut")
        return {'FINISHED'}


class MESH_OT_paste_selected(bpy.types.Operator):
    """Paste the mesh clipboard into the active mesh and select it"""
    bl_idname = "mesh.paste_selected"
    bl_label = "Paste Copied Mesh Data"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return _poll_edit_mesh(context)

    def execute(self, context):
        if not copied_mesh_data:
            self.report({'WARNING'}, "Mesh clipboard is empty — copy or cut first")
            return {'CANCELLED'}

        obj = context.active_object
        bm = bmesh.from_edit_mesh(obj.data)

        # Deselect everything so only the pasted geometry ends up selected
        for v in bm.verts:
            v.select = False
        for e in bm.edges:
            e.select = False
        for f in bm.faces:
            f.select = False

        vert_map = {}
        new_verts = []
        for v in copied_mesh_data.verts:
            new_vert = bm.verts.new(v.co)
            vert_map[v] = new_vert
            new_verts.append(new_vert)
        bm.verts.index_update()

        new_edges = []
        for e in copied_mesh_data.edges:
            try:
                new_edge = bm.edges.new((vert_map[e.verts[0]], vert_map[e.verts[1]]))
                new_edges.append(new_edge)
            except ValueError:
                continue  # edge already exists
        bm.edges.index_update()

        new_faces = []
        for f in copied_mesh_data.faces:
            try:
                new_face = bm.faces.new([vert_map[v] for v in f.verts])
                new_faces.append(new_face)
            except ValueError:
                continue  # face already exists
        bm.faces.index_update()

        for v in new_verts:
            v.select = True
        for e in new_edges:
            e.select = True
        for f in new_faces:
            f.select = True

        bm.normal_update()
        bmesh.update_edit_mesh(obj.data)
        self.report({'INFO'}, "Clipboard pasted")
        return {'FINISHED'}


_classes = (
    MESH_OT_copy_selected,
    MESH_OT_cut_selected,
    MESH_OT_paste_selected,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    global copied_mesh_data
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    if copied_mesh_data:
        copied_mesh_data.free()
        copied_mesh_data = None
