"""Compute Blueprint canvas positions without changing its execution graph."""
from collections import defaultdict, deque
from collections.abc import Mapping
from statistics import mean, median

from automation_studio.blueprint_v2.models import BlueprintV2Project, Position


def _execution_layers(ids, neighbors, entry):
    # Ignore DFS return edges for the layout only, keeping loop bodies in
    # execution order even when the saved graph has a back edge.
    visited, active, order = set(), set(), []
    forward = {node: [] for node in ids}
    for start in sorted(ids, key=lambda node: (node != entry, node)):
        if start in visited:
            continue
        visited.add(start)
        active.add(start)
        stack = [(start, iter(sorted(neighbors[start])))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                stack.pop()
                active.remove(node)
                order.append(node)
            elif child not in active:
                forward[node].append(child)
                if child not in visited:
                    visited.add(child)
                    active.add(child)
                    stack.append((child, iter(sorted(neighbors[child]))))

    layers = dict.fromkeys(ids, 0)
    for node in reversed(order):
        for child in forward[node]:
            layers[child] = max(layers[child], layers[node] + 1)
    return layers


def _ordered_lane(lane, columns, bounds, neighbors):
    """Repeatedly order cards by the center of their neighbors in the sweep direction."""
    ordered = {column: sorted(nodes) for column, nodes in sorted(lane.items())}
    centers = {}

    def pack(column):
        top = 0.0
        for node in ordered[column]:
            height = bounds[node][3]
            centers[node] = top + height / 2
            top += height + 32.0

    for column in ordered:
        pack(column)
    for direction in (1, -1, 1, -1, 1, -1):
        for column in sorted(ordered, reverse=direction < 0):
            def barycenter(node):
                anchors = [centers[peer] for peer in sorted(neighbors[node])
                           if peer in centers and direction * (column - columns[peer]) > 0]
                return (mean(anchors) if anchors else centers[node], centers[node])

            ordered[column].sort(key=barycenter)
            pack(column)
    return ordered, centers


def arrange_blueprint(
    project: BlueprintV2Project,
    bounds: Mapping[str, tuple[float, float, float, float]],
) -> tuple[dict[str, Position], dict[str, Position]]:
    """Return object and group positions using each card's local (x, y, w, h)."""
    ids = project.node_map().keys() | project.subblueprint_instance_map().keys()
    outgoing = {node: set() for node in ids}
    providers = {node: set() for node in ids}
    consumers = {node: set() for node in ids}
    neighbors = {node: set() for node in ids}
    supplying, executing = set(), set()
    for edge in project.edges:
        if not edge.enabled or edge.src_node not in ids or edge.dst_node not in ids:
            continue
        neighbors[edge.src_node].add(edge.dst_node)
        neighbors[edge.dst_node].add(edge.src_node)
        if edge.kind == "exec":
            outgoing[edge.src_node].add(edge.dst_node)
            executing.update((edge.src_node, edge.dst_node))
        elif edge.kind in {"data", "resource"}:
            providers[edge.dst_node].add(edge.src_node)
            consumers[edge.src_node].add(edge.dst_node)
            supplying.add(edge.src_node)
    if project.entry_node in ids:
        executing.add(project.entry_node)
    layers = _execution_layers(executing, outgoing, project.entry_node)
    columns = {node: 2 * layers.get(node, 0) + 1 for node in executing | (ids - supplying)}
    shared = {node for node in supplying - executing if len(consumers[node]) > 1}
    columns.update(dict.fromkeys(shared, -1))
    for consumer in sorted(columns, key=lambda node: (columns[node], node)):
        provider_column = columns[consumer] - 1
        pending = deque(sorted(providers[consumer]))
        while pending:
            node = pending.popleft()
            if node not in columns:
                columns[node] = provider_column
                pending.extend(sorted(providers[node]))
    for node in ids - columns.keys():
        columns[node] = 1

    # Keep an authored resource-only group intact beside the flow. Giving it
    # a full horizontal lane above the flow makes its edges fan out downward.
    resource_groups = sorted((group for group in project.groups
                              if group.node_ids and set(group.node_ids) <= supplying - executing),
                             key=lambda group: group.id)
    resource_group_ids = {group.id for group in resource_groups}
    grouped_suppliers = {node for group in resource_groups for node in group.node_ids}
    for node in grouped_suppliers:
        columns[node] = -1

    widths = defaultdict(float)
    for node, column in columns.items():
        widths[column] = max(widths[column], bounds[node][2])
    if resource_groups:
        widths[-1] = max(widths[-1], max(group.width for group in resource_groups) - 40.0)
    offsets, left = {}, 40.0
    for column, width in sorted(widths.items()):
        offsets[column] = left
        left += width + 108.0

    lane_for = {}
    for group in project.groups:
        for member in group.node_ids:
            lane_for.setdefault(member, group.id)
    lanes = defaultdict(lambda: defaultdict(list))
    for node, column in columns.items():
        lanes[lane_for.get(node)][column].append(node)

    groups = [None, *sorted(project.groups, key=lambda item: (
        min((columns[node] for node in item.node_ids if node in columns), default=float("inf")), item.id,
    ))]
    groups = [group for group in groups if group is None or group.id not in resource_group_ids]
    layouts = {group.id if group else None: _ordered_lane(
        lanes[group.id if group else None], columns, bounds, neighbors,
    ) for group in groups}
    lane_ranks = {group.id if group else None: i for i, group in enumerate(groups)}
    # A shared producer's order reflects all of its consumers, including those
    # in other visual groups.
    consumer_order = {
        node: (lane_ranks[group], center)
        for group, (_, centers) in layouts.items() for node, center in centers.items()
    }
    positions, group_positions = {}, {}
    top = 40.0
    # Standalone shared providers use the same column below the grouped
    # suppliers, so those providers don't intersect any resource frames.
    left_column_nodes = []
    # Separate group lanes keep frames clear of unrelated cards. Frames keep
    # their authored sizes, so even a wide or empty frame reserves its lane.
    for group in groups:
        lane, centers = layouts[group.id if group else None]
        if group is None and not lane:
            continue
        inner_top = top + 52.0 if group else top
        bottom = inner_top
        for column, nodes in lane.items():
            if column == -1:
                if resource_groups and group is None:
                    left_column_nodes.extend(nodes)
                    continue
                def shared_order(node):
                    targets = sorted(consumer_order[peer] for peer in consumers[node] & consumer_order.keys())
                    return targets[len(targets) // 2] if targets else (len(groups), 0.0)

                nodes.sort(key=shared_order)
            y = inner_top
            for node in nodes:
                x_offset, y_offset, _, height = bounds[node]
                anchors = [centers[peer] for peer in sorted(neighbors[node])
                           if peer in centers and (columns[peer] > column if node not in executing
                                                   else columns[peer] < column and peer in executing)]
                if anchors and column != -1:
                    y = max(y, inner_top + median(anchors) - height / 2)
                positions[node] = Position(offsets[column] - x_offset, y - y_offset)
                bottom = max(bottom, y + height)
                y += height + 32.0
        if group:
            frame_left = min((offsets[column] for column in lane), default=40.0) - 40.0
            group_positions[group.id] = Position(frame_left, top)
            bottom = max(bottom + 44.0, top + group.height)
        top = bottom + 72.0
    if resource_groups:
        flow_centers = {
            node: (pos.x + bounds[node][0] + bounds[node][2] / 2,
                   pos.y + bounds[node][1] + bounds[node][3] / 2)
            for node, pos in positions.items() if columns[node] > -1
        }
        side_nodes = grouped_suppliers | set(left_column_nodes)
        targets = {node: [flow_centers[peer] for peer in sorted(consumers[node] & flow_centers.keys())]
                   for node in side_nodes}
        anchor_ys = [median(y for _, y in targets[node]) for node in grouped_suppliers if targets[node]]
        side_y = 40.0
        if anchor_ys:
            height = sum(bounds[node][3] + 20.0 for node in grouped_suppliers)
            side_y = min(side_y, median(anchor_ys) - height / 2)
        rows = [(group, sorted(lanes[group.id][-1])) for group in resource_groups]
        rows.append((None, left_column_nodes))
        for group, nodes in rows:
            if group:
                group_positions[group.id] = Position(0.0, side_y - 52.0)

            def side_order(node):
                # Order by median consumer height, with less pull from far columns.
                heights = [(y - side_y) / (x - offsets[-1]) ** 0.5 for x, y in targets[node]]
                return (median(heights) if heights else float("inf"), node)

            nodes.sort(key=side_order)
            for node in nodes:
                x_offset, y_offset, _, height = bounds[node]
                positions[node] = Position(offsets[-1] - x_offset, side_y - y_offset)
                side_y += height + 20.0
            if group:
                side_y = max(side_y + 60.0, group_positions[group.id].y + group.height + 124.0)
    return positions, group_positions
