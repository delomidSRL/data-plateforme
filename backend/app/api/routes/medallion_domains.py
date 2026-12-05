"""Module 21 étape 6 — domaines et orchestration inter-projets. Un domaine porte son propre
Flow(scope=domain), créé automatiquement à la création du domaine (même esprit que le
project_master d'un projet) — jamais créé/supprimé indépendamment par le client. Le CRUD du
graphe (nœuds PROJECT / arêtes) réutilise flow_crud.py/flow_graph.py tel quel, exactement comme
medallion_flows.py pour un projet ; `flow_crud.add_node` fait déjà respecter
flow_graph.validate_domain_node_scope pour kind=PROJECT (voir ce module)."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.deps_medallion import get_owned_domain
from app.db.session import get_db
from app.models.flow import Flow, FlowEdge, FlowNode, FlowNodeKind, FlowNodeRun, FlowRun, FlowRunTrigger, FlowScope, MedallionDomain
from app.models.medallion import MedallionProject, MedallionRun
from app.models.user import User
from app.schemas.domain import (
    DomainAttachRequest, DomainCreate, DomainOut, DomainRunRequest, DomainUpdate,
    FlowNodeRunOut, FlowRunDetailOut, FlowRunOut,
)
from app.schemas.flow import FlowEdgeCreate, FlowEdgeOut, FlowGraphOut, FlowNodeCreate, FlowNodeOut
from app.schemas.medallion import ProjectOut
from app.services import domain_orchestrator, flow_crud
from app.services import schedule as schedule_service

router = APIRouter(prefix="/api/medallion/domains", tags=["medallion-domains"])


def _domain_out(db: Session, domain: MedallionDomain) -> DomainOut:
    flow = _get_domain_flow(db, domain)
    return DomainOut(
        id=domain.id, name=domain.name, description=domain.description, owner_id=domain.owner_id,
        default_environment=domain.default_environment, schedule=domain.schedule,
        max_concurrent_runs=domain.max_concurrent_runs, created_at=domain.created_at, flow_id=flow.id,
    )


def _get_domain_flow(db: Session, domain: MedallionDomain) -> Flow:
    flow = db.query(Flow).filter(Flow.domain_id == domain.id, Flow.scope == FlowScope.domain).first()
    if flow is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Ce domaine n'a pas de flux (incohérence de données).")
    return flow


def _get_domain_node(flow_id: int, node_id: int, db: Session) -> FlowNode:
    node = db.get(FlowNode, node_id)
    if node is None or node.flow_id != flow_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nœud introuvable.")
    return node


# --- Domaines ---

@router.get("/", response_model=list[DomainOut])
def list_domains(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    domains = db.query(MedallionDomain).filter(MedallionDomain.owner_id == current_user.id).order_by(MedallionDomain.name.asc()).all()
    return [_domain_out(db, d) for d in domains]


@router.post("/", response_model=DomainOut, status_code=status.HTTP_201_CREATED)
def create_domain(payload: DomainCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    domain = MedallionDomain(
        name=payload.name, description=payload.description, owner_id=current_user.id,
        default_environment=payload.default_environment, max_concurrent_runs=payload.max_concurrent_runs,
    )
    db.add(domain)
    db.flush()
    flow_crud.create_flow(db, project_id=None, domain_id=domain.id, layer_id=None, scope=FlowScope.domain, name=f"Domaine {domain.name}")
    db.commit()
    db.refresh(domain)
    return _domain_out(db, domain)


@router.get("/{did}", response_model=DomainOut)
def get_domain(domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    return _domain_out(db, domain)


@router.patch("/{did}", response_model=DomainOut)
def update_domain(payload: DomainUpdate, domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    if payload.name is not None:
        domain.name = payload.name
    if payload.description is not None:
        domain.description = payload.description
    if payload.default_environment is not None:
        domain.default_environment = payload.default_environment
    if payload.schedule is not None:
        try:
            schedule_service.validate_schedule(payload.schedule)
        except schedule_service.ScheduleError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        domain.schedule = payload.schedule
    if payload.max_concurrent_runs is not None:
        domain.max_concurrent_runs = payload.max_concurrent_runs
    db.commit()
    db.refresh(domain)
    return _domain_out(db, domain)


@router.delete("/{did}", status_code=status.HTTP_204_NO_CONTENT)
def delete_domain(domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    # Flow(scope=domain) suit par CASCADE (Flow.domain_id) ; les projets rattachés sont
    # détachés par SET NULL (MedallionProject.domain_id) — aucune des deux n'exige de code ici.
    db.delete(domain)
    db.commit()
    return None


# --- Rattachement de projets (§4 : même propriétaire uniquement en v1) ---

@router.get("/{did}/projects", response_model=list[ProjectOut])
def list_domain_projects(domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    return db.query(MedallionProject).filter(MedallionProject.domain_id == domain.id).order_by(MedallionProject.name.asc()).all()


@router.post("/{did}/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def attach_project(payload: DomainAttachRequest, domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    project = db.get(MedallionProject, payload.project_id)
    if project is None or project.owner_id != domain.owner_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Projet introuvable.")
    if project.domain_id is not None and project.domain_id != domain.id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ce projet est déjà rattaché à un autre domaine.")
    project.domain_id = domain.id
    db.commit()
    db.refresh(project)
    return project


@router.delete("/{did}/projects/{pid}", status_code=status.HTTP_204_NO_CONTENT)
def detach_project(pid: int, domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    project = db.get(MedallionProject, pid)
    if project is None or project.domain_id != domain.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Projet introuvable dans ce domaine.")
    flow = _get_domain_flow(db, domain)
    node = db.query(FlowNode).filter(FlowNode.flow_id == flow.id, FlowNode.ref_project_id == pid).first()
    if node is not None:
        flow_crud.delete_node(db, node)
    project.domain_id = None
    db.commit()
    return None


# --- Flux du domaine (nœuds PROJECT / arêtes) ---

@router.get("/{did}/flow", response_model=FlowGraphOut)
def get_domain_flow(domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    flow = _get_domain_flow(db, domain)
    nodes = db.query(FlowNode).filter(FlowNode.flow_id == flow.id).order_by(FlowNode.id).all()
    edges = db.query(FlowEdge).filter(FlowEdge.flow_id == flow.id).order_by(FlowEdge.id).all()
    return FlowGraphOut(flow=flow, nodes=nodes, edges=edges, params=[])


@router.post("/{did}/flow/nodes", response_model=FlowNodeOut, status_code=status.HTTP_201_CREATED)
def create_domain_node(payload: FlowNodeCreate, domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    flow = _get_domain_flow(db, domain)
    if payload.kind != FlowNodeKind.PROJECT:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "invalid_scope", "message": "Un flux de domaine ne peut contenir qu'un nœud PROJECT."})
    project = db.get(MedallionProject, payload.ref_project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Projet introuvable.")
    # L'appartenance au domaine (project.domain_id == domain.id) est vérifiée par
    # flow_crud.add_node -> flow_graph.validate_domain_node_scope (422 invalid_scope) ci-dessous,
    # pas ici — même répartition que medallion_flows.create_node (404 = l'objet référencé
    # n'existe pas du tout, 422 = portée invalide pour ce flux).
    existing = db.query(FlowNode).filter(FlowNode.flow_id == flow.id, FlowNode.ref_project_id == project.id).first()
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ce projet a déjà un nœud dans ce flux.")

    node = flow_crud.add_node(db, flow, kind=payload.kind, ref_project_id=payload.ref_project_id, x=payload.x, y=payload.y)
    db.commit()
    db.refresh(node)
    return node


@router.delete("/{did}/flow/nodes/{node_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_domain_node(node_id: int, domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    flow = _get_domain_flow(db, domain)
    node = _get_domain_node(flow.id, node_id, db)
    flow_crud.delete_node(db, node)
    db.commit()
    return None


@router.post("/{did}/flow/edges", response_model=FlowEdgeOut, status_code=status.HTTP_201_CREATED)
def create_domain_edge(payload: FlowEdgeCreate, domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    flow = _get_domain_flow(db, domain)
    for node_id in (payload.from_node_id, payload.to_node_id):
        _get_domain_node(flow.id, node_id, db)
    try:
        edge = flow_crud.add_edge(db, flow, payload.from_node_id, payload.to_node_id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cette arête existe déjà.")
    db.refresh(edge)
    return edge


@router.delete("/{did}/flow/edges/{edge_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_domain_edge(edge_id: int, domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    flow = _get_domain_flow(db, domain)
    edge = db.get(FlowEdge, edge_id)
    if edge is None or edge.flow_id != flow.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arête introuvable.")
    db.delete(edge)
    db.commit()
    return None


# --- Exécution ---

@router.post("/{did}/run", response_model=FlowRunOut, status_code=status.HTTP_201_CREATED)
def run_domain(
    payload: DomainRunRequest = DomainRunRequest(), domain: MedallionDomain = Depends(get_owned_domain),
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    try:
        run = domain_orchestrator.start_domain_run(
            db, domain, environment=payload.environment, trigger=FlowRunTrigger.manual, triggered_by=current_user.id,
        )
    except domain_orchestrator.DomainOrchestratorError as exc:
        code = status.HTTP_409_CONFLICT if exc.code == "max_concurrent_runs" else status.HTTP_422_UNPROCESSABLE_ENTITY
        raise HTTPException(status_code=code, detail={"code": exc.code, "message": exc.message}) from exc
    return run


@router.get("/{did}/runs", response_model=list[FlowRunOut])
def list_domain_runs(domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    flow = _get_domain_flow(db, domain)
    return db.query(FlowRun).filter(FlowRun.flow_id == flow.id).order_by(FlowRun.id.desc()).limit(50).all()


@router.get("/{did}/runs/{run_id}", response_model=FlowRunDetailOut)
def get_domain_run(run_id: int, domain: MedallionDomain = Depends(get_owned_domain), db: Session = Depends(get_db)):
    flow = _get_domain_flow(db, domain)
    run = db.get(FlowRun, run_id)
    if run is None or run.flow_id != flow.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run introuvable.")
    node_runs = db.query(FlowNodeRun).filter(FlowNodeRun.flow_run_id == run.id).order_by(FlowNodeRun.id).all()
    medallion_run_ids = [nr.medallion_run_id for nr in node_runs if nr.medallion_run_id is not None]
    logs_by_medallion_run = {}
    if medallion_run_ids:
        logs_by_medallion_run = {
            mr.id: mr.logs_url for mr in db.query(MedallionRun).filter(MedallionRun.id.in_(medallion_run_ids)).all() if mr.logs_url
        }
    node_run_outs = []
    for nr in node_runs:
        out = FlowNodeRunOut.model_validate(nr)
        out.logs_url = logs_by_medallion_run.get(nr.medallion_run_id)
        node_run_outs.append(out)
    can_resume, resume_blocked_reason = domain_orchestrator.resume_eligibility(db, run)
    return FlowRunDetailOut(
        id=run.id, flow_id=run.flow_id, environment=run.environment, trigger=run.trigger,
        triggered_by=run.triggered_by, state=run.state, started_at=run.started_at, finished_at=run.finished_at,
        root_run_id=run.root_run_id, parent_run_id=run.parent_run_id,
        node_runs=node_run_outs, can_resume=can_resume, resume_blocked_reason=resume_blocked_reason,
    )


@router.post("/{did}/runs/{run_id}/resume", response_model=FlowRunOut, status_code=status.HTTP_201_CREATED)
def resume_domain_run(
    run_id: int, domain: MedallionDomain = Depends(get_owned_domain),
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
):
    flow = _get_domain_flow(db, domain)
    run = db.get(FlowRun, run_id)
    if run is None or run.flow_id != flow.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run introuvable.")
    try:
        return domain_orchestrator.resume_domain_run(db, run, triggered_by=current_user.id)
    except domain_orchestrator.DomainOrchestratorError as exc:
        code = status.HTTP_409_CONFLICT if exc.code in ("max_concurrent_runs", "not_latest_attempt") else status.HTTP_422_UNPROCESSABLE_ENTITY
        raise HTTPException(status_code=code, detail={"code": exc.code, "message": exc.message}) from exc
