import dagre from "dagre";

// Layout générique pour un Flow (Module 21) — nœuds FlowNodeOut {id,...}, arêtes FlowEdgeOut
// {from_node_id,to_node_id} — même algorithme que LineageCanvas.jsx (rankdir LR), réutilisé à
// deux échelles : FlowCanvas (canvas principal) et MiniGraphPreview (nœud FLOW replié).
export function layoutFlowGraph(nodes, edges, { nodeWidth = 220, nodeHeight = 92, nodesep = 28, ranksep = 90 } = {}) {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "LR", nodesep, ranksep, marginx: 24, marginy: 24 });
  g.setDefaultEdgeLabel(() => ({}));
  for (const n of nodes) g.setNode(String(n.id), { width: nodeWidth, height: nodeHeight });
  for (const e of edges) g.setEdge(String(e.from_node_id), String(e.to_node_id));
  dagre.layout(g);
  const positions = {};
  for (const n of nodes) {
    const pos = g.node(String(n.id));
    positions[n.id] = pos ? { x: pos.x - nodeWidth / 2, y: pos.y - nodeHeight / 2 } : { x: 0, y: 0 };
  }
  return positions;
}
