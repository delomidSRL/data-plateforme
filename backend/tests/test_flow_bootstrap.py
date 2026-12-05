"""Module 21 — correctif pré-recette, point 1 : bootstrap automatique de la structure de flux
pour tout nouveau projet (app/services/flow_bootstrap.py), et rattachement de tout dataset créé
par les routes existantes à un canvas (app/services/medallion_crud.py).

Pas de pytest dans ce dépôt (voir requirements.txt) — script autonome, même patron `check()` que
test_flow_graph.py/test_medallion_flows_api.py. Appelle le VRAI `routes.medallion.create_project`
(pas un stand-in) pour que le bootstrap soit réellement exercé — `_NoopBackgroundTasks` empêche
seulement le scaffold dbt/DAG en tâche de fond de tourner (réseau/disque, hors périmètre ici).

Usage : .venv/Scripts/python.exe tests/test_flow_bootstrap.py   (depuis backend/)
"""
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402

from app.api.routes.medallion import create_project  # noqa: E402
from app.core.security import encrypt_secret  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.airflow_instance import AirflowInstance, AirflowInstanceOrigin  # noqa: E402
from app.models.data_source import DataSource, DataSourceOrigin, DataSourceType  # noqa: E402
from app.models.flow import Flow, FlowEdge, FlowNode, FlowNodeKind, FlowScope, ProjectConnection, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, OrchestrationMode  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.schemas.medallion import DatasetCreate, ProjectCreate  # noqa: E402
from app.schemas.project_portability import ProjectImportCommit  # noqa: E402
from app.services import medallion_crud, project_portability  # noqa: E402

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
    user = User(name="M21 correctif Test", email=f"m21-correctif-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    pg_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="dp", username="dp", secret_encrypted=encrypt_secret("pw"))
    minio_src = DataSource(name=f"minio-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="dp", secret_encrypted=encrypt_secret("pw"))
    pg_src2 = DataSource(name=f"pg2-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg2.invalid", port=5432, database_name="dp2", username="dp", secret_encrypted=encrypt_secret("pw"))
    minio_src2 = DataSource(name=f"minio2-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3-2.invalid", port=9000, database_name=None, username="dp", secret_encrypted=encrypt_secret("pw"))
    db.add_all([pg_src, minio_src, pg_src2, minio_src2])
    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="dp", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    # --- A. bootstrap via le VRAI create_project ---
    project_a = create_project(
        ProjectCreate(name=f"ORS {suffix}", object_store_source_id=minio_src.id, warehouse_source_id=pg_src.id, airflow_instance_id=airflow_instance.id, dbt_project_name=f"ors_{suffix}"),
        _NoopBackgroundTasks(), db, user,
    )

    conns = db.query(ProjectConnection).filter(ProjectConnection.project_id == project_a.id).order_by(ProjectConnection.alias).all()
    check("bootstrap: 2 connexions (OBJECT_STORE, WAREHOUSE)", [c.alias for c in conns] == ["OBJECT_STORE", "WAREHOUSE"], str([c.alias for c in conns]))
    warehouse_conn = next((c for c in conns if c.alias == "WAREHOUSE"), None)
    check("bootstrap: WAREHOUSE -> la source warehouse choisie", warehouse_conn is not None and warehouse_conn.data_source_id == pg_src.id)
    object_store_conn = next((c for c in conns if c.alias == "OBJECT_STORE"), None)
    check("bootstrap: OBJECT_STORE -> la source object store choisie", object_store_conn is not None and object_store_conn.data_source_id == minio_src.id)

    layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == project_a.id).order_by(ProjectLayer.position).all()
    check("bootstrap: 3 couches Bronze/Silver/Gold dans l'ordre", [l.name for l in layers] == ["Bronze", "Silver", "Gold"], str([l.name for l in layers]))
    check("bootstrap: rôles corrects", [l.role for l in layers] == [MedallionLayer.bronze, MedallionLayer.silver, MedallionLayer.gold])
    check("bootstrap: schémas cibles (imports/silver/gold)", [l.target_schema for l in layers] == ["imports", "silver", "gold"], str([l.target_schema for l in layers]))
    check("bootstrap: toutes les couches ciblent la connexion WAREHOUSE", all(l.target_connection_id == warehouse_conn.id for l in layers))
    bronze_layer, silver_layer, gold_layer = layers

    child_flows = db.query(Flow).filter(Flow.project_id == project_a.id, Flow.scope == FlowScope.child).order_by(Flow.id).all()
    check("bootstrap: 3 canvas enfants", len(child_flows) == 3)
    check("bootstrap: 1 canvas enfant par couche", {f.layer_id for f in child_flows} == {bronze_layer.id, silver_layer.id, gold_layer.id})
    bronze_child = next(f for f in child_flows if f.layer_id == bronze_layer.id)
    silver_child = next(f for f in child_flows if f.layer_id == silver_layer.id)
    gold_child = next(f for f in child_flows if f.layer_id == gold_layer.id)

    layer_masters = db.query(Flow).filter(Flow.project_id == project_a.id, Flow.scope == FlowScope.layer_master).all()
    check("bootstrap: 3 Master Flows de couche", len(layer_masters) == 3)
    for lm in layer_masters:
        nodes = db.query(FlowNode).filter(FlowNode.flow_id == lm.id).all()
        expected_child = {bronze_layer.id: bronze_child.id, silver_layer.id: silver_child.id, gold_layer.id: gold_child.id}[lm.layer_id]
        check(f"bootstrap: Master Flow de couche {lm.name} référence son canvas enfant", len(nodes) == 1 and nodes[0].kind == FlowNodeKind.FLOW and nodes[0].ref_flow_id == expected_child)

    project_master = db.query(Flow).filter(Flow.project_id == project_a.id, Flow.scope == FlowScope.project_master).first()
    check("bootstrap: 1 Master Flow projet nommé 'Master Flow'", project_master is not None and project_master.name == "Master Flow")
    pm_nodes = db.query(FlowNode).filter(FlowNode.flow_id == project_master.id).order_by(FlowNode.x).all()
    check("bootstrap: Master Flow projet a 3 nœuds FLOW", len(pm_nodes) == 3 and all(n.kind == FlowNodeKind.FLOW for n in pm_nodes))
    pm_edges = db.query(FlowEdge).filter(FlowEdge.flow_id == project_master.id).all()
    edge_pairs = {(e.from_node_id, e.to_node_id) for e in pm_edges}
    node_by_ref = {n.ref_flow_id: n.id for n in pm_nodes}
    bronze_lm = next(lm for lm in layer_masters if lm.layer_id == bronze_layer.id)
    silver_lm = next(lm for lm in layer_masters if lm.layer_id == silver_layer.id)
    gold_lm = next(lm for lm in layer_masters if lm.layer_id == gold_layer.id)
    check(
        "bootstrap: Master Flow projet Bronze -> Silver -> Gold",
        edge_pairs == {(node_by_ref[bronze_lm.id], node_by_ref[silver_lm.id]), (node_by_ref[silver_lm.id], node_by_ref[gold_lm.id])},
    )

    db.refresh(project_a)
    check("bootstrap: orchestration_mode reste 'legacy'", project_a.orchestration_mode == OrchestrationMode.legacy)
    check("bootstrap: has_pending_changes reste False", project_a.has_pending_changes is False)

    # --- B. un dataset créé par la route existante est rattaché à son canvas ---
    bronze_ds = medallion_crud.create_dataset_internal(db, project_a, DatasetCreate(
        layer=MedallionLayer.bronze, name=f"bronze_{suffix}", source_id=pg_src.id, source_object="public.bronze_x", load_mode="full",
    ))
    db.flush()
    check("dataset bronze: layer_id = couche Bronze", bronze_ds.layer_id == bronze_layer.id)
    check("dataset bronze: flow_id = canvas Bronze par défaut", bronze_ds.flow_id == bronze_child.id)
    bronze_node = db.query(FlowNode).filter(FlowNode.flow_id == bronze_child.id, FlowNode.dataset_id == bronze_ds.id).first()
    check("dataset bronze: FlowNode propriétaire créé dans le bon canvas", bronze_node is not None and bronze_node.is_ghost is False)

    silver_ds = medallion_crud.create_dataset_internal(db, project_a, DatasetCreate(
        layer=MedallionLayer.silver, name=f"silver_{suffix}", dbt_model_name=f"silver_{suffix}", sql="select 1", upstream_dataset_ids=[],
    ))
    db.flush()
    check("dataset silver: rattaché à la couche Silver (distincte de Bronze)", silver_ds.layer_id == silver_layer.id and silver_ds.flow_id == silver_child.id)

    # --- C. upsert_dataset_internal (ré-exécution Module 13) ne doit jamais désattacher ---
    before_flow_id, before_layer_id = bronze_ds.flow_id, bronze_ds.layer_id
    medallion_crud.upsert_dataset_internal(db, project_a, DatasetCreate(
        layer=MedallionLayer.bronze, name=f"bronze_{suffix}", source_id=pg_src.id, source_object="public.bronze_x_v2", load_mode="full",
    ))
    db.flush()
    db.refresh(bronze_ds)
    check("upsert: flow_id/layer_id inchangés après ré-exécution", bronze_ds.flow_id == before_flow_id and bronze_ds.layer_id == before_layer_id)
    check("upsert: le champ réellement modifié l'a bien été (source_object)", bronze_ds.source_object == "public.bronze_x_v2")

    # --- D. couche sans aucun canvas (créée à la main, cf. medallion_layers.create_layer) :
    #        un canvas par défaut lui est créé à la volée ---
    lone_project = create_project(
        ProjectCreate(name=f"Lone {suffix}", object_store_source_id=minio_src.id, warehouse_source_id=pg_src.id, airflow_instance_id=airflow_instance.id, dbt_project_name=f"lone_{suffix}"),
        _NoopBackgroundTasks(), db, user,
    )
    # Supprime le canvas enfant Gold que le bootstrap a créé (et le Master Flow projet + le
    # Master Flow de couche qui le référencent en chaîne, sinon la FK ref_flow_id bloque la
    # suppression) pour simuler une couche sans canvas.
    lone_gold_layer = db.query(ProjectLayer).filter(ProjectLayer.project_id == lone_project.id, ProjectLayer.role == MedallionLayer.gold).first()
    db.query(Flow).filter(Flow.project_id == lone_project.id, Flow.scope == FlowScope.project_master).delete(synchronize_session=False)
    db.query(Flow).filter(Flow.layer_id == lone_gold_layer.id, Flow.scope == FlowScope.layer_master).delete(synchronize_session=False)
    db.query(Flow).filter(Flow.layer_id == lone_gold_layer.id, Flow.scope == FlowScope.child).delete(synchronize_session=False)
    db.flush()
    check("D setup: la couche Gold n'a plus de canvas enfant", db.query(Flow).filter(Flow.layer_id == lone_gold_layer.id, Flow.scope == FlowScope.child).count() == 0)

    gold_ds = medallion_crud.create_dataset_internal(db, lone_project, DatasetCreate(
        layer=MedallionLayer.gold, name=f"gold_{suffix}", dbt_model_name=f"gold_{suffix}", sql="select 1", upstream_dataset_ids=[],
    ))
    db.flush()
    lazy_canvas = db.get(Flow, gold_ds.flow_id) if gold_ds.flow_id else None
    check("D: un canvas est créé à la volée, nommé comme la couche", lazy_canvas is not None and lazy_canvas.name == lone_gold_layer.name and lazy_canvas.scope == FlowScope.child)

    # --- E. flow_id explicite (« canvas actif ») : rôle incompatible rejeté, bon canvas honoré ---
    try:
        medallion_crud.create_dataset_internal(db, project_a, DatasetCreate(
            layer=MedallionLayer.bronze, name=f"bronze_bad_{suffix}", source_id=pg_src.id, source_object="public.bad", load_mode="full",
            flow_id=silver_child.id,
        ))
        check("E: flow_id de la mauvaise couche rejeté (422)", False, "aucune exception levée")
    except HTTPException as exc:
        check("E: flow_id de la mauvaise couche rejeté (422)", exc.status_code == 422)

    second_bronze_canvas = Flow(project_id=project_a.id, layer_id=bronze_layer.id, scope=FlowScope.child, name="Bronze (2)")
    db.add(second_bronze_canvas)
    db.flush()
    bronze_ds_2 = medallion_crud.create_dataset_internal(db, project_a, DatasetCreate(
        layer=MedallionLayer.bronze, name=f"bronze2_{suffix}", source_id=pg_src.id, source_object="public.bronze_y", load_mode="full",
        flow_id=second_bronze_canvas.id,
    ))
    db.flush()
    check("E: flow_id explicite honoré (pas le canvas par défaut)", bronze_ds_2.flow_id == second_bronze_canvas.id and bronze_ds_2.flow_id != bronze_child.id)

    # --- F. import complet (commit_import) avec le VRAI create_project : pas de collision entre
    #        le bootstrap du nouveau projet et les couches/connexions/flux du bundle importé ---
    # Projet source dédié, sans aucun dataset (un dataset bronze dans le bundle exigerait un
    # vrai FileImport déjà importé sur le déploiement cible pour satisfaire le précondition
    # existant de _materialize_bundle_datasets — hors sujet ici, ce que ce test-ci vérifie est
    # uniquement l'absence de collision structurelle bootstrap/bundle sur couches+connexions+flux).
    project_f = create_project(
        ProjectCreate(name=f"ORS F {suffix}", object_store_source_id=minio_src.id, warehouse_source_id=pg_src.id, airflow_instance_id=airflow_instance.id, dbt_project_name=f"ors_f_{suffix}"),
        _NoopBackgroundTasks(), db, user,
    )
    f_bronze_layer = db.query(ProjectLayer).filter(ProjectLayer.project_id == project_f.id, ProjectLayer.role == MedallionLayer.bronze).first()
    f_bronze_layer.target_schema = "custom_imports_schema"
    db.commit()
    bundle = project_portability.build_export_bundle(db, project_f)
    check("F setup: le bundle exporté porte bien les couches/connexions du projet source", len(bundle.layers) == 3 and len(bundle.connections) == 2)

    try:
        imported_project = project_portability.commit_import(
            db,
            ProjectImportCommit(
                bundle=bundle, project_name=f"ORS Import {suffix}", dbt_project_name=f"ors_import_{suffix}",
                object_store_source_id=minio_src2.id, warehouse_source_id=pg_src2.id, airflow_instance_id=airflow_instance.id,
                # "Reconnexion guidée des alias" (étape 10) : un import réel laisse l'utilisateur
                # mapper CHAQUE alias du bundle, WAREHOUSE/OBJECT_STORE compris, vers une source
                # du déploiement cible — jamais dérivé implicitement de warehouse_source_id ici.
                connection_mapping={"WAREHOUSE": pg_src2.id, "OBJECT_STORE": minio_src2.id},
            ),
            create_project, user, _NoopBackgroundTasks(),
        )
        check("F: commit_import avec le vrai create_project ne lève pas (pas de collision bootstrap/bundle)", True)
    except Exception as exc:  # noqa: BLE001 — on veut voir n'importe quelle casse ici, pas seulement HTTPException
        check("F: commit_import avec le vrai create_project ne lève pas (pas de collision bootstrap/bundle)", False, f"{type(exc).__name__}: {exc}")
        imported_project = None

    if imported_project is not None:
        imported_layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == imported_project.id).all()
        check("F: exactement 3 couches dans le projet importé (pas de doublon bootstrap+bundle)", len(imported_layers) == 3, str([l.name for l in imported_layers]))
        imported_bronze = next((l for l in imported_layers if l.name == "Bronze"), None)
        check("F: la couche Bronze importée porte bien la valeur du BUNDLE, pas le défaut du bootstrap", imported_bronze is not None and imported_bronze.target_schema == "custom_imports_schema")
        imported_pm = db.query(Flow).filter(Flow.project_id == imported_project.id, Flow.scope == FlowScope.project_master).all()
        check("F: un seul Master Flow projet dans le projet importé (index unique respecté)", len(imported_pm) == 1)

