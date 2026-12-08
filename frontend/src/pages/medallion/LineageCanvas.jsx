import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { ReactFlow, ReactFlowProvider, useReactFlow, Background, Controls, Panel, Handle, Position } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "dagre";
import { StatusDot } from "../../components/ui/Badge.jsx";
import { RunButton, RunErrorBanner, RUN_STATUS_COLOR } from "./RunButton.jsx";
import { LAYER_COLOR } from "./layerColors.js";

const TEST_COLOR = { passed: "#2f9e6e", failed: "#c53d3d", none: "#c7cdd3" };
const SOURCE_TYPE_LABEL = { postgresql: "PostgreSQL", mysql: "MySQL", oracle: "Oracle", minio: "MinIO" };
// Module 18 §7 UX — deliberately reduced (for now) to just the two stages the guided "+"
// popup actually configures (see StructurationPanel's WIZARD_STAGES). 03/04/05
// (standardized/annotated/validated/quarantine) are dropped from the canvas, not the
// platform: still fully configurable from the bronze dataset's own "Structuration" tab
// (DatasetPanel, unconditional full view) — this only trims what shows up here.

// A fixed per-layer column broke down once a project had 100+ gold datasets (every node
// stacked in one column at arbitrary insertion order, edges crossing at random — unreadable
// regardless of spacing). dagre lays out the real dependency DAG instead: rank (x, since
// rankdir LR) comes from each node's actual longest-path depth — bronze/silver/gold still
// end up left-to-right because every real edge only ever points to an equal-or-higher layer
// (validate_lineage), but a deep gold-to-gold chain (canonical -> field -> master) now
// spreads across several ranks instead of colliding into one, and the median heuristic
// orders each rank to minimize edge crossings instead of leaving insertion order.
const NODE_WIDTH = 220;
const NODE_HEIGHT = 92;
function layoutWithDagre(flowNodes, flowEdges) {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "LR", nodesep: 28, ranksep: 90, marginx: 24, marginy: 24 });
  g.setDefaultEdgeLabel(() => ({}));
  for (const n of flowNodes) g.setNode(n.id, { width: NODE_WIDTH, height: NODE_HEIGHT });
  for (const e of flowEdges) g.setEdge(e.source, e.target);
  dagre.layout(g);
  return flowNodes.map((n) => {
    const pos = g.node(n.id);
    return pos ? { ...n, position: { x: pos.x - NODE_WIDTH / 2, y: pos.y - NODE_HEIGHT / 2 } } : n;
  });
}
// Real, registered custom-SQL datasets in the 01->05 chain (never synchronously previewed,
// unlike 01_unpacked/02_typed) — share one tooltip/badge treatment, distinct from the
// "instant preview" one those two get.
const CUSTOM_STAGE_LABELS = new Set(["standardized", "annotated", "validated", "quarantine"]);

function OriginNode({ data }) {
  return (
    <div
      className="card"
      style={{
        padding: "10px 14px", minWidth: 190, border: "1.5px dashed var(--text-muted)",
        boxShadow: data.selected ? "0 0 0 2px var(--ember)" : "none", cursor: "pointer", background: "var(--bg)",
      }}
      onClick={data.onClick}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
        <div style={{ fontSize: 10.5, textTransform: "uppercase", letterSpacing: ".06em", color: "var(--text-muted)", fontFamily: "var(--font-m)" }}>
          {data.sourceTypeLabel}
        </div>
        {data.provenance?.watched && (
          <span className="badge badge-accent" style={{ fontSize: 9.5, padding: "1px 6px" }} title={data.watchedTitle}>{data.watchedLabel}</span>
        )}
      </div>
      <div style={{ fontWeight: 600, fontSize: 13.5, marginTop: 2, fontFamily: "var(--font-m)" }}>{data.name}</div>
      {data.provenance && (
        <div style={{ marginTop: 6, fontSize: 11, color: "var(--text-muted)" }}>
          {data.provenance.file} · {data.provenance.row_count ?? "—"} {data.rowsWord}
        </div>
      )}
      <Handle type="source" position={Position.Right} style={{ opacity: 0 }} />
    </div>
  );
}

