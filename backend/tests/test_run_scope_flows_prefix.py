"""Module 21 — correctif pré-recette, point 4 : `run_scope.node_task_map` doit pointer vers le
VRAI task_id Airflow d'un projet `orchestration_mode='flows'` — préfixé par ses deux TaskGroup
imbriqués (couche puis canvas, voir `dag_render.render_dag_flows`/`dag_flows.py.j2`), plus
`run_dbt` (pas `dbt_run_silver`/`dbt_run_gold`) pour un nœud silver/gold non-ML.

Couvre aussi `dag_render.flow_node_grouping_map` (point 5 — arbre et Gantt des runs jusqu'aux
couches et canvas) : même résolution PARTAGÉE que `flow_task_group_prefix_map`
(`_resolve_canvas_groups`), donc testée une seule fois ici plutôt que dans un fichier séparé qui
redupliquerait tout ce fixture de projet.

Pas de pytest dans ce dépôt (voir requirements.txt) — script autonome, même patron `check()` que
test_flow_bootstrap.py. Deux canvas bronze (dont un câblé après coup dans le Master Flow de
couche, ce qui bascule le projet en 'flows' via flag_structural_change) pour vérifier que deux
canvas du même rôle obtiennent bien des préfixes DISTINCTS, pas seulement "un préfixe plausible".

Vérifié de deux façons indépendantes : (1) `dag_render.flow_task_group_prefix_map` donne bien
"{layer_safe}.{canvas_safe}" couche-par-couche/canvas-par-canvas attendu : (2) le texte RÉELLEMENT
rendu par `render_dag_flows` contient bien, imbriqué au bon endroit, le task_id que (1)/
`run_scope.compute_full_scope` produisent — pas de simple "ça ressemble à", une vraie preuve que
le task_id calculé existe dans le DAG qui serait déployé (Airflow ne fait qu'aplatir les
TaskGroup en task_id pointé, on reproduit cet aplatissement nous-mêmes sur le texte généré).

Usage : .venv/Scripts/python.exe tests/test_run_scope_flows_prefix.py   (depuis backend/)
"""
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.api.routes.medallion import create_project  # noqa: E402
from app.core.security import encrypt_secret  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.airflow_instance import AirflowInstance, AirflowInstanceOrigin  # noqa: E402
from app.models.data_source import DataSource, DataSourceOrigin, DataSourceType  # noqa: E402
from app.models.flow import Flow, FlowEdge, FlowNode, FlowNodeKind, FlowScope, ProjectConnection, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionDataset, MedallionLayer, OrchestrationMode, TransformType  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.schemas.medallion import DatasetCreate, ProjectCreate  # noqa: E402
from app.services import dag_render, flow_crud, medallion_crud, run_scope  # noqa: E402
from app.services.dag_render import _safe_identifier  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status_ = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status_}] {name}" + (f" — {detail}" if detail and not cond else ""))


def task_in_canvas(source: str, canvas_safe: str, local_task_id: str) -> bool:
    """`canvas_safe` embarque toujours l'id réel (numérique) du Flow canvas — jamais ambigu
    entre deux canvas, même de rôles différents — donc pas besoin de bornér par couche d'abord."""
    anchor = f'group_id="{canvas_safe}"'
    start = source.find(anchor)
    if start == -1:
        return False
    next_group = source.find('with TaskGroup(group_id="', start + len(anchor))
    end = next_group if next_group != -1 else len(source)
    return f'task_id="{local_task_id}"' in source[start:end]


def canvas_in_layer(source: str, layer_anchors: dict[str, str], role: str, canvas_safe: str) -> bool:
    """Borne le bloc de la couche `role` par les positions des 3 ancres de couche (bronze/
    silver/gold, triées par position réelle dans le texte), puis vérifie que l'ancre du canvas
    tombe dans cette plage — preuve que ce canvas est bien un enfant de CETTE couche, pas d'une
    autre."""
    positions = sorted((source.index(a), r) for r, a in layer_anchors.items())
    idx = next(i for i, (_, r) in enumerate(positions) if r == role)
    start = positions[idx][0]
    end = positions[idx + 1][0] if idx + 1 < len(positions) else len(source)
    canvas_pos = source.find(f'group_id="{canvas_safe}"')
    return canvas_pos != -1 and start <= canvas_pos < end


class _NoopBackgroundTasks:
    def add_task(self, *args, **kwargs):
        pass


suffix = uuid.uuid4().hex[:8]
db = SessionLocal()

