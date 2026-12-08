"""Correctif — `PUT /api/medallion/projects/{pid}` peut désormais répointer le binding home/dev
du projet (`project.warehouse_source_id`, délégué à `ProjectEnvironmentBinding.home_binding`)
vers une nouvelle `DataSource`. Avant ce correctif, ce champ n'était jamais réécrit après la
création du projet (seul son équivalent PROD, via `promotion.upsert_prod_binding`, avait un
writer) : déclarer une nouvelle connexion warehouse dans Connexions & Couches et y rattacher une
couche ne faisait que changer le schéma cible (`ProjectLayer.target_connection_id`) — Airflow et
dbt continuaient de pointer vers l'ancien warehouse, puisque `dag_render`/`dbt_project`/
`medallion_deploy.build_project` résolvent tous le warehouse physique via
`project.warehouse_source_id`, jamais via `target_connection_id`.

Pas de pytest dans ce dépôt — script autonome, même patron `check()` que `test_layer_groups.py`.

Usage : .venv/Scripts/python.exe tests/test_project_warehouse_update.py   (depuis backend/)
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
    user = User(name="Warehouse Update Test", email=f"wh-update-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    db.flush()

    pg_src_1 = DataSource(name=f"pg1-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg1.invalid", port=5432, database_name="wh1", username="wh", secret_encrypted=encrypt_secret("pw"))
    pg_src_2 = DataSource(name=f"pg2-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg2.invalid", port=5432, database_name="wh2", username="wh", secret_encrypted=encrypt_secret("pw"))
    s3_src = DataSource(name=f"s3-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="wh", secret_encrypted=encrypt_secret("pw"))
    db.add_all([pg_src_1, pg_src_2, s3_src])

    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="wh", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    project = MedallionProject(name=f"WarehouseUpdate {suffix}", owner_id=user.id, dbt_project_name=f"wh_{suffix}", has_pending_changes=False)
    db.add(project)
    db.flush()
    home_binding = ProjectEnvironmentBinding(
        project_id=project.id, environment=Environment.dev, is_home=True, status=ProjectStatus.draft,
        airflow_instance_id=airflow_instance.id, object_store_source_id=s3_src.id, warehouse_source_id=pg_src_1.id, target=ProjectTarget.dev,
    )
    db.add(home_binding)
    db.commit()

    pid = project.id
    token = create_access_token(str(user.id), user.role.value)
    headers = {"Authorization": f"Bearer {token}"}
    base = f"/api/medallion/projects/{pid}"

    def req(method: str, path: str = "", **kwargs):
        return client.request(method, f"{base}{path}", headers=headers, **kwargs)

    check("avant correctif : warehouse_source_id = pg1", project.warehouse_source_id == pg_src_1.id)

    r = req("PUT", json={"warehouse_source_id": pg_src_2.id})
    check("PUT /{pid} avec un nouveau warehouse_source_id -> 200", r.status_code == 200, r.text)
    check("la réponse reflète le nouveau warehouse_source_id", r.status_code == 200 and r.json()["warehouse_source_id"] == pg_src_2.id, r.text)

    db.refresh(project)
    check("project.warehouse_source_id (home_binding) est bien répointé en base", project.warehouse_source_id == pg_src_2.id)
    check("un projet encore en draft ne passe pas has_pending_changes à True", project.has_pending_changes is False)

    r = req("PUT", json={"warehouse_source_id": 10_000_000})
    check("source introuvable -> 400", r.status_code == 400, r.text)
    db.refresh(project)
    check("un payload invalide ne change rien à l'état persisté", project.warehouse_source_id == pg_src_2.id)

    # Un projet déployé/en pause doit retomber en « à redéployer » comme toute autre édition
    # (medallion.py update_project, branche déjà existante has_pending_changes) — c'est cette
    # branche générique qui garantit qu'un changement de warehouse redéploie bien (via le build
    # existant) les nouvelles credentials vers la connexion Airflow `dp_project_{id}_warehouse`.
    project.status = ProjectStatus.deployed
    project.has_pending_changes = False
    db.commit()
    r = req("PUT", json={"warehouse_source_id": pg_src_1.id})
    check("re-répointage sur un projet déployé -> 200", r.status_code == 200, r.text)
    db.refresh(project)
    check("has_pending_changes passe à True sur un projet déployé", project.has_pending_changes is True)

finally:
    print("--- nettoyage ---")
    db.rollback()
    g = globals()
    pid_ = g["project"].id if "project" in g else None
    if pid_ is not None:
        db.query(ProjectEnvironmentBinding).filter(ProjectEnvironmentBinding.project_id == pid_).delete(synchronize_session=False)
        db.query(MedallionProject).filter(MedallionProject.id == pid_).delete(synchronize_session=False)
    if "airflow_instance" in g:
        db.query(AirflowInstance).filter(AirflowInstance.id == g["airflow_instance"].id).delete(synchronize_session=False)
    source_ids = [g[name].id for name in ("pg_src_1", "pg_src_2", "s3_src") if name in g]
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
