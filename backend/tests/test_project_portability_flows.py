"""Module 21 étape 10 — bundle de portabilité (connexions/couches/flux/nœuds/arêtes/paramètres),
voir project_portability.py et schemas/project_portability.py.

Service-level direct (pas de TestClient) — même esprit que test_domain_resume.py et le
test_flows_snapshot_restore.py de cette même étape : commit_import prend `create_project_fn`
en paramètre justement pour permettre ce genre de substitution, évite de déclencher le vrai
scaffold dbt/DAG en tâche de fond (hors périmètre, cf. le même choix documenté dans
test_medallion_flows_api.py) sans pour autant tester moins que le vrai chemin de code (seule la
création du PROJET/BINDING est simulée ; commit_import/copy_flow_into_project et tout ce qu'ils
appellent tournent pour de vrai).

Usage : .venv/Scripts/python.exe tests/test_project_portability_flows.py   (depuis backend/)
"""
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402

from app.core.security import encrypt_secret  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.airflow_instance import AirflowInstance, AirflowInstanceOrigin  # noqa: E402
from app.models.data_source import DataSource, DataSourceOrigin, DataSourceType  # noqa: E402
from app.models.flow import (  # noqa: E402
    Flow,
    FlowEdge,
    FlowNode,
    FlowNodeKind,
    FlowParam,
    FlowParamType,
    FlowScope,
    ProjectConnection,
    ProjectConnectionKind,
    ProjectLayer,
)
from app.models.medallion import Materialization, MedallionDataset, MedallionLayer, MedallionProject, ProjectStatus, ProjectTarget  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.server import Environment  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.schemas.medallion import ProjectCreate  # noqa: E402
from app.schemas.project_portability import ProjectImportCommit  # noqa: E402
from app.services import project_portability  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status_ = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status_}] {name}" + (f" — {detail}" if detail and not cond else ""))


def make_source(db, suffix, kind, name_prefix):
    port = {"postgresql": 5432, "minio": 9000}[kind]
    src = DataSource(
        name=f"{name_prefix}-{suffix}", type=DataSourceType(kind), origin=DataSourceOrigin.external,
        host=f"{name_prefix}.invalid", port=port, database_name="x" if kind == "postgresql" else None,
        username="x", secret_encrypted=encrypt_secret("pw"),
    )
    db.add(src)
    return src


def make_project_with_binding(db, suffix, owner_id, airflow_instance_id, warehouse_id, object_store_id, name):
    project = MedallionProject(name=name, owner_id=owner_id, dbt_project_name=f"{name.lower().replace(' ', '_')}_{suffix}", has_pending_changes=False)
    db.add(project)
    db.flush()
    binding = ProjectEnvironmentBinding(
        project_id=project.id, environment=Environment.dev, is_home=True, status=ProjectStatus.draft,
        airflow_instance_id=airflow_instance_id, object_store_source_id=object_store_id, warehouse_source_id=warehouse_id, target=ProjectTarget.dev,
    )
    db.add(binding)
    db.flush()
    return project


def fake_create_project_fn(payload: ProjectCreate, background_tasks, db, current_user):
    """Stand-in for routes.medallion.create_project — same DB effects (projet + binding home),
    zéro scaffold dbt/DAG en tâche de fond (jamais nécessaire pour tester commit_import lui-même,
    voir le même choix dans test_medallion_flows_api.py)."""
    return make_project_with_binding(db, "fake", current_user.id, payload.airflow_instance_id, payload.warehouse_source_id, payload.object_store_source_id, payload.name)


suffix = uuid.uuid4().hex[:8]
db = SessionLocal()

