import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../components/ui/Modal.jsx";
import { Button } from "../../components/ui/Button.jsx";
import { Icon } from "../../components/icons.jsx";
import * as medallionApi from "../../api/medallion.js";
import BundleConflictResolver from "./BundleConflictResolver.jsx";

// Flow-copy feature — destination picker for "Copier vers un projet existant", modeled on
// MoveProjectModal.jsx. Builds the flow's bundle (GET .../export?dataset_ids=...) only once a
// target is actually chosen, then commits it via POST /{targetPid}/import-flow. A 409
// collision (same name already in the target, or the cross-project physical-warehouse
// check — see project_portability.py) now carries a structured `conflicts` list
// (err.detail.conflicts) — handed to BundleConflictResolver so the user can rename in place
// and retry, instead of just reading a dead-end sentence and leaving to fix it by hand.
export default function CopyFlowToExistingProjectModal({ sourceProjectId, flowDatasetIds, onClose, onCopied }) {
  const { t } = useTranslation();
  const [projects, setProjects] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflictState, setConflictState] = useState(null); // { conflicts, bundle, targetProjectId }

  useEffect(() => {
    medallionApi.listProjects().then((all) => setProjects(all.filter((p) => p.id !== sourceProjectId))).catch(() => setProjects([]));
  }, [sourceProjectId]);

  const commit = async (targetProjectId, bundle) => {
    setBusy(true);
    setError("");
    try {
      const target = await medallionApi.copyFlowIntoProject(targetProjectId, bundle);
      onCopied(target);
    } catch (err) {
      if (err.status === 409 && err.detail?.conflicts?.length) {
        setConflictState({ conflicts: err.detail.conflicts, bundle, targetProjectId });
      } else {
        setError(err.message || t("medallion.flowCopy.copyFailed"));
      }
      setBusy(false);
    }
  };

  const copy = async (targetProjectId) => {
    setBusy(true);
    setError("");
    try {
      const bundle = await medallionApi.exportFlowBundle(sourceProjectId, flowDatasetIds);
      await commit(targetProjectId, bundle);
    } catch (err) {
      setError(err.message || t("medallion.flowCopy.copyFailed"));
      setBusy(false);
    }
  };

  if (conflictState) {
    return (
      <Modal title={t("medallion.flowCopy.chooseTargetProject")} onClose={onClose} maxWidth={440}>
        <BundleConflictResolver
          conflicts={conflictState.conflicts} bundle={conflictState.bundle}
          onCancel={() => setConflictState(null)}
          onResolved={(newBundle) => { const { targetProjectId } = conflictState; setConflictState(null); commit(targetProjectId, newBundle); }}
        />
      </Modal>
    );
  }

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
