import { useState } from "react";
import { Icon } from "../../../components/icons.jsx";

// Module 21 étape 3, étape de construction 7 — finitions : drag-reorder HTML5 natif, fermeture
// au clic molette (onAuxClick, bouton 1) en plus du bouton ×.
export default function CanvasTabBar({ tabs, activeIndex, flowById, onActivate, onClose, onReorder }) {
  const [dragIndex, setDragIndex] = useState(null);
  const [overIndex, setOverIndex] = useState(null);

  return (
    <div style={{ display: "flex", gap: 2, borderBottom: "1px solid var(--border)", overflowX: "auto" }}>
      {tabs.map((tab, i) => {
        const flow = flowById.get(tab.history[tab.historyIndex]);
        const active = i === activeIndex;
        return (
          <div
            key={tab.id} draggable
            onClick={() => onActivate(i)}
            onAuxClick={(e) => { if (e.button === 1) { e.preventDefault(); onClose(i); } }}
            onDragStart={(e) => { setDragIndex(i); e.dataTransfer.effectAllowed = "move"; }}
            onDragOver={(e) => { if (dragIndex !== null && dragIndex !== i) { e.preventDefault(); setOverIndex(i); } }}
            onDragLeave={() => setOverIndex((prev) => (prev === i ? null : prev))}
            onDrop={(e) => {
              e.preventDefault();
              if (dragIndex !== null && dragIndex !== i) onReorder?.(dragIndex, i);
              setDragIndex(null); setOverIndex(null);
            }}
            onDragEnd={() => { setDragIndex(null); setOverIndex(null); }}
            style={{
              display: "flex", alignItems: "center", gap: 6, padding: "7px 10px", fontSize: 12.5, cursor: "pointer",
              borderBottom: active ? "2px solid var(--ember)" : "2px solid transparent",
              borderLeft: overIndex === i ? "2px solid var(--ember)" : "2px solid transparent",
              color: active ? "var(--text)" : "var(--text-muted)", whiteSpace: "nowrap", flexShrink: 0,
              opacity: dragIndex === i ? 0.5 : 1,
            }}
          >
            <span>{flow?.name || `#${tab.history[tab.historyIndex]}`}</span>
            {tabs.length > 1 && (
              <button
                type="button" className="btn-icon" style={{ width: 16, height: 16, display: "flex", alignItems: "center", justifyContent: "center" }}
                onClick={(e) => { e.stopPropagation(); onClose(i); }}
              >
                {Icon.x({ width: 10, height: 10 })}
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}
