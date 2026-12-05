"""Module 21 étape 6 — schémas domaine (CRUD, rattachement, runs). Le flux du domaine
(scope=domain) et son graphe (nœuds/arêtes) réutilisent les schémas génériques existants de
app.schemas.flow (FlowOut/FlowGraphOut/FlowNodeOut/FlowNodeCreate/FlowEdgeCreate/FlowEdgeOut) et
app.schemas.medallion.ProjectOut pour les projets rattachés — un domaine n'a pas de forme
différente de celle d'un projet pour ces objets, seuls les kinds de nœud autorisés changent
(flow_graph.ALLOWED_NODE_KINDS, pas un schéma dédié)."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.flow import FlowNodeRunState, FlowRunState, FlowRunTrigger
from app.models.server import Environment


class DomainCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = None
    default_environment: Environment = Environment.dev
    max_concurrent_runs: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def _trim(self):
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Le nom du domaine ne peut pas être vide.")
        return self


class DomainUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    default_environment: Environment | None = None
    schedule: str | None = None
    max_concurrent_runs: int | None = Field(default=None, ge=1)


class DomainOut(BaseModel):
    id: int
    name: str
    description: str | None = None
    owner_id: int
    default_environment: Environment
    schedule: str | None = None
    max_concurrent_runs: int
    created_at: datetime
    flow_id: int


class DomainAttachRequest(BaseModel):
    project_id: int


class DomainRunRequest(BaseModel):
    environment: Environment | None = None


class FlowNodeRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    flow_run_id: int
    node_id: int
    state: FlowNodeRunState
    medallion_run_id: int | None = None
    resolved_version_id: int | None = None
    attempt: int
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    # Module 21 étape 8 — relu depuis le MedallionRun associé (medallion_run_id) par la route,
    # jamais stocké ici : lien "Voir dans Airflow" par nœud dans l'arbre d'un run de domaine.
    logs_url: str | None = None


class FlowRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    flow_id: int
    environment: Environment
    trigger: FlowRunTrigger
    triggered_by: int | None = None
    state: FlowRunState
    started_at: datetime | None = None
    finished_at: datetime | None = None
    # Module 21 étape 8 — chaîne des tentatives (reprise) ; None pour tout run qui n'est pas lui
    # -même une reprise (100% des runs avant cette étape).
    root_run_id: int | None = None
    parent_run_id: int | None = None


class FlowRunDetailOut(FlowRunOut):
    node_runs: list[FlowNodeRunOut]
    # Module 21 étape 8 — posés par la route via domain_orchestrator.resume_eligibility, jamais
    # stockés : évite au frontend de redupliquer la règle d'éligibilité à la reprise.
    can_resume: bool = False
    resume_blocked_reason: str | None = None
