import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Field, Input } from "../../../components/ui/Input.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Module 21 extension — mirror de RenameFlowModal.jsx : PATCH /folders/{id} {name} seulement
// (le parent ne change jamais ici, voir MoveFlowFolderModal.jsx pour ça).
export default function RenameFlowFolderModal({ projectId, folder, onClose, onRenamed }) {
  const { t } = useTranslation();
  const [name, setName] = useState(folder.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const updated = await medallionApi.updateFolder(projectId, folder.id, { name: name.trim() });
      onRenamed(updated);
    } catch (err) {
      setError(err.message || t("medallion.flowWorkspace.folderModal.renameFailed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.folderModal.renameTitle")} onClose={onClose} maxWidth={420}>
      <form onSubmit={submit}>
        {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
        <Field label={t("medallion.flowWorkspace.folderModal.nameLabel")}>
          <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
        </Field>
        <div className="modal-actions">
          <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={busy || !name.trim()}>{busy ? t("common.saving") : t("common.save")}</Button>
        </div>
      </form>
    </Modal>
  );
}
