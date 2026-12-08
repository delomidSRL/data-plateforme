from pydantic import BaseModel, Field

from app.models.flow import FlowEdgeCondition, FlowNodeKind, FlowParamType, FlowScope, ProjectConnectionKind
from app.models.medallion import LoadMode, Materialization, MedallionLayer, TransformType

# Bundle format for moving one medallion project between platform deployments ("Exporter" /
# "Importer un projet"). Real database ids never survive a move (the target deployment has its
# own id space entirely) — every cross-reference inside the bundle uses a bundle-local sequential
# id instead, remapped to real ids only once each dataset is actually (re)created on import.


class ExportedDataset(BaseModel):
    local_id: int
    layer: MedallionLayer
    name: str
    load_mode: LoadMode | None = None
    dbt_model_name: str | None = None
    sql: str | None = None
    materialization: Materialization | None = None
    transform_type: TransformType = TransformType.dbt
    upstream_local_ids: list[int] = Field(default_factory=list)
    description: str | None = None


class ExportedStructuration(BaseModel):
    dataset_local_id: int
    column_mapping: list[dict]


class ExportedMacro(BaseModel):
    name: str
    description: str | None = None
    definition: str


class ExportedDqFlag(BaseModel):
    flag_name: str
    category: str
    source_rule: str | None = None
    issue_type: str | None = None


class ExportedBronzeHint(BaseModel):
    """What the target deployment needs to (re)create this bronze entity's real data before
    the dataset itself can be created: the physical bronze table name every reference inside
    the bundle already assumes (dataset.name == bronze mirror table == FileImport.target_table,
    the same convention `_sources_yml` requires — see payload_structure.render_unpacked_typed_models),
    and, when still known, the original file name purely as a human hint in the re-upload wizard.

    `source_file_import_id`/`auto_transferable` — flow-copy feature, same-deployment copy only
    (never meaningful once a bundle has been saved to disk and re-uploaded on a DIFFERENT
    deployment, where this id wouldn't resolve to anything local): when the bronze entity's
    last import is still archived and was loaded in payload mode (the only mode that reloads
    synchronously with no human mapping-validation step), the backend fetches those archived
    bytes and replays the import against the destination itself — see
    project_portability._auto_copy_bronze_file_import — so the wizard never has to ask the user
    to re-upload the file by hand. `auto_transferable` is the pre-computed, re-validated-at-use
    verdict the wizard/preview can trust without re-deriving this eligibility logic itself;
    `source_file_import_id` is the internal token actually used server-side."""

    dataset_local_id: int
    target_table: str
    suggested_filename: str | None = None
    source_file_import_id: int | None = None
    auto_transferable: bool = False


class ExportedConnection(BaseModel):
    """Module 21 étape 10 — jamais `data_source_id` (ne résoudrait rien sur un autre
    déploiement) : résolu au réimport via `ProjectImportCommit.connection_mapping`/
    `copy_flow_into_project`'s `connection_mapping`, par alias (voir
    project_portability._materialize_bundle_flows)."""

    alias: str
    kind: ProjectConnectionKind


class ExportedLayer(BaseModel):
    name: str
    role: MedallionLayer
    position: int
    connection_alias: str | None = None
    target_schema: str | None = None
    target_prefix: str | None = None
    # Extension M21 (groupes de couches) — nom stable, jamais id réel ; None si non groupée.
    group_name: str | None = None


class ExportedLayerGroup(BaseModel):
    """Extension M21 (groupes de couches) — même convention que le reste de ce module : jamais
    d'id réel. Pas de nesting (voir services/layer_groups.py)."""

    name: str
    position: int = 0


class ExportedFlowFolder(BaseModel):
    """Extension M21 (sous-dossiers) — même convention que le reste de ce module : jamais d'id
    réel. `parent_path` est le chemin du PARENT uniquement (None à la racine), `name` distinct —
    même esprit que ExportedLayer/ExportedFlow."""

    layer_name: str
    parent_path: list[str] | None = None
    name: str
    position: int = 0


class ExportedFlow(BaseModel):
    name: str
    scope: FlowScope
    description: str | None = None
    position_json: dict | None = None
    layer_name: str | None = None
    schedule: str | None = None
    # Extension M21 (sous-dossiers) — chemin complet (racine -> ... -> son propre dossier
    # inclus) ; None si à la racine ou pour tout flux non scope=child.
    folder_path: list[str] | None = None


