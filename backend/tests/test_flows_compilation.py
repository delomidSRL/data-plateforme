"""Module 21 étape 4 — vérifications ciblées de la compilation en TaskGroups
(`dag_render.render_dag_flows`), du branchement automatique legacy -> flows
(`flow_crud.flag_structural_change`) et du scoping par flux (`run_scope.compute_flow_scope`).

Utilise des projets déjà existants dans la base de dev locale (rollback systématique, jamais de
commit) — pas de fixtures construites à la main : plus représentatif de la diversité réelle des
projets, et complémentaire de `test_medallion_flows_api.py` (qui construit un projet ORS neuf de
bout en bout via les vraies routes HTTP). Pas de pytest dans ce dépôt (voir requirements.txt) —
script autonome, même patron `check()` que les autres fichiers de ce dossier.

Usage : .venv/Scripts/python.exe tests/test_flows_compilation.py   (depuis backend/)
"""
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.db.session import SessionLocal  # noqa: E402
from app.models.data_source import DataSource  # noqa: E402
from app.models.flow import Flow, FlowScope, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, OrchestrationMode  # noqa: E402
from app.services import dag_render, flow_crud, run_scope  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool) -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}")


def main() -> int:
    db = SessionLocal()
    try:
        project = db.query(MedallionProject).filter(MedallionProject.orchestration_mode == OrchestrationMode.legacy).first()
        check("au moins un projet legacy disponible pour le test", project is not None)
        if project is None:
            return 1

        # --- flag_structural_change ---
        project.orchestration_mode = OrchestrationMode.legacy
        project.has_pending_changes = False
        flow_crud.flag_structural_change(db, project.id)
        check("flag_structural_change bascule legacy -> flows", project.orchestration_mode == OrchestrationMode.flows)
        check("flag_structural_change pose has_pending_changes", project.has_pending_changes is True)

        project.has_pending_changes = False
        flow_crud.flag_structural_change(db, project.id)
        check("rappel sur un projet déjà flows : reste flows (pas d'erreur), has_pending_changes repose à true", project.orchestration_mode == OrchestrationMode.flows and project.has_pending_changes is True)

        try:
            flow_crud.flag_structural_change(db, None)
            check("flag_structural_change(project_id=None) : no-op sans exception (flux de portée domaine)", True)
        except Exception as exc:
            check(f"flag_structural_change(project_id=None) : no-op sans exception — {exc!r}", False)

        # --- render_dag_flows : structure TaskGroup ---
        datasets = db.query(MedallionDataset).filter(MedallionDataset.project_id == project.id).all()
        object_store = db.get(DataSource, project.object_store_source_id)
        layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).order_by(ProjectLayer.position).all()
        rendered = dag_render.render_dag_flows(db, project, datasets, object_store)
        check("render_dag_flows produit du texte non vide", bool(rendered))
        check("render_dag_flows : compile() (déjà fait en interne) n'a pas levé", True)
        for layer in layers:
            marker = f'group_id="layer_{dag_render._safe_identifier(layer.role.value)}_{layer.id}"'
            check(f"un TaskGroup pour la couche « {layer.name} » (rôle {layer.role.value})", marker in rendered)
        check("dbt_deps/dbt_seed toujours hors TaskGroup, en tête", rendered.index("dbt_deps = BashOperator") < rendered.index("with TaskGroup("))
        check("dbt_test final toujours présent", "task_id=\"dbt_test\"" in rendered)

        # Un projet laissé en legacy doit continuer à passer par render_dag_for_project ->
        # render_dag() (jamais render_dag_flows) — vérifié indirectement par
        # test_dag_byte_identical.py ; ici on vérifie juste le dispatch lui-même.
        project.orchestration_mode = OrchestrationMode.legacy
        legacy_rendered = dag_render.render_dag_for_project(db, project, datasets, object_store)
        check("render_dag_for_project (mode legacy) ne produit aucun TaskGroup", "TaskGroup" not in legacy_rendered)
        project.orchestration_mode = OrchestrationMode.flows
        flows_rendered = dag_render.render_dag_for_project(db, project, datasets, object_store)
        check("render_dag_for_project (mode flows) produit bien des TaskGroups", "TaskGroup" in flows_rendered)

        # --- compute_flow_scope : un canvas enfant ne scope que SES propres datasets ---
        children = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.child).all()
        for child in children:
            child_layer = db.get(ProjectLayer, child.layer_id) if child.layer_id else None
            if child_layer is None:
                continue
            scope = run_scope.compute_flow_scope(db, child.id)
            scoped_models = set(scope.silver_models) | set(scope.gold_models) | set(scope.target_node_names)
            own_datasets = db.query(MedallionDataset).filter(MedallionDataset.flow_id == child.id).all()
            if child_layer.role == MedallionLayer.bronze:
                expected_names = {d.name for d in own_datasets}
                check(f"compute_flow_scope(canvas {child.id} « {child.name} », bronze) == ses propres datasets bronze", expected_names <= set(scope.target_node_names))
            else:
                expected_models = {d.dbt_model_name for d in own_datasets if d.dbt_model_name}
                check(f"compute_flow_scope(canvas {child.id} « {child.name} », {child_layer.role.value}) == ses propres modèles dbt", expected_models <= scoped_models)
                if child_layer.role == MedallionLayer.silver:
                    # Silver n'a par construction aucune dépendance dbt amont dans une AUTRE
                    # couche (seulement des sources bronze, jamais des modèles) — c'est
                    # précisément ce que le script de démo vérifie ("ORS Silver" ne lance QUE
                    # silver). Pour gold, une dépendance amont silver réelle (ref() dbt) est
                    # elle légitime et doit apparaître — ce n'est pas le cas testé ici.
                    other_role_models = {
                        d.dbt_model_name for d in datasets
                        if d.dbt_model_name and d.layer != child_layer.role and d.id not in {o.id for o in own_datasets}
                    }
                    check(f"compute_flow_scope(canvas silver {child.id}) n'inclut aucun modèle d'une autre couche", not (other_role_models & scoped_models))

        project_master = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.project_master).first()
        if project_master is not None:
            full_scope = run_scope.compute_flow_scope(db, project_master.id)
            all_dbt_models = {d.dbt_model_name for d in datasets if d.dbt_model_name and d.layer != MedallionLayer.bronze}
            full_models = set(full_scope.silver_models) | set(full_scope.gold_models)
            check("compute_flow_scope(Master Flow projet) couvre tous les modèles dbt du projet", all_dbt_models <= full_models)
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
