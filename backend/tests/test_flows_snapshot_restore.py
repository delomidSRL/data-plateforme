"""Module 21 étape 10 — flows_snapshot (capture) et _reconcile_flows (restauration).

Teste les deux fonctions de service directement (même esprit que test_domain_resume.py :
pas de TestClient, pas de SSH/Airflow réel — version_restore.restore() au complet redéploie
sur un vrai Airflow, hors de portée d'un script automatisé, cf. module-21...md §Vérification).
On exerce donc _serialize_layers_and_flows et _reconcile_flows isolément : capture une
structure réelle (couche/flux/nœuds/arêtes/param), la mute en base (update, suppression,
ajout d'un élément hors-snapshot), restaure, et vérifie que la structure revient à l'état
capturé — par nom, comme _reconcile_datasets le fait déjà pour les datasets.

Usage : .venv/Scripts/python.exe tests/test_flows_snapshot_restore.py   (depuis backend/)
"""
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.security import encrypt_secret  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.data_source import DataSource, DataSourceOrigin, DataSourceType  # noqa: E402
from app.models.flow import (  # noqa: E402
    Flow,
    FlowEdge,
    FlowEdgeCondition,
    FlowNode,
    FlowNodeKind,
    FlowParam,
    FlowParamType,
    FlowScope,
    ProjectConnection,
    ProjectConnectionKind,
    ProjectLayer,
)
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.services.version_restore import _reconcile_flows  # noqa: E402
from app.services.version_snapshot import _serialize_layers_and_flows  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not cond else ""))


suffix = uuid.uuid4().hex[:8]
db = SessionLocal()

