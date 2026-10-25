"""M41: the dependency graph — lineage as a queryable DAG.

Every registry artifact carries its parents; `build_graph` turns that
into a name-level DAG, `detect_cycles` guards the acyclicity invariant,
`topological_order` produces build order, and `dependencies` /
`dependents` answer the two questions that matter: what does this need,
and what breaks if this changes?
"""


def build_graph(registry) -> dict:
    """{name: [parent names]} from registry lineage. Artifacts whose
    parents are raw ids without names (e.g. anonymous content) are
    skipped as graph roots."""
    graph = {}
    for art in registry.all_artifacts():
        name = art["name"]
        parents = []
        for parent in art["lineage"].get("parents", []):
            parent_art = registry.by_id(parent)
            if parent_art is not None:
                parents.append(parent_art["name"])
        graph.setdefault(name, parents)
    return graph


def detect_cycles(graph) -> list:
    """Every cycle in the graph (empty for a healthy registry — the
    checker guards the invariant anyway)."""
    cycles = []
    state = {}

    def visit(node, stack):
        if state.get(node) == 2:
            return
        if state.get(node) == 1:
            cycle = stack[stack.index(node):]
            cycles.append(cycle)
            return
        state[node] = 1
        for parent in graph.get(node, []):
            visit(parent, stack + [node])
        state[node] = 2

    for node in graph:
        visit(node, [])
    return cycles


def topological_order(graph) -> list:
    """Parents before children (a valid build order). Raises on cycles."""
    if detect_cycles(graph):
        raise ValueError("graph has cycles — no topological order")
    order = []
    seen = set()

    def visit(node):
        if node in seen:
            return
        seen.add(node)
        for parent in graph.get(node, []):
            visit(parent)
        order.append(node)

    for node in graph:
        visit(node)
    return order


def dependencies(graph, name) -> set:
    """Transitive parents: everything `name` was built from."""
    reverse = {node: [] for node in graph}
    for node, parents in graph.items():
        for parent in parents:
            reverse.setdefault(parent, []).append(node)
    # walking "dependents of parents" is wrong; do a direct parent walk
    seen = set()
    stack = list(graph.get(name, []))
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(graph.get(node, []))
    return seen


def dependents(graph, name) -> set:
    """Transitive children: everything that would be affected if `name`
    changed (or had to be rebuilt)."""
    children = {}
    for node, parents in graph.items():
        for parent in parents:
            children.setdefault(parent, []).append(node)
    seen = set()
    stack = list(children.get(name, []))
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(children.get(node, []))
    return seen
