"""Module 21 étape 6 — vérifications ciblées de l'orchestrateur inter-projets
(`app.services.domain_orchestrator`) : fonctions pures (parallélisme, cascade upstream_failed,
agrégat d'état) sans DB, puis `start_domain_run`/anti-concurrence/validation de portée domaine
sur la base de dev réelle (rollback systématique, jamais de commit, aucun déclenchement Airflow
réel — le polling/trigger live est une vérification manuelle, voir le plan de l'étape 6).

Usage : .venv/Scripts/python.exe tests/test_domain_orchestrator.py   (depuis backend/)
"""
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.flow import FlowNodeKind, FlowNodeRunState, FlowRunState, FlowRunTrigger  # noqa: E402
from app.models.medallion import MedallionProject  # noqa: E402
from app.models.server import Environment  # noqa: E402
from app.services import domain_orchestrator, flow_crud  # noqa: E402
from app.models.flow import FlowScope, MedallionDomain  # noqa: E402

failures: list[str] = []


def check(name: str, cond: bool) -> None:
    status = "OK" if cond else "FAIL"
    if not cond:
        failures.append(name)
    print(f"[{status}] {name}")


def check_pure_functions() -> None:
    S = FlowNodeRunState

    # Parallélisme : deux racines sans arête entre elles sont TOUTES DEUX éligibles au même
    # passage (DoD "démarrent en même temps").
    eligible, upstream = domain_orchestrator.compute_advance(
        [1, 2], [], {1: S.pending, 2: S.pending},
    )
    check("compute_advance : deux racines indépendantes -> toutes deux éligibles au même passage", eligible == {1, 2} and upstream == set())

    # Un nœud en attente d'un prédécesseur encore pending reste pending (ni éligible, ni
    # upstream_failed) — seule la racine (A, sans prédécesseur) est éligible.
    eligible, upstream = domain_orchestrator.compute_advance(
        [1, 2], [(1, 2)], {1: S.pending, 2: S.pending},
    )
    check("compute_advance : B attend A encore pending -> B ni éligible ni upstream_failed", 2 not in eligible and 2 not in upstream)
    check("compute_advance : A sans prédécesseur -> A éligible", eligible == {1})

    # Un prédécesseur success rend le successeur éligible.
    eligible, upstream = domain_orchestrator.compute_advance(
        [1, 2], [(1, 2)], {1: S.success, 2: S.pending},
    )
    check("compute_advance : A success -> B éligible", eligible == {2})

    # Cascade upstream_failed : A failed -> B (dépend de A) bascule upstream_failed, jamais
    # éligible.
    eligible, upstream = domain_orchestrator.compute_advance(
        [1, 2], [(1, 2)], {1: S.failed, 2: S.pending},
    )
    check("compute_advance : A failed -> B upstream_failed", upstream == {2} and eligible == set())

    # upstream_failed se propage aussi (A upstream_failed déjà posé -> B aussi).
    eligible, upstream = domain_orchestrator.compute_advance(
        [1, 2], [(1, 2)], {1: S.upstream_failed, 2: S.pending},
    )
    check("compute_advance : A déjà upstream_failed -> B upstream_failed aussi", upstream == {2})

    # Un nœud déjà terminal (success/failed/running) n'est jamais redécidé.
    eligible, upstream = domain_orchestrator.compute_advance(
        [1, 2], [(1, 2)], {1: S.failed, 2: S.running},
    )
    check("compute_advance : un nœud déjà running n'est jamais reclassé", eligible == set() and upstream == set())

    # Agrégat : encore running si au moins un pending/running.
    check("aggregate_run_state : au moins un pending -> None (running)", domain_orchestrator.aggregate_run_state([S.success, S.pending]) is None)
    check("aggregate_run_state : au moins un running -> None (running)", domain_orchestrator.aggregate_run_state([S.success, S.running]) is None)
    check("aggregate_run_state : tout success -> success", domain_orchestrator.aggregate_run_state([S.success, S.success]) == FlowRunState.success)
    check("aggregate_run_state : un failed parmi des success -> failed", domain_orchestrator.aggregate_run_state([S.success, S.failed]) == FlowRunState.failed)
    check("aggregate_run_state : un upstream_failed parmi des success -> failed", domain_orchestrator.aggregate_run_state([S.success, S.upstream_failed]) == FlowRunState.failed)


