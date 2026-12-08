from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.flow import Flow, FlowNode, FlowNodeKind, FlowScope, ProjectLayer
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, ProjectStatus, TransformType
from app.schemas.medallion import DatasetCreate
from app.services import flow_bootstrap, flow_crud

_LAYER_ORDER = {MedallionLayer.bronze: 0, MedallionLayer.silver: 1, MedallionLayer.gold: 2}


def layer_rank(layer: MedallionLayer) -> int:
    """Public access to the same ordering `validate_lineage` enforces — Module 19's
    workspace_sync reuses it to flag a code-authored `ref()`/`source()` that points to a
    strictly higher layer, the same rule as the canvas's own dataset CRUD."""
    return _LAYER_ORDER[layer]


def validate_lineage(db: Session, pid: int, layer: MedallionLayer, upstream_ids: list[int], transform_type: TransformType = TransformType.dbt) -> None:
    """An upstream may be an equal-or-lower layer — never a strictly higher one. Originally
    dbt nodes were restricted to a strictly-lower layer (silver reads bronze, gold reads
    bronze/silver) and only python/ML nodes could chain same-layer (another gold mart); UX ask
    lifted that restriction for dbt too (silver-to-silver, gold-to-gold chains are a normal
    medallion pattern, e.g. a multi-hop staging→intermediate silver) — same single rule for
    every transform_type now, `transform_type` kept as a parameter for caller compatibility."""
    if not upstream_ids:
        return
    upstreams = db.query(MedallionDataset).filter(MedallionDataset.id.in_(upstream_ids), MedallionDataset.project_id == pid).all()
    if len(upstreams) != len(set(upstream_ids)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Un ou plusieurs datasets amont sont introuvables.")
    for u in upstreams:
        if _LAYER_ORDER[u.layer] > _LAYER_ORDER[layer]:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"'{u.name}' ({u.layer.value}) est d'une couche supérieure à {layer.value}.")


def create_dataset_internal(db: Session, project: MedallionProject, payload: DatasetCreate, *, attach_to_canvas: bool = True) -> MedallionDataset:
    """Shared by the HTTP route (routes/medallion.py) and the Module 13 execution machine
    (services/pipeline_execute.py) — a plan-generated dataset must be indistinguishable from
    one created by hand (§6.5.4), so both paths go through the exact same construction.
    Flushes (not commits) — the caller controls the transaction boundary, since Module 13
    creates bronze/silver/gold in one pass and needs earlier rows' real ids before the later
    ones' upstream_dataset_ids can be resolved.

    `attach_to_canvas=False` — only `project_portability._materialize_bundle_datasets` passes
    this: it places every imported dataset into the bundle's OWN canvas right after (see
    `_materialize_bundle_flows`), so this function's own default-canvas attachment would just
    create a second, throwaway owning FlowNode for the same dataset otherwise."""
    validate_lineage(db, project.id, payload.layer, payload.upstream_dataset_ids, payload.transform_type)
    fields = payload.model_dump()
    flow_hint = fields.pop("flow_id", None)
    dataset = MedallionDataset(project_id=project.id, **fields)
    db.add(dataset)
    db.flush()
    if attach_to_canvas:
        _attach_dataset_to_canvas(db, project, dataset, flow_hint)
    if project.status in (ProjectStatus.deployed, ProjectStatus.paused):
        # A paused project still has a real, live DAG in Airflow (just not currently
        # triggering) — an edit staled it exactly as much as it would a running one. Missing
        # this case meant editing anything on a paused project never showed "à redéployer".
        project.has_pending_changes = True
    return dataset


def _attach_dataset_to_canvas(db: Session, project: MedallionProject, dataset: MedallionDataset, flow_hint: int | None) -> None:
    """Module 21 correctif pré-recette, point 1 — « tout dataset créé par les routes existantes
    reçoit layer_id et flow_id (canvas actif ou canvas par défaut de sa couche) ». `flow_hint`
    (DatasetCreate.flow_id) is today never sent by any frontend caller — the "canvas actif"
    half of that sentence — but is validated and honored here so a future caller (FlowCanvas
    growing its own "add dataset" affordance) only needs to start sending it, not wait on a
    second backend change."""
    layer = flow = None
    if flow_hint is not None:
        flow = db.get(Flow, flow_hint)
        if flow is None or flow.project_id != project.id or flow.scope != FlowScope.child:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "invalid_canvas", "message": "Ce canvas n'existe pas ou n'est pas un canvas enfant de ce projet."})
        layer = db.get(ProjectLayer, flow.layer_id) if flow.layer_id is not None else None
        if layer is None or layer.role != dataset.layer:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "layer_role_mismatch", "message": "Le canvas choisi doit appartenir à une couche du même rôle que le dataset."})
    else:
        layer, flow = flow_bootstrap.default_canvas_for_role(db, project, dataset.layer)

    if flow is None or layer is None:
        return  # projet jamais bootstrappé (fixture de test construite à la main) — degrade proprement

    dataset.layer_id = layer.id
    dataset.flow_id = flow.id
    db.add(FlowNode(flow_id=flow.id, kind=FlowNodeKind.DATASET, dataset_id=dataset.id, is_ghost=False))
    db.flush()
    # Extension M21 — relie ce nouveau nœud à ses amonts/avals réels déjà présents dans ce même
    # canvas (voir flow_crud.sync_lineage_edges_for_flow) ; limite assumée : si l'amont d'un
    # dataset DÉJÀ attaché change plus tard sans repasser par cette fonction, l'arête n'apparaît
    # pas toute seule — couvert par la resynchronisation manuelle (POST .../sync-lineage-edges).
    flow_crud.sync_lineage_edges_for_flow(db, flow)


def upsert_dataset_internal(db: Session, project: MedallionProject, payload: DatasetCreate) -> MedallionDataset:
    """Module 13 execution only (services/pipeline_execute.py) — create_dataset_internal()
    always creates, which is right for the manual "Ajouter un dataset" flow but wrong here:
    execution_state.dataset_ids (the only thing that normally makes create_datasets() a
    one-time step) gets wiped every time the engineer re-runs map-intent/plan on the same
    project, so re-executing after a reformulated instruction would otherwise blindly create
    a second "sales" bronze dataset alongside the first — same name, same source — and
    Airflow's DAG then fails outright with a duplicate task id. Matching by (project, layer,
    name) first, and updating in place when found, makes re-execution idempotent by name
    regardless of what execution_state remembers."""
    existing = (
        db.query(MedallionDataset)
        .filter(MedallionDataset.project_id == project.id, MedallionDataset.layer == payload.layer, MedallionDataset.name == payload.name)
        .first()
    )
    if existing is None:
        return create_dataset_internal(db, project, payload)

    validate_lineage(db, project.id, payload.layer, payload.upstream_dataset_ids, payload.transform_type)
    # flow_id excluded like layer/name — this re-execution path never manages canvas placement
    # (no FlowNode lifecycle here), so blindly applying payload.flow_id (None on every Module 13
    # call) would silently null out whatever canvas the dataset was already attached to.
    for field, value in payload.model_dump(exclude={"layer", "name", "flow_id"}).items():
        setattr(existing, field, value)
    if project.status in (ProjectStatus.deployed, ProjectStatus.paused):
        project.has_pending_changes = True
    return existing
