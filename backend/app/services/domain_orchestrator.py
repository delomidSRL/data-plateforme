"""Module 21 étape 6 — orchestrateur inter-projets.

Un flux de domaine (`Flow.scope == domain`) ne contient que des nœuds PROJECT
(flow_graph.ALLOWED_NODE_KINDS). Déclencher un nœud PROJECT = un run COMPLET et non borné de ce
projet, exactement le mécanisme "Exécuter maintenant" existant
(services/pipeline_trigger.trigger_run) — zéro nouveau code de déclenchement Airflow, zéro
dépendance sur la structure Flow/FlowNode interne du projet référencé (§1 point 1 : un projet
sans aucun canvas scaffoldé reste déclenchable depuis un domaine).

Même patron que services/file_watch.py::poll_due_watches pour la boucle : un seul passage par
tick, verrou consultatif Postgres (clé dédiée), AUCUN état en mémoire entre deux ticks — tout
est relu depuis `flow_runs`/`flow_node_runs` à chaque passage (§1 point 6 : un redémarrage du
backend pendant un run ne doit jamais altérer le résultat final).

Scindé en deux familles, comme flow_graph.py/run_scope.py :
- fonctions PURES (`compute_advance`, `aggregate_run_state`) : pas de DB/Airflow, testables avec
  de simples dicts/listes construits à la main ;
- fonctions IO (`start_domain_run`, `tick`, `advance_active_runs`, `_advance_run`,
  `_trigger_node`) : lisent/écrivent `flow_runs`/`flow_node_runs`/`medallion_runs`, déclenchent
  et interrogent Airflow via pipeline_trigger/run_status existants.
"""
import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import SessionLocal, engine
from app.models.file_watch import FileWatch
from app.models.flow import (
    Flow, FlowEdge, FlowNode, FlowNodeRun, FlowNodeRunState, FlowRun, FlowRunState,
    FlowRunTrigger, FlowScope, MedallionDomain,
)
from app.models.medallion import MedallionProject, MedallionRun, RunState
from app.models.project_environment_binding import ProjectEnvironmentBinding
from app.models.server import Environment
from app.schemas.medallion import RunTriggerRequest
from app.services import cron, pipeline_trigger, run_status, scheduler, watch_notify

logger = logging.getLogger("app.medallion")

_ACTIVE_FLOW_RUN_STATES = (FlowRunState.queued, FlowRunState.running)
_TERMINAL_NODE_RUN_STATES_BAD = (FlowNodeRunState.failed, FlowNodeRunState.upstream_failed)


class DomainOrchestratorError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- fonctions pures (pas de DB/Airflow — testables isolément) ---

def compute_advance(
    node_ids: list[int], edges: list[tuple[int, int]], states: dict[int, FlowNodeRunState],
) -> tuple[set[int], set[int]]:
    """Un passage de propagation sur le graphe nœud->nœud d'UN flow_run. `states` couvre TOUS
    les nœuds (pas seulement les pending) pour que les prédécesseurs soient résolus avec
    précision. Retourne (éligible maintenant — tous les prédécesseurs sont success ; bascule en
    upstream_failed maintenant — au moins un prédécesseur failed/upstream_failed) ; les deux
    ensembles ne portent que des nœuds actuellement pending, et sont disjoints."""
    predecessors: dict[int, list[int]] = {n: [] for n in node_ids}
    for a, b in edges:
        predecessors.setdefault(b, []).append(a)

    eligible: set[int] = set()
    upstream_failed: set[int] = set()
    for node_id in node_ids:
        if states.get(node_id) != FlowNodeRunState.pending:
            continue
        preds = predecessors.get(node_id, [])
        pred_states = [states[p] for p in preds]
        if any(s in _TERMINAL_NODE_RUN_STATES_BAD for s in pred_states):
            upstream_failed.add(node_id)
        elif all(s == FlowNodeRunState.success for s in pred_states):
            eligible.add(node_id)
        # sinon : au moins un prédécesseur encore pending/running -> on attend.
    return eligible, upstream_failed