def main() -> int:
    check_pure_functions()

    db = SessionLocal()
    try:
        projects = db.query(MedallionProject).filter(MedallionProject.owner_id == 1).limit(2).all()
        check("au moins deux projets du même propriétaire disponibles pour le test", len(projects) == 2)
        if len(projects) < 2:
            db.rollback()
            if failures:
                print(f"\n{len(failures)} FAILURE(S):", *failures, sep="\n  - ")
                return 1
            print("\nAll checks passed.")
            return 0
        p1, p2 = projects
        owner_id = p1.owner_id

        domain = MedallionDomain(name="Test Domaine Étape 6", owner_id=owner_id, default_environment=Environment.dev, max_concurrent_runs=1)
        db.add(domain)
        db.flush()
        flow = flow_crud.create_flow(db, project_id=None, domain_id=domain.id, layer_id=None, scope=FlowScope.domain, name=f"Domaine {domain.name}")
        check("Flow(scope=domain) créé pour le domaine de test", flow.domain_id == domain.id)

        # --- validate_domain_node_scope, câblée dans flow_crud.add_node ---
        raised = False
        try:
            flow_crud.add_node(db, flow, kind=FlowNodeKind.PROJECT, ref_project_id=p1.id)
        except HTTPException as exc:
            raised = True
            check("nœud PROJECT refusé pour un projet non rattaché au domaine -> 422 invalid_scope", exc.status_code == 422 and exc.detail.get("code") == "invalid_scope")
        check("nœud PROJECT refusé tant que le projet n'est pas rattaché", raised)

        # rattachement (en session, jamais commité)
        original_domain_ids = {p1.id: p1.domain_id, p2.id: p2.domain_id}
        p1.domain_id = domain.id
        p2.domain_id = domain.id
        db.flush()

        node1 = flow_crud.add_node(db, flow, kind=FlowNodeKind.PROJECT, ref_project_id=p1.id)
        node2 = flow_crud.add_node(db, flow, kind=FlowNodeKind.PROJECT, ref_project_id=p2.id)
        check("nœud PROJECT accepté une fois le projet rattaché au domaine", node1.ref_project_id == p1.id and node2.ref_project_id == p2.id)

        edge = flow_crud.add_edge(db, flow, node1.id, node2.id)
        check("arête entre les deux nœuds PROJECT créée", edge.from_node_id == node1.id and edge.to_node_id == node2.id)

        # --- start_domain_run ---
        run = domain_orchestrator.start_domain_run(db, domain, environment=Environment.dev, trigger=FlowRunTrigger.manual, triggered_by=owner_id)
        check("start_domain_run : FlowRun créé à l'état running", run.state == FlowRunState.running)
        node_runs = db.query(domain_orchestrator.FlowNodeRun).filter(domain_orchestrator.FlowNodeRun.flow_run_id == run.id).all()
        check("start_domain_run : un FlowNodeRun pending par nœud du flux", len(node_runs) == 2 and all(nr.state == FlowNodeRunState.pending for nr in node_runs))

        # --- anti-concurrence (max_concurrent_runs=1, un run déjà running) ---
        raised = False
        try:
            domain_orchestrator.start_domain_run(db, domain, environment=Environment.dev, trigger=FlowRunTrigger.manual, triggered_by=owner_id)
        except domain_orchestrator.DomainOrchestratorError as exc:
            raised = True
            check("second lancement refusé (max_concurrent_runs atteint)", exc.code == "max_concurrent_runs")
        check("anti-concurrence déclenchée", raised)

        # restauration explicite avant rollback (db.rollback() suffit normalement, ceinture et
        # bretelles puisque p1/p2 sont des objets déjà chargés par d'autres requêtes de ce test)
        p1.domain_id = original_domain_ids[p1.id]
        p2.domain_id = original_domain_ids[p2.id]
    finally:
        db.rollback()
        db.close()

    if failures:
        print(f"\n{len(failures)} FAILURE(S):", *failures, sep="\n  - ")
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
