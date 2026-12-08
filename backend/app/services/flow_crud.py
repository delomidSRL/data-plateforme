"""Module 21 — création/suppression de flux/nœuds/arêtes, par-dessus les validations pures de
flow_graph.py. Futur point d'entrée des routes `medallion_flows.py` (étape 2, pas encore
écrites) ; à l'étape 1, exercé uniquement par les tests unitaires
(backend/tests/test_flow_graph.py). Le backfill de la migration a7c4e9b21d35 reste
volontairement indépendant de ce module — voir sa propre docstring : aucune migration de ce
dépôt n'importe `app.*`, pour rester robuste aux évolutions futures de ce service."""
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.flow import Flow, FlowEdge, FlowNode, FlowNodeKind, FlowScope, ProjectLayer
from app.models.medallion import MedallionDataset, MedallionProject, OrchestrationMode
from app.services import flow_graph


def flag_structural_change(db: Session, project_id: int | None) -> None:
    """Module 21 étape 4 §1/§2 — tout changement structurel (déplacement/ajout de canvas,
    arête modifiée...) bascule un projet `legacy` vers `flows` de façon permanente (le spec ne
    décrit pas de retour arrière) et marque `has_pending_changes` comme toute autre édition
    structurelle (même convention que medallion_crud.create_dataset_internal) — le nouveau DAG
    shape n'existe qu'au prochain build. No-op pour un flux de portée domaine (`project_id`
    None, Étape 6, hors d'atteinte ici)."""
    if project_id is None:
        return
    project = db.get(MedallionProject, project_id)
    if project is None:
        return
    if project.orchestration_mode == OrchestrationMode.legacy:
        project.orchestration_mode = OrchestrationMode.flows
    project.has_pending_changes = True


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

    if kind == FlowNodeKind.PROJECT:
        # Module 21 étape 6 §3 — "domaine -> projet -> domaine" : un nœud PROJECT ne référence
        # qu'un projet déjà rattaché à CE domaine (flow_graph.validate_domain_node_scope, écrite
        # à l'étape 1, jamais câblée jusqu'ici).
        ref_project = db.get(MedallionProject, ref_project_id) if ref_project_id is not None else None
        if ref_project is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "invalid_scope", "message": "Un nœud PROJECT doit référencer un projet existant."},
            )
        try:
            flow_graph.validate_domain_node_scope(flow, ref_project.domain_id)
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
    flag_structural_change(db, flow.project_id)
    return node


def sync_lineage_edges_for_flow(db: Session, flow: Flow) -> list[FlowEdge]:
    """Extension M21 — auto-génère les arêtes manquantes d'UN canvas à partir de la vraie lignée
    (`MedallionDataset.upstream_dataset_ids`, la même donnée que `build_lineage_graph` lit pour
    « Lignée complète »), pour les datasets qui ont chacun un nœud dans CE MÊME canvas. Insertion
    directe par `db.add()`, jamais via `add_edge` ci-dessous : une arête auto-générée ne doit
    JAMAIS appeler `flag_structural_change` (basculer `orchestration_mode` legacy->flows à
    l'insu de l'utilisateur sur un simple ajout de dataset serait une régression silencieuse sur
    quasiment tous les projets existants) — même principe que flow_bootstrap.py. Additive
    seulement : n'efface jamais une arête existante, même si la lignée réelle a changé depuis."""
    nodes = db.query(FlowNode).filter(FlowNode.flow_id == flow.id, FlowNode.kind == FlowNodeKind.DATASET, FlowNode.is_ghost.is_(False)).all()
    if not nodes:
        return []
    node_id_by_dataset_id = {n.dataset_id: n.id for n in nodes}
    datasets = db.query(MedallionDataset).filter(MedallionDataset.id.in_(node_id_by_dataset_id.keys())).all()
    existing_pairs = {(e.from_node_id, e.to_node_id) for e in db.query(FlowEdge).filter(FlowEdge.flow_id == flow.id).all()}

    created: list[FlowEdge] = []
    for dataset in datasets:
        to_node_id = node_id_by_dataset_id[dataset.id]
        for upstream_id in dataset.upstream_dataset_ids:
            from_node_id = node_id_by_dataset_id.get(upstream_id)
            if from_node_id is None or from_node_id == to_node_id or (from_node_id, to_node_id) in existing_pairs:
                continue  # amont hors de ce canvas (nœud fantôme ailleurs), ou déjà présente
            edge = FlowEdge(flow_id=flow.id, from_node_id=from_node_id, to_node_id=to_node_id)
            db.add(edge)
            existing_pairs.add((from_node_id, to_node_id))
            created.append(edge)
    if created:
        db.flush()
    return created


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
    flag_structural_change(db, flow.project_id)
    return edge


def delete_flow(db: Session, flow: Flow) -> None:
    """'Supprimer un flux référencé ailleurs est bloqué (409 avec la liste des parents)' (§3) —
    la moitié 'retirer du flux supprime le nœud, jamais la définition' est `detach_node`,
    ci-dessous."""
    all_flow_nodes = db.query(FlowNode).filter(FlowNode.kind == FlowNodeKind.FLOW).all()
    parents = flow_graph.referencing_parents(all_flow_nodes, flow.id)
    if parents:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "flow_referenced", "message": "Ce flux est référencé par d'autres flux ; retirez-le d'abord de ces flux.", "parent_flow_ids": parents},
        )
    project_id = flow.project_id
    db.delete(flow)
    db.flush()
    flag_structural_change(db, project_id)


