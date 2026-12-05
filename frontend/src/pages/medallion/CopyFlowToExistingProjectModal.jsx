import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../components/ui/Modal.jsx";
import { Button } from "../../components/ui/Button.jsx";
import { Icon } from "../../components/icons.jsx";
import * as medallionApi from "../../api/medallion.js";
import * as sourcesApi from "../../api/sources.js";
import BundleConflictResolver from "./BundleConflictResolver.jsx";
import ConnectionMappingFields from "./ConnectionMappingFields.jsx";

// Flow-copy feature — destination picker for "Copier vers un projet existant", modeled on
// MoveProjectModal.jsx. Builds the flow's bundle (GET .../export?dataset_ids=...) only once a
// target is actually chosen, then commits it via POST /{targetPid}/import-flow. A 409
// collision (same name already in the target, or the cross-project physical-warehouse
// check — see project_portability.py) now carries a structured `conflicts` list
// (err.detail.conflicts) — handed to BundleConflictResolver so the user can rename in place
// and retry, instead of just reading a dead-end sentence and leaving to fix it by hand.
//
// Module 21 étape 10 — the bundle built here can now carry a canvas's own connections/layers/
// flow along (when the selected datasets happen to live on one — see
// project_portability.build_export_bundle). Any bundle.connections alias NOT already declared
// on the target project needs a `connection_mapping` entry before committing — `mappingState`
// (set once the target is chosen) holds that reconnection step; `null` connections means "not
// checked yet", `[]` means "nothing to ask", skipping straight to commit.
export default function CopyFlowToExistingProjectModal({ sourceProjectId, flowDatasetIds, onClose, onCopied }) {
  const { t } = useTranslation();
  const [projects, setProjects] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflictState, setConflictState] = useState(null); // { conflicts, bundle, targetProjectId }
  const [mappingState, setMappingState] = useState(null); // { bundle, targetProjectId, connections, mapping, sources }

  useEffect(() => {
    medallionApi.listProjects().then((all) => setProjects(all.filter((p) => p.id !== sourceProjectId))).catch(() => setProjects([]));
  }, [sourceProjectId]);

  const commit = async (targetProjectId, bundle, connectionMapping = {}) => {
    setBusy(true);
    setError("");
    try {
      const target = await medallionApi.copyFlowIntoProject(targetProjectId, bundle, connectionMapping);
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
      if (bundle.connections.length === 0) {
        await commit(targetProjectId, bundle);
        return;
      }
      const [targetConnections, allSources] = await Promise.all([medallionApi.listConnections(targetProjectId), sourcesApi.listSources()]);
      const existingAliases = new Set(targetConnections.map((c) => c.alias));
      const missing = bundle.connections.filter((c) => !existingAliases.has(c.alias));
      if (missing.length === 0) {
        await commit(targetProjectId, bundle);
        return;
      }
      setMappingState({ bundle, targetProjectId, connections: missing, mapping: {}, sources: allSources });
      setBusy(false);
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
          onResolved={(newBundle) => { const { targetProjectId } = conflictState; setConflictState(null); commit(targetProjectId, newBundle, mappingState?.mapping); }}
        />
      </Modal>
    );
  }

  if (mappingState) {
    const mappingValid = mappingState.connections.every((c) => mappingState.mapping[c.alias]);
    return (
      <Modal title={t("medallion.importWizard.connectionMappingTitle")} onClose={onClose} maxWidth={440}>
        {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
        <ConnectionMappingFields
          connections={mappingState.connections} sources={mappingState.sources} mapping={mappingState.mapping}
          onChange={(alias, sourceId) => setMappingState((s) => ({ ...s, mapping: { ...s.mapping, [alias]: sourceId } }))}
        />
        <div className="modal-actions">
          <Button type="button" variant="ghost" onClick={() => setMappingState(null)} disabled={busy}>{t("common.cancel")}</Button>
          <Button type="button" disabled={!mappingValid || busy} onClick={() => commit(mappingState.targetProjectId, mappingState.bundle, mappingState.mapping)}>
            {busy ? t("medallion.importWizard.creating") : t("medallion.flowCopy.actionExisting")}
          </Button>
        </div>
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
