import { useEffect, useMemo, useRef, useState } from "react";
import { useParams, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import * as medallionApi from "../../api/medallion.js";
import { useToast } from "../../context/ToastContext.jsx";
import { Icon } from "../../components/icons.jsx";
import { Badge } from "../../components/ui/Badge.jsx";
import { Button } from "../../components/ui/Button.jsx";
import FlowCanvas from "./flowWorkspace/FlowCanvas.jsx";
import ScheduleField, { describeSchedule, isValidSchedule } from "./ScheduleField.jsx";
import RunPreflightModal from "./RunPreflightModal.jsx";
import RunDetailTree from "./RunDetailTree.jsx";

const RUN_STATE_TONE = { queued: "neutral", running: "accent", success: "accent", failed: "neutral", cancelled: "neutral" };
const NODE_STATE_TONE = { pending: "neutral", running: "accent", success: "accent", failed: "neutral", skipped: "neutral", upstream_failed: "neutral" };

// Module 21 étape 8 — petite barre de Gantt inline (pas de librairie, même esprit que
// ScheduleField.jsx/FlowCanvas.jsx) : position/largeur du nœud relatives au run entier,
// "maintenant" comme borne droite tant que l'un ou l'autre n'est pas encore terminé.
function ganttSpan(run, nodeRun) {
  const runStart = run.started_at ? new Date(run.started_at).getTime() : null;
  const nodeStart = nodeRun.started_at ? new Date(nodeRun.started_at).getTime() : null;
  if (!runStart || !nodeStart) return null;
  const runEnd = run.finished_at ? new Date(run.finished_at).getTime() : Date.now();
  const nodeEnd = nodeRun.finished_at ? new Date(nodeRun.finished_at).getTime() : Date.now();
  const total = runEnd - runStart;
  if (total <= 0) return null;
  const left = Math.max(0, ((nodeStart - runStart) / total) * 100);
  const width = Math.min(100 - left, Math.max(1, ((Math.min(nodeEnd, runEnd) - nodeStart) / total) * 100));
  return { left: `${left}%`, width: `${width}%` };
}

// Module 21 étape 6 — détail d'un domaine : rattachement de projets, canvas (FlowCanvas.jsx
// réutilisé tel quel, affichage seulement — les mutations de nœuds/arêtes passent par les
// contrôles de cette page, pas par le glisser-déposer interactif du canvas), et pilotage des
// runs (« Lancer le domaine » + statut en direct par nœud).
export default function DomainDetail() {
  const { id } = useParams();
  const did = Number(id);
  const { t } = useTranslation();
  const navigate = useNavigate();
  const showToast = useToast();

  const [domain, setDomain] = useState(null);
  const [attached, setAttached] = useState([]);
  const [allProjects, setAllProjects] = useState([]);
  const [graph, setGraph] = useState(null);
  const [runs, setRuns] = useState([]);
  const [activeRun, setActiveRun] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [attachPid, setAttachPid] = useState("");
  const [edgeFrom, setEdgeFrom] = useState("");
  const [edgeTo, setEdgeTo] = useState("");
  const [editingSchedule, setEditingSchedule] = useState(false);
  const [scheduleDraft, setScheduleDraft] = useState(null);
  const [savingSchedule, setSavingSchedule] = useState(false);
  const [resuming, setResuming] = useState(false);
  const [resumePreflight, setResumePreflight] = useState(null); // { queue: [project,...], index }
  const pollRef = useRef(null);

  const load = async () => {
    const [d, projects, g, runList] = await Promise.all([
      medallionApi.getDomain(did), medallionApi.listDomainProjects(did), medallionApi.getDomainFlow(did), medallionApi.listDomainRuns(did),
    ]);
    setDomain(d);
    setAttached(projects);
    setGraph(g);
    setRuns(runList);
    if (runList.length > 0) {
      const detail = await medallionApi.getDomainRun(did, runList[0].id);
      setActiveRun(detail);
    }
  };

  useEffect(() => {
    medallionApi.listProjects().then(setAllProjects);
    load().catch((err) => setError(err.message)).finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [did]);

  // Statut en direct — poll tant que le run affiché n'est pas terminal, même convention que
  // le polling de statut de run existant ailleurs dans le module (ProjectDetail.jsx).
  useEffect(() => {
    const terminal = activeRun && (activeRun.state === "success" || activeRun.state === "failed" || activeRun.state === "cancelled");
    if (!activeRun || terminal) {
      clearInterval(pollRef.current);
      return;
    }
    pollRef.current = setInterval(() => {
      medallionApi.getDomainRun(did, activeRun.id).then(setActiveRun).catch(() => {});
    }, 5000);
    return () => clearInterval(pollRef.current);
  }, [did, activeRun]);

  const attachableProjects = useMemo(() => {
    const attachedIds = new Set(attached.map((p) => p.id));
    return allProjects.filter((p) => !attachedIds.has(p.id) && (p.domain_id == null || p.domain_id === did));
  }, [allProjects, attached, did]);

  const domainProjects = useMemo(() => Object.fromEntries(attached.map((p) => [p.id, p])), [attached]);
  const nodeRunStates = useMemo(() => Object.fromEntries((activeRun?.node_runs || []).map((nr) => [String(nr.node_id), nr.state])), [activeRun]);
  const nodeLabel = (node) => domainProjects[node.ref_project_id]?.name || `#${node.ref_project_id}`;

  // Module 21 — correctif pré-recette, point 5 : arbre et Gantt des runs jusqu'aux couches et
  // canvas — un nœud PROJET de ce domaine déplié montre le détail layer/canvas du VRAI
  // MedallionRun de ce sous-projet (nr.medallion_run_id, posé par domain_orchestrator), via le
  // même RunDetailTree que RunsTab.jsx. Les datasets de ce sous-projet ne sont chargés qu'à la
  // demande (jamais pour tous les projets attachés d'un coup — un domaine peut en avoir
  // beaucoup) et mis en cache par projet le temps de la page.
  const [expandedNodeRunId, setExpandedNodeRunId] = useState(null);
  const [datasetsByProject, setDatasetsByProject] = useState({});
  const ensureProjectDatasets = (pid) => {
    if (datasetsByProject[pid]) return;
    medallionApi.listDatasets(pid).then((list) => {
      setDatasetsByProject((prev) => ({ ...prev, [pid]: list }));
    }).catch(() => {});
  };

  // Module 21 étape 8 — regroupe les runs déjà chargés par chaîne de tentatives
  // (root_run_id ?? id lui-même), triées par id croissant dans chaque chaîne ; les chaînes sont
  // elles-mêmes triées par activité la plus récente, même ordre que la liste plate précédente.
  const attemptChains = useMemo(() => {
    const chains = new Map();
    for (const r of runs) {
      const rootId = r.root_run_id ?? r.id;
      if (!chains.has(rootId)) chains.set(rootId, []);
      chains.get(rootId).push(r);
    }
    return [...chains.values()]
      .map((list) => list.slice().sort((a, b) => a.id - b.id))
      .sort((a, b) => Math.max(...b.map((r) => r.id)) - Math.max(...a.map((r) => r.id)));
  }, [runs]);

  const handleAttach = async () => {
    if (!attachPid) return;
    setError("");
    try {
      const pid = Number(attachPid);
      await medallionApi.attachProjectToDomain(did, pid);
      const index = attached.length;
      await medallionApi.createDomainNode(did, { kind: "PROJECT", ref_project_id: pid, x: (index % 4) * 240, y: Math.floor(index / 4) * 140 });
      setAttachPid("");
      await load();
      showToast(t("medallion.domains.detail.attached"));
    } catch (err) {
      setError(err.message);
    }
  };

  const handleDetach = async (pid) => {
    setError("");
    try {
      await medallionApi.detachProjectFromDomain(did, pid);
      await load();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleAddEdge = async () => {
    if (!edgeFrom || !edgeTo || edgeFrom === edgeTo) return;
    setError("");
    try {
      await medallionApi.createDomainEdge(did, { from_node_id: Number(edgeFrom), to_node_id: Number(edgeTo) });
      setEdgeFrom("");
      setEdgeTo("");
      await load();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleDeleteEdge = async (edgeId) => {
    setError("");
    try {
      await medallionApi.deleteDomainEdge(did, edgeId);
      await load();
    } catch (err) {
      setError(err.message);
    }
  };

  const openScheduleEditor = () => { setScheduleDraft(domain.schedule ?? null); setEditingSchedule(true); };

  const doSaveSchedule = async () => {
    setSavingSchedule(true);
    try {
      const updated = await medallionApi.updateDomain(did, { schedule: scheduleDraft });
      setDomain(updated);
      setEditingSchedule(false);
      showToast(t("medallion.schedule.saved"));
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingSchedule(false);
    }
  };

  const handleRun = async () => {
    setError("");
    try {
      const run = await medallionApi.runDomain(did, domain.default_environment);
      showToast(t("medallion.domains.detail.runStarted"));
      const detail = await medallionApi.getDomainRun(did, run.id);
      setActiveRun(detail);
      setRuns((prev) => [run, ...prev]);
    } catch (err) {
      setError(err.message);
    }
  };

  const doResume = async () => {
    setResuming(true);
    setError("");
    try {
      const run = await medallionApi.resumeDomainRun(did, activeRun.id);
      showToast(t("medallion.domains.detail.resumeStarted"));
      const detail = await medallionApi.getDomainRun(did, run.id);
      setActiveRun(detail);
      setRuns((prev) => [run, ...prev]);
    } catch (err) {
      setError(err.message);
    } finally {
      setResuming(false);
    }
  };

  // Module 21 étape 8 §5 — même garde-fou « pas d'ingestion en double » que partout ailleurs
  // dans ce module (RunPreflightModal réutilisé tel quel) : un popup par projet qui va être
  // rejoué (nœuds failed/upstream_failed de l'arbre affiché), avant de confirmer la reprise.
  const projectsToRetry = (run) => {
    const ids = new Set();
    for (const nr of run.node_runs) {
      if (nr.state !== "failed" && nr.state !== "upstream_failed") continue;
      const node = graph?.nodes.find((n) => n.id === nr.node_id);
      if (node?.ref_project_id != null) ids.add(node.ref_project_id);
    }
    return [...ids].map((pid) => domainProjects[pid]).filter(Boolean);
  };

  const startResume = () => {
    const queue = projectsToRetry(activeRun);
    if (queue.length === 0) {
      doResume();
      return;
    }
    setResumePreflight({ queue, index: 0 });
  };

  const confirmResumePreflightStep = () => {
    setResumePreflight((state) => {
      if (!state) return null;
      const nextIndex = state.index + 1;
      if (nextIndex >= state.queue.length) {
        doResume();
        return null;
      }
      return { ...state, index: nextIndex };
    });
  };

  if (loading) return <div style={{ textAlign: "center", color: "var(--text-muted)", padding: 24 }}>{t("common.loading")}</div>;
  if (!domain) return null;

  return (
    <>
      <div className="page-head">
        <div>
          <button type="button" className="link" style={{ fontSize: 12.5, marginBottom: 8 }} onClick={() => navigate("/medallion/domains")}>
            {Icon.arrowLeft({ width: 14, height: 14 })} {t("medallion.domains.detail.back")}
          </button>
          <h1 className="page-title">{domain.name}</h1>
          {domain.description && <p className="page-desc">{domain.description}</p>}
          <p className="page-desc" style={{ fontFamily: "var(--font-m)", fontSize: 12.5, display: "flex", alignItems: "center", gap: 6 }}>
            <span>
              {t("medallion.schedule.label")} ·{" "}
              {domain.schedule
                ? `${t("medallion.schedule.scheduled")} · ${describeSchedule(domain.schedule, t) || domain.schedule}`
                : t("medallion.manual")}
            </span>
            {!editingSchedule && (
              <button type="button" className="link" style={{ fontSize: 11.5 }} onClick={openScheduleEditor}>{t("common.edit")}</button>
            )}
          </p>
        </div>
        <Button onClick={handleRun}>{Icon.play({ width: 12, height: 12 })} {t("medallion.domains.detail.runButton")}</Button>
      </div>

      {error && (
        <div className="error-banner">
          {Icon.warn()}<span>{error}</span>
          <button type="button" className="btn-icon" style={{ marginLeft: "auto" }} onClick={() => setError("")}>{Icon.x({ width: 12, height: 12 })}</button>
        </div>
      )}

      {editingSchedule && (
        <div className="card" style={{ padding: 16, marginBottom: 14 }}>
          <ScheduleField value={scheduleDraft} onChange={setScheduleDraft} disabled={savingSchedule} />
          <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
            <Button className="inline" disabled={savingSchedule || (scheduleDraft != null && !isValidSchedule(scheduleDraft))} onClick={doSaveSchedule}>
              {savingSchedule ? t("common.saving") : t("common.save")}
            </Button>
            <Button variant="ghost" className="inline" disabled={savingSchedule} onClick={() => setEditingSchedule(false)}>{t("common.cancel")}</Button>
          </div>
        </div>
      )}

      {activeRun && (
        <div className="card" style={{ marginBottom: 14, padding: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
            <strong style={{ fontSize: 13 }}>{t("medallion.domains.detail.lastRun")}</strong>
            <Badge tone={RUN_STATE_TONE[activeRun.state]}>{t(`medallion.domains.runState.${activeRun.state}`)}</Badge>
            {activeRun.state === "failed" && (
              activeRun.can_resume ? (
                <Button variant="ghost" className="inline" style={{ marginLeft: "auto" }} disabled={resuming} onClick={startResume}>
                  {resuming ? t("common.saving") : t("medallion.domains.detail.resume")}
                </Button>
              ) : (
                <span style={{ marginLeft: "auto", fontSize: 11.5, color: "var(--text-muted)" }}>
                  {t(`medallion.domains.detail.resumeBlocked.${activeRun.resume_blocked_reason}`)}
                </span>
              )
            )}
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {activeRun.node_runs.map((nr) => {
              const node = graph?.nodes.find((n) => n.id === nr.node_id);
              const span = ganttSpan(activeRun, nr);
              const project = node ? domainProjects[node.ref_project_id] : null;
              const expandable = nr.medallion_run_id != null && project != null;
              const expanded = expandable && expandedNodeRunId === nr.id;
              return (
                <div key={nr.id}>
                  <div
                    style={{ display: "flex", alignItems: "center", gap: 8, cursor: expandable ? "pointer" : "default" }} title={nr.error || ""}
                    onClick={() => {
                      if (!expandable) return;
                      if (!expanded) ensureProjectDatasets(project.id);
                      setExpandedNodeRunId(expanded ? null : nr.id);
                    }}
                  >
                    {expandable
                      ? (expanded ? Icon.chevronDown({ width: 12, height: 12 }) : Icon.chevronRight({ width: 12, height: 12 }))
                      : <span style={{ width: 12, display: "inline-block" }} />}
                    <span style={{ width: 138, flexShrink: 0, fontSize: 12.5, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {node ? nodeLabel(node) : `#${nr.node_id}`}
                    </span>
                    <Badge tone={NODE_STATE_TONE[nr.state]}>{t(`medallion.domains.nodeState.${nr.state}`)}</Badge>
                    <div style={{ flex: 1, minWidth: 60, height: 8, background: "var(--border)", borderRadius: 4, position: "relative" }}>
                      {span && <div style={{ position: "absolute", top: 0, bottom: 0, left: span.left, width: span.width, background: "var(--accent)", borderRadius: 4 }} />}
                    </div>
                    {nr.logs_url && (
                      <a href={nr.logs_url} target="_blank" rel="noreferrer" className="link" style={{ fontSize: 11.5, flexShrink: 0, display: "flex", alignItems: "center", gap: 4, textDecoration: "none" }} onClick={(e) => e.stopPropagation()}>
                        {Icon.externalLink({ width: 12, height: 12 })} {t("medallion.domains.detail.viewInAirflow")}
                      </a>
                    )}
                  </div>
                  {expanded && (
                    <div style={{ marginLeft: 20, borderLeft: "1px solid var(--border)" }}>
                      <RunDetailTree
                        project={project}
                        run={{ id: nr.medallion_run_id, started_at: nr.started_at, finished_at: nr.finished_at }}
                        datasetById={Object.fromEntries((datasetsByProject[project.id] || []).map((d) => [d.id, d]))}
                        t={t}
                      />
                    </div>
                  )}
                </div>
              );
            })}
          </div>
          {attemptChains.length > 0 && (
            <div style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 10, paddingTop: 10, borderTop: "1px solid var(--border)" }}>
              {attemptChains.map((chain) => (
                <div key={chain[0].id} style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 4 }}>
                  {chain.map((r, i) => (
                    <span key={r.id} style={{ display: "flex", alignItems: "center", gap: 4 }}>
                      {i > 0 && <span style={{ color: "var(--text-muted)" }}>→</span>}
                      <button
                        type="button" className="link" style={{ fontSize: 11.5, fontWeight: r.id === activeRun.id ? 700 : 400 }}
                        onClick={() => medallionApi.getDomainRun(did, r.id).then(setActiveRun)}
                      >
                        {t("medallion.domains.detail.attempt", { n: i + 1 })} #{r.id} {t(`medallion.domains.runState.${r.state}`)}
                      </button>
                    </span>
                  ))}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {resumePreflight && (
        <RunPreflightModal
          project={resumePreflight.queue[resumePreflight.index]}
          target={{ items: [] }}
          onClose={() => setResumePreflight(null)}
          onConfirm={confirmResumePreflightStep}
        />
      )}

      <div style={{ display: "flex", gap: 14, marginBottom: 14, flexWrap: "wrap" }}>
        <div className="card" style={{ flex: "1 1 320px", padding: 14 }}>
          <strong style={{ fontSize: 13 }}>{t("medallion.domains.detail.projectsTitle")}</strong>
          <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 6 }}>
            {attached.map((p) => (
              <div key={p.id} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: 13 }}>
                <span>{p.name} <span style={{ color: "var(--text-muted)" }}>({p.environment})</span></span>
                <button type="button" className="link" style={{ fontSize: 12 }} onClick={() => handleDetach(p.id)}>{t("medallion.domains.detail.detach")}</button>
              </div>
            ))}
            {attached.length === 0 && <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>{t("medallion.domains.detail.noProjects")}</div>}
          </div>
          <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
            <select className="input" value={attachPid} onChange={(e) => setAttachPid(e.target.value)}>
              <option value="">{t("medallion.domains.detail.attachPlaceholder")}</option>
              {attachableProjects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
            <Button type="button" variant="ghost" onClick={handleAttach} disabled={!attachPid}>{t("medallion.domains.detail.attach")}</Button>
          </div>
        </div>

        <div className="card" style={{ flex: "1 1 320px", padding: 14 }}>
          <strong style={{ fontSize: 13 }}>{t("medallion.domains.detail.edgesTitle")}</strong>
          <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 6 }}>
            {(graph?.edges || []).map((e) => (
              <div key={e.id} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: 13 }}>
                <span>{nodeLabel(graph.nodes.find((n) => n.id === e.from_node_id) || {})} → {nodeLabel(graph.nodes.find((n) => n.id === e.to_node_id) || {})}</span>
                <button type="button" className="link" style={{ fontSize: 12 }} onClick={() => handleDeleteEdge(e.id)}>{t("common.delete")}</button>
              </div>
            ))}
            {(graph?.edges || []).length === 0 && <div style={{ fontSize: 12.5, color: "var(--text-muted)" }}>{t("medallion.domains.detail.noEdges")}</div>}
          </div>
          <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
            <select className="input" value={edgeFrom} onChange={(e) => setEdgeFrom(e.target.value)}>
              <option value="">{t("medallion.domains.detail.edgeFrom")}</option>
              {(graph?.nodes || []).map((n) => <option key={n.id} value={n.id}>{nodeLabel(n)}</option>)}
            </select>
            <select className="input" value={edgeTo} onChange={(e) => setEdgeTo(e.target.value)}>
              <option value="">{t("medallion.domains.detail.edgeTo")}</option>
              {(graph?.nodes || []).map((n) => <option key={n.id} value={n.id}>{nodeLabel(n)}</option>)}
            </select>
            <Button type="button" variant="ghost" onClick={handleAddEdge} disabled={!edgeFrom || !edgeTo}>{t("medallion.domains.detail.addEdge")}</Button>
          </div>
        </div>
      </div>

      {graph && (
        <FlowCanvas
          flow={graph.flow} nodes={graph.nodes} edges={graph.edges}
          datasets={[]} flows={[]} layers={[]}
          domainProjects={domainProjects} nodeRunStates={nodeRunStates}
          graphCache={new Map()} ensureGraphLoaded={() => {}}
          readOnly
        />
      )}
    </>
  );
}
