import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Variante multi-nœuds de MoveNodeToCanvasModal.jsx (sélection par rectangle/Ctrl+clic sur le
// canvas, voir FlowWorkspace.jsx) — pas de route bulk côté backend, donc un appel
// `moveDatasetToCanvas` par dataset sélectionné. La contrainte de rôle de couche
// (flow_crud.move_dataset_to_canvas) est exigée pour TOUTE la sélection à la fois : si les
// datasets sélectionnés n'ont pas tous le même rôle de couche, aucune cible n'est proposée
// plutôt que d'en déplacer une partie silencieusement.
export default function MoveNodesToCanvasModal({ project, nodes, datasets, currentFlowId, flows, layers, onClose, onMoved }) {
  const { t } = useTranslation();
  const [targetFlowId, setTargetFlowId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const datasetById = useMemo(() => Object.fromEntries(datasets.map((d) => [d.id, d])), [datasets]);
  const selectedDatasets = useMemo(() => nodes.map((n) => datasetById[n.dataset_id]).filter(Boolean), [nodes, datasetById]);
  const roleByLayerId = useMemo(() => Object.fromEntries(layers.map((l) => [l.id, l.role])), [layers]);
  const layerRoles = useMemo(() => new Set(selectedDatasets.map((d) => d.layer)), [selectedDatasets]);
  const mixedLayers = layerRoles.size > 1;
  const commonRole = layerRoles.size === 1 ? [...layerRoles][0] : null;

  const options = useMemo(
    () => (mixedLayers ? [] : flows.filter((f) => f.scope === "child" && f.id !== currentFlowId && roleByLayerId[f.layer_id] === commonRole)),
    [flows, currentFlowId, roleByLayerId, mixedLayers, commonRole],
  );

  const submit = async (e) => {
    e.preventDefault();
    if (!targetFlowId) return;
    setBusy(true);
    setError("");
    try {
      await Promise.all(selectedDatasets.map((d) => medallionApi.moveDatasetToCanvas(project.id, Number(targetFlowId), d.id)));
      onMoved(Number(targetFlowId), selectedDatasets.length);
    } catch (err) {
      setError(err.message || t("medallion.flowWorkspace.node.moveManyFailed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.node.moveManyTitle", { count: selectedDatasets.length })} onClose={onClose} maxWidth={420}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      <form onSubmit={submit}>
        {mixedLayers ? (
          <p className="page-desc">{t("medallion.flowWorkspace.node.moveManyMixedLayers")}</p>
        ) : options.length === 0 ? (
          <p className="page-desc">{t("medallion.flowWorkspace.node.moveNoTarget")}</p>
        ) : (
          <select className="input" value={targetFlowId} onChange={(e) => setTargetFlowId(e.target.value)}>
            <option value="">{t("medallion.flowWorkspace.node.moveChooseCanvas")}</option>
            {options.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
          </select>
        )}
        <div className="modal-actions">
          <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={busy || !targetFlowId}>{busy ? t("common.saving") : t("medallion.flowWorkspace.node.move")}</Button>
        </div>
      </form>
    </Modal>
  );
}
