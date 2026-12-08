from datetime import datetime, date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.medallion import (
    LoadMode,
    Materialization,
    MedallionLayer,
    MLObjective,
    OrchestrationMode,
    ProjectStatus,
    ProjectTarget,
    RunState,
    TestStatus,
    TransformType,
)


class FolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def _trim(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Le nom du dossier ne peut pas être vide.")
        return self


class FolderUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def _trim(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Le nom du dossier ne peut pas être vide.")
        return self


class FolderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    project_count: int = 0
    created_at: datetime


class ProjectFolderUpdate(BaseModel):
    folder_id: int | None = None


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = None
    object_store_source_id: int
    warehouse_source_id: int
    airflow_instance_id: int
    superset_instance_id: int | None = None
    dbt_project_name: str = Field(min_length=1, max_length=120)
    target: ProjectTarget = ProjectTarget.dev
    schedule: str | None = None


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    schedule: str | None = None
    target: ProjectTarget | None = None
    superset_instance_id: int | None = None
    # Connexions & Couches — "Définir comme warehouse du projet" : seul writer du binding
    # home/dev après la création du projet (jusqu'ici fixé une fois pour toutes par
    # create_project, jamais répointé ensuite, contrairement à son équivalent prod via
    # promotion.upsert_prod_binding).
    warehouse_source_id: int | None = None
    # File Watcher §7 — recipient for watch detection/auto-relaunch alerts. "" clears it
    # (same convention as the other optional strings here); None (unset) leaves it untouched.
    watch_alert_email: str | None = Field(default=None, max_length=255)

    @field_validator("watch_alert_email")
    @classmethod
    def _basic_email_shape(cls, v: str | None) -> str | None:
        if v and v.strip() and "@" not in v:
            raise ValueError("doit être une adresse e-mail valide.")
        return v


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    object_store_source_id: int
    warehouse_source_id: int
    airflow_instance_id: int
    superset_instance_id: int | None = None
    dbt_project_name: str
    target: ProjectTarget
    schedule: str | None = None
    dag_id: str | None = None
    dag_file_path: str | None = None
    status: ProjectStatus
    has_pending_changes: bool
    # Module 21 étape 4 §3 — lu par la bannière "Orchestration par flux active" du frontend ;
    # bascule automatiquement vers `flows` au premier changement structurel (flow_crud.
    # flag_structural_change), jamais réglable directement par l'utilisateur.
    orchestration_mode: OrchestrationMode = OrchestrationMode.legacy
    active_version_id: int | None = None
    created_at: datetime
    # Module 15 — presentation-only grouping, never touches build/run/lineage/RBAC.
    folder_id: int | None = None
    # Module 17 — the home binding's environment (dev|prod); read-only, drives the project
    # header's environment badge (§3.6).
    environment: str
    # Module 19 §8 — set by workspace_sync after a code edit; "error" blocks every build.
    workspace_parse_status: str = "ok"
    workspace_parse_errors: list[dict] | None = None
    # File Watcher §7 — recipient for watch detection/auto-relaunch alerts (None = not configured).
    watch_alert_email: str | None = None
    # Module 21 étape 1 — None pour tout projet hors domaine (100% des projets avant M21) ;
    # lu par le frontend pour savoir si le projet se pilote par son propre Master Flow ou par
    # le cron de son domaine (étape 7 §a).
    domain_id: int | None = None


class DatasetCreate(BaseModel):
    layer: MedallionLayer
    name: str = Field(min_length=1, max_length=120)

    # bronze
    source_id: int | None = None
    source_object: str | None = None
    load_mode: LoadMode | None = None
    incremental_key: str | None = None
    partition_by: str | None = None

    # silver/gold (dbt)
    dbt_model_name: str | None = None
    materialization: Materialization | None = None
    sql: str | None = None

    # gold (Python / Calcul ML)
    transform_type: TransformType = TransformType.dbt
    ml_objective: MLObjective = MLObjective.none
    python_code: str | None = None
    template_id: int | None = None
    output_table: str | None = None

    upstream_dataset_ids: list[int] = Field(default_factory=list)
    tests: list[dict] = Field(default_factory=list)
    description: str | None = None

    # Module 21 correctif pré-recette, point 1 — « canvas actif » : le canvas enfant (scope
    # child) où placer ce dataset. Omis (le cas de tout appelant aujourd'hui) -> le canvas par
    # défaut de sa couche (services/medallion_crud._attach_dataset_to_canvas).
    flow_id: int | None = None

    @model_validator(mode="after")
    def _validate_layer_fields(self):
        if self.layer == MedallionLayer.bronze:
            if not self.source_id or not self.source_object:
                raise ValueError("Un dataset bronze nécessite source_id et source_object.")
            self.load_mode = self.load_mode or LoadMode.full
        elif self.transform_type == TransformType.python:
            if self.layer != MedallionLayer.gold:
                raise ValueError("Un nœud Python (Calcul ML) doit être de couche gold.")
            if not self.python_code:
                raise ValueError("Un nœud Python nécessite du code (python_code).")
        else:
            if not self.dbt_model_name or not self.sql:
                raise ValueError("Un dataset silver/gold nécessite dbt_model_name et sql.")
            self.materialization = self.materialization or Materialization.view
        return self


class DatasetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    source_id: int | None = None
    source_object: str | None = None
    load_mode: LoadMode | None = None
    incremental_key: str | None = None
    partition_by: str | None = None
    dbt_model_name: str | None = None
    materialization: Materialization | None = None
    sql: str | None = None
    transform_type: TransformType | None = None
    ml_objective: MLObjective | None = None
    python_code: str | None = None
    template_id: int | None = None
    output_table: str | None = None
    upstream_dataset_ids: list[int] | None = None
    tests: list[dict] | None = None
    description: str | None = None


class DatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    layer: MedallionLayer
    name: str
    source_id: int | None = None
    source_object: str | None = None
    load_mode: LoadMode | None = None
    incremental_key: str | None = None
    partition_by: str | None = None
    bronze_location: str | None = None
    dbt_model_name: str | None = None
    materialization: Materialization | None = None
    sql: str | None = None
    transform_type: TransformType
    ml_objective: MLObjective
    python_code: str | None = None
    template_id: int | None = None
    output_table: str | None = None
    upstream_dataset_ids: list[int]
    tests: list[dict]
    description: str | None = None
    last_row_count: int | None = None
    last_loaded_at: datetime | None = None
    last_test_status: TestStatus
    created_at: datetime
    # Module 6 extension (payload & structuration) — bronze-only; true when this dataset's
    # source_object resolves to a payload-mode FileImport. Computed, never stored.
    payload_backed: bool = False
    # Module 19 §8 — `visual` (built through the canvas forms) | `code` (its model file was
    # created directly in the Code tab). Stored, unlike the two below.
    origin: str = "visual"
    # §4.4 — computed, never stored: true once this dataset's linked file diverges from its
    # generated base. Drives the canvas badge and the read-only declarative form.
    code_modified: bool = False


class DatasetFlowNodeOut(BaseModel):
    """Flow-copy feature — the flow-pick preview's own lightweight shape (see
    run_scope.selection_closure): just enough to list what's about to be copied, grouped by
    layer, before the user picks a destination. `auto_included` — this node wasn't one of the
    ids the user actually checked on the canvas, it was pulled in because something checked
    depends on it (its upstream closure) — shown distinctly so the count isn't a surprise."""

    id: int
    layer: MedallionLayer
    name: str
    auto_included: bool = False


class DatasetColumnOut(BaseModel):
    column: str
    type: str


class DatasetColumnsOut(BaseModel):
    columns: list[DatasetColumnOut]
    table_exists: bool
    # true when `columns` came from a saved structuration contract (the dataset's
    # `05_validated_<name>` model, Module 18 §7.5) rather than the raw bronze payload table —
    # callers authoring SQL should then reference `{{ ref('05_validated_<name>') }}`, not
    # `{{ source('bronze', ...) }}`.
    structured: bool = False


class PreviewResult(BaseModel):
    dbt_sql: dict[str, str]
    python_tasks: dict[str, str] = {}
    dag_py: str
    warnings: list[str] = []


class DataSampleColumnOut(BaseModel):
    name: str
    type: str


class DataSampleTargetOut(BaseModel):
    kind: str  # "materialized" | "source"
    schema_name: str
    table: str
    source_name: str


class DataSampleOut(BaseModel):
    status: str  # ok | not_materialized | not_found | unreachable | timeout
    message: str | None = None
    columns: list[DataSampleColumnOut] = []
    rows: list[dict] = []
    truncated: bool = False
    target: DataSampleTargetOut | None = None


# UX ask — the dataset editor's "Valider la syntaxe" button: ad-hoc dbt SQL, checked without
# saving anything or touching a real dbt build (payload_structure.compile_adhoc_sql +
# explain_sql).
class SqlValidationRequest(BaseModel):
    sql: str


class SqlValidationOut(BaseModel):
    valid: bool
    message: str | None = None
    compiled_sql: str | None = None


class PublishRequest(BaseModel):
    superset_instance_id: int | None = None


class PublishResultOut(BaseModel):
    status: str  # ok | not_materialized | not_gold | unreachable | bad_credentials | superset_error
    message: str | None = None
    url: str | None = None
    superset_dataset_id: int | None = None
    columns_count: int | None = None


class PublicationStatusOut(BaseModel):
    published: bool
    url: str | None = None
    last_published_at: datetime | None = None
    published_by: str | None = None


class DatasetPublicationOut(BaseModel):
    dataset_id: int
    published: bool = True
    url: str | None = None


class ExportLogOut(BaseModel):
    """Module 11 extension — one line of the export journal, enriched for the recent-exports
    view (dataset + user resolved to names)."""
    id: int
    dataset_id: int | None = None
    dataset_name: str | None = None
    kind: str
    exported_at: datetime
    exported_by: str | None = None
    row_count: int | None = None
    client_ip: str | None = None


class SuggestedIndicatorOut(BaseModel):
    title: str
    viz_type: str
    metric_column: str
    aggregation: str
    dimension_columns: list[str] = []
    time_column: str | None = None
    slots: dict[str, dict] | None = None
    ranking: dict | None = None


class ProfiledColumnOut(BaseModel):
    name: str
    role: str  # measure | dimension | temporal


class SuggestIndicatorsOut(BaseModel):
    status: str  # ok | not_gold | not_materialized | unreachable
    message: str | None = None
    indicators: list[SuggestedIndicatorOut] = []
    source: str | None = None  # ai | heuristic — only set when status == ok
    columns: list[ProfiledColumnOut] = []  # so the frontend can populate "change column" menus
    last_published_at: datetime | None = None
    published_by: str | None = None
    ai_debug: list[dict] | None = None
    # Raffinage §4.3 — visible reasons for AI-proposed indicators the deterministic role/
    # precondition guard dropped (e.g. a temporal viz_type on a gold without a temporal
    # column). Mirrors PlanOut.gold_warnings.
    warnings: list[str] = []


class IndicatorIn(BaseModel):
    title: str
    viz_type: str
    metric_column: str
    aggregation: str
    dimension_columns: list[str] = []
    time_column: str | None = None
    slots: dict[str, dict] | None = None
    ranking: dict | None = None


class GenerateDashboardRequest(BaseModel):
    indicators: list[IndicatorIn]
    source: str  # ai | heuristic | manual


class GenerateDashboardOut(BaseModel):
    status: str  # ok | not_published | unreachable | bad_credentials | superset_error
    message: str | None = None
    dashboard_url: str | None = None
    charts_count: int | None = None


class DashboardStatusOut(BaseModel):
    generated: bool
    dashboard_url: str | None = None
    charts_count: int | None = None
    last_generated_at: datetime | None = None


class DashboardSummaryOut(BaseModel):
    dataset_id: int
    dashboard_url: str
    charts_count: int
    last_generated_at: datetime | None = None


class DeployStatusOut(BaseModel):
    known_to_airflow: bool
    # Module 3 correctif — None: not applicable (manual project, or DAG not known yet).
    # True/False: a scheduled project's DAG was just found paused and an unpause was
    # attempted, this being the outcome. Already-unpaused (idempotent re-check) also reports
    # True without a redundant API call.
    activated: bool | None = None


class BuildReport(BaseModel):
    dbt_files: list[str]
    connections_created: list[str]
    dag_deposited: bool
    # Module 3 correctif — None when schedule is null (manual project, nothing to activate);
    # True/False once a scheduled project's immediate activation attempt has run.
    activated: bool | None = None
    activation_error: str | None = None


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    version_number: int
    created_by_id: int | None = None
    created_by_name: str | None = None
    created_at: datetime
    dag_id: str | None = None
    dag_file_path: str | None = None
    is_restore_of: int | None = None
    is_restore_of_version_number: int | None = None


class VersionDetailOut(VersionOut):
    dbt_project_snapshot: dict[str, str]
    dag_snapshot: str
    datasets_snapshot: list[dict]


class DatasetSqlDiff(BaseModel):
    name: str
    before: str | None = None
    after: str | None = None


class DatasetTestsDiff(BaseModel):
    name: str
    before: list = []
    after: list = []


class VersionDiffOut(BaseModel):
    base_version_number: int
    target_version_number: int
    datasets_added: list[str]
    datasets_removed: list[str]
    sql_changed: list[DatasetSqlDiff]
    tests_changed: list[DatasetTestsDiff]


class RestoreRequest(BaseModel):
    confirm: bool = False


class RunTriggerRequest(BaseModel):
    backfill_from: date | None = None
    backfill_to: date | None = None
    # Module 21 étape 5 §8 — surcharges explicites au déclenchement (ex. RUN_DATE), fusionnées
    # par app.services.flow_params.resolve_project_params ; sans effet pour un projet legacy ou
    # sans aucun FlowParam déclaré (la très grande majorité aujourd'hui).
    params: dict[str, str] = Field(default_factory=dict)


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    binding_id: int | None = None
    dag_run_id: str | None = None
    state: RunState
    started_at: datetime | None = None
    finished_at: datetime | None = None
    layer_stats: dict
    tests_summary: dict
    logs_url: str | None = None
    created_at: datetime
    params_effective: dict | None = None


class RunNodeRequest(BaseModel):
    """Bouton RUN du canvas — `stage` cible une des deux étapes de structuration
    synthétiques (01_unpacked/02_typed), jamais une vraie MedallionDataset ; absent pour un
    clic sur n'importe quel autre nœud, où `did` est déjà le dataset réel à construire."""
    stage: Literal["unpacked", "typed"] | None = None
    params: dict[str, str] = Field(default_factory=dict)


class RunSelectionItem(BaseModel):
    dataset_id: int
    stage: Literal["unpacked", "typed"] | None = None


class RunSelectionRequest(BaseModel):
    """Sélection multiple sur le canvas ("Lancer la sélection") — une seule exécution bornée
    à l'union des chaînes amont de chaque pipeline choisie, même mécanisme que le bouton RUN
    par nœud (POST .../datasets/{did}/run), juste pour plusieurs cibles à la fois."""
    items: list[RunSelectionItem] = Field(min_length=1)
    params: dict[str, str] = Field(default_factory=dict)


class RunPreflightRequest(BaseModel):
    """Popup de pré-lancement — mêmes `items` que RunSelectionRequest, mais vide = tout le
    projet (run complet / schedule), pas une erreur de validation : seul le dernier mile
    (déclencher le run) a besoin d'au moins une cible explicite."""
    items: list[RunSelectionItem] = Field(default_factory=list)


class PreflightSourceOut(BaseModel):
    """Une étape de la popup de pré-lancement — une source bronze dont dépend le run, avec de
    quoi l'afficher ET, si c'est un import fichier, de quoi proposer un réimport inline avant
    de lancer."""
    dataset_id: int
    dataset_name: str
    origin_type: Literal["file_import", "db_table", "object_store"]
    # origin_type == "file_import"
    import_id: int | None = None
    import_name: str | None = None
    file_name: str | None = None
    source_location: dict | None = None
    write_mode: str | None = None
    # origin_type in {"db_table", "object_store"}
    source_name: str | None = None
    source_type: str | None = None
    source_object: str | None = None


class RunPreflightOut(BaseModel):
    sources: list[PreflightSourceOut]


class RunNodeStatusEntry(BaseModel):
    status: Literal["pending", "running", "success", "failed"]
    error: str | None = None
    # Module 21 — correctif pré-recette, point 5 : arbre et Gantt des runs jusqu'aux couches et
    # canvas (RunsTab.jsx) — None pour tout projet legacy (dag_render.flow_node_grouping_map
    # retourne alors `{}`) ou pour un nœud jamais vu dans les taskInstances Airflow du run.
    started_at: datetime | None = None
    finished_at: datetime | None = None
    layer_id: int | None = None
    layer_name: str | None = None
    canvas_id: int | None = None
    canvas_name: str | None = None


class RunNodeStatusOut(BaseModel):
    run_id: int
    run_state: RunState
    nodes: dict[str, RunNodeStatusEntry]


class RunNodeHistoryEntry(BaseModel):
    """Onglet "Historique" du détail d'un nœud — un run (RUN-button ciblé, "Exécuter
    maintenant" ou planifié) qui a touché ce nœud, le plus récent en premier."""
    run_id: int
    started_at: datetime | None = None
    finished_at: datetime | None = None
    status: Literal["pending", "running", "success", "failed"]
    error: str | None = None
    full_run: bool = False


class LineageNode(BaseModel):
    id: int
    name: str
    node_type: str = "dataset"  # "dataset" | "origin" — origin nodes are derived, never stored
    layer: MedallionLayer | None = None
    transform_type: TransformType | None = None
    ml_objective: MLObjective | None = None
    last_row_count: int | None = None
    last_loaded_at: datetime | None = None
    last_test_status: TestStatus | None = None
    # origin-only
    source_type: str | None = None
    provenance: dict | None = None
    # Module 6 extension (payload & structuration) — bronze dataset nodes only; drives the
    # canvas's synthetic "structuration" node between this bronze and any silver reading it.
    payload_backed: bool = False
    # Module 18 §7 UX — true once this bronze has an actually-saved contract (not merely
    # payload-backed): the canvas only shows the 01..05 chain / instant unpacked+typed preview
    # once this is true, never just because the bronze happens to be payload-backed.
    structured: bool = False
    # Module 19 §4.4 — drives the canvas node's "Modifié en code" badge.
    code_modified: bool = False


class LineageEdge(BaseModel):
    source: int
    target: int


class LineageGraph(BaseModel):
    nodes: list[LineageNode]
    edges: list[LineageEdge]


# ---------------- Module 19 étape 1 — workspace (read-only explorer) ----------------

class WorkspaceFileOut(BaseModel):
    path: str
    # "generated" (content == base, the normal case in étape 1) | "modified" (diverges from
    # base — only possible from étape 2 on) | "code" (no base at all, human-created file —
    # only possible from étape 2 on).
    status: str
    dataset_id: int | None
    version: int
    generator: str | None
    updated_at: datetime


class WorkspaceTreeOut(BaseModel):
    files: list[WorkspaceFileOut]


class WorkspaceFileContentOut(BaseModel):
    path: str
    content: str
    status: str
    dataset_id: int | None
    version: int
    generator: str | None
    updated_at: datetime


class WorkspaceFileDiffOut(BaseModel):
    path: str
    against: str
    diff: str


# ---------------- Module 19 étape 2 — édition & synchronisation code -> canvas ----------------

class WorkspaceFileWrite(BaseModel):
    path: str
    content: str
    if_version: int


class WorkspaceFileCreate(BaseModel):
    path: str
    content: str = ""


class WorkspaceFileMove(BaseModel):
    from_path: str
    to_path: str
    if_version: int


class WorkspaceFileDelete(BaseModel):
    path: str
    if_version: int
    confirm: bool = False


class SyncErrorOut(BaseModel):
    path: str | None = None
    line: int | None = None
    column: int | None = None
    message: str


class WorkspaceSyncOut(BaseModel):
    ok: bool
    errors: list[SyncErrorOut] = Field(default_factory=list)


class WorkspaceWriteOut(BaseModel):
    path: str
    content: str
    status: str
    dataset_id: int | None
    version: int
    generator: str | None
    updated_at: datetime
    sync: WorkspaceSyncOut


# ---------------- Module 19 étape 3 — fusion à trois voies ----------------

class ConflictOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    path: str
    base_content: str
    ours_content: str
    theirs_content: str
    merged_content: str
    status: str
    generator: str
    trigger: str
    created_at: datetime
    resolved_by: int | None = None
    resolved_at: datetime | None = None


class ConflictResolveRequest(BaseModel):
    content: str


class ConflictActionOut(BaseModel):
    conflict: ConflictOut
    file: WorkspaceFileContentOut
    sync: WorkspaceSyncOut


# ---------------- Module 19 étape 4 — compiler & exécuter en dev ----------------

class CompileRequest(BaseModel):
    select: str | None = None


class CompileOut(BaseModel):
    ok: bool
    compiled_sql: dict[str, str] = Field(default_factory=dict)
    errors: list[SyncErrorOut] = Field(default_factory=list)


class RunDevRequest(BaseModel):
    select: str


class RunDevNodeOut(BaseModel):
    unique_id: str
    name: str
    resource_type: str
    status: str
    execution_time: float | None = None


class RunDevOut(BaseModel):
    ok: bool
    nodes: list[RunDevNodeOut] = Field(default_factory=list)
    errors: list[SyncErrorOut] = Field(default_factory=list)


# ---------------- Module 19 étape 5 — analyse d'impact & publication ----------------

class BuildRequest(BaseModel):
    # §7.3 — "Revue des changements de code" : true once the caller has seen the impact
    # preview (GET .../workspace/impact) and explicitly wants to proceed anyway.
    confirm_impact: bool = False


class ImpactItemOut(BaseModel):
    severity: str
    message: str


class ModelImpactOut(BaseModel):
    dataset_id: int
    dataset_name: str
    path: str
    columns_removed: list[str] = Field(default_factory=list)
    columns_added: list[str] = Field(default_factory=list)
    items: list[ImpactItemOut] = Field(default_factory=list)


class ImpactOut(BaseModel):
    models: list[ModelImpactOut] = Field(default_factory=list)
    has_impact: bool = False


class FileAuditEntryOut(BaseModel):
    id: int
    action: str
    actor_name: str | None = None
    generator: str | None = None
    content_hash_before: str | None = None
    content_hash_after: str | None = None
    created_at: datetime
