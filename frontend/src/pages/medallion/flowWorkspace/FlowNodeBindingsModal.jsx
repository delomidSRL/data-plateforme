import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Input } from "../../../components/ui/Input.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

const PARENT_PREFIX = "${parent.";

// Module 21 étape 5 §1 point 12 — éditeur de `FlowNode.param_bindings` pour un nœud FLOW :
// pour chaque FlowParam déclaré sur le flux RÉFÉRENCÉ (`refFlow`), choisir une valeur littérale
// ou une liaison "${parent.X}" vers un paramètre déjà déclaré sur le flux PROPRIÉTAIRE du nœud
// (`ownFlow`) — même grammaire que app.services.flow_params côté backend.
export default function FlowNodeBindingsModal({ projectId, ownFlow, node, refFlow, onClose, onSaved }) {
  const { t } = useTranslation();
  const [ownParams, setOwnParams] = useState([]);
  const [refParams, setRefParams] = useState([]);
  const [bindings, setBindings] = useState(node.param_bindings || {});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    Promise.all([medallionApi.listFlowParams(projectId, ownFlow.id), medallionApi.listFlowParams(projectId, refFlow.id)])
      .then(([own, ref]) => { if (!cancelled) { setOwnParams(own); setRefParams(ref); } })
      .catch((err) => { if (!cancelled) setError(err.message); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [projectId, ownFlow.id, refFlow.id]);

  const modeFor = (name) => (bindings[name] || "").startsWith(PARENT_PREFIX) ? "parent" : "literal";
  const parentNameFor = (name) => {
    const v = bindings[name] || "";
    return v.startsWith(PARENT_PREFIX) ? v.slice(PARENT_PREFIX.length, -1) : "";
  };

  const setMode = (name, mode) => {
    setBindings((prev) => {
      const next = { ...prev };
      if (mode === "literal") next[name] = "";
      else next[name] = `${PARENT_PREFIX}${ownParams[0]?.name || ""}}`;
      return next;
    });
  };

  const setLiteral = (name, value) => setBindings((prev) => ({ ...prev, [name]: value }));
  const setParentName = (name, parentName) => setBindings((prev) => ({ ...prev, [name]: `${PARENT_PREFIX}${parentName}}` }));

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      // Les clés sans valeur significative (jamais touchées) ne sont pas envoyées — un
      // paramètre de refFlow non lié ici retombe sur son propre défaut (comportement par défaut
      // de app.services.flow_params.resolve_project_params).
      const cleaned = Object.fromEntries(Object.entries(bindings).filter(([, v]) => v));
      const updated = await medallionApi.updateFlowNode(projectId, ownFlow.id, node.id, { param_bindings: cleaned });
      onSaved(updated);
    } catch (err) {
      setError(err.message);
      setSaving(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.bindingsModal.title", { name: refFlow.name })} onClose={onClose} maxWidth={560} large>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      {loading ? (
        <div style={{ padding: 16, color: "var(--text-muted)" }}>{t("common.loading")}</div>
      ) : refParams.length === 0 ? (
        <div style={{ color: "var(--text-muted)", fontSize: 13 }}>{t("medallion.flowWorkspace.bindingsModal.empty")}</div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {refParams.map((p) => (
            <div key={p.id} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: 10, display: "flex", flexDirection: "column", gap: 6 }}>
              <div style={{ fontWeight: 600, fontSize: 13 }}>
                {p.name} <span className="badge" style={{ fontSize: 10 }}>{p.type}</span>
                {p.required && <span style={{ color: "var(--danger)", fontSize: 11, marginLeft: 6 }}>{t("medallion.flowWorkspace.paramsModal.required")}</span>}
              </div>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <select className="input" style={{ maxWidth: 150 }} value={modeFor(p.name)} onChange={(e) => setMode(p.name, e.target.value)}>
                  <option value="literal">{t("medallion.flowWorkspace.bindingsModal.literal")}</option>
                  <option value="parent" disabled={ownParams.length === 0}>{t("medallion.flowWorkspace.bindingsModal.fromParent")}</option>
                </select>
                {modeFor(p.name) === "literal" ? (
                  <Input style={{ maxWidth: 220 }} value={bindings[p.name] || ""} onChange={(e) => setLiteral(p.name, e.target.value)} placeholder={p.default || ""} />
                ) : (
                  <select className="input" style={{ maxWidth: 220 }} value={parentNameFor(p.name)} onChange={(e) => setParentName(p.name, e.target.value)}>
                    {ownParams.map((op) => <option key={op.id} value={op.name}>{op.name}</option>)}
                  </select>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
      <div className="modal-actions">
        <Button type="button" variant="ghost" onClick={onClose} disabled={saving}>{t("common.cancel")}</Button>
        <Button type="button" onClick={save} disabled={saving || loading}>{saving ? t("common.saving") : t("common.save")}</Button>
      </div>
    </Modal>
  );
}