try:
    user = User(name="M21 correctif Test", email=f"m21-correctif-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    pg_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="dp", username="dp", secret_encrypted=encrypt_secret("pw"))
    minio_src = DataSource(name=f"minio-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="dp", secret_encrypted=encrypt_secret("pw"))
    db.add_all([pg_src, minio_src])
    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="dp", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    project = create_project(
        ProjectCreate(name=f"Flows {suffix}", object_store_source_id=minio_src.id, warehouse_source_id=pg_src.id, airflow_instance_id=airflow_instance.id, dbt_project_name=f"flows_{suffix}"),
        _NoopBackgroundTasks(), db, user,
    )
    check("setup: projet bootstrapé en 'legacy'", project.orchestration_mode == OrchestrationMode.legacy)

    layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).order_by(ProjectLayer.position).all()
    bronze_layer, silver_layer, gold_layer = layers
    child_flows = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.child).all()
    bronze_child = next(f for f in child_flows if f.layer_id == bronze_layer.id)
    silver_child = next(f for f in child_flows if f.layer_id == silver_layer.id)
    gold_child = next(f for f in child_flows if f.layer_id == gold_layer.id)
    bronze_layer_master = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.layer_master, Flow.layer_id == bronze_layer.id).first()

    # Un second canvas bronze, câblé dans le VRAI Master Flow de couche (pas une Flow orpheline
    # — add_node valide/enregistre la référence, et bascule le projet en 'flows' via
    # flag_structural_change, exactement comme une vraie édition de graphe le ferait).
    second_bronze_canvas = flow_crud.create_flow(db, project_id=project.id, domain_id=None, layer_id=bronze_layer.id, scope=FlowScope.child, name="Bronze Import 2")
    flow_crud.add_node(db, bronze_layer_master, kind=FlowNodeKind.FLOW, ref_flow_id=second_bronze_canvas.id)
    db.commit()
    db.refresh(project)
    check("setup: le projet est bien basculé en 'flows'", project.orchestration_mode == OrchestrationMode.flows)

    bronze_ds1 = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.bronze, name=f"bronze1_{suffix}", source_id=pg_src.id, source_object="public.b1", load_mode="full", flow_id=bronze_child.id,
    ))
    bronze_ds2 = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.bronze, name=f"bronze2_{suffix}", source_id=pg_src.id, source_object="public.b2", load_mode="full", flow_id=second_bronze_canvas.id,
    ))
    silver_ds = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.silver, name=f"silver1_{suffix}", dbt_model_name=f"silver1_{suffix}", sql="select 1", upstream_dataset_ids=[], flow_id=silver_child.id,
    ))
    gold_ds = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.gold, name=f"gold1_{suffix}", dbt_model_name=f"gold1_{suffix}", sql="select 1", upstream_dataset_ids=[], flow_id=gold_child.id,
    ))
    ml_ds = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.gold, name=f"ml1_{suffix}", transform_type=TransformType.python, python_code="df", output_table=f"ml1_{suffix}",
        upstream_dataset_ids=[], flow_id=gold_child.id,
    ))
    db.commit()
    datasets = [bronze_ds1, bronze_ds2, silver_ds, gold_ds, ml_ds]

    # --- 1. flow_task_group_prefix_map : les deux canvas bronze obtiennent des préfixes distincts ---
    prefixes = dag_render.flow_task_group_prefix_map(db, project, datasets)
    bronze_safe = f"{_safe_identifier('bronze')}_{_safe_identifier(bronze_child.name)}_{bronze_child.id}"
    bronze2_safe = f"{_safe_identifier('bronze')}_{_safe_identifier(second_bronze_canvas.name)}_{second_bronze_canvas.id}"
    silver_safe = f"{_safe_identifier('silver')}_{_safe_identifier(silver_child.name)}_{silver_child.id}"
    gold_safe = f"{_safe_identifier('gold')}_{_safe_identifier(gold_child.name)}_{gold_child.id}"
    layer_safe = {
        "bronze": f"layer_bronze_{bronze_layer.id}", "silver": f"layer_silver_{silver_layer.id}", "gold": f"layer_gold_{gold_layer.id}",
    }

    check("prefix: bronze_ds1 -> canvas bronze par défaut", prefixes.get(bronze_ds1.id) == f"{layer_safe['bronze']}.{bronze_safe}", prefixes.get(bronze_ds1.id))
    check("prefix: bronze_ds2 -> second canvas bronze", prefixes.get(bronze_ds2.id) == f"{layer_safe['bronze']}.{bronze2_safe}", prefixes.get(bronze_ds2.id))
    check("prefix: les deux canvas bronze ont des préfixes distincts", prefixes.get(bronze_ds1.id) != prefixes.get(bronze_ds2.id))
    check("prefix: silver_ds -> canvas silver", prefixes.get(silver_ds.id) == f"{layer_safe['silver']}.{silver_safe}", prefixes.get(silver_ds.id))
    check("prefix: gold_ds -> canvas gold", prefixes.get(gold_ds.id) == f"{layer_safe['gold']}.{gold_safe}", prefixes.get(gold_ds.id))
    check("prefix: ml_ds -> même canvas gold que gold_ds", prefixes.get(ml_ds.id) == prefixes.get(gold_ds.id))

    # --- 1bis. flow_node_grouping_map : même résolution partagée (_resolve_canvas_groups),
    # couche/canvas humainement lisibles — point 5 (arbre/Gantt des runs).
    grouping = dag_render.flow_node_grouping_map(db, project, datasets)
    check("grouping: bronze_ds1 -> couche Bronze / son canvas", grouping.get(bronze_ds1.id) == {
        "layer_id": bronze_layer.id, "layer_name": bronze_layer.name, "layer_role": "bronze",
        "canvas_id": bronze_child.id, "canvas_name": bronze_child.name,
    }, grouping.get(bronze_ds1.id))
    check("grouping: bronze_ds2 -> couche Bronze / l'AUTRE canvas", grouping.get(bronze_ds2.id) == {
        "layer_id": bronze_layer.id, "layer_name": bronze_layer.name, "layer_role": "bronze",
        "canvas_id": second_bronze_canvas.id, "canvas_name": second_bronze_canvas.name,
    }, grouping.get(bronze_ds2.id))
    check("grouping: gold_ds et ml_ds partagent le même canvas gold", grouping.get(gold_ds.id) == grouping.get(ml_ds.id))

    # --- 2. node_task_map : task_id complet (préfixé) + run_dbt (pas dbt_run_silver/gold) ---
    full_scope = run_scope.compute_full_scope(datasets, set(), prefixes)
    nodes_map = full_scope["nodes"]
    check(
        "node_task_map: bronze_ds1", nodes_map.get(str(bronze_ds1.id)) == f"{layer_safe['bronze']}.{bronze_safe}.ingest_bronze_{_safe_identifier(bronze_ds1.name)}",
        nodes_map.get(str(bronze_ds1.id)),
    )
    check(
        "node_task_map: bronze_ds2 (autre canvas)", nodes_map.get(str(bronze_ds2.id)) == f"{layer_safe['bronze']}.{bronze2_safe}.ingest_bronze_{_safe_identifier(bronze_ds2.name)}",
        nodes_map.get(str(bronze_ds2.id)),
    )
    check("node_task_map: silver_ds -> …run_dbt (pas dbt_run_silver)", nodes_map.get(str(silver_ds.id)) == f"{layer_safe['silver']}.{silver_safe}.run_dbt", nodes_map.get(str(silver_ds.id)))
    check("node_task_map: gold_ds -> …run_dbt (pas dbt_run_gold)", nodes_map.get(str(gold_ds.id)) == f"{layer_safe['gold']}.{gold_safe}.run_dbt", nodes_map.get(str(gold_ds.id)))
    check(
        "node_task_map: ml_ds -> …ml_<nom>", nodes_map.get(str(ml_ds.id)) == f"{layer_safe['gold']}.{gold_safe}.ml_{_safe_identifier(ml_ds.name)}",
        nodes_map.get(str(ml_ds.id)),
    )

    # --- 3. Un projet LEGACY ne doit jamais être affecté (dict vide, noms plats inchangés) ---
    legacy_project = create_project(
        ProjectCreate(name=f"Legacy {suffix}", object_store_source_id=minio_src.id, warehouse_source_id=pg_src.id, airflow_instance_id=airflow_instance.id, dbt_project_name=f"legacy_{suffix}"),
        _NoopBackgroundTasks(), db, user,
    )
    legacy_bronze = medallion_crud.create_dataset_internal(db, legacy_project, DatasetCreate(
        layer=MedallionLayer.bronze, name=f"legacy_bronze_{suffix}", source_id=pg_src.id, source_object="public.lb", load_mode="full",
    ))
    db.commit()
    legacy_prefixes = dag_render.flow_task_group_prefix_map(db, legacy_project, [legacy_bronze])
    check("legacy: flow_task_group_prefix_map vide pour un projet legacy", legacy_prefixes == {})
    check("legacy: flow_node_grouping_map vide pour un projet legacy", dag_render.flow_node_grouping_map(db, legacy_project, [legacy_bronze]) == {})
    legacy_scope = run_scope.compute_full_scope([legacy_bronze], set(), legacy_prefixes)
    check("legacy: task_id plat inchangé", legacy_scope["nodes"].get(str(legacy_bronze.id)) == f"ingest_bronze_{_safe_identifier(legacy_bronze.name)}")

    # --- 4. Le texte RÉELLEMENT rendu par render_dag_flows contient bien ces task_id, imbriqués
    #        dans les bons TaskGroup — pas juste une chaîne plausible. ---
    rendered = dag_render.render_dag_flows(db, project, datasets, minio_src)
    layer_anchors = {role: f'group_id="{safe}"' for role, safe in layer_safe.items()}

    check("rendu: canvas bronze #1 bien imbriqué sous la couche Bronze", canvas_in_layer(rendered, layer_anchors, "bronze", bronze_safe))
    check("rendu: canvas bronze #2 bien imbriqué sous la couche Bronze", canvas_in_layer(rendered, layer_anchors, "bronze", bronze2_safe))
    check("rendu: canvas silver bien imbriqué sous la couche Silver", canvas_in_layer(rendered, layer_anchors, "silver", silver_safe))
    check("rendu: canvas gold bien imbriqué sous la couche Gold", canvas_in_layer(rendered, layer_anchors, "gold", gold_safe))

    check("rendu: task_id de bronze_ds1 présent dans SON canvas", task_in_canvas(rendered, bronze_safe, f"ingest_bronze_{_safe_identifier(bronze_ds1.name)}"))
    check("rendu: task_id de bronze_ds2 présent dans SON (autre) canvas", task_in_canvas(rendered, bronze2_safe, f"ingest_bronze_{_safe_identifier(bronze_ds2.name)}"))
    check("rendu: task_id de bronze_ds1 ABSENT du canvas de bronze_ds2 (pas de faux positif)", not task_in_canvas(rendered, bronze2_safe, f"ingest_bronze_{_safe_identifier(bronze_ds1.name)}"))
    check("rendu: run_dbt présent dans le canvas silver", task_in_canvas(rendered, silver_safe, "run_dbt"))
    check("rendu: run_dbt présent dans le canvas gold", task_in_canvas(rendered, gold_safe, "run_dbt"))
    check("rendu: ml_<nom> présent dans le canvas gold", task_in_canvas(rendered, gold_safe, f"ml_{_safe_identifier(ml_ds.name)}"))

    # Chaque task_id calculé par node_task_map doit se retrouver, imbriqué au bon endroit, dans
    # ce même texte — la preuve bout-en-bout que le statut par nœud interrogera le VRAI task.
    for node_key, task_id in nodes_map.items():
        canvas_safe, local = task_id.rsplit(".", 1)[-2], task_id.rsplit(".", 1)[-1]
        # canvas_safe ci-dessus est en réalité "{layer_safe}.{canvas_safe}" tronqué à son dernier
        # segment avant le nom de tâche — on reconstruit le vrai canvas_safe en retirant le
        # segment de couche (toujours le premier des 3 points-séparés : layer.canvas.task).
        layer_part, canvas_part, _ = task_id.split(".")
        check(f"rendu bout-en-bout: dataset #{node_key} -> {task_id}", task_in_canvas(rendered, canvas_part, local), task_id)

