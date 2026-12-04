"""Module 21 étape 5 — résolution des paramètres de flux (`flow_params`, §3) et des liaisons
parent -> enfant (`FlowNode.param_bindings`, `${parent.X}` ou littéral). Le modèle de données et
le CRUD (`medallion_flows.py`) existent depuis les étapes 1/2 ; ce module ajoute la seule pièce
manquante : résoudre un dict à plat, projet entier, réutilisable tel quel comme `dag_run.conf
["params"]` — un `conf` est un blob JSON unique partagé par TOUTES les tâches Airflow d'un même
run, donc un flux à plat correspond exactement à cette réalité d'exécution (pas de résolution
par canvas)."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models.flow import Flow, FlowNode, FlowNodeKind, FlowParam, FlowParamType, FlowScope

SYSTEM_PARAM_NAMES = ("RUN_DATE", "ENVIRONMENT", "TRIGGER", "ROOT_RUN_ID")


class FlowParamError(Exception):
    def __init__(self, code: str, message: str, flow_id: int | None = None, param_name: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.flow_id = flow_id
        self.param_name = param_name


class FlowParamValidationFailed(Exception):
    """Levée par `validate_param_bindings` au déploiement (§6) — même patron que
    `workspace_merge.WorkspaceConflictsPending`/`workspace_sync.WorkspaceParseFailed` (une
    exception à l'appelant de convertir en 422, pas un code de retour)."""
    def __init__(self, errors: list[FlowParamError]):
        super().__init__(f"{len(errors)} erreur(s) de paramètres de flux.")
        self.errors = errors


def _check_type(param: FlowParam, value: str, flow_id: int) -> None:
    if param.type == FlowParamType.int:
        try:
            int(value)
        except ValueError:
            raise FlowParamError("invalid_type", f"Le paramètre « {param.name} » attend un entier, valeur reçue : {value!r}.", flow_id, param.name)
    elif param.type == FlowParamType.bool:
        if value.lower() not in ("1", "0", "true", "false", "yes", "no", "on", "off"):
            raise FlowParamError("invalid_type", f"Le paramètre « {param.name} » attend un booléen, valeur reçue : {value!r}.", flow_id, param.name)
    elif param.type == FlowParamType.date:
        try:
            dt.date.fromisoformat(value)
        except ValueError:
            raise FlowParamError("invalid_type", f"Le paramètre « {param.name} » attend une date ISO (AAAA-MM-JJ), valeur reçue : {value!r}.", flow_id, param.name)
    elif param.type == FlowParamType.enum:
        if param.enum_values and value not in param.enum_values:
            raise FlowParamError("invalid_type", f"Le paramètre « {param.name} » attend une valeur parmi {param.enum_values}, valeur reçue : {value!r}.", flow_id, param.name)


def _resolve_binding(expr: str, accumulator: dict[str, str], flow_id: int, param_name: str) -> str:
    if expr.startswith("${parent.") and expr.endswith("}"):
        parent_key = expr[len("${parent.") : -1]
        if parent_key not in accumulator:
            raise FlowParamError("unknown_parent_param", f"Liaison invalide pour « {param_name} » : aucun paramètre ancêtre résolu nommé « {parent_key} ».", flow_id, param_name)
        return accumulator[parent_key]
    return expr


def _walk(db: Session, flow: Flow, accumulator: dict[str, str], overrides: dict[str, str], visited: set[int], is_root: bool) -> None:
    if flow.id in visited:
        return  # défensif — flow_graph.py empêche déjà tout cycle FLOW -> FLOW à l'écriture
    visited.add(flow.id)

    own_params = db.query(FlowParam).filter(FlowParam.flow_id == flow.id).all()
    for p in own_params:
        if is_root and p.name in overrides:
            accumulator[p.name] = overrides[p.name]
        elif p.name not in accumulator:
            if p.default is not None:
                accumulator[p.name] = p.default
            elif p.required:
                raise FlowParamError("required_missing", f"Le paramètre requis « {p.name} » n'a ni valeur, ni défaut.", flow.id, p.name)
        if p.name in accumulator:
            _check_type(p, accumulator[p.name], flow.id)

    child_nodes = db.query(FlowNode).filter(FlowNode.flow_id == flow.id, FlowNode.kind == FlowNodeKind.FLOW).all()
    for node in child_nodes:
        if node.ref_flow_id is None:
            continue
        ref_flow = db.get(Flow, node.ref_flow_id)
        if ref_flow is None:
            continue
        bindings = node.param_bindings or {}
        for key, expr in bindings.items():
            accumulator[key] = _resolve_binding(expr, accumulator, flow.id, key)
        _walk(db, ref_flow, accumulator, overrides, visited, is_root=False)


def resolve_project_params(db: Session, project_id: int, overrides: dict[str, str] | None = None) -> dict[str, str]:
    """Point d'entrée unique — part du Master Flow projet (racine absolue), descend tous les
    Master Flows de couche puis tous les canvas, fusionne tout dans UN SEUL dict à plat. Lève
    `FlowParamError` (requis manquant, type incompatible, liaison vers un parent inconnu) — à
    l'appelant de convertir en 422. Un projet sans aucun `FlowParam` déclaré (100% des projets
    actuels) renvoie simplement `dict(overrides or {})`, sans jamais lever."""
    project_master = db.query(Flow).filter(Flow.project_id == project_id, Flow.scope == FlowScope.project_master).first()
    accumulator: dict[str, str] = {}
    if project_master is None:
        return dict(overrides or {})
    _walk(db, project_master, accumulator, overrides or {}, set(), is_root=True)
    return accumulator


def with_system_params(resolved: dict[str, str], *, environment: str, trigger: str) -> dict[str, str]:
    """Paramètres système fournis d'office (§5) — RUN_DATE ne force que s'il est absent (un
    RUN_DATE déclaré par le projet gagne) ; ENVIRONMENT/TRIGGER sont toujours imposés par
    l'appelant, jamais substituables par un `FlowParam` du même nom. ROOT_RUN_ID n'est PAS posé
    ici : connu seulement après le `trigger_dag_run` (ajouté par l'appelant), et de toute façon
    relu depuis `dag_run.run_id` à l'exécution (pas de dépendance circulaire)."""
    out = dict(resolved)
    out.setdefault("RUN_DATE", dt.date.today().isoformat())
    out["ENVIRONMENT"] = environment
    out["TRIGGER"] = trigger
    return out


@dataclass
class _ValidationWalkState:
    errors: list[FlowParamError]
    visited: set[int]


def _validate_walk(db: Session, flow: Flow, declared: set[str], state: _ValidationWalkState) -> None:
    if flow.id in state.visited:
        return
    state.visited.add(flow.id)

    own_params = db.query(FlowParam).filter(FlowParam.flow_id == flow.id).all()
    own_names = {p.name for p in own_params}

    child_nodes = db.query(FlowNode).filter(FlowNode.flow_id == flow.id, FlowNode.kind == FlowNodeKind.FLOW).all()
    for node in child_nodes:
        if node.ref_flow_id is None:
            continue
        ref_flow = db.get(Flow, node.ref_flow_id)
        if ref_flow is None:
            continue
        bindings = node.param_bindings or {}
        ref_params = db.query(FlowParam).filter(FlowParam.flow_id == ref_flow.id).all()
        bound_names = set(bindings.keys())
        for key, expr in bindings.items():
            if expr.startswith("${parent.") and expr.endswith("}"):
                parent_key = expr[len("${parent.") : -1]
                if parent_key not in own_names and parent_key not in declared:
                    state.errors.append(FlowParamError("unknown_parent_param", f"Liaison invalide pour « {key} » (flux « {ref_flow.name} ») : aucun paramètre ancêtre déclaré nommé « {parent_key} ».", ref_flow.id, key))
        for p in ref_params:
            if p.required and p.default is None and p.name not in bound_names:
                state.errors.append(FlowParamError("required_missing", f"Le paramètre requis « {p.name} » (flux « {ref_flow.name} ») n'a ni défaut, ni liaison depuis son parent.", ref_flow.id, p.name))
        _validate_walk(db, ref_flow, own_names | declared, state)


def validate_param_bindings(db: Session, project_id: int) -> list[FlowParamError]:
    """Validation statique au déploiement (§6) — indépendante de toute valeur de run réelle :
    une liaison `${parent.X}` doit référencer un `FlowParam` réellement déclaré sur le flux
    propriétaire du nœud FLOW référent, et un paramètre requis sans défaut doit être lié. Ne lève
    jamais — retourne la liste des erreurs (vide = valide), à l'appelant de décider du code HTTP.
    Zéro erreur possible pour un projet sans aucun `FlowParam` (100% des projets actuels)."""
    project_master = db.query(Flow).filter(Flow.project_id == project_id, Flow.scope == FlowScope.project_master).first()
    if project_master is None:
        return []
    state = _ValidationWalkState(errors=[], visited=set())
    _validate_walk(db, project_master, set(), state)
    return state.errors
