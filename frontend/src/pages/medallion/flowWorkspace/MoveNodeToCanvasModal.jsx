import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Module 21 — correctif pré-recette, point 3 : "Déplacer vers un autre canvas" du menu
// contextuel d'un nœud DATASET propriétaire. La cible doit être un canvas enfant (scope=child)
// de même rôle de couche que le dataset (backend `flow_crud.move_dataset_to_canvas`) — la liste
// proposée ici est donc déjà filtrée côté client, l'API revaliderait de toute façon.
export default function MoveNodeToCanvasModal({ project, node, dataset, currentFlowId, flows, layers, onClose, onMoved }) {
  const { t } = useTranslation();
  const [targetFlowId, setTargetFlowId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const roleByLayerId = useMemo(() => Object.fromEntries(layers.map((l) => [l.id, l.role])), [layers]);
  const options = useMemo(
    () => flows.filter((f) => f.scope === "child" && f.id !== currentFlowId && dataset && roleByLayerId[f.layer_id] === dataset.layer),
    [flows, currentFlowId, roleByLayerId, dataset],
  );

  const submit = async (e) => {
    e.preventDefault();
    if (!targetFlowId) return;
    setBusy(true);
    setError("");
    try {
      await medallionApi.moveDatasetToCanvas(project.id, Number(targetFlowId), node.dataset_id);
      onMoved(Number(targetFlowId));
    } catch (err) {
      setError(err.message || t("medallion.flowWorkspace.node.moveFailed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.node.moveTitle", { name: dataset?.name || `#${node.dataset_id}` })} onClose={onClose} maxWidth={420}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      <form onSubmit={submit}>
        {options.length === 0 ? (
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
