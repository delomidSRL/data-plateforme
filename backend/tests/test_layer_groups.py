"""Extension M21 — groupes de couches (regroupement purement visuel de plusieurs
`project_layers` entières sous un même libellé, ex. BM_bronze/BM_silver/BM_gold sous « BM »).
Routes testées : `medallion_layers.py` (`/layer-groups`, `/layers/{id}/group`) +
`services/layer_groups.py` + l'extension snapshot/restauration (`version_snapshot.py`/
`version_restore.py`).

Garde-fou critique testé ici : aucune de ces routes ne doit appeler
`flow_crud.flag_structural_change` — contrairement aux routes de couches existantes
(create/reorder/retarget/delete), un simple regroupement visuel ne doit jamais basculer
`orchestration_mode` 'legacy'->'flows'.

Pas de pytest dans ce dépôt (voir requirements.txt) — script autonome, même patron `check()` que
`test_flow_folders.py`/`test_flow_lineage_edges.py`.

Usage : .venv/Scripts/python.exe tests/test_layer_groups.py   (depuis backend/)
"""
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.security import create_access_token, encrypt_secret  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.airflow_instance import AirflowInstance, AirflowInstanceOrigin  # noqa: E402
from app.models.data_source import DataSource, DataSourceOrigin, DataSourceType  # noqa: E402
from app.models.flow import Flow, FlowEdge, FlowFolder, FlowNode, FlowParam, LayerGroup, ProjectConnection, ProjectConnectionKind, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionLayer, MedallionProject, ProjectStatus, ProjectTarget  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.server import Environment  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.services import version_restore, version_snapshot  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not cond else ""))


suffix = uuid.uuid4().hex[:8]
db = SessionLocal()
client = TestClient(app)