def aggregate_run_state(states: list[FlowNodeRunState]) -> FlowRunState | None:
    """État global d'un flow_run à partir de ceux de ses nœuds. None = encore `running` (au
    moins un nœud pending/running)."""
    if any(s in (FlowNodeRunState.pending, FlowNodeRunState.running) for s in states):
        return None
    if any(s in _TERMINAL_NODE_RUN_STATES_BAD for s in states):
        return FlowRunState.failed
    return FlowRunState.success


# --- IO : création et avancement des runs ---

def start_domain_run(
    db: Session, domain: MedallionDomain, *, environment: Environment | None = None,
    trigger: FlowRunTrigger = FlowRunTrigger.manual, triggered_by: int | None = None,
) -> FlowRun:
    """« Lancer le domaine ». Un FlowRun démarre directement `running` (pas de phase `queued`
    séparée : le tick suivant — jusqu'à domain_orchestrator_tick_seconds plus tard — déclenche
    tous les nœuds racine du même passage, ce qui satisfait "démarrent en même temps" du DoD)."""
    flow = db.query(Flow).filter(Flow.domain_id == domain.id, Flow.scope == FlowScope.domain).first()
    if flow is None:
        raise DomainOrchestratorError("flow_missing", "Ce domaine n'a pas encore de flux.")

    active_count = (
        db.query(FlowRun)
        .filter(FlowRun.flow_id == flow.id, FlowRun.state.in_(_ACTIVE_FLOW_RUN_STATES))
        .count()
    )
    if active_count >= domain.max_concurrent_runs:
        raise DomainOrchestratorError(
            "max_concurrent_runs",
            "Ce domaine a déjà atteint son nombre maximal de runs simultanés.",
        )

    nodes = db.query(FlowNode).filter(FlowNode.flow_id == flow.id).all()
    if not nodes:
        raise DomainOrchestratorError("empty_flow", "Ce domaine n'a aucun projet rattaché à son flux.")

    run = FlowRun(
        flow_id=flow.id, environment=environment or domain.default_environment, trigger=trigger,
        triggered_by=triggered_by, state=FlowRunState.running, started_at=_now(),
    )
    db.add(run)
    db.flush()
    for node in nodes:
        db.add(FlowNodeRun(flow_run_id=run.id, node_id=node.id, state=FlowNodeRunState.pending))
    db.commit()
    db.refresh(run)
    return run


def resume_eligibility(db: Session, run: FlowRun) -> tuple[bool, str | None]:
    """Module 21 étape 8 §2 — partagé par `resume_domain_run` (lève si inéligible) et
    `GET /{did}/runs/{run_id}` (expose `can_resume`/`resume_blocked_reason` sans dupliquer la
    règle). Tout ou rien sur la dérive de version (`version_drifted`) : `resolved_version_id` est
    un champ d'audit (étape 6) — mélanger dans un même arbre un nœud `success` qui ne correspond
    plus à ce qui est réellement déployé aujourd'hui serait trompeur, donc on bloque toute la
    reprise plutôt que de rejouer seulement ce nœud."""
    if run.state != FlowRunState.failed:
        return False, "not_failed"

    root_id = run.root_run_id or run.id
    latest = (
        db.query(FlowRun)
        .filter((FlowRun.id == root_id) | (FlowRun.root_run_id == root_id))
        .order_by(FlowRun.id.desc())
        .first()
    )
    if latest is not None and latest.id != run.id:
        return False, "not_latest_attempt"

    node_runs = db.query(FlowNodeRun).filter(FlowNodeRun.flow_run_id == run.id, FlowNodeRun.state == FlowNodeRunState.success).all()
    nodes_by_id = {n.id: n for n in db.query(FlowNode).filter(FlowNode.id.in_([nr.node_id for nr in node_runs])).all()} if node_runs else {}
    for nr in node_runs:
        node = nodes_by_id.get(nr.node_id)
        if node is None or node.ref_project_id is None:
            continue
        binding = (
            db.query(ProjectEnvironmentBinding)
            .filter(ProjectEnvironmentBinding.project_id == node.ref_project_id, ProjectEnvironmentBinding.environment == run.environment)
            .first()
        )
        current_version_id = binding.active_version_id if binding is not None else None
        if current_version_id != nr.resolved_version_id:
            return False, "version_drifted"

    return True, None


