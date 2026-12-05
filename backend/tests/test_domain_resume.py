"""Module 21 étape 8 §2 — reprise au nœud en échec (`domain_orchestrator.resume_eligibility`/
`resume_domain_run`). Même approche que `test_domain_orchestrator.py` : réutilise de VRAIS
projets déjà en base (owner_id=1) plutôt que d'en fabriquer de nouveaux (évite tout le
bootstrap AirflowInstance/DataSource/ProjectConnection), construit les `FlowRun`/`FlowNodeRun`
directement en ORM (jamais via `start_domain_run`/`_advance_run` — aucun déclenchement Airflow
réel ici). `resume_domain_run` commite en interne (comme `start_domain_run`) : impossible de
s'appuyer sur un simple `db.rollback()` final, nettoyage explicite en `finally` comme
`test_watch_targets.py`.

Usage : .venv/Scripts/python.exe tests/test_domain_resume.py   (depuis backend/)
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.db.session import SessionLocal  # noqa: E402
from app.models.flow import (  # noqa: E402
    Flow, FlowEdge, FlowNode, FlowNodeKind, FlowNodeRun, FlowNodeRunState, FlowRun, FlowRunState,
    FlowRunTrigger, FlowScope, MedallionDomain,
)
from app.models.medallion import MedallionProject  # noqa: E402
from app.models.project_environment_binding import ProjectEnvironmentBinding  # noqa: E402
from app.models.server import Environment  # noqa: E402
from app.services import domain_orchestrator, flow_crud  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool) -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def main() -> int:
    db = SessionLocal()
    domain = None
    flow = None
    original_domain_ids: dict[int, int | None] = {}
    all_run_ids: list[int] = []
    try:
        # Ordre déterministe plutôt que l'ordre naturel Postgres (arbitraire) : les projets déjà
        # construits (active_version_id non nul) passent en tête, pour que le cas D
        # (version_drifted) ne dépende pas d'un hasard d'ordonnancement.
        candidates = db.query(MedallionProject).filter(MedallionProject.owner_id == 1).limit(30).all()
        built_ids = {
            b.project_id for b in db.query(ProjectEnvironmentBinding)
            .filter(ProjectEnvironmentBinding.project_id.in_([p.id for p in candidates]), ProjectEnvironmentBinding.environment == Environment.dev, ProjectEnvironmentBinding.active_version_id.isnot(None))
            .all()
        }
        candidates.sort(key=lambda p: p.id not in built_ids)
        projects = candidates[:4]
        check("au moins quatre projets du même propriétaire disponibles pour le test", len(projects) == 4)
        if len(projects) < 4:
            if failures:
                print(f"\n{len(failures)} FAILURE(S):", *failures, sep="\n  - ")
                return 1
            print("\nAll checks passed.")
            return 0

        p_ors, p_pmgm, p_af, p_gr = projects
        owner_id = p_ors.owner_id
        bindings = {
            p.id: db.query(ProjectEnvironmentBinding).filter(ProjectEnvironmentBinding.project_id == p.id, ProjectEnvironmentBinding.environment == Environment.dev).first()
            for p in projects
        }
        check("chaque projet a un binding dev", all(b is not None for b in bindings.values()))

        domain = MedallionDomain(name="Test Domaine Étape 8", owner_id=owner_id, default_environment=Environment.dev, max_concurrent_runs=5)
        db.add(domain)
        db.flush()
        flow = flow_crud.create_flow(db, project_id=None, domain_id=domain.id, layer_id=None, scope=FlowScope.domain, name=f"Domaine {domain.name}")

        for p in projects:
            original_domain_ids[p.id] = p.domain_id
            p.domain_id = domain.id
        db.flush()

        n_ors = flow_crud.add_node(db, flow, kind=FlowNodeKind.PROJECT, ref_project_id=p_ors.id)
        n_pmgm = flow_crud.add_node(db, flow, kind=FlowNodeKind.PROJECT, ref_project_id=p_pmgm.id)
        n_af = flow_crud.add_node(db, flow, kind=FlowNodeKind.PROJECT, ref_project_id=p_af.id)
        n_gr = flow_crud.add_node(db, flow, kind=FlowNodeKind.PROJECT, ref_project_id=p_gr.id)
        flow_crud.add_edge(db, flow, n_ors.id, n_gr.id)
        flow_crud.add_edge(db, flow, n_pmgm.id, n_gr.id)
        flow_crud.add_edge(db, flow, n_af.id, n_gr.id)
        db.flush()

        # --- Cas A : reprise valide — ORS/PMGM success (version inchangée) copiés tels quels,
        # AF (failed) et GR (upstream_failed, jamais tenté) redeviennent pending.
        old_run = FlowRun(flow_id=flow.id, environment=Environment.dev, trigger=FlowRunTrigger.manual, triggered_by=owner_id, state=FlowRunState.failed, started_at=_now() - timedelta(minutes=5), finished_at=_now())
        db.add(old_run)
        db.flush()
        all_run_ids.append(old_run.id)
        db.add(FlowNodeRun(flow_run_id=old_run.id, node_id=n_ors.id, state=FlowNodeRunState.success, resolved_version_id=bindings[p_ors.id].active_version_id, attempt=1, started_at=old_run.started_at, finished_at=old_run.finished_at))
        db.add(FlowNodeRun(flow_run_id=old_run.id, node_id=n_pmgm.id, state=FlowNodeRunState.success, resolved_version_id=bindings[p_pmgm.id].active_version_id, attempt=1, started_at=old_run.started_at, finished_at=old_run.finished_at))
        db.add(FlowNodeRun(flow_run_id=old_run.id, node_id=n_af.id, state=FlowNodeRunState.failed, resolved_version_id=bindings[p_af.id].active_version_id, attempt=1, error="boom", started_at=old_run.started_at, finished_at=old_run.finished_at))
        db.add(FlowNodeRun(flow_run_id=old_run.id, node_id=n_gr.id, state=FlowNodeRunState.upstream_failed, attempt=1, finished_at=old_run.finished_at))
        db.flush()

        ok, reason = domain_orchestrator.resume_eligibility(db, old_run)
        check("resume_eligibility : run en échec, versions inchangées -> éligible", ok and reason is None)

        new_run = domain_orchestrator.resume_domain_run(db, old_run, triggered_by=owner_id)
        all_run_ids.append(new_run.id)
        check("resume_domain_run : nouveau FlowRun running", new_run.state == FlowRunState.running)
        check("resume_domain_run : root_run_id chaîné sur l'original", new_run.root_run_id == old_run.id)
        check("resume_domain_run : parent_run_id == run repris", new_run.parent_run_id == old_run.id)

        new_node_runs = {nr.node_id: nr for nr in db.query(FlowNodeRun).filter(FlowNodeRun.flow_run_id == new_run.id).all()}
        check("resume : 4 FlowNodeRun créés pour le nouveau run", len(new_node_runs) == 4)
        check("resume : ORS (success, version inchangée) copié tel quel", new_node_runs[n_ors.id].state == FlowNodeRunState.success and new_node_runs[n_ors.id].attempt == 1)
        check("resume : PMGM (success, version inchangée) copié tel quel", new_node_runs[n_pmgm.id].state == FlowNodeRunState.success and new_node_runs[n_pmgm.id].attempt == 1)
        check("resume : AF (failed) redevient pending avec attempt+1", new_node_runs[n_af.id].state == FlowNodeRunState.pending and new_node_runs[n_af.id].attempt == 2)
        check("resume : GR (upstream_failed) redevient pending, attempt inchangé (jamais tenté)", new_node_runs[n_gr.id].state == FlowNodeRunState.pending and new_node_runs[n_gr.id].attempt == 1)

        # --- Cas B : une tentative plus récente existe déjà -> on ne peut plus reprendre l'ancienne.
        ok, reason = domain_orchestrator.resume_eligibility(db, old_run)
        check("resume_eligibility : une tentative plus récente existe déjà -> not_latest_attempt", ok is False and reason == "not_latest_attempt")
        raised = False
        try:
            domain_orchestrator.resume_domain_run(db, old_run, triggered_by=owner_id)
        except domain_orchestrator.DomainOrchestratorError as exc:
            raised = True
            check("resume_domain_run : lève DomainOrchestratorError(not_latest_attempt)", exc.code == "not_latest_attempt")
        check("resume_domain_run : refus de reprendre une tentative dépassée", raised)

        # --- Cas C : run pas en échec -> pas éligible.
        success_run = FlowRun(flow_id=flow.id, environment=Environment.dev, trigger=FlowRunTrigger.manual, state=FlowRunState.success, started_at=_now(), finished_at=_now())
        db.add(success_run)
        db.flush()
        all_run_ids.append(success_run.id)
        ok, reason = domain_orchestrator.resume_eligibility(db, success_run)
        check("resume_eligibility : run non en échec -> not_failed", ok is False and reason == "not_failed")
        raised = False
        try:
            domain_orchestrator.resume_domain_run(db, success_run)
        except domain_orchestrator.DomainOrchestratorError as exc:
            raised = True
            check("resume_domain_run : lève DomainOrchestratorError(not_failed)", exc.code == "not_failed")
        check("resume_domain_run : refus de reprendre un run non en échec", raised)

        # --- Cas D : un nœud success a un resolved_version_id qui ne correspond plus au binding
        # actuel (projet redéployé depuis) -> tout ou rien, reprise bloquée. `resolved_version_id`
        # est une FK vers medallion_versions : on force le désaccord avec None plutôt qu'un id
        # fabriqué (qui violerait la contrainte), sur le premier projet déjà construit
        # (active_version_id non nul) parmi les quatre.
        drift_project_id = next((p.id for p in projects if bindings[p.id].active_version_id is not None), None)
        if drift_project_id is None:
            print("[SKIP] version_drifted — aucun des 4 projets de test n'a de version active_version_id")
        else:
            drift_node = {n_ors.ref_project_id: n_ors, n_pmgm.ref_project_id: n_pmgm, n_af.ref_project_id: n_af, n_gr.ref_project_id: n_gr}[drift_project_id]
            other_node = n_af if drift_node is not n_af else n_ors
            drift_run = FlowRun(flow_id=flow.id, environment=Environment.dev, trigger=FlowRunTrigger.manual, state=FlowRunState.failed, started_at=_now() - timedelta(minutes=5), finished_at=_now())
            db.add(drift_run)
            db.flush()
            all_run_ids.append(drift_run.id)
            db.add(FlowNodeRun(flow_run_id=drift_run.id, node_id=drift_node.id, state=FlowNodeRunState.success, resolved_version_id=None, attempt=1, finished_at=drift_run.finished_at))
            db.add(FlowNodeRun(flow_run_id=drift_run.id, node_id=other_node.id, state=FlowNodeRunState.failed, attempt=1, finished_at=drift_run.finished_at))
            db.flush()
            ok, reason = domain_orchestrator.resume_eligibility(db, drift_run)
            check("resume_eligibility : resolved_version_id ne correspond plus au binding actuel -> version_drifted", ok is False and reason == "version_drifted")
            raised = False
            try:
                domain_orchestrator.resume_domain_run(db, drift_run)
            except domain_orchestrator.DomainOrchestratorError as exc:
                raised = True
                check("resume_domain_run : lève DomainOrchestratorError(version_drifted)", exc.code == "version_drifted")
            check("resume_domain_run : refus de reprendre un run avec une version dérivée (tout ou rien)", raised)
    finally:
        print("--- nettoyage ---")
        db.rollback()
        if flow is not None:
            flow_ids = [flow.id]
            run_ids = [r.id for r in db.query(FlowRun.id).filter(FlowRun.flow_id.in_(flow_ids)).all()]
            if run_ids:
                db.query(FlowNodeRun).filter(FlowNodeRun.flow_run_id.in_(run_ids)).delete(synchronize_session=False)
                db.query(FlowRun).filter(FlowRun.id.in_(run_ids)).delete(synchronize_session=False)
            db.query(FlowEdge).filter(FlowEdge.flow_id.in_(flow_ids)).delete(synchronize_session=False)
            db.query(FlowNode).filter(FlowNode.flow_id.in_(flow_ids)).delete(synchronize_session=False)
            db.query(Flow).filter(Flow.id.in_(flow_ids)).delete(synchronize_session=False)
        for pid, original in original_domain_ids.items():
            db.query(MedallionProject).filter(MedallionProject.id == pid).update({"domain_id": original}, synchronize_session=False)
        if domain is not None:
            db.query(MedallionDomain).filter(MedallionDomain.id == domain.id).delete(synchronize_session=False)
        db.commit()
        db.close()

    if failures:
        print(f"\n{len(failures)} FAILURE(S):", *failures, sep="\n  - ")
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
