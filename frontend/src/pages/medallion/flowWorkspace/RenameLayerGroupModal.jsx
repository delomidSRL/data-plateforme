import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Field, Input } from "../../../components/ui/Input.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Module 21 extension — mirror de RenameFlowFolderModal.jsx : PATCH /layer-groups/{id} {name}
// seulement (l'affectation des couches membres ne change jamais ici).
export default function RenameLayerGroupModal({ projectId, group, onClose, onRenamed }) {
  const { t } = useTranslation();
  const [name, setName] = useState(group.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const updated = await medallionApi.updateLayerGroup(projectId, group.id, { name: name.trim() });
      onRenamed(updated);
    } catch (err) {
      setError(err.message || t("medallion.connectionsLayers.groups.renameFailed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.connectionsLayers.groups.renameTitle")} onClose={onClose} maxWidth={420}>
      <form onSubmit={submit}>
        {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
        <Field label={t("medallion.connectionsLayers.groups.nameLabel")}>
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
