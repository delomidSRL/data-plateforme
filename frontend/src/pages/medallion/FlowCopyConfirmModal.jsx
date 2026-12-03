import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../components/ui/Modal.jsx";
import { Button } from "../../components/ui/Button.jsx";
import { Icon } from "../../components/icons.jsx";
import * as medallionApi from "../../api/medallion.js";
import * as airflowInstancesApi from "../../api/airflowInstances.js";
import * as supersetApi from "../../api/superset.js";
import CopyFlowToExistingProjectModal from "./CopyFlowToExistingProjectModal.jsx";
import ImportProjectWizard from "./ImportProjectWizard.jsx";

// Flow-copy feature — the hub the "Valider la sélection" button opens into: previews the
// manually-checked nodes expanded with their upstream dependencies (GET .../datasets/flow,
// see run_scope.selection_closure), then offers the two destinations. `instances`/
// `supersetInstances` are only fetched on demand (the "Créer un nouveau projet" action, same
// calls ProjectsList.jsx already makes at load) rather than preloaded on every ProjectDetail
// page visit.
export default function FlowCopyConfirmModal({ project, datasetIds, sources, onClose, onCopied, onCreated }) {
  const { t } = useTranslation();
  const [flow, setFlow] = useState(null);
  const [error, setError] = useState("");
  const [destination, setDestination] = useState(null); // "existing" | "new" | null
  const [newProjectSeed, setNewProjectSeed] = useState(null); // { bundle, instances, supersetInstances } once loaded

  useEffect(() => {
    medallionApi.getDatasetsFlow(project.id, datasetIds)
      .then(setFlow)
      .catch((err) => setError(err.message || t("medallion.flowCopy.previewFailed")));
  }, [project.id, datasetIds, t]);

  const flowDatasetIds = flow ? flow.map((n) => n.id) : [];
  const counts = flow
    ? { bronze: flow.filter((n) => n.layer === "bronze").length, silver: flow.filter((n) => n.layer === "silver").length, gold: flow.filter((n) => n.layer === "gold").length }
    : null;

  const startNewProject = async () => {
    setError("");
    try {
      const [bundle, instances, supersetInstances] = await Promise.all([
        medallionApi.exportFlowBundle(project.id, flowDatasetIds),
        airflowInstancesApi.listInstances(), supersetApi.listInstances(),
      ]);
      setNewProjectSeed({ bundle, instances, supersetInstances });
      setDestination("new");
    } catch (err) {
      setError(err.message || t("medallion.flowCopy.previewFailed"));
    }
  };

  if (destination === "existing") {
    return (
      <CopyFlowToExistingProjectModal
        sourceProjectId={project.id} flowDatasetIds={flowDatasetIds}
        onClose={() => setDestination(null)}
        onCopied={onCopied}
      />
    );
  }

  if (destination === "new" && newProjectSeed) {
    return (
      <ImportProjectWizard
        sources={sources} instances={newProjectSeed.instances} supersetInstances={newProjectSeed.supersetInstances}
        initialBundle={newProjectSeed.bundle}
        onClose={() => setDestination(null)}
        onCreated={onCreated}
      />
    );
  }

  return (
    <Modal title={t("medallion.flowCopy.previewTitle")} onClose={onClose} maxWidth={440}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      {!flow && !error && <p style={{ fontSize: 13, color: "var(--text-muted)" }}>{t("common.loading")}</p>}
      {flow && (
        <>
          <div style={{ fontSize: 12.5, color: "var(--text-muted)", display: "flex", gap: 14, marginBottom: 14 }}>
            <span>{t("medallion.flowCopy.countBronze", { count: counts.bronze })}</span>
            <span>{t("medallion.flowCopy.countSilver", { count: counts.silver })}</span>
            <span>{t("medallion.flowCopy.countGold", { count: counts.gold })}</span>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 4, maxHeight: 220, overflowY: "auto", marginBottom: 14 }}>
            {flow.map((n) => (
              <div key={n.id} style={{ fontSize: 12.5, fontFamily: "var(--font-m)", display: "flex", gap: 8 }}>
                <span style={{ color: "var(--text-muted)", width: 50, flexShrink: 0 }}>{n.layer}</span>
                <span>{n.name}</span>
                {n.auto_included && (
                  <span style={{ fontSize: 11, color: "var(--text-muted)" }}>{t("medallion.flowCopy.autoIncludedBadge")}</span>
                )}
              </div>
            ))}
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <Button type="button" className="inline" onClick={() => setDestination("existing")}>{t("medallion.flowCopy.actionExisting")}</Button>
            <Button type="button" variant="ghost" className="inline" onClick={startNewProject}>{t("medallion.flowCopy.actionNew")}</Button>
          </div>
        </>
      )}
      <div className="modal-actions">
        <Button type="button" variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
      </div>
    </Modal>
  );
}
