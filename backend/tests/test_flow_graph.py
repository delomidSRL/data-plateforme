"""Module 21 étape 1 — tests unitaires de app/services/flow_graph.py (§5 étape 1, « Définition
du terminé ») : auto-référence, cycle indirect A->B->C->A, portée invalide, suppression d'un
flux référencé. Fonctions pures, pas de DB — utilise des objets `Flow`/`FlowNode` non persistés
(id assignés à la main), exactement comme flow_graph.py les consomme.

Pas de pytest dans ce dépôt (voir requirements.txt) — script autonome, même patron `check()`
que les vérifications de scratch de cette session.

Usage : .venv/Scripts/python.exe tests/test_flow_graph.py   (depuis backend/)
"""
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.models.flow import Flow, FlowNode, FlowNodeKind, FlowScope  # noqa: E402
from app.services import flow_graph  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool) -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}")


def flow(id_: int, scope: FlowScope, *, project_id: int | None = 1, layer_id: int | None = None, domain_id: int | None = None) -> Flow:
    f = Flow(scope=scope, project_id=project_id, layer_id=layer_id, domain_id=domain_id, name=f"flow-{id_}")
    f.id = id_
    return f


def node(flow_id: int, kind: FlowNodeKind, *, ref_flow_id: int | None = None, dataset_id: int | None = None) -> FlowNode:
    return FlowNode(flow_id=flow_id, kind=kind, ref_flow_id=ref_flow_id, dataset_id=dataset_id)


# --- 1. auto-référence : un flux ne peut pas se référencer lui-même ---
edges_self = flow_graph.build_reference_edges([])  # aucune référence existante encore
check(
    "auto-référence (flux A référençant A lui-même) détectée comme cycle",
    flow_graph.would_create_reference_cycle(edges_self, from_flow_id=10, to_flow_id=10) is True,
)

# --- 2. cycle indirect A -> B -> C -> A ---
# A (id=1) référence déjà B (id=2) ; B référence déjà C (id=3) ; on teste l'ajout de C -> A.
nodes_abc = [
    node(flow_id=1, kind=FlowNodeKind.FLOW, ref_flow_id=2),
    node(flow_id=2, kind=FlowNodeKind.FLOW, ref_flow_id=3),
]
edges_abc = flow_graph.build_reference_edges(nodes_abc)
check(
    "cycle indirect A->B->C->A détecté avant insertion (fermeture des références)",
    flow_graph.would_create_reference_cycle(edges_abc, from_flow_id=3, to_flow_id=1) is True,
)
check(
    "une référence qui NE ferme PAS de cycle (D->A, D hors chaîne) n'est pas rejetée à tort",
    flow_graph.would_create_reference_cycle(edges_abc, from_flow_id=4, to_flow_id=1) is False,
)

# --- 3. portée invalide ---
child_flow = flow(10, FlowScope.child, layer_id=100)
layer_master_flow = flow(11, FlowScope.layer_master, layer_id=100)
project_master_flow = flow(12, FlowScope.project_master, layer_id=None)

try:
    flow_graph.validate_node_scope(child_flow, FlowNodeKind.FLOW)
    scope_rejected_dataset_in_child = False
except flow_graph.FlowGraphError as exc:
    scope_rejected_dataset_in_child = exc.code == "invalid_scope"
check("un canvas enfant (scope=child) rejette un nœud FLOW (il n'accepte que DATASET)", scope_rejected_dataset_in_child)

try:
    flow_graph.validate_node_scope(layer_master_flow, FlowNodeKind.DATASET)
    scope_rejected_dataset_in_master = False
except flow_graph.FlowGraphError as exc:
    scope_rejected_dataset_in_master = exc.code == "invalid_scope"
check("un Master Flow de couche (scope=layer_master) rejette un nœud DATASET direct", scope_rejected_dataset_in_master)

other_layer_child_flow = flow(20, FlowScope.child, layer_id=999)  # une AUTRE couche
try:
    flow_graph.validate_node_scope(layer_master_flow, FlowNodeKind.FLOW, ref_flow=other_layer_child_flow)
    scope_rejected_cross_layer = False
except flow_graph.FlowGraphError as exc:
    scope_rejected_cross_layer = exc.code == "invalid_scope"
check("un Master Flow de couche rejette la référence à un canvas enfant d'une AUTRE couche", scope_rejected_cross_layer)

other_project_layer_master = flow(21, FlowScope.layer_master, project_id=999, layer_id=999)
try:
    flow_graph.validate_node_scope(project_master_flow, FlowNodeKind.FLOW, ref_flow=other_project_layer_master)
    scope_rejected_cross_project = False
except flow_graph.FlowGraphError as exc:
    scope_rejected_cross_project = exc.code == "invalid_scope"
check("un Master Flow projet rejette la référence à un Master Flow de couche d'un AUTRE projet", scope_rejected_cross_project)

# Un cas VALIDE doit passer sans lever (pas de faux positif).
same_layer_child_flow = flow(10, FlowScope.child, layer_id=100)
try:
    flow_graph.validate_node_scope(layer_master_flow, FlowNodeKind.FLOW, ref_flow=same_layer_child_flow)
    valid_case_accepted = True
except flow_graph.FlowGraphError:
    valid_case_accepted = False
check("un Master Flow de couche référençant le canvas enfant de SA PROPRE couche est accepté", valid_case_accepted)

# --- 4. suppression d'un flux référencé ---
referenced_nodes = [node(flow_id=12, kind=FlowNodeKind.FLOW, ref_flow_id=11)]  # project_master -> layer_master
check(
    "un flux référencé par un autre (ici layer_master référencé par project_master) n'est PAS supprimable",
    flow_graph.referencing_parents(referenced_nodes, target_flow_id=11) == [12],
)
check(
    "un flux non référencé par personne est supprimable (liste vide)",
    flow_graph.referencing_parents(referenced_nodes, target_flow_id=10) == [],
)

# --- cycle d'arêtes intra-flux (find_edge_cycle), complément direct du §3 'pas de cycle dans flow_edges' ---
check(
    "un DAG simple (1->2->3) de flow_edges n'est pas signalé comme cyclique",
    flow_graph.find_edge_cycle([1, 2, 3], [(1, 2), (2, 3)]) is None,
)
check(
    "un cycle d'arêtes intra-flux (1->2->3->1) est détecté",
    flow_graph.find_edge_cycle([1, 2, 3], [(1, 2), (2, 3), (3, 1)]) is not None,
)

print()
if failures:
    print(f"{len(failures)} FAILURE(S):", *failures, sep="\n  - ")
    sys.exit(1)
print("All checks passed.")
