import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Field, Input } from "../../../components/ui/Input.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Module 21 étape 3, étape de construction 10 — mirror de FolderNameModal.jsx (Module 15),
// `PATCH /flows/{id}` {name} seulement (scope/layer_id ne changent jamais ici).
export default function RenameFlowModal({ projectId, flow, onClose, onRenamed }) {
  const { t } = useTranslation();
  const [name, setName] = useState(flow.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const updated = await medallionApi.updateFlow(projectId, flow.id, { name: name.trim() });
      onRenamed(updated);
    } catch (err) {
      setError(err.message || t("medallion.flowWorkspace.renameModal.failed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.renameModal.title")} onClose={onClose} maxWidth={420}>
      <form onSubmit={submit}>
        {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
        <Field label={t("medallion.flowWorkspace.renameModal.nameLabel")}>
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
