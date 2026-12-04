"""Module 21 — création/suppression de flux/nœuds/arêtes, par-dessus les validations pures de
flow_graph.py. Futur point d'entrée des routes `medallion_flows.py` (étape 2, pas encore
écrites) ; à l'étape 1, exercé uniquement par les tests unitaires
(backend/tests/test_flow_graph.py). Le backfill de la migration a7c4e9b21d35 reste
volontairement indépendant de ce module — voir sa propre docstring : aucune migration de ce
dépôt n'importe `app.*`, pour rester robuste aux évolutions futures de ce service."""
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.flow import Flow, FlowEdge, FlowNode, FlowNodeKind, FlowScope
from app.services import flow_graph


def create_flow(
    db: Session, *, project_id: int | None, domain_id: int | None, layer_id: int | None,
    scope: FlowScope, name: str, description: str | None = None,
) -> Flow:
    flow = Flow(project_id=project_id, domain_id=domain_id, layer_id=layer_id, scope=scope, name=name, description=description)
    db.add(flow)
    db.flush()
    return flow


def add_node(
    db: Session, flow: Flow, *, kind: FlowNodeKind, dataset_id: int | None = None,
    is_ghost: bool = False, ref_flow_id: int | None = None, ref_project_id: int | None = None,
    x: float = 0.0, y: float = 0.0,
) -> FlowNode:
    ref_flow = db.get(Flow, ref_flow_id) if ref_flow_id is not None else None
    try:
        flow_graph.validate_node_scope(flow, kind, ref_flow=ref_flow)
    except flow_graph.FlowGraphError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": exc.code, "message": exc.message}) from exc

    if kind == FlowNodeKind.FLOW and ref_flow_id is not None:
        # La fermeture FLOW -> FLOW se vérifie sur TOUS les nœuds FLOW existants (un cycle peut
        # se fermer via un flux d'un autre projet/couche que celui qu'on édite) — pas seulement
        # ceux de `flow`.
        existing_flow_nodes = db.query(FlowNode).filter(FlowNode.kind == FlowNodeKind.FLOW).all()
        edges = flow_graph.build_reference_edges(existing_flow_nodes)
        if flow_graph.would_create_reference_cycle(edges, flow.id, ref_flow_id):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "reference_cycle", "message": "Cette référence créerait un cycle entre flux (auto-référence ou cycle indirect)."},
            )

    node = FlowNode(flow_id=flow.id, kind=kind, dataset_id=dataset_id, is_ghost=is_ghost, ref_flow_id=ref_flow_id, ref_project_id=ref_project_id, x=x, y=y)
    db.add(node)
    db.flush()
    return node


def add_edge(db: Session, flow: Flow, from_node_id: int, to_node_id: int) -> FlowEdge:
    node_ids = [n.id for n in db.query(FlowNode).filter(FlowNode.flow_id == flow.id).all()]
    existing_pairs = [(e.from_node_id, e.to_node_id) for e in db.query(FlowEdge).filter(FlowEdge.flow_id == flow.id).all()]
    cycle = flow_graph.find_edge_cycle(node_ids, existing_pairs + [(from_node_id, to_node_id)])
    if cycle is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "cycle", "message": "Cette arête créerait un cycle dans ce flux.", "node_id": cycle[0]},
        )
    edge = FlowEdge(flow_id=flow.id, from_node_id=from_node_id, to_node_id=to_node_id)
    db.add(edge)
    db.flush()
    return edge


def delete_flow(db: Session, flow: Flow) -> None:
    """'Supprimer un flux référencé ailleurs est bloqué (409 avec la liste des parents).
    Retirer du flux supprime le nœud, jamais la définition' (§3) — ce module ne fournit que la
    moitié 'définition' ; 'retirer du flux' (supprimer un FlowNode) n'a pas ce garde-fou et
    n'est pas montré ici, nativement sûr (db.delete(node))."""
    all_flow_nodes = db.query(FlowNode).filter(FlowNode.kind == FlowNodeKind.FLOW).all()
    parents = flow_graph.referencing_parents(all_flow_nodes, flow.id)
    if parents:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "flow_referenced", "message": "Ce flux est référencé par d'autres flux ; retirez-le d'abord de ces flux.", "parent_flow_ids": parents},
        )
    db.delete(flow)
    db.flush()
