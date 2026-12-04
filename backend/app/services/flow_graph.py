"""Module 21 §3 — validations déterministes, appliquées à l'enregistrement et au déploiement :
pas de cycle dans `flow_edges` (ARRET_edges, intra-flux) ; pas de référence récursive dans la
fermeture `FLOW -> FLOW -> ...` ni `domaine -> projet -> domaine` ; portées autorisées
(`child` = DATASET seulement, `layer_master` = FLOW(child) de sa couche, `project_master` =
FLOW(layer_master|child) de son projet, `domain` = PROJECT du domaine) ; suppression d'un flux
référencé ailleurs bloquée.

Fonctions pures (mêmes patron que run_scope.py) : pas d'accès DB ici, les appelants (routes
étape 2, flow_crud.py, migration/backfill) fournissent les listes déjà chargées. Ça les rend
testables sans base et réutilisables aussi bien au moment de l'enregistrement qu'au déploiement.
"""
from app.models.flow import Flow, FlowNode, FlowNodeKind, FlowScope

# Quels kinds de nœud une portée de flux accepte (§3 "Portées autorisées").
ALLOWED_NODE_KINDS: dict[FlowScope, frozenset[FlowNodeKind]] = {
    FlowScope.child: frozenset({FlowNodeKind.DATASET}),
    FlowScope.layer_master: frozenset({FlowNodeKind.FLOW}),
    FlowScope.project_master: frozenset({FlowNodeKind.FLOW}),
    FlowScope.domain: frozenset({FlowNodeKind.PROJECT}),
}


class FlowGraphError(Exception):
    """Levée par une violation de validation — les appelants (routes étape 2) la traduisent en
    422 structuré (code, nœud fautif, message fr) ; `code` est un slug stable, jamais traduit,
    pour que le frontend puisse brancher dessus sans parser `message`."""

    def __init__(self, code: str, message: str, node_id: int | None = None):
        self.code = code
        self.message = message
        self.node_id = node_id
        super().__init__(message)


def validate_node_scope(flow: Flow, node_kind: FlowNodeKind, ref_flow: Flow | None = None) -> None:
    """Un nœud DATASET n'a sa place que dans un canvas enfant, un nœud FLOW que dans un Master
    Flow (de couche ou de projet), un nœud PROJECT que dans un flux de domaine. `ref_flow` est
    obligatoire (et vérifié) quand node_kind=FLOW : un Master Flow de couche ne référence que le
    canvas enfant de SA PROPRE couche ; un Master Flow projet ne référence qu'un Master Flow de
    couche ou un canvas enfant de SON PROPRE projet (§3)."""
    allowed = ALLOWED_NODE_KINDS[flow.scope]
    if node_kind not in allowed:
        raise FlowGraphError(
            "invalid_scope",
            f"Un flux de portée « {flow.scope.value} » ne peut pas contenir de nœud {node_kind.value}.",
        )
    if node_kind != FlowNodeKind.FLOW:
        return
    if ref_flow is None:
        raise FlowGraphError("invalid_scope", "Un nœud FLOW doit référencer un flux existant.")
    if flow.scope == FlowScope.layer_master:
        if ref_flow.scope != FlowScope.child or ref_flow.layer_id != flow.layer_id:
            raise FlowGraphError(
                "invalid_scope",
                "Un Master Flow de couche ne peut référencer qu'un canvas enfant de sa propre couche.",
            )
    elif flow.scope == FlowScope.project_master:
        if ref_flow.scope not in (FlowScope.layer_master, FlowScope.child) or ref_flow.project_id != flow.project_id:
            raise FlowGraphError(
                "invalid_scope",
                "Un Master Flow projet ne peut référencer qu'un Master Flow de couche ou un canvas enfant de son propre projet.",
            )


