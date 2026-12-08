"""Extension M21 — sous-dossiers purement visuels dans l'explorateur de flux (un dossier et son
contenu restent toujours dans la même couche). Même principe que MedallionFolder (M15) sur la
liste des projets : zéro lecture par dag_render/run_scope/task_ids/M17/les versions — seulement
l'explorateur, la palette Ctrl+K, et les deux mécanismes de sauvegarde (version_snapshot.py/
version_restore.py, project_portability.py), qui importent ce module pour éviter de dupliquer la
marche d'arbre / la logique find-or-create par chemin.

Convention de chemin partagée par tout ce module (et par ses appelants) : un dossier est
toujours identifié par `(layer_name, chemin)` où `chemin` est le tuple des noms de dossiers de
la racine jusqu'à LUI-MÊME inclus (jamais par id réel, jamais seulement le chemin du parent)."""
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.flow import Flow, FlowFolder, FlowScope, ProjectLayer


def create_folder(db: Session, *, project_id: int, layer: ProjectLayer, parent: FlowFolder | None, name: str, position: int = 0) -> FlowFolder:
    if parent is not None and parent.layer_id != layer.id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "cross_layer", "message": "Un dossier parent doit appartenir à la même couche."})
    folder = FlowFolder(project_id=project_id, layer_id=layer.id, parent_id=parent.id if parent else None, name=name, position=position)
    db.add(folder)
    db.flush()
    return folder


def move_folder(db: Session, folder: FlowFolder, new_parent: FlowFolder | None, position: int = 0) -> FlowFolder:
    if new_parent is not None:
        if new_parent.layer_id != folder.layer_id:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "cross_layer", "message": "Un dossier ne peut être déplacé que dans un dossier de la même couche."})
        current_id: int | None = new_parent.id
        while current_id is not None:
            if current_id == folder.id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": "folder_cycle", "message": "Un dossier ne peut pas être déplacé dans lui-même ou un de ses descendants."},
                )
            current = db.get(FlowFolder, current_id)
            current_id = current.parent_id if current else None
    folder.parent_id = new_parent.id if new_parent else None
    folder.position = position
    db.flush()
    return folder


def delete_folder(db: Session, folder: FlowFolder) -> None:
    """Supprimer un dossier ne supprime jamais son contenu : les sous-dossiers ET les canvas
    directement dedans remontent d'un niveau (vers `folder.parent_id`, racine si le dossier
    supprimé était déjà à la racine) — explicite ici plutôt que confié à une cascade BD, qui
    supprimerait tout le sous-arbre au lieu de le remonter."""
    db.query(FlowFolder).filter(FlowFolder.parent_id == folder.id).update({"parent_id": folder.parent_id})
    db.query(Flow).filter(Flow.folder_id == folder.id).update({"folder_id": folder.parent_id})
    db.flush()
    db.delete(folder)
    db.flush()


def move_flow_to_folder(db: Session, flow: Flow, folder: FlowFolder | None) -> Flow:
    if flow.scope != FlowScope.child:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "invalid_scope", "message": "Seul un canvas enfant (scope=child) peut être rangé dans un dossier."})
    if folder is not None and folder.layer_id != flow.layer_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"code": "cross_layer", "message": "Le dossier doit appartenir à la même couche que le canvas."})
    flow.folder_id = folder.id if folder else None
    db.flush()
    return flow


def folder_path(db: Session, folder_id: int | None) -> list[str]:
    """Chemin complet (racine -> ... -> ce dossier inclus), ou [] si `folder_id` est None."""
    if folder_id is None:
        return []
    names: list[str] = []
    current_id: int | None = folder_id
    while current_id is not None:
        current = db.get(FlowFolder, current_id)
        if current is None:
            break
        names.append(current.name)
        current_id = current.parent_id
    return list(reversed(names))


