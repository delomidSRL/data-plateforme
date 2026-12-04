"""Module 21 étape 5 — vérifications ciblées de la résolution des paramètres de flux
(`app.services.flow_params`) : chaîne project_master -> layer_master -> canvas via
`${parent.X}`/littéral/défaut, validation requis/type, validation statique au déploiement, et
`params_effective` posé par un déclenchement réel (`_trigger_scoped_run`).

Utilise un projet déjà existant dans la base de dev locale (rollback systématique, jamais de
commit), même patron que `test_flows_compilation.py`.

Usage : .venv/Scripts/python.exe tests/test_flow_params.py   (depuis backend/)
"""
import sys
from datetime import datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.db.session import SessionLocal  # noqa: E402
from app.models.flow import Flow, FlowNode, FlowNodeKind, FlowParam, FlowParamType, FlowScope  # noqa: E402
from app.models.medallion import MedallionProject, MedallionRun, OrchestrationMode, RunState  # noqa: E402
from app.schemas.medallion import RunOut  # noqa: E402
from app.services import flow_params  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool) -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}")


def main() -> int:
    db = SessionLocal()
    try:
        project = db.query(MedallionProject).first()
        check("au moins un projet disponible pour le test", project is not None)
        if project is None:
            return 1
        project.orchestration_mode = OrchestrationMode.flows

        project_master = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.project_master).first()
        check("le projet a un Master Flow projet", project_master is not None)
        if project_master is None:
            return 1

        layer_master_node = db.query(FlowNode).filter(FlowNode.flow_id == project_master.id, FlowNode.kind == FlowNodeKind.FLOW).first()
        check("le Master Flow projet a au moins un nœud FLOW (couche)", layer_master_node is not None)
        if layer_master_node is None:
            return 1
        layer_master = db.get(Flow, layer_master_node.ref_flow_id)

        canvas_node = db.query(FlowNode).filter(FlowNode.flow_id == layer_master.id, FlowNode.kind == FlowNodeKind.FLOW).first()
        check("ce Master Flow de couche a au moins un canvas enfant", canvas_node is not None)
        canvas = db.get(Flow, canvas_node.ref_flow_id) if canvas_node else None

        # --- scaffolding temporaire (jamais commité, rollback en fin de script) ---
        root_param = FlowParam(flow_id=project_master.id, name="RUN_DATE", type=FlowParamType.date, default=None, required=True)
        load_mode_param = FlowParam(flow_id=project_master.id, name="LOAD_MODE", type=FlowParamType.string, default="DELTA", required=False)
        db.add_all([root_param, load_mode_param])
        db.flush()

        layer_run_date = FlowParam(flow_id=layer_master.id, name="RUN_DATE", type=FlowParamType.date, default=None, required=True)
        layer_load_mode = FlowParam(flow_id=layer_master.id, name="LOAD_MODE", type=FlowParamType.string, default=None, required=False)
        db.add_all([layer_run_date, layer_load_mode])
        db.flush()
        layer_master_node.param_bindings = {"RUN_DATE": "${parent.RUN_DATE}", "LOAD_MODE": "${parent.LOAD_MODE}"}

        if canvas is not None:
            canvas_run_date = FlowParam(flow_id=canvas.id, name="RUN_DATE", type=FlowParamType.date, default=None, required=True)
            canvas_load_mode = FlowParam(flow_id=canvas.id, name="LOAD_MODE", type=FlowParamType.string, default=None, required=False)
            db.add_all([canvas_run_date, canvas_load_mode])
            db.flush()
            canvas_node.param_bindings = {"RUN_DATE": "${parent.RUN_DATE}", "LOAD_MODE": "${parent.LOAD_MODE}"}
        db.flush()

        # --- résolution multi-niveaux, demande d'override RUN_DATE ---
        resolved = flow_params.resolve_project_params(db, project.id, {"RUN_DATE": "2026-12-04"})
        check("RUN_DATE résolu depuis l'override explicite", resolved.get("RUN_DATE") == "2026-12-04")
        check("LOAD_MODE résolu depuis le défaut du Master Flow projet (DELTA)", resolved.get("LOAD_MODE") == "DELTA")

        # --- système ---
        with_sys = flow_params.with_system_params(resolved, environment="dev", trigger="manual")
        check("ENVIRONMENT posé par with_system_params", with_sys.get("ENVIRONMENT") == "dev")
        check("TRIGGER posé par with_system_params", with_sys.get("TRIGGER") == "manual")
        check("RUN_DATE du projet n'est pas écrasé par with_system_params", with_sys.get("RUN_DATE") == "2026-12-04")

        with_sys_no_date = flow_params.with_system_params({}, environment="dev", trigger="manual")
        check("RUN_DATE défaut (date du jour) posé par with_system_params si absent", bool(with_sys_no_date.get("RUN_DATE")))

        # --- requis manquant (aucun override, aucun défaut sur project_master) ---
        try:
            flow_params.resolve_project_params(db, project.id, {})
            check("RUN_DATE requis sans override lève FlowParamError", False)
        except flow_params.FlowParamError as exc:
            check("RUN_DATE requis sans override lève FlowParamError", exc.code == "required_missing" and exc.param_name == "RUN_DATE")

        # --- type incompatible ---
        try:
            flow_params.resolve_project_params(db, project.id, {"RUN_DATE": "pas-une-date"})
            check("RUN_DATE mal typé lève FlowParamError", False)
        except flow_params.FlowParamError as exc:
            check("RUN_DATE mal typé lève FlowParamError", exc.code == "invalid_type")

        # --- liaison vers un parent inconnu ---
        layer_master_node.param_bindings = {"RUN_DATE": "${parent.DOES_NOT_EXIST}"}
        db.flush()
        try:
            flow_params.resolve_project_params(db, project.id, {"RUN_DATE": "2026-12-04"})
            check("liaison ${parent.X} vers un nom inconnu lève FlowParamError", False)
        except flow_params.FlowParamError as exc:
            check("liaison ${parent.X} vers un nom inconnu lève FlowParamError", exc.code == "unknown_parent_param")
        layer_master_node.param_bindings = {"RUN_DATE": "${parent.RUN_DATE}", "LOAD_MODE": "${parent.LOAD_MODE}"}
        db.flush()

        # --- validation statique au déploiement : état courant doit être valide ---
        errors = flow_params.validate_param_bindings(db, project.id)
        check("validate_param_bindings : aucune erreur sur le scaffolding valide", errors == [])

        # un paramètre requis sans défaut ET sans liaison doit être détecté statiquement
        if canvas is not None:
            canvas_node.param_bindings = {"LOAD_MODE": "${parent.LOAD_MODE}"}  # RUN_DATE plus lié
            db.flush()
            errors = flow_params.validate_param_bindings(db, project.id)
            check("validate_param_bindings détecte un requis sans défaut ni liaison", any(e.code == "required_missing" and e.param_name == "RUN_DATE" for e in errors))
            canvas_node.param_bindings = {"RUN_DATE": "${parent.RUN_DATE}", "LOAD_MODE": "${parent.LOAD_MODE}"}
            db.flush()

        # --- projet sans aucun FlowParam : zéro effet (régression) ---
        other_project = db.query(MedallionProject).filter(MedallionProject.id != project.id).first()
        if other_project is not None:
            resolved_empty = flow_params.resolve_project_params(db, other_project.id, {})
            check("un projet sans FlowParam résout un dict vide (hors overrides)", resolved_empty == {})
            check("un projet sans FlowParam n'a aucune erreur de validation statique", flow_params.validate_param_bindings(db, other_project.id) == [])

        # --- params_effective : property MedallionRun + sérialisation RunOut (sans déclencher
        # de vrai run Airflow, voir _trigger_scoped_run pour le câblage réel) ---
        fake_run = MedallionRun(
            project_id=project.id, state=RunState.queued,
            node_plan={"target_key": "full", "params_effective": {**with_sys, "ROOT_RUN_ID": "manual__2026-12-04T00:00:00+00:00"}},
        )
        check("MedallionRun.params_effective lit node_plan", fake_run.params_effective.get("ROOT_RUN_ID") == "manual__2026-12-04T00:00:00+00:00")
        out = RunOut(id=1, project_id=project.id, state=RunState.queued, layer_stats={}, tests_summary={}, created_at=datetime.now(), params_effective=fake_run.params_effective)
        check("RunOut expose params_effective", out.params_effective is not None and out.params_effective.get("RUN_DATE") == "2026-12-04")
    finally:
        db.rollback()
        db.close()

    if failures:
        print(f"\n{len(failures)} FAILURE(S):", *failures, sep="\n  - ")
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