try:
    user = User(name="M21 Étape 10 Portability Test", email=f"m21-etape10b-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    db.flush()

    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="x", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)

    src_wh = make_source(db, suffix, "postgresql", "src-wh")
    src_minio = make_source(db, suffix, "minio", "src-minio")
    db.flush()

    source_project = make_project_with_binding(db, suffix, user.id, airflow_instance.id, src_wh.id, src_minio.id, f"Source {suffix}")

    connection = ProjectConnection(project_id=source_project.id, alias="wh", kind=ProjectConnectionKind.warehouse, data_source_id=src_wh.id)
    db.add(connection)
    db.flush()

    layer = ProjectLayer(project_id=source_project.id, name="Silver X", role=MedallionLayer.silver, position=0, target_connection_id=connection.id, target_schema="silver")
    db.add(layer)
    db.flush()

    ds1 = MedallionDataset(
        project_id=source_project.id, layer=MedallionLayer.silver, name=f"ds1_{suffix}", layer_id=layer.id,
        dbt_model_name=f"ds1_{suffix}", sql="select 1 as x", materialization=Materialization.view,
    )
    db.add(ds1)
    db.flush()
    ds2 = MedallionDataset(
        project_id=source_project.id, layer=MedallionLayer.silver, name=f"ds2_{suffix}", layer_id=layer.id, upstream_dataset_ids=[ds1.id],
        dbt_model_name=f"ds2_{suffix}", sql="select * from {{ ref('ds1_%s') }}" % suffix, materialization=Materialization.view,
    )
    db.add(ds2)
    db.flush()

    flow = Flow(project_id=source_project.id, scope=FlowScope.child, name="canvas1", layer_id=layer.id)
    db.add(flow)
    db.flush()
    node1 = FlowNode(flow_id=flow.id, kind=FlowNodeKind.DATASET, dataset_id=ds1.id, is_ghost=False)
    node2 = FlowNode(flow_id=flow.id, kind=FlowNodeKind.DATASET, dataset_id=ds2.id, is_ghost=False)
    db.add_all([node1, node2])
    db.flush()
    edge = FlowEdge(flow_id=flow.id, from_node_id=node1.id, to_node_id=node2.id)
    param = FlowParam(flow_id=flow.id, name="p1", type=FlowParamType.string, default="v1", required=True)
    db.add_all([edge, param])
    db.commit()

    # --- A : export projet entier ---
    whole_bundle = project_portability.build_export_bundle(db, source_project, dataset_ids=None)
    check("export entier : 1 connexion", len(whole_bundle.connections) == 1 and whole_bundle.connections[0].alias == "wh")
    check("export entier : 1 couche", len(whole_bundle.layers) == 1 and whole_bundle.layers[0].name == "Silver X")
    check("export entier : 1 flux", len(whole_bundle.flows) == 1 and whole_bundle.flows[0].name == "canvas1")
    check("export entier : 2 nœuds", len(whole_bundle.flow_nodes) == 2, str(whole_bundle.flow_nodes))
    check("export entier : 1 arête", len(whole_bundle.flow_edges) == 1)
    check("export entier : 1 paramètre", len(whole_bundle.flow_params) == 1)

    # --- B : export sous-ensemble (seulement ds1 — ds2 hors sélection) ---
    subset_bundle = project_portability.build_export_bundle(db, source_project, dataset_ids=[ds1.id])
    check("export sous-ensemble : flux inclus (référence ds1)", len(subset_bundle.flows) == 1)
    check("export sous-ensemble : 1 seul nœud (ds2 hors sélection)", len(subset_bundle.flow_nodes) == 1, str(subset_bundle.flow_nodes))
    check("export sous-ensemble : arête omise (un bout hors sélection)", len(subset_bundle.flow_edges) == 0)
    check("export sous-ensemble : paramètre quand même inclus", len(subset_bundle.flow_params) == 1)

    # --- C : commit_import vers un NOUVEAU projet (reconnexion d'alias fournie) ---
    dest_wh = make_source(db, suffix, "postgresql", "dest-wh")
    dest_minio = make_source(db, suffix, "minio", "dest-minio")
    db.flush()

    payload = ProjectImportCommit(
        bundle=whole_bundle, project_name=f"Imported {suffix}", dbt_project_name=f"imported_{suffix}",
        object_store_source_id=dest_minio.id, warehouse_source_id=dest_wh.id, airflow_instance_id=airflow_instance.id,
        connection_mapping={"wh": dest_wh.id},
    )
    new_project = project_portability.commit_import(db, payload, fake_create_project_fn, user, background_tasks=None)

    new_conn = db.query(ProjectConnection).filter(ProjectConnection.project_id == new_project.id, ProjectConnection.alias == "wh").one_or_none()
    check("commit_import : connexion recréée avec le bon data_source_id", new_conn is not None and new_conn.data_source_id == dest_wh.id)

    new_layer = db.query(ProjectLayer).filter(ProjectLayer.project_id == new_project.id, ProjectLayer.name == "Silver X").one_or_none()
    check("commit_import : couche recréée, connexion résolue", new_layer is not None and new_conn is not None and new_layer.target_connection_id == new_conn.id)

    new_flow = db.query(Flow).filter(Flow.project_id == new_project.id, Flow.name == "canvas1").one_or_none()
    check("commit_import : flux recréé, attaché à la couche", new_flow is not None and new_layer is not None and new_flow.layer_id == new_layer.id)

    new_nodes = db.query(FlowNode).filter(FlowNode.flow_id == new_flow.id).all() if new_flow else []
    new_dataset_names = {db.get(MedallionDataset, n.dataset_id).name for n in new_nodes if n.dataset_id}
    check("commit_import : 2 nœuds recréés, datasets remappés par nom", new_dataset_names == {ds1.name, ds2.name}, str(new_dataset_names))

    new_edges = db.query(FlowEdge).filter(FlowEdge.flow_id == new_flow.id).all() if new_flow else []
    check("commit_import : 1 arête recréée", len(new_edges) == 1)

    new_params = db.query(FlowParam).filter(FlowParam.flow_id == new_flow.id).all() if new_flow else []
    check("commit_import : 1 paramètre recréé", len(new_params) == 1 and new_params[0].name == "p1")

    # --- D : copy_flow_into_project vers un projet EXISTANT (alias absent -> mapping requis) ---
    dest_wh2 = make_source(db, suffix, "postgresql", "dest-wh2")
    db.flush()
    existing_project = make_project_with_binding(db, suffix, user.id, airflow_instance.id, dest_wh2.id, dest_minio.id, f"Existing {suffix}")

    updated = project_portability.copy_flow_into_project(db, whole_bundle, existing_project, user.id, connection_mapping={"wh": dest_wh2.id})
    check("copy_flow_into_project : projet retourné correspond", updated.id == existing_project.id)
    copied_flow = db.query(Flow).filter(Flow.project_id == existing_project.id, Flow.name == "canvas1").one_or_none()
    check("copy_flow_into_project : flux copié dans le projet existant", copied_flow is not None)

    # --- E : rejouer la même copie -> 409 avec conflits couche ET flux ---
    conflict_kinds = set()
    try:
        project_portability.copy_flow_into_project(db, whole_bundle, existing_project, user.id, connection_mapping={"wh": dest_wh2.id})
        check("conflit couche+flux : 409 levé", False, "aucune exception levée")
    except HTTPException as exc:
        conflict_kinds = {c["kind"] for c in exc.detail.get("conflicts", [])}
        check("conflit couche+flux : 409 levé", exc.status_code == 409)
    check("conflit couche+flux : kind=layer présent", "layer" in conflict_kinds, str(conflict_kinds))
    check("conflit couche+flux : kind=flow présent", "flow" in conflict_kinds, str(conflict_kinds))

    # --- F : target_layer_id force l'attache à une couche déjà existante côté destination ---
    dest_wh3 = make_source(db, suffix, "postgresql", "dest-wh3")
    db.flush()
    third_project = make_project_with_binding(db, suffix, user.id, airflow_instance.id, dest_wh3.id, dest_minio.id, f"Third {suffix}")
    pre_existing_layer = ProjectLayer(project_id=third_project.id, name="Gold Y", role=MedallionLayer.gold, position=0, target_connection_id=connection.id)
    # target_connection_id ci-dessus est un FK vers une connexion du projet SOURCE, pas de ce
    # projet — accepté sans validation ORM (pas de contrainte inter-projet sur cette FK), et
    # sans importance ici : cette couche ne sert qu'à vérifier où le FLUX s'attache, pas à
    # déployer quoi que ce soit.
    db.add(pre_existing_layer)
    db.flush()

    renamed_bundle = whole_bundle.model_copy(deep=True)
    renamed_bundle.flows[0].name = "canvas3"
    for n in renamed_bundle.flow_nodes:
        n.flow_name = "canvas3"
    for e in renamed_bundle.flow_edges:
        e.flow_name = "canvas3"
    for p in renamed_bundle.flow_params:
        p.flow_name = "canvas3"

    project_portability.copy_flow_into_project(
        db, renamed_bundle, third_project, user.id, connection_mapping={"wh": dest_wh3.id}, target_layer_id=pre_existing_layer.id,
    )
    canvas3_flow = db.query(Flow).filter(Flow.project_id == third_project.id, Flow.name == "canvas3").one_or_none()
    check("target_layer_id : flux attaché à la couche déjà existante (pas à celle du bundle)", canvas3_flow is not None and canvas3_flow.layer_id == pre_existing_layer.id)

finally:
    project_ids = [row.id for row in db.query(MedallionProject.id).filter(MedallionProject.name.like(f"%{suffix}%")).all()]
    db.query(FlowEdge).filter(FlowEdge.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(project_ids)))).delete(synchronize_session=False)
    db.query(FlowParam).filter(FlowParam.flow_id.in_(db.query(Flow.id).filter(Flow.project_id.in_(project_ids)))).delete(synchronize_session=False)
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
    print(f"{len(failures)} échec(s) : {failures}")
    sys.exit(1)
print("Tous les contrôles sont passés.")
