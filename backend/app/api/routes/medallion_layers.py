"""Module 21 étape 2 — CRUD des couches projet (project_layers) : libellé libre + rôle
technique imposé (§1 point 3). Réordonnancement et changement de cible (bloqué si des
datasets existent déjà sur cette couche, sauf confirmation explicite, §5 étape 2)."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps_medallion import get_owned_project
from app.db.session import get_db
from app.models.flow import Flow, LayerGroup, ProjectConnection, ProjectLayer
from app.models.medallion import MedallionDataset, MedallionProject
from app.schemas.flow import (
    LayerGroupCreate, LayerGroupOut, LayerGroupUpdate, LayerReorderRequest, ProjectLayerCreate,
    ProjectLayerGroupAssign, ProjectLayerOut, ProjectLayerRetarget, ProjectLayerUpdate,
)
from app.services import flow_crud, layer_groups

router = APIRouter(prefix="/api/medallion/projects", tags=["medallion-layers"])


def _get_project_layer(pid: int, layer_id: int, db: Session) -> ProjectLayer:
    layer = db.get(ProjectLayer, layer_id)
    if layer is None or layer.project_id != pid:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Couche introuvable.")
    return layer


def _get_layer_group(pid: int, group_id: int, db: Session) -> LayerGroup:
    group = db.get(LayerGroup, group_id)
    if group is None or group.project_id != pid:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Groupe de couches introuvable.")
    return group


@router.get("/{pid}/layers", response_model=list[ProjectLayerOut])
def list_layers(pid: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    return db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).order_by(ProjectLayer.position, ProjectLayer.id).all()


@router.post("/{pid}/layers", response_model=ProjectLayerOut, status_code=status.HTTP_201_CREATED)
def create_layer(pid: int, payload: ProjectLayerCreate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    connection = db.get(ProjectConnection, payload.target_connection_id)
    if connection is None or connection.project_id != project.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connexion introuvable.")
    _check_connection_kind_matches_target(connection, target_prefix=payload.target_prefix)

    position = payload.position
    if position is None:
        position = (db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).count())
    layer = ProjectLayer(
        project_id=project.id, name=payload.name, role=payload.role, position=position,
        target_connection_id=connection.id, target_schema=payload.target_schema, target_prefix=payload.target_prefix,
    )
    db.add(layer)
    flow_crud.flag_structural_change(db, project.id)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ce projet a déjà une couche de ce nom.")
    db.refresh(layer)
    return layer


@router.patch("/{pid}/layers/{layer_id}", response_model=ProjectLayerOut)
def rename_layer(pid: int, layer_id: int, payload: ProjectLayerUpdate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    layer = _get_project_layer(pid, layer_id, db)
    layer.name = payload.name
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ce projet a déjà une couche de ce nom.")
    db.refresh(layer)
    return layer


@router.patch("/{pid}/layers/reorder", response_model=list[ProjectLayerOut])
def reorder_layers(pid: int, payload: LayerReorderRequest, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    layers_by_id = {l.id: l for l in db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).all()}
    for entry in payload.layers:
        layer = layers_by_id.get(entry.id)
        if layer is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Couche {entry.id} introuvable.")
        layer.position = entry.position
    flow_crud.flag_structural_change(db, project.id)
    db.commit()
    return db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).order_by(ProjectLayer.position, ProjectLayer.id).all()


@router.patch("/{pid}/layers/{layer_id}/target", response_model=ProjectLayerOut)
def retarget_layer(pid: int, layer_id: int, payload: ProjectLayerRetarget, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    layer = _get_project_layer(pid, layer_id, db)
    connection = db.get(ProjectConnection, payload.target_connection_id)
    if connection is None or connection.project_id != project.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connexion introuvable.")
    if payload.target_prefix and layer.role.value != "bronze":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "invalid_scope", "message": "Une cible S3 (target_prefix) n'est autorisée que pour une couche de rôle bronze."})
    _check_connection_kind_matches_target(connection, target_prefix=payload.target_prefix)

    has_physical_tables = db.query(MedallionDataset).filter(MedallionDataset.layer_id == layer.id).first() is not None
    if has_physical_tables and not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": "Cette couche a déjà des datasets déployés — changer sa cible peut orpheliner leurs tables physiques. Renvoyez la requête avec confirm=true pour forcer.", "has_physical_tables": True},
        )

    layer.target_connection_id = connection.id
    layer.target_schema = payload.target_schema
    layer.target_prefix = payload.target_prefix
    flow_crud.flag_structural_change(db, project.id)
    db.commit()
    db.refresh(layer)
    return layer


@router.delete("/{pid}/layers/{layer_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_layer(pid: int, layer_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    layer = _get_project_layer(pid, layer_id, db)
    if db.query(MedallionDataset).filter(MedallionDataset.layer_id == layer.id).first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cette couche a des datasets ; déplacez-les d'abord vers une autre couche de même rôle.")
    if db.query(Flow).filter(Flow.layer_id == layer.id).first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cette couche a des flux (canvas enfant / Master Flow) ; supprimez-les d'abord.")
    db.delete(layer)
    flow_crud.flag_structural_change(db, project.id)
    db.commit()
    return None


@router.patch("/{pid}/layers/{layer_id}/group", response_model=ProjectLayerOut)
def assign_layer_group(pid: int, layer_id: int, payload: ProjectLayerGroupAssign, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    """Extension M21 — regroupement purement visuel : contrairement aux autres routes de ce
    fichier, n'appelle jamais flag_structural_change (voir services/layer_groups.py)."""
    layer = _get_project_layer(pid, layer_id, db)
    group = _get_layer_group(pid, payload.group_id, db) if payload.group_id is not None else None
    layer_groups.assign_layer_to_group(db, layer, group)
    db.commit()
    db.refresh(layer)
    return layer


@router.get("/{pid}/layer-groups", response_model=list[LayerGroupOut])
def list_layer_groups(pid: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    return db.query(LayerGroup).filter(LayerGroup.project_id == project.id).order_by(LayerGroup.position, LayerGroup.id).all()


@router.post("/{pid}/layer-groups", response_model=LayerGroupOut, status_code=status.HTTP_201_CREATED)
def create_layer_group(pid: int, payload: LayerGroupCreate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    try:
        group = layer_groups.create_group(db, project_id=project.id, name=payload.name, position=payload.position)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ce projet a déjà un groupe de couches de ce nom.")
    db.refresh(group)
    return group


@router.patch("/{pid}/layer-groups/{group_id}", response_model=LayerGroupOut)
def update_layer_group(pid: int, group_id: int, payload: LayerGroupUpdate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    group = _get_layer_group(pid, group_id, db)
    if payload.name is not None:
        group.name = payload.name
    if payload.position is not None:
        group.position = payload.position
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ce projet a déjà un groupe de couches de ce nom.")
    db.refresh(group)
    return group


@router.delete("/{pid}/layer-groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_layer_group(pid: int, group_id: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    group = _get_layer_group(pid, group_id, db)
    layer_groups.delete_group(db, group)
    db.commit()
    return None


def _check_connection_kind_matches_target(connection: ProjectConnection, *, target_prefix: str | None) -> None:
    expected_kind = "object_store" if target_prefix else "warehouse"
    if connection.kind.value != expected_kind:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "connection_kind_mismatch", "message": f"Une cible {'S3' if target_prefix else 'Postgres'} nécessite une connexion de type « {expected_kind} » (reçu « {connection.kind.value} »)."},
        )
