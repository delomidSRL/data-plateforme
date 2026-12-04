import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Module 21 étape 3, étape de construction 10 — mirror de DeleteFolderModal.jsx (Module 15).
// `flowById` sert à résoudre les noms de la liste `parent_flow_ids` du 409 "flow_referenced"
// (err.detail, voir client.js) — le backend ne renvoie que des id, pas des noms.
export default function DeleteFlowModal({ projectId, flow, flowById, onClose, onDeleted }) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [parentFlowIds, setParentFlowIds] = useState(null);

  const confirm = async () => {
    setBusy(true);
    setError("");
    setParentFlowIds(null);
    try {
      await medallionApi.deleteFlow(projectId, flow.id);
      onDeleted(flow.id);
    } catch (err) {
      if (err.detail?.code === "flow_referenced") {
        setParentFlowIds(err.detail.parent_flow_ids || []);
      }
      setError(err.message || t("medallion.flowWorkspace.deleteModal.failed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.deleteModal.title", { name: flow.name })} onClose={onClose} maxWidth={440}>
      {error && (
        <div className="error-banner">
          {Icon.warn()}
          <span>
            {error}
            {parentFlowIds && parentFlowIds.length > 0 && (
              <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                {parentFlowIds.map((id) => <li key={id}>{flowById.get(id)?.name || `#${id}`}</li>)}
              </ul>
            )}
          </span>
        </div>
      )}
      <p style={{ fontSize: 13, color: "var(--text-muted)", marginTop: 0 }}>{t("medallion.flowWorkspace.deleteModal.warning")}</p>
      <div className="modal-actions">
        <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
        <Button type="button" disabled={busy} onClick={confirm}>{busy ? t("medallion.flowWorkspace.deleteModal.deleting") : t("medallion.flowWorkspace.deleteModal.confirm")}</Button>
      </div>
    </Modal>
  );
}
