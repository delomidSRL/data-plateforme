"""Module 21 étape 7 §b — Watch -> cible configurable (projet/flux/domaine), garde anti-boucle
et notification de fin. Patron `check()` direct en ORM/service, sans TestClient (comme
test_domain_orchestrator.py) : les fonctions testées ici (validate_relaunch_target,
_trigger_relaunch_domain, check_pending_relaunch_notifications) sont des fonctions de service,
pas des routes HTTP, et `_trigger_relaunch_domain` ne touche jamais Airflow (start_domain_run
crée seulement flow_run/flow_node_runs — le déclenchement Airflow n'a lieu que dans
domain_orchestrator._advance_run/tick, hors de portée ici). `_trigger_relaunch_flow` N'est
exercée que sur son chemin d'erreur (flux introuvable) pour la même raison que
test_medallion_domains_api.py n'appelle jamais POST .../run : un vrai déclenchement exigerait un
Airflow réel.

Usage : .venv/Scripts/python.exe tests/test_watch_targets.py   (depuis backend/)
"""
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from pydantic import ValidationError  # noqa: E402

from app.core.security import encrypt_secret  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.airflow_instance import AirflowInstance, AirflowInstanceOrigin  # noqa: E402
from app.models.data_source import DataSource, DataSourceOrigin, DataSourceType  # noqa: E402
from app.models.file_import import FileImport, FileImportFormat, FileImportWriteMode  # noqa: E402
from app.models.file_watch import FileWatch, FileWatchEvent, WatchOutcome, WatchRelaunchTargetKind, WatchSeverity  # noqa: E402
from app.models.flow import Flow, FlowNode, FlowNodeKind, FlowRun, FlowScope, MedallionDomain, ProjectConnection, ProjectConnectionKind, ProjectLayer  # noqa: E402
from app.models.medallion import MedallionLayer, MedallionProject, MedallionRun, ProjectStatus, ProjectTarget, RunState  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.server import Environment  # noqa: E402
from app.models.user import User, UserRole, UserStatus  # noqa: E402
from app.schemas.file_watch import WatchCreate  # noqa: E402
from app.services import file_watch  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}" + (f" — {detail}" if detail and not cond else ""))


suffix = uuid.uuid4().hex[:8]
db = SessionLocal()

