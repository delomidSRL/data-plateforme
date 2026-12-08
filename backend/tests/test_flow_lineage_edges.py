"""Extension M21 — auto-génération des arêtes de canvas depuis la vraie lignée
(`flow_crud.sync_lineage_edges_for_flow`, câblée dans `medallion_crud._attach_dataset_to_canvas`)
+ la route de resynchronisation à la demande `POST /{pid}/sync-lineage-edges`
(`medallion_flows.py`), qui répare les canvas déjà existants (ex. tout projet migré par
`a7c4e9b21d35`, qui a posé des `FlowNode` par dataset sans jamais créer d'arête).

Garde-fou critique testé ici : ces deux chemins ne doivent JAMAIS appeler
`flow_crud.flag_structural_change` (basculer `orchestration_mode` 'legacy'->'flows' à l'insu de
l'utilisateur sur un simple ajout de dataset serait une régression silencieuse sur quasiment tous
les projets existants).

Pas de pytest dans ce dépôt (voir requirements.txt) — script autonome, même patron `check()` que
test_flow_bootstrap.py/test_flow_folders.py.

Usage : .venv/Scripts/python.exe tests/test_flow_lineage_edges.py   (depuis backend/)
"""
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.api.routes.medallion import create_project  # noqa: E402
from app.core.security import create_access_token, encrypt_secret  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.airflow_instance import AirflowInstance, AirflowInstanceOrigin  # noqa: E402
from app.models.data_source import DataSource, DataSourceOrigin, DataSourceType  # noqa: E402
from app.models.flow import Flow, FlowEdge, FlowNode, FlowNodeKind, FlowScope, ProjectConnection, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, OrchestrationMode  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.schemas.medallion import DatasetCreate, ProjectCreate  # noqa: E402
from app.services import flow_crud, medallion_crud  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status_ = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status_}] {name}" + (f" — {detail}" if detail and not cond else ""))


class _NoopBackgroundTasks:
    def add_task(self, *args, **kwargs):
        pass


def edge_pairs(db, flow_id):
    return {(e.from_node_id, e.to_node_id) for e in db.query(FlowEdge).filter(FlowEdge.flow_id == flow_id).all()}


def node_id_for(db, flow_id, dataset_id):
    node = db.query(FlowNode).filter(FlowNode.flow_id == flow_id, FlowNode.dataset_id == dataset_id, FlowNode.is_ghost.is_(False)).first()
    return node.id if node else None


suffix = uuid.uuid4().hex[:8]
db = SessionLocal()
client = TestClient(app)

