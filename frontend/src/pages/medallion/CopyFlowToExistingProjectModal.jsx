import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../components/ui/Modal.jsx";
import { Button } from "../../components/ui/Button.jsx";
import { Icon } from "../../components/icons.jsx";
import * as medallionApi from "../../api/medallion.js";

// Flow-copy feature — destination picker for "Copier vers un projet existant", modeled on
// MoveProjectModal.jsx. Builds the flow's bundle (GET .../export?dataset_ids=...) only once a
// target is actually chosen, then commits it via POST /{targetPid}/import-flow. A 409
// collision (same name already in the target, or the cross-project physical-warehouse
// check — see project_portability.py) comes back as a complete, specific French sentence —
// shown as-is, no client-side reformatting.
export default function CopyFlowToExistingProjectModal({ sourceProjectId, flowDatasetIds, onClose, onCopied }) {
  const { t } = useTranslation();
  const [projects, setProjects] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    medallionApi.listProjects().then((all) => setProjects(all.filter((p) => p.id !== sourceProjectId))).catch(() => setProjects([]));
  }, [sourceProjectId]);

  const copy = async (targetProjectId) => {
    setBusy(true);
    setError("");
    try {
      const bundle = await medallionApi.exportFlowBundle(sourceProjectId, flowDatasetIds);
      const target = await medallionApi.copyFlowIntoProject(targetProjectId, bundle);
      onCopied(target);
    } catch (err) {
      setError(err.message || t("medallion.flowCopy.copyFailed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.flowCopy.chooseTargetProject")} onClose={onClose} maxWidth={440}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      {projects === null ? (
        <p style={{ fontSize: 13, color: "var(--text-muted)" }}>{t("common.loading")}</p>
      ) : projects.length === 0 ? (
        <p style={{ fontSize: 13, color: "var(--text-muted)" }}>{t("medallion.flowCopy.noOtherProjects")}</p>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 4, maxHeight: 320, overflowY: "auto" }}>
          {projects.map((p) => (
            <button
              key={p.id} type="button" className="link" disabled={busy}
              onClick={() => copy(p.id)}
              style={{ textAlign: "left", padding: "8px 10px", borderRadius: 8 }}
            >
              {p.name}
            </button>
          ))}
        </div>
      )}
      <div className="modal-actions">
        <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
      </div>
    </Modal>
  );
}