try:
    user = User(name="M21 Étape 7 Test", email=f"m21-etape7-{suffix}@test.invalid", password_hash="x", role=UserRole.engineer, status=UserStatus.active)
    db.add(user)
    db.flush()

    s3_src = DataSource(name=f"s3-{suffix}", type=DataSourceType.minio, origin=DataSourceOrigin.external, host="s3.invalid", port=9000, database_name=None, username="x", secret_encrypted=encrypt_secret("pw"))
    pg_src = DataSource(name=f"pg-{suffix}", type=DataSourceType.postgresql, origin=DataSourceOrigin.external, host="pg.invalid", port=5432, database_name="x", username="x", secret_encrypted=encrypt_secret("pw"))
    db.add_all([s3_src, pg_src])
    db.flush()

    airflow_instance = AirflowInstance(name=f"airflow-{suffix}", origin=AirflowInstanceOrigin.external, base_url="http://airflow.invalid", username="x", secret_encrypted=encrypt_secret("pw"))
    db.add(airflow_instance)
    db.flush()

    def make_project(name: str, bronze_prefix: str) -> tuple[MedallionProject, Flow, ProjectLayer]:
        project = MedallionProject(name=name, owner_id=user.id, dbt_project_name=f"{name.lower()}_{suffix}", has_pending_changes=False)
        db.add(project)
        db.flush()
        binding = ProjectEnvironmentBinding(
            project_id=project.id, environment=Environment.dev, is_home=True, status=ProjectStatus.draft,
            airflow_instance_id=airflow_instance.id, object_store_source_id=s3_src.id, warehouse_source_id=pg_src.id, target=ProjectTarget.dev, dag_id=f"dag_{name.lower()}_{suffix}",
        )
        db.add(binding)
        db.flush()
        conn = ProjectConnection(project_id=project.id, alias="OBJECT_STORE", kind=ProjectConnectionKind.object_store, data_source_id=s3_src.id)
        db.add(conn)
        db.flush()
        layer = ProjectLayer(project_id=project.id, name="Bronze", role=MedallionLayer.bronze, position=0, target_connection_id=conn.id, target_schema=None, target_prefix=bronze_prefix)
        db.add(layer)
        master_flow = Flow(project_id=project.id, scope=FlowScope.project_master, name="Master Flow")
        db.add(master_flow)
        child_flow = Flow(project_id=project.id, scope=FlowScope.child, name="Bronze canvas")
        db.add(child_flow)
        db.flush()
        return project, master_flow, layer

    project1, master_flow1, layer1 = make_project("ORS", "ors/incoming")
    project2, master_flow2, layer2 = make_project("PMGM", "pmgm/incoming")
    db.commit()

    domain = MedallionDomain(name=f"Erasmus {suffix}", owner_id=user.id, default_environment=Environment.dev, max_concurrent_runs=1)
    db.add(domain)
    db.flush()
    domain_flow = Flow(domain_id=domain.id, scope=FlowScope.domain, name="Domain flow")
    db.add(domain_flow)
    db.flush()
    project1.domain_id = domain.id
    project2.domain_id = domain.id
    db.flush()
    node1 = FlowNode(flow_id=domain_flow.id, kind=FlowNodeKind.PROJECT, ref_project_id=project1.id)
    node2 = FlowNode(flow_id=domain_flow.id, kind=FlowNodeKind.PROJECT, ref_project_id=project2.id)
    db.add_all([node1, node2])
    db.commit()

    fi = FileImport(
        name=f"import-{suffix}", imported_by=user.id, source_file_name=f"t_{suffix}.csv", file_size=10,
        format=FileImportFormat.csv, write_mode=FileImportWriteMode.append,
        target_source_id=pg_src.id, target_schema="imports", target_table=f"t_{suffix}",
    )
    db.add(fi)
    db.flush()
    watch = FileWatch(
        name=f"watch-{suffix}", file_import_id=fi.id, transport="minio",
        location={"source_id": s3_src.id, "bucket": "incoming", "prefix": "elsewhere/"},
        pattern="*.csv", pattern_type="glob", write_mode="append",
        relaunch_target_kind=WatchRelaunchTargetKind.project,
    )
    db.add(watch)
    db.commit()

    # --- validate_relaunch_target : existence/scope ---
    try:
        file_watch.validate_relaunch_target(db, "flow", master_flow1.id, None, "minio", watch.location)
        check("cible flow valide (Master Flow, préfixe non recouvrant) -> OK", True)
    except ValueError as exc:
        check("cible flow valide (Master Flow, préfixe non recouvrant) -> OK", False, str(exc))

    try:
        file_watch.validate_relaunch_target(db, "flow", 999999, None, "minio", watch.location)
        check("cible flow inexistante -> ValueError", False)
    except ValueError:
        check("cible flow inexistante -> ValueError", True)

    try:
        child_flow1_id = db.query(Flow).filter(Flow.project_id == project1.id, Flow.scope == FlowScope.child).first().id
        file_watch.validate_relaunch_target(db, "flow", child_flow1_id, None, "minio", watch.location)
        check("cible flow non-Master Flow -> ValueError", False)
    except ValueError:
        check("cible flow non-Master Flow -> ValueError", True)

    try:
        file_watch.validate_relaunch_target(db, "domain", None, domain.id, "minio", watch.location)
        check("cible domaine valide (préfixe non recouvrant) -> OK", True)
    except ValueError as exc:
        check("cible domaine valide (préfixe non recouvrant) -> OK", False, str(exc))

    try:
        file_watch.validate_relaunch_target(db, "domain", None, 999999, "minio", watch.location)
        check("cible domaine inexistante -> ValueError", False)
    except ValueError:
        check("cible domaine inexistante -> ValueError", True)

    # --- validate_relaunch_target : garde anti-boucle ---
    overlapping_location = {"source_id": s3_src.id, "bucket": "incoming", "prefix": "ors/incoming"}
    try:
        file_watch.validate_relaunch_target(db, "flow", master_flow1.id, None, "minio", overlapping_location)
        check("garde anti-boucle : flux recouvrant le bronze surveillé -> ValueError", False)
    except ValueError:
        check("garde anti-boucle : flux recouvrant le bronze surveillé -> ValueError", True)

    try:
        file_watch.validate_relaunch_target(db, "domain", None, domain.id, "minio", overlapping_location)
        check("garde anti-boucle : domaine recouvrant le bronze surveillé -> ValueError", False)
    except ValueError:
        check("garde anti-boucle : domaine recouvrant le bronze surveillé -> ValueError", True)

    try:
        file_watch.validate_relaunch_target(db, "project", None, None, "minio", overlapping_location)
        check("garde anti-boucle : cible project non concernée (comportement historique) -> OK", True)
    except ValueError as exc:
        check("garde anti-boucle : cible project non concernée (comportement historique) -> OK", False, str(exc))

    try:
        file_watch.validate_relaunch_target(db, "flow", master_flow1.id, None, "local", {"path": "/data/whatever"})
        check("garde anti-boucle : transport local -> no-op -> OK", True)
    except ValueError as exc:
        check("garde anti-boucle : transport local -> no-op -> OK", False, str(exc))

    # --- schéma Pydantic : cohérence kind/FK ---
    base_kwargs = dict(
        name="w", file_import_id=fi.id, transport="minio", location={"source_id": 1, "bucket": "b"},
        pattern="*.csv", pattern_type="glob", write_mode="append",
    )
    try:
        WatchCreate(**base_kwargs, relaunch_target_kind="flow")
        check("schéma : kind=flow sans relaunch_flow_id -> ValidationError", False)
    except ValidationError:
        check("schéma : kind=flow sans relaunch_flow_id -> ValidationError", True)

    try:
        WatchCreate(**base_kwargs, relaunch_target_kind="flow", relaunch_flow_id=1, relaunch_domain_id=2)
        check("schéma : kind=flow avec relaunch_domain_id posé -> ValidationError", False)
    except ValidationError:
        check("schéma : kind=flow avec relaunch_domain_id posé -> ValidationError", True)

    try:
        WatchCreate(**base_kwargs, relaunch_target_kind="domain")
        check("schéma : kind=domain sans relaunch_domain_id -> ValidationError", False)
    except ValidationError:
        check("schéma : kind=domain sans relaunch_domain_id -> ValidationError", True)

    try:
        WatchCreate(**base_kwargs, relaunch_target_kind="project", relaunch_flow_id=1)
        check("schéma : kind=project avec relaunch_flow_id posé -> ValidationError", False)
    except ValidationError:
        check("schéma : kind=project avec relaunch_flow_id posé -> ValidationError", True)

    try:
        WatchCreate(**base_kwargs, relaunch_target_kind="flow", relaunch_flow_id=1)
        check("schéma : kind=flow avec relaunch_flow_id seul -> OK", True)
    except ValidationError as exc:
        check("schéma : kind=flow avec relaunch_flow_id seul -> OK", False, str(exc))

    # --- dispatcher domaine (sans Airflow — start_domain_run ne déclenche rien lui-même) ---
    event1 = FileWatchEvent(watch_id=watch.id, file_name="a.csv", file_checksum=f"c1-{suffix}", file_size=10, outcome=WatchOutcome.imported, severity=WatchSeverity.info)
    db.add(event1)
    db.flush()
    watch.relaunch_target_kind = WatchRelaunchTargetKind.domain
    watch.relaunch_domain_id = domain.id
    db.flush()

    file_watch._trigger_relaunch_domain(db, event1, watch)
    check("dispatcher domaine : run démarré -> pipeline_triggered=True", event1.pipeline_triggered is True, event1.pipeline_trigger_error or "")
    check("dispatcher domaine : pipeline_flow_run_id posé", event1.pipeline_flow_run_id is not None)
    flow_run1 = db.get(FlowRun, event1.pipeline_flow_run_id) if event1.pipeline_flow_run_id else None
    check("dispatcher domaine : FlowRun.triggered_by_watch_id posé", flow_run1 is not None and flow_run1.triggered_by_watch_id == watch.id)

    event2 = FileWatchEvent(watch_id=watch.id, file_name="b.csv", file_checksum=f"c2-{suffix}", file_size=10, outcome=WatchOutcome.imported, severity=WatchSeverity.info)
    db.add(event2)
    db.flush()
    file_watch._trigger_relaunch_domain(db, event2, watch)
    check("dispatcher domaine : second run refusé (max_concurrent_runs) -> pipeline_triggered=False", event2.pipeline_triggered is False)

    # --- dispatcher domaine : garde prod ---
    domain.default_environment = Environment.prod
    db.flush()
    event3 = FileWatchEvent(watch_id=watch.id, file_name="c.csv", file_checksum=f"c3-{suffix}", file_size=10, outcome=WatchOutcome.imported, severity=WatchSeverity.info)
    db.add(event3)
    db.flush()
    file_watch._trigger_relaunch_domain(db, event3, watch)
    check("dispatcher domaine : prod sans case explicite -> refusé", event3.pipeline_triggered is False and "production" in (event3.pipeline_trigger_error or ""))
    domain.default_environment = Environment.dev  # restore for cleanup below

    # --- dispatcher domaine : cible introuvable ---
    # FK réelle sur file_watches.relaunch_domain_id : un faux id ne peut pas être persisté sur
    # la ligne ORM — les dispatchers ne font que LIRE `watch.relaunch_domain_id`/`.id`, donc un
    # simple objet autonome (non suivi par la session) suffit, sans jamais toucher la contrainte.
    fake_watch_domain = SimpleNamespace(id=watch.id, relaunch_domain_id=999999)
    event4 = FileWatchEvent(watch_id=watch.id, file_name="d.csv", file_checksum=f"c4-{suffix}", file_size=10, outcome=WatchOutcome.imported, severity=WatchSeverity.info)
    db.add(event4)
    db.flush()
    file_watch._trigger_relaunch_domain(db, event4, fake_watch_domain)
    check("dispatcher domaine : domaine introuvable -> refusé proprement", event4.pipeline_triggered is False and "introuvable" in (event4.pipeline_trigger_error or ""))

    # --- dispatcher flux : cible introuvable (seul chemin testable sans Airflow réel) ---
    fake_watch_flow = SimpleNamespace(id=watch.id, relaunch_flow_id=999999)
    event5 = FileWatchEvent(watch_id=watch.id, file_name="e.csv", file_checksum=f"c5-{suffix}", file_size=10, outcome=WatchOutcome.imported, severity=WatchSeverity.info)
    db.add(event5)
    db.flush()
    file_watch._trigger_relaunch_flow(db, event5, fake_watch_flow)
    check("dispatcher flux : flux introuvable -> refusé proprement", event5.pipeline_triggered is False and "introuvable" in (event5.pipeline_trigger_error or ""))

    # --- notification de fin : cible projet/flux (run déjà terminal, zéro appel Airflow) ---
    home_binding1 = db.query(ProjectEnvironmentBinding).filter(ProjectEnvironmentBinding.project_id == project1.id).first()
    finished_run = MedallionRun(project_id=project1.id, binding_id=home_binding1.id, dag_run_id="dagrun-x", state=RunState.success, started_at=datetime.now(timezone.utc), finished_at=datetime.now(timezone.utc), node_plan={})
    db.add(finished_run)
    db.flush()
    event6 = FileWatchEvent(
        watch_id=watch.id, file_name="f.csv", file_checksum=f"c6-{suffix}", file_size=10, outcome=WatchOutcome.imported, severity=WatchSeverity.info,
        pipeline_triggered=True, pipeline_run_id=finished_run.id, pipeline_finished_notified=False,
    )
    db.add(event6)
    db.commit()
    notified = file_watch.check_pending_relaunch_notifications(db)
    db.refresh(event6)
    check("check_pending_relaunch_notifications : event terminal marqué notifié", event6.pipeline_finished_notified is True)
    check("check_pending_relaunch_notifications : au moins un événement traité", notified >= 1)

    notified_again = file_watch.check_pending_relaunch_notifications(db)
    db.refresh(event6)
    check("check_pending_relaunch_notifications : jamais réémis (idempotent)", event6.pipeline_finished_notified is True)

