"""Module 21 étape 6 (§5 étape 6, « Définition du terminé ») : scénario HTTP de bout en bout sur
les routes `medallion_domains.py` — crée un domaine, rattache/détache deux projets, construit son
flux (nœuds PROJECT/arêtes), vérifie les 422/409 structurés (portée domaine, nœud dupliqué, arête
dupliquée). N'appelle JAMAIS `POST /{did}/run` (déclencherait un vrai appel Airflow) — le
déclenchement/avancement réel est couvert par `test_domain_orchestrator.py` (fonctions pures +
`start_domain_run` en direct, sans HTTP) et par la vérification manuelle du plan de l'étape 6.

Pas de pytest dans ce dépôt — même patron `check()`/TestClient que `test_medallion_flows_api.py` :
tout créé en ORM direct (pas de scaffold en tâche de fond), nettoyé dans un `finally`.

Usage : .venv/Scripts/python.exe tests/test_medallion_domains_api.py   (depuis backend/)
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
from app.models.flow import Flow, FlowEdge, FlowNode, MedallionDomain  # noqa: E402
from app.models.medallion import MedallionProject, ProjectStatus, ProjectTarget  # noqa: E402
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
    user = User(name="M21 Étape 6 Test", email=f"m21-etape6-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    db.flush()

    s3_src = DataSource(name=f"s3-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="x", secret_encrypted=encrypt_secret("pw"))
    pg_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="x", username="x", secret_encrypted=encrypt_secret("pw"))
    db.add_all([s3_src, pg_src])

    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="x", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    project1 = MedallionProject(name=f"ORS {suffix}", owner_id=user.id, dbt_project_name=f"ors_{suffix}", has_pending_changes=False)
    project2 = MedallionProject(name=f"PMGM {suffix}", owner_id=user.id, dbt_project_name=f"pmgm_{suffix}", has_pending_changes=False)
    db.add_all([project1, project2])
    db.flush()
    for p in (project1, project2):
        db.add(ProjectEnvironmentBinding(
            project_id=p.id, environment=Environment.dev, is_home=True, status=ProjectStatus.draft,
            airflow_instance_id=airflow_instance.id, object_store_source_id=s3_src.id, warehouse_source_id=pg_src.id, target=ProjectTarget.dev,
        ))
    db.commit()

    token = create_access_token(str(user.id), user.role.value)
    headers = {"Authorization": f"Bearer {token}"}
    base = "/api/medallion/domains"

    def req(method: str, path: str, **kwargs):
        return client.request(method, f"{base}{path}", headers=headers, **kwargs)

    # --- CRUD domaine ---
    r = req("POST", "/", json={"name": f"Erasmus {suffix}", "description": "Golden Record"})
    check("création domaine -> 201", r.status_code == 201, r.text)
    domain = r.json()
    did = domain["id"]
    check("DomainOut expose flow_id", domain.get("flow_id") is not None, domain)

    r = req("GET", f"/{did}")
    check("lecture domaine -> 200", r.status_code == 200 and r.json()["id"] == did, r.text)

    r = req("PATCH", f"/{did}", json={"max_concurrent_runs": 2})
    check("mise à jour max_concurrent_runs -> 200", r.status_code == 200 and r.json()["max_concurrent_runs"] == 2, r.text)

    r = req("GET", "/")
    check("domaine présent dans la liste", any(d["id"] == did for d in r.json()), r.text)

    # --- Rattachement de projets ---
    r = req("GET", f"/{did}/projects")
    check("aucun projet rattaché au départ", r.json() == [], r.text)

    r = req("POST", f"/{did}/projects", json={"project_id": project1.id})
    check("rattachement projet1 -> 201", r.status_code == 201, r.text)
    r = req("POST", f"/{did}/projects", json={"project_id": project2.id})
    check("rattachement projet2 -> 201", r.status_code == 201, r.text)

    r = req("GET", f"/{did}/projects")
    check("deux projets rattachés", {p["id"] for p in r.json()} == {project1.id, project2.id}, r.text)

    # --- Flux du domaine : nœuds PROJECT ---
    r = req("GET", f"/{did}/flow")
    check("flux de domaine vide au départ", r.json()["nodes"] == [] and r.json()["edges"] == [], r.text)

    r = req("POST", f"/{did}/flow/nodes", json={"kind": "PROJECT", "ref_project_id": project1.id})
    check("nœud PROJECT projet1 -> 201", r.status_code == 201, r.text)
    node1 = r.json()

    r = req("POST", f"/{did}/flow/nodes", json={"kind": "PROJECT", "ref_project_id": project1.id})
    check("second nœud pour le même projet -> 409", r.status_code == 409, r.text)

    r = req("POST", f"/{did}/flow/nodes", json={"kind": "PROJECT", "ref_project_id": project2.id})
    check("nœud PROJECT projet2 -> 201", r.status_code == 201, r.text)
    node2 = r.json()

    # --- Arêtes ---
    r = req("POST", f"/{did}/flow/edges", json={"from_node_id": node1["id"], "to_node_id": node2["id"]})
    check("arête node1 -> node2 -> 201", r.status_code == 201, r.text)
    edge = r.json()

    r = req("POST", f"/{did}/flow/edges", json={"from_node_id": node1["id"], "to_node_id": node2["id"]})
    check("arête dupliquée -> 409", r.status_code == 409, r.text)

    r = req("GET", f"/{did}/flow")
    check("flux : 2 nœuds, 1 arête", len(r.json()["nodes"]) == 2 and len(r.json()["edges"]) == 1, r.text)

    r = req("DELETE", f"/{did}/flow/edges/{edge['id']}")
    check("suppression arête -> 204", r.status_code == 204, r.text)

    # --- Détachement : retire aussi le nœud ---
    r = req("DELETE", f"/{did}/projects/{project2.id}")
    check("détachement projet2 -> 204", r.status_code == 204, r.text)
    r = req("GET", f"/{did}/flow")
    check("détachement projet2 retire son nœud du flux", len(r.json()["nodes"]) == 1, r.text)

    # --- validate_domain_node_scope câblée : un nœud PROJECT pour un projet non rattaché est refusé ---
    r = req("POST", f"/{did}/flow/nodes", json={"kind": "PROJECT", "ref_project_id": project2.id})
    check("nœud PROJECT pour un projet détaché -> 422 invalid_scope", r.status_code == 422 and r.json()["detail"].get("code") == "invalid_scope", r.text)

    # --- Suppression du domaine : cascade flux/nœuds/arêtes, détache les projets restants ---
    r = req("DELETE", f"/{did}")
    check("suppression domaine -> 204", r.status_code == 204, r.text)
    db.expire_all()
    check("Flow(scope=domain) supprimé par cascade", db.query(Flow).filter(Flow.domain_id == did).count() == 0)
    db.refresh(project1)
    check("projet1 détaché par SET NULL après suppression du domaine", project1.domain_id is None)

finally:
    print("--- nettoyage ---")
    db.rollback()
    g = globals()
    for name in ("project1", "project2"):
        if name in g:
            pid_ = g[name].id
            db.query(FlowNode).filter(FlowNode.ref_project_id == pid_).delete(synchronize_session=False)
            db.query(ProjectEnvironmentBinding).filter(ProjectEnvironmentBinding.project_id == pid_).delete(synchronize_session=False)
            db.query(MedallionProject).filter(MedallionProject.id == pid_).delete(synchronize_session=False)
    if "domain" in g:
        db.query(MedallionDomain).filter(MedallionDomain.id == g["domain"]["id"]).delete(synchronize_session=False)
    if "airflow_instance" in g:
        db.query(AirflowInstance).filter(AirflowInstance.id == g["airflow_instance"].id).delete(synchronize_session=False)
    source_ids = [g[name].id for name in ("s3_src", "pg_src") if name in g]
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
