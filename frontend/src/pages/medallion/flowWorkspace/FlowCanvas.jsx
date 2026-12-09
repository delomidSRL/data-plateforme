import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { ReactFlow, ReactFlowProvider, useReactFlow, Background, Controls, Panel, Handle, Position, SelectionMode } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { LAYER_COLOR } from "../layerColors.js";
import { RUN_STATUS_COLOR } from "../RunButton.jsx";
import { layoutFlowGraph } from "./dagreLayout.js";
import FlowNodeWidget from "./FlowNodeWidget.jsx";

// Module 21 étape 3 — canvas générique pour UN flux (nœuds DATASET/FLOW/PROJECT), par-dessus
// @xyflow/react + dagre, les mêmes libs que LineageCanvas.jsx (qui reste, lui, la vue « Lignée
// complète » dataset-par-dataset — ce fichier ne le modifie jamais). Layout dagre calculé une
// seule fois par graphe chargé (pas à chaque rendu, contrairement à LineageCanvas) : les
// positions manuelles (drag) et le layout dagre sont deux sources séparées, fusionnées
// seulement à l'affichage — "Réorganiser" se contente de vider les overrides.
const NODE_WIDTH = 220;
const NODE_HEIGHT = 92;

// Module 21 étape 6 — couleur de la pastille d'un nœud PROJECT (flux de domaine), par état du
// dernier FlowNodeRun (voir DomainDetail.jsx) ; absent/pending -> couleur neutre par défaut de
// FlowNodeWidget (data.layerColor undefined). Même palette que RunButton.RUN_STATUS_COLOR (pas
// de token success/info dédié dans ce design system, voir QualityTab.jsx).
const RUN_STATE_COLOR = {
  running: "var(--ember)", success: "#2f9e6e", failed: "var(--danger)", upstream_failed: "var(--danger)",
};

// Module 21 — correctif pré-recette, point 3 : un port n'est visible (et donc "tirable") que
// sur un canvas interactif (data.connectable, posé par FlowCanvas selon !readOnly) — sur un
// canvas en lecture seule (DomainDetail.jsx), les ports restent invisibles comme avant.
const HANDLE_STYLE_VISIBLE = { width: 9, height: 9, background: "var(--text-muted)", border: "2px solid var(--surface)" };
const HANDLE_STYLE_HIDDEN = { opacity: 0 };

// Module 21 — correctif pré-recette, point 5 : statut en direct d'un nœud — même convention
// visuelle que RunButton.jsx (orange+spinner en cours, vert succès, rouge échec, message
// d'erreur en title), posée ici sur le nœud du canvas lui-même plutôt que sur un bouton séparé.
function RunStatusDot({ status, error, title }) {
  if (!status) return null;
  if (status === "running") return <span className="run-spinner" title={title} />;
  if (status !== "success" && status !== "failed") return null;
  return <span title={error || title} style={{ width: 8, height: 8, borderRadius: "50%", background: RUN_STATUS_COLOR[status], flexShrink: 0 }} />;
}

// Réorganisation Erasmus / §0 suite — même chaîne "+" (bronze -> 01_unpacked/02_typed ->
// 03_standardized -> 04_annotated -> {05_validated, 05_quarantine}) que LineageCanvas.jsx's
// DatasetNode, portée ici verbatim (mêmes styles, mêmes clés i18n) pour que l'onglet Flows
// l'offre aussi. Chaque bouton est gâté sur la prop correspondante : absente => pas de bouton.
const CUSTOM_STAGE_LABELS = new Set(["standardized", "annotated", "validated", "quarantine"]);

