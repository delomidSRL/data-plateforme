import { useTranslation } from "react-i18next";
import { Field } from "../../components/ui/Input.jsx";

// Module 21 étape 10 — "reconnexion guidée des alias" : un <select> de DataSource par alias
// déclaré dans bundle.connections (ExportedConnection), filtré par type compatible (kind ->
// DataSourceType — object_store est le seul nom qui diffère). Partagé par ImportProjectWizard
// (nouveau projet) et CopyFlowToExistingProjectModal/CopyCanvasModal (projet existant) — un
// alias déjà présent côté destination n'a, lui, jamais besoin d'être affiché ici (voir chaque
// appelant : seuls les alias manquants sont passés dans `connections`).
const KIND_TO_SOURCE_TYPE = { oracle: "oracle", object_store: "minio", warehouse: "postgresql", mysql: "mysql" };

export default function ConnectionMappingFields({ connections, sources, mapping, onChange }) {
  const { t } = useTranslation();
  if (connections.length === 0) return null;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ fontSize: 12, fontWeight: 600 }}>{t("medallion.importWizard.connectionMappingTitle")}</div>
      {connections.map((c) => {
        const candidates = sources.filter((s) => s.type === KIND_TO_SOURCE_TYPE[c.kind]);
        return (
          <Field key={c.alias} label={t("medallion.importWizard.connectionAlias", { alias: c.alias, kind: c.kind })}>
            <select className="input" value={mapping[c.alias] || ""} onChange={(e) => onChange(c.alias, e.target.value ? Number(e.target.value) : null)}>
              <option value="">{t("medallion.importWizard.connectionChoose")}</option>
              {candidates.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </Field>
        );
      })}
    </div>
  );
}
