"""Module 21 — correctif pré-recette : un dataset créé depuis l'onglet Code (un fichier .sql
ajouté sous models/silver/ ou models/gold/ sans jamais passer par le formulaire visuel) prenait
`layer_id`/`flow_id` NULL et n'avait aucun FlowNode — invisible dans tous les canvas, y compris
le canvas par défaut de sa couche (contrairement à un dataset créé par le formulaire, déjà
rattaché depuis le point 1 de ce correctif — voir medallion_crud._attach_dataset_to_canvas).
`workspace_sync.sync()` appelle maintenant cette même fonction pour tout NOUVEAU dataset qu'il
découvre (jamais pour un dataset déjà existant — un retrait explicite du canvas, point 3, ne doit
pas être annulé par la prochaine sauvegarde du Code tab).

Exécute un vrai `dbt parse` (sous-processus, voir workspace_sync._run_dbt_parse) — plus lent
qu'un test unitaire, mais c'est le seul moyen de vérifier ce chemin réellement exercé par le
Code tab plutôt qu'un stand-in qui masquerait une régression dans sync() lui-même.

Pas de pytest dans ce dépôt (voir requirements.txt) — script autonome, même patron `check()`
que test_flow_bootstrap.py.

Usage : .venv/Scripts/python.exe tests/test_workspace_sync_canvas_attach.py   (depuis backend/)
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
from app.models.flow import Flow, FlowEdge, FlowNode, ProjectConnection, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionDataset  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.project_file import ProjectFile  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.schemas.medallion import ProjectCreate  # noqa: E402
from app.services import workspace, workspace_sync  # noqa: E402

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
    user = User(name="M21 workspace_sync Test", email=f"m21-wssync-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    pg_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="dp", username="dp", secret_encrypted=encrypt_secret("pw"))
    minio_src = DataSource(name=f"minio-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="dp", secret_encrypted=encrypt_secret("pw"))
    db.add_all([pg_src, minio_src])
    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="dp", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    project = create_project(
        ProjectCreate(name=f"WsSync {suffix}", object_store_source_id=minio_src.id, warehouse_source_id=pg_src.id, airflow_instance_id=airflow_instance.id, dbt_project_name=f"wssync_{suffix}"),
        _NoopBackgroundTasks(), db, user,
    )
    db.commit()

    # Backfill paresseux du workspace (même appel que GET /workspace/tree au premier accès)
    # — seed dbt_project.yml/packages.yml/profiles-shape nécessaires à un `dbt parse` réel.
    changed = workspace.materialize_if_empty(db, project, [])
    db.commit()
    check("setup: workspace matérialisé (dbt_project.yml etc.)", changed)

    model_name = f"wssync_model_{suffix}"
    h = workspace.hash_content("select 1 as x")
    db.add(ProjectFile(
        project_id=project.id, path=f"models/silver/{model_name}.sql", content="select 1 as x",
        content_hash=h, base_content=None, base_hash=None, generator=None, dataset_id=None, version=1,
    ))
    db.commit()

    result = workspace_sync.sync(db, project)
    check("sync: dbt parse réussi", result.ok, "; ".join(e.message for e in result.errors[:3]) if not result.ok else "")
    db.commit()

    ds = db.query(MedallionDataset).filter(MedallionDataset.project_id == project.id, MedallionDataset.dbt_model_name == model_name).first()
    check("sync: le dataset du nouveau fichier a bien été créé", ds is not None)
    if ds is not None:
        check("attach: layer_id posé", ds.layer_id is not None)
        check("attach: flow_id posé", ds.flow_id is not None)
        node = db.query(FlowNode).filter(FlowNode.dataset_id == ds.id, FlowNode.is_ghost.is_(False)).first()
        check("attach: un FlowNode propriétaire existe pour ce dataset", node is not None)
        if node is not None and ds.flow_id is not None:
            check("attach: le FlowNode est bien sur le canvas (flow_id) du dataset", node.flow_id == ds.flow_id)
        if ds.layer_id is not None:
            layer = db.get(ProjectLayer, ds.layer_id)
            check("attach: la couche résolue a le même rôle que le dataset (silver)", layer is not None and layer.role.value == "silver")

finally:
    db.rollback()
    project_ids = [row.id for row in db.query(__import__("app.models.medallion", fromlist=["MedallionProject"]).MedallionProject.id).filter(
        __import__("app.models.medallion", fromlist=["MedallionProject"]).MedallionProject.name.like(f"%{suffix}%")
    ).all()]
    db.query(FlowEdge).filter(FlowEdge.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(project_ids)))).delete(synchronize_session=False)
    db.query(FlowNode).filter(FlowNode.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(project_ids)))).delete(synchronize_session=False)
    db.query(Flow).filter(Flow.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(ProjectFile).filter(ProjectFile.project_id.in_(project_ids)).delete(synchronize_session=False)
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
