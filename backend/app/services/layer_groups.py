"""Extension M21 — regroupement purement visuel de plusieurs ProjectLayer entières d'un même
projet (ex. BM_bronze/BM_silver/BM_gold sous « BM »), transverse aux rôles bronze/silver/gold.
Même esprit que flow_folders.py : zéro lecture par dag_render/dbt_project/flow_bootstrap/
run_scope — `ProjectLayer.position` (l'ordre de secours réellement lu par dag_render) n'est
jamais modifié ici. Pas de nesting (besoin exprimé : un seul niveau), donc pas de marche d'arbre
comme flow_folders — find-or-create/diff se font directement par nom."""
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.flow import LayerGroup, ProjectLayer


def create_group(db: Session, *, project_id: int, name: str, position: int | None = None) -> LayerGroup:
    if position is None:
        position = db.query(LayerGroup).filter(LayerGroup.project_id == project_id).count()
    group = LayerGroup(project_id=project_id, name=name, position=position)
    db.add(group)
    db.flush()
    return group


def delete_group(db: Session, group: LayerGroup) -> None:
    """Supprimer un groupe ne supprime jamais ses couches membres : elles redeviennent non
    groupées (group_id=None), jamais confiées à une cascade BD."""
    db.query(ProjectLayer).filter(ProjectLayer.group_id == group.id).update({"group_id": None})
    db.flush()
    db.delete(group)
    db.flush()


def assign_layer_to_group(db: Session, layer: ProjectLayer, group: LayerGroup | None) -> ProjectLayer:
    if group is not None and group.project_id != layer.project_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "cross_project", "message": "Un groupe de couches doit appartenir au même projet que la couche."})
    layer.group_id = group.id if group else None
    db.flush()
    return layer


def serialize_groups(db: Session, project_id: int) -> list[dict]:
    """Un enregistrement par groupe, trié par position — jamais d'id réel, même esprit que
    flow_folders.serialize_folders."""
    groups = db.query(LayerGroup).filter(LayerGroup.project_id == project_id).order_by(LayerGroup.position).all()
    return [{"name": g.name, "position": g.position} for g in groups]


def resolve_or_create_groups(db: Session, project_id: int, groups_snapshot: list[dict]) -> dict[str, int]:
    """Find-or-create par (project_id, name) — pour version_restore.py/project_portability.py.
    Retourne une map name -> group_id."""
    existing = {g.name: g for g in db.query(LayerGroup).filter(LayerGroup.project_id == project_id).all()}
    name_to_id: dict[str, int] = {}
    for entry in groups_snapshot:
        name = entry["name"]
        group = existing.get(name)
        if group is None:
            group = LayerGroup(project_id=project_id, name=name, position=entry.get("position", 0))
            db.add(group)
            db.flush()
            existing[name] = group
        name_to_id[name] = group.id
    return name_to_id


def group_ids_by_project(db: Session, project_id: int) -> dict[str, LayerGroup]:
    """Tous les groupes vivants d'un projet, indexés par nom — pour que
    version_restore._reconcile_flows calcule une différence d'ensembles contre un snapshot."""
    return {g.name: g for g in db.query(LayerGroup).filter(LayerGroup.project_id == project_id).all()}
