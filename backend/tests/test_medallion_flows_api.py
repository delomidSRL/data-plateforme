"""Module 21 étape 2 (§5 étape 2, « Définition du terminé ») : scénario HTTP de bout en bout sur
les routes `medallion_flows.py` / `medallion_layers.py` / `medallion_connections.py` — crée le
projet ORS avec 3 connexions (Oracle, S3, Postgres), 3 couches nommées librement (« ORS Raw » en
S3/bronze, « ORS Silver » et « ORS Gold » en Postgres), 2 canvas enfants dans « ORS Raw », et
vérifie que les erreurs de validation renvoient un 422 structuré (code, nœud fautif, message fr).

Pas de pytest dans ce dépôt (voir requirements.txt) — script autonome, même patron `check()` que
`test_flow_graph.py`/`test_dag_byte_identical.py`. Utilise `fastapi.testclient.TestClient` sur la
vraie app (routes réelles, DB locale réelle) : le prérequis (utilisateur, 3 data sources, instance
Airflow, projet + binding home) est construit directement en ORM pour rester rapide et ne pas
déclencher `_auto_scaffold_project` (scaffold dbt/DAG en tâche de fond, hors périmètre de cette
étape) — tout est nettoyé dans un `finally`, aucune trace ne doit rester en base après exécution.

Usage : .venv/Scripts/python.exe tests/test_medallion_flows_api.py   (depuis backend/)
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
from app.models.flow import Flow, FlowEdge, FlowNode, FlowNodeKind, FlowParam, FlowScope, ProjectConnection, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionDataset, MedallionLayer, MedallionProject, ProjectStatus, ProjectTarget  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.server import Environment  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402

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
    # --- Prérequis (ORM direct, pas de scaffold en tâche de fond) ---
    user = User(name="M21 Étape 2 Test", email=f"m21-etape2-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    db.flush()

    oracle_src = DataSource(name=f"oracle-{suffix}", type=DataSourceType.oracle, origin=DataSourceOrigin.external, host="oracle.invalid", port=1521, database_name="ORCL", username="ors", secret_encrypted=encrypt_secret("pw"))
    s3_src = DataSource(name=f"s3-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="ors", secret_encrypted=encrypt_secret("pw"))
    pg_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="ors", username="ors", secret_encrypted=encrypt_secret("pw"))
    db.add_all([oracle_src, s3_src, pg_src])

    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="ors", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    project = MedallionProject(name=f"ORS {suffix}", owner_id=user.id, dbt_project_name=f"ors_{suffix}", has_pending_changes=False)
    db.add(project)
    db.flush()
    home_binding = ProjectEnvironmentBinding(
        project_id=project.id, environment=Environment.dev, is_home=True, status=ProjectStatus.draft,
        airflow_instance_id=airflow_instance.id, object_store_source_id=s3_src.id, warehouse_source_id=pg_src.id, target=ProjectTarget.dev,
    )
    db.add(home_binding)
    db.commit()

    pid = project.id
    token = create_access_token(str(user.id), user.role.value)
    headers = {"Authorization": f"Bearer {token}"}
    base = f"/api/medallion/projects/{pid}"

    def req(method: str, path: str, **kwargs):
        return client.request(method, f"{base}{path}", headers=headers, **kwargs)

    # --- 3 connexions : Oracle, S3, Postgres ---
    r = req("POST", "/connections", json={"alias": "oracle_src", "kind": "oracle", "data_source_id": oracle_src.id})
    check("création connexion Oracle -> 201", r.status_code == 201, r.text)
    oracle_conn = r.json()
    check("alias normalisé en majuscules", oracle_conn.get("alias") == "ORACLE_SRC", oracle_conn)

    r = req("POST", "/connections", json={"alias": "S3_SRC", "kind": "object_store", "data_source_id": s3_src.id})
    check("création connexion S3 -> 201", r.status_code == 201, r.text)
    s3_conn = r.json()

    r = req("POST", "/connections", json={"alias": "PG_SRC", "kind": "warehouse", "data_source_id": pg_src.id})
    check("création connexion Postgres -> 201", r.status_code == 201, r.text)
    pg_conn = r.json()

    r = req("POST", "/connections", json={"alias": "ORACLE_SRC", "kind": "oracle", "data_source_id": oracle_src.id})
    check("alias dupliqué -> 409", r.status_code == 409, r.text)

    r = req("GET", "/connections")
    check("liste des connexions -> 3", r.status_code == 200 and len(r.json()) == 3, r.text)

    r = req("POST", f"/connections/{pg_conn['id']}/test")
    check("test de connexion -> 200, forme {ok, message}", r.status_code == 200 and "ok" in r.json() and "message" in r.json(), r.text)

    r = req("GET", f"/connections/{pg_conn['id']}/prod-mapping")
    check("mapping prod sans binding prod -> has_prod_binding=False", r.status_code == 200 and r.json()["has_prod_binding"] is False, r.text)

    # --- 3 couches nommées librement ---
    r = req("POST", "/layers", json={"name": "ORS Raw", "role": "bronze", "target_connection_id": pg_conn["id"], "target_prefix": "ors-raw/"})
    check("couche S3/warehouse mal assortie -> 422 structuré connection_kind_mismatch", r.status_code == 422 and r.json()["detail"].get("code") == "connection_kind_mismatch", r.text)

    r = req("POST", "/layers", json={"name": "ORS Raw", "role": "bronze", "target_connection_id": s3_conn["id"], "target_schema": "x", "target_prefix": "ors-raw/"})
    check("couche avec target_schema ET target_prefix -> 422 (validation Pydantic standard)", r.status_code == 422, r.text)

    r = req("POST", "/layers", json={"name": "ORS Raw", "role": "bronze", "target_connection_id": s3_conn["id"], "target_prefix": "ors-raw/"})
    check("création couche « ORS Raw » (bronze, S3) -> 201", r.status_code == 201, r.text)
    raw_layer = r.json()

    r = req("POST", "/layers", json={"name": "ORS Silver", "role": "silver", "target_connection_id": pg_conn["id"], "target_schema": "ors_silver"})
    check("création couche « ORS Silver » (silver, Postgres) -> 201", r.status_code == 201, r.text)
    silver_layer = r.json()

    r = req("POST", "/layers", json={"name": "ORS Gold", "role": "gold", "target_connection_id": pg_conn["id"], "target_schema": "ors_gold"})
    check("création couche « ORS Gold » (gold, Postgres) -> 201", r.status_code == 201, r.text)
    gold_layer = r.json()

    r = req("POST", "/layers", json={"name": "ORS Raw", "role": "bronze", "target_connection_id": s3_conn["id"], "target_prefix": "autre/"})
    check("nom de couche dupliqué -> 409", r.status_code == 409, r.text)

    r = req("GET", "/layers")
    check("liste des couches -> 3", r.status_code == 200 and len(r.json()) == 3, r.text)

    # --- 2 canvas enfants dans « ORS Raw » ---
    r = req("POST", "/flows", json={"scope": "child", "layer_id": raw_layer["id"], "name": "Canvas A"})
    check("création canvas enfant A -> 201", r.status_code == 201, r.text)
    canvas_a = r.json()

    r = req("POST", "/flows", json={"scope": "child", "layer_id": raw_layer["id"], "name": "Canvas B"})
    check("création canvas enfant B -> 201", r.status_code == 201, r.text)
    canvas_b = r.json()

    r = req("GET", "/flows", params={"layer_id": raw_layer["id"], "scope": "child"})
    check("liste des canvas enfants de « ORS Raw » -> 2", r.status_code == 200 and len(r.json()) == 2, r.text)

    r = req("POST", "/flows", json={"scope": "domain", "name": "Devrait être rejeté"})
    check("flux de portée domain via cette route -> 422 structuré invalid_scope", r.status_code == 422 and r.json()["detail"].get("code") == "invalid_scope", r.text)

    # --- Nœuds / arêtes : erreurs de validation structurées (422, code, node_id) ---
    r = req("POST", f"/flows/{canvas_a['id']}/nodes", json={"kind": "FLOW", "ref_flow_id": canvas_b["id"]})
    check("nœud FLOW dans un canvas enfant -> 422 structuré invalid_scope", r.status_code == 422 and r.json()["detail"].get("code") == "invalid_scope", r.text)

    dataset1 = MedallionDataset(project_id=pid, layer=MedallionLayer.bronze, name=f"raw_customers_{suffix}")
    dataset2 = MedallionDataset(project_id=pid, layer=MedallionLayer.bronze, name=f"raw_orders_{suffix}")
    db.add_all([dataset1, dataset2])
    db.commit()

    r = req("POST", f"/flows/{canvas_a['id']}/nodes", json={"kind": "DATASET", "dataset_id": dataset1.id})
    check("nœud DATASET propriétaire dans canvas A -> 201", r.status_code == 201, r.text)
    node1 = r.json()

    r = req("POST", f"/flows/{canvas_a['id']}/nodes", json={"kind": "DATASET", "dataset_id": dataset2.id})
    check("second nœud DATASET dans canvas A -> 201", r.status_code == 201, r.text)
    node2 = r.json()

    r = req("POST", f"/flows/{canvas_a['id']}/edges", json={"from_node_id": node1["id"], "to_node_id": node2["id"]})
    check("arête node1 -> node2 -> 201", r.status_code == 201, r.text)

    r = req("POST", f"/flows/{canvas_a['id']}/edges", json={"from_node_id": node2["id"], "to_node_id": node1["id"]})
    detail = r.json().get("detail", {}) if r.status_code == 422 else {}
    check("arête inverse fermant un cycle -> 422 structuré cycle, node_id posé", r.status_code == 422 and detail.get("code") == "cycle" and detail.get("node_id") is not None, r.text)

    r = req("POST", f"/flows/{canvas_a['id']}/edges", json={"from_node_id": node1["id"], "to_node_id": node1["id"]})
    check("arête auto-boucle -> 422 (validation Pydantic standard)", r.status_code == 422, r.text)

    r = req("GET", f"/flows/{canvas_a['id']}")
    graph = r.json() if r.status_code == 200 else {}
    check("lecture graphe canvas A -> 2 nœuds, 1 arête", r.status_code == 200 and len(graph.get("nodes", [])) == 2 and len(graph.get("edges", [])) == 1, r.text)

    r = req("POST", f"/flows/{canvas_a['id']}/validate")
    check("validation canvas A bien formé -> ok=true, aucune erreur", r.status_code == 200 and r.json() == {"ok": True, "errors": []}, r.text)

    # --- Master Flow de couche : référence récursive (cycle de références FLOW -> FLOW) ---
    r = req("POST", "/flows", json={"scope": "layer_master", "layer_id": raw_layer["id"], "name": "ORS Raw — Master"})
    check("création Master Flow de couche « ORS Raw » -> 201", r.status_code == 201, r.text)
    layer_master = r.json()

    r = req("POST", f"/flows/{layer_master['id']}/nodes", json={"kind": "FLOW", "ref_flow_id": canvas_a["id"]})
    check("Master Flow de couche référence canvas A -> 201", r.status_code == 201, r.text)

    # Note : la hiérarchie à 3 niveaux (project_master -> {layer_master, child},
    # layer_master -> {child}) interdit structurellement toute référence retour — une
    # auto-référence est donc toujours rejetée par `validate_node_scope` (invalid_scope,
    # cible pas de type « child ») avant même d'atteindre le contrôle de cycle générique de
    # `add_node`. Ce dernier (code reference_cycle) reste couvert au niveau fonction pure par
    # `test_flow_graph.py` (Étape 1, cycle indirect A->B->C->A) ; il redeviendra atteignable
    # via cette API à l'étape 6 (portée domain, référencement PROJECT entre domaines).
    r = req("POST", f"/flows/{layer_master['id']}/nodes", json={"kind": "FLOW", "ref_flow_id": layer_master["id"]})
    detail = r.json().get("detail", {}) if r.status_code == 422 else {}
    check("Master Flow de couche se référençant lui-même -> 422 structuré invalid_scope (scope, pas cycle)", r.status_code == 422 and detail.get("code") == "invalid_scope", r.text)

    r = req("DELETE", f"/flows/{canvas_a['id']}")
    detail = r.json().get("detail", {}) if r.status_code == 409 else {}
    check("suppression canvas A référencé par le Master Flow -> 409, parents listés", r.status_code == 409 and detail.get("code") == "flow_referenced" and detail.get("parent_flow_ids") == [layer_master["id"]], r.text)

    r = req("GET", f"/flows/{layer_master['id']}")
    layer_master_node_id = r.json()["nodes"][0]["id"]
    r = req("POST", f"/flows/{layer_master['id']}/nodes/{layer_master_node_id}/detach")
    check("« Retirer du flux » un nœud FLOW -> 204", r.status_code == 204, r.text)

    r = req("GET", f"/flows/{canvas_a['id']}")
    canvas_a_node1_id = [n["id"] for n in r.json()["nodes"] if n["dataset_id"] == dataset1.id][0]
    r = req("POST", f"/flows/{canvas_a['id']}/nodes/{canvas_a_node1_id}/detach")
    check("« Retirer du flux » un nœud DATASET -> 422 structuré detach_not_applicable", r.status_code == 422 and r.json()["detail"].get("code") == "detach_not_applicable", r.text)

    # --- Déplacer un dataset d'un canvas enfant à un autre (même rôle de couche obligatoire) ---
    r = req("POST", f"/flows/{canvas_b['id']}/datasets/{dataset1.id}/move")
    check("déplacement dataset1 : canvas A -> canvas B (même couche) -> 200", r.status_code == 200, r.text)

    r = req("POST", "/flows", json={"scope": "child", "layer_id": silver_layer["id"], "name": "Canvas Silver"})
    canvas_silver = r.json()
    r = req("POST", f"/flows/{canvas_silver['id']}/datasets/{dataset1.id}/move")
    check("déplacement vers une couche de rôle différent -> 422 structuré layer_role_mismatch", r.status_code == 422 and r.json()["detail"].get("code") == "layer_role_mismatch", r.text)

    # --- Duplication d'un flux (nœuds DATASET redevenant fantômes dans la copie) ---
    r = req("POST", f"/flows/{canvas_b['id']}/duplicate")
    check("duplication canvas B -> 201", r.status_code == 201, r.text)
    canvas_b_copy = r.json()
    r = req("GET", f"/flows/{canvas_b_copy['id']}")
    copy_nodes = r.json().get("nodes", [])
    check("copie du canvas : nœud DATASET redevenu fantôme (is_ghost=true)", len(copy_nodes) >= 1 and all(n["is_ghost"] for n in copy_nodes if n["kind"] == "DATASET"), copy_nodes)

    r = req("POST", f"/flows/{layer_master['id']}/duplicate")
    check("duplication d'un Master Flow (unique par index partiel) -> 422 structuré invalid_scope", r.status_code == 422 and r.json()["detail"].get("code") == "invalid_scope", r.text)

    # --- Paramètres de flux ---
    r = req("POST", f"/flows/{canvas_a['id']}/params", json={"name": "env", "type": "enum", "enum_values": ["dev", "prod"], "required": True})
    check("création paramètre enum -> 201", r.status_code == 201, r.text)
    r = req("POST", f"/flows/{canvas_a['id']}/params", json={"name": "bad_enum", "type": "enum"})
    check("paramètre enum sans enum_values -> 422 (validation Pydantic standard)", r.status_code == 422, r.text)

finally:
    print("--- nettoyage ---")
    db.rollback()
    g = globals()
    pid_ = g["project"].id if "project" in g else None
    if pid_ is not None:
        db.query(FlowEdge).filter(FlowEdge.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == pid_))).delete(synchronize_session=False)
        db.query(FlowNode).filter(FlowNode.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == pid_))).delete(synchronize_session=False)
        db.query(FlowParam).filter(FlowParam.flow_id.in_(db.query(Flow.id).filter(Flow.project_id == pid_))).delete(synchronize_session=False)
        db.query(Flow).filter(Flow.project_id == pid_).delete(synchronize_session=False)
        db.query(MedallionDataset).filter(MedallionDataset.project_id == pid_).delete(synchronize_session=False)
        db.query(ProjectLayer).filter(ProjectLayer.project_id == pid_).delete(synchronize_session=False)
        db.query(ProjectConnection).filter(ProjectConnection.project_id == pid_).delete(synchronize_session=False)
        db.query(ProjectEnvironmentBinding).filter(ProjectEnvironmentBinding.project_id == pid_).delete(synchronize_session=False)
        db.query(MedallionProject).filter(MedallionProject.id == pid_).delete(synchronize_session=False)
    if "airflow_instance" in g:
        db.query(AirflowInstance).filter(AirflowInstance.id == g["airflow_instance"].id).delete(synchronize_session=False)
    source_ids = [g[name].id for name in ("oracle_src", "s3_src", "pg_src") if name in g]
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
