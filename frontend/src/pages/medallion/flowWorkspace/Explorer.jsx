import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Icon } from "../../../components/icons.jsx";
import ExplorerTreeNode from "./ExplorerTreeNode.jsx";

// Module 21 étape 3 — panneau gauche repliable. Construit l'arbre Connexions / Master Flow
// projet / Couches → Master Flow de couche + canvas enfants à partir de flows/layers/
// connections déjà chargés par l'appelant (pas de fetch ici). Menu contextuel (nœuds "flow" et
// groupes "layer") délégué à l'appelant via onContextMenu (étape de construction 10 du plan).
export default function Explorer({ layers = [], flows = [], connections = [], activeFlowId, onSelectFlow, onContextMenu }) {
  const { t } = useTranslation();
  const [panelCollapsed, setPanelCollapsed] = useState(false);
  const [collapsedGroups, setCollapsedGroups] = useState(() => new Set());

  const toggleGroup = (key) => {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key); else next.add(key);
      return next;
    });
  };

  const tree = useMemo(() => {
    const projectMaster = flows.find((f) => f.scope === "project_master");
    const sortedLayers = [...layers].sort((a, b) => a.position - b.position);
    const nodes = [];

    nodes.push({
      type: "group", key: "connections", label: t("medallion.flowWorkspace.explorer.connections"), icon: Icon.db(),
      children: connections.map((c) => ({ type: "connection", key: `conn-${c.id}`, label: c.alias, sublabel: c.kind })),
    });

    if (projectMaster) {
      nodes.push({ type: "flow", key: `flow-${projectMaster.id}`, label: projectMaster.name, flowId: projectMaster.id, master: true, scope: projectMaster.scope });
    }

    nodes.push({
      type: "group", key: "layers", label: t("medallion.flowWorkspace.explorer.layers"), icon: Icon.folder(),
      children: sortedLayers.map((layer) => {
        const master = flows.find((f) => f.scope === "layer_master" && f.layer_id === layer.id);
        const canvases = flows.filter((f) => f.scope === "child" && f.layer_id === layer.id);
        return {
          type: "group", key: `layer-${layer.id}`, label: layer.name, icon: Icon.folder(), layerId: layer.id,
          children: [
            ...(master ? [{ type: "flow", key: `flow-${master.id}`, label: master.name, flowId: master.id, master: true, scope: master.scope }] : []),
            ...canvases.map((c) => ({ type: "flow", key: `flow-${c.id}`, label: c.name, flowId: c.id, master: false, scope: c.scope })),
          ],
        };
      }),
    });

    return nodes;
  }, [flows, layers, connections, t]);

  if (panelCollapsed) {
    return (
      <div className="card" style={{ padding: 6, width: 32, display: "flex", justifyContent: "center" }}>
        <button type="button" className="btn-icon" title={t("medallion.flowWorkspace.explorer.expand")} onClick={() => setPanelCollapsed(false)}>
          {Icon.chevronRight()}
        </button>
      </div>
    );
  }

  return (
    <div className="card" style={{ padding: 10, width: 260, flexShrink: 0, display: "flex", flexDirection: "column", gap: 2 }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "2px 4px 8px" }}>
        <span style={{ fontSize: 11, fontWeight: 600, textTransform: "uppercase", letterSpacing: ".05em", color: "var(--text-muted)" }}>
          {t("medallion.flowWorkspace.explorer.title")}
        </span>
        <button type="button" className="btn-icon" title={t("medallion.flowWorkspace.explorer.collapse")} onClick={() => setPanelCollapsed(true)}>
          {Icon.chevronDown({ style: { transform: "rotate(90deg)" } })}
        </button>
      </div>
      {tree.map((node) => (
        <ExplorerTreeNode
          key={node.key} node={node} depth={0} collapsed={collapsedGroups} onToggle={toggleGroup}
          activeFlowId={activeFlowId} onSelectFlow={onSelectFlow} onContextMenu={onContextMenu}
        />
      ))}
    </div>
  );
}
