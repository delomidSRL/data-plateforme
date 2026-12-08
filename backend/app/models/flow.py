"""Module 21 — flux modulaires, canvas imbriqués et orchestration inter-projets.

Un seul moteur de graphe, quatre portées (§1 point 1) : `Flow.scope` ∈ {domain, project_master,
layer_master, child}. Un « Master Flow » est un flux ordinaire dont les nœuds sont eux-mêmes des
références de flux (kind=FLOW) — pas de moteur dédié. Étape 1 : uniquement le modèle de données
et la migration rétrocompatible ; aucune route, aucun changement de comportement pour les
projets en `orchestration_mode='legacy'` (voir medallion.py).
"""
import enum
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base
from app.models.medallion import MedallionLayer
from app.models.server import Environment


class ProjectConnectionKind(str, enum.Enum):
    oracle = "oracle"
    object_store = "object_store"
    warehouse = "warehouse"
    mysql = "mysql"


class FlowScope(str, enum.Enum):
    domain = "domain"
    project_master = "project_master"
    layer_master = "layer_master"
    child = "child"


class FlowNodeKind(str, enum.Enum):
    """Casse en majuscules — reprend la notation littérale de la spec (§3), qui distingue
    volontairement ce discriminant structurel des enums rôle/état (toujours en minuscules)."""
    DATASET = "DATASET"
    FLOW = "FLOW"
    PROJECT = "PROJECT"


class FlowEdgeCondition(str, enum.Enum):
    """on_failure/always : hors v1 (§3) — un seul membre aujourd'hui, étendu plus tard par une
    simple migration ALTER TYPE ... ADD VALUE."""
    on_success = "on_success"


class FlowParamType(str, enum.Enum):
    string = "string"
    date = "date"
    int = "int"
    bool = "bool"
    enum = "enum"


class FlowRunTrigger(str, enum.Enum):
    manual = "manual"
    schedule = "schedule"
    watch = "watch"
    parent = "parent"


class FlowRunState(str, enum.Enum):
    """Distinct de medallion.RunState (pas de 'cancelled' là-bas) — un flow_run a un cycle de
    vie plus riche (orchestrateur inter-projets, étape 6) que le RunState projet existant."""
    queued = "queued"
    running = "running"
    success = "success"
    failed = "failed"
    cancelled = "cancelled"


class FlowNodeRunState(str, enum.Enum):
    pending = "pending"
    running = "running"
    success = "success"
    failed = "failed"
    skipped = "skipped"
    upstream_failed = "upstream_failed"