def serialize_folders(db: Session, project_id: int, layer_name_by_id: dict[int, str]) -> list[dict]:
    """Un enregistrement par dossier, triés parents-avant-enfants (profondeur croissante) —
    jamais d'id réel, même esprit que _serialize_layers_and_flows (version_snapshot.py).
    `parent_path` est le chemin du PARENT uniquement (None à la racine) ; `name` est distinct,
    même convention que les autres Exported*/snapshot de ce module (ExportedLayer, ...)."""
    folders = db.query(FlowFolder).filter(FlowFolder.project_id == project_id).all()
    by_id = {f.id: f for f in folders}

    def parent_path_of(f: FlowFolder) -> list[str]:
        names: list[str] = []
        current = by_id.get(f.parent_id) if f.parent_id else None
        while current is not None:
            names.append(current.name)
            current = by_id.get(current.parent_id) if current.parent_id else None
        return list(reversed(names))

    ordered = sorted(folders, key=lambda f: len(parent_path_of(f)))
    return [
        {
            "layer_name": layer_name_by_id.get(f.layer_id),
            "parent_path": parent_path_of(f) or None,
            "name": f.name,
            "position": f.position,
        }
        for f in ordered
    ]


def resolve_or_create_folders(
    db: Session, project_id: int, layer_id_by_name: dict[str, int], folders_snapshot: list[dict],
) -> dict[tuple[str, tuple[str, ...]], int]:
    """Pour chaque entrée du snapshot (déjà triée parents-avant-enfants — voir serialize_folders
    ci-dessus), cherche un dossier existant par (layer_id, parent_id, name) et le réutilise si
    trouvé, sinon le crée. Find-or-create plutôt que création aveugle : version_restore
    retrouve des couches existantes (pas toujours fraîches), dont des dossiers peuvent déjà
    exister ; côté bundle d'export, le cas normal ne trouve jamais rien à réutiliser (garanti
    par _check_name_collisions), mais le cas target_layer_id (couche cible déjà existante) peut
    réellement rencontrer un dossier homonyme déjà présent. Retourne une map
    (layer_name, chemin complet incluant son propre nom) -> folder_id, exploitable directement
    pour résoudre le folder_id d'un flux depuis son propre folder_path (même convention)."""
    path_to_id: dict[tuple[str, tuple[str, ...]], int] = {}

    for entry in folders_snapshot:
        layer_name = entry.get("layer_name")
        layer_id = layer_id_by_name.get(layer_name) if layer_name else None
        if layer_id is None:
            continue
        parent_path = tuple(entry.get("parent_path") or [])
        parent_id = path_to_id.get((layer_name, parent_path)) if parent_path else None

        query = db.query(FlowFolder).filter(FlowFolder.layer_id == layer_id, FlowFolder.name == entry["name"])
        query = query.filter(FlowFolder.parent_id.is_(None)) if parent_id is None else query.filter(FlowFolder.parent_id == parent_id)
        existing = query.first()
        if existing is not None:
            folder_id = existing.id
        else:
            new_folder = FlowFolder(project_id=project_id, layer_id=layer_id, parent_id=parent_id, name=entry["name"], position=entry.get("position", 0))
            db.add(new_folder)
            db.flush()
            folder_id = new_folder.id

        path_to_id[(layer_name, parent_path + (entry["name"],))] = folder_id

    return path_to_id


def folder_paths_by_project(db: Session, project_id: int, layer_name_by_id: dict[int, str]) -> dict[tuple[str, tuple[str, ...]], FlowFolder]:
    """Tous les dossiers vivants d'un projet, indexés par (nom de couche, chemin complet
    incluant son propre nom) — même format de clé que resolve_or_create_folders, pour que
    version_restore._reconcile_flows calcule une différence d'ensembles contre un snapshot."""
    folders = db.query(FlowFolder).filter(FlowFolder.project_id == project_id).all()
    by_id = {f.id: f for f in folders}

    def full_path_of(f: FlowFolder) -> tuple[str, ...]:
        names: list[str] = [f.name]
        current = by_id.get(f.parent_id) if f.parent_id else None
        while current is not None:
            names.append(current.name)
            current = by_id.get(current.parent_id) if current.parent_id else None
        return tuple(reversed(names))

    return {(layer_name_by_id.get(f.layer_id), full_path_of(f)): f for f in folders}