def validate_domain_node_scope(flow: Flow, ref_project_domain_id: int | None) -> None:
    """Un flux de domaine ne référence (kind=PROJECT) qu'un projet rattaché à CE domaine —
    couvre 'domaine -> projet -> domaine' : un projet d'un AUTRE domaine ne peut pas apparaître
    dans ce canvas, donc aucune boucle inter-domaines ne peut se former par ce chemin."""
    if flow.scope != FlowScope.domain:
        raise FlowGraphError("invalid_scope", "Seul un flux de portée « domain » peut contenir un nœud PROJECT.")
    if ref_project_domain_id != flow.domain_id:
        raise FlowGraphError(
            "invalid_scope",
            "Un flux de domaine ne peut référencer qu'un projet déjà rattaché à ce même domaine.",
        )


def _reachable(edges: dict[int, set[int]], start: int) -> set[int]:
    seen: set[int] = set()
    stack = [start]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(edges.get(cur, ()))
    return seen


def would_create_reference_cycle(edges: dict[int, set[int]], from_flow_id: int, to_flow_id: int) -> bool:
    """`edges` = pour chaque flow_id, l'ensemble des flow_id référencés par ses nœuds FLOW
    (ref_flow_id) — la fermeture `FLOW -> FLOW -> ...` du §3. True si AJOUTER un nœud FLOW dans
    `from_flow_id` référençant `to_flow_id` fermerait un cycle : auto-référence directe
    (from == to) ou indirecte (`to_flow_id` peut déjà atteindre `from_flow_id` par des
    références FLOW existantes ailleurs, ex. A->B->C->A)."""
    if from_flow_id == to_flow_id:
        return True
    return from_flow_id in _reachable(edges, to_flow_id)


def build_reference_edges(flow_nodes: list[FlowNode]) -> dict[int, set[int]]:
    """Construit la map flow_id -> {flow_id référencés} attendue par
    would_create_reference_cycle, à partir de la liste brute des flow_nodes (kind=FLOW) d'un
    projet (ou d'un domaine)."""
    edges: dict[int, set[int]] = {}
    for node in flow_nodes:
        if node.kind == FlowNodeKind.FLOW and node.ref_flow_id is not None:
            edges.setdefault(node.flow_id, set()).add(node.ref_flow_id)
    return edges


def find_edge_cycle(node_ids: list[int], edges: list[tuple[int, int]]) -> list[int] | None:
    """Cycle de `flow_edges` AU SEIN d'un même flux (graphe nœud -> nœud, pas la fermeture
    FLOW -> FLOW ci-dessus) : DFS classique à trois couleurs, retourne le chemin du cycle
    trouvé (liste de node_id) ou None si le graphe est bien un DAG."""
    adjacency: dict[int, list[int]] = {n: [] for n in node_ids}
    for a, b in edges:
        adjacency.setdefault(a, []).append(b)

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {n: WHITE for n in node_ids}
    path: list[int] = []

    def visit(n: int) -> list[int] | None:
        color[n] = GRAY
        path.append(n)
        for nxt in adjacency.get(n, ()):
            if color.get(nxt, WHITE) == GRAY:
                return path[path.index(nxt):] + [nxt]
            if color.get(nxt, WHITE) == WHITE:
                found = visit(nxt)
                if found is not None:
                    return found
        color[n] = BLACK
        path.pop()
        return None

    for n in node_ids:
        if color[n] == WHITE:
            found = visit(n)
            if found is not None:
                return found
    return None


def referencing_parents(flow_nodes: list[FlowNode], target_flow_id: int) -> list[int]:
    """flow_id de chaque flux qui contient aujourd'hui un nœud FLOW pointant vers
    `target_flow_id` — 'Supprimer un flux référencé ailleurs est bloqué (409 avec la liste des
    parents)' (§3). Liste vide = suppression sûre."""
    return sorted({
        n.flow_id for n in flow_nodes
        if n.kind == FlowNodeKind.FLOW and n.ref_flow_id == target_flow_id
    })
