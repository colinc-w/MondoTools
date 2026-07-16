import math

import bpy

from . import utilities

FWN_GROUP_NAME = "Mondo Face Weighted Normals"
FWN_MODIFIER_NAME = "Mondo FWN"

# Names used by older addon versions, still present in saved .blend files
_LEGACY_GROUP_NAME = "MT Face Weighted Normals"
_LEGACY_MODIFIER_NAME = "FWN Coplanar"

# Bump whenever the generated node graph changes; a cached group whose marker
# doesn't match is rebuilt on the next button click
_GROUP_VERSION = 5

# Temporary corner attributes: smooth-fan id and the two precomputed
# same-vertex neighbor corners used during label propagation
_LABEL_ATTR = "mt_fwn_fan"
_NEIGHBOR_ATTRS = ("mt_fwn_na", "mt_fwn_nb")

# Alignment-reweighting iterations. Each pass multiplies face weights by
# dot(face_normal, current_estimate)^exponent, so coplanar faces compete as a
# group (their areas sum) instead of individually like the stock Weighted
# Normal modifier. Two passes at exponent scale 48 converge like three at 32,
# and each pass costs a full accumulate over the mesh.
_SHARPEN_PASSES = 2

# Fan-label propagation steps. Labels pointer-jump (label = label[label]) each
# step, so reach roughly doubles per iteration: 6 steps covers fans of ~60
# corners. Neighbor topology is resolved once outside the loop, so each step
# is only three index gathers.
_PROPAGATION_STEPS = 6

# Face Influence (0-1) scales up to this dot-product exponent
_MAX_EXPONENT = 48.0


def _new_node(nodes, idname, location, **props):
    node = nodes.new(idname)
    node.location = location
    for key, value in props.items():
        setattr(node, key, value)
    return node


def _input(node, identifier):
    """Look up a node input by identifier (names collide on Mix/Math nodes)."""
    for socket in node.inputs:
        if socket.identifier == identifier:
            return socket
    raise KeyError(f"{node.bl_idname} has no input '{identifier}'")


def _enabled_input(node, name):
    """Look up an enabled input by display name (typed sockets share names)."""
    for socket in node.inputs:
        if socket.enabled and socket.name == name:
            return socket
    raise KeyError(f"{node.bl_idname} has no enabled input '{name}'")


