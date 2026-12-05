import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";

// Module 21 — correctif pré-recette, point 3 : résultat du bouton "Valider" (déjà `ok=true`
// court-circuité par un toast dans FlowWorkspace — cette modale ne s'ouvre que sur des erreurs).
// Les messages viennent déjà du backend en français complet (flow_crud.validate_flow) ; ce
// composant ne fait qu'afficher la liste et, si `node_id` est connu, proposer d'y centrer le canvas.
export default function FlowValidateModal({ result, onClose, onGoToNode }) {
  const { t } = useTranslation();

  return (
    <Modal title={t("medallion.flowWorkspace.validate.title")} onClose={onClose} maxWidth={480}>
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {result.errors.map((err, i) => (
          <div key={i} className="error-banner" style={{ alignItems: "flex-start" }}>
            {Icon.warn()}
            <span style={{ flex: 1 }}>{err.message}</span>
            {err.node_id != null && (
              <button type="button" className="link" onClick={() => onGoToNode(err.node_id)}>
                {t("medallion.flowWorkspace.validate.goToNode")}
              </button>
            )}
          </div>
        ))}
      </div>
      <div className="modal-actions">
        <Button type="button" variant="ghost" onClick={onClose}>{t("common.close")}</Button>
      </div>
    </Modal>
  );
}
