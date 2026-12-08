import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import * as medallionApi from "../../api/medallion.js";
import * as sourcesApi from "../../api/sources.js";
import { ApiError } from "../../api/client.js";
import { useToast } from "../../context/ToastContext.jsx";
import { Badge, StatusDot } from "../../components/ui/Badge.jsx";
import { Button } from "../../components/ui/Button.jsx";
import { Drawer } from "../../components/ui/Drawer.jsx";
import { Field, Input } from "../../components/ui/Input.jsx";
import { Icon } from "../../components/icons.jsx";
import { LAYER_COLOR } from "./layerColors.js";
import NewLayerGroupModal from "./flowWorkspace/NewLayerGroupModal.jsx";
import RenameLayerGroupModal from "./flowWorkspace/RenameLayerGroupModal.jsx";

// Module 21 — correctif pré-recette, point 2 : écran « Connexions et couches » du projet,
// maquette 5 du canvas « Module 21 — Maquettes flux modulaires ». Le backend (connexions +
// couches, test, mapping prod, S3 réservé au rôle bronze) est déjà entièrement là depuis
// l'étape 2 — ce fichier n'ajoute que l'écran.
const SOURCE_TYPE_LABEL = { postgresql: "PostgreSQL", mysql: "MySQL", oracle: "Oracle", minio: "S3 (MinIO)" };
const ROLE_LABEL = { bronze: "Bronze", silver: "Silver", gold: "Gold" };
const SOURCE_TYPE_TO_KIND = { postgresql: "warehouse", minio: "object_store", oracle: "oracle", mysql: "mysql" };

function sourceSummary(source) {
  if (!source) return "—";
  if (source.type === "minio") {
    const bucket = source.options?.bucket;
    return `${source.host}:${source.port}${bucket ? ` · bucket ${bucket}` : ""}`;
  }
  return `${source.host}:${source.port}${source.database_name ? `/${source.database_name}` : ""}`;
}

