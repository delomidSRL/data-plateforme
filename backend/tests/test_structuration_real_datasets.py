"""Réorganisation Erasmus / §0 — "fais option 2" : 01_unpacked_<name>/02_typed_<name> ne
synthétisent plus un noeud canvas client uniquement dans Lignée complète : chaque sauvegarde de
contrat (update_dataset_structuration) matérialise désormais deux vraies lignes
MedallionDataset/FlowNode, pour qu'elles apparaissent dans Flows comme n'importe quel autre
dataset silver (exactement ce que fait déjà 05_validated/05_quarantaine).

Vérifie, sans passer par le warehouse réel (ni par la route HTTP, qui exigerait une vraie
connexion Postgres pour materialize_unpacked_typed_sync) : la création idempotente des 2 lignes
(medallion_crud.upsert_dataset_internal, même appel que la route), leur rattachement au canvas
silver par défaut, l'exclusion de la boucle générique de dbt_project.generate_project_files (pas
de double `{{ config(...) }}`), et — en mode flows — l'absence de double injection entre le
canvas bronze (dag_render._structuration_model_names) et la résolution normale par canvas du
nouveau canvas silver.

Pas de pytest dans ce dépôt (voir requirements.txt) — script autonome, même patron `check()` que
test_run_scope_flows_prefix.py.

Usage : .venv/Scripts/python.exe tests/test_structuration_real_datasets.py   (depuis backend/)
"""
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import yaml  # noqa: E402

from app.api.routes.medallion import create_project  # noqa: E402
from app.core.security import encrypt_secret  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.airflow_instance import AirflowInstance, AirflowInstanceOrigin  # noqa: E402
from app.models.data_source import DataSource, DataSourceOrigin, DataSourceType  # noqa: E402
from app.models.flow import Flow, FlowEdge, FlowNode, FlowNodeKind, FlowScope, ProjectConnection, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionDataset, MedallionLayer, Materialization, OrchestrationMode, TransformType  # noqa: E402
from app.models.payload_structuration import PayloadStructuration  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.schemas.medallion import DatasetCreate, ProjectCreate  # noqa: E402
from app.services import dag_render, dbt_project, flow_crud, medallion_crud, payload_structure  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status_ = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status_}] {name}" + (f" — {detail}" if detail and not cond else ""))


class _NoopBackgroundTasks:
    def add_task(self, *args, **kwargs):
        pass


suffix = uuid.uuid4().hex[:8]
db = SessionLocal()