def resume_domain_run(db: Session, run: FlowRun, *, triggered_by: int | None = None) -> FlowRun:
    """« Reprendre » — clone l'état terminal de `run` dans un nouveau FlowRun lié (même chaîne
    `root_run_id`) : les nœuds déjà `success` sont copiés tels quels (jamais redéclenchés), les
    nœuds `failed`/`upstream_failed` redeviennent `pending`. Aucune autre logique ici — le tick
    existant (`advance_active_runs`/`_advance_run`) détecte seul les nœuds nouvellement éligibles
    au prochain passage et les déclenche normalement, exactement comme un run neuf."""
    ok, reason = resume_eligibility(db, run)
    if not ok:
        messages = {
            "not_failed": "Seul un run en échec peut être repris.",
            "not_latest_attempt": "Une tentative plus récente existe déjà pour ce run.",
            "version_drifted": "Un projet de ce run a été redéployé depuis — relancez un run complet.",
        }
        raise DomainOrchestratorError(reason, messages.get(reason, reason))

    flow = db.get(Flow, run.flow_id)
    active_count = (
        db.query(FlowRun)
        .filter(FlowRun.flow_id == flow.id, FlowRun.state.in_(_ACTIVE_FLOW_RUN_STATES))
        .count()
    )
    domain = db.query(MedallionDomain).filter(MedallionDomain.id == flow.domain_id).first() if flow.domain_id is not None else None
    if domain is not None and active_count >= domain.max_concurrent_runs:
        raise DomainOrchestratorError("max_concurrent_runs", "Ce domaine a déjà atteint son nombre maximal de runs simultanés.")

    new_run = FlowRun(
        flow_id=run.flow_id, root_run_id=run.root_run_id or run.id, parent_run_id=run.id,
        environment=run.environment, trigger=FlowRunTrigger.manual, triggered_by=triggered_by,
        state=FlowRunState.running, started_at=_now(),
    )
    db.add(new_run)
    db.flush()

    for old_nr in db.query(FlowNodeRun).filter(FlowNodeRun.flow_run_id == run.id).all():
        if old_nr.state == FlowNodeRunState.success:
            db.add(FlowNodeRun(
                flow_run_id=new_run.id, node_id=old_nr.node_id, state=FlowNodeRunState.success,
                medallion_run_id=old_nr.medallion_run_id, resolved_version_id=old_nr.resolved_version_id,
                attempt=old_nr.attempt, started_at=old_nr.started_at, finished_at=old_nr.finished_at,
            ))
        elif old_nr.state == FlowNodeRunState.failed:
            db.add(FlowNodeRun(flow_run_id=new_run.id, node_id=old_nr.node_id, state=FlowNodeRunState.pending, attempt=old_nr.attempt + 1))
        else:  # upstream_failed — jamais réellement tenté, pas une nouvelle tentative
            db.add(FlowNodeRun(flow_run_id=new_run.id, node_id=old_nr.node_id, state=FlowNodeRunState.pending, attempt=old_nr.attempt))

    db.commit()
    db.refresh(new_run)
    return new_run


def tick() -> int:
    """Boucle asyncio (app/main.py) — un seul passage, jamais plus d'une instance concurrente
    (verrou consultatif Postgres), même patron que file_watch.poll_due_watches. Module 21
    étape 7 — "le cron est évalué par l'orchestrateur" (spec §5 étape 7) : ce même passage
    verrouillé avance aussi les runs planifiés (domaine ici, Master Flow projet via
    `scheduler.tick_project_master_flows`), pas une boucle séparée."""
    settings = get_settings()
    lock_conn = engine.connect()
    try:
        got_lock = lock_conn.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": settings.domain_orchestrator_lock_key}).scalar()
        if not got_lock:
            return 0
        db = SessionLocal()
        try:
            check_domain_schedules(db)
            scheduler.tick_project_master_flows(db)
            return advance_active_runs(db)
        finally:
            db.close()
    finally:
        try:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": settings.domain_orchestrator_lock_key})
        except Exception:
            pass
        lock_conn.close()


