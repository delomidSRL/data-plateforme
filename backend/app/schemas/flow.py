"""Module 21 étape 2 — schémas des routes flux/couches/connexions."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.flow import FlowEdgeCondition, FlowNodeKind, FlowParamType, FlowScope, ProjectConnectionKind
from app.models.medallion import MedallionLayer


# --- Connexions projet ---

class ProjectConnectionCreate(BaseModel):
    alias: str = Field(min_length=1, max_length=60)
    kind: ProjectConnectionKind
    data_source_id: int

    @model_validator(mode="after")
    def _normalize_alias(self):
        self.alias = self.alias.strip().upper()
        if not self.alias:
            raise ValueError("L'alias ne peut pas être vide.")
        return self


class ProjectConnectionUpdate(BaseModel):
    alias: str | None = Field(default=None, min_length=1, max_length=60)
    data_source_id: int | None = None

    @model_validator(mode="after")
    def _normalize_alias(self):
        if self.alias is not None:
            self.alias = self.alias.strip().upper()
            if not self.alias:
                raise ValueError("L'alias ne peut pas être vide.")
        return self


class ProjectConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    alias: str
    kind: ProjectConnectionKind
    data_source_id: int


class ConnectionTestOut(BaseModel):
    ok: bool
    message: str


class ConnectionProdMappingOut(BaseModel):
    """Résolution en lecture du mapping prod existant (M17 `binding_source_mapping`), par
    `data_source_id` home/dev de la connexion — pas une nouvelle table de mapping par alias
    (§3 : « clé = alias » désigne l'usage côté utilisateur, pas une seconde clé en base)."""

    has_prod_binding: bool
    origin_source_id: int
    target_source_id: int | None = None
    confirmed: bool = False


# --- Couches projet ---

class ProjectLayerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: MedallionLayer
    target_connection_id: int
    target_schema: str | None = Field(default=None, max_length=120)
    target_prefix: str | None = Field(default=None, max_length=255)
    position: int | None = None

    @model_validator(mode="after")
    def _validate_target(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Le nom de la couche ne peut pas être vide.")
        if bool(self.target_schema) == bool(self.target_prefix):
            raise ValueError("Une couche doit avoir exactement une cible : target_schema (Postgres) OU target_prefix (S3), jamais les deux ni aucune.")
        if self.target_prefix and self.role != MedallionLayer.bronze:
            raise ValueError("Une cible S3 (target_prefix) n'est autorisée que pour une couche de rôle bronze.")
        return self


class ProjectLayerUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def _trim(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Le nom de la couche ne peut pas être vide.")
        return self


class ProjectLayerRetarget(BaseModel):
    target_connection_id: int
    target_schema: str | None = Field(default=None, max_length=120)
    target_prefix: str | None = Field(default=None, max_length=255)
    confirm: bool = False

    @model_validator(mode="after")
    def _validate_target(self):
        if bool(self.target_schema) == bool(self.target_prefix):
            raise ValueError("Une couche doit avoir exactement une cible : target_schema (Postgres) OU target_prefix (S3), jamais les deux ni aucune.")
        return self


class LayerReorderEntry(BaseModel):
    id: int
    position: int


class LayerReorderRequest(BaseModel):
    layers: list[LayerReorderEntry] = Field(min_length=1)


class ProjectLayerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    name: str
    role: MedallionLayer
    position: int
    target_connection_id: int
    target_schema: str | None = None
    target_prefix: str | None = None
    group_id: int | None = None


# --- Groupes de couches (extension M21 — regroupement visuel de project_layers) ---

class LayerGroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    position: int | None = None

    @model_validator(mode="after")
    def _trim(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Le nom du groupe ne peut pas être vide.")
        return self


class LayerGroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    position: int | None = None

    @model_validator(mode="after")
    def _trim(self):
        if self.name is not None:
            self.name = self.name.strip()
            if not self.name:
                raise ValueError("Le nom du groupe ne peut pas être vide.")
        return self


class LayerGroupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    name: str
    position: int
    created_at: datetime


class ProjectLayerGroupAssign(BaseModel):
    group_id: int | None = None


# --- Dossiers (extension M21 — sous-dossiers dans l'explorateur de flux) ---

class FolderCreate(BaseModel):
    layer_id: int
    parent_id: int | None = None
    name: str = Field(min_length=1, max_length=120)
    position: int = 0

    @model_validator(mode="after")
    def _trim(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Le nom du dossier ne peut pas être vide.")
        return self


class FolderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    position: int | None = None


class FolderMove(BaseModel):
    parent_id: int | None = None
    position: int = 0


class FolderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    layer_id: int
    parent_id: int | None = None
    name: str
    position: int
    created_at: datetime


# --- Flux ---

class FlowCreate(BaseModel):
    scope: FlowScope
    layer_id: int | None = None
    name: str = Field(min_length=1, max_length=120)
    description: str | None = None

    @model_validator(mode="after")
    def _trim(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Le nom du flux ne peut pas être vide.")
        return self


class FlowUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    position_json: dict | None = None
    # Module 21 étape 7 §a — cron sur un Master Flow projet HORS domaine ; n'a de sens que pour
    # scope=project_master, rejeté par la route sinon (voir medallion_flows.py::update_flow).
    schedule: str | None = None
    # Extension M21 (sous-dossiers) — contrairement aux champs ci-dessus, `None` est une valeur
    # valide à appliquer (déplacer un canvas vers la racine de sa couche) : la route distingue
    # "absent du corps" de "envoyé à null" via `"folder_id" in payload.model_fields_set`, pas
    # juste `is not None`. Résolu/validé par flow_folders.move_flow_to_folder (couche + scope).
    folder_id: int | None = None


class FlowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None
    domain_id: int | None
    layer_id: int | None
    folder_id: int | None = None
    scope: FlowScope
    name: str
    description: str | None = None
    position_json: dict | None = None
    schedule: str | None = None
    created_at: datetime
    updated_at: datetime


class FlowNodeCreate(BaseModel):
    kind: FlowNodeKind
    dataset_id: int | None = None
    is_ghost: bool = False
    ref_flow_id: int | None = None
    ref_project_id: int | None = None
    x: float = 0.0
    y: float = 0.0

    @model_validator(mode="after")
    def _require_matching_ref(self):
        if self.kind == FlowNodeKind.DATASET and self.dataset_id is None:
            raise ValueError("Un nœud DATASET nécessite dataset_id.")
        if self.kind == FlowNodeKind.FLOW and self.ref_flow_id is None:
            raise ValueError("Un nœud FLOW nécessite ref_flow_id.")
        if self.kind == FlowNodeKind.PROJECT and self.ref_project_id is None:
            raise ValueError("Un nœud PROJECT nécessite ref_project_id.")
        return self


class FlowNodeUpdate(BaseModel):
    x: float | None = None
    y: float | None = None
    param_bindings: dict | None = None


class FlowNodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    flow_id: int
    kind: FlowNodeKind
    dataset_id: int | None = None
    is_ghost: bool
    ref_flow_id: int | None = None
    ref_project_id: int | None = None
    param_bindings: dict
    x: float
    y: float


class FlowEdgeCreate(BaseModel):
    from_node_id: int
    to_node_id: int

    @model_validator(mode="after")
    def _no_self_loop(self):
        if self.from_node_id == self.to_node_id:
            raise ValueError("Une arête ne peut pas relier un nœud à lui-même.")
        return self


class FlowEdgeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    flow_id: int
    from_node_id: int
    to_node_id: int
    condition: FlowEdgeCondition


class SyncLineageEdgesResult(BaseModel):
    """Extension M21 — réponse de POST /{pid}/sync-lineage-edges (voir
    flow_crud.sync_lineage_edges_for_flow)."""
    edges_created: int
    canvases_synced: int


class FlowParamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: FlowParamType
    default: str | None = Field(default=None, max_length=255)
    required: bool = False
    enum_values: list[str] | None = None
    is_secret_ref: bool = False

    @model_validator(mode="after")
    def _validate(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Le nom du paramètre ne peut pas être vide.")
        if self.type == FlowParamType.enum and not self.enum_values:
            raise ValueError("Un paramètre de type enum nécessite enum_values (liste non vide).")
        return self


class FlowParamUpdate(BaseModel):
    default: str | None = Field(default=None, max_length=255)
    required: bool | None = None
    enum_values: list[str] | None = None
    is_secret_ref: bool | None = None


class FlowParamOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    flow_id: int
    name: str
    type: FlowParamType
    default: str | None = None
    required: bool
    enum_values: list[str] | None = None
    is_secret_ref: bool


class FlowGraphOut(BaseModel):
    """Forme utilisée par l'étape 3 pour `GET /flows/{id}/graph` (chargement paresseux par
    onglet) — exposée dès l'étape 2 comme la forme de lecture naturelle d'un flux, pas une
    route distincte en plus de `GET /{pid}/flows/{flow_id}`."""

    flow: FlowOut
    nodes: list[FlowNodeOut]
    edges: list[FlowEdgeOut]
    params: list[FlowParamOut]


class ValidationErrorOut(BaseModel):
    code: str
    message: str
    node_id: int | None = None


class FlowValidateOut(BaseModel):
    ok: bool
    errors: list[ValidationErrorOut] = Field(default_factory=list)


class FlowRunRequest(BaseModel):
    """« Exécuter ce flux » (étape 4) — surcharges explicites de paramètres de flux (étape 5,
    §8) au déclenchement, ex. RUN_DATE. Toutes les requêtes historiques sans corps (`runFlow`
    côté frontend n'en envoyait aucun) restent valides : la route garde `FlowRunRequest()` comme
    défaut."""
    params: dict[str, str] = Field(default_factory=dict)