finally:
    db.rollback()
    project_ids = [row.id for row in db.query(__import__("app.models.medallion", fromlist=["MedallionProject"]).MedallionProject.id).filter(
        __import__("app.models.medallion", fromlist=["MedallionProject"]).MedallionProject.name.like(f"%{suffix}%")
    ).all()]
    db.query(FlowEdge).filter(FlowEdge.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(project_ids)))).delete(synchronize_session=False)
    db.query(FlowNode).filter(FlowNode.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(project_ids)))).delete(synchronize_session=False)
    db.query(Flow).filter(Flow.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(MedallionDataset).filter(MedallionDataset.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(ProjectLayer).filter(ProjectLayer.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(ProjectConnection).filter(ProjectConnection.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(ProjectEnvironmentBinding).filter(ProjectEnvironmentBinding.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(__import__("app.models.medallion", fromlist=["MedallionProject"]).MedallionProject).filter(
        __import__("app.models.medallion", fromlist=["MedallionProject"]).MedallionProject.id.in_(project_ids)
    ).delete(synchronize_session=False)
    db.query(DataSource).filter(DataSource.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(AirflowInstance).filter(AirflowInstance.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(User).filter(User.email.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.commit()
    db.close()

print()
if failures:
    print(f"{len(failures)} échec(s) : {failures}")
    sys.exit(1)
print("Tous les checks sont passés.")
