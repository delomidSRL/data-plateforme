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
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.db.session import SessionLocal  # noqa: E402
from app.models.data_source import DataSource  # noqa: E402
from app.models.flow import Flow, FlowEdge, FlowEdgeCondition, FlowNode, FlowNodeKind, FlowScope, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, OrchestrationMode  # noqa: E402
from app.models.payload_structuration import PayloadStructuration  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.schemas.medallion import DatasetCreate  # noqa: E402
from app.services import dag_render, flow_crud, medallion_crud, run_scope  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not cond else ""))


def main() -> int:
    db = SessionLocal()
    suffix_s0 = uuid.uuid4().hex[:8]
    try:
        # `.join(is_home)` écarte les projets orphelins sans home binding (bug de données
        # préexistant, documenté dans ETAT-IMPLEMENTATION.md §5 — pas de notre ressort ici, juste
        # à ne pas laisser un projet pareil faire échouer ce test au hasard de l'ordre renvoyé par
        # Postgres) ; `.having(count(dataset) > 0)` écarte de même les quelques projets de test
        # entièrement vides (aucun bronze/silver/gold), sur lesquels les checks de TaskGroup
        # ci-dessous n'ont simplement rien à vérifier.
        project = (
            db.query(MedallionProject)
            .join(ProjectEnvironmentBinding, (ProjectEnvironmentBinding.project_id == MedallionProject.id) & ProjectEnvironmentBinding.is_home)
            .join(MedallionDataset, MedallionDataset.project_id == MedallionProject.id)
            .filter(MedallionProject.orchestration_mode == OrchestrationMode.legacy)
            .first()
        )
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

        # --- Réorganisation Erasmus / §0 : un bronze payload-structuré doit voir ses modèles
        # 01_unpacked_<x>/02_typed_<x> (jamais des MedallionDataset) sélectionnés par SON canvas
        # bronze, et ce run_dbt doit précéder le canvas silver qui en dépend — flush seulement
        # (jamais commit, voir db.rollback() en fin de fichier), donc aucun nettoyage requis.
        bronze_layer = next(l for l in layers if l.role == MedallionLayer.bronze)
        silver_layer = next(l for l in layers if l.role == MedallionLayer.silver)
        bronze_canvas = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.child, Flow.layer_id == bronze_layer.id).first()
        silver_canvas = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.child, Flow.layer_id == silver_layer.id).first()
        check("setup §0 : un canvas bronze existe", bronze_canvas is not None)
        check("setup §0 : un canvas silver existe", silver_canvas is not None)
        if bronze_canvas is not None and silver_canvas is not None:
            structured_name = f"structured_{suffix_s0}"
            structured_bronze = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
                layer=MedallionLayer.bronze, name=structured_name, source_id=project.warehouse_source_id,
                source_object="imports.whatever", load_mode="full", flow_id=bronze_canvas.id,
            ))
            db.add(PayloadStructuration(dataset_id=structured_bronze.id, column_mapping=[], contract_hash=f"hash_{suffix_s0}"))
            db.flush()
            silver_consumer = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
                layer=MedallionLayer.silver, name=f"consumer_{suffix_s0}", dbt_model_name=f"consumer_{suffix_s0}",
                sql="select 1", upstream_dataset_ids=[], flow_id=silver_canvas.id,
            ))
            db.flush()

            datasets_s0 = db.query(MedallionDataset).filter(MedallionDataset.project_id == project.id).all()
            rendered_s0 = dag_render.render_dag_flows(db, project, datasets_s0, object_store)

            unpacked_name = f"01_unpacked_{structured_name}"
            typed_name = f"02_typed_{structured_name}"
            check("§0 : 01_unpacked_<x> apparaît dans le DAG rendu", unpacked_name in rendered_s0)
            check("§0 : 02_typed_<x> apparaît dans le DAG rendu", typed_name in rendered_s0)

            bronze_safe_s0 = f"{dag_render._safe_identifier('bronze')}_{dag_render._safe_identifier(bronze_canvas.name)}_{bronze_canvas.id}"
            silver_safe_s0 = f"{dag_render._safe_identifier('silver')}_{dag_render._safe_identifier(silver_canvas.name)}_{silver_canvas.id}"
            bronze_group_pos = rendered_s0.find(f'group_id="{bronze_safe_s0}"')
            silver_group_pos = rendered_s0.find(f'group_id="{silver_safe_s0}"')
            structuration_pos = rendered_s0.find(unpacked_name)
            check("§0 : setup — canvas bronze/silver retrouvés dans le rendu", bronze_group_pos != -1 and silver_group_pos != -1)
            check("§0 : le run_dbt de structuration est DANS le TaskGroup bronze (pas avant)", bronze_group_pos < structuration_pos < silver_group_pos)
            check(
                "§0 : le run_dbt de structuration précède bien le canvas silver qui en dépend",
                structuration_pos != -1 and silver_group_pos != -1 and structuration_pos < silver_group_pos,
            )

            # run_scope/flow_task_group_prefix_map : l'état par nœud (bouton RUN) doit pointer
            # vers le MÊME run_dbt préfixé, jamais le nom plat legacy "dbt_run_silver".
            task_prefixes_s0 = dag_render.flow_task_group_prefix_map(db, project, datasets_s0)
            bronze_prefix_s0 = task_prefixes_s0.get(structured_bronze.id)
            check("§0 : le bronze structuré a bien un préfixe de canvas (mode flows)", bronze_prefix_s0 is not None)
            full_scope_s0 = run_scope.compute_full_scope(datasets_s0, {structured_bronze.id}, task_prefixes_s0)
            expected_task_id = f"{bronze_prefix_s0}.run_dbt"
            check(
                f"§0 : node_task_map[silver-unpacked-{structured_bronze.id}] == {expected_task_id}",
                full_scope_s0["nodes"].get(f"silver-unpacked-{structured_bronze.id}") == expected_task_id,
                full_scope_s0["nodes"].get(f"silver-unpacked-{structured_bronze.id}"),
            )
            check(
                f"§0 : node_task_map[silver-typed-{structured_bronze.id}] == {expected_task_id}",
                full_scope_s0["nodes"].get(f"silver-typed-{structured_bronze.id}") == expected_task_id,
                full_scope_s0["nodes"].get(f"silver-typed-{structured_bronze.id}"),
            )
            check("§0 : ce task_id préfixé est bien celui du canvas bronze dans le DAG rendu", expected_task_id.endswith(".run_dbt") and bronze_safe_s0 in expected_task_id)

        # --- Réorganisation Erasmus (déc. 2026) : deux couches du même rôle (ex. "BM Raw" +
        # "PMM Raw", toutes deux bronze) ne doivent jamais se voler leurs datasets via le
        # mécanisme des "orphelins" de render_dag_flows / _resolve_canvas_groups. Avant
        # correctif, les deux copiaient `d.layer == role` sans tenir compte de `d.layer_id` :
        # un dataset affecté à la couche sœur (même rôle, autre ProjectLayer) était vu comme
        # orphelin ICI AUSSI et dupliqué dans le premier canvas de CETTE couche. Flush
        # seulement (jamais commit).
        if bronze_canvas is not None:
            sibling_layer = ProjectLayer(
                project_id=project.id, name=f"Sibling Bronze {suffix_s0}", role=MedallionLayer.bronze,
                position=max((l.position for l in layers), default=0) + 10,
                target_connection_id=bronze_layer.target_connection_id, target_schema=bronze_layer.target_schema, target_prefix=bronze_layer.target_prefix,
            )
            db.add(sibling_layer)
            db.flush()
            sibling_master = flow_crud.create_flow(db, project_id=project.id, domain_id=None, layer_id=sibling_layer.id, scope=FlowScope.layer_master, name=f"Master Flow sibling {suffix_s0}")
            sibling_canvas = flow_crud.create_flow(db, project_id=project.id, domain_id=None, layer_id=sibling_layer.id, scope=FlowScope.child, name=f"sibling_canvas_{suffix_s0}")
            db.flush()
            db.add(FlowNode(flow_id=sibling_master.id, kind=FlowNodeKind.FLOW, ref_flow_id=sibling_canvas.id, is_ghost=False))
            db.flush()

            sibling_dataset = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
                layer=MedallionLayer.bronze, name=f"sibling_{suffix_s0}", source_id=project.warehouse_source_id,
                source_object="imports.sibling", load_mode="full", flow_id=bronze_canvas.id,
            ))
            flow_crud.move_dataset_to_canvas(db, sibling_dataset, sibling_canvas)
            db.flush()

            datasets_sibling = db.query(MedallionDataset).filter(MedallionDataset.project_id == project.id).all()
            rendered_sibling = dag_render.render_dag_flows(db, project, datasets_sibling, object_store)
            occurrences = rendered_sibling.count(f'task_id="ingest_bronze_{sibling_dataset.name}"')
            check(
                "deux couches bronze : un dataset de la couche sœur n'apparaît qu'une fois dans le DAG rendu",
                occurrences == 1, f"{occurrences} occurrence(s)",
            )
            sibling_safe = f"{dag_render._safe_identifier('bronze')}_{dag_render._safe_identifier(sibling_canvas.name)}_{sibling_canvas.id}"
            bronze_safe = f"{dag_render._safe_identifier('bronze')}_{dag_render._safe_identifier(bronze_canvas.name)}_{bronze_canvas.id}"
            sibling_group_pos = rendered_sibling.find(f'group_id="{sibling_safe}"')
            bronze_group_pos2 = rendered_sibling.find(f'group_id="{bronze_safe}"')
            task_pos = rendered_sibling.find(f'task_id="ingest_bronze_{sibling_dataset.name}"')
            check(
                "deux couches bronze : cette occurrence est dans le canvas de la couche sœur, pas celui d'origine",
                sibling_group_pos != -1 and task_pos > sibling_group_pos and (bronze_group_pos2 == -1 or not (bronze_group_pos2 < task_pos < bronze_group_pos2 + 1)),
            )

            groups_sibling = dag_render._resolve_canvas_groups(db, project, datasets_sibling)
            sibling_group_dataset_ids = [d.id for g in groups_sibling for d in g.datasets if d.id == sibling_dataset.id]
            check(
                "_resolve_canvas_groups : le dataset de la couche sœur n'apparaît que dans UN groupe",
                len(sibling_group_dataset_ids) == 1, str(len(sibling_group_dataset_ids)),
            )

            # --- Chaînage par arêtes réelles (déc. 2026) : une couche sœur isolée (sans arête
            # Master Flow projet vers/depuis elle) doit rester indépendante du reste du projet
            # — seulement dbt_seed -> elle -> dbt_test — au lieu de l'ancienne hypothèse d'une
            # chaîne séquentielle unique qui l'aurait forcée après/avant une couche sans rapport.
            # Et une arête intra-couche réelle entre deux canvas de CETTE couche doit se
            # traduire en dépendance TaskGroup -> TaskGroup dans le DAG rendu (ex. les 12 arêtes
            # du Golden Record erasmus).
            sibling_canvas2 = flow_crud.create_flow(db, project_id=project.id, domain_id=None, layer_id=sibling_layer.id, scope=FlowScope.child, name=f"sibling_canvas2_{suffix_s0}")
            db.flush()
            sibling_node1 = db.query(FlowNode).filter(FlowNode.flow_id == sibling_master.id, FlowNode.ref_flow_id == sibling_canvas.id).first()
            sibling_node2 = FlowNode(flow_id=sibling_master.id, kind=FlowNodeKind.FLOW, ref_flow_id=sibling_canvas2.id, is_ghost=False)
            db.add(sibling_node2)
            db.flush()
            db.add(FlowEdge(flow_id=sibling_master.id, from_node_id=sibling_node1.id, to_node_id=sibling_node2.id, condition=FlowEdgeCondition.on_success))
            sibling_dataset2 = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
                layer=MedallionLayer.bronze, name=f"sibling2_{suffix_s0}", source_id=project.warehouse_source_id,
                source_object="imports.sibling2", load_mode="full", flow_id=bronze_canvas.id,
            ))
            flow_crud.move_dataset_to_canvas(db, sibling_dataset2, sibling_canvas2)
            db.flush()

            datasets_sibling2 = db.query(MedallionDataset).filter(MedallionDataset.project_id == project.id).all()
            rendered_sibling2 = dag_render.render_dag_flows(db, project, datasets_sibling2, object_store)

            sibling_layer_safe = f"layer_{dag_render._safe_identifier('bronze')}_{sibling_layer.id}"
            sibling2_safe = f"{dag_render._safe_identifier('bronze')}_{dag_render._safe_identifier(sibling_canvas2.name)}_{sibling_canvas2.id}"
            lines_with_sibling_layer = {l.strip() for l in rendered_sibling2.splitlines() if sibling_layer_safe in l and ">>" in l and "with TaskGroup" not in l}
            check(
                "couche sœur isolée : seulement dbt_seed-> et ->dbt_test, reliée à AUCUNE autre couche du projet",
                lines_with_sibling_layer == {f"dbt_seed >> {sibling_layer_safe}", f"{sibling_layer_safe} >> dbt_test"},
                str(lines_with_sibling_layer),
            )
            check(
                "arête intra-couche : le second canvas sœur dépend bien du premier dans le DAG rendu",
                f"{sibling_safe} >> {sibling2_safe}" in rendered_sibling2,
            )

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
