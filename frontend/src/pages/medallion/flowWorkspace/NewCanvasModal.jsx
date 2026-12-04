import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Field, Input } from "../../../components/ui/Input.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Module 21 étape 3, étape de construction 10 — crée un nouveau canvas (scope=child) sous la
// couche ciblée depuis le menu contextuel "Nouveau canvas" de l'explorateur. Mirror de
// FolderNameModal.jsx (Module 15) — même forme à un seul champ.
export default function NewCanvasModal({ projectId, layer, onClose, onCreated }) {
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
      const flow = await medallionApi.createFlow(projectId, { scope: "child", layer_id: layer.id, name: name.trim() });
      onCreated(flow);
    } catch (err) {
      setError(err.message || t("medallion.flowWorkspace.newCanvasModal.failed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.newCanvasModal.title", { layer: layer.name })} onClose={onClose} maxWidth={420}>
      <form onSubmit={submit}>
        {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
        <Field label={t("medallion.flowWorkspace.newCanvasModal.nameLabel")}>
          <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder={t("medallion.flowWorkspace.newCanvasModal.namePlaceholder")} maxLength={120} />
        </Field>
        <div className="modal-actions">
          <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={busy || !name.trim()}>{busy ? t("common.saving") : t("medallion.flowWorkspace.newCanvasModal.create")}</Button>
        </div>
      </form>
    </Modal>
  );
}
