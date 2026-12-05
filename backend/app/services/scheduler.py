"""Module 21 étape 7 §a — cron sur un Master Flow projet HORS domaine. Le pendant "cron sur le
domaine" vit dans `domain_orchestrator.py` (même module que `start_domain_run`, pas de cycle
d'import avec celui-ci) ; les deux sont appelés depuis le même passage verrouillé,
`domain_orchestrator.tick()` — "le cron est évalué par l'orchestrateur" (texte de la spec), pas
une boucle séparée.

Un créneau manqué (backend éteint) n'est jamais rattrapé en rafale — seul le DERNIER créneau dû
compte, même sémantique que `file_watch.check_sla`. Un projet déjà rattaché à un domaine ignore
son propre `schedule` : il se pilote par celui du domaine (`MedallionDomain.schedule`), jamais
par le sien, pour éviter un double déclenchement du même Master Flow.
"""
import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.flow import Flow, FlowScope
from app.models.medallion import MedallionProject, OrchestrationMode
from app.services import cron, flow_params, pipeline_trigger, run_scope

logger = logging.getLogger("app.medallion")


def tick_project_master_flows(db: Session) -> int:
    """Déclenche un run borné au Master Flow projet (`run_scope.compute_flow_scope` +
    `pipeline_trigger.trigger_scoped_run`, même mécanisme que l'Étape 4 §12 "Exécuter ce flux")
    — jamais un run complet via `trigger_run` : le Master Flow EST tout le projet pour un projet
    déjà structuré en flux, donc borné = complet dans ce cas précis. Retourne le nombre de runs
    déclenchés ce passage."""
    now = datetime.now(timezone.utc)
    flows = (
        db.query(Flow)
        .join(MedallionProject, MedallionProject.id == Flow.project_id)
        .filter(Flow.scope == FlowScope.project_master, Flow.schedule.isnot(None), MedallionProject.domain_id.is_(None))
        .all()
    )
    triggered = 0
    for flow in flows:
        slot = cron.last_cron_slot(flow.schedule, now)
        if slot is None or (flow.last_scheduled_slot_at is not None and flow.last_scheduled_slot_at >= slot):
            continue
        project = db.get(MedallionProject, flow.project_id)
        if project is None or not project.dag_id:
            continue
        try:
            scope = run_scope.compute_flow_scope(db, flow.id)
            params = None
            if project.orchestration_mode == OrchestrationMode.flows:
                params = flow_params.resolve_project_params(db, project.id, {})
            asyncio.run(pipeline_trigger.trigger_scoped_run(db, project, scope, project.home_binding, params=params, trigger="schedule"))
            flow.last_scheduled_slot_at = slot
            db.commit()
            triggered += 1
        except Exception:
            logger.warning("scheduler: échec du déclenchement planifié du Master Flow %s (projet %s)", flow.id, flow.project_id, exc_info=True)
            db.rollback()
    return triggered
