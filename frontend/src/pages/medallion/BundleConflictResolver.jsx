import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "../../components/ui/Button.jsx";
import { Input } from "../../components/ui/Input.jsx";
import { Icon } from "../../components/icons.jsx";
import * as medallionApi from "../../api/medallion.js";

const key = (c) => `${c.layer}/${c.name}`;

// Flow-copy feature — shared by CopyFlowToExistingProjectModal and ImportProjectWizard: a 409
// collision (err.detail.conflicts, see project_portability._check_name_collisions/
// _check_cross_project_table_collisions) lands here instead of being a dead-end sentence. One
// text input per conflicting (layer, name); applied sequentially against
// medallionApi.renameBundleDataset (each call's returned bundle feeds the next rename, since
// a later conflict's SQL may itself have just been rewritten by an earlier one), then handed
// back via onResolved so the caller retries its own commit call with the fixed-up bundle.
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
        // eslint-disable-next-line no-await-in-loop -- each rename must build on the previous bundle's already-rewritten SQL
        current = await medallionApi.renameBundleDataset(current, c.layer, c.name, newName);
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
              {c.layer}/{c.name}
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