def delete_node(db: Session, node: FlowNode) -> None:
    """Supprime un nœud. Un nœud DATASET propriétaire (is_ghost=False) libère son dataset
    (layer_id/flow_id remis à None) au lieu de le laisser pointer vers un flow_id supprimé —
    le dataset lui-même n'est jamais touché, seule son appartenance à CE canvas l'est."""
    if node.kind == FlowNodeKind.DATASET and not node.is_ghost and node.dataset_id is not None:
        dataset = db.get(MedallionDataset, node.dataset_id)
        if dataset is not None:
            dataset.flow_id = None
            dataset.layer_id = None
    owning_flow = db.get(Flow, node.flow_id)
    db.delete(node)
    db.flush()
    if owning_flow is not None:
        flag_structural_change(db, owning_flow.project_id)


def detach_node(db: Session, node: FlowNode) -> None:
    """« Retirer du flux » (§3) — ne s'applique qu'à un nœud FLOW (une référence) : supprime la
    référence, jamais la définition du flux référencé. Un nœud DATASET/PROJECT n'a pas de
    définition partagée à préserver de la sorte — `delete_node` (ou le DELETE dataset existant)
    est l'opération correspondante pour eux."""
    if node.kind != FlowNodeKind.FLOW:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "detach_not_applicable", "message": "« Retirer du flux » ne s'applique qu'à un nœud FLOW (référence à un autre flux)."},
        )
    owning_flow = db.get(Flow, node.flow_id)
    db.delete(node)
    db.flush()
    if owning_flow is not None:
        flag_structural_change(db, owning_flow.project_id)


def move_dataset_to_canvas(db: Session, dataset: MedallionDataset, target_flow: Flow, *, x: float = 0.0, y: float = 0.0) -> FlowNode:
    """Déplace un dataset d'un canvas enfant à un autre (§5 étape 2) — même rôle de couche
    obligatoire : le `MedallionLayer` du dataset ne change jamais, seule son appartenance à un
    canvas (et à la ProjectLayer de même rôle qui le possède) change."""
    if target_flow.scope != FlowScope.child:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "invalid_scope", "message": "La cible doit être un canvas enfant (scope=child)."})
    target_layer = db.get(ProjectLayer, target_flow.layer_id) if target_flow.layer_id else None
    if target_layer is None or target_layer.role != dataset.layer:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "layer_role_mismatch", "message": "Le canvas cible doit appartenir à une couche du même rôle que le dataset."},
        )

    existing_node = (
        db.query(FlowNode)
        .filter(FlowNode.dataset_id == dataset.id, FlowNode.kind == FlowNodeKind.DATASET, FlowNode.is_ghost.is_(False))
        .first()
    )
    if existing_node is not None:
        db.delete(existing_node)
        db.flush()

    dataset.layer_id = target_layer.id
    dataset.flow_id = target_flow.id
    node = FlowNode(flow_id=target_flow.id, kind=FlowNodeKind.DATASET, dataset_id=dataset.id, is_ghost=False, x=x, y=y)
    db.add(node)
    db.flush()
    flag_structural_change(db, target_flow.project_id)
    return node


def validate_flow(db: Session, flow: Flow) -> list[flow_graph.FlowGraphError]:
    """Revalidation à la demande (`POST /flows/{id}/validate`) — rejoue les mêmes règles que
    l'écriture (§3 : « appliquées à l'enregistrement et au déploiement »), sur l'état
    actuellement stocké plutôt que sur une insertion proposée. Retourne la liste des erreurs
    (vide = flux valide), ne lève jamais : c'est à l'appelant (route) de décider du code HTTP."""
    errors: list[flow_graph.FlowGraphError] = []
    nodes = db.query(FlowNode).filter(FlowNode.flow_id == flow.id).all()

    for node in nodes:
        ref_flow = db.get(Flow, node.ref_flow_id) if node.ref_flow_id else None
        try:
            flow_graph.validate_node_scope(flow, node.kind, ref_flow=ref_flow)
        except flow_graph.FlowGraphError as exc:
            if exc.node_id is None:
                exc.node_id = node.id
            errors.append(exc)

    edges = db.query(FlowEdge).filter(FlowEdge.flow_id == flow.id).all()
    cycle = flow_graph.find_edge_cycle([n.id for n in nodes], [(e.from_node_id, e.to_node_id) for e in edges])
    if cycle is not None:
        errors.append(flow_graph.FlowGraphError("cycle", "Ce flux contient un cycle dans ses arêtes.", node_id=cycle[0]))

    # Fermeture FLOW -> FLOW : même find_edge_cycle, appliqué cette fois au graphe flux->flux
    # de tout le projet (ou domaine) plutôt qu'au graphe nœud->nœud d'un seul flux.
    if flow.project_id is not None:
        sibling_flows = db.query(Flow).filter(Flow.project_id == flow.project_id).all()
    else:
        sibling_flows = db.query(Flow).filter(Flow.domain_id == flow.domain_id).all()
    sibling_ids = [f.id for f in sibling_flows]
    ref_nodes = db.query(FlowNode).filter(FlowNode.kind == FlowNodeKind.FLOW, FlowNode.flow_id.in_(sibling_ids)).all()
    ref_pairs = [(n.flow_id, n.ref_flow_id) for n in ref_nodes if n.ref_flow_id is not None]
    ref_cycle = flow_graph.find_edge_cycle(sibling_ids, ref_pairs)
    if ref_cycle is not None and flow.id in ref_cycle:
        errors.append(flow_graph.FlowGraphError("reference_cycle", "Ce flux fait partie d'un cycle de références FLOW -> FLOW.", node_id=None))

    return errors
