import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Modal } from "../../../components/ui/Modal.jsx";
import { Field, Input } from "../../../components/ui/Input.jsx";
import { Button } from "../../../components/ui/Button.jsx";
import { Icon } from "../../../components/icons.jsx";
import * as medallionApi from "../../../api/medallion.js";

const PARAM_TYPES = ["string", "date", "int", "bool", "enum"];

// Module 21 étape 5 — CRUD des FlowParam déclarés sur le flux ouvert (Master Flow projet, Master
// Flow de couche ou canvas), par-dessus les routes déjà existantes depuis l'étape 2
// (listFlowParams/createFlowParam/updateFlowParam/deleteFlowParam, jamais branchées sur une UI
// jusqu'ici). `name`/`type` sont fixés à la création (FlowParamUpdate ne les expose pas côté
// backend) — seuls default/required/enum_values/is_secret_ref restent modifiables en place.
export default function FlowParamsModal({ projectId, flow, onClose }) {
  const { t } = useTranslation();
  const [params, setParams] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [savingId, setSavingId] = useState(null);
  const [newParam, setNewParam] = useState({ name: "", type: "string", default: "", required: false, enum_values: "", is_secret_ref: false });
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    let cancelled = false;
    medallionApi.listFlowParams(projectId, flow.id)
      .then((list) => { if (!cancelled) setParams(list); })
      .catch((err) => { if (!cancelled) setError(err.message); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [projectId, flow.id]);

  const patchLocal = (id, patch) => setParams((prev) => prev.map((p) => (p.id === id ? { ...p, ...patch } : p)));

  const saveParam = async (p) => {
    setSavingId(p.id);
    setError("");
    try {
      const updated = await medallionApi.updateFlowParam(projectId, flow.id, p.id, {
        default: p.default || null, required: p.required,
        enum_values: p.type === "enum" ? (p.enum_values || "").split(",").map((v) => v.trim()).filter(Boolean) : null,
        is_secret_ref: p.is_secret_ref,
      });
      patchLocal(p.id, updated);
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingId(null);
    }
  };

  const deleteParam = async (id) => {
    setError("");
    try {
      await medallionApi.deleteFlowParam(projectId, flow.id, id);
      setParams((prev) => prev.filter((p) => p.id !== id));
    } catch (err) {
      setError(err.message);
    }
  };

  const createParam = async (e) => {
    e.preventDefault();
    if (!newParam.name.trim()) return;
    setCreating(true);
    setError("");
    try {
      const created = await medallionApi.createFlowParam(projectId, flow.id, {
        name: newParam.name.trim(), type: newParam.type, default: newParam.default || null, required: newParam.required,
        enum_values: newParam.type === "enum" ? newParam.enum_values.split(",").map((v) => v.trim()).filter(Boolean) : null,
        is_secret_ref: newParam.is_secret_ref,
      });
      setParams((prev) => [...prev, created]);
      setNewParam({ name: "", type: "string", default: "", required: false, enum_values: "", is_secret_ref: false });
    } catch (err) {
      setError(err.message);
    } finally {
      setCreating(false);
    }
  };

  return (
    <Modal title={t("medallion.flowWorkspace.paramsModal.title", { name: flow.name })} onClose={onClose} maxWidth={620} large>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      {loading ? (
        <div style={{ padding: 16, color: "var(--text-muted)" }}>{t("common.loading")}</div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {params.length === 0 && <div style={{ color: "var(--text-muted)", fontSize: 13 }}>{t("medallion.flowWorkspace.paramsModal.empty")}</div>}
          {params.map((p) => (
            <div key={p.id} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: 10, display: "flex", flexDirection: "column", gap: 6 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <span style={{ fontWeight: 600, fontSize: 13 }}>{p.name}</span>
                <span className="badge" style={{ fontSize: 10 }}>{p.type}</span>
                <button type="button" className="btn-icon" style={{ marginLeft: "auto", color: "var(--danger)" }} onClick={() => deleteParam(p.id)} aria-label={t("common.delete")}>
                  {Icon.trash()}
                </button>
              </div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                <Input
                  style={{ maxWidth: 180 }} placeholder={t("medallion.flowWorkspace.paramsModal.defaultPlaceholder")}
                  value={p.default || ""} onChange={(e) => patchLocal(p.id, { default: e.target.value })}
                />
                {p.type === "enum" && (
                  <Input
                    style={{ maxWidth: 220 }} placeholder={t("medallion.flowWorkspace.paramsModal.enumValuesPlaceholder")}
                    value={Array.isArray(p.enum_values) ? p.enum_values.join(",") : (p.enum_values || "")}
                    onChange={(e) => patchLocal(p.id, { enum_values: e.target.value })}
                  />
                )}
                <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12.5 }}>
                  <input type="checkbox" checked={!!p.required} onChange={(e) => patchLocal(p.id, { required: e.target.checked })} />
                  {t("medallion.flowWorkspace.paramsModal.required")}
                </label>
                <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12.5 }}>
                  <input type="checkbox" checked={!!p.is_secret_ref} onChange={(e) => patchLocal(p.id, { is_secret_ref: e.target.checked })} />
                  {t("medallion.flowWorkspace.paramsModal.secretRef")}
                </label>
                <Button type="button" variant="ghost" disabled={savingId === p.id} onClick={() => saveParam(p)}>
                  {savingId === p.id ? t("common.saving") : t("common.save")}
                </Button>
              </div>
            </div>
          ))}

          <form onSubmit={createParam} style={{ border: "1px dashed var(--border)", borderRadius: 8, padding: 10, display: "flex", flexDirection: "column", gap: 6 }}>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <Field label={t("medallion.flowWorkspace.paramsModal.nameLabel")}>
                <Input style={{ maxWidth: 160 }} value={newParam.name} onChange={(e) => setNewParam((prev) => ({ ...prev, name: e.target.value.toUpperCase() }))} maxLength={120} />
              </Field>
              <Field label={t("medallion.flowWorkspace.paramsModal.typeLabel")}>
                <select className="input" style={{ maxWidth: 140 }} value={newParam.type} onChange={(e) => setNewParam((prev) => ({ ...prev, type: e.target.value }))}>
                  {PARAM_TYPES.map((ty) => <option key={ty} value={ty}>{ty}</option>)}
                </select>
              </Field>
              <Field label={t("medallion.flowWorkspace.paramsModal.defaultPlaceholder")}>
                <Input style={{ maxWidth: 160 }} value={newParam.default} onChange={(e) => setNewParam((prev) => ({ ...prev, default: e.target.value }))} />
              </Field>
            </div>
            {newParam.type === "enum" && (
              <Field label={t("medallion.flowWorkspace.paramsModal.enumValuesPlaceholder")}>
                <Input value={newParam.enum_values} onChange={(e) => setNewParam((prev) => ({ ...prev, enum_values: e.target.value }))} placeholder="a,b,c" />
              </Field>
            )}
            <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
              <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12.5 }}>
                <input type="checkbox" checked={newParam.required} onChange={(e) => setNewParam((prev) => ({ ...prev, required: e.target.checked }))} />
                {t("medallion.flowWorkspace.paramsModal.required")}
              </label>
              <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12.5 }}>
                <input type="checkbox" checked={newParam.is_secret_ref} onChange={(e) => setNewParam((prev) => ({ ...prev, is_secret_ref: e.target.checked }))} />
                {t("medallion.flowWorkspace.paramsModal.secretRef")}
              </label>
              <Button type="submit" disabled={creating || !newParam.name.trim()} style={{ marginLeft: "auto" }}>
                {creating ? t("common.saving") : t("medallion.flowWorkspace.paramsModal.add")}
              </Button>
            </div>
          </form>
        </div>
      )}
      <div className="modal-actions">
        <Button type="button" variant="ghost" onClick={onClose}>{t("common.close")}</Button>
      </div>
    </Modal>
  );
}
