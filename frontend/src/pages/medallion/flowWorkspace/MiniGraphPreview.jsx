import { layoutFlowGraph } from "./dagreLayout.js";

// Aperçu non interactif de la forme d'un flux (Module 21 étape 3, nœud FLOW replié) — même
// fonction de layout qu'un FlowCanvas réel, juste à une échelle miniature (le but est la
// silhouette du graphe, pas sa lisibilité).
export default function MiniGraphPreview({ nodes = [], edges = [], width = 56, height = 32 }) {
  if (nodes.length === 0) {
    return <div style={{ width, height, flexShrink: 0 }} />;
  }
  const positions = layoutFlowGraph(nodes, edges, { nodeWidth: 10, nodeHeight: 8, nodesep: 6, ranksep: 14 });
  const values = Object.values(positions);
  const minX = Math.min(...values.map((p) => p.x));
  const maxX = Math.max(...values.map((p) => p.x), minX + 1);
  const minY = Math.min(...values.map((p) => p.y));
  const maxY = Math.max(...values.map((p) => p.y), minY + 1);
  const scaleX = (width - 8) / (maxX - minX || 1);
  const scaleY = (height - 8) / (maxY - minY || 1);
  const pt = (id) => {
    const p = positions[id] || { x: 0, y: 0 };
    return { x: 4 + (p.x - minX) * scaleX, y: 4 + (p.y - minY) * scaleY };
  };
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} style={{ display: "block", flexShrink: 0 }}>
      {edges.map((e) => {
        const a = pt(e.from_node_id);
        const b = pt(e.to_node_id);
        return <line key={e.id} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="var(--border)" strokeWidth="1" />;
      })}
      {nodes.map((n) => {
        const p = pt(n.id);
        return <circle key={n.id} cx={p.x} cy={p.y} r="2.2" fill={n.kind === "DATASET" ? "var(--ember)" : "var(--text-muted)"} />;
      })}
    </svg>
  );
}
