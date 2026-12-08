import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Field, Input } from "../../../components/ui/Input.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Module 21 extension — "Nouveau dossier" du menu contextuel d'une couche : toujours créé à la
// racine de cette couche (parent_id: null) ; l'imbrication se fait ensuite par glisser-déposer
// ou "Déplacer vers…" (MoveFlowFolderModal.jsx). Mirror de NewCanvasModal.jsx.
export default function NewFlowFolderModal({ projectId, layer, onClose, onCreated }) {
  const { t } = useTranslation();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const folder = await medallionApi.createFolder(projectId, { layer_id: layer.id, parent_id: null, name: name.trim() });
      onCreated(folder);
    } catch (err) {
      setError(err.message || t("medallion.flowWorkspace.folderModal.createFailed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.folderModal.newTitle", { layer: layer.name })} onClose={onClose} maxWidth={420}>
      <form onSubmit={submit}>
        {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
        <Field label={t("medallion.flowWorkspace.folderModal.nameLabel")}>
          <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
        </Field>
        <div className="modal-actions">
          <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={busy || !name.trim()}>{busy ? t("common.saving") : t("medallion.flowWorkspace.folderModal.create")}</Button>
        </div>
      </form>
    </Modal>
  );
}
