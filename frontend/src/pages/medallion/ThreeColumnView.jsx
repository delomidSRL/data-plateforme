import { useTranslation } from "react-i18next";
import { StatusDot } from "../../components/ui/Badge.jsx";
import { RunButton, RunErrorBanner, RUN_STATUS_COLOR } from "./RunButton.jsx";
import { LAYER_COLOR } from "./layerColors.js";

const TEST_COLOR = { passed: "#2f9e6e", failed: "#c53d3d", none: "#c7cdd3" };
const SOURCE_TYPE_LABEL = { postgresql: "PostgreSQL", mysql: "MySQL", oracle: "Oracle", minio: "MinIO" };

export default function ThreeColumnView({
  nodes, onSelect, selectedId, qualityByDataset = {}, onOpenSilverPreview, onRunNode, runStatuses = {},
  selectionMode = false, runSelection, onToggleSelect,
}) {
  const { t } = useTranslation();
  const LAYER_LABEL = { bronze: "Bronze", silver: "Silver", gold: "Gold" };
  const ML_OBJECTIVE_LABEL = t("medallion.mlObjectives", { returnObjects: true });
  const origins = nodes.filter((n) => n.node_type === "origin");

  // Mirrors LineageCanvas's own synthetic 01_unpacked_<name>/02_typed_<name> preview boxes —
  // a bronze whose contract hasn't been resaved since the Réorganisation Erasmus / §0 fix has
  // no real MedallionDataset for either stage yet, so they're absent from `nodes` and have to
  // be synthesized here too, or this view silently shows fewer silver boxes than the canvas
  // does for the exact same project. A bronze whose contract HAS been resaved (or backfilled)
  // already has both as real silver nodes, rendered by the generic `nodes.filter` block below
  // like any other dataset — skipped here to avoid showing the pair twice.
  const realSilverNames = new Set(nodes.filter((n) => n.layer === "silver").map((n) => n.name));
  const structurationPreviews = nodes
    .filter((n) => n.node_type !== "origin" && n.layer === "bronze" && n.structured)
    .filter((n) => !(realSilverNames.has(`01_unpacked_${n.name}`) && realSilverNames.has(`02_typed_${n.name}`)))
    .flatMap((n) => [
      { id: `silver-unpacked-${n.id}`, name: `01_unpacked_${n.name}`, stage: "unpacked", bronzeId: n.id },
      { id: `silver-typed-${n.id}`, name: `02_typed_${n.name}`, stage: "typed", bronzeId: n.id },
    ]);

  return (
    <div style={{ display: "grid", gridTemplateColumns: "0.8fr repeat(3, 1fr)", gap: 14 }}>
      <div className="card" style={{ padding: 14, minHeight: 420, background: "var(--bg)" }}>
        <div className="field-label" style={{ marginBottom: 12 }}>{t("medallion.origins")}</div>
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {origins.map((n) => (
            <div
              key={n.id}
              onClick={() => onSelect(n.id)}
              style={{
                padding: "10px 12px", borderRadius: 10, border: "1.5px dashed var(--text-muted)", cursor: "pointer",
                boxShadow: selectedId === n.id ? "0 0 0 2px var(--ember)" : "none", background: "var(--surface)",
              }}
            >
              <div style={{ fontSize: 10.5, textTransform: "uppercase", letterSpacing: ".06em", color: "var(--text-muted)", fontFamily: "var(--font-m)" }}>
                {SOURCE_TYPE_LABEL[n.source_type] || n.source_type}
              </div>
              <div style={{ fontWeight: 600, fontSize: 13, marginTop: 2, fontFamily: "var(--font-m)" }}>{n.name}</div>
              {n.provenance && (
                <div style={{ marginTop: 6, fontSize: 11, color: "var(--text-muted)" }}>
                  {n.provenance.file} · {n.provenance.row_count ?? "—"} {t("medallion.rowsWord")}
                </div>
              )}
            </div>
          ))}
          {origins.length === 0 && (
            <div style={{ fontSize: 12.5, color: "var(--text-muted)", textAlign: "center", padding: "20px 0" }}>{t("medallion.noOrigins")}</div>
          )}
        </div>
      </div>
      {["bronze", "silver", "gold"].map((layer) => (
        <div key={layer} className="card" style={{ padding: 14, minHeight: 420 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12 }}>
            <span style={{ width: 8, height: 8, borderRadius: "50%", background: LAYER_COLOR[layer] }} />
            <div className="field-label" style={{ margin: 0 }}>{LAYER_LABEL[layer]}</div>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {layer === "silver" && structurationPreviews.map((p) => {
              const runEntry = runStatuses[p.id];
              const runColor = RUN_STATUS_COLOR[runEntry?.status];
              return (
                <div
                  key={p.id}
                  onClick={selectionMode ? () => onToggleSelect?.(p.bronzeId, p.stage) : () => onOpenSilverPreview?.(p.bronzeId, p.stage)}
                  style={{
                    position: "relative", padding: "10px 12px", borderRadius: 10,
                    border: runColor ? `1px solid ${runColor}` : "1px dashed var(--text-muted)",
                    borderLeft: `3px solid ${runColor || LAYER_COLOR.silver}`, cursor: onOpenSilverPreview ? "pointer" : "default",
                  }}
                >
                  {onRunNode && <RunButton onRun={() => onRunNode(p.bronzeId, p.stage)} status={runEntry?.status} title={t("medallion.run.button")} />}
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    {selectionMode && (
                      <input
                        type="checkbox" checked={!!runSelection?.has(p.id)} onClick={(e) => e.stopPropagation()}
                        onChange={() => onToggleSelect?.(p.bronzeId, p.stage)} style={{ margin: 0, cursor: "pointer" }}
                      />
                    )}
                    <div style={{ fontWeight: 600, fontSize: 13.5 }}>{p.name}</div>
                    <span
                      className="badge"
                      title={t("medallion.structuration.instantPreviewHint")}
                      style={{ fontSize: 9.5, padding: "1px 6px", border: "1px solid var(--ember)", color: "var(--ember)", background: "var(--ember-soft)" }}
                    >
                      {p.stage}
                    </span>
                  </div>
                  {runEntry?.status === "failed" && <RunErrorBanner error={runEntry.error} />}
                </div>
              );
            })}
            {nodes.filter((n) => n.layer === layer).map((n) => {
              const runEntry = runStatuses[String(n.id)];
              const runColor = RUN_STATUS_COLOR[runEntry?.status];
              return (
                <div
                  key={n.id}
                  onClick={selectionMode ? () => onToggleSelect?.(n.id, null) : () => onSelect(n.id)}
                  style={{
                    position: "relative", padding: "10px 12px", borderRadius: 10, border: "1px solid var(--border)",
                    borderLeft: `3px solid ${runColor || LAYER_COLOR[layer]}`, cursor: "pointer",
                    boxShadow: selectedId === n.id ? "0 0 0 2px var(--ember)" : "none",
                  }}
                >
                  {onRunNode && <RunButton onRun={() => onRunNode(n.id, null)} status={runEntry?.status} title={t("medallion.run.button")} />}
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    {selectionMode && (
                      <input
                        type="checkbox" checked={!!runSelection?.has(String(n.id))} onClick={(e) => e.stopPropagation()}
                        onChange={() => onToggleSelect?.(n.id, null)} style={{ margin: 0, cursor: "pointer" }}
                      />
                    )}
                    <div style={{ fontWeight: 600, fontSize: 13.5 }}>{n.name}</div>
                    {n.transform_type === "python" && (
                      <span className="badge badge-accent" style={{ fontSize: 9.5, padding: "1px 6px" }}>{ML_OBJECTIVE_LABEL[n.ml_objective] || "ML"}</span>
                    )}
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 6, fontSize: 11.5, color: "var(--text-muted)" }}>
                    <span>{n.last_row_count != null ? t("medallion.rows", { count: n.last_row_count }) : "—"}</span>
                    {layer !== "bronze" && (
                      <span style={{ display: "flex", alignItems: "center", gap: 4 }}>
                        <StatusDot color={TEST_COLOR[n.last_test_status] || TEST_COLOR.none} /> {t("medallion.tests")}
                      </span>
                    )}
                    {layer === "gold" && qualityByDataset[n.id]?.degraded && (
                      <span style={{ display: "flex", alignItems: "center", gap: 4, color: "var(--danger)" }}>
                        <StatusDot color="var(--danger)" /> {t("medallion.quality.degraded")}
                      </span>
                    )}
                  </div>
                  {runEntry?.status === "failed" && <RunErrorBanner error={runEntry.error} />}
                </div>
              );
            })}
            {nodes.filter((n) => n.layer === layer).length === 0 && (layer !== "silver" || structurationPreviews.length === 0) && (
              <div style={{ fontSize: 12.5, color: "var(--text-muted)", textAlign: "center", padding: "20px 0" }}>{t("medallion.noDataset")}</div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}
