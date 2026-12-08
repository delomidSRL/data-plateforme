"""Extension M21 — scénario HTTP de bout en bout sur les routes `medallion_flow_folders.py`
(CRUD/déplacement/suppression des sous-dossiers de l'explorateur de flux) + `medallion_flows.py`
(`PATCH /flows/{id}` avec `folder_id`) + `run_scope.compute_folder_scope` (bonus « exécuter les
canvas du dossier »).

Pas de pytest dans ce dépôt (voir requirements.txt) — script autonome, même patron `check()` que
`test_medallion_flows_api.py` (TestClient sur la vraie app, prérequis construits directement en
ORM pour rester rapide, nettoyage explicite en `finally`).

Usage : .venv/Scripts/python.exe tests/test_flow_folders.py   (depuis backend/)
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
from app.models.flow import Flow, FlowEdge, FlowFolder, FlowNode, FlowNodeKind, FlowParam, FlowScope, ProjectConnection, ProjectConnectionKind, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, ProjectStatus, ProjectTarget  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.server import Environment  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.services import project_portability, run_scope, version_restore, version_snapshot  # noqa: E402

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
    user = User(name="Flow Folders Test", email=f"flow-folders-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    db.flush()

    pg_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="ff", username="ff", secret_encrypted=encrypt_secret("pw"))
    s3_src = DataSource(name=f"s3-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="ff", secret_encrypted=encrypt_secret("pw"))
    db.add_all([pg_src, s3_src])

    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="ff", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    project = MedallionProject(name=f"FlowFolders {suffix}", owner_id=user.id, dbt_project_name=f"ff_{suffix}", has_pending_changes=False)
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
    layer_a = ProjectLayer(project_id=project.id, name="Bronze A", role=MedallionLayer.bronze, position=0, target_connection_id=conn.id, target_schema="bronze_a")
    layer_b = ProjectLayer(project_id=project.id, name="Bronze B", role=MedallionLayer.bronze, position=1, target_connection_id=conn.id, target_schema="bronze_b")
    db.add_all([layer_a, layer_b])
    db.commit()

    pid = project.id
    token = create_access_token(str(user.id), user.role.value)
    headers = {"Authorization": f"Bearer {token}"}
    base = f"/api/medallion/projects/{pid}"

    def req(method: str, path: str, **kwargs):
        return client.request(method, f"{base}{path}", headers=headers, **kwargs)

    # --- CRUD de base ---
    r = req("POST", "/folders", json={"layer_id": layer_a.id, "name": "Imports"})
    check("création dossier racine « Imports » (couche A) -> 201", r.status_code == 201, r.text)
    imports_folder = r.json()

    r = req("POST", "/folders", json={"layer_id": layer_a.id, "parent_id": imports_folder["id"], "name": "BM"})
    check("création sous-dossier « BM » sous Imports -> 201", r.status_code == 201, r.text)
    bm_folder = r.json()

    r = req("POST", "/folders", json={"layer_id": layer_a.id, "name": "Imports"})
    check("dossier racine homonyme dans la même couche -> 409 (index partiel racine)", r.status_code == 409, r.text)

    r = req("POST", "/folders", json={"layer_id": layer_a.id, "parent_id": imports_folder["id"], "name": "BM"})
    check("sous-dossier homonyme sous le même parent -> 409 (contrainte layer/parent/name)", r.status_code == 409, r.text)

    r = req("POST", "/folders", json={"layer_id": layer_b.id, "name": "Imports"})
    check("même nom « Imports » mais dans l'AUTRE couche -> 201 (dossiers scopés par couche)", r.status_code == 201, r.text)
    imports_folder_b = r.json()

    r = req("POST", "/folders", json={"layer_id": layer_a.id, "parent_id": imports_folder_b["id"], "name": "X"})
    check("dossier parent d'une AUTRE couche -> 422 structuré cross_layer", r.status_code == 422 and r.json()["detail"].get("code") == "cross_layer", r.text)

    r = req("GET", "/folders", params={"layer_id": layer_a.id})
    check("liste des dossiers de la couche A -> 2 (Imports, BM)", r.status_code == 200 and len(r.json()) == 2, r.text)

    r = req("PATCH", f"/folders/{imports_folder['id']}", json={"name": "Imports (renommé)"})
    check("renommage du dossier -> 200", r.status_code == 200 and r.json()["name"] == "Imports (renommé)", r.text)

    # --- Déplacement : cycles et inter-couches rejetés ---
    r = req("POST", f"/folders/{imports_folder['id']}/move", json={"parent_id": imports_folder["id"]})
    check("déplacer un dossier dans lui-même -> 422 structuré folder_cycle", r.status_code == 422 and r.json()["detail"].get("code") == "folder_cycle", r.text)

    r = req("POST", f"/folders/{imports_folder['id']}/move", json={"parent_id": bm_folder["id"]})
    check("déplacer un dossier dans un de ses descendants -> 422 structuré folder_cycle", r.status_code == 422 and r.json()["detail"].get("code") == "folder_cycle", r.text)

    r = req("POST", f"/folders/{bm_folder['id']}/move", json={"parent_id": imports_folder_b["id"]})
    check("déplacer un dossier vers une AUTRE couche -> 422 structuré cross_layer", r.status_code == 422 and r.json()["detail"].get("code") == "cross_layer", r.text)

    r = req("POST", f"/folders/{bm_folder['id']}/move", json={"parent_id": None})
    check("déplacer BM vers la racine de sa couche -> 200", r.status_code == 200 and r.json()["parent_id"] is None, r.text)

    # --- Canvas (Flow scope=child) rangé dans un dossier ---
    r = req("POST", "/flows", json={"scope": "child", "layer_id": layer_a.id, "name": "Canvas A"})
    check("création canvas enfant -> 201", r.status_code == 201, r.text)
    canvas = r.json()

    r = req("PATCH", f"/flows/{canvas['id']}", json={"folder_id": imports_folder["id"]})
    check("PATCH flow.folder_id -> 200, rangé dans Imports", r.status_code == 200 and r.json()["folder_id"] == imports_folder["id"], r.text)

    r = req("PATCH", f"/flows/{canvas['id']}", json={"folder_id": imports_folder_b["id"]})
    check("PATCH flow.folder_id vers un dossier d'une AUTRE couche -> 422 structuré cross_layer", r.status_code == 422 and r.json()["detail"].get("code") == "cross_layer", r.text)

    r = req("PATCH", f"/flows/{canvas['id']}", json={"folder_id": None})
    check("PATCH flow.folder_id=null (explicite) -> 200, de retour à la racine", r.status_code == 200 and r.json()["folder_id"] is None, r.text)

    r = req("PATCH", f"/flows/{canvas['id']}", json={"name": "Canvas A (renommé)"})
    check("PATCH flow sans folder_id dans le corps -> folder_id inchangé (reste à la racine)", r.status_code == 200 and r.json()["folder_id"] is None, r.text)

    r = req("PATCH", f"/flows/{canvas['id']}", json={"folder_id": imports_folder["id"]})
    check("re-rangement dans Imports (pour la suite) -> 200", r.status_code == 200, r.text)

    r = req("POST", "/flows", json={"scope": "layer_master", "layer_id": layer_a.id, "name": "Master A"})
    check("création Master Flow de couche -> 201", r.status_code == 201, r.text)
    master = r.json()
    r = req("PATCH", f"/flows/{master['id']}", json={"folder_id": imports_folder["id"]})
    check("PATCH folder_id sur un Master Flow -> 422 structuré invalid_scope", r.status_code == 422 and r.json()["detail"].get("code") == "invalid_scope", r.text)

    # --- Suppression : le contenu remonte, rien n'est supprimé ---
    r = req("POST", "/folders", json={"layer_id": layer_a.id, "parent_id": imports_folder["id"], "name": "Sous-dossier à remonter"})
    sub_to_promote = r.json()
    r = req("DELETE", f"/folders/{imports_folder['id']}")
    check("suppression du dossier Imports (non vide) -> 204", r.status_code == 204, r.text)

    r = req("GET", f"/folders", params={"layer_id": layer_a.id})
    remaining = {f["id"]: f for f in r.json()}
    check("Imports a bien disparu de la liste", imports_folder["id"] not in remaining)
    check("son sous-dossier a été remonté à la racine (parent_id=None), pas supprimé", remaining.get(sub_to_promote["id"], {}).get("parent_id") is None)

    r = req("GET", f"/flows/{canvas['id']}")
    check("le canvas qui était dans Imports a lui aussi été remonté à la racine, pas supprimé", r.status_code == 200 and r.json()["flow"]["folder_id"] is None, r.text)

    # --- Bundle d'export/import (étape 10 déjà livrée, étendue aux dossiers) — testé AVANT la
    # création de tout MedallionDataset réel dans ce projet : un dataset bronze importé exige
    # un FileImport déjà réimporté (_materialize_bundle_datasets), hors de portée de ce test
    # d'intégration-ci, qui porte sur les dossiers, pas sur l'import de données.
    r = req("POST", "/folders", json={"layer_id": layer_a.id, "name": "Bundle Folder"})
    bundle_folder = r.json()
    r = req("POST", "/flows", json={"scope": "child", "layer_id": layer_a.id, "name": "Bundle Canvas"})
    bundle_canvas = r.json()
    req("PATCH", f"/flows/{bundle_canvas['id']}", json={"folder_id": bundle_folder["id"]})

    bundle = project_portability.build_export_bundle(db, project, dataset_ids=None)
    check("le bundle exporté porte bien des flow_folders", len(bundle.flow_folders) >= 1, bundle.flow_folders)
    bundle_folder_exp = next((f for f in bundle.flow_folders if f.name == "Bundle Folder"), None)
    check("« Bundle Folder » présent dans le bundle, à la racine de sa couche", bundle_folder_exp is not None and bundle_folder_exp.parent_path is None, bundle_folder_exp)
    bundle_canvas_exp = next((f for f in bundle.flows if f.name == "Bundle Canvas"), None)
    check("le canvas exporté porte bien folder_path=['Bundle Folder']", bundle_canvas_exp is not None and bundle_canvas_exp.folder_path == ["Bundle Folder"], bundle_canvas_exp)

    target_project = MedallionProject(name=f"FlowFoldersTarget {suffix}", owner_id=user.id, dbt_project_name=f"fftarget_{suffix}", has_pending_changes=False)
    db.add(target_project)
    db.flush()
    target_binding = ProjectEnvironmentBinding(
        project_id=target_project.id, environment=Environment.dev, is_home=True, status=ProjectStatus.draft,
        airflow_instance_id=airflow_instance.id, object_store_source_id=s3_src.id, warehouse_source_id=pg_src.id, target=ProjectTarget.dev,
    )
    db.add(target_binding)
    db.commit()

    project_portability.copy_flow_into_project(db, bundle, target_project, user.id, connection_mapping={"PG": pg_src.id})
    imported_folder = db.query(FlowFolder).filter(FlowFolder.project_id == target_project.id, FlowFolder.name == "Bundle Folder").first()
    check("import : « Bundle Folder » recréé dans le projet cible", imported_folder is not None)
    imported_canvas = db.query(Flow).filter(Flow.project_id == target_project.id, Flow.name == "Bundle Canvas").first()
    check(
        "import : le canvas recréé est bien rangé dans le dossier recréé",
        imported_canvas is not None and imported_folder is not None and imported_canvas.folder_id == imported_folder.id,
    )

    # --- run_scope.compute_folder_scope : fusion == union manuelle des compute_flow_scope ---
    ds1 = MedallionDataset(project_id=pid, layer=MedallionLayer.bronze, name=f"raw_a_{suffix}", layer_id=layer_a.id)
    ds2 = MedallionDataset(project_id=pid, layer=MedallionLayer.bronze, name=f"raw_b_{suffix}", layer_id=layer_a.id)
    db.add_all([ds1, ds2])
    db.flush()

    r = req("POST", "/flows", json={"scope": "child", "layer_id": layer_a.id, "name": "Canvas Scope 1"})
    canvas1 = r.json()
    r = req("POST", "/flows", json={"scope": "child", "layer_id": layer_a.id, "name": "Canvas Scope 2"})
    canvas2 = r.json()
    r = req("POST", "/folders", json={"layer_id": layer_a.id, "name": "Scope Folder"})
    scope_folder = r.json()
    req("PATCH", f"/flows/{canvas1['id']}", json={"folder_id": scope_folder["id"]})
    req("PATCH", f"/flows/{canvas2['id']}", json={"folder_id": scope_folder["id"]})

    db.add(FlowNode(flow_id=canvas1["id"], kind=FlowNodeKind.DATASET, dataset_id=ds1.id, is_ghost=False))
    db.add(FlowNode(flow_id=canvas2["id"], kind=FlowNodeKind.DATASET, dataset_id=ds2.id, is_ghost=False))
    ds1.flow_id, ds2.flow_id = canvas1["id"], canvas2["id"]
    db.commit()

    scope1 = run_scope.compute_flow_scope(db, canvas1["id"])
    scope2 = run_scope.compute_flow_scope(db, canvas2["id"])
    expected = run_scope.merge_scopes([scope1, scope2])
    actual = run_scope.compute_folder_scope(db, scope_folder["id"])
    check(
        "compute_folder_scope == union manuelle des compute_flow_scope des 2 canvas du dossier",
        set(actual.target_node_names) == set(expected.target_node_names)
        and set(actual.silver_models) == set(expected.silver_models)
        and set(actual.gold_models) == set(expected.gold_models),
        f"actual={actual.target_node_names} expected={expected.target_node_names}",
    )
    check(
        "compute_folder_scope reprend bien les 2 datasets bronze propres aux canvas du dossier",
        {ds1.name, ds2.name} <= set(actual.target_node_names),
        actual.target_node_names,
    )

    empty_folder_scope = run_scope.compute_folder_scope(db, bm_folder["id"])
    check("compute_folder_scope sur un dossier sans canvas -> portée vide", not empty_folder_scope.target_node_names and not empty_folder_scope.silver_models and not empty_folder_scope.gold_models)

    # --- flows_snapshot (M8) : capture + restauration, dossiers reconciliés par chemin ---
    datasets_for_snapshot = db.query(MedallionDataset).filter(MedallionDataset.project_id == pid).all()
    snapshot = version_snapshot._serialize_layers_and_flows(db, project, datasets_for_snapshot)
    check("flows_snapshot capturé contient bien des dossiers", len(snapshot.get("folders") or []) >= 1, snapshot.get("folders"))
    scope_folder_snap = next((f for f in snapshot["folders"] if f["name"] == "Scope Folder"), None)
    check("« Scope Folder » présent dans le snapshot, à la racine de sa couche", scope_folder_snap is not None and scope_folder_snap.get("parent_path") is None, scope_folder_snap)
    canvas1_snap = next((f for f in snapshot["flows"] if f["name"] == "Canvas Scope 1"), None)
    check("le flux snapshoté porte bien folder_path=['Scope Folder']", canvas1_snap is not None and canvas1_snap.get("folder_path") == ["Scope Folder"], canvas1_snap)

    # Réorganise en direct (renomme le dossier vivant) puis restaure le snapshot capturé plus
    # haut -> l'arborescence CAPTURÉE doit revenir, pas l'état réorganisé entre-temps.
    db.query(FlowFolder).filter(FlowFolder.id == scope_folder["id"]).update({"name": "Renamed Away"}, synchronize_session=False)
    db.flush()
    live_datasets_by_name = {d.name: d for d in datasets_for_snapshot}
    version_restore._reconcile_flows(db, project, snapshot, live_datasets_by_name)
    db.flush()

    restored_scope_folder = db.query(FlowFolder).filter(FlowFolder.project_id == pid, FlowFolder.name == "Scope Folder").first()
    check("après restauration, le dossier « Scope Folder » existe de nouveau (par son nom capturé)", restored_scope_folder is not None)
    renamed_gone = db.query(FlowFolder).filter(FlowFolder.project_id == pid, FlowFolder.name == "Renamed Away").first()
    check("le nom réorganisé après la capture (absent du snapshot) a disparu", renamed_gone is None)
    restored_canvas1 = db.query(Flow).filter(Flow.project_id == pid, Flow.name == "Canvas Scope 1").first()
    check(
        "le canvas restauré est de nouveau rangé dans « Scope Folder » (chemin, pas id)",
        restored_canvas1 is not None and restored_scope_folder is not None and restored_canvas1.folder_id == restored_scope_folder.id,
    )

finally:
    print("--- nettoyage ---")
    db.rollback()
    g = globals()

    target_pid_ = g["target_project"].id if "target_project" in g else None
    if target_pid_ is not None:
        db.query(FlowEdge).filter(FlowEdge.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == target_pid_))).delete(synchronize_session=False)
        db.query(FlowNode).filter(FlowNode.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == target_pid_))).delete(synchronize_session=False)
        db.query(Flow).filter(Flow.project_id == target_pid_).update({"folder_id": None}, synchronize_session=False)
        db.query(Flow).filter(Flow.project_id == target_pid_).delete(synchronize_session=False)
        db.query(MedallionDataset).filter(MedallionDataset.project_id == target_pid_).delete(synchronize_session=False)
        db.query(FlowFolder).filter(FlowFolder.parent_id.isnot(None), FlowFolder.project_id == target_pid_).delete(synchronize_session=False)
        db.query(FlowFolder).filter(FlowFolder.project_id == target_pid_).delete(synchronize_session=False)
        db.query(ProjectLayer).filter(ProjectLayer.project_id == target_pid_).delete(synchronize_session=False)
        db.query(ProjectConnection).filter(ProjectConnection.project_id == target_pid_).delete(synchronize_session=False)
        db.query(ProjectEnvironmentBinding).filter(ProjectEnvironmentBinding.project_id == target_pid_).delete(synchronize_session=False)
        db.query(MedallionProject).filter(MedallionProject.id == target_pid_).delete(synchronize_session=False)

    pid_ = g["project"].id if "project" in g else None
    if pid_ is not None:
        db.query(FlowEdge).filter(FlowEdge.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == pid_))).delete(synchronize_session=False)
        db.query(FlowNode).filter(FlowNode.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == pid_))).delete(synchronize_session=False)
        db.query(FlowParam).filter(FlowParam.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == pid_))).delete(synchronize_session=False)
        db.query(Flow).filter(Flow.project_id == pid_).update({"folder_id": None}, synchronize_session=False)
        db.query(Flow).filter(Flow.project_id == pid_).delete(synchronize_session=False)
        db.query(MedallionDataset).filter(MedallionDataset.project_id == pid_).delete(synchronize_session=False)
        db.query(FlowFolder).filter(FlowFolder.parent_id.isnot(None), FlowFolder.project_id == pid_).delete(synchronize_session=False)
        db.query(FlowFolder).filter(FlowFolder.project_id == pid_).delete(synchronize_session=False)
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
