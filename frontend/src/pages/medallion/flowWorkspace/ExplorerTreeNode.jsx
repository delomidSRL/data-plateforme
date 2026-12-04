import { Icon } from "../../../components/icons.jsx";

// Module 21 étape 3 — ligne récursive de l'explorateur, inspirée de TreeNode (CodeTab.jsx) :
// trois formes possibles (node.type) — "group" (repliable, Couches / une couche donnée),
// "flow" (feuille cliquable, Master Flow ou canvas enfant, glissable vers un canvas cible —
// étape de construction 10), "connection" (feuille non interactive, décision 12 du plan —
// affichage seul, pas de gestion ici). Menu contextuel : seulement sur "flow" et sur un groupe
// "layer" (node.layerId défini) — jamais sur Connexions/le groupe "Couches" lui-même.
const INDENT = 16;

function rowStyle(depth, active) {
  return {
    display: "flex", alignItems: "center", gap: 6, width: "100%", padding: "5px 8px 5px 0",
    paddingLeft: 8 + depth * INDENT, borderRadius: 7, fontSize: 12.5, textAlign: "left",
    background: active ? "var(--ember-soft)" : "transparent", color: active ? "var(--ember-600)" : "var(--text)",
  };
}

export default function ExplorerTreeNode({ node, depth, collapsed, onToggle, activeFlowId, onSelectFlow, onContextMenu }) {
  if (node.type === "connection") {
    return (
      <div
        style={{ ...rowStyle(depth, false), color: "var(--text-muted)", cursor: "default" }} title={node.sublabel}
        onContextMenu={(e) => e.preventDefault()}
      >
        <span style={{ width: 14, flexShrink: 0 }} />
        <span style={{ flexShrink: 0, opacity: .7, display: "flex" }}>{Icon.db()}</span>
        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1, minWidth: 0 }}>{node.label}</span>
        <span style={{ flexShrink: 0, fontSize: 10.5, opacity: .7 }}>{node.sublabel}</span>
      </div>
    );
  }

  if (node.type === "flow") {
    const active = node.flowId === activeFlowId;
    return (
      <button
        type="button" draggable
        onClick={(e) => onSelectFlow(node.flowId, { newTab: e.ctrlKey || e.metaKey })}
        onContextMenu={(e) => { e.preventDefault(); onContextMenu(e, { kind: "flow", flowId: node.flowId, scope: node.scope, label: node.label }); }}
        onDragStart={(e) => { e.dataTransfer.effectAllowed = "copy"; e.dataTransfer.setData("application/json", JSON.stringify({ kind: "FLOW", refFlowId: node.flowId })); }}
        style={{ ...rowStyle(depth, active), cursor: "pointer", border: "none", background: active ? "var(--ember-soft)" : "transparent" }}
      >
        <span style={{ width: 14, flexShrink: 0 }} />
        <span style={{ flexShrink: 0, opacity: .7, display: "flex" }}>{node.master ? Icon.flow() : Icon.grid()}</span>
        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1, minWidth: 0, fontWeight: node.master ? 600 : 400 }}>
          {node.label}
        </span>
      </button>
    );
  }

  // "group"
  const isCollapsed = collapsed.has(node.key);
  return (
    <div>
      <button
        type="button" onClick={() => onToggle(node.key)}
        onContextMenu={(e) => { if (node.layerId != null) { e.preventDefault(); onContextMenu(e, { kind: "layer", layerId: node.layerId, label: node.label }); } }}
        style={{ ...rowStyle(depth, false), cursor: "pointer", border: "none", background: "transparent" }}
      >
        <span style={{ width: 14, flexShrink: 0, display: "flex", transform: isCollapsed ? "rotate(-90deg)" : "none", transition: "transform .12s" }}>
          {Icon.chevronDown()}
        </span>
        <span style={{ flexShrink: 0, opacity: .7, display: "flex" }}>{node.icon}</span>
        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", fontWeight: 600 }}>{node.label}</span>
      </button>
      {!isCollapsed && node.children.map((child) => (
        <ExplorerTreeNode
          key={child.key} node={child} depth={depth + 1} collapsed={collapsed} onToggle={onToggle}
          activeFlowId={activeFlowId} onSelectFlow={onSelectFlow} onContextMenu={onContextMenu}
        />
      ))}
    </div>
  );
}