try:
    user = User(name="Lineage Edges Test", email=f"lineage-edges-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    pg_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="dp", username="dp", secret_encrypted=encrypt_secret("pw"))
    minio_src = DataSource(name=f"minio-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="dp", secret_encrypted=encrypt_secret("pw"))
    db.add_all([pg_src, minio_src])
    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="dp", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    project = create_project(
        ProjectCreate(name=f"Lineage {suffix}", object_store_source_id=minio_src.id, warehouse_source_id=pg_src.id, airflow_instance_id=airflow_instance.id, dbt_project_name=f"lin_{suffix}"),
        _NoopBackgroundTasks(), db, user,
    )
    db.flush()
    layers = db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id).order_by(ProjectLayer.position).all()
    bronze_layer, silver_layer, gold_layer = layers
    bronze_child = db.query(Flow).filter(Flow.project_id == project.id, Flow.layer_id == bronze_layer.id, Flow.scope == FlowScope.child).first()
    silver_child = db.query(Flow).filter(Flow.project_id == project.id, Flow.layer_id == silver_layer.id, Flow.scope == FlowScope.child).first()
    gold_child = db.query(Flow).filter(Flow.project_id == project.id, Flow.layer_id == gold_layer.id, Flow.scope == FlowScope.child).first()

    # --- A. deux datasets dans le MÊME canvas (silver -> silver) : arête auto-créée ---
    ds_a = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.bronze, name=f"bronze_{suffix}", source_id=pg_src.id, source_object="public.a", load_mode="full",
    ))
    db.flush()
    ds_b = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.silver, name=f"silver_b_{suffix}", dbt_model_name=f"silver_b_{suffix}", sql="select 1", upstream_dataset_ids=[],
    ))
    db.flush()
    ds_c = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.silver, name=f"silver_c_{suffix}", dbt_model_name=f"silver_c_{suffix}", sql="select 1", upstream_dataset_ids=[ds_b.id],
    ))
    db.flush()
    node_b, node_c = node_id_for(db, silver_child.id, ds_b.id), node_id_for(db, silver_child.id, ds_c.id)
    check("A: B->C auto-créée (même canvas silver)", (node_b, node_c) in edge_pairs(db, silver_child.id))

    # --- B. amont réel dans un AUTRE canvas (bronze A -> silver, A hors du canvas silver) :
    #        aucune arête créée, silencieusement ignoré ---
    ds_d = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.silver, name=f"silver_d_{suffix}", dbt_model_name=f"silver_d_{suffix}", sql="select 1", upstream_dataset_ids=[ds_a.id, ds_c.id],
    ))
    db.flush()
    node_a, node_d = node_id_for(db, bronze_child.id, ds_a.id), node_id_for(db, silver_child.id, ds_d.id)
    check("B: aucune arête créée vers un nœud d'un AUTRE canvas (A bronze -> D silver)", (node_a, node_d) not in edge_pairs(db, silver_child.id))
    node_c2 = node_id_for(db, silver_child.id, ds_c.id)
    check("B: l'arête C->D (même canvas) est bien créée, elle", (node_c2, node_d) in edge_pairs(db, silver_child.id))

    # --- C. nœud fantôme : jamais utilisé comme extrémité d'arête, même dataset_id, même canvas ---
    ghost = FlowNode(flow_id=gold_child.id, kind=FlowNodeKind.DATASET, dataset_id=ds_b.id, is_ghost=True)
    db.add(ghost)
    db.flush()
    ds_f = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.gold, name=f"gold_f_{suffix}", dbt_model_name=f"gold_f_{suffix}", sql="select 1", upstream_dataset_ids=[ds_b.id],
    ))
    db.flush()
    node_f = node_id_for(db, gold_child.id, ds_f.id)
    check("C: aucune arête depuis un nœud fantôme (ghost.id exclu)", (ghost.id, node_f) not in edge_pairs(db, gold_child.id))

    # --- D. orchestration_mode jamais basculé par l'auto-génération ---
    db.refresh(project)
    check("D: orchestration_mode reste 'legacy' après tous les attache ci-dessus", project.orchestration_mode == OrchestrationMode.legacy)

    # --- E. gap "legacy" simulé (nœud posé à la main, comme le ferait un vieux backfill de
    #        migration, sans jamais passer par _attach_dataset_to_canvas) + route de réparation ---
    ds_e = medallion_crud.create_dataset_internal(db, project, DatasetCreate(
        layer=MedallionLayer.silver, name=f"silver_e_{suffix}", dbt_model_name=f"silver_e_{suffix}", sql="select 1", upstream_dataset_ids=[ds_d.id],
    ), attach_to_canvas=False)
    db.flush()
    ds_e.layer_id, ds_e.flow_id = silver_layer.id, silver_child.id
    db.add(FlowNode(flow_id=silver_child.id, kind=FlowNodeKind.DATASET, dataset_id=ds_e.id, is_ghost=False))
    db.commit()
    node_d2, node_e = node_id_for(db, silver_child.id, ds_d.id), node_id_for(db, silver_child.id, ds_e.id)
    check("E setup: D->E n'existe pas encore (nœud posé à la main, sans auto-wire)", (node_d2, node_e) not in edge_pairs(db, silver_child.id))

    token = create_access_token(str(user.id), user.role.value)
    headers = {"Authorization": f"Bearer {token}"}
    r = client.post(f"/api/medallion/projects/{project.id}/sync-lineage-edges", headers=headers)
    check("E: POST /sync-lineage-edges -> 200", r.status_code == 200, r.text)
    body = r.json() if r.status_code == 200 else {}
    check("E: au moins une arête créée (D->E)", body.get("edges_created", 0) >= 1, str(body))
    check("E: 3 canvas enfants synchronisés", body.get("canvases_synced") == 3, str(body))
    db.expire_all()
    check("E: l'arête D->E existe bien après resynchronisation", (node_d2, node_e) in edge_pairs(db, silver_child.id))

    db.refresh(project)
    check("E: orchestration_mode reste 'legacy' après la resynchronisation", project.orchestration_mode == OrchestrationMode.legacy)

    # --- F. idempotence : un second appel ne crée plus rien ---
    r2 = client.post(f"/api/medallion/projects/{project.id}/sync-lineage-edges", headers=headers)
    check("F: second appel -> 200", r2.status_code == 200, r2.text)
    check("F: second appel n'ajoute aucune arête (idempotent)", r2.json().get("edges_created") == 0, r2.text)

finally:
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
