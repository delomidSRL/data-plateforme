import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Icon } from "../../../components/icons.jsx";
import ExplorerTreeNode from "./ExplorerTreeNode.jsx";

// Module 21 étape 3 — panneau gauche repliable. Construit l'arbre Connexions / Master Flow
// projet / Couches → Master Flow de couche + sous-dossiers + canvas enfants à partir de
// flows/layers/connections/folders déjà chargés par l'appelant (pas de fetch ici). Menu
// contextuel (nœuds "flow", "folder", et groupes "layer") délégué à l'appelant via
// onContextMenu. Replis (collapsedGroups) et glisser-déposer (onMoveItem) remontés à
// FlowWorkspace — extension sous-dossiers (décision 6 du plan) : la persistance localStorage
// des replis doit couvrir les dossiers, pas seulement les couches.
export default function Explorer({
  layers = [], layerGroups = [], flows = [], connections = [], folders = [], activeFlowId, onSelectFlow, onContextMenu,
  collapsedGroups, onToggleGroup, onMoveItem,
}) {
  const { t } = useTranslation();
  const [panelCollapsed, setPanelCollapsed] = useState(false);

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

    // Construction récursive d'un dossier : ses sous-dossiers (triés par position) puis ses
    // canvas directs — jamais de Master Flow à l'intérieur (toujours à la racine de sa couche).
    const buildFolderNode = (folder, foldersByParent, flowsByFolder) => ({
      type: "folder", key: `folder-${folder.id}`, label: folder.name, folderId: folder.id, layerId: folder.layer_id,
      children: [
        ...(foldersByParent.get(folder.id) || []).sort((a, b) => a.position - b.position).map((f) => buildFolderNode(f, foldersByParent, flowsByFolder)),
        ...(flowsByFolder.get(folder.id) || []).map((c) => ({ type: "flow", key: `flow-${c.id}`, label: c.name, flowId: c.id, master: false, scope: c.scope })),
      ],
    });

    const buildLayerNode = (layer) => {
      const master = flows.find((f) => f.scope === "layer_master" && f.layer_id === layer.id);
      const layerFolders = folders.filter((f) => f.layer_id === layer.id);
      const foldersByParent = new Map();
      layerFolders.forEach((f) => {
        const key = f.parent_id ?? "root";
        if (!foldersByParent.has(key)) foldersByParent.set(key, []);
        foldersByParent.get(key).push(f);
      });
      const canvases = flows.filter((f) => f.scope === "child" && f.layer_id === layer.id);
      const flowsByFolder = new Map();
      canvases.forEach((c) => {
        const key = c.folder_id ?? "root";
        if (!flowsByFolder.has(key)) flowsByFolder.set(key, []);
        flowsByFolder.get(key).push(c);
      });
      const rootFolders = (foldersByParent.get("root") || []).sort((a, b) => a.position - b.position);
      const rootCanvases = flowsByFolder.get("root") || [];
      return {
        type: "group", key: `layer-${layer.id}`, label: layer.name, icon: Icon.folder(), layerId: layer.id,
        children: [
          ...(master ? [{ type: "flow", key: `flow-${master.id}`, label: master.name, flowId: master.id, master: true, scope: master.scope }] : []),
          ...rootFolders.map((f) => buildFolderNode(f, foldersByParent, flowsByFolder)),
          ...rootCanvases.map((c) => ({ type: "flow", key: `flow-${c.id}`, label: c.name, flowId: c.id, master: false, scope: c.scope })),
        ],
      };
    };

    // Extension M21 (groupes de couches) — même bucketing que ConnectionsLayersTab.jsx : une
    // couche groupée est nichée sous un nœud "layerGroup" (rendu une seule fois, à la position
    // de son premier membre rencontré), une couche non groupée garde son nœud "group" existant
    // directement sous "layers".
    const layerGroupById = new Map(layerGroups.map((g) => [g.id, g]));
    const seenLayerGroups = new Set();
    const layerChildren = [];
    for (const layer of sortedLayers) {
      if (layer.group_id != null && layerGroupById.has(layer.group_id)) {
        if (seenLayerGroups.has(layer.group_id)) continue;
        seenLayerGroups.add(layer.group_id);
        const group = layerGroupById.get(layer.group_id);
        const members = sortedLayers.filter((l) => l.group_id === layer.group_id);
        layerChildren.push({
          type: "layerGroup", key: `layerGroup-${group.id}`, label: group.name, icon: Icon.folder(), groupId: group.id,
          children: members.map(buildLayerNode),
        });
      } else {
        layerChildren.push(buildLayerNode(layer));
      }
    }

    nodes.push({
      type: "group", key: "layers", label: t("medallion.flowWorkspace.explorer.layers"), icon: Icon.folder(),
      children: layerChildren,
    });

    return nodes;
  }, [flows, layers, layerGroups, connections, folders, t]);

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
          key={node.key} node={node} depth={0} collapsed={collapsedGroups} onToggle={onToggleGroup}
          activeFlowId={activeFlowId} onSelectFlow={onSelectFlow} onContextMenu={onContextMenu} onMoveItem={onMoveItem}
        />
      ))}
    </div>
  );
}
