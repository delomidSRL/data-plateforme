import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../components/ui/Modal.jsx";
import { Field, Input } from "../../components/ui/Input.jsx";
import { Button } from "../../components/ui/Button.jsx";
import { Icon } from "../../components/icons.jsx";
import * as medallionApi from "../../api/medallion.js";

// Module 21 étape 6 — « Nouveau domaine ». Un domaine n'a pas de renommage dédié dans ce v1
// (DomainDetail édite nom/description/environnement par défaut/max_concurrent_runs en place) :
// cette modale ne gère que la création, même esprit que FolderNameModal.jsx (isRename=false ici).
export default function DomainCreateModal({ onClose, onCreated }) {
  const { t } = useTranslation();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [defaultEnvironment, setDefaultEnvironment] = useState("dev");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const domain = await medallionApi.createDomain({ name: name.trim(), description: description.trim() || null, default_environment: defaultEnvironment });
      onCreated(domain);
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.domains.createModal.title")} onClose={onClose} maxWidth={440}>
      <form onSubmit={submit}>
        {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
        <Field label={t("medallion.domains.createModal.nameLabel")}>
          <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
        </Field>
        <Field label={t("medallion.domains.createModal.descriptionLabel")}>
          <Input value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label={t("medallion.domains.createModal.environmentLabel")}>
          <select className="input" value={defaultEnvironment} onChange={(e) => setDefaultEnvironment(e.target.value)}>
            <option value="dev">dev</option>
            <option value="prod">prod</option>
          </select>
        </Field>
        <div className="modal-actions">
          <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={busy || !name.trim()}>{busy ? t("common.saving") : t("medallion.domains.createModal.create")}</Button>
        </div>
      </form>
    </Modal>
  );
}
