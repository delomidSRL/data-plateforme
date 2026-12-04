import { Icon } from "../../../components/icons.jsx";

// Module 21 étape 3 — fil d'Ariane purement présentationnel ; FlowWorkspace calcule les
// segments (Projet › Couche? › …historique de drill-down…) et ne marque cliquable (onClick
// défini) que les segments non finaux.
export default function Breadcrumb({ segments }) {
  if (segments.length === 0) return null;
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12.5, color: "var(--text-muted)", flexWrap: "wrap" }}>
      {segments.map((seg, i) => (
        <span key={seg.key} style={{ display: "flex", alignItems: "center", gap: 4 }}>
          {i > 0 && <span style={{ opacity: .5, display: "flex" }}>{Icon.chevronRight()}</span>}
          {seg.onClick ? (
            <button type="button" className="link" onClick={seg.onClick} style={{ fontSize: 12.5 }}>{seg.label}</button>
          ) : (
            <span style={{ color: "var(--text)", fontWeight: 600 }}>{seg.label}</span>
          )}
        </span>
      ))}
    </div>
  );
}
