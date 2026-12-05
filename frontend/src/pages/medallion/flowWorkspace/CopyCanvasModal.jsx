import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";
import BundleConflictResolver from "../BundleConflictResolver.jsx";
import CopyFlowToExistingProjectModal from "../CopyFlowToExistingProjectModal.jsx";

// Module 21 étape 10, §5 — "Copier vers..." sur un canvas enfant (menu contextuel de
// FlowWorkspace) : deux destinations, une autre couche DU MÊME projet (POST .../import-flow
// avec target_layer_id, voir project_portability.copy_flow_into_project) ou un autre projet
// (délègue entièrement à CopyFlowToExistingProjectModal — même bundle, même reconnexion
// d'alias, même résolution de conflit 409). `datasetIds` — calculés ici depuis le graphe du
// flux (pas depuis le cache de FlowWorkspace, pour ne pas dépendre de l'onglet qui l'a ouvert) :
// build_export_bundle inclut alors ce canvas automatiquement (il référence ces datasets), sans
// qu'on ait besoin de le nommer explicitement côté bundle.
export default function CopyCanvasModal({ project, flow, layers, onClose, onCopied }) {
  const { t } = useTranslation();
  const [mode, setMode] = useState(null); // "layer" | "project" | null
  const [datasetIds, setDatasetIds] = useState(null);
  const [targetLayerId, setTargetLayerId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflictState, setConflictState] = useState(null); // { conflicts, bundle }

  useEffect(() => {
    medallionApi.getFlowGraph(project.id, flow.id)
      .then((graph) => setDatasetIds(graph.nodes.filter((n) => n.kind === "DATASET" && n.dataset_id != null).map((n) => n.dataset_id)))
      .catch((err) => setError(err.message));
  }, [project.id, flow.id]);

  const otherLayers = useMemo(() => layers.filter((l) => l.id !== flow.layer_id), [layers, flow.layer_id]);

  const commitToLayer = async (bundle) => {
    setBusy(true);
    setError("");
    try {
      const updated = await medallionApi.copyFlowIntoProject(project.id, bundle, {}, Number(targetLayerId));
      onCopied(updated);
    } catch (err) {
      if (err.status === 409 && err.detail?.conflicts?.length) {
        setConflictState({ conflicts: err.detail.conflicts, bundle });
      } else {
        setError(err.message || t("medallion.flowCopy.copyFailed"));
      }
      setBusy(false);
    }
  };

  const copyToLayer = async () => {
    setBusy(true);
    setError("");
    try {
      const bundle = await medallionApi.exportFlowBundle(project.id, datasetIds);
      await commitToLayer(bundle);
    } catch (err) {
      setError(err.message || t("medallion.flowCopy.copyFailed"));
      setBusy(false);
    }
  };

  if (mode === "project" && datasetIds != null) {
    return <CopyFlowToExistingProjectModal sourceProjectId={project.id} flowDatasetIds={datasetIds} onClose={onClose} onCopied={onCopied} />;
  }

  if (conflictState) {
    return (
      <Modal title={t("medallion.flowWorkspace.copyCanvas.title", { name: flow.name })} onClose={onClose} maxWidth={420}>
        <BundleConflictResolver
          conflicts={conflictState.conflicts} bundle={conflictState.bundle}
          onCancel={() => setConflictState(null)}
          onResolved={(newBundle) => { setConflictState(null); commitToLayer(newBundle); }}
        />
      </Modal>
    );
  }

  return (
    <Modal title={t("medallion.flowWorkspace.copyCanvas.title", { name: flow.name })} onClose={onClose} maxWidth={420}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      {mode !== "layer" ? (
        <>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <Button type="button" className="inline" onClick={() => setMode("layer")} disabled={otherLayers.length === 0 || datasetIds == null}>
              {t("medallion.flowWorkspace.copyCanvas.toLayer")}
            </Button>
            <Button type="button" variant="ghost" className="inline" onClick={() => setMode("project")} disabled={datasetIds == null}>
              {t("medallion.flowWorkspace.copyCanvas.toProject")}
            </Button>
          </div>
          <div className="modal-actions">
            <Button type="button" variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          </div>
        </>
      ) : (
        <>
          <select className="input" value={targetLayerId} onChange={(e) => setTargetLayerId(e.target.value)}>
            <option value="">{t("medallion.flowWorkspace.copyCanvas.chooseLayer")}</option>
            {otherLayers.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
          </select>
          <div className="modal-actions">
            <Button type="button" variant="ghost" onClick={() => setMode(null)} disabled={busy}>{t("common.cancel")}</Button>
            <Button type="button" disabled={!targetLayerId || busy} onClick={copyToLayer}>
              {busy ? t("medallion.flowWorkspace.copyCanvas.copying") : t("medallion.flowWorkspace.copyCanvas.copy")}
            </Button>
          </div>
        </>
      )}
    </Modal>
  );
}
