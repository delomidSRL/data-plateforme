"""Module 21 — correctif pré-recette, point 1 : création automatique de la structure de flux
pour un projet TOUT JUSTE créé (couches Bronze/Silver/Gold, connexions WAREHOUSE/OBJECT_STORE,
un canvas enfant + un Master Flow par couche, un Master Flow projet Bronze -> Silver -> Gold).

Même structure que le backfill de la migration `a7c4e9b21d35` (voir sa docstring), mais sans la
partie "migrer les datasets déjà existants" — un projet qui vient d'être créé n'en a par
définition aucun. Extraite en service réutilisable (appelée par `create_project`) plutôt que
dupliquée, puisque ce chemin-ci, contrairement à la migration, n'a aucune contrainte
"n'importe jamais app.*" : la migration elle-même reste intouchée (un fichier de migration déjà
appliqué ne se réécrit pas).

Important : construit les lignes `Flow`/`FlowNode`/`FlowEdge` par simples `db.add(...)`, jamais
via `services.flow_crud` — ses fonctions (`create_flow`/`add_node`/`add_edge`) appellent toutes
`flag_structural_change`, qui basculerait immédiatement `orchestration_mode` à 'flows' et
poserait `has_pending_changes=True` sur un projet qui vient de naître. Exactement le même
raisonnement qui fait que la migration construit tout avec `sa.table()` plutôt qu'avec l'ORM :
cette structure est un échafaudage par défaut, pas une édition structurelle de l'utilisateur."""
from sqlalchemy.orm import Session

from app.models.data_source import DataSource
from app.models.flow import Flow, FlowEdge, FlowNode, FlowNodeKind, FlowScope, ProjectConnection, ProjectConnectionKind, ProjectLayer
from app.models.medallion import MedallionLayer, MedallionProject

_SOURCE_TYPE_TO_KIND = {
    "postgresql": ProjectConnectionKind.warehouse, "minio": ProjectConnectionKind.object_store,
    "oracle": ProjectConnectionKind.oracle, "mysql": ProjectConnectionKind.mysql,
}
# Localisation physique réelle d'aujourd'hui (dbt_project.py : +schema "silver"/"gold" globaux à
# tout le warehouse ; bronze = table d'import mirrorée dans le schéma "imports", jamais un schéma
# dédié par projet) — identique à la migration a7c4e9b21d35, ce n'est pas une convention "projet
# tout juste créé" vs "projet déjà existant", c'est une constante du système.
_LAYER_TARGET_SCHEMA = {MedallionLayer.bronze: "imports", MedallionLayer.silver: "silver", MedallionLayer.gold: "gold"}
_LAYER_POSITION = {MedallionLayer.bronze: 0, MedallionLayer.silver: 1, MedallionLayer.gold: 2}
_LAYER_LABEL = {MedallionLayer.bronze: "Bronze", MedallionLayer.silver: "Silver", MedallionLayer.gold: "Gold"}
_ROLE_ORDER = (MedallionLayer.bronze, MedallionLayer.silver, MedallionLayer.gold)