function DatasetNode({ data, selected }) {
  const { t } = useTranslation();
  const handleStyle = data.connectable ? HANDLE_STYLE_VISIBLE : HANDLE_STYLE_HIDDEN;
  return (
    <div
      className="card"
      style={{
        padding: "10px 14px", minWidth: 190, borderLeft: `3px solid ${data.layerColor || "var(--border)"}`,
        boxShadow: selected ? "0 0 0 2px var(--ember)" : "0 1px 3px rgba(0,0,0,.08)",
        cursor: data.onClick ? "pointer" : "default", position: "relative",
      }}
      onClick={(e) => {
        // Ctrl/Cmd (multi-sélection) ou Shift (sélection par rectangle) : laisser xyflow gérer
        // la sélection du nœud sans ouvrir le panneau dataset par-dessus.
        if (e.ctrlKey || e.metaKey || e.shiftKey) return;
        data.onClick?.(e);
      }}
    >
      {data.layer === "bronze" && data.payloadBacked && (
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
      <Handle type="target" position={Position.Left} style={handleStyle} />
      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
        <div style={{ fontSize: 10.5, textTransform: "uppercase", letterSpacing: ".06em", color: "var(--text-muted)", fontFamily: "var(--font-m)", flex: 1 }}>{data.layer}</div>
        {data.previewStageLabel && (
          <span
            className="badge"
            title={t(CUSTOM_STAGE_LABELS.has(data.previewStageLabel) ? "medallion.structuration.customStageBadgeHint" : "medallion.structuration.instantPreviewHint")}
            style={{ fontSize: 9.5, padding: "1px 6px", border: "1px solid var(--ember)", color: "var(--ember)", background: "var(--ember-soft)" }}
          >
            {data.previewStageLabel}
          </span>
        )}
        {data.ghost && <span className="badge" style={{ fontSize: 9.5, padding: "1px 6px" }}>{data.ghostLabel}</span>}
        <RunStatusDot status={data.runStatus?.status} error={data.runStatus?.error} />
      </div>
      <div style={{ fontWeight: 600, fontSize: 13.5, marginTop: 2 }}>{data.name}</div>
      <Handle type="source" position={Position.Right} style={handleStyle} />
    </div>
  );
}

const nodeTypes = { flowNode: FlowNodeWidget, datasetNode: DatasetNode };

// Agrégation best-effort pour un nœud FLOW replié : regarde seulement les nœuds DATASET
// DIRECTS du canvas référencé déjà en cache (un niveau, pas de récursion dans les FLOW imbriqués
// plus profonds) — couvre le cas courant (Master Flow de couche -> canvas direct de datasets),
// suffisant pour voir "ça tourne/c'est bon/ça a cassé" sans drill-down.
function aggregateRunStatus(refGraphNodes, datasetRunStatus) {
  const statuses = refGraphNodes
    .filter((n) => n.kind === "DATASET")
    .map((n) => datasetRunStatus[String(n.dataset_id)]?.status)
    .filter(Boolean);
  if (statuses.length === 0) return undefined;
  if (statuses.includes("running")) return { status: "running" };
  if (statuses.includes("failed")) return { status: "failed" };
  if (statuses.every((s) => s === "success")) return { status: "success" };
  return undefined;
}

// Même rôle que son homonyme dans LineageCanvas.jsx : fitView ne s'applique qu'au montage,
// donc on re-cadre à la main quand le nombre de nœuds change (chargement async) — seulement
// tant qu'aucun viewport d'onglet n'est déjà mémorisé (voir hasSavedViewport plus bas).
function FitViewOnChange({ nodeCount }) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    if (nodeCount === 0) return;
    const id = requestAnimationFrame(() => fitView({ padding: 0.15, duration: 200 }));
    return () => cancelAnimationFrame(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodeCount, fitView]);
  return null;
}

// Palette rapide Ctrl+K / lien profond ?node= — centre le canvas sur un nœud précis une fois
// qu'il est bien présent dans la liste rendue (peut arriver un rendu après le chargement async).
function CenterOnNode({ nodeId, nodes, onDone }) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    if (!nodeId || !nodes.some((n) => n.id === nodeId)) return;
    const id = requestAnimationFrame(() => {
      fitView({ nodes: [{ id: nodeId }], duration: 250, maxZoom: 1.2 });
      onDone?.();
    });
    return () => cancelAnimationFrame(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodeId, nodes, fitView]);
  return null;
}

