"""Extension M21 — CRUD des sous-dossiers de l'explorateur de flux, par-dessus
flow_folders.py. Un dossier appartient toujours à une couche (project_layers) et ne peut
contenir que des sous-dossiers de la même couche + des canvas (Flow scope=child) de cette même
couche — jamais un Master Flow, jamais une autre couche."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps_medallion import get_owned_project
from app.db.session import get_db
from app.models.flow import FlowFolder, ProjectLayer
from app.models.medallion import MedallionProject
from app.schemas.flow import FolderCreate, FolderMove, FolderOut, FolderUpdate
from app.schemas.medallion import RunOut
from app.services import flow_folders, run_scope
from app.api.routes.medallion import _resolve_flow_params_for_trigger, _trigger_scoped_run

router = APIRouter(prefix="/api/medallion/projects", tags=["medallion-flow-folders"])

_DUPLICATE_NAME_DETAIL = {"code": "duplicate_name", "message": "Un dossier porte déjà ce nom à cet emplacement."}


def _get_project_folder(pid: int, fid: int, db: Session) -> FlowFolder:
    folder = db.get(FlowFolder, fid)
    if folder is None or folder.project_id != pid:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dossier introuvable.")
    return folder


@router.get("/{pid}/folders", response_model=list[FolderOut])
def list_folders(pid: int, layer_id: int | None = None, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    query = db.query(FlowFolder).filter(FlowFolder.project_id == project.id)
    if layer_id is not None:
        query = query.filter(FlowFolder.layer_id == layer_id)
    return query.order_by(FlowFolder.position, FlowFolder.id).all()


@router.post("/{pid}/folders", response_model=FolderOut, status_code=status.HTTP_201_CREATED)
def create_folder(pid: int, payload: FolderCreate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    layer = db.get(ProjectLayer, payload.layer_id)
    if layer is None or layer.project_id != project.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Couche introuvable.")
    parent = None
    if payload.parent_id is not None:
        parent = _get_project_folder(pid, payload.parent_id, db)

    try:
        folder = flow_folders.create_folder(db, project_id=project.id, layer=layer, parent=parent, name=payload.name, position=payload.position)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_NAME_DETAIL)
    db.refresh(folder)
    return folder


@router.patch("/{pid}/folders/{fid}", response_model=FolderOut)
def rename_folder(pid: int, fid: int, payload: FolderUpdate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    folder = _get_project_folder(pid, fid, db)
    if payload.name is not None:
        folder.name = payload.name
    if payload.position is not None:
        folder.position = payload.position
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_NAME_DETAIL)
    db.refresh(folder)
    return folder


@router.post("/{pid}/folders/{fid}/move", response_model=FolderOut)
def move_folder(pid: int, fid: int, payload: FolderMove, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    folder = _get_project_folder(pid, fid, db)
    new_parent = _get_project_folder(pid, payload.parent_id, db) if payload.parent_id is not None else None
    try:
        flow_folders.move_folder(db, folder, new_parent, payload.position)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE_NAME_DETAIL)
    db.refresh(folder)
    return folder


@router.delete("/{pid}/folders/{fid}", status_code=status.HTTP_204_NO_CONTENT)
def delete_folder(pid: int, fid: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    folder = _get_project_folder(pid, fid, db)
    flow_folders.delete_folder(db, folder)
    db.commit()
    return None


@router.post("/{pid}/folders/{fid}/run", response_model=RunOut, status_code=status.HTTP_201_CREATED)
async def run_folder(pid: int, fid: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    """« Exécuter les canvas du dossier » (bonus) — borne le dagRun à l'union des fermetures de
    chaque canvas du dossier et de ses sous-dossiers (run_scope.compute_folder_scope), même
    mécanisme que « Exécuter ce flux »."""
    if not project.dag_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Déployez le projet avant de l'exécuter.")
    _get_project_folder(pid, fid, db)
    scope = run_scope.compute_folder_scope(db, fid)
    params = _resolve_flow_params_for_trigger(db, project, {})
    return await _trigger_scoped_run(db, project, scope, project.home_binding, params=params)
