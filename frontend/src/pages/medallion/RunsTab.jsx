import { Fragment, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import * as medallionApi from "../../api/medallion.js";
import { useToast } from "../../context/ToastContext.jsx";
import { Badge } from "../../components/ui/Badge.jsx";
import { Button } from "../../components/ui/Button.jsx";
import { Icon } from "../../components/icons.jsx";
import RunPreflightModal from "./RunPreflightModal.jsx";
import RunDetailTree from "./RunDetailTree.jsx";

const STATE_TONE = { queued: "neutral", running: "accent", success: "accent", failed: "neutral" };

function duration(start, end) {
  if (!start || !end) return "—";
  const s = Math.round((new Date(end) - new Date(start)) / 1000);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m${s % 60}s`;
}

export default function RunsTab({ project, readOnly = false, environment = "dev", binding = null, datasets = [] }) {
  const { t, i18n } = useTranslation();
  const showToast = useToast();
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [showBackfill, setShowBackfill] = useState(false);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  // Module 21 — correctif pré-recette, point 5 : arbre et Gantt des runs jusqu'aux couches et
  // canvas — un seul run déplié à la fois (même convention que FlowWorkspace.jsx : pas de
  // polling multiple simultané pour quelque chose qu'on ne regarde pas).
  const [expandedRunId, setExpandedRunId] = useState(null);
  const datasetById = useMemo(() => Object.fromEntries(datasets.map((d) => [d.id, d])), [datasets]);

  const STATE_LABEL = t("medallion.runs.state", { returnObjects: true });
  // `binding` resolves once bindings finish loading in the parent — fall back to the project's
  // own (home) dag_id until then so dev's existing behavior never flickers/regresses.
  const dagId = binding?.dag_id ?? project.dag_id;

  const load = async () => {
    setLoading(true);
    try {
      const list = await medallionApi.listRunsForEnv(project.id, environment === "prod" ? "prod" : undefined);
      setRuns(list);
      const active = list.filter((r) => r.state === "queued" || r.state === "running");
      for (const r of active) {
        medallionApi.getRun(project.id, r.id).catch(() => {});
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, [project.id, environment]);

  const [preflight, setPreflight] = useState(false);
  const [pendingBackfill, setPendingBackfill] = useState(false);

  const doRunNow = async (backfill) => {
    setRunning(true);
    try {
      const payload = backfill ? { backfill_from: from, backfill_to: to } : {};
      if (environment === "prod") await medallionApi.runBinding(project.id, "prod", payload);
      else await medallionApi.runProject(project.id, payload);
      showToast(backfill ? t("medallion.runs.backfillTriggered") : t("medallion.runs.runTriggered"));
      setShowBackfill(false);
      await load();
    } catch (err) {
      showToast(err.message || t("medallion.runs.triggerFailed"));
    } finally {
      setRunning(false);
    }
  };

  const runNow = (backfill) => { setPendingBackfill(backfill); setPreflight(true); };

  return (
    <>
      <div style={{ display: "flex", gap: 10, marginBottom: 16, alignItems: "center", flexWrap: "wrap" }}>
        {!readOnly && (
          <>
            <Button className="inline" disabled={running || !dagId} onClick={() => runNow(false)}>{Icon.play()} {t("medallion.runs.runNow")}</Button>
            <Button variant="ghost" className="inline" disabled={!dagId} onClick={() => setShowBackfill((s) => !s)}>{t("medallion.runs.backfill")}</Button>
          </>
        )}
        <Button variant="ghost" className="inline" onClick={load}>{Icon.refresh()} {t("common.refresh")}</Button>
        {!readOnly && !dagId && <span style={{ fontSize: 12.5, color: "var(--text-muted)" }}>{t("medallion.runs.deployToRun")}</span>}
      </div>

      {!readOnly && showBackfill && (
        <div className="card" style={{ padding: 14, marginBottom: 16, display: "flex", gap: 12, alignItems: "flex-end", flexWrap: "wrap" }}>
          <div>
            <label className="field-label">{t("medallion.runs.from")}</label>
            <input type="date" className="input" value={from} onChange={(e) => setFrom(e.target.value)} />
          </div>
          <div>
            <label className="field-label">{t("medallion.runs.to")}</label>
            <input type="date" className="input" value={to} onChange={(e) => setTo(e.target.value)} />
          </div>
          <Button className="inline" disabled={!from || !to || running} onClick={() => runNow(true)}>
            {running ? t("medallion.runs.reprocessing") : t("medallion.runs.reprocess", { from: from || "…", to: to || "…" })}
          </Button>
        </div>
      )}

      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr><th style={{ width: 20 }}></th><th>{t("medallion.runs.colStatus")}</th><th>{t("medallion.runs.colStarted")}</th><th>{t("medallion.runs.colDuration")}</th><th>{t("medallion.runs.colRowsPerLayer")}</th><th>{t("medallion.runs.colTests")}</th></tr>
          </thead>
          <tbody>
            {loading && <tr><td colSpan={6} style={{ textAlign: "center", color: "var(--text-muted)" }}>{t("common.loading")}</td></tr>}
            {!loading && runs.length === 0 && <tr><td colSpan={6} style={{ textAlign: "center", color: "var(--text-muted)" }}>{t("medallion.runs.noRuns")}</td></tr>}
            {runs.map((r) => {
              const expanded = expandedRunId === r.id;
              return (
                <Fragment key={r.id}>
                  <tr style={{ cursor: "pointer" }} onClick={() => setExpandedRunId(expanded ? null : r.id)}>
                    <td style={{ color: "var(--text-muted)", display: "flex", alignItems: "center", justifyContent: "center" }}>
                      {expanded ? Icon.chevronDown({ width: 12, height: 12 }) : Icon.chevronRight({ width: 12, height: 12 })}
                    </td>
                    <td style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <Badge tone={STATE_TONE[r.state]}>{STATE_LABEL[r.state]}</Badge>
                      {r.logs_url && (
                        <a href={r.logs_url} target="_blank" rel="noreferrer" className="link" style={{ fontSize: 11.5, display: "flex", alignItems: "center", gap: 4, textDecoration: "none" }} onClick={(e) => e.stopPropagation()}>
                          {Icon.externalLink({ width: 12, height: 12 })} {t("medallion.runs.viewInAirflow")}
                        </a>
                      )}
                    </td>
                    <td style={{ fontFamily: "var(--font-m)", fontSize: 12 }}>{r.started_at ? new Date(r.started_at).toLocaleString(i18n.language) : "—"}</td>
                    <td style={{ fontFamily: "var(--font-m)", fontSize: 12 }}>{duration(r.started_at, r.finished_at)}</td>
                    <td style={{ fontSize: 12.5 }}>
                      {Object.keys(r.layer_stats || {}).length
                        ? Object.entries(r.layer_stats).map(([k, v]) => `${k}: ${v}`).join(" · ")
                        : "—"}
                    </td>
                    <td style={{ fontSize: 12.5 }}>
                      {r.tests_summary?.passed != null
                        ? <span>{r.tests_summary.passed} ✓ {r.tests_summary.failed > 0 ? `/ ${r.tests_summary.failed} ✗` : ""}</span>
                        : "—"}
                    </td>
                  </tr>
                  {expanded && (
                    <tr>
                      <td colSpan={6} style={{ background: "var(--bg)", padding: 0 }}>
                        <RunDetailTree project={project} run={r} datasetById={datasetById} t={t} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>

      {preflight && (
        <RunPreflightModal
          project={project}
          target={{ items: [] }}
          onClose={() => setPreflight(false)}
          onConfirm={() => { setPreflight(false); doRunNow(pendingBackfill); }}
        />
      )}
    </>
  );
}