function DatasetNode({ data }) {
  const { t } = useTranslation();
  const runColor = RUN_STATUS_COLOR[data.runStatus];
  return (
    <div
      className="card"
      style={{
        padding: "10px 14px", minWidth: 190, borderLeft: `3px solid ${runColor || LAYER_COLOR[data.layer]}`,
        boxShadow: data.selected ? "0 0 0 2px var(--ember)" : "0 1px 3px rgba(0,0,0,.08)", cursor: "pointer",
        position: "relative",
      }}
      onClick={data.onClick}
    >
      {data.onRun && (
        <RunButton onRun={data.onRun} status={data.runStatus} title={t("medallion.run.button")} />
      )}
      {data.layer === "bronze" && data.payloadBacked && (
        // Module 6 extension (payload & structuration) — a shortcut straight to profiling,
        // available the moment the bronze node exists. Module 18 §7 UX — its guided popup is
        // what actually produces the "unpacked"/"typed" preview nodes below, once saved.
        <button
          type="button"
          title="Application data quality"
          onClick={(e) => { e.stopPropagation(); data.onOpenStructuration?.(); }}
          style={{
            position: "absolute", top: -9, right: -9, width: 20, height: 20, borderRadius: "50%",
            border: "1.5px solid var(--ember)", background: "var(--ember-soft)", color: "var(--ember)",
            fontSize: 14, lineHeight: "17px", fontWeight: 700, cursor: "pointer", padding: 0,
          }}
        >
          +
        </button>
      )}
      {data.onCreateStandardized && (
        // UX ask — a shortcut straight from "02 typed" into authoring 03_standardized_<name>
        // as a real silver dataset (DatasetPanel, pre-seeded: upstream = this bronze, a
        // starter SELECT off {{ ref('02_typed_<name>') }}) — the SQL editor's own "Tables
        // disponibles" column-click-to-insert already works the moment that upstream is
        // checked, no extra wiring needed here.
        <button
          type="button"
          title={t("medallion.panel.createStandardizedHint")}
          onClick={(e) => { e.stopPropagation(); data.onCreateStandardized(); }}
          style={{
            position: "absolute", top: -9, right: -9, width: 20, height: 20, borderRadius: "50%",
            border: "1.5px solid var(--ember)", background: "var(--ember-soft)", color: "var(--ember)",
            fontSize: 14, lineHeight: "17px", fontWeight: 700, cursor: "pointer", padding: 0,
          }}
        >
          +
        </button>
      )}
      {data.onCreateAnnotated && (
        // Same shortcut, one stage further: a real, registered 03_standardized_<name> node's
        // own "+" authors 04_annotated_<name> off it, exact same pre-seeded pattern.
        <button
          type="button"
          title={t("medallion.panel.createAnnotatedHint")}
          onClick={(e) => { e.stopPropagation(); data.onCreateAnnotated(); }}
          style={{
            position: "absolute", top: -9, right: -9, width: 20, height: 20, borderRadius: "50%",
            border: "1.5px solid var(--ember)", background: "var(--ember-soft)", color: "var(--ember)",
            fontSize: 14, lineHeight: "17px", fontWeight: 700, cursor: "pointer", padding: 0,
          }}
        >
          +
        </button>
      )}
      {(data.onCreateValidated || data.onCreateQuarantine) && (
        // A 04_annotated_<name> node spawns TWO independent children, never linked to each
        // other (both read 04_annotated directly) — two separate "+" buttons side by side
        // rather than the single one every other stage gets.
        <div style={{ position: "absolute", top: -9, right: -9, display: "flex", gap: 4 }}>
          {data.onCreateValidated && (
            <button
              type="button"
              title={t("medallion.panel.createValidatedHint")}
              onClick={(e) => { e.stopPropagation(); data.onCreateValidated(); }}
              style={{
                width: 20, height: 20, borderRadius: "50%",
                border: "1.5px solid var(--ember)", background: "var(--ember-soft)", color: "var(--ember)",
                fontSize: 14, lineHeight: "17px", fontWeight: 700, cursor: "pointer", padding: 0,
              }}
            >
              +
            </button>
          )}
          {data.onCreateQuarantine && (
            <button
              type="button"
              title={t("medallion.panel.createQuarantineHint")}
              onClick={(e) => { e.stopPropagation(); data.onCreateQuarantine(); }}
              style={{
                width: 20, height: 20, borderRadius: "50%",
                border: "1.5px solid var(--ember)", background: "var(--ember-soft)", color: "var(--ember)",
                fontSize: 14, lineHeight: "17px", fontWeight: 700, cursor: "pointer", padding: 0,
              }}
            >
              +
            </button>
          )}
        </div>
      )}
      <Handle type="target" position={Position.Left} style={{ opacity: 0 }} />
      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
        {(data.selectionMode || data.flowPickMode) && (
          // UX ask — "Lancer la sélection" (run) / flow-copy feature (copy) : choisir
          // plusieurs nœuds sur le canvas en une seule fois. Une checkbox plutôt qu'une
          // nouvelle couleur de bordure/coche — le bouton RUN (coin haut-gauche) et son halo
          // de statut gardent leur sens propre, celle-ci n'en est qu'une troisième, sans
          // ambiguïté visuelle avec les deux autres. Les deux modes sont mutuellement
          // exclusifs dans l'UI (ProjectDetail.jsx) donc un seul des deux est jamais actif ici.
          <input
            type="checkbox" checked={!!(data.flowPickMode ? data.selectedForFlow : data.selectedForRun)}
            onClick={(e) => e.stopPropagation()}
            onChange={() => (data.flowPickMode ? data.onToggleFlowSelect?.() : data.onToggleSelect?.())}
            style={{ margin: 0, cursor: "pointer" }}
          />
        )}
        <div style={{ fontSize: 10.5, textTransform: "uppercase", letterSpacing: ".06em", color: "var(--text-muted)", fontFamily: "var(--font-m)" }}>{data.layer}</div>
        {data.previewStageLabel && (
          // Module 18 §7 UX — silver.01_unpacked_<name>/silver.02_typed_<name>
          // (materialize_unpacked_typed_sync): a real silver node, same design as any other,
          // just flagged ember/orange since it's an instant preview, not a registered dataset.
          // "standardized"/"annotated"/"validated"/"quarantine" are the exception — real,
          // registered custom-SQL datasets (built normally, never synchronously previewed),
          // tagged the same way purely for visual continuity along the whole 01->05 chain, so
          // they get their own, shared tooltip text instead of the "instant preview" one.
          <span
            className="badge"
            title={t(CUSTOM_STAGE_LABELS.has(data.previewStageLabel) ? "medallion.structuration.customStageBadgeHint" : "medallion.structuration.instantPreviewHint")}
            style={{ fontSize: 9.5, padding: "1px 6px", border: "1px solid var(--ember)", color: "var(--ember)", background: "var(--ember-soft)" }}
          >
            {data.previewStageLabel}
          </span>
        )}
        {data.transformType === "python" && (
          <span className="badge badge-accent" style={{ fontSize: 9.5, padding: "1px 6px" }}>{data.mlObjectiveLabel}</span>
        )}
        {data.codeModified && (
          // Module 19 §4.4 — its file diverges from what the declarative form would generate
          // (or was created directly in the Code tab); the form is read-only until resolved.
          <span className="badge badge-accent" style={{ fontSize: 9.5, padding: "1px 6px" }} title={data.codeModifiedLabel}>{data.codeModifiedLabel}</span>
        )}
        {data.layer === "gold" && data.published && (
          <span className="badge badge-accent" style={{ fontSize: 9.5, padding: "1px 6px" }} title={data.publishedLabel}>{data.publishedLabel}</span>
        )}
        {data.layer === "gold" && data.dashboard && (
          <span className="badge badge-neutral" style={{ fontSize: 9.5, padding: "1px 6px" }} title={data.dashboardTitle}>{data.dashboardLabel}</span>
        )}
      </div>
      <div style={{ fontWeight: 600, fontSize: 13.5, marginTop: 2 }}>{data.name}</div>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 6, fontSize: 11.5, color: "var(--text-muted)" }}>
        <span>{data.lastRowCount != null ? data.rowsLabel : "—"}</span>
        {data.layer !== "bronze" && !data.isInstantPreview && (
          <span style={{ display: "flex", alignItems: "center", gap: 4 }}>
            <StatusDot color={TEST_COLOR[data.testStatus] || TEST_COLOR.none} /> {data.testsLabel}
          </span>
        )}
        {data.layer === "gold" && data.qualityDegraded && (
          <span style={{ display: "flex", alignItems: "center", gap: 4, color: "var(--danger)" }}>
            <StatusDot color="var(--danger)" /> {data.qualityLabel}
          </span>
        )}
      </div>
      {data.layer === "gold" && data.dashboard && (
        <div style={{ fontSize: 10.5, color: "var(--text-muted)", marginTop: 4, fontFamily: "var(--font-m)" }}>{data.dashboardDate}</div>
      )}
      {data.runStatus === "failed" && <RunErrorBanner error={data.runError} />}
      <Handle type="source" position={Position.Right} style={{ opacity: 0 }} />
    </div>
  );
}