def bootstrap_project(db: Session, project: MedallionProject, *, warehouse_source_id: int, object_store_source_id: int) -> None:
    """Appelée une fois, à la création du projet (voir routes/medallion.py::create_project),
    dans la même transaction que le projet et son binding home. Flush (jamais commit) — le
    projet lui-même n'est pas encore garanti committé par l'appelant à ce point."""
    warehouse_source = db.get(DataSource, warehouse_source_id)
    object_store_source = db.get(DataSource, object_store_source_id)
    if warehouse_source is None or object_store_source is None:
        # Déjà validé par la route avant d'arriver ici — défensif seulement, jamais observé.
        return

    warehouse_conn = ProjectConnection(
        project_id=project.id, alias="WAREHOUSE",
        kind=_SOURCE_TYPE_TO_KIND.get(warehouse_source.type.value, ProjectConnectionKind.warehouse),
        data_source_id=warehouse_source.id,
    )
    db.add(warehouse_conn)
    db.add(ProjectConnection(
        project_id=project.id, alias="OBJECT_STORE",
        kind=_SOURCE_TYPE_TO_KIND.get(object_store_source.type.value, ProjectConnectionKind.object_store),
        data_source_id=object_store_source.id,
    ))
    db.flush()

    layer_by_role: dict[MedallionLayer, ProjectLayer] = {}
    for role in _ROLE_ORDER:
        layer = ProjectLayer(
            project_id=project.id, name=_LAYER_LABEL[role], role=role, position=_LAYER_POSITION[role],
            target_connection_id=warehouse_conn.id, target_schema=_LAYER_TARGET_SCHEMA[role], target_prefix=None,
        )
        db.add(layer)
        layer_by_role[role] = layer
    db.flush()

    # Un canvas enfant par couche (vide — aucun dataset à y placer, le projet vient de naître).
    child_flow_by_role: dict[MedallionLayer, Flow] = {}
    for role in _ROLE_ORDER:
        child_flow = Flow(project_id=project.id, layer_id=layer_by_role[role].id, scope=FlowScope.child, name=_LAYER_LABEL[role])
        db.add(child_flow)
        child_flow_by_role[role] = child_flow
    db.flush()

    # Un Master Flow par couche, qui référence le canvas enfant de cette même couche.
    layer_master_by_role: dict[MedallionLayer, Flow] = {}
    for role in _ROLE_ORDER:
        layer_master = Flow(project_id=project.id, layer_id=layer_by_role[role].id, scope=FlowScope.layer_master, name=f"Master Flow — {_LAYER_LABEL[role]}")
        db.add(layer_master)
        db.flush()
        db.add(FlowNode(flow_id=layer_master.id, kind=FlowNodeKind.FLOW, ref_flow_id=child_flow_by_role[role].id, x=0.0, y=0.0))
        layer_master_by_role[role] = layer_master
    db.flush()

    # Master Flow projet : Bronze -> Silver -> Gold, référençant les 3 Master Flows de couche.
    project_master = Flow(project_id=project.id, layer_id=None, scope=FlowScope.project_master, name="Master Flow")
    db.add(project_master)
    db.flush()
    node_by_role: dict[MedallionLayer, FlowNode] = {}
    for index, role in enumerate(_ROLE_ORDER):
        node = FlowNode(flow_id=project_master.id, kind=FlowNodeKind.FLOW, ref_flow_id=layer_master_by_role[role].id, x=float(index * 220), y=0.0)
        db.add(node)
        node_by_role[role] = node
    db.flush()
    db.add(FlowEdge(flow_id=project_master.id, from_node_id=node_by_role[MedallionLayer.bronze].id, to_node_id=node_by_role[MedallionLayer.silver].id))
    db.add(FlowEdge(flow_id=project_master.id, from_node_id=node_by_role[MedallionLayer.silver].id, to_node_id=node_by_role[MedallionLayer.gold].id))
    db.flush()

    # orchestration_mode et has_pending_changes ne sont jamais touchés ici — voir docstring.


def default_canvas_for_role(db: Session, project: MedallionProject, role: MedallionLayer) -> tuple[ProjectLayer | None, Flow | None]:
    """« Canvas par défaut de sa couche » (services/medallion_crud.py) : la couche de ce rôle la
    mieux classée (position, puis id — déterministe même si plusieurs couches partagent le même
    rôle, §2) et, sur cette couche, le plus ancien canvas enfant (le seul qu'une couche créée par
    `bootstrap_project` possède ; une couche créée à la main par l'écran Connexions et couches
    n'en a aucun jusqu'ici — un canvas enfant lui est alors créé à la volée, nommé comme la
    couche, pour qu'un dataset ait toujours un endroit où exister)."""
    layer = (
        db.query(ProjectLayer)
        .filter(ProjectLayer.project_id == project.id, ProjectLayer.role == role)
        .order_by(ProjectLayer.position, ProjectLayer.id)
        .first()
    )
    if layer is None:
        return None, None
    canvas = (
        db.query(Flow)
        .filter(Flow.layer_id == layer.id, Flow.scope == FlowScope.child)
        .order_by(Flow.id)
        .first()
    )
    if canvas is None:
        canvas = Flow(project_id=project.id, layer_id=layer.id, scope=FlowScope.child, name=layer.name)
        db.add(canvas)
        db.flush()
    return layer, canvas
