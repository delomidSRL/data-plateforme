import { useEffect, useMemo, useRef, useState } from "react";
import { useParams, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import * as medallionApi from "../../api/medallion.js";
import { useToast } from "../../context/ToastContext.jsx";
import { Icon } from "../../components/icons.jsx";
import { Badge } from "../../components/ui/Badge.jsx";
import { Button } from "../../components/ui/Button.jsx";
import FlowCanvas from "./flowWorkspace/FlowCanvas.jsx";

const RUN_STATE_TONE = { queued: "neutral", running: "accent", success: "accent", failed: "neutral", cancelled: "neutral" };
const NODE_STATE_TONE = { pending: "neutral", running: "accent", success: "accent", failed: "neutral", skipped: "neutral", upstream_failed: "neutral" };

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
        </div>
        <Button onClick={handleRun}>{Icon.play({ width: 12, height: 12 })} {t("medallion.domains.detail.runButton")}</Button>
      </div>

      {error && (
        <div className="error-banner">
          {Icon.warn()}<span>{error}</span>
          <button type="button" className="btn-icon" style={{ marginLeft: "auto" }} onClick={() => setError("")}>{Icon.x({ width: 12, height: 12 })}</button>
        </div>
      )}

      {activeRun && (
        <div className="card" style={{ marginBottom: 14, padding: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
            <strong style={{ fontSize: 13 }}>{t("medallion.domains.detail.lastRun")}</strong>
            <Badge tone={RUN_STATE_TONE[activeRun.state]}>{t(`medallion.domains.runState.${activeRun.state}`)}</Badge>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            {activeRun.node_runs.map((nr) => {
              const node = graph?.nodes.find((n) => n.id === nr.node_id);
              return (
                <div key={nr.id} className="badge" style={{ display: "flex", alignItems: "center", gap: 6 }} title={nr.error || ""}>
                  {node ? nodeLabel(node) : `#${nr.node_id}`}
                  <Badge tone={NODE_STATE_TONE[nr.state]}>{t(`medallion.domains.nodeState.${nr.state}`)}</Badge>
                </div>
              );
            })}
          </div>
          {runs.length > 1 && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 10, paddingTop: 10, borderTop: "1px solid var(--border)" }}>
              {runs.map((r) => (
                <button
                  type="button" key={r.id} className="link" style={{ fontSize: 11.5, fontWeight: r.id === activeRun.id ? 700 : 400 }}
                  onClick={() => medallionApi.getDomainRun(did, r.id).then(setActiveRun)}
                >
                  #{r.id} {t(`medallion.domains.runState.${r.state}`)}
                </button>
              ))}
            </div>
          )}
        </div>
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
