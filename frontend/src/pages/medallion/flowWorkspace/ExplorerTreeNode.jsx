import { useState } from "react";
import { Icon } from "../../../components/icons.jsx";

// Module 21 étape 3 — ligne récursive de l'explorateur, inspirée de TreeNode (CodeTab.jsx) :
// quatre formes possibles (node.type) — "group" (repliable, Couches / une couche donnée),
// "folder" (sous-dossier M21 extension, repliable comme "group" mais avec son propre menu
// contextuel et cible de glisser-déposer), "flow" (feuille cliquable, Master Flow ou canvas
// enfant, glissable vers un canvas cible), "connection" (feuille non interactive — affichage
// seul). Menu contextuel : "flow", "folder", et un groupe "layer" (node.layerId défini) —
// jamais sur Connexions/le groupe "Couches" lui-même.
//
// Glisser-déposer de réorganisation (extension sous-dossiers) : type MIME dédié
// `application/x-explorer-item` ({itemType:"flow"|"folder", id}), ajouté EN PLUS du payload
// FLOW existant sur les nœuds "flow" — FlowCanvas.jsx ne lit que l'ancien type, donc son
// comportement de création de nœud FLOW par glisser-déposer n'est jamais affecté. Seuls les
// canvas enfants (node.master === false) portent ce second payload : un Master Flow de couche
// reste toujours à la racine, il ne peut pas être rangé dans un dossier.
const INDENT = 16;
const ITEM_MIME = "application/x-explorer-item";

function rowStyle(depth, active, dragOver) {
  return {
    display: "flex", alignItems: "center", gap: 6, width: "100%", padding: "5px 8px 5px 0",
    paddingLeft: 8 + depth * INDENT, borderRadius: 7, fontSize: 12.5, textAlign: "left",
    background: dragOver ? "var(--ember-soft)" : active ? "var(--ember-soft)" : "transparent",
    color: active ? "var(--ember-600)" : "var(--text)",
    boxShadow: dragOver ? "inset 0 0 0 1px var(--ember-600)" : "none",
  };
}