def check_domain_schedules(db: Session) -> int:
    """Module 21 étape 7 §a — pour chaque domaine avec un `schedule`, démarre un run au dernier
    créneau dû non encore traité (`last_scheduled_slot_at`). Un créneau manqué (backend éteint)
    n'est jamais rattrapé en rafale — seul le dernier compte, même sémantique que
    `file_watch.check_sla`. `last_scheduled_slot_at` n'avance qu'en cas de succès : un échec
    transitoire (ex. max_concurrent_runs atteint) est retenté au tick suivant, dans le même
    créneau, plutôt que silencieusement sauté."""
    now = _now()
    domains = db.query(MedallionDomain).filter(MedallionDomain.schedule.isnot(None)).all()
    started = 0
    for domain in domains:
        slot = cron.last_cron_slot(domain.schedule, now)
        if slot is None or (domain.last_scheduled_slot_at is not None and domain.last_scheduled_slot_at >= slot):
            continue
        try:
            start_domain_run(db, domain, trigger=FlowRunTrigger.schedule)
            domain.last_scheduled_slot_at = slot
            db.commit()
            started += 1
        except DomainOrchestratorError as exc:
            logger.info("domain orchestrator: cron du domaine %s pas encore déclenchable (%s)", domain.id, exc.message)
            db.rollback()
        except Exception:
            logger.warning("domain orchestrator: échec du déclenchement planifié du domaine %s", domain.id, exc_info=True)
            db.rollback()
    return started


def advance_active_runs(db: Session) -> int:
    """Relit TOUJOURS flow_runs/flow_node_runs depuis la base (§1 point 6) — jamais de cache.
    Appelée directement (sans verrou/session dédiée) par un script de test pour un passage
    déterministe contre la base de dev."""
    runs = db.query(FlowRun).filter(FlowRun.state == FlowRunState.running).all()
    for run in runs:
        try:
            asyncio.run(_advance_run(db, run))
        except Exception:
            logger.warning("domain orchestrator: échec d'avancement du flow_run %s", run.id, exc_info=True)
            db.rollback()
    return len(runs)


async def _advance_run(db: Session, run: FlowRun) -> None:
    flow = db.get(Flow, run.flow_id)
    nodes = db.query(FlowNode).filter(FlowNode.flow_id == flow.id).all()
    edges = db.query(FlowEdge).filter(FlowEdge.flow_id == flow.id).all()
    node_by_id = {n.id: n for n in nodes}
    node_ids = list(node_by_id.keys())
    edge_pairs = [(e.from_node_id, e.to_node_id) for e in edges]

    # 1. avancer chaque nœud déjà `running` (poll Airflow via le run Medallion associé).
    node_runs = db.query(FlowNodeRun).filter(FlowNodeRun.flow_run_id == run.id).all()
    for node_run in node_runs:
        if node_run.state == FlowNodeRunState.running and node_run.medallion_run_id is not None:
            await _poll_node(db, node_run)

    # 2. propager éligibilité / cascade upstream_failed jusqu'à stabilisation (un flux de
    # domaine peut avoir plusieurs niveaux ; on les règle tous dans le même tick plutôt que
    # d'attendre un tick par niveau).
    node_run_by_node = {nr.node_id: nr for nr in db.query(FlowNodeRun).filter(FlowNodeRun.flow_run_id == run.id).all()}
    eligible: set[int] = set()
    while True:
        states = {nid: nr.state for nid, nr in node_run_by_node.items()}
        eligible, newly_upstream_failed = compute_advance(node_ids, edge_pairs, states)
        if not newly_upstream_failed:
            break
        for node_id in newly_upstream_failed:
            nr = node_run_by_node[node_id]
            nr.state = FlowNodeRunState.upstream_failed
            nr.finished_at = _now()
        db.commit()

    # 3. déclencher chaque nœud éligible — tous dans ce même passage ("démarrent en même
    # temps" du DoD pour des nœuds sans dépendance mutuelle).
    for node_id in eligible:
        await _trigger_node(db, run, node_by_id[node_id], node_run_by_node[node_id])

    # 4. recalculer l'état global du flow_run sur l'état FRAIS (après triggers ci-dessus).
    final_states = [nr.state for nr in db.query(FlowNodeRun).filter(FlowNodeRun.flow_run_id == run.id).all()]
    overall = aggregate_run_state(final_states)
    if overall is not None and run.state == FlowRunState.running:
        run.state = overall
        run.finished_at = _now()
        db.commit()
        # Module 21 étape 7 §c.11 — notification de fin pour une Watch ayant déclenché CE run
        # de domaine. Transition "un seul coup" par construction (n'entre dans ce bloc qu'une
        # fois, run.state==running devient faux ensuite) — pas de colonne de garde séparée
        # nécessaire, à la différence du cas projet/flux (pipeline_finished_notified).
        if run.triggered_by_watch_id is not None:
            watch = db.get(FileWatch, run.triggered_by_watch_id)
            domain = db.get(MedallionDomain, flow.domain_id) if flow.domain_id is not None else None
            if watch is not None and domain is not None:
                try:
                    watch_notify.notify_watch_run_finished(db, watch, domain=domain, flow_run=run)
                except Exception:
                    logger.warning("domain orchestrator: notification de fin échouée pour le flow_run %s", run.id, exc_info=True)