try:
    user = User(name="M21 Étape 10 Test", email=f"m21-etape10-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    db.flush()

    warehouse_src = DataSource(name=f"wh-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="x", username="x", secret_encrypted=encrypt_secret("pw"))
    db.add(warehouse_src)
    db.flush()

    project = MedallionProject(name=f"Proj10 {suffix}", owner_id=user.id, dbt_project_name=f"proj10_{suffix}", has_pending_changes=False)
    db.add(project)
    db.flush()

    connection = ProjectConnection(project_id=project.id, alias="wh", kind=ProjectConnectionKind.warehouse, data_source_id=warehouse_src.id)
    db.add(connection)
    db.flush()

    layer = ProjectLayer(project_id=project.id, name="Bronze X", role=MedallionLayer.bronze, position=0, target_connection_id=connection.id, target_schema="raw", target_prefix=None)
    db.add(layer)
    db.flush()

    ds1 = MedallionDataset(project_id=project.id, layer=MedallionLayer.bronze, name=f"ds1_{suffix}", source_id=warehouse_src.id, source_object="raw.t1", layer_id=layer.id)
    ds2 = MedallionDataset(project_id=project.id, layer=MedallionLayer.bronze, name=f"ds2_{suffix}", source_id=warehouse_src.id, source_object="raw.t2", layer_id=layer.id)
    db.add_all([ds1, ds2])
    db.flush()

    flow = Flow(project_id=project.id, scope=FlowScope.child, name="canvas1", layer_id=layer.id, description="desc d'origine")
    db.add(flow)
    db.flush()

    node1 = FlowNode(flow_id=flow.id, kind=FlowNodeKind.DATASET, dataset_id=ds1.id, is_ghost=False, x=10.0, y=20.0)
    node2 = FlowNode(flow_id=flow.id, kind=FlowNodeKind.DATASET, dataset_id=ds2.id, is_ghost=False, x=30.0, y=40.0)
    db.add_all([node1, node2])
    db.flush()

    edge = FlowEdge(flow_id=flow.id, from_node_id=node1.id, to_node_id=node2.id, condition=FlowEdgeCondition.on_success)
    param = FlowParam(flow_id=flow.id, name="p1", type=FlowParamType.string, default="v1", required=True)
    db.add_all([edge, param])
    db.commit()

    original_layer_id = layer.id
    original_flow_id = flow.id

    # --- Capture ---
    snapshot = _serialize_layers_and_flows(db, project, [ds1, ds2])
    check("snapshot: 1 couche", len(snapshot["layers"]) == 1, str(snapshot["layers"]))
    check("snapshot: 1 flux", len(snapshot["flows"]) == 1, str(snapshot["flows"]))
    check("snapshot: 2 nœuds", len(snapshot["nodes"]) == 2, str(snapshot["nodes"]))
    check("snapshot: 1 arête", len(snapshot["edges"]) == 1, str(snapshot["edges"]))
    check("snapshot: 1 paramètre", len(snapshot["params"]) == 1, str(snapshot["params"]))
    check("snapshot: alias de connexion résolu", snapshot["layers"][0]["connection_alias"] == "wh", str(snapshot["layers"][0]))

    # --- Mutation en base : update en place (rôle/position/description), suppression d'un
    # nœud+son arête+son paramètre, et ajout d'éléments hors-snapshot (doivent disparaître) ---
    layer.target_schema = "raw_muté"
    flow.description = "desc mutée"
    db.delete(param)
    db.delete(edge)
    db.delete(node2)
    db.flush()

    stray_layer = ProjectLayer(project_id=project.id, name="Couche fantôme", role=MedallionLayer.silver, position=1, target_connection_id=connection.id)
    db.add(stray_layer)
    db.flush()
    stray_flow = Flow(project_id=project.id, scope=FlowScope.child, name="canvas fantôme")
    db.add(stray_flow)
    db.commit()

    # --- Restauration ---
    live_datasets_by_name = {ds1.name: ds1, ds2.name: ds2}
    _reconcile_flows(db, project, snapshot, live_datasets_by_name)
    db.commit()

    restored_layer = db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id, ProjectLayer.name == "Bronze X").one_or_none()
    check("restore: couche retrouvée par nom (id conservé)", restored_layer is not None and restored_layer.id == original_layer_id)
    check("restore: target_schema revenu à l'état capturé", restored_layer is not None and restored_layer.target_schema == "raw")
    check("restore: couche fantôme supprimée", db.query(ProjectLayer).filter(ProjectLayer.project_id == project.id, ProjectLayer.name == "Couche fantôme").one_or_none() is None)

    restored_flow = db.query(Flow).filter(Flow.project_id == project.id, Flow.name == "canvas1").one_or_none()
    check("restore: flux retrouvé par nom (id conservé)", restored_flow is not None and restored_flow.id == original_flow_id)
    check("restore: description revenue à l'état capturé", restored_flow is not None and restored_flow.description == "desc d'origine")
    check("restore: flux fantôme supprimé", db.query(Flow).filter(Flow.project_id == project.id, Flow.name == "canvas fantôme").one_or_none() is None)

    restored_nodes = db.query(FlowNode).filter(FlowNode.flow_id == restored_flow.id).all() if restored_flow else []
    check("restore: 2 nœuds recréés", len(restored_nodes) == 2, str(len(restored_nodes)))
    restored_dataset_ids = {n.dataset_id for n in restored_nodes}
    check("restore: nœuds pointent vers ds1/ds2", restored_dataset_ids == {ds1.id, ds2.id}, str(restored_dataset_ids))

    restored_edges = db.query(FlowEdge).filter(FlowEdge.flow_id == restored_flow.id).all() if restored_flow else []
    check("restore: 1 arête recréée", len(restored_edges) == 1, str(len(restored_edges)))

    restored_params = db.query(FlowParam).filter(FlowParam.flow_id == restored_flow.id).all() if restored_flow else []
    check("restore: 1 paramètre recréé", len(restored_params) == 1 and restored_params[0].name == "p1")

    # --- Compat anciennes versions : flows_snapshot=None (vieille version) ne doit rien casser ---
    # (vérifié par construction côté restore() — gating "if target_version.flows_snapshot is not
    # None" — pas re-testable ici sans le pipeline SSH/Airflow complet.)

finally:
    db.query(FlowEdge).filter(FlowEdge.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(db.query(MedallionProject.id).filter(MedallionProject.name.like(f"%{suffix}%")))))).delete(synchronize_session=False)
    db.query(FlowParam).filter(FlowParam.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(db.query(MedallionProject.id).filter(MedallionProject.name.like(f"%{suffix}%")))))).delete(synchronize_session=False)
    db.query(FlowNode).filter(FlowNode.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(db.query(MedallionProject.id).filter(MedallionProject.name.like(f"%{suffix}%")))))).delete(synchronize_session=False)
    db.query(Flow).filter(Flow.project_id.in_(db.query(MedallionProject.id).filter(MedallionProject.name.like(f"%{suffix}%")))).delete(synchronize_session=False)
    db.query(MedallionDataset).filter(MedallionDataset.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(ProjectLayer).filter(ProjectLayer.project_id.in_(db.query(MedallionProject.id).filter(MedallionProject.name.like(f"%{suffix}%")))).delete(synchronize_session=False)
    db.query(ProjectConnection).filter(ProjectConnection.project_id.in_(db.query(MedallionProject.id).filter(MedallionProject.name.like(f"%{suffix}%")))).delete(synchronize_session=False)
    db.query(MedallionProject).filter(MedallionProject.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(DataSource).filter(DataSource.name.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.query(User).filter(User.email.like(f"%{suffix}%")).delete(synchronize_session=False)
    db.commit()
    db.close()

print()
if failures:
    print(f"{len(failures)} échec(s) : {failures}")
    sys.exit(1)
print("Tous les contrôles sont passés.")