def _build_fwn_node_group():
    """Build the fan-aware coplanar-summing FWN node group.

    1. Corners are grouped into smooth fans: faces around a vertex connected
       without crossing a barrier edge (dihedral angle > Angle, marked sharp,
       or bordering a flat-shaded face). Each corner's two same-vertex
       neighbors are resolved once and stored, then fan ids are computed by
       min-label propagation with pointer jumping inside a repeat zone.
    2. Per fan, an area-weighted normal sum is sharpened by reweighting with
       dot(face_normal, estimate)^(Face Influence * 32), so coplanar face
       groups compete by total area. With Sum Coplanar disabled, faces are
       instead weighted by their individual share of the fan's area, so the
       largest single face wins (classic FWN).
    3. The result is written as free per-corner custom normals, so sharp
       splits come only from real fan boundaries.
    """
    ng = bpy.data.node_groups.new(FWN_GROUP_NAME, 'GeometryNodeTree')
    if hasattr(ng, 'is_modifier'):
        try:
            ng.is_modifier = True
        except AttributeError:
            pass

    iface = ng.interface
    iface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    angle = iface.new_socket("Angle", in_out='INPUT',
                             socket_type='NodeSocketFloat')
    angle.subtype = 'ANGLE'
    angle.default_value = math.radians(60.0)
    angle.min_value = 0.0
    angle.max_value = math.pi
    influence = iface.new_socket("Face Influence", in_out='INPUT',
                                 socket_type='NodeSocketFloat')
    influence.subtype = 'FACTOR'
    influence.default_value = 1.0
    influence.min_value = 0.0
    influence.max_value = 1.0
    sum_coplanar = iface.new_socket("Sum Coplanar", in_out='INPUT',
                                    socket_type='NodeSocketBool')
    sum_coplanar.default_value = True
    iface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')

    nodes, links = ng.nodes, ng.links
    group_in = _new_node(nodes, 'NodeGroupInput', (-2400, 0))
    group_out = _new_node(nodes, 'NodeGroupOutput', (2400, 0))

    # ------------------------------------------------------------------
    # Per-corner topology, resolved once (not per propagation step)
    # ------------------------------------------------------------------
    corner_index = _new_node(nodes, 'GeometryNodeInputIndex', (-2400, -300))
    my_vertex = _new_node(nodes, 'GeometryNodeVertexOfCorner', (-2200, -300))
    links.new(corner_index.outputs['Index'], my_vertex.inputs['Corner Index'])
    own_smooth = _new_node(nodes, 'GeometryNodeInputShadeSmooth', (-2200, -600))
    edges = _new_node(nodes, 'GeometryNodeEdgesOfCorner', (-2200, -750))
    links.new(corner_index.outputs['Index'], edges.inputs['Corner Index'])

    # Barrier field (edge domain): angle over threshold or marked sharp
    edge_angle = _new_node(nodes, 'GeometryNodeInputMeshEdgeAngle', (-2200, -950))
    angle_over = _new_node(nodes, 'ShaderNodeMath', (-2050, -950),
                           operation='GREATER_THAN')
    links.new(edge_angle.outputs['Unsigned Angle'], angle_over.inputs[0])
    links.new(group_in.outputs['Angle'], angle_over.inputs[1])
    sharp_attr = _new_node(nodes, 'GeometryNodeInputNamedAttribute', (-2200, -1100),
                           data_type='BOOLEAN')
    sharp_attr.inputs['Name'].default_value = "sharp_edge"
    barrier = _new_node(nodes, 'FunctionNodeBooleanMath', (-1900, -1000),
                        operation='OR')
    links.new(angle_over.outputs['Value'], barrier.inputs[0])
    links.new(sharp_attr.outputs['Attribute'], barrier.inputs[1])

    is_smooth = _new_node(nodes, 'GeometryNodeInputShadeSmooth', (-2200, -1250))

    def sample(data_type, domain, geometry, value_socket, index_socket, x, y):
        node = _new_node(nodes, 'GeometryNodeSampleIndex', (x, y),
                         data_type=data_type, domain=domain)
        links.new(geometry, node.inputs['Geometry'])
        links.new(value_socket, node.inputs['Value'])
        links.new(index_socket, node.inputs['Index'])
        return node.outputs['Value']

    def compare_int(operation, a_socket, b_socket, x, y, b_const=None):
        node = _new_node(nodes, 'FunctionNodeCompare', (x, y),
                         data_type='INT', operation=operation)
        links.new(a_socket, _enabled_input(node, 'A'))
        if b_socket is not None:
            links.new(b_socket, _enabled_input(node, 'B'))
        else:
            _enabled_input(node, 'B').default_value = b_const
        return node.outputs['Result']

    def switch_int(condition, true_socket, false_socket, x, y):
        node = _new_node(nodes, 'GeometryNodeSwitch', (x, y), input_type='INT')
        links.new(condition, node.inputs['Switch'])
        links.new(true_socket, node.inputs['True'])
        links.new(false_socket, node.inputs['False'])
        return node.outputs['Output']

    def bool_and(a, b, x, y):
        node = _new_node(nodes, 'FunctionNodeBooleanMath', (x, y), operation='AND')
        links.new(a, node.inputs[0])
        links.new(b, node.inputs[1])
        return node.outputs['Boolean']

    raw_geo = group_in.outputs['Geometry']

    # Own corner on the previous edge is the face's previous corner
    prev_corner = _new_node(nodes, 'GeometryNodeOffsetCornerInFace',
                            (-2050, -750))
    links.new(corner_index.outputs['Index'], prev_corner.inputs['Corner Index'])
    prev_corner.inputs['Offset'].default_value = -1

    def resolve_neighbor(edge_socket, own_corner_socket, walk_offset, y):
        """Corner across edge_socket at the same vertex (own index if none).

        Corners of Edge yields one corner per face using the edge (the corner
        whose corner-edge it is). With consistent winding the neighbor face's
        corner sits at a known loop position relative to this vertex, so
        walk_offset steps inside its face land on the same-vertex corner
        (0 for the previous edge, +1 for the next edge). A vertex check
        guards flipped/non-manifold geometry by degrading to no neighbor.
        """
        barrier_here = sample('BOOLEAN', 'EDGE', raw_geo,
                              barrier.outputs['Boolean'], edge_socket,
                              -1750, y)
        passable = _new_node(nodes, 'FunctionNodeBooleanMath', (-1600, y),
                             operation='NOT')
        links.new(barrier_here, passable.inputs[0])

        x = -1450
        first = _new_node(nodes, 'GeometryNodeCornersOfEdge', (x, y))
        links.new(edge_socket, first.inputs['Edge Index'])
        second = _new_node(nodes, 'GeometryNodeCornersOfEdge', (x, y - 150))
        links.new(edge_socket, second.inputs['Edge Index'])
        second.inputs['Sort Index'].default_value = 1

        first_is_own = compare_int('EQUAL', first.outputs['Corner Index'],
                                   own_corner_socket, x + 170, y)
        other = switch_int(first_is_own, second.outputs['Corner Index'],
                           first.outputs['Corner Index'], x + 340, y)
        if walk_offset:
            walked = _new_node(nodes, 'GeometryNodeOffsetCornerInFace',
                               (x + 510, y))
            links.new(other, walked.inputs['Corner Index'])
            walked.inputs['Offset'].default_value = walk_offset
            neighbor = walked.outputs['Corner Index']
        else:
            neighbor = other

        nbr_vert = _new_node(nodes, 'GeometryNodeVertexOfCorner',
                             (x + 680, y))
        links.new(neighbor, nbr_vert.inputs['Corner Index'])
        at_vertex = compare_int('EQUAL', nbr_vert.outputs['Vertex Index'],
                                my_vertex.outputs['Vertex Index'],
                                x + 850, y)
        exists = compare_int('GREATER_THAN', first.outputs['Total'], None,
                             x + 850, y - 150, b_const=1)
        nbr_face = _new_node(nodes, 'GeometryNodeFaceOfCorner',
                             (x + 680, y - 300))
        links.new(neighbor, nbr_face.inputs['Corner Index'])
        nbr_smooth = sample('BOOLEAN', 'FACE', raw_geo,
                            is_smooth.outputs['Smooth'],
                            nbr_face.outputs['Face Index'], x + 850, y - 300)

        valid = bool_and(at_vertex, exists, x + 1020, y)
        valid = bool_and(valid, nbr_smooth, x + 1120, y)
        valid = bool_and(valid, own_smooth.outputs['Smooth'], x + 1220, y)
        valid = bool_and(valid, passable.outputs['Boolean'], x + 1320, y)
        return switch_int(valid, neighbor, corner_index.outputs['Index'],
                          x + 1490, y)

    nbr_a = resolve_neighbor(edges.outputs['Next Edge Index'],
                             corner_index.outputs['Index'], 1, -800)
    nbr_b = resolve_neighbor(edges.outputs['Previous Edge Index'],
                             prev_corner.outputs['Corner Index'], 0, -1400)

    # ------------------------------------------------------------------
    # Store init label + neighbors, then propagate min labels
    # ------------------------------------------------------------------
    geo = raw_geo
    for name, value in ((_LABEL_ATTR, corner_index.outputs['Index']),
                        (_NEIGHBOR_ATTRS[0], nbr_a),
                        (_NEIGHBOR_ATTRS[1], nbr_b)):
        store = _new_node(nodes, 'GeometryNodeStoreNamedAttribute',
                          (-750 + 160 * (name != _LABEL_ATTR), 0),
                          data_type='INT', domain='CORNER')
        store.inputs['Name'].default_value = name
        links.new(geo, store.inputs['Geometry'])
        links.new(value, store.inputs['Value'])
        geo = store.outputs['Geometry']

    repeat_in = _new_node(nodes, 'GeometryNodeRepeatInput', (-300, 0))
    repeat_out = _new_node(nodes, 'GeometryNodeRepeatOutput', (500, 0))
    repeat_in.pair_with_output(repeat_out)
    repeat_in.inputs['Iterations'].default_value = _PROPAGATION_STEPS
    links.new(geo, repeat_in.inputs['Geometry'])
    zone_geo = repeat_in.outputs['Geometry']

    zone_label = _new_node(nodes, 'GeometryNodeInputNamedAttribute', (-250, -400),
                           data_type='INT')
    zone_label.inputs['Name'].default_value = _LABEL_ATTR

    def gather_label(index_socket, x, y):
        return sample('INT', 'CORNER', zone_geo,
                      zone_label.outputs['Attribute'], index_socket, x, y)

    def int_min(a, b, x, y):
        node = _new_node(nodes, 'FunctionNodeIntegerMath', (x, y),
                         operation='MINIMUM')
        links.new(a, node.inputs[0])
        links.new(b, node.inputs[1])
        return node.outputs['Value']

    neighbor_labels = []
    for i, name in enumerate(_NEIGHBOR_ATTRS):
        attr = _new_node(nodes, 'GeometryNodeInputNamedAttribute',
                         (-250, -550 - i * 150), data_type='INT')
        attr.inputs['Name'].default_value = name
        neighbor_labels.append(gather_label(attr.outputs['Attribute'],
                                            -50, -550 - i * 150))
    jump = gather_label(zone_label.outputs['Attribute'], -50, -400)

    best = int_min(zone_label.outputs['Attribute'], jump, 130, -400)
    best = int_min(best, neighbor_labels[0], 230, -450)
    best = int_min(best, neighbor_labels[1], 330, -500)

    step_store = _new_node(nodes, 'GeometryNodeStoreNamedAttribute', (450, -200),
                           data_type='INT', domain='CORNER')
    step_store.inputs['Name'].default_value = _LABEL_ATTR
    links.new(zone_geo, step_store.inputs['Geometry'])
    links.new(best, step_store.inputs['Value'])
    links.new(step_store.outputs['Geometry'], repeat_out.inputs['Geometry'])
    labeled_geo = repeat_out.outputs['Geometry']

    # ------------------------------------------------------------------
    # Face-weighted normals accumulated per fan
    # ------------------------------------------------------------------
    fan_label = _new_node(nodes, 'GeometryNodeInputNamedAttribute', (600, -400),
                          data_type='INT')
    fan_label.inputs['Name'].default_value = _LABEL_ATTR

    # Face normal/area pinned to the FACE domain: evaluated on a corner this
    # interpolates the owning face's value
    normal = _new_node(nodes, 'GeometryNodeInputNormal', (600, -600))
    face_normal = _new_node(nodes, 'GeometryNodeFieldOnDomain', (750, -600),
                            data_type='FLOAT_VECTOR', domain='FACE')
    links.new(normal.outputs['True Normal'], face_normal.inputs['Value'])
    area = _new_node(nodes, 'GeometryNodeInputMeshFaceArea', (600, -800))
    face_area = _new_node(nodes, 'GeometryNodeFieldOnDomain', (750, -800),
                          data_type='FLOAT', domain='FACE')
    links.new(area.outputs['Area'], face_area.inputs['Value'])

    exponent = _new_node(nodes, 'ShaderNodeMath', (750, -1000),
                         operation='MULTIPLY')
    links.new(group_in.outputs['Face Influence'], exponent.inputs[0])
    exponent.inputs[1].default_value = _MAX_EXPONENT

    def accumulate_fan_normal(weight_socket, x, y):
        """normalize( sum of weight * face_normal over each fan's corners )"""
        scaled = _new_node(nodes, 'ShaderNodeVectorMath', (x, y),
                           operation='SCALE')
        links.new(face_normal.outputs['Value'], scaled.inputs[0])
        links.new(weight_socket, scaled.inputs['Scale'])
        acc = _new_node(nodes, 'GeometryNodeAccumulateField', (x + 170, y),
                        data_type='FLOAT_VECTOR', domain='CORNER')
        links.new(scaled.outputs['Vector'], acc.inputs['Value'])
        links.new(fan_label.outputs['Attribute'], _input(acc, 'Group Index'))
        normalize = _new_node(nodes, 'ShaderNodeVectorMath', (x + 340, y),
                              operation='NORMALIZE')
        links.new(acc.outputs['Total'], normalize.inputs[0])
        return normalize.outputs['Vector']

    # Sum Coplanar on: plane groups compete by total area via dot-sharpening
    fan_normal = accumulate_fan_normal(face_area.outputs['Value'], 900, -500)
    for i in range(_SHARPEN_PASSES):
        x = 1400 + i * 850
        dot = _new_node(nodes, 'ShaderNodeVectorMath', (x, -700),
                        operation='DOT_PRODUCT')
        links.new(face_normal.outputs['Value'], dot.inputs[0])
        links.new(fan_normal, dot.inputs[1])
        clamped = _new_node(nodes, 'ShaderNodeMath', (x + 170, -700),
                            operation='MAXIMUM')
        links.new(dot.outputs['Value'], clamped.inputs[0])
        clamped.inputs[1].default_value = 0.0
        powered = _new_node(nodes, 'ShaderNodeMath', (x + 340, -700),
                            operation='POWER')
        links.new(clamped.outputs['Value'], powered.inputs[0])
        links.new(exponent.outputs['Value'], powered.inputs[1])
        weight = _new_node(nodes, 'ShaderNodeMath', (x + 510, -700),
                           operation='MULTIPLY')
        links.new(powered.outputs['Value'], weight.inputs[0])
        links.new(face_area.outputs['Value'], weight.inputs[1])
        fan_normal = accumulate_fan_normal(weight.outputs['Value'],
                                           x + 680, -500)

    # Sum Coplanar off: faces compete individually — weight each face by its
    # share of the fan's area raised to the exponent, twice
    weight_socket = face_area.outputs['Value']
    single_normal = None
    for i in range(2):
        x = 1400 + i * 850
        total = _new_node(nodes, 'GeometryNodeAccumulateField', (x, -1200),
                          data_type='FLOAT', domain='CORNER')
        links.new(weight_socket, total.inputs['Value'])
        links.new(fan_label.outputs['Attribute'], _input(total, 'Group Index'))
        ratio = _new_node(nodes, 'ShaderNodeMath', (x + 170, -1200),
                          operation='DIVIDE')
        links.new(weight_socket, ratio.inputs[0])
        links.new(total.outputs['Total'], ratio.inputs[1])
        powered = _new_node(nodes, 'ShaderNodeMath', (x + 340, -1200),
                            operation='POWER')
        links.new(ratio.outputs['Value'], powered.inputs[0])
        links.new(exponent.outputs['Value'], powered.inputs[1])
        weight = _new_node(nodes, 'ShaderNodeMath', (x + 510, -1200),
                           operation='MULTIPLY')
        links.new(face_area.outputs['Value'], weight.inputs[0])
        links.new(powered.outputs['Value'], weight.inputs[1])
        weight_socket = weight.outputs['Value']
        single_normal = accumulate_fan_normal(weight_socket, x + 680, -1200)

    # Two Set Mesh Normal nodes behind a geometry switch: geometry branches
    # are lazy, so only the selected variant's fields are ever evaluated
    set_on = _new_node(nodes, 'GeometryNodeSetMeshNormal', (1900, 100),
                       mode='FREE', domain='CORNER')
    links.new(labeled_geo, set_on.inputs['Mesh'])
    links.new(fan_normal, set_on.inputs['Custom Normal'])
    set_off = _new_node(nodes, 'GeometryNodeSetMeshNormal', (1900, -150),
                        mode='FREE', domain='CORNER')
    links.new(labeled_geo, set_off.inputs['Mesh'])
    links.new(single_normal, set_off.inputs['Custom Normal'])

    choose = _new_node(nodes, 'GeometryNodeSwitch', (2050, 0),
                       input_type='GEOMETRY')
    links.new(group_in.outputs['Sum Coplanar'], choose.inputs['Switch'])
    links.new(set_on.outputs['Mesh'], choose.inputs['True'])
    links.new(set_off.outputs['Mesh'], choose.inputs['False'])

    geo = choose.outputs['Output']
    for i, name in enumerate((_LABEL_ATTR,) + _NEIGHBOR_ATTRS):
        cleanup = _new_node(nodes, 'GeometryNodeRemoveAttribute',
                            (2150 + i * 80, 0))
        links.new(geo, cleanup.inputs['Geometry'])
        cleanup.inputs['Name'].default_value = name
        geo = cleanup.outputs['Geometry']
    links.new(geo, group_out.inputs['Geometry'])
    ng["mt_fwn_version"] = _GROUP_VERSION
    return ng


