import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "../../components/ui/Button.jsx";
import { Input } from "../../components/ui/Input.jsx";
import { Icon } from "../../components/icons.jsx";
import * as medallionApi from "../../api/medallion.js";

const key = (c) => (c.kind && c.kind !== "dataset" ? `${c.kind}/${c.name}` : `${c.layer}/${c.name}`);

// Module 21 étape 10 — une couche/un flux renommés en place, côté client : aucun SQL où les
// réécrire (contrairement à un dataset — voir project_portability._check_name_collisions's own
// docstring), donc pas besoin d'aller-retour serveur comme renameBundleDataset. `flow_nodes[].
// ref_flow_name` est aussi mis à jour (un AUTRE flux du même bundle peut référencer celui qu'on
// renomme par un nœud FLOW).
function renameBundleLayer(bundle, oldName, newName) {
  return {
    ...bundle,
    layers: bundle.layers.map((l) => (l.name === oldName ? { ...l, name: newName } : l)),
    flows: bundle.flows.map((f) => (f.layer_name === oldName ? { ...f, layer_name: newName } : f)),
  };
}

function renameBundleFlow(bundle, oldName, newName) {
  return {
    ...bundle,
    flows: bundle.flows.map((f) => (f.name === oldName ? { ...f, name: newName } : f)),
    flow_nodes: bundle.flow_nodes.map((n) => ({
      ...n,
      flow_name: n.flow_name === oldName ? newName : n.flow_name,
      ref_flow_name: n.ref_flow_name === oldName ? newName : n.ref_flow_name,
    })),
    flow_edges: bundle.flow_edges.map((e) => (e.flow_name === oldName ? { ...e, flow_name: newName } : e)),
    flow_params: bundle.flow_params.map((p) => (p.flow_name === oldName ? { ...p, flow_name: newName } : p)),
  };
}

// Flow-copy feature — shared by CopyFlowToExistingProjectModal, CopyCanvasModal and
// ImportProjectWizard: a 409 collision (err.detail.conflicts, see
// project_portability._check_name_collisions/_check_cross_project_table_collisions) lands here
// instead of being a dead-end sentence. One text input per conflict; a dataset conflict
// (kind="dataset", the only kind absent from older callers) applies sequentially against
// medallionApi.renameBundleDataset (each call's returned bundle feeds the next rename, since a
// later conflict's SQL may itself have just been rewritten by an earlier one) — a layer/flow
// conflict (Module 21 étape 10) renames in place, no server round-trip. Handed back via
// onResolved so the caller retries its own commit call with the fixed-up bundle.
export default function BundleConflictResolver({ conflicts, bundle, onResolved, onCancel }) {
  const { t } = useTranslation();
  const [names, setNames] = useState(() => Object.fromEntries(conflicts.map((c) => [key(c), ""])));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const allFilled = conflicts.every((c) => names[key(c)]?.trim());

  const apply = async () => {
    setBusy(true);
    setError("");
    try {
      let current = bundle;
      for (const c of conflicts) {
        const newName = names[key(c)].trim();
        if (c.kind === "layer") {
          current = renameBundleLayer(current, c.name, newName);
        } else if (c.kind === "flow") {
          current = renameBundleFlow(current, c.name, newName);
        } else {
          // eslint-disable-next-line no-await-in-loop -- each rename must build on the previous bundle's already-rewritten SQL
          current = await medallionApi.renameBundleDataset(current, c.layer, c.name, newName);
        }
      }
      onResolved(current);
    } catch (err) {
      setError(err.message || t("medallion.flowCopy.renameFailed"));
      setBusy(false);
    }
  };

  return (
    <div className="card" style={{ padding: 14, marginTop: 10 }}>
      <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 6 }}>{t("medallion.flowCopy.renameTitle")}</div>
      <div style={{ fontSize: 12.5, color: "var(--text-muted)", marginBottom: 10 }}>{t("medallion.flowCopy.renameHint")}</div>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {conflicts.map((c) => (
          <div key={key(c)}>
            <div style={{ fontSize: 11.5, color: "var(--text-muted)", fontFamily: "var(--font-m)", marginBottom: 4 }}>
              {c.kind && c.kind !== "dataset" ? `${c.kind}/${c.name}` : `${c.layer}/${c.name}`}
              {c.other_project ? ` — ${t("medallion.flowCopy.renameUsedBy", { project: c.other_project })}` : ""}
            </div>
            <Input
              placeholder={t("medallion.flowCopy.renamePlaceholder")}
              value={names[key(c)] || ""}
              onChange={(e) => setNames((n) => ({ ...n, [key(c)]: e.target.value }))}
              disabled={busy}
            />
          </div>
        ))}
      </div>
      <div className="modal-actions">
        <Button type="button" variant="ghost" onClick={onCancel} disabled={busy}>{t("common.cancel")}</Button>
        <Button type="button" disabled={!allFilled || busy} onClick={apply}>
          {busy ? t("medallion.flowCopy.renameApplying") : t("medallion.flowCopy.renameApply")}
        </Button>
      </div>
    </div>
  );
}
