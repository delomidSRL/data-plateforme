import { useEffect } from "react";
import { Handle, Position } from "@xyflow/react";
import { RUN_STATUS_COLOR } from "../RunButton.jsx";
import MiniGraphPreview from "./MiniGraphPreview.jsx";

// Module 21 étape 3 — nœud FLOW replié (§ "Nœud de flux replié") : nom, pastille couleur de
// rôle de couche, nombre de tâches, mini-aperçu non interactif, statut du dernier run. Le
// nombre de tâches/mini-aperçu viennent du graphe du flux RÉFÉRENCÉ (chargé à la demande via
// data.ensureLoaded, pas celui actuellement affiché) — data.taskCount reste `null` tant qu'il
// n'est pas encore en cache. Le statut de dernier run est toujours "—" : FlowRun/FlowNodeRun
// n'ont pas encore de route (Étape 8), ce n'est pas une régression, juste une donnée absente.
const HANDLE_STYLE_VISIBLE = { width: 9, height: 9, background: "var(--text-muted)", border: "2px solid var(--surface)" };
const HANDLE_STYLE_HIDDEN = { opacity: 0 };

export default function FlowNodeWidget({ data, selected }) {
  useEffect(() => {
    if (data.taskCount == null) data.ensureLoaded?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data.refFlowId]);

  const handleStyle = data.connectable ? HANDLE_STYLE_VISIBLE : HANDLE_STYLE_HIDDEN;

  return (
    <div
      className="card"
      style={{
        padding: "10px 14px", minWidth: 190, borderLeft: `3px solid ${data.layerColor || "var(--text-muted)"}`,
        boxShadow: selected ? "0 0 0 2px var(--ember)" : "0 1px 3px rgba(0,0,0,.08)", cursor: "pointer",
      }}
      onClick={data.onClick}
    >
      <Handle type="target" position={Position.Left} style={handleStyle} />
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontSize: 10.5, textTransform: "uppercase", letterSpacing: ".06em", color: "var(--text-muted)", fontFamily: "var(--font-m)" }}>
            {data.kindLabel}
          </div>
          <div style={{ fontWeight: 600, fontSize: 13.5, marginTop: 2, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{data.label}</div>
        </div>
        {data.miniNodes && <MiniGraphPreview nodes={data.miniNodes} edges={data.miniEdges} />}
        {/* Module 21 — correctif pré-recette, point 5 : agrégat best-effort du statut en direct
            des datasets du canvas référencé (voir FlowCanvas.aggregateRunStatus), même code
            couleur que le reste de l'app (RunButton.jsx). */}
        {data.runStatus?.status === "running" && <span className="run-spinner" style={{ flexShrink: 0 }} />}
        {(data.runStatus?.status === "success" || data.runStatus?.status === "failed") && (
          <span style={{ width: 8, height: 8, borderRadius: "50%", background: RUN_STATUS_COLOR[data.runStatus.status], flexShrink: 0 }} />
        )}
        {/* Module 21 étape 5 — éditeur de liaisons de paramètres (${parent.X}/littéral) du nœud
            FLOW ; stopPropagation pour ne jamais déclencher le drill-down (double-clic) du nœud. */}
        {data.onEditBindings && (
          <button
            type="button" className="btn-icon" style={{ flexShrink: 0 }}
            onClick={(e) => { e.stopPropagation(); data.onEditBindings(); }}
            title={data.bindingsLabel}
          >
            ⚙
          </button>
        )}
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 6, fontSize: 11.5, color: "var(--text-muted)" }}>
        <span>{data.taskCount != null ? data.taskCountLabel : "…"}</span>
        <span>{data.lastRunLabel}</span>
      </div>
      <Handle type="source" position={Position.Right} style={handleStyle} />
    </div>
  );
}