try:
    user = User(name="Erasmus Reorg Test", email=f"m21-struct-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    pg_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="dp", username="dp", secret_encrypted=encrypt_secret("pw"))
    minio_src = DataSource(name=f"minio-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="dp", secret_encrypted=encrypt_secret("pw"))
    db.add_all([pg_src, minio_src])
    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="dp", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    project = create_project(
        ProjectCreate(name=f"Struct {suffix}", object_store_source_id=minio_src.id, warehouse_source_id=pg_src.id, airflow_instance_id=airflow_instance.id, dbt_project_name=f"struct_{suffix}"),
        _NoopBackgroundTasks(), db, user,
    )
    check("setup: projet bootstrapé en 'legacy'", project.orchestration_mode == OrchestrationMode.legacy)

    layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).order_by(ProjectLayer.position).all()
    bronze_layer, silver_layer, gold_layer = layers
    child_flows = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.child).all()
    bronze_child = next(f for f in child_flows if f.layer_id == bronze_layer.id)
    silver_child = next(f for f in child_flows if f.layer_id == silver_layer.id)
    bronze_layer_master = db.query(Flow).filter(Flow.project_id == project.id, Flow.scope == FlowScope.layer_master, Flow.layer_id == bronze_layer.id).first()

    bronze_name = f"bronze_payload_{suffix}"
    bronze = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.bronze, name=bronze_name, source_id=pg_src.id, source_object="public.payload_tbl", load_mode="full", flow_id=bronze_child.id,
    ))
    db.commit()

    column_mapping = [
        {"source_name": "id", "target_name": "id", "target_type": "integer", "include": True, "nullable": False, "is_primary_key": True},
        {"source_name": "label", "target_name": "label", "target_type": "text", "include": True, "nullable": True, "is_primary_key": False},
    ]
    struct_row = PayloadStructuration(dataset_id=bronze.id, column_mapping=column_mapping, contract_hash=payload_structure.canonical_contract(column_mapping), updated_by=user.id)
    db.add(struct_row)
    db.commit()

    # --- 1. Même séquence que update_dataset_structuration (sans toucher au warehouse réel) ---
    rendered = payload_structure.render_unpacked_typed_models(column_mapping, bronze.name)
    unpacked = medallion_crud.upsert_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.silver, name=f"01_unpacked_{bronze.name}",
        dbt_model_name=f"01_unpacked_{bronze.name}", materialization=Materialization.table,
        transform_type=TransformType.dbt, sql=rendered["unpacked_sql"], upstream_dataset_ids=[bronze.id],
    ))
    typed = medallion_crud.upsert_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.silver, name=f"02_typed_{bronze.name}",
        dbt_model_name=f"02_typed_{bronze.name}", materialization=Materialization.table,
        transform_type=TransformType.dbt, sql=rendered["typed_sql"], upstream_dataset_ids=[unpacked.id],
    ))
    db.commit()

    check("creation: 01_unpacked a bien été créé en silver", unpacked.layer == MedallionLayer.silver and unpacked.name == f"01_unpacked_{bronze.name}")
    check("creation: 02_typed a bien été créé en silver", typed.layer == MedallionLayer.silver and typed.name == f"02_typed_{bronze.name}")
    check("creation: 01_unpacked amont = bronze", unpacked.upstream_dataset_ids == [bronze.id])
    check("creation: 02_typed amont = 01_unpacked (vrai id)", typed.upstream_dataset_ids == [unpacked.id])
    check("creation: 01_unpacked rattaché au canvas silver par défaut", unpacked.flow_id == silver_child.id, unpacked.flow_id)
    check("creation: 02_typed rattaché au canvas silver par défaut", typed.flow_id == silver_child.id, typed.flow_id)
    unpacked_node = db.query(FlowNode).filter(FlowNode.dataset_id == unpacked.id, FlowNode.is_ghost.is_(False)).first()
    typed_node = db.query(FlowNode).filter(FlowNode.dataset_id == typed.id, FlowNode.is_ghost.is_(False)).first()
    check("creation: FlowNode réel pour 01_unpacked", unpacked_node is not None)
    check("creation: FlowNode réel pour 02_typed", typed_node is not None)
    db.refresh(project)
    check("creation: le projet reste 'legacy' (aucune route de groupe n'appelle flag_structural_change)", project.orchestration_mode == OrchestrationMode.legacy)

    # --- 2. Resave idempotent (même contrat resauvegardé) : mêmes ids, sql mis à jour ---
    rendered2 = payload_structure.render_unpacked_typed_models(column_mapping, bronze.name)
    unpacked2 = medallion_crud.upsert_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.silver, name=f"01_unpacked_{bronze.name}",
        dbt_model_name=f"01_unpacked_{bronze.name}", materialization=Materialization.table,
        transform_type=TransformType.dbt, sql=rendered2["unpacked_sql"], upstream_dataset_ids=[bronze.id],
    ))
    typed2 = medallion_crud.upsert_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.silver, name=f"02_typed_{bronze.name}",
        dbt_model_name=f"02_typed_{bronze.name}", materialization=Materialization.table,
        transform_type=TransformType.dbt, sql=rendered2["typed_sql"], upstream_dataset_ids=[unpacked2.id],
    ))
    db.commit()
    check("resave: même id pour 01_unpacked (pas de doublon)", unpacked2.id == unpacked.id)
    check("resave: même id pour 02_typed (pas de doublon)", typed2.id == typed.id)
    check("resave: un seul FlowNode réel pour 01_unpacked", db.query(FlowNode).filter(FlowNode.dataset_id == unpacked.id, FlowNode.is_ghost.is_(False)).count() == 1)

    # --- 3. payload_structure.structuration_model_names ---
    all_ds = db.query(MedallionDataset).filter(MedallionDataset.project_id == project.id).all()
    shadow_names = payload_structure.structuration_model_names(db, all_ds)
    check("structuration_model_names: contient les deux noms", shadow_names == {f"01_unpacked_{bronze.name}", f"02_typed_{bronze.name}"}, shadow_names)

    # --- 4. dbt_project.generate_project_files : pas de double config(), pas dans schema.yml ---
    files = dbt_project.generate_project_files(db, project, all_ds, warehouse=None, structurations={bronze.id: struct_row}, for_export=True)
    unpacked_path = f"models/silver/01_unpacked_{bronze.name}.sql"
    typed_path = f"models/silver/02_typed_{bronze.name}.sql"
    check("generate_project_files: fichier 01_unpacked présent", unpacked_path in files)
    check("generate_project_files: fichier 02_typed présent", typed_path in files)
    if unpacked_path in files:
        check("generate_project_files: 01_unpacked = contenu du contrat (pas de double config())", files[unpacked_path] == rendered2["unpacked_sql"] and files[unpacked_path].count("{{ config(") == 1)
    if typed_path in files:
        check("generate_project_files: 02_typed = contenu du contrat (pas de double config())", files[typed_path] == rendered2["typed_sql"] and files[typed_path].count("{{ config(") == 1)
    schema_yml = yaml.safe_load(files.get("models/silver/schema.yml", "models: []"))
    schema_model_names = {m["name"] for m in schema_yml.get("models", [])}
    check("generate_project_files: schema.yml n'énumère PAS 01_unpacked/02_typed", not ({f"01_unpacked_{bronze.name}", f"02_typed_{bronze.name}"} & schema_model_names), schema_model_names)

    # --- 5. Bascule en 'flows' (second canvas bronze câblé, comme test_run_scope_flows_prefix.py)
    #        : les 2 modèles doivent ressortir dans le canvas SILVER, pas réinjectés sous bronze.
    second_bronze_canvas = flow_crud.create_flow(db, project_id=project.id, domain_id=None, layer_id=bronze_layer.id, scope=FlowScope.child, name="Bronze Import 2")
    flow_crud.add_node(db, bronze_layer_master, kind=FlowNodeKind.FLOW, ref_flow_id=second_bronze_canvas.id)
    db.commit()
    db.refresh(project)
    check("setup flows: le projet est bien basculé en 'flows'", project.orchestration_mode == OrchestrationMode.flows)

    dag_text = dag_render.render_dag_flows(db, project, all_ds, minio_src)
    check("render_dag_flows: 01_unpacked présent dans le DAG rendu", f'"01_unpacked_{bronze.name}"' in dag_text)
    check("render_dag_flows: 02_typed présent dans le DAG rendu", f'"02_typed_{bronze.name}"' in dag_text)
    # Preuve qu'il n'est pas sélectionné deux fois (une fois par le canvas BRONZE via
    # _structuration_model_names, une fois par le canvas SILVER via dbt_models) : une seule
    # occurrence du littéral JSON de chaque modèle dans tout le DAG rendu.
    check("render_dag_flows: pas de double sélection de 01_unpacked (bronze ET silver)", dag_text.count(f'"01_unpacked_{bronze.name}"') == 1, dag_text.count(f'"01_unpacked_{bronze.name}"'))
    check("render_dag_flows: pas de double sélection de 02_typed (bronze ET silver)", dag_text.count(f'"02_typed_{bronze.name}"') == 1, dag_text.count(f'"02_typed_{bronze.name}"'))

finally:
    db.rollback()
    project_ids = [row.id for row in db.query(__import__("app.models.medallion", fromlist=["MedallionProject"]).MedallionProject.id).filter(
        __import__("app.models.medallion", fromlist=["MedallionProject"]).MedallionProject.name.like(f"%{suffix}%")
    ).all()]
    db.query(PayloadStructuration).filter(PayloadStructuration.dataset_id.in_(db.query(MedallionDataset.id).filter(MedallionDataset.project_id.in_(project_ids)))).delete(synchronize_session=False)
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