function readDraggedItem(event) {
  try {
    const raw = event.dataTransfer.getData(ITEM_MIME);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export default function ExplorerTreeNode({ node, depth, collapsed, onToggle, activeFlowId, onSelectFlow, onContextMenu, onMoveItem }) {
  const [dragOver, setDragOver] = useState(false);

  if (node.type === "connection") {
    return (
      <div
        style={{ ...rowStyle(depth, false, false), color: "var(--text-muted)", cursor: "default" }} title={node.sublabel}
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
        onDragStart={(e) => {
          e.dataTransfer.effectAllowed = "copy";
          e.dataTransfer.setData("application/json", JSON.stringify({ kind: "FLOW", refFlowId: node.flowId }));
          if (!node.master) e.dataTransfer.setData(ITEM_MIME, JSON.stringify({ itemType: "flow", id: node.flowId }));
        }}
        style={{ ...rowStyle(depth, active, false), cursor: "pointer", border: "none", background: active ? "var(--ember-soft)" : "transparent" }}
      >
        <span style={{ width: 14, flexShrink: 0 }} />
        <span style={{ flexShrink: 0, opacity: .7, display: "flex" }}>{node.master ? Icon.flow() : Icon.grid()}</span>
        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1, minWidth: 0, fontWeight: node.master ? 600 : 400 }}>
          {node.label}
        </span>
      </button>
    );
  }

  if (node.type === "folder") {
    const isCollapsed = collapsed.has(node.key);
    return (
      <div>
        <button
          type="button" draggable
          onClick={() => onToggle(node.key)}
          onContextMenu={(e) => { e.preventDefault(); onContextMenu(e, { kind: "folder", folderId: node.folderId, layerId: node.layerId, label: node.label }); }}
          onDragStart={(e) => { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData(ITEM_MIME, JSON.stringify({ itemType: "folder", id: node.folderId })); }}
          onDragOver={(e) => { if (e.dataTransfer.types.includes(ITEM_MIME)) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; } }}
          onDragEnter={(e) => { if (e.dataTransfer.types.includes(ITEM_MIME)) setDragOver(true); }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            setDragOver(false);
            const item = readDraggedItem(e);
            if (item) { e.preventDefault(); onMoveItem(item, { folderId: node.folderId, layerId: node.layerId }); }
          }}
          style={{ ...rowStyle(depth, false, dragOver), cursor: "pointer", border: "none" }}
        >
          <span style={{ width: 14, flexShrink: 0, display: "flex", transform: isCollapsed ? "rotate(-90deg)" : "none", transition: "transform .12s" }}>
            {Icon.chevronDown()}
          </span>
          <span style={{ flexShrink: 0, opacity: .7, display: "flex" }}>{Icon.folder()}</span>
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1, minWidth: 0 }}>{node.label}</span>
        </button>
        {!isCollapsed && node.children.map((child) => (
          <ExplorerTreeNode
            key={child.key} node={child} depth={depth + 1} collapsed={collapsed} onToggle={onToggle}
            activeFlowId={activeFlowId} onSelectFlow={onSelectFlow} onContextMenu={onContextMenu} onMoveItem={onMoveItem}
          />
        ))}
      </div>
    );
  }

  if (node.type === "layerGroup") {
    const isCollapsed = collapsed.has(node.key);
    return (
      <div>
        <button
          type="button"
          onClick={() => onToggle(node.key)}
          onContextMenu={(e) => { e.preventDefault(); onContextMenu(e, { kind: "layerGroup", groupId: node.groupId, label: node.label }); }}
          onDragOver={(e) => { if (e.dataTransfer.types.includes(ITEM_MIME)) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; } }}
          onDragEnter={(e) => { if (e.dataTransfer.types.includes(ITEM_MIME)) setDragOver(true); }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            setDragOver(false);
            const item = readDraggedItem(e);
            if (item?.itemType === "layer") { e.preventDefault(); onMoveItem(item, { groupId: node.groupId }); }
          }}
          style={{ ...rowStyle(depth, false, dragOver), cursor: "pointer", border: "none" }}
        >
          <span style={{ width: 14, flexShrink: 0, display: "flex", transform: isCollapsed ? "rotate(-90deg)" : "none", transition: "transform .12s" }}>
            {Icon.chevronDown()}
          </span>
          <span style={{ flexShrink: 0, opacity: .7, display: "flex" }}>{Icon.folder()}</span>
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1, minWidth: 0, fontWeight: 600 }}>{node.label}</span>
        </button>
        {!isCollapsed && node.children.map((child) => (
          <ExplorerTreeNode
            key={child.key} node={child} depth={depth + 1} collapsed={collapsed} onToggle={onToggle}
            activeFlowId={activeFlowId} onSelectFlow={onSelectFlow} onContextMenu={onContextMenu} onMoveItem={onMoveItem}
          />
        ))}
      </div>
    );
  }

  // "group" — cible de drop seulement pour un groupe "layer" (node.layerId défini) : ramène
  // l'élément déposé à la racine de cette couche. Une couche (node.layerId défini) est en plus
  // draggable — glissée vers un nœud "layerGroup" (bloc ci-dessus) pour l'y affecter, voir
  // ITEM_MIME {itemType:"layer"} ; jamais vers un autre nœud "group" (ni "folder"), dont le
  // onDrop ci-dessus/ci-dessous n'inspecte de toute façon que folder/flow.
  const isCollapsed = collapsed.has(node.key);
  const isLayerGroup = node.layerId != null;
  return (
    <div>
      <button
        type="button" draggable={isLayerGroup}
        onClick={() => onToggle(node.key)}
        onContextMenu={(e) => { if (node.layerId != null) { e.preventDefault(); onContextMenu(e, { kind: "layer", layerId: node.layerId, label: node.label }); } }}
        onDragStart={!isLayerGroup ? undefined : (e) => { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData(ITEM_MIME, JSON.stringify({ itemType: "layer", id: node.layerId })); }}
        onDragOver={!isLayerGroup ? undefined : (e) => { if (e.dataTransfer.types.includes(ITEM_MIME)) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; } }}
        onDragEnter={!isLayerGroup ? undefined : (e) => { if (e.dataTransfer.types.includes(ITEM_MIME)) setDragOver(true); }}
        onDragLeave={!isLayerGroup ? undefined : () => setDragOver(false)}
        onDrop={!isLayerGroup ? undefined : (e) => {
          setDragOver(false);
          const item = readDraggedItem(e);
          if (item?.itemType !== "layer") { e.preventDefault(); onMoveItem(item, { folderId: null, layerId: node.layerId }); }
        }}
        style={{ ...rowStyle(depth, false, isLayerGroup && dragOver), cursor: "pointer", border: "none" }}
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
          activeFlowId={activeFlowId} onSelectFlow={onSelectFlow} onContextMenu={onContextMenu} onMoveItem={onMoveItem}
        />
      ))}
    </div>
  );
}
