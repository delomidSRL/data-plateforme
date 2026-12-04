import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Input } from "../../../components/ui/Input.jsx";
import { Icon } from "../../../components/icons.jsx";
import { fuzzyFilter } from "../../../utils/fuzzyMatch.js";

// Module 21 étape 3, étape de construction 9 — palette Ctrl+K, limitée aux flux + datasets du
// projet courant (décision 7 : aucun domaine n'est atteignable aujourd'hui, project.domain_id
// est toujours null). Entrée = ouvre/active l'onglet dans le canvas courant ; Ctrl/Cmd+Entrée (ou
// clic sur un résultat avec Ctrl/Cmd enfoncé) l'ouvre dans un nouvel onglet.
export default function CommandPalette({ open, onClose, flows, datasets, onSelectFlow, onSelectDataset }) {
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);

  const items = useMemo(() => [
    ...flows.filter((f) => f.scope !== "domain").map((f) => ({ type: "flow", id: f.id, label: f.name, sublabel: t(`medallion.flowWorkspace.palette.scope.${f.scope}`) })),
    ...datasets.map((d) => ({ type: "dataset", id: d.id, label: d.name, sublabel: d.layer })),
  ], [flows, datasets, t]);

  const results = useMemo(() => fuzzyFilter(query, items, (item) => item.label).slice(0, 30), [query, items]);

  if (!open) return null;

  const select = (entry, { newTab = false } = {}) => {
    if (entry.type === "flow") onSelectFlow(entry.id, { newTab });
    else onSelectDataset(entry.id, { newTab });
    onClose();
  };

  const handleKeyDown = (e) => {
    if (e.key === "Escape") { e.preventDefault(); onClose(); return; }
    if (e.key === "ArrowDown") { e.preventDefault(); setSelectedIndex((i) => Math.min(i + 1, results.length - 1)); return; }
    if (e.key === "ArrowUp") { e.preventDefault(); setSelectedIndex((i) => Math.max(i - 1, 0)); return; }
    if (e.key === "Enter") {
      e.preventDefault();
      const entry = results[selectedIndex]?.item;
      if (entry) select(entry, { newTab: e.ctrlKey || e.metaKey });
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.palette.title")} onClose={onClose}>
      <div style={{ padding: "0 16px 16px" }}>
        <Input
          icon={Icon.search()} autoFocus value={query}
          onChange={(e) => { setQuery(e.target.value); setSelectedIndex(0); }}
          onKeyDown={handleKeyDown}
          placeholder={t("medallion.flowWorkspace.palette.placeholder")}
        />
        <div style={{ maxHeight: 360, overflowY: "auto", marginTop: 10, display: "flex", flexDirection: "column", gap: 1 }}>
          {results.length === 0 ? (
            <div style={{ padding: "16px 8px", color: "var(--text-muted)", fontSize: 12.5 }}>{t("medallion.flowWorkspace.palette.empty")}</div>
          ) : results.map((r, i) => (
            <button
              key={`${r.item.type}-${r.item.id}`} type="button"
              onClick={(e) => select(r.item, { newTab: e.ctrlKey || e.metaKey })}
              onMouseEnter={() => setSelectedIndex(i)}
              style={{
                display: "flex", alignItems: "center", gap: 8, padding: "7px 8px", borderRadius: 7, fontSize: 12.5, textAlign: "left", border: "none",
                background: i === selectedIndex ? "var(--ember-soft)" : "transparent", color: i === selectedIndex ? "var(--ember-600)" : "var(--text)",
              }}
            >
              <span style={{ opacity: .7, display: "flex", flexShrink: 0 }}>{r.item.type === "flow" ? Icon.flow() : Icon.db()}</span>
              <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.item.label}</span>
              <span style={{ fontSize: 10.5, color: "var(--text-muted)", flexShrink: 0 }}>{r.item.sublabel}</span>
            </button>
          ))}
        </div>
      </div>
    </Modal>
  );
}
