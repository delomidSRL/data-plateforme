import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Field, Input } from "../../../components/ui/Input.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Module 21 extension — « Nouveau groupe de couches » : regroupe plusieurs couches entières
// (ex. BM_bronze/BM_silver/BM_gold sous « BM »), transverse aux rôles bronze/silver/gold —
// distinct des dossiers de canvas (NewFlowFolderModal.jsx), qui restent, eux, toujours dans une
// seule couche. L'affectation couche -> groupe se fait ensuite via ConnectionsLayersTab ou le
// glisser-déposer dans l'explorateur.
export default function NewLayerGroupModal({ projectId, onClose, onCreated }) {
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
      const group = await medallionApi.createLayerGroup(projectId, { name: name.trim() });
      onCreated(group);
    } catch (err) {
      setError(err.message || t("medallion.connectionsLayers.groups.createFailed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.connectionsLayers.groups.createTitle")} onClose={onClose} maxWidth={420}>
      <form onSubmit={submit}>
        {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
        <Field label={t("medallion.connectionsLayers.groups.nameLabel")}>
          <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} maxLength={120} placeholder="ex. BM" />
        </Field>
        <div className="modal-actions">
          <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={busy || !name.trim()}>{busy ? t("common.saving") : t("medallion.connectionsLayers.groups.create")}</Button>
        </div>
      </form>
    </Modal>
  );
}