function FlowCanvasInner({
  nodes, edges, onNodeDragStop, onDoubleClickFlowNode, canDrop, onDropFlowNode,
  defaultViewport, onMoveEnd, centerNodeId, onCenterDone, hasCustomLayout, onReorganize, reorganizeLabel, dropHint,
  onRunFlow, runFlowLabel, onOpenParams, paramsLabel, onConnectNodes, onEdgeClick, onNodeContextMenu,
  onValidateFlow, validateLabel, connectable, onSelectionChange,
}) {
  const { screenToFlowPosition } = useReactFlow();
  const [dragOver, setDragOver] = useState(false);
  const hasSavedViewport = !!defaultViewport;

  const handleNodeDoubleClick = (event, node) => {
    if (!node.data?.refFlowId) return;
    onDoubleClickFlowNode?.(node.data.refFlowId, { newTab: event.ctrlKey || event.metaKey });
  };

  const handleNodeContextMenu = (event, node) => {
    if (!onNodeContextMenu) return;
    event.preventDefault();
    onNodeContextMenu(event, node);
  };

  const handleEdgeClick = (event, edge) => {
    if (!onEdgeClick) return;
    event.stopPropagation();
    onEdgeClick(edge);
  };

  // Sélection multiple de nœuds (rectangle Shift+glisser, ou Ctrl/Cmd+clic nœud par nœud — voir
  // la garde posée dans DatasetNode plus haut) — remontée telle quelle à FlowWorkspace.jsx, qui
  // seul connaît project/flows/layers/datasets nécessaires pour proposer "Déplacer vers…".
  // useCallback — identité stable obligatoire : @xyflow/react ré-abonne son SelectionListener
  // interne à chaque changement d'identité de cette prop, donc une fonction recréée à chaque
  // rendu déclenche un setState (remontée dans FlowWorkspace) → re-rendu → nouvelle fonction →
  // boucle infinie (React #185 observé en prod avant ce correctif).
  const handleSelectionChange = useCallback(({ nodes: selected }) => {
    onSelectionChange?.(selected.map((n) => n.id));
  }, [onSelectionChange]);

  const handleDragOver = (e) => {
    if (!canDrop) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    setDragOver(true);
  };
  const handleDragLeave = () => setDragOver(false);
  const handleDrop = (e) => {
    setDragOver(false);
    if (!canDrop) return;
    e.preventDefault();
    let payload = null;
    try {
      payload = JSON.parse(e.dataTransfer.getData("application/json") || "null");
    } catch {
      payload = null;
    }
    if (!payload || payload.kind !== "FLOW") return;
    const pos = screenToFlowPosition({ x: e.clientX, y: e.clientY });
    onDropFlowNode?.(payload.refFlowId, pos.x, pos.y);
  };

  return (
    <ReactFlow
      nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView={!hasSavedViewport} minZoom={0.05}
      proOptions={{ hideAttribution: true }} onNodeDragStop={onNodeDragStop}
      onNodeDoubleClick={handleNodeDoubleClick}
      defaultViewport={defaultViewport} onMoveEnd={(_e, viewport) => onMoveEnd?.(viewport)}
      onDragOver={handleDragOver} onDragLeave={handleDragLeave} onDrop={handleDrop}
      nodesConnectable={connectable} onConnect={connectable ? (c) => onConnectNodes?.(c.source, c.target) : undefined}
      onNodeContextMenu={handleNodeContextMenu} onEdgeClick={handleEdgeClick}
      edgesFocusable={connectable} elementsSelectable onSelectionChange={handleSelectionChange}
      selectionMode={SelectionMode.Partial}
    >
      <Background color="var(--border)" gap={18} />
      <Controls showInteractive={false} />
      {!hasSavedViewport && <FitViewOnChange nodeCount={nodes.length} />}
      <CenterOnNode nodeId={centerNodeId} nodes={nodes} onDone={onCenterDone} />
      {(hasCustomLayout || onRunFlow || onOpenParams || onValidateFlow) && (
        <Panel position="top-right" style={{ display: "flex", gap: 6 }}>
          {onValidateFlow && (
            <button type="button" className="btn-ghost" style={{ padding: "5px 10px", fontSize: 11.5, background: "var(--surface)" }} onClick={onValidateFlow}>
              {validateLabel}
            </button>
          )}
          {onOpenParams && (
            <button type="button" className="btn-ghost" style={{ padding: "5px 10px", fontSize: 11.5, background: "var(--surface)" }} onClick={onOpenParams}>
              {paramsLabel}
            </button>
          )}
          {onRunFlow && (
            <button type="button" className="btn-primary" style={{ padding: "5px 10px", fontSize: 11.5 }} onClick={onRunFlow}>
              {runFlowLabel}
            </button>
          )}
          {hasCustomLayout && (
            <button type="button" className="btn-ghost" style={{ padding: "5px 10px", fontSize: 11.5, background: "var(--surface)" }} onClick={onReorganize}>
              {reorganizeLabel}
            </button>
          )}
        </Panel>
      )}
      {canDrop && dragOver && (
        <Panel position="top-center">
          <div className="badge badge-accent" style={{ fontSize: 11 }}>{dropHint}</div>
        </Panel>
      )}
    </ReactFlow>
  );
}

