import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Module 21 extension — supprimer un dossier ne supprime jamais son contenu (canvas ni
// sous-dossiers), qui remonte au parent : rappel explicite dans le texte, même esprit que
// DeleteFolderModal.jsx (Module 15) / DeleteFlowModal.jsx.
export default function DeleteFlowFolderModal({ projectId, folder, onClose, onDeleted }) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const confirm = async () => {
    setBusy(true);
    setError("");
    try {
      await medallionApi.deleteFolder(projectId, folder.id);
      onDeleted(folder.id);
    } catch (err) {
      setError(err.message || t("medallion.flowWorkspace.folderModal.deleteFailed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.folderModal.deleteTitle", { name: folder.name })} onClose={onClose} maxWidth={440}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      <p style={{ fontSize: 13, color: "var(--text-muted)", marginTop: 0 }}>{t("medallion.flowWorkspace.folderModal.deleteWarning")}</p>
      <div className="modal-actions">
        <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
        <Button type="button" disabled={busy} onClick={confirm}>{busy ? t("medallion.flowWorkspace.folderModal.deleting") : t("medallion.flowWorkspace.folderModal.confirmDelete")}</Button>
      </div>
    </Modal>
  );
}
