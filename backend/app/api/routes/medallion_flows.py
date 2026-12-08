"""Module 21 étape 2 — CRUD flux / nœuds / arêtes / paramètres, par-dessus flow_crud.py /
flow_graph.py. Un flux de portée `domain` n'est pas créable ici : il appartient à un domaine
(routes medallion_domains.py, étape 6), pas à un projet — cette route ne gère que
project_master/layer_master/child.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps_medallion import get_owned_project
from app.db.session import get_db
from app.models.flow import Flow, FlowEdge, FlowFolder, FlowNode, FlowNodeKind, FlowParam, FlowScope, ProjectLayer
from app.models.medallion import MedallionDataset, MedallionProject
from app.schemas.flow import (
    FlowCreate, FlowEdgeCreate, FlowEdgeOut, FlowGraphOut, FlowNodeCreate, FlowNodeOut,
    FlowNodeUpdate, FlowOut, FlowParamCreate, FlowParamOut, FlowParamUpdate, FlowRunRequest, FlowUpdate,
    FlowValidateOut, SyncLineageEdgesResult, ValidationErrorOut,
)
from app.schemas.medallion import RunOut
from app.services import flow_crud, flow_folders, flow_graph, run_scope
from app.services import schedule as schedule_service
from app.api.routes.medallion import _resolve_flow_params_for_trigger, _trigger_scoped_run

router = APIRouter(prefix="/api/medallion/projects", tags=["medallion-flows"])

_PROJECT_SCOPES = (FlowScope.project_master, FlowScope.layer_master, FlowScope.child)


def _get_project_flow(pid: int, flow_id: int, db: Session) -> Flow:
    flow = db.get(Flow, flow_id)
    if flow is None or flow.project_id != pid:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Flux introuvable.")
    return flow


def _get_flow_node(flow_id: int, node_id: int, db: Session) -> FlowNode:
    node = db.get(FlowNode, node_id)
    if node is None or node.flow_id != flow_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nœud introuvable.")
    return node


# --- Flux ---

@router.get("/{pid}/flows", response_model=list[FlowOut])
def list_flows(pid: int, layer_id: int | None = None, scope: FlowScope | None = None, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    query = db.query(Flow).filter(Flow.project_id == project.id)
    if layer_id is not None:
        query = query.filter(Flow.layer_id == layer_id)
    if scope is not None:
        query = query.filter(Flow.scope == scope)
    return query.order_by(Flow.id).all()


@router.post("/{pid}/sync-lineage-edges", response_model=SyncLineageEdgesResult)
def sync_lineage_edges(pid: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    """Extension M21 — resynchronisation à la demande (bouton "Synchroniser les arêtes depuis la
    lignée" de FlowWorkspace.jsx) : répare les canvas existants dont les nœuds datasets n'ont
    jamais été reliés (cas de tout projet migré par a7c4e9b21d35 avant cette extension). Chemin
    volontairement project-level (pas sous /flows/{flow_id}) pour ne jamais entrer en collision
    avec cette route dynamique."""
    canvases = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.child).all()
    edges_created = 0
    for canvas in canvases:
        edges_created += len(flow_crud.sync_lineage_edges_for_flow(db, canvas))
    db.commit()
    return SyncLineageEdgesResult(edges_created=edges_created, canvases_synced=len(canvases))


@router.post("/{pid}/flows", response_model=FlowOut, status_code=status.HTTP_201_CREATED)
def create_flow(pid: int, payload: FlowCreate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    if payload.scope not in _PROJECT_SCOPES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "invalid_scope", "message": "Un flux de portée « domain » appartient à un domaine, pas à un projet (voir /medallion/domains)."})
    if payload.scope == FlowScope.project_master and payload.layer_id is not None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "invalid_scope", "message": "Un Master Flow projet n'a pas de layer_id."})
    if payload.scope in (FlowScope.layer_master, FlowScope.child):
        if payload.layer_id is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "invalid_scope", "message": f"Un flux de portée « {payload.scope.value} » nécessite layer_id."})
        layer = db.get(ProjectLayer, payload.layer_id)
        if layer is None or layer.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Couche introuvable.")

    try:
        flow = flow_crud.create_flow(db, project_id=project.id, domain_id=None, layer_id=payload.layer_id, scope=payload.scope, name=payload.name, description=payload.description)
        flow_crud.flag_structural_change(db, project.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        detail = "Ce projet a déjà un Master Flow projet." if payload.scope == FlowScope.project_master else "Cette couche a déjà un Master Flow de couche."
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
    db.refresh(flow)
    return flow


@router.get("/{pid}/flows/{flow_id}", response_model=FlowGraphOut)
def get_flow_graph(pid: int, flow_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    flow = _get_project_flow(pid, flow_id, db)
    nodes = db.query(FlowNode).filter(FlowNode.flow_id == flow.id).order_by(FlowNode.id).all()
    edges = db.query(FlowEdge).filter(FlowEdge.flow_id == flow.id).order_by(FlowEdge.id).all()
    params = db.query(FlowParam).filter(FlowParam.flow_id == flow.id).order_by(FlowParam.id).all()
    return FlowGraphOut(flow=flow, nodes=nodes, edges=edges, params=params)


@router.patch("/{pid}/flows/{flow_id}", response_model=FlowOut)
def update_flow(pid: int, flow_id: int, payload: FlowUpdate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    flow = _get_project_flow(pid, flow_id, db)
    if payload.name is not None:
        flow.name = payload.name
    if payload.description is not None:
        flow.description = payload.description
    if payload.position_json is not None:
        flow.position_json = payload.position_json
    if payload.schedule is not None:
        if flow.scope != FlowScope.project_master:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="La planification n'est disponible que pour le Master Flow du projet.")
        try:
            schedule_service.validate_schedule(payload.schedule)
        except schedule_service.ScheduleError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        flow.schedule = payload.schedule
    if "folder_id" in payload.model_fields_set:
        folder = db.get(FlowFolder, payload.folder_id) if payload.folder_id is not None else None
        if payload.folder_id is not None and (folder is None or folder.project_id != pid):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dossier introuvable.")
        flow_folders.move_flow_to_folder(db, flow, folder)
    db.commit()
    db.refresh(flow)
    return flow


@router.delete("/{pid}/flows/{flow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_flow(pid: int, flow_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    flow = _get_project_flow(pid, flow_id, db)
    flow_crud.delete_flow(db, flow)
    db.commit()
    return None


@router.post("/{pid}/flows/{flow_id}/validate", response_model=FlowValidateOut)
def validate_flow(pid: int, flow_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    flow = _get_project_flow(pid, flow_id, db)
    errors = flow_crud.validate_flow(db, flow)
    return FlowValidateOut(ok=not errors, errors=[ValidationErrorOut(code=e.code, message=e.message, node_id=e.node_id) for e in errors])


@router.post("/{pid}/flows/{flow_id}/duplicate", response_model=FlowOut, status_code=status.HTTP_201_CREATED)
def duplicate_flow(pid: int, flow_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    """Duplique le flux (nœuds + arêtes + paramètres) — jamais les datasets (un dataset
    n'appartient qu'à un seul canvas enfant, §1 point 8) : un nœud DATASET copié redevient un
    nœud fantôme (is_ghost=True) dans le double, pas un second propriétaire."""
    source = _get_project_flow(pid, flow_id, db)
    if source.scope in (FlowScope.project_master, FlowScope.layer_master):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "invalid_scope", "message": "Un Master Flow projet/couche est unique (index partiel) et ne peut pas être dupliqué."})

    copy = flow_crud.create_flow(db, project_id=source.project_id, domain_id=source.domain_id, layer_id=source.layer_id, scope=source.scope, name=f"{source.name} (copie)", description=source.description)
    source_nodes = db.query(FlowNode).filter(FlowNode.flow_id == source.id).all()
    node_id_map: dict[int, int] = {}
    for n in source_nodes:
        is_ghost = n.is_ghost or n.kind == FlowNodeKind.DATASET
        new_node = flow_crud.add_node(db, copy, kind=n.kind, dataset_id=n.dataset_id, is_ghost=is_ghost, ref_flow_id=n.ref_flow_id, ref_project_id=n.ref_project_id, x=n.x, y=n.y)
        node_id_map[n.id] = new_node.id
    source_edges = db.query(FlowEdge).filter(FlowEdge.flow_id == source.id).all()
    for e in source_edges:
        flow_crud.add_edge(db, copy, node_id_map[e.from_node_id], node_id_map[e.to_node_id])
    for p in db.query(FlowParam).filter(FlowParam.flow_id == source.id).all():
        db.add(FlowParam(flow_id=copy.id, name=p.name, type=p.type, default=p.default, required=p.required, enum_values=p.enum_values, is_secret_ref=p.is_secret_ref))
    db.commit()
    db.refresh(copy)
    return copy


# --- Nœuds ---

@router.post("/{pid}/flows/{flow_id}/nodes", response_model=FlowNodeOut, status_code=status.HTTP_201_CREATED)
def create_node(pid: int, flow_id: int, payload: FlowNodeCreate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    flow = _get_project_flow(pid, flow_id, db)

    if payload.kind == FlowNodeKind.DATASET:
        dataset = db.get(MedallionDataset, payload.dataset_id)
        if dataset is None or dataset.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset introuvable.")
        if not payload.is_ghost:
            existing_owner = (
                db.query(FlowNode)
                .filter(FlowNode.dataset_id == dataset.id, FlowNode.kind == payload.kind, FlowNode.is_ghost.is_(False))
                .first()
            )
            if existing_owner is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ce dataset appartient déjà à un autre canvas (un dataset n'a qu'un seul canvas propriétaire, §1 point 8).")

    if payload.kind == FlowNodeKind.FLOW:
        ref_flow = db.get(Flow, payload.ref_flow_id)
        if ref_flow is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Flux référencé introuvable.")

    node = flow_crud.add_node(db, flow, kind=payload.kind, dataset_id=payload.dataset_id, is_ghost=payload.is_ghost, ref_flow_id=payload.ref_flow_id, x=payload.x, y=payload.y)

    if payload.kind == FlowNodeKind.DATASET and not payload.is_ghost:
        dataset.flow_id = flow.id
        layer = db.get(ProjectLayer, flow.layer_id) if flow.layer_id else None
        if layer is not None:
            dataset.layer_id = layer.id

    db.commit()
    db.refresh(node)
    return node


@router.patch("/{pid}/flows/{flow_id}/nodes/{node_id}", response_model=FlowNodeOut)
def update_node(pid: int, flow_id: int, node_id: int, payload: FlowNodeUpdate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    _get_project_flow(pid, flow_id, db)
    node = _get_flow_node(flow_id, node_id, db)
    if payload.x is not None:
        node.x = payload.x
    if payload.y is not None:
        node.y = payload.y
    if payload.param_bindings is not None:
        node.param_bindings = payload.param_bindings
    db.commit()
    db.refresh(node)
    return node


@router.delete("/{pid}/flows/{flow_id}/nodes/{node_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_node(pid: int, flow_id: int, node_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    _get_project_flow(pid, flow_id, db)
    node = _get_flow_node(flow_id, node_id, db)
    flow_crud.delete_node(db, node)
    db.commit()
    return None


@router.post("/{pid}/flows/{flow_id}/nodes/{node_id}/detach", status_code=status.HTTP_204_NO_CONTENT)
def detach_node(pid: int, flow_id: int, node_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    _get_project_flow(pid, flow_id, db)
    node = _get_flow_node(flow_id, node_id, db)
    flow_crud.detach_node(db, node)
    db.commit()
    return None


# --- Arêtes ---

@router.post("/{pid}/flows/{flow_id}/edges", response_model=FlowEdgeOut, status_code=status.HTTP_201_CREATED)
def create_edge(pid: int, flow_id: int, payload: FlowEdgeCreate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    flow = _get_project_flow(pid, flow_id, db)
    for node_id in (payload.from_node_id, payload.to_node_id):
        _get_flow_node(flow_id, node_id, db)
    try:
        edge = flow_crud.add_edge(db, flow, payload.from_node_id, payload.to_node_id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cette arête existe déjà.")
    db.refresh(edge)
    return edge


@router.delete("/{pid}/flows/{flow_id}/edges/{edge_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_edge(pid: int, flow_id: int, edge_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    _get_project_flow(pid, flow_id, db)
    edge = db.get(FlowEdge, edge_id)
    if edge is None or edge.flow_id != flow_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arête introuvable.")
    db.delete(edge)
    flow_crud.flag_structural_change(db, pid)
    db.commit()
    return None


# --- Paramètres ---

@router.get("/{pid}/flows/{flow_id}/params", response_model=list[FlowParamOut])
def list_params(pid: int, flow_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    _get_project_flow(pid, flow_id, db)
    return db.query(FlowParam).filter(FlowParam.flow_id == flow_id).order_by(FlowParam.id).all()


@router.post("/{pid}/flows/{flow_id}/params", response_model=FlowParamOut, status_code=status.HTTP_201_CREATED)
def create_param(pid: int, flow_id: int, payload: FlowParamCreate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    _get_project_flow(pid, flow_id, db)
    param = FlowParam(flow_id=flow_id, name=payload.name, type=payload.type, default=payload.default, required=payload.required, enum_values=payload.enum_values, is_secret_ref=payload.is_secret_ref)
    db.add(param)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ce flux a déjà un paramètre de ce nom.")
    db.refresh(param)
    return param


@router.patch("/{pid}/flows/{flow_id}/params/{param_id}", response_model=FlowParamOut)
def update_param(pid: int, flow_id: int, param_id: int, payload: FlowParamUpdate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    _get_project_flow(pid, flow_id, db)
    param = db.get(FlowParam, param_id)
    if param is None or param.flow_id != flow_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paramètre introuvable.")
    if payload.default is not None:
        param.default = payload.default
    if payload.required is not None:
        param.required = payload.required
    if payload.enum_values is not None:
        param.enum_values = payload.enum_values
    if payload.is_secret_ref is not None:
        param.is_secret_ref = payload.is_secret_ref
    db.commit()
    db.refresh(param)
    return param


@router.delete("/{pid}/flows/{flow_id}/params/{param_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_param(pid: int, flow_id: int, param_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    _get_project_flow(pid, flow_id, db)
    param = db.get(FlowParam, param_id)
    if param is None or param.flow_id != flow_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paramètre introuvable.")
    db.delete(param)
    db.commit()
    return None


# --- Déplacer un dataset d'un canvas enfant à un autre ---

@router.post("/{pid}/flows/{flow_id}/datasets/{did}/move", response_model=FlowNodeOut)
def move_dataset(pid: int, flow_id: int, did: int, x: float = 0.0, y: float = 0.0, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    target_flow = _get_project_flow(pid, flow_id, db)
    dataset = db.get(MedallionDataset, did)
    if dataset is None or dataset.project_id != project.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset introuvable.")
    node = flow_crud.move_dataset_to_canvas(db, dataset, target_flow, x=x, y=y)
    db.commit()
    db.refresh(node)
    return node


# --- Exécuter ce flux (Module 21 étape 4 §12) ---

@router.post("/{pid}/flows/{flow_id}/run", response_model=RunOut, status_code=status.HTTP_201_CREATED)
async def run_flow(pid: int, flow_id: int, payload: FlowRunRequest = FlowRunRequest(), project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    """« Exécuter ce flux » — borne le dagRun à la fermeture des datasets de CE flux (et de ses
    sous-flux, voir run_scope.compute_flow_scope), via le même mécanisme que "Lancer la
    sélection" (merge_scopes + _trigger_scoped_run, medallion.py) : zéro nouveau code de
    déclenchement Airflow. `payload.params` (étape 5) surcharge les paramètres de flux résolus
    depuis le Master Flow projet — `FlowRunRequest()` par défaut couvre tout appel historique
    sans corps."""
    if not project.dag_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Déployez le projet avant de l'exécuter.")
    _get_project_flow(pid, flow_id, db)
    scope = run_scope.compute_flow_scope(db, flow_id)
    params = _resolve_flow_params_for_trigger(db, project, payload.params)
    return await _trigger_scoped_run(db, project, scope, project.home_binding, params=params)
