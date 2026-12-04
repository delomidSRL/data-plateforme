import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import * as medallionApi from "../../api/medallion.js";
import { Icon } from "../../components/icons.jsx";
import DomainCreateModal from "./DomainCreateModal.jsx";

// Module 21 étape 6 — liste des domaines (orchestration inter-projets), même habillage que
// ProjectsList.jsx (page-head + bouton « Nouveau »), mais une simple table sans dossiers : un
// domaine n'a pas d'équivalent du classement par dossier des projets (M15).
export default function DomainsList() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [domains, setDomains] = useState([]);
  const [loading, setLoading] = useState(true);
  const [createOpen, setCreateOpen] = useState(false);

  useEffect(() => {
    medallionApi.listDomains().then(setDomains).finally(() => setLoading(false));
  }, []);

  return (
    <>
      <div className="page-head">
        <div>
          <div className="badge badge-accent" style={{ marginBottom: 8 }}>{t("medallion.domains.badge")}</div>
          <h1 className="page-title">{t("medallion.domains.title")}</h1>
          <p className="page-desc">{t("medallion.domains.subtitle")}</p>
        </div>
        <button className="add-btn" onClick={() => setCreateOpen(true)}>{Icon.plus()}{t("medallion.domains.new")}</button>
      </div>

      {loading && <div style={{ textAlign: "center", color: "var(--text-muted)", padding: 24 }}>{t("common.loading")}</div>}

      {!loading && domains.length === 0 && (
        <div style={{ textAlign: "center", color: "var(--text-muted)", padding: 24 }}>{t("medallion.domains.empty")}</div>
      )}

      {!loading && domains.length > 0 && (
        <div className="card" style={{ padding: 0, overflow: "hidden" }}>
          <table className="table">
            <thead>
              <tr>
                <th>{t("medallion.domains.colName")}</th>
                <th>{t("medallion.domains.colEnvironment")}</th>
                <th>{t("medallion.domains.colMaxConcurrent")}</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {domains.map((d) => (
                <tr key={d.id} style={{ cursor: "pointer" }} onClick={() => navigate(`/medallion/domains/${d.id}`)}>
                  <td>
                    <div className="uc-name">{d.name}</div>
                    {d.description && <div className="uc-mail">{d.description}</div>}
                  </td>
                  <td style={{ fontSize: 13 }}>{d.default_environment}</td>
                  <td style={{ fontSize: 13 }}>{d.max_concurrent_runs}</td>
                  <td style={{ textAlign: "right" }}>
                    <span style={{ color: "var(--text-muted)" }}>{Icon.arrowLeft({ style: { transform: "rotate(180deg)" }, width: 16, height: 16 })}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {createOpen && (
        <DomainCreateModal
          onClose={() => setCreateOpen(false)}
          onCreated={(d) => navigate(`/medallion/domains/${d.id}`)}
        />
      )}
    </>
  );
}