def _group_is_current(ng):
    """True if the cached node group was built by this addon version."""
    return ng.get("mt_fwn_version") == _GROUP_VERSION


def ensure_fwn_node_group():
    # A group saved under the old name is by definition a stale build
    legacy = bpy.data.node_groups.get(_LEGACY_GROUP_NAME)
    if legacy is not None:
        bpy.data.node_groups.remove(legacy)

    ng = bpy.data.node_groups.get(FWN_GROUP_NAME)
    if ng is not None and not _group_is_current(ng):
        # Stale build from an older addon version — replace it
        bpy.data.node_groups.remove(ng)
        ng = None
    if ng is None:
        ng = _build_fwn_node_group()
    return ng


def add_fwn_modifier(obj, angle_radians=math.radians(60.0), face_influence=1.0,
                     sum_coplanar=True):
    """Add (or update) the coplanar-summing FWN modifier on obj.

    The group handles smooth-by-angle itself (fan splitting), so no separate
    Smooth by Angle modifier is needed.
    """
    ng = ensure_fwn_node_group()
    mod = obj.modifiers.get(FWN_MODIFIER_NAME)
    if mod is None:
        # Pick up a modifier added by an older addon version under the old name
        mod = obj.modifiers.get(_LEGACY_MODIFIER_NAME)
        if mod is not None:
            mod.name = FWN_MODIFIER_NAME
    if mod is not None and (mod.type != 'NODES' or mod.node_group is not ng):
        obj.modifiers.remove(mod)
        mod = None
    if mod is None:
        mod = obj.modifiers.new(FWN_MODIFIER_NAME, 'NODES')
    mod.node_group = ng

    ok = utilities.set_gn_socket(mod, "Angle", angle_radians)
    ok = utilities.set_gn_socket(mod, "Face Influence", face_influence) and ok
    ok = utilities.set_gn_socket(mod, "Sum Coplanar", sum_coplanar) and ok
    if not ok:
        print("FWN modifier added but could not set all inputs.")

    print(f"Modifier '{FWN_MODIFIER_NAME}' added "
          f"(angle {math.degrees(angle_radians):.1f}°, "
          f"influence {face_influence:.2f}, "
          f"sum coplanar {sum_coplanar}).")
    return mod