try:
    user = User(name="Layer Groups Test", email=f"layer-groups-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    db.flush()

    pg_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="lg", username="lg", secret_encrypted=encrypt_secret("pw"))
    s3_src = DataSource(name=f"s3-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="lg", secret_encrypted=encrypt_secret("pw"))
    db.add_all([pg_src, s3_src])

    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="lg", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    project = MedallionProject(name=f"LayerGroups {suffix}", owner_id=user.id, dbt_project_name=f"lg_{suffix}", has_pending_changes=False)
    db.add(project)
    db.flush()
    home_binding = ProjectEnvironmentBinding(
        project_id=project.id, environment=Environment.dev, is_home=True, status=ProjectStatus.draft,
        airflow_instance_id=airflow_instance.id, object_store_source_id=s3_src.id, warehouse_source_id=pg_src.id, target=ProjectTarget.dev,
    )
    db.add(home_binding)
    db.flush()

    conn = ProjectConnection(project_id=project.id, alias="PG", kind=ProjectConnectionKind.warehouse, data_source_id=pg_src.id)
    db.add(conn)
    db.flush()
    bm_bronze = ProjectLayer(project_id=project.id, name=f"BM_bronze_{suffix}", role=MedallionLayer.bronze, position=0, target_connection_id=conn.id, target_schema="bm_bronze")
    bm_silver = ProjectLayer(project_id=project.id, name=f"BM_silver_{suffix}", role=MedallionLayer.silver, position=1, target_connection_id=conn.id, target_schema="bm_silver")
    bm_gold = ProjectLayer(project_id=project.id, name=f"BM_gold_{suffix}", role=MedallionLayer.gold, position=2, target_connection_id=conn.id, target_schema="bm_gold")
    other_layer = ProjectLayer(project_id=project.id, name=f"Other_{suffix}", role=MedallionLayer.bronze, position=3, target_connection_id=conn.id, target_schema="other_bronze")
    db.add_all([bm_bronze, bm_silver, bm_gold, other_layer])
    db.commit()

    pid = project.id
    orchestration_mode_before = project.orchestration_mode
    token = create_access_token(str(user.id), user.role.value)
    headers = {"Authorization": f"Bearer {token}"}
    base = f"/api/medallion/projects/{pid}"

    def req(method: str, path: str, **kwargs):
        return client.request(method, f"{base}{path}", headers=headers, **kwargs)

    # --- CRUD de base ---
    r = req("POST", "/layer-groups", json={"name": "BM"})
    check("création groupe « BM » -> 201", r.status_code == 201, r.text)
    bm_group = r.json()

    r = req("POST", "/layer-groups", json={"name": "BM"})
    check("groupe homonyme dans le même projet -> 409", r.status_code == 409, r.text)

    r = req("GET", "/layer-groups")
    check("liste des groupes -> 1 (BM)", r.status_code == 200 and len(r.json()) == 1, r.text)

    r = req("PATCH", f"/layers/{bm_bronze.id}/group", json={"group_id": bm_group["id"]})
    check("affectation BM_bronze -> groupe BM -> 200", r.status_code == 200 and r.json()["group_id"] == bm_group["id"], r.text)
    r = req("PATCH", f"/layers/{bm_silver.id}/group", json={"group_id": bm_group["id"]})
    check("affectation BM_silver -> groupe BM -> 200", r.status_code == 200, r.text)
    r = req("PATCH", f"/layers/{bm_gold.id}/group", json={"group_id": bm_group["id"]})
    check("affectation BM_gold -> groupe BM -> 200", r.status_code == 200, r.text)

    r = req("GET", "/layers")
    by_id = {l["id"]: l for l in r.json()}
    check("les 3 couches BM portent group_id=BM", all(by_id[l.id]["group_id"] == bm_group["id"] for l in (bm_bronze, bm_silver, bm_gold)))
    check("la couche « Other » reste non groupée", by_id[other_layer.id]["group_id"] is None)

    r = req("PATCH", f"/layers/{bm_bronze.id}/group", json={"group_id": None})
    check("dégroupage explicite (group_id=null) -> 200", r.status_code == 200 and r.json()["group_id"] is None, r.text)
    r = req("PATCH", f"/layers/{bm_bronze.id}/group", json={"group_id": bm_group["id"]})
    check("ré-affectation BM_bronze -> groupe BM (pour la suite) -> 200", r.status_code == 200, r.text)

    r = req("PATCH", f"/layer-groups/{bm_group['id']}", json={"name": "BM (renommé)"})
    check("renommage du groupe -> 200", r.status_code == 200 and r.json()["name"] == "BM (renommé)", r.text)

    # --- orchestration_mode jamais basculé par le regroupement ---
    db.refresh(project)
    check("orchestration_mode reste inchangé après create/assign/rename de groupe", project.orchestration_mode == orchestration_mode_before)

    # --- suppression du groupe : les couches survivent, jamais supprimées ---
    r = req("DELETE", f"/layer-groups/{bm_group['id']}")
    check("suppression du groupe BM -> 204", r.status_code == 204, r.text)
    db.expire_all()
    survivors = db.query(ProjectLayer).filter(ProjectLayer.id.in_([bm_bronze.id, bm_silver.id, bm_gold.id])).all()
    check("les 3 couches BM survivent à la suppression du groupe", len(survivors) == 3)
    check("elles sont toutes dégroupées (group_id=None)", all(l.group_id is None for l in survivors))
    check("le groupe lui-même a bien disparu", db.get(LayerGroup, bm_group["id"]) is None)

    db.refresh(project)
    check("orchestration_mode reste inchangé après suppression du groupe", project.orchestration_mode == orchestration_mode_before)

    # --- snapshot (M8) : capture + restauration, groupe reconcilié par nom ---
    r = req("POST", "/layer-groups", json={"name": "XY"})
    xy_group = r.json()
    req("PATCH", f"/layers/{bm_silver.id}/group", json={"group_id": xy_group["id"]})
    req("PATCH", f"/layers/{bm_gold.id}/group", json={"group_id": xy_group["id"]})

    # Les 3 affectations ci-dessus (et la création du groupe XY) passent par le TestClient, donc
    # une AUTRE session SQLAlchemy — cette session-ci garde en cache les attributs chargés plus
    # haut (bm_silver/bm_gold ont été ajoutés directement via db.add_all) ; sans expire_all() la
    # requête suivante renverrait les mêmes objets Python non rafraîchis (group_id périmé).
    db.expire_all()
    snapshot = version_snapshot._serialize_layers_and_flows(db, project, [])
    check("flows_snapshot capturé contient bien un groupe (XY)", any(g["name"] == "XY" for g in snapshot.get("groups") or []), snapshot.get("groups"))
    silver_snap = next((l for l in snapshot["layers"] if l["name"] == bm_silver.name), None)
    check("la couche snapshotée porte bien group_name='XY'", silver_snap is not None and silver_snap.get("group_name") == "XY", silver_snap)

    # Réorganise en direct (renomme le groupe vivant) puis restaure le snapshot capturé plus
    # haut -> l'état CAPTURÉ doit revenir, pas l'état réorganisé entre-temps.
    db.query(LayerGroup).filter(LayerGroup.id == xy_group["id"]).update({"name": "Renamed Away"}, synchronize_session=False)
    db.flush()
    version_restore._reconcile_flows(db, project, snapshot, {})
    db.flush()

    restored_xy = db.query(LayerGroup).filter(LayerGroup.project_id == pid, LayerGroup.name == "XY").first()
    check("après restauration, le groupe « XY » existe de nouveau (par son nom capturé)", restored_xy is not None)
    renamed_gone = db.query(LayerGroup).filter(LayerGroup.project_id == pid, LayerGroup.name == "Renamed Away").first()
    check("le nom réorganisé après la capture (absent du snapshot) a disparu", renamed_gone is None)
    restored_silver = db.query(ProjectLayer).filter(ProjectLayer.id == bm_silver.id).first()
    check(
        "la couche BM_silver restaurée est de nouveau rattachée au groupe « XY » (nom, pas id)",
        restored_silver is not None and restored_xy is not None and restored_silver.group_id == restored_xy.id,
    )

finally:
    print("--- nettoyage ---")
    db.rollback()
    g = globals()
    pid_ = g["project"].id if "project" in g else None
    if pid_ is not None:
        db.query(FlowEdge).filter(FlowEdge.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == pid_))).delete(synchronize_session=False)
        db.query(FlowNode).filter(FlowNode.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == pid_))).delete(synchronize_session=False)
        db.query(FlowParam).filter(FlowParam.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == pid_))).delete(synchronize_session=False)
        db.query(Flow).filter(Flow.project_id == pid_).update({"folder_id": None}, synchronize_session=False)
        db.query(Flow).filter(Flow.project_id == pid_).delete(synchronize_session=False)
        db.query(FlowFolder).filter(FlowFolder.parent_id.isnot(None), FlowFolder.project_id == pid_).delete(synchronize_session=False)
        db.query(FlowFolder).filter(FlowFolder.project_id == pid_).delete(synchronize_session=False)
        db.query(ProjectLayer).filter(ProjectLayer.project_id == pid_).update({"group_id": None}, synchronize_session=False)
        db.query(LayerGroup).filter(LayerGroup.project_id == pid_).delete(synchronize_session=False)
        db.query(ProjectLayer).filter(ProjectLayer.project_id == pid_).delete(synchronize_session=False)
        db.query(ProjectConnection).filter(ProjectConnection.project_id == pid_).delete(synchronize_session=False)
        db.query(ProjectEnvironmentBinding).filter(ProjectEnvironmentBinding.project_id == pid_).delete(synchronize_session=False)
        db.query(MedallionProject).filter(MedallionProject.id == pid_).delete(synchronize_session=False)
    if "airflow_instance" in g:
        db.query(AirflowInstance).filter(AirflowInstance.id == g["airflow_instance"].id).delete(synchronize_session=False)
    source_ids = [g[name].id for name in ("pg_src", "s3_src") if name in g]
    if source_ids:
        db.query(DataSource).filter(DataSource.id.in_(source_ids)).delete(synchronize_session=False)
    if "user" in g:
        db.query(User).filter(User.id == g["user"].id).delete(synchronize_session=False)
    db.commit()
    db.close()

print()
if failures:
    print(f"{len(failures)} échec(s) : {failures}")
    sys.exit(1)
print("Tous les contrôles sont passés.")