finally:
    # create_project/commit_import commit internally (real code paths, deliberately exercised
    # as-is) — a bare rollback here would NOT undo them, same reason test_project_portability_
    # flows.py cleans up explicitly instead of relying on rollback.
    db.rollback()
    project_ids = [row.id for row in db.query(MedallionProject.id).filter(MedallionProject.name.like(f"%{suffix}%")).all()]
    db.query(FlowEdge).filter(FlowEdge.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(project_ids)))).delete(synchronize_session=False)
    db.query(FlowNode).filter(FlowNode.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(project_ids)))).delete(synchronize_session=False)
    db.query(Flow).filter(Flow.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(MedallionDataset).filter(MedallionDataset.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(ProjectLayer).filter(ProjectLayer.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(ProjectConnection).filter(ProjectConnection.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(ProjectEnvironmentBinding).filter(ProjectEnvironmentBinding.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(MedallionProject).filter(MedallionProject.id.in_(project_ids)).delete(synchronize_session=False)
    db.query(DataSource).filter(DataSource.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(AirflowInstance).filter(AirflowInstance.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(User).filter(User.email.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.commit()
    db.close()

print()
if failures:
    print(f"{len(failures)} échec(s) : " + ", ".join(failures))
    sys.exit(1)
print("Tous les contrôles sont passés.")