const nodeTypes = { dataset: DatasetNode, origin: OriginNode };

// `fitView` on <ReactFlow> only ever applies once, at mount — with the lineage graph (and so
// the node count) typically arriving a render or two after that (an async fetch), the initial
// fit locks onto whatever was there first and never re-centers once the real, dagre-laid-out
// graph lands. Re-fitting imperatively whenever the node count changes (including 0 -> N on
// first load) keeps the whole graph framed without the user having to find the right zoom by hand.
function FitViewOnChange({ nodeCount }) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    if (nodeCount === 0) return;
    const id = requestAnimationFrame(() => fitView({ padding: 0.15, duration: 200 }));
    return () => cancelAnimationFrame(id);
  }, [nodeCount, fitView]);
  return null;
}

// UX ask — the auto-layout (fixed columns per layer) gets cramped once a project has more
// than a couple of datasets per layer; dragging a node now sticks (previously any re-render —
// e.g. just selecting a different node — recomputed every position from scratch and snapped
// dragged nodes right back). Kept per-project in localStorage, a per-viewer convenience: never
// synced, never read by anything else, safe to lose (private window, cleared storage, …).
const positionsStorageKey = (projectId) => `medallion.canvasPositions.${projectId}`;
function loadPositionOverrides(projectId) {
  if (!projectId) return {};
  try {
    const raw = localStorage.getItem(positionsStorageKey(projectId));
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}
function savePositionOverrides(projectId, overrides) {
  if (!projectId) return;
  try {
    localStorage.setItem(positionsStorageKey(projectId), JSON.stringify(overrides));
  } catch {
    // private window, quota exceeded, etc. — a lost manual layout tweak is harmless
  }
}

// A real edge's source can only ever be another MedallionDataset's id (upstream_dataset_ids),
// never a synthetic 01_unpacked/02_typed preview node — so a hand-written silver dataset whose
// SQL actually reads {{ ref('02_typed_<name>') }} still only records its bronze as upstream.
// Purely for display, an edge from a structured bronze is rerouted through whichever synthetic
// stage node the target's own SQL text references, closest stage first — the real
// upstream_dataset_ids this reads from (sqlByDataset, passed down from ProjectDetail) never
// changes; a target with no match (e.g. reading `source('bronze', ...)` or `05_validated_...`
// directly) keeps the plain bronze->target edge exactly as before.
function escapeRegExp(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
function rerouteThroughStage(bronzeNode, targetSql) {
  if (!targetSql) return null;
  const name = escapeRegExp(bronzeNode.name);
  if (new RegExp(`ref\\(['"]02_typed_${name}['"]\\)`).test(targetSql)) return `silver-typed-${bronzeNode.id}`;
  if (new RegExp(`ref\\(['"]01_unpacked_${name}['"]\\)`).test(targetSql)) return `silver-unpacked-${bronzeNode.id}`;
  return null;
}

export default function LineageCanvas({
  nodes: rawNodes, edges: rawEdges, onSelect, selectedId, projectId, onOpenStructuration, onOpenSilverPreview,
  onCreateStandardized, onCreateAnnotated, onCreateValidated, onCreateQuarantine, onRunNode,
  qualityByDataset = {}, publishedByDataset = {}, dashboardByDataset = {}, sqlByDataset = {}, runStatuses = {},
  selectionMode = false, runSelection, onToggleSelect,
  flowPickMode = false, flowSelection, onToggleFlowSelect,
}) {
  const { t, i18n } = useTranslation();
  const ML_OBJECTIVE_LABEL = t("medallion.mlObjectives", { returnObjects: true });
  const publishedLabel = t("medallion.publish.badge");
  const dashboardLabel = t("medallion.suggest.dashboardBadge");
  const codeModifiedLabel = t("medallion.code.status.modified");

  const [positionOverrides, setPositionOverrides] = useState(() => loadPositionOverrides(projectId));
  useEffect(() => { setPositionOverrides(loadPositionOverrides(projectId)); }, [projectId]);

  const handleNodeDragStop = (_evt, node) => {
    setPositionOverrides((prev) => {
      const next = { ...prev, [node.id]: { x: node.position.x, y: node.position.y } };
      savePositionOverrides(projectId, next);
      return next;
    });
  };
  const resetLayout = () => {
    setPositionOverrides({});
    savePositionOverrides(projectId, {});
  };

  const { nodes, edges } = useMemo(() => {
    const origins = rawNodes.filter((n) => n.node_type === "origin");
    const byLayer = { bronze: [], silver: [], gold: [] };
    for (const n of rawNodes) if (n.node_type !== "origin") byLayer[n.layer]?.push(n);

    const flowNodes = [];
    origins.forEach((n) => {
      flowNodes.push({
        id: String(n.id),
        type: "origin",
        position: { x: 0, y: 0 },
        data: {
          name: n.name, sourceTypeLabel: SOURCE_TYPE_LABEL[n.source_type] || n.source_type,
          provenance: n.provenance, rowsWord: t("medallion.rowsWord"),
          watchedLabel: t("medallion.watched"),
          watchedTitle: n.provenance?.last_triggered_at
            ? t("medallion.watchedLastTrigger", { date: new Date(n.provenance.last_triggered_at).toLocaleString(i18n.language) })
            : t("medallion.watchedNoTriggerYet"),
          selected: selectedId === n.id, onClick: () => onSelect(n.id),
        },
      });
    });
    for (const layer of ["bronze", "silver", "gold"]) {
      byLayer[layer].forEach((n) => {
        flowNodes.push({
          id: String(n.id),
          type: "dataset",
          position: { x: 0, y: 0 },
          data: {
            layer: n.layer, name: n.name, lastRowCount: n.last_row_count, testStatus: n.last_test_status,
            transformType: n.transform_type, mlObjectiveLabel: ML_OBJECTIVE_LABEL[n.ml_objective] || "ML",
            rowsLabel: t("medallion.rows", { count: n.last_row_count }), testsLabel: t("medallion.tests"), qualityLabel: t("medallion.quality.degraded"),
            qualityDegraded: qualityByDataset[n.id]?.degraded,
            published: !!publishedByDataset[n.id], publishedLabel,
            codeModified: !!n.code_modified, codeModifiedLabel,
            dashboard: !!dashboardByDataset[n.id], dashboardLabel,
            dashboardTitle: dashboardByDataset[n.id]?.last_generated_at ? new Date(dashboardByDataset[n.id].last_generated_at).toLocaleString(i18n.language) : undefined,
            dashboardDate: dashboardByDataset[n.id]?.last_generated_at ? new Date(dashboardByDataset[n.id].last_generated_at).toLocaleDateString(i18n.language) : "",
            payloadBacked: n.payload_backed, onOpenStructuration: () => onOpenStructuration?.(n.id, null, true),
            // UX ask — same orange "stage" badge as the 01_unpacked/02_typed synthetic preview
            // nodes, for visual continuity along the whole 01->05 chain: unlike those two,
            // these are real, registered silver datasets (each created via the previous stage's
            // own "+"), not an instant preview — detected by name, the same
            // "<prefix>_<bronze>" convention used throughout this feature.
            // Réorganisation Erasmus / §0 — 01_unpacked_/02_typed_ rejoignent ce même motif
            // depuis qu'ils peuvent être de vraies lignes silver (update_dataset_structuration) ;
            // tant qu'un contrat n'a pas été resauvegardé depuis ce correctif, ils restent
            // synthétisés plus bas et ne passent jamais par cette boucle.
            previewStageLabel: n.layer === "silver" && n.name.startsWith("01_unpacked_") ? "unpacked"
              : n.layer === "silver" && n.name.startsWith("02_typed_") ? "typed"
              : n.layer === "silver" && n.name.startsWith("03_standardized_") ? "standardized"
              : n.layer === "silver" && n.name.startsWith("04_annotated_") ? "annotated"
              : n.layer === "silver" && n.name.startsWith("05_validated_") ? "validated"
              : n.layer === "silver" && n.name.startsWith("05_quarantine_") ? "quarantine"
              : undefined,
            // The "+" a real 02_typed_<name>/03_standardized_<name>/04_annotated_<name> node
            // shows to author the next stage off it, one level further down the chain each
            // time. onCreateStandardized(id, name) strips the "02_typed_" prefix itself (see
            // ProjectDetail.jsx) — a no-op for the synthetic bronze fallback below, which still
            // passes the bronze's own unprefixed id/name.
            onCreateStandardized: n.layer === "silver" && n.name.startsWith("02_typed_") && onCreateStandardized
              ? () => onCreateStandardized(n.id, n.name) : undefined,
            onCreateAnnotated: n.layer === "silver" && n.name.startsWith("03_standardized_") && onCreateAnnotated
              ? () => onCreateAnnotated(n.id, n.name) : undefined,
            onCreateValidated: n.layer === "silver" && n.name.startsWith("04_annotated_") && onCreateValidated
              ? () => onCreateValidated(n.id, n.name) : undefined,
            onCreateQuarantine: n.layer === "silver" && n.name.startsWith("04_annotated_") && onCreateQuarantine
              ? () => onCreateQuarantine(n.id, n.name) : undefined,
            onRun: onRunNode ? () => onRunNode(n.id, null) : undefined,
            runStatus: runStatuses[String(n.id)]?.status, runError: runStatuses[String(n.id)]?.error,
            selectionMode, selectedForRun: runSelection?.has(String(n.id)),
            onToggleSelect: () => onToggleSelect?.(n.id, null),
            flowPickMode, selectedForFlow: flowSelection?.has(n.id),
            onToggleFlowSelect: () => onToggleFlowSelect?.(n.id),
            selected: selectedId === n.id,
            // Flow-copy feature — in flow-pick mode, a click toggles this node's own
            // membership in the manual copy selection (checkbox, like "Lancer la sélection")
            // rather than opening the detail panel or toggling run-selection. Takes priority
            // over selectionMode: the two modes are mutually exclusive in the UI
            // (ProjectDetail.jsx never has both toggled on at once).
            onClick: flowPickMode ? () => onToggleFlowSelect?.(n.id)
              : selectionMode ? () => onToggleSelect?.(n.id, null)
              : () => onSelect(n.id),
          },
        });
      });
    }
    const edgeStyle = (dashed) => (dashed
      ? { stroke: "var(--text-muted)", strokeWidth: 1.5, strokeDasharray: "4 3" }
      : { stroke: "var(--border)", strokeWidth: 1.5 });
    const flowEdges = [];

    // Module 18 §7 UX — nothing shows up here until a contract is actually saved (n.structured,
    // set once materialize_unpacked_typed_sync has run at least once) — never merely because
    // the bronze happens to be payload-backed, and never gated on a downstream silver existing
    // either: the "+" popup's own save is what creates silver.01_unpacked_<name>/silver.02_typed_<name>,
    // so that's the only thing this waits on. Purely additive, client-side only — doesn't
    // touch or replace the real bronze->silver edges below.
    // Réorganisation Erasmus / §0 — a contract resaved since this fix (or backfilled) now has
    // real silver rows for both stages, already rendered by the generic per-node loop above
    // (same previewStageLabel/onCreateStandardized treatment as 03_standardized onward) — skip
    // synthesizing a second, duplicate pair of preview boxes for that bronze.
    const realSilverNames = new Set(byLayer.silver.map((s) => s.name));
    const structuredBronzeById = {};
    for (const n of byLayer.bronze) {
      if (!n.structured) continue;
      if (realSilverNames.has(`01_unpacked_${n.name}`) && realSilverNames.has(`02_typed_${n.name}`)) continue;
      structuredBronzeById[n.id] = n;
      const silverUnpackedId = `silver-unpacked-${n.id}`;
      const silverTypedId = `silver-typed-${n.id}`;
      flowNodes.push({
        id: silverUnpackedId,
        type: "dataset",
        position: { x: 0, y: 0 },
        data: {
          layer: "silver", name: `01_unpacked_${n.name}`, lastRowCount: null, testsLabel: t("medallion.tests"),
          previewStageLabel: "unpacked", isInstantPreview: true,
          onRun: onRunNode ? () => onRunNode(n.id, "unpacked") : undefined,
          runStatus: runStatuses[silverUnpackedId]?.status, runError: runStatuses[silverUnpackedId]?.error,
          selectionMode, selectedForRun: runSelection?.has(silverUnpackedId),
          onToggleSelect: () => onToggleSelect?.(n.id, "unpacked"),
          selected: false,
          onClick: selectionMode ? () => onToggleSelect?.(n.id, "unpacked") : () => onOpenSilverPreview?.(n.id, "unpacked"),
        },
      });
      flowNodes.push({
        id: silverTypedId,
        type: "dataset",
        position: { x: 0, y: 0 },
        data: {
          layer: "silver", name: `02_typed_${n.name}`, lastRowCount: null, testsLabel: t("medallion.tests"),
          previewStageLabel: "typed", isInstantPreview: true,
          onRun: onRunNode ? () => onRunNode(n.id, "typed") : undefined,
          runStatus: runStatuses[silverTypedId]?.status, runError: runStatuses[silverTypedId]?.error,
          selectionMode, selectedForRun: runSelection?.has(silverTypedId),
          onToggleSelect: () => onToggleSelect?.(n.id, "typed"),
          selected: false,
          onClick: selectionMode ? () => onToggleSelect?.(n.id, "typed") : () => onOpenSilverPreview?.(n.id, "typed"),
          onCreateStandardized: onCreateStandardized ? () => onCreateStandardized(n.id, n.name) : undefined,
        },
      });
      flowEdges.push({ id: `${n.id}-${silverUnpackedId}`, source: String(n.id), target: silverUnpackedId, animated: false, style: edgeStyle(true) });
      flowEdges.push({ id: `${silverUnpackedId}-${silverTypedId}`, source: silverUnpackedId, target: silverTypedId, animated: false, style: edgeStyle(true) });
    }

    rawEdges.forEach((e) => {
      const structuredBronze = structuredBronzeById[e.source];
      const reroutedSource = structuredBronze ? rerouteThroughStage(structuredBronze, sqlByDataset[e.target]) : null;
      flowEdges.push({
        id: `${e.source}-${e.target}`, source: reroutedSource || String(e.source), target: String(e.target),
        animated: false, style: edgeStyle(e.source < 0),
      });
    });

    // dagre computes every node's position from the real dependency DAG (see layoutWithDagre's
    // own comment); manually-dragged positions still win over it, applied as a final pass so
    // every node-pushing branch above stays oblivious to it.
    const laidOutNodes = layoutWithDagre(flowNodes, flowEdges);
    const positionedNodes = laidOutNodes.map((n) => (positionOverrides[n.id] ? { ...n, position: positionOverrides[n.id] } : n));
    return { nodes: positionedNodes, edges: flowEdges };
  }, [rawNodes, rawEdges, selectedId, onOpenStructuration, onOpenSilverPreview, onCreateStandardized, onCreateAnnotated, onCreateValidated, onCreateQuarantine, onRunNode, qualityByDataset, publishedByDataset, dashboardByDataset, sqlByDataset, runStatuses, selectionMode, runSelection, onToggleSelect, flowPickMode, flowSelection, onToggleFlowSelect, publishedLabel, dashboardLabel, codeModifiedLabel, i18n.language, t, positionOverrides]);

  const hasCustomLayout = Object.keys(positionOverrides).length > 0;

  return (
    <div style={{ height: "calc(100vh - 360px)", minHeight: 480, background: "var(--surface)", border: "1px solid var(--border)", borderRadius: "var(--radius)" }}>
      <ReactFlowProvider>
        <ReactFlow
          nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView minZoom={0.05}
          proOptions={{ hideAttribution: true }} onNodeDragStop={handleNodeDragStop}
        >
          <Background color="var(--border)" gap={18} />
          <Controls showInteractive={false} />
          <FitViewOnChange nodeCount={nodes.length} />
          {hasCustomLayout && (
            <Panel position="top-right">
              <button type="button" className="btn-ghost" style={{ padding: "5px 10px", fontSize: 11.5, background: "var(--surface)" }} onClick={resetLayout}>
                {t("medallion.canvasResetLayout")}
              </button>
            </Panel>
          )}
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  );
}