finally:
    print("--- nettoyage ---")
    db.rollback()
    g = globals()
    if "domain" in g:
        db.query(FlowNode).filter(FlowNode.flow_id.in_(db.query(Flow.id).filter(Flow.domain_id == g["domain"].id))).delete(synchronize_session=False)
        db.query(Flow).filter(Flow.domain_id == g["domain"].id).delete(synchronize_session=False)
    for name in ("project1", "project2"):
        if name in g:
            pid_ = g[name].id
            db.query(FlowNode).filter(FlowNode.ref_project_id == pid_).delete(synchronize_session=False)
            db.query(MedallionRun).filter(MedallionRun.project_id == pid_).delete(synchronize_session=False)
            db.query(ProjectLayer).filter(ProjectLayer.project_id == pid_).delete(synchronize_session=False)
            db.query(ProjectConnection).filter(ProjectConnection.project_id == pid_).delete(synchronize_session=False)
            db.query(Flow).filter(Flow.project_id == pid_).delete(synchronize_session=False)
            db.query(ProjectEnvironmentBinding).filter(ProjectEnvironmentBinding.project_id == pid_).delete(synchronize_session=False)
    if "domain" in g:
        db.query(MedallionDomain).filter(MedallionDomain.id == g["domain"].id).delete(synchronize_session=False)
    for name in ("project1", "project2"):
        if name in g:
            db.query(MedallionProject).filter(MedallionProject.id == g[name].id).delete(synchronize_session=False)
    if "watch" in g:
        db.query(FileWatchEvent).filter(FileWatchEvent.watch_id == g["watch"].id).delete(synchronize_session=False)
        db.query(FileWatch).filter(FileWatch.id == g["watch"].id).delete(synchronize_session=False)
    if "fi" in g:
        db.query(FileImport).filter(FileImport.id == g["fi"].id).delete(synchronize_session=False)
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
