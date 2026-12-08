import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

// Module 21 extension — "Déplacer vers…" d'un dossier de l'explorateur de flux. La liste
// proposée est limitée aux dossiers de LA MÊME couche (un dossier ne change jamais de couche —
// le backend rejetterait sinon avec un 422 cross_layer) ; un déplacement dans soi-même ou un
// descendant est volontairement laissé au backend (422 folder_cycle, affiché tel quel) plutôt
// que refiltré ici — évite de dupliquer la marche d'arbre déjà faite côté service.
export default function MoveFlowFolderModal({ projectId, folder, folders, onClose, onMoved }) {
  const { t } = useTranslation();
  const [targetId, setTargetId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const options = useMemo(
    () => folders.filter((f) => f.layer_id === folder.layer_id && f.id !== folder.id),
    [folders, folder],
  );

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const parentId = targetId === "" ? null : Number(targetId);
      const updated = await medallionApi.moveFolder(projectId, folder.id, { parent_id: parentId, position: 0 });
      onMoved(updated);
    } catch (err) {
      setError(err.message || t("medallion.flowWorkspace.folderModal.moveFailed"));
      setBusy(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.folderModal.moveTitle", { name: folder.name })} onClose={onClose} maxWidth={420}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      <form onSubmit={submit}>
        <select className="input" value={targetId} onChange={(e) => setTargetId(e.target.value)}>
          <option value="">{t("medallion.flowWorkspace.folderModal.moveToRoot")}</option>
          {options.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
        </select>
        <div className="modal-actions">
          <Button type="button" variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={busy}>{busy ? t("common.saving") : t("medallion.flowWorkspace.folderModal.move")}</Button>
        </div>
      </form>
    </Modal>
  );
}