class MedallionDomain(Base):
    """Nouvel objet exécutable (§1 point 2) distinct des dossiers M15 (purement visuels) —
    porte l'orchestration inter-projets (son propre Flow, scope=domain). Un projet sans
    domain_id (le cas de tous les projets existants après migration) se comporte exactement
    comme avant."""
    __tablename__ = "medallion_domains"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    # Réutilise le type Postgres existant binding_environment (ProjectEnvironmentBinding) —
    # même vocabulaire fermé dev/prod, pas de raison d'en créer un second (§0 réutilise
    # l'existant, même esprit que ProjectEnvironmentBinding.target/.status).
    default_environment: Mapped[Environment] = mapped_column(Enum(Environment, name="binding_environment", create_type=False), default=Environment.dev, nullable=False)
    schedule: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Module 21 étape 7 — dernier créneau cron pour lequel un run a déjà été déclenché (évalué
    # par domain_orchestrator.tick -> services/scheduler.tick_domains) ; None tant que `schedule`
    # est vide ou n'a jamais encore été dû. Un redémarrage prolongé ne rattrape jamais les
    # créneaux manqués — seul le dernier compte, même sémantique que file_watch.check_sla.
    last_scheduled_slot_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    max_concurrent_runs: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ProjectConnection(Base):
    """Catalogue d'alias déclarés par projet au-dessus de `data_sources` (§2 : jusqu'ici
    aucun catalogue de ce type n'existait). La valeur stockée ici est celle du binding home/dev ;
    la résolution prod passe par `binding_source_mapping` (M17), avec cet alias comme clé —
    jamais modélisée ici."""
    __tablename__ = "project_connections"
    __table_args__ = (UniqueConstraint("project_id", "alias", name="uq_project_connections_project_alias"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("medallion_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    alias: Mapped[str] = mapped_column(String(60), nullable=False)
    kind: Mapped[ProjectConnectionKind] = mapped_column(Enum(ProjectConnectionKind, name="project_connection_kind"), nullable=False)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id"), nullable=False)


class ProjectLayer(Base):
    """Libellé libre + rôle technique imposé (§1 point 3) : « ORS Raw », « ORS Bronze » peuvent
    toutes deux porter role=bronze. `MedallionLayer` (medallion.py) reste la seule chose que
    lisent les compilateurs existants (gold_builder, payload_structure, M16, M17,
    sql_validator...) — cette table ne le remplace jamais, elle ajoute juste un habillage."""
    __tablename__ = "project_layers"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_project_layers_project_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("medallion_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Réutilise le type Postgres existant medallion_layer — l'enum MedallionLayer n'est pas
    # touché (§1 point 3), d'où zéro régression sur les 19 modules qui le lisent déjà.
    role: Mapped[MedallionLayer] = mapped_column(Enum(MedallionLayer, name="medallion_layer", create_type=False), nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    target_connection_id: Mapped[int] = mapped_column(ForeignKey("project_connections.id"), nullable=False)
    target_schema: Mapped[str | None] = mapped_column(String(120), nullable=True)
    target_prefix: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Extension M21 — regroupement purement visuel (LayerGroup ci-dessous), jamais lu par
    # dag_render/dbt_project/flow_bootstrap : `position` ci-dessus reste la seule chose que ces
    # compilateurs consultent pour l'ordre des couches.
    group_id: Mapped[int | None] = mapped_column(ForeignKey("layer_groups.id", ondelete="SET NULL"), nullable=True, index=True)


class LayerGroup(Base):
    """Extension M21 — regroupe plusieurs ProjectLayer entières d'un même projet sous un même
    libellé (ex. BM_bronze/BM_silver/BM_gold sous « BM »), transverse aux rôles bronze/silver/
    gold. Pas de nesting (besoin exprimé : un seul niveau). `position` n'ordonne que les EN-TÊTES
    de groupe entre eux — jamais comparé à ProjectLayer.position (l'ordre de secours réellement
    lu par dag_render), donc aucune lecture de cette table par dag_render/run_scope/task_ids/M17/
    les versions au-delà de l'explorateur, Connexions & Couches, et les deux mécanismes de
    sauvegarde (version_snapshot.py/version_restore.py, project_portability.py) — même garantie
    que FlowFolder."""
    __tablename__ = "layer_groups"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_layer_groups_project_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("medallion_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FlowFolder(Base):
    """Extension M21 — dossier purement visuel (même principe que MedallionFolder, M15) dans
    l'explorateur de flux, imbricable, toujours rattaché à UNE couche (un dossier et son
    contenu restent dans la même couche). `parent_id` n'a pas de ondelete=CASCADE : supprimer un
    dossier remonte explicitement son contenu au parent (services/flow_folders.py) — un cascade
    silencieux supprimerait tout le sous-arbre, contraire à cette règle."""
    __tablename__ = "flow_folders"
    __table_args__ = (
        UniqueConstraint("layer_id", "parent_id", "name", name="uq_flow_folders_layer_parent_name"),
        # Index partiel : Postgres ne traite jamais deux NULL comme égaux dans une UNIQUE
        # constraint classique, donc la ligne ci-dessus seule ne bloque pas deux dossiers
        # racine homonymes (parent_id IS NULL) dans la même couche — c'est le rôle de cet index.
        Index("uq_flow_folders_layer_name_root", "layer_id", "name", unique=True, postgresql_where=text("parent_id IS NULL")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("medallion_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    layer_id: Mapped[int] = mapped_column(ForeignKey("project_layers.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("flow_folders.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Flow(Base):
    """project_id est null uniquement pour scope=domain ; domain_id est null pour toute autre
    portée ; layer_id n'est renseigné que pour scope ∈ {layer_master, child}. Un seul
    project_master par projet et un seul layer_master par couche — appliqué par deux index
    uniques partiels (migration), pas ici."""
    __tablename__ = "flows"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("medallion_projects.id", ondelete="CASCADE"), nullable=True, index=True)
    domain_id: Mapped[int | None] = mapped_column(ForeignKey("medallion_domains.id", ondelete="CASCADE"), nullable=True, index=True)
    layer_id: Mapped[int | None] = mapped_column(ForeignKey("project_layers.id", ondelete="CASCADE"), nullable=True, index=True)
    # Extension M21 — dossier d'explorateur (purement visuel). Non nul seulement pour
    # scope=child (un Master Flow reste toujours à la racine) — imposé en validation de route,
    # pas ici. ondelete=SET NULL : filet de sécurité seulement, le service re-attache toujours
    # explicitement avant de supprimer un dossier (voir FlowFolder ci-dessus).
    folder_id: Mapped[int | None] = mapped_column(ForeignKey("flow_folders.id", ondelete="SET NULL"), nullable=True, index=True)
    scope: Mapped[FlowScope] = mapped_column(Enum(FlowScope, name="flow_scope"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    position_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Module 21 étape 7 — cron sur un Master Flow projet HORS domaine (§5 étape 7) ; n'a de sens
    # que pour scope=project_master, imposé en validation de route (medallion.py), pas ici (même
    # esprit que les autres règles de portée de ce module). Un projet en domaine se pilote par
    # le cron du domaine (MedallionDomain.schedule), jamais par le sien — services/scheduler.py
    # ignore delibérément tout Flow dont project.domain_id n'est pas None.
    schedule: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_scheduled_slot_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FlowNode(Base):
    """kind=DATASET porte dataset_id (nœud propriétaire si is_ghost=False, fantôme sinon) ;
    kind=FLOW porte ref_flow_id ; kind=PROJECT (scope domain uniquement) porte ref_project_id."""
    __tablename__ = "flow_nodes"

    id: Mapped[int] = mapped_column(primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[FlowNodeKind] = mapped_column(Enum(FlowNodeKind, name="flow_node_kind"), nullable=False)
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("medallion_datasets.id", ondelete="CASCADE"), nullable=True, index=True)
    is_ghost: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ref_flow_id: Mapped[int | None] = mapped_column(ForeignKey("flows.id"), nullable=True, index=True)
    ref_project_id: Mapped[int | None] = mapped_column(ForeignKey("medallion_projects.id"), nullable=True)
    param_bindings: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    x: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    y: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)


class FlowEdge(Base):
    __tablename__ = "flow_edges"
    __table_args__ = (UniqueConstraint("flow_id", "from_node_id", "to_node_id", name="uq_flow_edges_flow_from_to"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id", ondelete="CASCADE"), nullable=False, index=True)
    from_node_id: Mapped[int] = mapped_column(ForeignKey("flow_nodes.id", ondelete="CASCADE"), nullable=False)
    to_node_id: Mapped[int] = mapped_column(ForeignKey("flow_nodes.id", ondelete="CASCADE"), nullable=False)
    condition: Mapped[FlowEdgeCondition] = mapped_column(Enum(FlowEdgeCondition, name="flow_edge_condition"), default=FlowEdgeCondition.on_success, nullable=False)


class FlowParam(Base):
    """Contrat de paramètres d'un flux (§3). `default` reste une chaîne littérale quel que
    soit `type` (comme un argument CLI ou une variable d'environnement) — interprétée selon
    `type` au moment de l'usage (étape 5), jamais ici."""
    __tablename__ = "flow_params"
    __table_args__ = (UniqueConstraint("flow_id", "name", name="uq_flow_params_flow_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[FlowParamType] = mapped_column(Enum(FlowParamType, name="flow_param_type"), nullable=False)
    default: Mapped[str | None] = mapped_column(String(255), nullable=True)
    required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    enum_values: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    is_secret_ref: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class FlowRun(Base):
    __tablename__ = "flow_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id", ondelete="CASCADE"), nullable=False, index=True)
    root_run_id: Mapped[int | None] = mapped_column(ForeignKey("flow_runs.id"), nullable=True)
    parent_run_id: Mapped[int | None] = mapped_column(ForeignKey("flow_runs.id"), nullable=True)
    environment: Mapped[Environment] = mapped_column(Enum(Environment, name="binding_environment", create_type=False), nullable=False)
    trigger: Mapped[FlowRunTrigger] = mapped_column(Enum(FlowRunTrigger, name="flow_run_trigger"), nullable=False)
    triggered_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # Module 21 étape 7 — posé uniquement quand trigger=watch, lu par domain_orchestrator._advance_run
    # à la transition terminale pour envoyer la notification de fin (watch_notify.notify_watch_run_finished).
    triggered_by_watch_id: Mapped[int | None] = mapped_column(ForeignKey("file_watches.id", ondelete="SET NULL"), nullable=True)
    params_effective: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    state: Mapped[FlowRunState] = mapped_column(Enum(FlowRunState, name="flow_run_state"), default=FlowRunState.queued, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FlowNodeRun(Base):
    __tablename__ = "flow_node_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    flow_run_id: Mapped[int] = mapped_column(ForeignKey("flow_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("flow_nodes.id", ondelete="CASCADE"), nullable=False)
    state: Mapped[FlowNodeRunState] = mapped_column(Enum(FlowNodeRunState, name="flow_node_run_state"), default=FlowNodeRunState.pending, nullable=False)
    medallion_run_id: Mapped[int | None] = mapped_column(ForeignKey("medallion_runs.id", ondelete="SET NULL"), nullable=True)
    resolved_version_id: Mapped[int | None] = mapped_column(ForeignKey("medallion_versions.id", ondelete="SET NULL"), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