async def _poll_node(db: Session, node_run: FlowNodeRun) -> None:
    node = db.get(FlowNode, node_run.node_id)
    mrun = db.get(MedallionRun, node_run.medallion_run_id)
    if node is None or node.ref_project_id is None or mrun is None:
        return
    project = db.get(MedallionProject, node.ref_project_id)
    if project is None:
        return
    binding = db.get(ProjectEnvironmentBinding, mrun.binding_id) if mrun.binding_id else project.home_binding

    try:
        target = pipeline_trigger._resolve_binding_deploy_target(db, project, binding)
        mrun = await run_status.refresh_run_state(db, project, mrun, target, binding)
    except pipeline_trigger.PipelineTriggerError as exc:
        node_run.state = FlowNodeRunState.failed
        node_run.error = str(exc)
        node_run.finished_at = _now()
        db.commit()
        return

    if mrun.state == RunState.success:
        node_run.state = FlowNodeRunState.success
        node_run.finished_at = mrun.finished_at or _now()
        db.commit()
    elif mrun.state == RunState.failed:
        node_run.state = FlowNodeRunState.failed
        node_run.error = "Le run Airflow de ce projet a échoué."
        node_run.finished_at = mrun.finished_at or _now()
        db.commit()
    # queued/running : rien à faire, retenté au prochain tick.


async def _trigger_node(db: Session, run: FlowRun, node: FlowNode, node_run: FlowNodeRun) -> None:
    project = db.get(MedallionProject, node.ref_project_id)
    if project is None:
        node_run.state = FlowNodeRunState.failed
        node_run.error = "Projet introuvable."
        node_run.finished_at = _now()
        db.commit()
        return

    # Anti-concurrence : un run Medallion est déjà en cours pour ce projet (déclenché par ce
    # domaine à un tick précédent dont le medallion_run_id n'a pas encore été vu, ou par
    # n'importe quelle autre voie — bouton manuel, schedule, autre domaine). On laisse le nœud
    # `pending`, retenté au tick suivant, plutôt que de déclencher un second run concurrent —
    # le statut déjà visible (pending) suffit, pas de nouvel état.
    already_running = (
        db.query(MedallionRun)
        .filter(MedallionRun.project_id == project.id, MedallionRun.state.in_([RunState.queued, RunState.running]))
        .first()
    )
    if already_running is not None:
        return

    binding = (
        db.query(ProjectEnvironmentBinding)
        .filter(ProjectEnvironmentBinding.project_id == project.id, ProjectEnvironmentBinding.environment == run.environment)
        .first()
    )
    if binding is None:
        node_run.state = FlowNodeRunState.failed
        node_run.error = f"Aucun binding « {run.environment.value} » pour ce projet."
        node_run.finished_at = _now()
        db.commit()
        return

    try:
        runs = await pipeline_trigger.trigger_run(db, project, binding, RunTriggerRequest(), trigger=FlowRunTrigger.parent.value)
    except pipeline_trigger.PipelineTriggerError as exc:
        node_run.state = FlowNodeRunState.failed
        node_run.error = str(exc)
        node_run.finished_at = _now()
        db.commit()
        return

    mrun = runs[0]
    node_run.state = FlowNodeRunState.running
    node_run.medallion_run_id = mrun.id
    # §1 point 7 "révision résolue, pas la dernière" — figé ici, jamais relu depuis le binding
    # après coup : un build ultérieur du projet n'altère jamais ce run en cours.
    node_run.resolved_version_id = binding.active_version_id
    node_run.started_at = _now()
    db.commit()