export default function ConnectionsLayersTab({ project, readOnly, onProjectUpdated }) {
  const { t } = useTranslation();
  const showToast = useToast();

  const [connections, setConnections] = useState([]);
  const [sources, setSources] = useState([]);
  const [layers, setLayers] = useState([]);
  const [layerGroups, setLayerGroups] = useState([]);
  const [flows, setFlows] = useState([]);
  const [prodMapping, setProdMapping] = useState({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [declareOpen, setDeclareOpen] = useState(false);
  const [editingConnection, setEditingConnection] = useState(null);
  const [layerDrawer, setLayerDrawer] = useState(null); // { mode: "create" } | { mode: "target", layer }
  const [groupModal, setGroupModal] = useState(null); // { mode: "create" } | { mode: "rename", group }
  const [collapsedGroups, setCollapsedGroups] = useState(() => new Set());
  const [renamingId, setRenamingId] = useState(null);
  const [renameValue, setRenameValue] = useState("");
  const [testingId, setTestingId] = useState(null);
  const [testResults, setTestResults] = useState({});
  const [dragIndex, setDragIndex] = useState(null);
  const [overIndex, setOverIndex] = useState(null);

  const sourceById = useMemo(() => new Map(sources.map((s) => [s.id, s])), [sources]);
  const sortedLayers = useMemo(() => [...layers].sort((a, b) => a.position - b.position), [layers]);
  const sortedGroups = useMemo(() => [...layerGroups].sort((a, b) => a.position - b.position), [layerGroups]);
  const groupById = useMemo(() => new Map(sortedGroups.map((g) => [g.id, g])), [sortedGroups]);
  // Extension M21 (groupes de couches) — bucketing purement visuel : on parcourt les couches
  // dans leur ordre `position` existant (jamais réécrit par le regroupement), un groupe est
  // rendu en bloc à la position de son PREMIER membre rencontré, ses autres membres (même non
  // contigus) sont rattachés à ce même bloc plutôt que ré-affichés à leur propre emplacement.
  const sections = useMemo(() => {
    const seen = new Set();
    const out = [];
    for (const layer of sortedLayers) {
      if (layer.group_id != null && groupById.has(layer.group_id)) {
        if (seen.has(layer.group_id)) continue;
        seen.add(layer.group_id);
        out.push({ type: "group", group: groupById.get(layer.group_id), layers: sortedLayers.filter((l) => l.group_id === layer.group_id) });
      } else {
        out.push({ type: "layer", layer });
      }
    }
    return out;
  }, [sortedLayers, groupById]);
  // Index de chaque couche dans sortedLayers (jamais l'index LOCAL à un bloc de groupe) — c'est
  // sur CET index que handleReorder/dragIndex/overIndex opèrent, inchangés par le bucketing.
  const indexInSorted = useMemo(() => new Map(sortedLayers.map((l, i) => [l.id, i])), [sortedLayers]);
  const canvasCountByLayer = useMemo(() => {
    const counts = new Map();
    for (const f of flows) {
      if (f.scope === "child" && f.layer_id != null) counts.set(f.layer_id, (counts.get(f.layer_id) || 0) + 1);
    }
    return counts;
  }, [flows]);

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const [conns, srcs, lrs, grps, fls] = await Promise.all([
        medallionApi.listConnections(project.id), sourcesApi.listSources(),
        medallionApi.listLayers(project.id), medallionApi.listLayerGroups(project.id), medallionApi.listFlows(project.id),
      ]);
      setConnections(conns);
      setSources(srcs);
      setLayers(lrs);
      setLayerGroups(grps);
      setFlows(fls);
      const mappings = await Promise.all(conns.map((c) => medallionApi.getConnectionProdMapping(project.id, c.id).catch(() => null)));
      setProdMapping(Object.fromEntries(conns.map((c, i) => [c.id, mappings[i]])));
    } catch (err) {
      setError(err.message || t("medallion.connectionsLayers.loadFailed"));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, [project.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleTest = async (conn) => {
    setTestingId(conn.id);
    try {
      const result = await medallionApi.testConnection(project.id, conn.id);
      setTestResults((prev) => ({ ...prev, [conn.id]: result }));
    } catch (err) {
      setTestResults((prev) => ({ ...prev, [conn.id]: { ok: false, message: err.message } }));
    } finally {
      setTestingId(null);
    }
  };

  const handleSetWarehouse = async (conn) => {
    if (!window.confirm(t("medallion.connectionsLayers.connections.setWarehouseConfirm", { alias: conn.alias }))) return;
    try {
      const updated = await medallionApi.updateProject(project.id, { warehouse_source_id: conn.data_source_id });
      onProjectUpdated?.(updated);
      showToast(t("medallion.connectionsLayers.connections.setWarehouseDone", { alias: conn.alias }));
    } catch (err) {
      showToast(err.message || t("medallion.connectionsLayers.connections.setWarehouseFailed"));
    }
  };

  const handleDeleteConnection = async (conn) => {
    if (!window.confirm(t("medallion.connectionsLayers.connections.deleteConfirm", { alias: conn.alias }))) return;
    try {
      await medallionApi.deleteConnection(project.id, conn.id);
      setConnections((prev) => prev.filter((c) => c.id !== conn.id));
    } catch (err) {
      showToast(err.message || t("medallion.connectionsLayers.connections.deleteFailed"));
    }
  };

  const startRename = (layer) => { setRenamingId(layer.id); setRenameValue(layer.name); };
  const submitRename = async (layer) => {
    const name = renameValue.trim();
    if (!name || name === layer.name) { setRenamingId(null); return; }
    try {
      const updated = await medallionApi.renameLayer(project.id, layer.id, name);
      setLayers((prev) => prev.map((l) => (l.id === layer.id ? updated : l)));
    } catch (err) {
      showToast(err.message || t("medallion.connectionsLayers.layers.renameFailed"));
    } finally {
      setRenamingId(null);
    }
  };

  const handleDeleteLayer = async (layer) => {
    if (!window.confirm(t("medallion.connectionsLayers.layers.deleteConfirm", { name: layer.name }))) return;
    try {
      await medallionApi.deleteLayer(project.id, layer.id);
      setLayers((prev) => prev.filter((l) => l.id !== layer.id));
    } catch (err) {
      showToast(err.message || t("medallion.connectionsLayers.layers.deleteFailed"));
    }
  };

  const handleReorder = async (fromIndex, toIndex) => {
    const next = [...sortedLayers];
    const [moved] = next.splice(fromIndex, 1);
    next.splice(toIndex, 0, moved);
    setLayers(next.map((l, i) => ({ ...l, position: i })));
    try {
      const updated = await medallionApi.reorderLayers(project.id, next.map((l, i) => ({ id: l.id, position: i })));
      setLayers(updated);
    } catch (err) {
      showToast(err.message || t("medallion.connectionsLayers.layers.reorderFailed"));
      load();
    }
  };

  const handleDeleteGroup = async (group) => {
    if (!window.confirm(t("medallion.connectionsLayers.groups.deleteConfirm", { name: group.name }))) return;
    try {
      await medallionApi.deleteLayerGroup(project.id, group.id);
      setLayerGroups((prev) => prev.filter((g) => g.id !== group.id));
      setLayers((prev) => prev.map((l) => (l.group_id === group.id ? { ...l, group_id: null } : l)));
    } catch (err) {
      showToast(err.message || t("medallion.connectionsLayers.groups.deleteFailed"));
    }
  };

  const handleAssignGroup = async (layer, groupId) => {
    const previous = layer.group_id;
    setLayers((prev) => prev.map((l) => (l.id === layer.id ? { ...l, group_id: groupId } : l)));
    try {
      await medallionApi.assignLayerToGroup(project.id, layer.id, groupId);
    } catch (err) {
      showToast(err.message || t("medallion.connectionsLayers.groups.assignFailed"));
      setLayers((prev) => prev.map((l) => (l.id === layer.id ? { ...l, group_id: previous } : l)));
    }
  };

  if (loading) return <div style={{ padding: 16, color: "var(--text-muted)" }}>{t("common.loading")}</div>;
  if (error) return <div className="error-banner">{Icon.warn()}<span>{error}</span></div>;

  return (
    <>
      <div className="card" style={{ padding: 16, marginBottom: 16 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 12 }}>
          <div>
            <div className="field-label" style={{ marginBottom: 2 }}>{t("medallion.connectionsLayers.connections.title")}</div>
            <p className="page-desc" style={{ margin: 0, fontSize: 11.5 }}>{t("medallion.connectionsLayers.connections.caption")}</p>
          </div>
          {!readOnly && <Button className="inline" onClick={() => setDeclareOpen(true)}>{Icon.plus()} {t("medallion.connectionsLayers.connections.declare")}</Button>}
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t("medallion.connectionsLayers.connections.colAlias")}</th>
                <th>{t("medallion.connectionsLayers.connections.colType")}</th>
                <th>{t("medallion.connectionsLayers.connections.colDev")}</th>
                <th>{t("medallion.connectionsLayers.connections.colProd")}</th>
                <th>{t("common.status")}</th>
                {!readOnly && <th style={{ textAlign: "right" }}>{t("common.actions")}</th>}
              </tr>
            </thead>
            <tbody>
              {connections.length === 0 && (
                <tr><td colSpan={6} style={{ textAlign: "center", color: "var(--text-muted)" }}>{t("medallion.connectionsLayers.connections.empty")}</td></tr>
              )}
              {connections.map((c) => {
                const source = sourceById.get(c.data_source_id);
                const mapping = prodMapping[c.id];
                const test = testResults[c.id];
                return (
                  <tr key={c.id}>
                    <td style={{ fontFamily: "var(--font-m)" }}>{c.alias}</td>
                    <td>{source ? SOURCE_TYPE_LABEL[source.type] : "—"}</td>
                    <td style={{ fontFamily: "var(--font-m)", fontSize: 12 }}>
                      {sourceSummary(source)}
                      {c.kind === "warehouse" && (
                        c.data_source_id === project.warehouse_source_id ? (
                          <span style={{ marginLeft: 6 }}><Badge tone="accent">{t("medallion.connectionsLayers.connections.warehouseActive")}</Badge></span>
                        ) : !readOnly && (
                          <button
                            className="btn-ghost" style={{ marginLeft: 6, padding: "2px 7px", fontSize: 11 }}
                            onClick={() => handleSetWarehouse(c)}
                          >
                            {t("medallion.connectionsLayers.connections.setAsWarehouse")}
                          </button>
                        )
                      )}
                    </td>
                    <td style={{ fontFamily: "var(--font-m)", fontSize: 12 }}>
                      {!mapping || !mapping.has_prod_binding
                        ? <span style={{ color: "var(--text-muted)" }}>{t("medallion.connectionsLayers.connections.noProdEnv")}</span>
                        : mapping.target_source_id == null
                        ? <span style={{ color: "var(--text-muted)" }}>{t("medallion.connectionsLayers.connections.prodUnmapped")}</span>
                        : (
                          <>
                            {sourceSummary(sourceById.get(mapping.target_source_id))}
                            {!mapping.confirmed && <span style={{ marginLeft: 6 }}><Badge tone="accent">{t("medallion.connectionsLayers.connections.prodUnconfirmed")}</Badge></span>}
                          </>
                        )}
                    </td>
                    <td>
                      {test ? (
                        <span className="status" title={test.message}>
                          <StatusDot color={test.ok ? "#2f9e6e" : "#c53d3d"} />
                          {test.ok ? t("medallion.connectionsLayers.connections.reachable") : t("medallion.connectionsLayers.connections.unreachable")}
                        </span>
                      ) : (
                        <span style={{ color: "var(--text-muted)", fontSize: 12 }}>{t("medallion.connectionsLayers.connections.untested")}</span>
                      )}
                    </td>
                    {!readOnly && (
                      <td style={{ textAlign: "right", display: "flex", gap: 6, justifyContent: "flex-end" }}>
                        <button className="btn-ghost" style={{ padding: "6px 10px" }} disabled={testingId === c.id} onClick={() => handleTest(c)}>
                          {Icon.refresh()} {testingId === c.id ? t("sources.testing") : t("common.test")}
                        </button>
                        <button className="btn-icon" title={t("common.edit")} onClick={() => setEditingConnection(c)}>{Icon.edit()}</button>
                        <button className="btn-icon" title={t("common.delete")} onClick={() => handleDeleteConnection(c)}>{Icon.trash()}</button>
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card" style={{ padding: 16 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 12 }}>
          <div>
            <div className="field-label" style={{ marginBottom: 2 }}>{t("medallion.connectionsLayers.layers.title")}</div>
            <p className="page-desc" style={{ margin: 0, fontSize: 11.5 }}>{t("medallion.connectionsLayers.layers.caption")}</p>
          </div>
          {!readOnly && (
            <div style={{ display: "flex", gap: 8 }}>
              <Button className="inline" variant="ghost" onClick={() => setGroupModal({ mode: "create" })}>{Icon.folder()} {t("medallion.connectionsLayers.groups.newGroup")}</Button>
              <Button className="inline" onClick={() => setLayerDrawer({ mode: "create" })}>{Icon.plus()} {t("medallion.connectionsLayers.layers.newLayer")}</Button>
            </div>
          )}
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
          {sortedLayers.length === 0 && <div style={{ color: "var(--text-muted)", fontSize: 12.5, padding: "8px 4px" }}>{t("medallion.connectionsLayers.layers.empty")}</div>}
          {sections.map((section) => section.type === "layer" ? (
            <LayerRow
              key={section.layer.id} layer={section.layer} i={indexInSorted.get(section.layer.id)}
              connections={connections} canvasCountByLayer={canvasCountByLayer} layerGroups={sortedGroups}
              readOnly={readOnly} dragIndex={dragIndex} overIndex={overIndex} setDragIndex={setDragIndex} setOverIndex={setOverIndex}
              handleReorder={handleReorder} renamingId={renamingId} renameValue={renameValue} setRenameValue={setRenameValue}
              startRename={startRename} submitRename={submitRename} setRenamingId={setRenamingId}
              setLayerDrawer={setLayerDrawer} handleDeleteLayer={handleDeleteLayer} handleAssignGroup={handleAssignGroup}
              t={t}
            />
          ) : (
            <div key={`group-${section.group.id}`} style={{ border: "1px solid var(--border)", borderRadius: 8, marginBottom: 2 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "7px 8px", background: "var(--surface-muted, rgba(0,0,0,.02))" }}>
                <button
                  type="button" className="btn-icon" style={{ width: 20, height: 20 }}
                  onClick={() => setCollapsedGroups((prev) => { const next = new Set(prev); if (next.has(section.group.id)) next.delete(section.group.id); else next.add(section.group.id); return next; })}
                >
                  {collapsedGroups.has(section.group.id) ? Icon.chevronRight() : Icon.chevronDown()}
                </button>
                {Icon.folder()}
                <span style={{ fontWeight: 600, flex: 1 }}>{section.group.name}</span>
                <span style={{ fontSize: 11.5, color: "var(--text-muted)" }}>{t("medallion.connectionsLayers.layers.canvasCount", { count: section.layers.length })}</span>
                {!readOnly && (
                  <div style={{ display: "flex", gap: 4 }}>
                    <button className="btn-ghost" style={{ padding: "5px 8px", fontSize: 12 }} onClick={() => setGroupModal({ mode: "rename", group: section.group })}>{t("common.rename")}</button>
                    <button className="btn-icon" title={t("common.delete")} onClick={() => handleDeleteGroup(section.group)}>{Icon.trash()}</button>
                  </div>
                )}
              </div>
              {!collapsedGroups.has(section.group.id) && (
                <div style={{ display: "flex", flexDirection: "column", gap: 2, padding: "2px 4px 4px 20px" }}>
                  {section.layers.map((layer) => (
                    <LayerRow
                      key={layer.id} layer={layer} i={indexInSorted.get(layer.id)}
                      connections={connections} canvasCountByLayer={canvasCountByLayer} layerGroups={sortedGroups}
                      readOnly={readOnly} dragIndex={dragIndex} overIndex={overIndex} setDragIndex={setDragIndex} setOverIndex={setOverIndex}
                      handleReorder={handleReorder} renamingId={renamingId} renameValue={renameValue} setRenameValue={setRenameValue}
                      startRename={startRename} submitRename={submitRename} setRenamingId={setRenamingId}
                      setLayerDrawer={setLayerDrawer} handleDeleteLayer={handleDeleteLayer} handleAssignGroup={handleAssignGroup}
                      t={t}
                    />
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>

      {declareOpen && (
        <ConnectionDeclareDrawer
          project={project} sources={sources} existingAliases={connections.map((c) => c.alias)}
          onClose={() => setDeclareOpen(false)}
          onCreated={(c) => { setConnections((prev) => [...prev, c]); setDeclareOpen(false); }}
        />
      )}

      {editingConnection && (
        <ConnectionEditDrawer
          project={project} connection={editingConnection} sources={sources}
          existingAliases={connections.filter((c) => c.id !== editingConnection.id).map((c) => c.alias)}
          onClose={() => setEditingConnection(null)}
          onUpdated={(c) => { setConnections((prev) => prev.map((x) => (x.id === c.id ? c : x))); setEditingConnection(null); }}
        />
      )}

      {layerDrawer?.mode === "create" && (
        <LayerCreateDrawer
          project={project} connections={connections} sources={sourceById} layers={sortedLayers}
          onClose={() => setLayerDrawer(null)}
          onCreated={(l) => { setLayers((prev) => [...prev, l]); setLayerDrawer(null); }}
        />
      )}

      {layerDrawer?.mode === "target" && (
        <LayerTargetDrawer
          project={project} layer={layerDrawer.layer} connections={connections} sources={sourceById}
          onClose={() => setLayerDrawer(null)}
          onUpdated={(l) => { setLayers((prev) => prev.map((x) => (x.id === l.id ? l : x))); setLayerDrawer(null); }}
        />
      )}

      {groupModal?.mode === "create" && (
        <NewLayerGroupModal
          projectId={project.id} onClose={() => setGroupModal(null)}
          onCreated={(g) => { setLayerGroups((prev) => [...prev, g]); setGroupModal(null); }}
        />
      )}

      {groupModal?.mode === "rename" && (
        <RenameLayerGroupModal
          projectId={project.id} group={groupModal.group} onClose={() => setGroupModal(null)}
          onRenamed={(g) => { setLayerGroups((prev) => prev.map((x) => (x.id === g.id ? g : x))); setGroupModal(null); }}
        />
      )}
    </>
  );
}

function LayerRow({
  layer, i, connections, canvasCountByLayer, layerGroups, readOnly, dragIndex, overIndex, setDragIndex, setOverIndex,
  handleReorder, renamingId, renameValue, setRenameValue, startRename, submitRename, setRenamingId, setLayerDrawer,
  handleDeleteLayer, handleAssignGroup, t,
}) {
  const conn = connections.find((c) => c.id === layer.target_connection_id);
  const target = layer.target_prefix ? `S3 · ${layer.target_prefix}` : layer.target_schema;
  const canvasCount = canvasCountByLayer.get(layer.id) || 0;
  return (
    <div
      draggable={!readOnly}
      onDragStart={(e) => { setDragIndex(i); e.dataTransfer.effectAllowed = "move"; }}
      onDragOver={(e) => { if (dragIndex !== null && dragIndex !== i) { e.preventDefault(); setOverIndex(i); } }}
      onDragLeave={() => setOverIndex((prev) => (prev === i ? null : prev))}
      onDrop={(e) => { e.preventDefault(); if (dragIndex !== null && dragIndex !== i) handleReorder(dragIndex, i); setDragIndex(null); setOverIndex(null); }}
      onDragEnd={() => { setDragIndex(null); setOverIndex(null); }}
      style={{
        display: "flex", alignItems: "center", gap: 10, padding: "9px 6px",
        borderTop: overIndex === i ? "2px solid var(--ember)" : "2px solid transparent",
        opacity: dragIndex === i ? 0.5 : 1,
      }}
    >
      {!readOnly && <span style={{ cursor: "grab", color: "var(--text-muted)", fontSize: 13 }}>⋮⋮</span>}
      <span style={{ width: 9, height: 9, borderRadius: "50%", background: LAYER_COLOR[layer.role], flexShrink: 0 }} />
      {renamingId === layer.id ? (
        <input
          className="input" autoFocus value={renameValue} onChange={(e) => setRenameValue(e.target.value)}
          onBlur={() => submitRename(layer)}
          onKeyDown={(e) => { if (e.key === "Enter") submitRename(layer); if (e.key === "Escape") setRenamingId(null); }}
          style={{ width: 160 }}
        />
      ) : (
        <span style={{ fontWeight: 600, width: 160, flexShrink: 0 }}>{layer.name}</span>
      )}
      <Badge tone="neutral">{ROLE_LABEL[layer.role]}</Badge>
      <span style={{ fontFamily: "var(--font-m)", fontSize: 12, color: "var(--text-muted)", flex: 1 }}>
        {conn ? `${conn.alias} · ${target || "—"}` : "—"}
      </span>
      <span style={{ fontSize: 11.5, color: "var(--text-muted)", whiteSpace: "nowrap" }}>
        {t("medallion.connectionsLayers.layers.canvasCount", { count: canvasCount })}
      </span>
      {!readOnly && (
        <>
          <select
            className="input" style={{ fontSize: 12, padding: "4px 6px", width: 130 }}
            value={layer.group_id ?? ""} title={t("medallion.connectionsLayers.groups.assignLabel")}
            onChange={(e) => handleAssignGroup(layer, e.target.value === "" ? null : Number(e.target.value))}
          >
            <option value="">{t("medallion.connectionsLayers.groups.noGroup")}</option>
            {layerGroups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
          </select>
          <div style={{ display: "flex", gap: 4 }}>
            <button className="btn-ghost" style={{ padding: "5px 8px", fontSize: 12 }} onClick={() => startRename(layer)}>{t("common.rename")}</button>
            <button className="btn-ghost" style={{ padding: "5px 8px", fontSize: 12 }} onClick={() => setLayerDrawer({ mode: "target", layer })}>{t("medallion.connectionsLayers.layers.changeTarget")}</button>
            <button className="btn-icon" title={t("common.delete")} onClick={() => handleDeleteLayer(layer)}>{Icon.trash()}</button>
          </div>
        </>
      )}
    </div>
  );
}

function ConnectionDeclareDrawer({ project, sources, existingAliases, onClose, onCreated }) {
  const { t } = useTranslation();
  const [sourceId, setSourceId] = useState(sources[0]?.id ?? "");
  const [alias, setAlias] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const selectedSource = sources.find((s) => s.id === Number(sourceId));
  const kind = selectedSource ? SOURCE_TYPE_TO_KIND[selectedSource.type] : null;
  const aliasNormalized = alias.trim().toUpperCase();
  const canSave = selectedSource && aliasNormalized && !existingAliases.includes(aliasNormalized);

  const submit = async (e) => {
    e.preventDefault();
    if (!canSave) return;
    setBusy(true);
    setError("");
    try {
      const created = await medallionApi.createConnection(project.id, { alias: aliasNormalized, kind, data_source_id: selectedSource.id });
      onCreated(created);
    } catch (err) {
      setError(err.message || t("medallion.connectionsLayers.connections.declareFailed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Drawer title={t("medallion.connectionsLayers.connections.declareTitle")} description={t("medallion.connectionsLayers.connections.declareDescription")} onClose={onClose}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      <form onSubmit={submit}>
        <Field label={t("medallion.connectionsLayers.connections.sourceLabel")}>
          <select className="input" value={sourceId} onChange={(e) => setSourceId(e.target.value)}>
            {sources.map((s) => <option key={s.id} value={s.id}>{s.name} · {SOURCE_TYPE_LABEL[s.type]}</option>)}
          </select>
        </Field>
        <Field label={t("medallion.connectionsLayers.connections.aliasLabel")}>
          <Input value={alias} onChange={(e) => setAlias(e.target.value)} placeholder="ex. ORS_ORACLE" style={{ fontFamily: "var(--font-m)" }} />
        </Field>
        {aliasNormalized && existingAliases.includes(aliasNormalized) && (
          <p className="page-desc" style={{ margin: "-8px 0 14px", fontSize: 11.5, color: "var(--danger)" }}>{t("medallion.connectionsLayers.connections.aliasTaken")}</p>
        )}
        <div className="modal-actions">
          <Button type="submit" disabled={!canSave || busy}>{busy ? t("common.saving") : t("medallion.connectionsLayers.connections.declare")}</Button>
        </div>
      </form>
    </Drawer>
  );
}

function ConnectionEditDrawer({ project, connection, sources, existingAliases, onClose, onUpdated }) {
  const { t } = useTranslation();
  const [sourceId, setSourceId] = useState(connection.data_source_id);
  const [alias, setAlias] = useState(connection.alias);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // Le backend ne réévalue pas `kind` à partir de la source choisie (ProjectConnectionUpdate
  // n'a pas ce champ) — on ne propose donc que des sources dont le type dérive le même `kind`
  // que la connexion actuelle, pour ne jamais le rendre incohérent avec la cible réelle.
  const compatibleSources = sources.filter((s) => SOURCE_TYPE_TO_KIND[s.type] === connection.kind);
  const selectedSource = compatibleSources.find((s) => s.id === Number(sourceId));
  const aliasNormalized = alias.trim().toUpperCase();
  const canSave = selectedSource && aliasNormalized && !existingAliases.includes(aliasNormalized);

  const submit = async (e) => {
    e.preventDefault();
    if (!canSave) return;
    setBusy(true);
    setError("");
    try {
      const updated = await medallionApi.updateConnection(project.id, connection.id, { alias: aliasNormalized, data_source_id: selectedSource.id });
      onUpdated(updated);
    } catch (err) {
      setError(err.message || t("medallion.connectionsLayers.connections.editFailed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Drawer title={t("medallion.connectionsLayers.connections.editTitle")} description={t("medallion.connectionsLayers.connections.editDescription")} onClose={onClose}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      <form onSubmit={submit}>
        <Field label={t("medallion.connectionsLayers.connections.sourceLabel")}>
          <select className="input" value={sourceId} onChange={(e) => setSourceId(e.target.value)}>
            {compatibleSources.map((s) => <option key={s.id} value={s.id}>{s.name} · {SOURCE_TYPE_LABEL[s.type]}</option>)}
          </select>
        </Field>
        <Field label={t("medallion.connectionsLayers.connections.aliasLabel")}>
          <Input value={alias} onChange={(e) => setAlias(e.target.value)} style={{ fontFamily: "var(--font-m)" }} />
        </Field>
        {aliasNormalized && existingAliases.includes(aliasNormalized) && (
          <p className="page-desc" style={{ margin: "-8px 0 14px", fontSize: 11.5, color: "var(--danger)" }}>{t("medallion.connectionsLayers.connections.aliasTaken")}</p>
        )}
        <div className="modal-actions">
          <Button type="submit" disabled={!canSave || busy}>{busy ? t("common.saving") : t("common.save")}</Button>
        </div>
      </form>
    </Drawer>
  );
}

function targetOptionsFor(connections, sources, role) {
  return connections.map((c) => {
    const isObjectStore = c.kind === "object_store";
    const disabled = isObjectStore ? role !== "bronze" : c.kind !== "warehouse";
    const source = sources.get(c.data_source_id);
    const label = `${c.alias} · ${source ? SOURCE_TYPE_LABEL[source.type] : c.kind}`;
    return { id: c.id, kind: c.kind, disabled, label };
  });
}

function LayerCreateDrawer({ project, connections, sources, layers, onClose, onCreated }) {
  const { t } = useTranslation();
  const [name, setName] = useState("");
  const [role, setRole] = useState("bronze");
  const [connectionId, setConnectionId] = useState("");
  const [target, setTarget] = useState("");
  const [position, setPosition] = useState(layers.length);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const options = useMemo(() => targetOptionsFor(connections, sources, role), [connections, sources, role]);
  const selectedConn = connections.find((c) => c.id === Number(connectionId));
  const wantsS3 = selectedConn?.kind === "object_store";
  const canSave = name.trim() && selectedConn && target.trim();

  const positionOptions = [
    { value: 0, label: layers.length ? t("medallion.connectionsLayers.layers.positionBefore", { name: layers[0].name }) : t("medallion.connectionsLayers.layers.positionOnly") },
    ...layers.slice(0, -1).map((l, i) => ({ value: i + 1, label: t("medallion.connectionsLayers.layers.positionBetween", { before: l.name, after: layers[i + 1].name }) })),
    ...(layers.length ? [{ value: layers.length, label: t("medallion.connectionsLayers.layers.positionAfter", { name: layers[layers.length - 1].name }) }] : []),
  ];

  const submit = async (e) => {
    e.preventDefault();
    if (!canSave) return;
    setBusy(true);
    setError("");
    try {
      const payload = {
        name: name.trim(), role, target_connection_id: selectedConn.id, position: Number(position),
        target_schema: wantsS3 ? null : target.trim(),
        target_prefix: wantsS3 ? target.trim() : null,
      };
      const created = await medallionApi.createLayer(project.id, payload);
      onCreated(created);
    } catch (err) {
      setError(err.message || t("medallion.connectionsLayers.layers.createFailed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Drawer title={t("medallion.connectionsLayers.layers.createTitle")} onClose={onClose}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      <form onSubmit={submit}>
        <Field label={t("medallion.connectionsLayers.layers.nameLabel")}>
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="ex. ORS Staging" />
        </Field>
        <Field label={t("medallion.connectionsLayers.layers.roleLabel")}>
          <div className="seg">
            {["bronze", "silver", "gold"].map((r) => (
              <button key={r} type="button" className={"seg-opt" + (role === r ? " selected" : "")} onClick={() => { setRole(r); setConnectionId(""); setTarget(""); }}>
                <div className="seg-role">{ROLE_LABEL[r]}</div>
              </button>
            ))}
          </div>
        </Field>
        <Field label={t("medallion.connectionsLayers.layers.targetConnectionLabel")}>
          <select className="input" value={connectionId} onChange={(e) => { setConnectionId(e.target.value); setTarget(""); }}>
            <option value="" disabled>{t("medallion.connectionsLayers.layers.targetConnectionPlaceholder")}</option>
            {options.map((o) => <option key={o.id} value={o.id} disabled={o.disabled}>{o.label}</option>)}
          </select>
          <p className="page-desc" style={{ margin: "6px 0 0", fontSize: 11.5 }}>{t("medallion.connectionsLayers.layers.s3BronzeOnlyHint")}</p>
        </Field>
        {selectedConn && (
          <Field label={wantsS3 ? t("medallion.connectionsLayers.layers.prefixLabel") : t("medallion.connectionsLayers.layers.schemaLabel")}>
            <Input value={target} onChange={(e) => setTarget(e.target.value)} placeholder={wantsS3 ? "projet/raw/" : "dp_projet_staging"} style={{ fontFamily: "var(--font-m)" }} />
          </Field>
        )}
        {layers.length > 0 && (
          <Field label={t("medallion.connectionsLayers.layers.positionLabel")}>
            <select className="input" value={position} onChange={(e) => setPosition(e.target.value)}>
              {positionOptions.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </Field>
        )}
        <div className="modal-actions">
          <Button type="submit" disabled={!canSave || busy}>{busy ? t("common.saving") : t("medallion.connectionsLayers.layers.create")}</Button>
        </div>
      </form>
    </Drawer>
  );
}

function LayerTargetDrawer({ project, layer, connections, sources, onClose, onUpdated }) {
  const { t } = useTranslation();
  const [connectionId, setConnectionId] = useState(layer.target_connection_id);
  const [target, setTarget] = useState(layer.target_schema || layer.target_prefix || "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const options = useMemo(() => targetOptionsFor(connections, sources, layer.role), [connections, sources, layer.role]);
  const selectedConn = connections.find((c) => c.id === Number(connectionId));
  const wantsS3 = selectedConn?.kind === "object_store";
  const canSave = selectedConn && target.trim();

  const attempt = async (confirm) => {
    setBusy(true);
    setError("");
    try {
      const payload = {
        target_connection_id: selectedConn.id,
        target_schema: wantsS3 ? null : target.trim(),
        target_prefix: wantsS3 ? target.trim() : null,
        confirm,
      };
      const updated = await medallionApi.retargetLayer(project.id, layer.id, payload);
      onUpdated(updated);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.detail?.has_physical_tables) {
        if (window.confirm(err.detail.message || t("medallion.connectionsLayers.layers.retargetConfirm"))) attempt(true);
        else setBusy(false);
        return;
      }
      setError(err.message || t("medallion.connectionsLayers.layers.retargetFailed"));
      setBusy(false);
    }
  };

  const submit = (e) => { e.preventDefault(); if (canSave) attempt(false); };

  return (
    <Drawer title={t("medallion.connectionsLayers.layers.targetTitle", { name: layer.name })} onClose={onClose}>
      {error && <div className="error-banner">{Icon.warn()}<span>{error}</span></div>}
      <form onSubmit={submit}>
        <Field label={t("medallion.connectionsLayers.layers.targetConnectionLabel")}>
          <select className="input" value={connectionId} onChange={(e) => { setConnectionId(e.target.value); setTarget(""); }}>
            {options.map((o) => <option key={o.id} value={o.id} disabled={o.disabled}>{o.label}</option>)}
          </select>
          <p className="page-desc" style={{ margin: "6px 0 0", fontSize: 11.5 }}>{t("medallion.connectionsLayers.layers.s3BronzeOnlyHint")}</p>
        </Field>
        <Field label={wantsS3 ? t("medallion.connectionsLayers.layers.prefixLabel") : t("medallion.connectionsLayers.layers.schemaLabel")}>
          <Input value={target} onChange={(e) => setTarget(e.target.value)} style={{ fontFamily: "var(--font-m)" }} />
        </Field>
        <div className="modal-actions">
          <Button type="submit" disabled={!canSave || busy}>{busy ? t("common.saving") : t("common.save")}</Button>
        </div>
      </form>
    </Drawer>
  );
}