export default function FlowCanvas({
  flow, nodes: rawNodes = [], edges: rawEdges = [], datasets = [], flows = [], layers = [],
  domainProjects = {}, nodeRunStates = {}, datasetRunStatus = {},
  graphCache, ensureGraphLoaded, onDoubleClickFlowNode, onDropFlowNode, onRunFlow, onOpenParams, onEditNodeBindings,
  onCreateEdge, onDeleteEdge, onNodeContextMenu, onValidateFlow, onOpenDataset,
  onOpenStructuration, onCreateStandardized, onCreateAnnotated, onCreateValidated, onCreateQuarantine,
  onSelectionChange, defaultViewport, onMoveEnd, centerNodeId, onCenterDone, readOnly = false,
}) {
  const { t } = useTranslation();

  // En mémoire seulement (décision 13 du plan) — réinitialisé dès que le graphe est rechargé
  // (nouvelle identité de `rawNodes`) ou qu'on change de flux.
  const [positionOverrides, setPositionOverrides] = useState({});
  useEffect(() => { setPositionOverrides({}); }, [flow.id, rawNodes]);

  // Surlignage visuel de la sélection multiple — en plus de la remontée vers FlowWorkspace.jsx
  // (onSelectionChange), gardé localement pour poser `selected` sur les bons nœuds dans
  // positionedNodes ci-dessous (ce composant est contrôlé : @xyflow/react ne réapplique jamais
  // de lui-même le surlignage sur la prop `nodes` qu'on lui repasse). Remis à vide gratuitement
  // à chaque changement d'onglet puisque FlowWorkspace.jsx monte ce composant avec key={flowId}.
  const [selectedIds, setSelectedIds] = useState(() => new Set());

  const layoutPositions = useMemo(
    () => layoutFlowGraph(rawNodes, rawEdges, { nodeWidth: NODE_WIDTH, nodeHeight: NODE_HEIGHT }),
    [rawNodes, rawEdges],
  );

  const datasetById = useMemo(() => Object.fromEntries(datasets.map((d) => [d.id, d])), [datasets]);
  const flowById = useMemo(() => Object.fromEntries(flows.map((f) => [f.id, f])), [flows]);
  const layerRoleById = useMemo(() => Object.fromEntries(layers.map((l) => [l.id, l.role])), [layers]);
  const ghostLabel = t("medallion.flowWorkspace.node.ghost");
  const lastRunLabel = t("medallion.flowWorkspace.node.lastRunUnavailable");

  const xyNodes = useMemo(() => rawNodes.map((n) => {
    const id = String(n.id);
    if (n.kind === "DATASET") {
      const dataset = datasetById[n.dataset_id];
      const name = dataset?.name || "";
      return {
        id, type: "datasetNode",
        data: {
          layer: dataset?.layer, name: dataset?.name || `#${n.dataset_id}`, layerColor: LAYER_COLOR[dataset?.layer],
          ghost: n.is_ghost, ghostLabel, connectable: !readOnly, runStatus: datasetRunStatus[String(n.dataset_id)],
          onClick: dataset ? () => onOpenDataset?.(dataset.id) : undefined,
          // Réorganisation Erasmus / §0 suite — chaîne "+" portée depuis LineageCanvas.jsx :
          // même dérivation par préfixe de nom, même garde sur le canvas actif (flow.id) passé
          // en 3e argument pour que toute la chaîne reste groupée dans CE canvas
          // (medallion_crud._attach_dataset_to_canvas honore DatasetCreate.flow_id).
          payloadBacked: dataset?.payload_backed,
          previewStageLabel: dataset?.layer === "silver" && name.startsWith("01_unpacked_") ? "unpacked"
            : dataset?.layer === "silver" && name.startsWith("02_typed_") ? "typed"
            : dataset?.layer === "silver" && name.startsWith("03_standardized_") ? "standardized"
            : dataset?.layer === "silver" && name.startsWith("04_annotated_") ? "annotated"
            : dataset?.layer === "silver" && name.startsWith("05_validated_") ? "validated"
            : dataset?.layer === "silver" && name.startsWith("05_quarantine_") ? "quarantine"
            : undefined,
          onOpenStructuration: dataset?.layer === "bronze" && dataset?.payload_backed && onOpenStructuration
            ? () => onOpenStructuration(dataset.id, null, true) : undefined,
          onCreateStandardized: dataset?.layer === "silver" && name.startsWith("02_typed_") && onCreateStandardized
            ? () => onCreateStandardized(dataset.id, name, flow.id) : undefined,
          onCreateAnnotated: dataset?.layer === "silver" && name.startsWith("03_standardized_") && onCreateAnnotated
            ? () => onCreateAnnotated(dataset.id, name, flow.id) : undefined,
          onCreateValidated: dataset?.layer === "silver" && name.startsWith("04_annotated_") && onCreateValidated
            ? () => onCreateValidated(dataset.id, name, flow.id) : undefined,
          onCreateQuarantine: dataset?.layer === "silver" && name.startsWith("04_annotated_") && onCreateQuarantine
            ? () => onCreateQuarantine(dataset.id, name, flow.id) : undefined,
        },
      };
    }
    if (n.kind === "FLOW") {
      const refFlow = flowById[n.ref_flow_id];
      const refGraph = graphCache.get(n.ref_flow_id);
      const runStatus = refGraph ? aggregateRunStatus(refGraph.nodes, datasetRunStatus) : undefined;
      return {
        id, type: "flowNode",
        data: {
          refFlowId: n.ref_flow_id, kindLabel: t("medallion.flowWorkspace.node.flowKind"),
          label: refFlow?.name || `#${n.ref_flow_id}`,
          layerColor: refFlow?.layer_id != null ? LAYER_COLOR[layerRoleById[refFlow.layer_id]] : undefined,
          taskCount: refGraph ? refGraph.nodes.length : null,
          taskCountLabel: refGraph ? t("medallion.flowWorkspace.node.taskCount", { count: refGraph.nodes.length }) : "",
          miniNodes: refGraph?.nodes, miniEdges: refGraph?.edges,
          lastRunLabel: runStatus ? t(`medallion.flowWorkspace.node.runStatus.${runStatus.status}`) : lastRunLabel,
          runStatus, ensureLoaded: () => ensureGraphLoaded(n.ref_flow_id),
          onEditBindings: !readOnly && onEditNodeBindings ? () => onEditNodeBindings(n) : null,
          bindingsLabel: t("medallion.flowWorkspace.bindingsModal.toolbarButton"),
          connectable: !readOnly,
        },
      };
    }
    // kind === "PROJECT" — flux de domaine (Étape 6), jamais de drill-down (refFlowId reste
    // null). `domainProjects`/`nodeRunStates` ne sont fournis que par DomainDetail.jsx ; vides
    // pour FlowWorkspace.jsx (canvas de projet, où un nœud PROJECT n'apparaît jamais).
    const project = domainProjects[n.ref_project_id];
    const runState = nodeRunStates[n.id];
    return {
      id, type: "flowNode",
      data: {
        refFlowId: null, kindLabel: t("medallion.flowWorkspace.node.projectKind"),
        label: project?.name || `#${n.ref_project_id}`,
        layerColor: RUN_STATE_COLOR[runState],
        taskCount: project ? 1 : null,
        taskCountLabel: project ? `${project.environment} · v${project.active_version_id ?? "—"}` : "",
        lastRunLabel: runState ? t(`medallion.domains.nodeState.${runState}`) : lastRunLabel,
        ensureLoaded: () => {},
        connectable: !readOnly,
      },
    };
  }), [
    rawNodes, datasetById, flowById, layerRoleById, graphCache, ghostLabel, lastRunLabel, ensureGraphLoaded,
    onEditNodeBindings, readOnly, domainProjects, nodeRunStates, datasetRunStatus, onOpenDataset, t, flow.id,
    onOpenStructuration, onCreateStandardized, onCreateAnnotated, onCreateValidated, onCreateQuarantine,
  ]);

  const positionedNodes = useMemo(() => xyNodes.map((n) => ({
    ...n,
    position: positionOverrides[n.id] || layoutPositions[n.id] || { x: 0, y: 0 },
    selected: selectedIds.has(n.id) || (centerNodeId != null && n.id === String(centerNodeId)),
  })), [xyNodes, positionOverrides, layoutPositions, centerNodeId, selectedIds]);

  const xyEdges = useMemo(() => rawEdges.map((e) => ({
    id: String(e.id), source: String(e.from_node_id), target: String(e.to_node_id),
    style: { stroke: "var(--border)", strokeWidth: 1.5 },
  })), [rawEdges]);

  const handleNodeDragStop = (_evt, node) => {
    if (readOnly) return;
    setPositionOverrides((prev) => ({ ...prev, [node.id]: { x: node.position.x, y: node.position.y } }));
  };

  const canDrop = !readOnly && (flow.scope === "project_master" || flow.scope === "layer_master") && !!onDropFlowNode;
  const hasCustomLayout = Object.keys(positionOverrides).length > 0;

  const rawNodeById = useMemo(() => Object.fromEntries(rawNodes.map((n) => [String(n.id), n])), [rawNodes]);
  const handleNodeContextMenu = (event, node) => {
    const raw = rawNodeById[node.id];
    if (raw) onNodeContextMenu?.(event, raw);
  };
  const handleEdgeClick = (edge) => {
    const raw = rawEdges.find((e) => String(e.id) === edge.id);
    if (raw) onDeleteEdge?.(raw);
  };
  // useCallback — même raison que son homonyme dans FlowCanvasInner ci-dessus : cette fonction
  // retraverse encore une couche de props avant d'atteindre @xyflow/react, donc son identité doit
  // elle aussi rester stable tant que `onSelectionChange` (fourni par FlowWorkspace.jsx) et
  // `rawNodeById` (déjà mémoïsé sur `rawNodes`) ne changent pas.
  const handleSelectionChange = useCallback((ids) => {
    setSelectedIds(new Set(ids));
    onSelectionChange?.(ids.map((id) => rawNodeById[id]).filter(Boolean));
  }, [onSelectionChange, rawNodeById]);

  return (
    <div style={{ height: "calc(100vh - 360px)", minHeight: 480, background: "var(--surface)", border: "1px solid var(--border)", borderRadius: "var(--radius)" }}>
      <ReactFlowProvider>
        <FlowCanvasInner
          nodes={positionedNodes} edges={xyEdges} onNodeDragStop={handleNodeDragStop}
          onDoubleClickFlowNode={onDoubleClickFlowNode} canDrop={canDrop} onDropFlowNode={onDropFlowNode}
          defaultViewport={defaultViewport} onMoveEnd={onMoveEnd} centerNodeId={centerNodeId != null ? String(centerNodeId) : null}
          onCenterDone={onCenterDone} hasCustomLayout={hasCustomLayout} onReorganize={() => setPositionOverrides({})}
          reorganizeLabel={t("medallion.flowWorkspace.node.reorganize")} dropHint={t("medallion.flowWorkspace.dnd.dropHint")}
          onRunFlow={readOnly ? undefined : onRunFlow} runFlowLabel={t("medallion.flowWorkspace.node.runFlow")}
          onOpenParams={readOnly ? undefined : onOpenParams} paramsLabel={t("medallion.flowWorkspace.paramsModal.toolbarButton")}
          connectable={!readOnly} onConnectNodes={readOnly ? undefined : onCreateEdge}
          onEdgeClick={readOnly ? undefined : handleEdgeClick} onNodeContextMenu={readOnly ? undefined : handleNodeContextMenu}
          onValidateFlow={readOnly ? undefined : onValidateFlow} validateLabel={t("medallion.flowWorkspace.node.validate")}
          onSelectionChange={readOnly ? undefined : handleSelectionChange}
        />
      </ReactFlowProvider>
    </div>
  );
}