class ExportedFlowNode(BaseModel):
    """`dataset_local_id` — jamais un nom : réutilise le même mécanisme de local_id déjà
    posé pour `ExportedDataset` (cohérent avec le reste du bundle), résolu au réimport via
    le `local_to_real` que `_materialize_bundle_datasets` construit déjà."""

    flow_name: str
    index_in_flow: int
    kind: FlowNodeKind
    dataset_local_id: int | None = None
    is_ghost: bool = False
    ref_flow_name: str | None = None
    param_bindings: dict = Field(default_factory=dict)
    x: float = 0.0
    y: float = 0.0


class ExportedFlowEdge(BaseModel):
    flow_name: str
    from_index: int
    to_index: int
    condition: FlowEdgeCondition = FlowEdgeCondition.on_success


class ExportedFlowParam(BaseModel):
    flow_name: str
    name: str
    type: FlowParamType
    default: str | None = None
    required: bool = False
    enum_values: list | None = None
    is_secret_ref: bool = False


class ProjectExportBundle(BaseModel):
    format_version: int = 1
    project_name: str
    dbt_project_name: str
    target: str
    description: str | None = None
    datasets: list[ExportedDataset]
    structurations: list[ExportedStructuration]
    macros: list[ExportedMacro]
    dq_flags: list[ExportedDqFlag]
    bronze_hints: list[ExportedBronzeHint]
    # Module 21 étape 10 — défaut [] : un bundle construit avant cette étape (ou par un export
    # qui n'a trouvé aucun canvas à inclure) reste valide, import_project/copy_flow_into_project
    # deviennent simplement des no-ops sur ces 6 listes.
    connections: list[ExportedConnection] = Field(default_factory=list)
    layers: list[ExportedLayer] = Field(default_factory=list)
    # Extension M21 (groupes de couches) — défaut [] : un bundle antérieur à cette extension
    # reste valide, _materialize_bundle_flows devient simplement un no-op sur cette liste.
    layer_groups: list[ExportedLayerGroup] = Field(default_factory=list)
    # Extension M21 (sous-dossiers) — défaut [] : un bundle antérieur à cette extension reste
    # valide, _materialize_bundle_flows devient simplement un no-op sur cette liste.
    flow_folders: list[ExportedFlowFolder] = Field(default_factory=list)
    flows: list[ExportedFlow] = Field(default_factory=list)
    flow_nodes: list[ExportedFlowNode] = Field(default_factory=list)
    flow_edges: list[ExportedFlowEdge] = Field(default_factory=list)
    flow_params: list[ExportedFlowParam] = Field(default_factory=list)


class ProjectImportCommit(BaseModel):
    bundle: ProjectExportBundle
    project_name: str = Field(min_length=1, max_length=120)
    dbt_project_name: str = Field(min_length=1, max_length=120)
    object_store_source_id: int
    warehouse_source_id: int
    airflow_instance_id: int
    superset_instance_id: int | None = None
    # Module 21 étape 10 — "reconnexion guidée des alias" : alias (ExportedConnection.alias) ->
    # data_source_id sur CE déploiement, un par entrée de bundle.connections. Un alias absent
    # de cette map n'est tout simplement pas recréé (voir _materialize_bundle_flows) — aucune
    # couche/aucun flux qui en dépendrait ne l'est non plus, best-effort comme le reste de cette
    # réconciliation, jamais une erreur bloquante côté import lui-même.
    connection_mapping: dict[str, int] = Field(default_factory=dict)


class FlowImportCommit(BaseModel):
    """Module 21 étape 10 — remplace le corps brut `ProjectExportBundle` que
    POST /{pid}/import-flow acceptait jusqu'ici (§"copier un canvas" existant, périmètre
    dataset uniquement) : `bundle` reste le même objet, `connection_mapping` et
    `target_layer_id` sont les deux seuls ajouts. `target_layer_id` — optionnel : force
    tous les flux du bundle à s'attacher à CETTE couche du projet destination plutôt qu'à
    celle déclarée par leur propre `layer_name` (§5 "copier un canvas enfant vers une autre
    couche" — y compris vers une couche du projet source lui-même, `project` pouvant être le
    projet source)."""

    bundle: ProjectExportBundle
    connection_mapping: dict[str, int] = Field(default_factory=dict)
    target_layer_id: int | None = None


class BundleRenameRequest(BaseModel):
    """Flow-copy feature — resolves a 409 name collision (see
    project_portability._check_name_collisions/_check_cross_project_table_collisions)
    in-place instead of sending the user away to fix it by hand: renames one conflicting
    dataset INSIDE a not-yet-committed bundle and propagates that rename to every reference to
    it in the bundle's own SQL — see project_portability.rename_bundle_dataset. Stateless, no
    project/DB access, pure JSON in/out."""

    bundle: ProjectExportBundle
    layer: MedallionLayer
    old_name: str
    new_name: str = Field(min_length=1, max_length=120)
