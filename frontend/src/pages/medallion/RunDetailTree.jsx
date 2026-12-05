import { useEffect, useRef, useState } from "react";
import * as medallionApi from "../../api/medallion.js";
import { Badge } from "../../components/ui/Badge.jsx";

// Module 21 — correctif pré-recette, point 5 : arbre et Gantt d'UN run jusqu'aux couches et
// canvas, factorisé ici pour être partagé par RunsTab.jsx (un MedallionRun de projet) et
// DomainDetail.jsx (le MedallionRun d'un sous-projet piloté par un run de domaine) — même
// GET .../runs/{run_id}/node-status pour les deux, seul `project`/`run` diffère selon l'appelant.
const NODE_STATE_TONE = { pending: "neutral", running: "accent", success: "accent", failed: "neutral" };

// Même convention d'agrégation que flowWorkspace/FlowCanvas.jsx's aggregateRunStatus : un seul
// nœud "running" ou "failed" sous un groupe suffit à colorer tout le groupe, "success" seulement
// si TOUT le groupe l'est.
function aggregateStatus(items) {
  if (items.length === 0) return "pending";
  if (items.some((i) => i.status === "running")) return "running";
  if (items.some((i) => i.status === "failed")) return "failed";
  return items.every((i) => i.status === "success") ? "success" : "pending";
}

// Même barre de Gantt inline que DomainDetail.jsx's ganttSpan d'origine (pas de librairie),
// généralisée à des bornes temps nues plutôt qu'à un couple run/nodeRun précis.
function ganttSpan(rangeStart, rangeEnd, itemStart, itemEnd) {
  if (!rangeStart || !itemStart) return null;
  const total = rangeEnd - rangeStart;
  if (total <= 0) return null;
  const left = Math.max(0, ((itemStart - rangeStart) / total) * 100);
  const width = Math.min(100 - left, Math.max(1, ((Math.min(itemEnd, rangeEnd) - itemStart) / total) * 100));
  return { left: `${left}%`, width: `${width}%` };
}

const _STAGE_FILE_PREFIX = { unpacked: "01_unpacked", typed: "02_typed" };

function nodeLabel(nodeKey, datasetById) {
  const m = /^silver-(unpacked|typed)-(\d+)$/.exec(nodeKey);
  if (m) {
    const ds = datasetById[Number(m[2])];
    return `${ds?.name || `#${m[2]}`} (${_STAGE_FILE_PREFIX[m[1]]})`;
  }
  const ds = datasetById[Number(nodeKey)];
  return ds?.name || `#${nodeKey}`;
}

// Regroupe les entrées de GET .../node-status par couche puis canvas — seulement pour un projet
// orchestration_mode='flows' (layer_id/canvas posés, voir dag_render.flow_node_grouping_map) ;
// `ungrouped` reste la liste à plat sinon (zéro régression visuelle pour tout projet legacy,
// l'immense majorité aujourd'hui).
function buildRunTree(nodes, datasetById) {
  const layers = new Map(); // layer_id -> { name, canvases: Map(canvasKey -> { name, items }) }
  const ungrouped = [];
  for (const [nodeKey, entry] of Object.entries(nodes || {})) {
    const item = { nodeKey, label: nodeLabel(nodeKey, datasetById), ...entry };
    if (entry.layer_id == null) {
      ungrouped.push(item);
      continue;
    }
    if (!layers.has(entry.layer_id)) layers.set(entry.layer_id, { name: entry.layer_name, canvases: new Map() });
    const layer = layers.get(entry.layer_id);
    const canvasKey = entry.canvas_id ?? "default";
    if (!layer.canvases.has(canvasKey)) layer.canvases.set(canvasKey, { name: entry.canvas_name, items: [] });
    layer.canvases.get(canvasKey).items.push(item);
  }
  return { layers, ungrouped };
}

export default function RunDetailTree({ project, run, datasetById, t }) {
  const [nodeStatus, setNodeStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const pollTimerRef = useRef(null);

  useEffect(() => {
    let cancelled = false;
    const poll = () => {
      medallionApi.getRunNodeStatus(project.id, run.id).then((res) => {
        if (cancelled) return;
        setNodeStatus(res);
        setLoading(false);
        if (res.run_state === "queued" || res.run_state === "running") {
          pollTimerRef.current = setTimeout(poll, 2500);
        }
      }).catch(() => {
        if (cancelled) return;
        setLoading(false);
        pollTimerRef.current = setTimeout(poll, 4000);
      });
    };
    poll();
    return () => { cancelled = true; if (pollTimerRef.current) clearTimeout(pollTimerRef.current); };
  }, [project.id, run.id]);

  if (loading && !nodeStatus) return <div style={{ padding: 10, color: "var(--text-muted)", fontSize: 12.5 }}>{t("medallion.runs.detailLoading")}</div>;
  const nodes = nodeStatus?.nodes || {};
  if (Object.keys(nodes).length === 0) return <div style={{ padding: 10, color: "var(--text-muted)", fontSize: 12.5 }}>{t("medallion.runs.detailEmpty")}</div>;

  const { layers, ungrouped } = buildRunTree(nodes, datasetById);
  const rangeStart = run.started_at ? new Date(run.started_at).getTime() : null;
  const rangeEnd = run.finished_at ? new Date(run.finished_at).getTime() : Date.now();

  const Row = ({ label, status, indent, span, error }) => (
    <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "3px 0" }} title={error || ""}>
      <span style={{ width: 220 - indent * 16, marginLeft: indent * 16, flexShrink: 0, fontSize: 12.5, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
        {label}
      </span>
      <Badge tone={NODE_STATE_TONE[status]}>{t(`medallion.runs.nodeState.${status}`)}</Badge>
      <div style={{ flex: 1, minWidth: 60, height: 7, background: "var(--border)", borderRadius: 4, position: "relative" }}>
        {span && <div style={{ position: "absolute", top: 0, bottom: 0, left: span.left, width: span.width, background: "var(--accent)", borderRadius: 4 }} />}
      </div>
    </div>
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 2, padding: "6px 4px" }}>
      {[...layers.entries()]
        .sort((a, b) => a[1].name.localeCompare(b[1].name))
        .map(([layerId, layer]) => {
          const layerItems = [...layer.canvases.values()].flatMap((c) => c.items);
          return (
            <div key={layerId}>
              <Row label={layer.name} status={aggregateStatus(layerItems)} indent={0} span={null} />
              {[...layer.canvases.entries()].map(([canvasKey, canvas]) => (
                <div key={canvasKey}>
                  <Row label={canvas.name} status={aggregateStatus(canvas.items)} indent={1} span={null} />
                  {canvas.items.map((item) => (
                    <Row
                      key={item.nodeKey} label={item.label} status={item.status} indent={2} error={item.error}
                      span={ganttSpan(rangeStart, rangeEnd, item.started_at ? new Date(item.started_at).getTime() : null, item.finished_at ? new Date(item.finished_at).getTime() : Date.now())}
                    />
                  ))}
                </div>
              ))}
            </div>
          );
        })}
      {ungrouped.map((item) => (
        <Row
          key={item.nodeKey} label={item.label} status={item.status} indent={0} error={item.error}
          span={ganttSpan(rangeStart, rangeEnd, item.started_at ? new Date(item.started_at).getTime() : null, item.finished_at ? new Date(item.finished_at).getTime() : Date.now())}
        />
      ))}
    </div>
  );
}
