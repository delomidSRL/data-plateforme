"""Module 21 étape 2 — CRUD des connexions déclarées par projet (project_connections) : un
alias par (project_id, data_source_id). Test de connexion = réutilise services/connections.py ;
mapping prod = lecture du binding_source_mapping existant (M17), par data_source_id — §3 :
« clé = alias » désigne l'usage côté utilisateur, pas une seconde table de mapping."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps_medallion import get_owned_project
from app.core.security import decrypt_secret
from app.db.session import get_db
from app.models.binding_source_mapping import BindingSourceMapping
from app.models.data_source import DataSource
from app.models.flow import ProjectConnection, ProjectLayer
from app.models.medallion import MedallionProject
from app.models.project_environment_binding import ProjectEnvironmentBinding
from app.models.server import Environment
from app.schemas.flow import ConnectionProdMappingOut, ConnectionTestOut, ProjectConnectionCreate, ProjectConnectionOut, ProjectConnectionUpdate
from app.services import connections as connections_service

router = APIRouter(prefix="/api/medallion/projects", tags=["medallion-connections"])


def _get_project_connection(pid: int, cid: int, db: Session) -> ProjectConnection:
    connection = db.get(ProjectConnection, cid)
    if connection is None or connection.project_id != pid:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connexion introuvable.")
    return connection


@router.get("/{pid}/connections", response_model=list[ProjectConnectionOut])
def list_connections(pid: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    return db.query(ProjectConnection).filter(ProjectConnection.project_id == project.id).order_by(ProjectConnection.alias).all()


@router.post("/{pid}/connections", response_model=ProjectConnectionOut, status_code=status.HTTP_201_CREATED)
def create_connection(pid: int, payload: ProjectConnectionCreate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    source = db.get(DataSource, payload.data_source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source de données introuvable.")
    connection = ProjectConnection(project_id=project.id, alias=payload.alias, kind=payload.kind, data_source_id=source.id)
    db.add(connection)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Ce projet a déjà une connexion « {payload.alias} ».")
    db.refresh(connection)
    return connection


@router.patch("/{pid}/connections/{cid}", response_model=ProjectConnectionOut)
def update_connection(pid: int, cid: int, payload: ProjectConnectionUpdate, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    connection = _get_project_connection(pid, cid, db)
    if payload.alias is not None:
        connection.alias = payload.alias
    if payload.data_source_id is not None:
        source = db.get(DataSource, payload.data_source_id)
        if source is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source de données introuvable.")
        connection.data_source_id = source.id
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Ce projet a déjà une connexion « {connection.alias} ».")
    db.refresh(connection)
    return connection


@router.delete("/{pid}/connections/{cid}", status_code=status.HTTP_204_NO_CONTENT)
def delete_connection(pid: int, cid: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    connection = _get_project_connection(pid, cid, db)
    if db.query(ProjectLayer).filter(ProjectLayer.target_connection_id == connection.id).first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cette connexion est la cible d'au moins une couche ; changez leur cible avant de la supprimer.")
    db.delete(connection)
    db.commit()
    return None


@router.post("/{pid}/connections/{cid}/test", response_model=ConnectionTestOut)
def test_connection(pid: int, cid: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    connection = _get_project_connection(pid, cid, db)
    source = db.get(DataSource, connection.data_source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source de données introuvable.")
    result = connections_service.test_connection(
        source.type, source.host, source.port, source.database_name, source.username,
        decrypt_secret(source.secret_encrypted), source.options,
    )
    return ConnectionTestOut(ok=result.reachable, message=result.message)


@router.get("/{pid}/connections/{cid}/prod-mapping", response_model=ConnectionProdMappingOut)
def get_prod_mapping(pid: int, cid: int, project: MedallionProject = Depends(get_owned_project), db: Session = Depends(get_db)):
    connection = _get_project_connection(pid, cid, db)
    prod_binding = (
        db.query(ProjectEnvironmentBinding)
        .filter(ProjectEnvironmentBinding.project_id == project.id, ProjectEnvironmentBinding.environment == Environment.prod)
        .first()
    )
    if prod_binding is None:
        return ConnectionProdMappingOut(has_prod_binding=False, origin_source_id=connection.data_source_id)
    mapping = (
        db.query(BindingSourceMapping)
        .filter(BindingSourceMapping.binding_id == prod_binding.id, BindingSourceMapping.origin_source_id == connection.data_source_id)
        .first()
    )
    if mapping is None:
        return ConnectionProdMappingOut(has_prod_binding=True, origin_source_id=connection.data_source_id)
    return ConnectionProdMappingOut(has_prod_binding=True, origin_source_id=connection.data_source_id, target_source_id=mapping.target_source_id, confirmed=mapping.confirmed)
