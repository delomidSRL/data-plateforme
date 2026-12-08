import { apiDownload, apiFetch } from "./client.js";

const base = "/api/medallion/projects";

export const listProjects = () => apiFetch(`${base}/`);
export const createProject = (payload) => apiFetch(`${base}/`, { method: "POST", body: payload });
// Portability — move a whole project (every dataset's SQL/lineage, its structuration
// contracts, and only the custom dq-flags/macros it references) to another deployment of
// this same platform. Never the data itself — see importProject's own bronze_hints re-upload
// step, driven client-side via api/imports.js's createImport, same as the normal import flow.
export const exportProject = (pid) => apiDownload(`${base}/${pid}/export`);
export const importProject = (payload) => apiFetch(`${base}/import`, { method: "POST", body: payload });
// Flow-copy — JSON (not a blob download like exportProject), scoped to a manually-checked
// subset of datasets, fed straight into either ImportProjectWizard (new project) or
// copyFlowIntoProject (existing project) rather than saved to disk.
export const getDatasetsFlow = (pid, datasetIds) => apiFetch(`${base}/${pid}/datasets/flow?ids=${datasetIds.join(",")}`);
export const exportFlowBundle = (pid, datasetIds) => apiFetch(`${base}/${pid}/export?dataset_ids=${datasetIds.join(",")}`);
// Module 21 étape 10 — le corps n'est plus le bundle nu : `connectionMapping` (alias ->
// data_source_id sur CE déploiement, un par bundle.connections absent du projet cible) et
// `targetLayerId` (forcer l'attache à une couche du projet cible plutôt qu'à celle déclarée
// par le bundle — "copier un canvas vers une autre couche", voir CopyCanvasModal.jsx) sont les
// deux seuls ajouts — voir schemas/project_portability.py's FlowImportCommit.
export const copyFlowIntoProject = (targetPid, bundle, connectionMapping = {}, targetLayerId = null) =>
  apiFetch(`${base}/${targetPid}/import-flow`, { method: "POST", body: { bundle, connection_mapping: connectionMapping, target_layer_id: targetLayerId } });
// Flow-copy — resolves a 409 collision (err.detail.conflicts, see
// project_portability._check_name_collisions/_check_cross_project_table_collisions) in-place:
// renames one conflicting dataset inside the not-yet-committed bundle and returns the updated
// bundle, ready to resubmit to copyFlowIntoProject/importProject.
export const renameBundleDataset = (bundle, layer, oldName, newName) =>
  apiFetch(`${base}/bundle/rename-dataset`, { method: "POST", body: { bundle, layer, old_name: oldName, new_name: newName } });
export const getProject = (pid) => apiFetch(`${base}/${pid}`);
export const updateProject = (pid, payload) => apiFetch(`${base}/${pid}`, { method: "PUT", body: payload });
export const deleteProject = (pid) => apiFetch(`${base}/${pid}`, { method: "DELETE" });
// Module 15 — the only write path for a project's folder_id; PUT /projects/{pid} ignores it.
export const moveProjectFolder = (pid, folderId) => apiFetch(`${base}/${pid}/folder`, { method: "PATCH", body: { folder_id: folderId } });

export const listDatasets = (pid) => apiFetch(`${base}/${pid}/datasets`);
export const createDataset = (pid, payload) => apiFetch(`${base}/${pid}/datasets`, { method: "POST", body: payload });
// UX ask — the same payload/typed choice the standalone Imports wizard offers, applied to a
// CSV/Excel file already sitting in an S3/MinIO bucket, browsed from the bronze dataset picker
// right here instead of uploading a local file. Returns a FileImportOut, same shape the
// Imports page itself works with (status="awaiting_validation" needs SchemaValidationModal,
// same as there; payload mode is already imported).
export const importFromObjectStore = (pid, payload) => apiFetch(`${base}/${pid}/import-from-object-store`, { method: "POST", body: payload });
// Scratch analysis only (no FileImport row) — mirrors imports.getColumns for a file already
// sitting in a bucket, used for the source_pk composite-key candidate list.
export const getObjectStoreColumns = (pid, payload) => apiFetch(`${base}/${pid}/import-from-object-store/columns`, { method: "POST", body: payload });
export const updateDataset = (pid, did, payload) => apiFetch(`${base}/${pid}/datasets/${did}`, { method: "PUT", body: payload });
export const deleteDataset = (pid, did) => apiFetch(`${base}/${pid}/datasets/${did}`, { method: "DELETE" });
export const getDatasetColumns = (pid, did) => apiFetch(`${base}/${pid}/datasets/${did}/columns`);
// Module 10 — bounded, read-only sample of a dataset's real table (or its upstream source
// when `source: true`, used for bronze-not-materialized and origin nodes).
export const getDatasetPreview = (pid, did, { limit = 50, offset = 0, source = false } = {}) => {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (source) params.set("source", "true");
  return apiFetch(`${base}/${pid}/datasets/${did}/preview?${params.toString()}`);
};
// Module 11 extension — stream a whole gold table as CSV (returns a Blob), and the recent
// export journal for a project.
export const exportDatasetCsv = (pid, did) => apiDownload(`${base}/${pid}/datasets/${did}/export.csv`);
export const listProjectExports = (pid, limit = 20) => apiFetch(`${base}/${pid}/exports?limit=${limit}`);

export const previewProject = (pid) => apiFetch(`${base}/${pid}/preview`, { method: "POST" });
// UX ask — dataset editor's "Valider la syntaxe": checks ad-hoc dbt SQL (ref()/source() +
// a real EXPLAIN) without saving anything.
export const validateSql = (pid, sql) => apiFetch(`${base}/${pid}/validate-sql`, { method: "POST", body: { sql } });
// Module 19 §7.3 — confirmImpact acknowledges the "Revue des changements de code" preview
// (GET workspace/impact) when the build's own 409 surfaced one.
export const buildProject = (pid, confirmImpact = false) => apiFetch(`${base}/${pid}/build`, { method: "POST", body: { confirm_impact: confirmImpact } });
// Module 20 — env switcher: same build, targeted at a specific binding (env: "dev"|"prod")
// instead of always home.
export const buildBinding = (pid, env, confirmImpact = false) => apiFetch(`${base}/${pid}/bindings/${env}/build`, { method: "POST", body: { confirm_impact: confirmImpact } });
// Onglet Code — "Créer le projet sur le disque" : amorce le dossier dbt + le DAG d'un projet
// jamais physiquement déployé, même si le code a des erreurs de parse.
export const buildProjectForce = (pid) => apiFetch(`${base}/${pid}/build-force`, { method: "POST" });
// Onglet Code — "Forcer (sans vérification)" : même chose, en ignorant aussi les conflits en
// attente (un fichier en conflit garde sa version actuelle, rien n'est écrasé).
export const buildProjectForceRaw = (pid) => apiFetch(`${base}/${pid}/build-force-raw`, { method: "POST" });
export const getWorkspaceImpact = (pid) => apiFetch(`${base}/${pid}/workspace/impact`);
export const getFileAudit = (pid, path) => apiFetch(`${base}/${pid}/workspace/file/audit?path=${encodeURIComponent(path)}`);
export const getDeployStatus = (pid) => apiFetch(`${base}/${pid}/deploy-status`);
export const runProject = (pid, payload = {}) => apiFetch(`${base}/${pid}/run`, { method: "POST", body: payload });
// Module 20 — env switcher: same trigger, targeted at a specific binding.
export const runBinding = (pid, env, payload = {}) => apiFetch(`${base}/${pid}/bindings/${env}/run`, { method: "POST", body: payload });
export const pauseProject = (pid) => apiFetch(`${base}/${pid}/pause`, { method: "POST" });
export const unpauseProject = (pid) => apiFetch(`${base}/${pid}/unpause`, { method: "POST" });

export const getLineage = (pid) => apiFetch(`${base}/${pid}/lineage`);
// Module 20 — env switcher: same lineage, with each node's stats resolved against a specific
// binding instead of the dataset's own (home-only) last_row_count/last_test_status columns.
// `env` omitted keeps today's exact response untouched.
export const getLineageForEnv = (pid, env) => apiFetch(`${base}/${pid}/lineage${env ? `?env=${env}` : ""}`);
export const listRuns = (pid) => apiFetch(`${base}/${pid}/runs`);
export const listRunsForEnv = (pid, env) => apiFetch(`${base}/${pid}/runs${env ? `?env=${env}` : ""}`);
export const getRun = (pid, runId) => apiFetch(`${base}/${pid}/runs/${runId}`);
// Bouton RUN du canvas — `stage` ("unpacked"|"typed") cible une étape de structuration
// synthétique du bronze `did` ; omis, `did` est le vrai dataset à construire.
export const runDatasetNode = (pid, did, stage) => apiFetch(`${base}/${pid}/datasets/${did}/run`, { method: "POST", body: { stage: stage || null } });
export const runDatasetNodeForBinding = (pid, env, did, stage) => apiFetch(`${base}/${pid}/bindings/${env}/datasets/${did}/run`, { method: "POST", body: { stage: stage || null } });
export const getRunNodeStatus = (pid, runId) => apiFetch(`${base}/${pid}/runs/${runId}/node-status`);
export const getDatasetRunHistory = (pid, did, stage) => apiFetch(`${base}/${pid}/datasets/${did}/run-history${stage ? `?stage=${stage}` : ""}`);
// Sélection multiple sur le canvas ("Lancer la sélection") — items: [{dataset_id, stage}, ...].
export const runSelection = (pid, items) => apiFetch(`${base}/${pid}/run-selection`, { method: "POST", body: { items } });
export const runSelectionForBinding = (pid, env, items) => apiFetch(`${base}/${pid}/bindings/${env}/run-selection`, { method: "POST", body: { items } });
// Popup de pré-lancement — mêmes items que runSelection, mais [] = tout le projet (run
// complet/schedule), pas une erreur ; renvoie les sources bronze dont ce run dépend.
export const getRunPreflight = (pid, items = []) => apiFetch(`${base}/${pid}/run-preflight`, { method: "POST", body: { items } });

export const listVersions = (pid) => apiFetch(`${base}/${pid}/versions`);
export const getVersion = (pid, vid) => apiFetch(`${base}/${pid}/versions/${vid}`);
export const getVersionDiff = (pid, vid, against = "active") => apiFetch(`${base}/${pid}/versions/${vid}/diff?against=${against}`);
export const restoreVersion = (pid, vid) => apiFetch(`${base}/${pid}/versions/${vid}/restore`, { method: "POST", body: { confirm: true } });

// Module 11 — publish a gold dataset into Superset.
export const publishDataset = (pid, did, payload = {}) => apiFetch(`${base}/${pid}/datasets/${did}/publish`, { method: "POST", body: payload });
export const getDatasetPublication = (pid, did) => apiFetch(`${base}/${pid}/datasets/${did}/publication`);
export const unpublishDataset = (pid, did) => apiFetch(`${base}/${pid}/datasets/${did}/publication`, { method: "DELETE" });
export const listPublications = (pid) => apiFetch(`${base}/${pid}/publications`);

// Module 12 — indicator suggestion (Mistral + heuristic fallback) & dashboard generation.
export const suggestIndicators = (pid, did, context) => apiFetch(`${base}/${pid}/datasets/${did}/suggest-indicators${context ? `?context=${encodeURIComponent(context)}` : ""}`, { method: "POST" });
export const generateDashboard = (pid, did, payload) => apiFetch(`${base}/${pid}/datasets/${did}/generate-dashboard`, { method: "POST", body: payload });
export const regenerateDashboard = (pid, did) => apiFetch(`${base}/${pid}/datasets/${did}/regenerate-dashboard`, { method: "POST" });
export const getDashboardStatus = (pid, did) => apiFetch(`${base}/${pid}/datasets/${did}/dashboard`);
export const deleteDashboard = (pid, did) => apiFetch(`${base}/${pid}/datasets/${did}/dashboard`, { method: "DELETE" });
export const listDashboards = (pid) => apiFetch(`${base}/${pid}/dashboards`);

// Module 19 étape 1 — persisted dbt workspace, read-only explorer (Code tab).
export const getWorkspaceTree = (pid) => apiFetch(`${base}/${pid}/workspace/tree`);
export const getWorkspaceFile = (pid, path) => apiFetch(`${base}/${pid}/workspace/file?path=${encodeURIComponent(path)}`);
export const getWorkspaceFileDiff = (pid, path, against = "base") => apiFetch(`${base}/${pid}/workspace/file/diff?path=${encodeURIComponent(path)}&against=${against}`);
// Module 19 étape 2 — writes. `apiFetch` throws on a non-2xx response with `.status` and
// `.detail` set from the JSON body (see api/client.js) — callers switch on `err.status` for
// 409 (stale version / confirmation needed) and 422 (jinja guard violations).
export const putWorkspaceFile = (pid, path, content, ifVersion) => apiFetch(`${base}/${pid}/workspace/file`, { method: "PUT", body: { path, content, if_version: ifVersion } });
export const createWorkspaceFile = (pid, path, content = "") => apiFetch(`${base}/${pid}/workspace/file`, { method: "POST", body: { path, content } });
export const moveWorkspaceFile = (pid, fromPath, toPath, ifVersion) => apiFetch(`${base}/${pid}/workspace/file/move`, { method: "POST", body: { from_path: fromPath, to_path: toPath, if_version: ifVersion } });
export const deleteWorkspaceFile = (pid, path, ifVersion, confirm = false) => apiFetch(`${base}/${pid}/workspace/file`, { method: "DELETE", body: { path, if_version: ifVersion, confirm } });
export const getModifiedFiles = (pid) => apiFetch(`${base}/${pid}/workspace/modified-files`);

// Module 19 étape 3 — fusion à trois voies ("À arbitrer").
export const getConflicts = (pid) => apiFetch(`${base}/${pid}/workspace/conflicts`);
export const getConflict = (pid, cid) => apiFetch(`${base}/${pid}/workspace/conflicts/${cid}`);
export const acceptConflict = (pid, cid) => apiFetch(`${base}/${pid}/workspace/conflicts/${cid}/accept`, { method: "POST" });
export const resolveConflict = (pid, cid, content) => apiFetch(`${base}/${pid}/workspace/conflicts/${cid}/resolve`, { method: "POST", body: { content } });
export const discardConflict = (pid, cid) => apiFetch(`${base}/${pid}/workspace/conflicts/${cid}/discard`, { method: "POST" });

// Module 19 étape 4 — compiler & exécuter en dev.
export const compileWorkspace = (pid, select) => apiFetch(`${base}/${pid}/workspace/compile`, { method: "POST", body: { select } });
export const runDev = (pid, select) => apiFetch(`${base}/${pid}/workspace/run-dev`, { method: "POST", body: { select } });

// Module 9 — admin, read-only supervision across every engineer's projects.
const adminBase = "/api/medallion/admin";
export const getAdminOverview = () => apiFetch(`${adminBase}/overview`);
export const getAdminProjectDetail = (pid) => apiFetch(`${adminBase}/projects/${pid}`);

// Module 21 étape 2/3 — flux modulaires (CRUD flux/nœuds/arêtes/paramètres).
export const listFlows = (pid, { layer_id, scope } = {}) => {
  const params = new URLSearchParams();
  if (layer_id != null) params.set("layer_id", layer_id);
  if (scope) params.set("scope", scope);
  const qs = params.toString();
  return apiFetch(`${base}/${pid}/flows${qs ? `?${qs}` : ""}`);
};
export const createFlow = (pid, payload) => apiFetch(`${base}/${pid}/flows`, { method: "POST", body: payload });
// Pas de suffixe /graph malgré le libellé du spec — c'est la vraie route Étape 2.
export const getFlowGraph = (pid, flowId) => apiFetch(`${base}/${pid}/flows/${flowId}`);
export const updateFlow = (pid, flowId, payload) => apiFetch(`${base}/${pid}/flows/${flowId}`, { method: "PATCH", body: payload });
export const deleteFlow = (pid, flowId) => apiFetch(`${base}/${pid}/flows/${flowId}`, { method: "DELETE" });
export const validateFlow = (pid, flowId) => apiFetch(`${base}/${pid}/flows/${flowId}/validate`, { method: "POST" });
export const duplicateFlow = (pid, flowId) => apiFetch(`${base}/${pid}/flows/${flowId}/duplicate`, { method: "POST" });
export const createFlowNode = (pid, flowId, payload) => apiFetch(`${base}/${pid}/flows/${flowId}/nodes`, { method: "POST", body: payload });
export const updateFlowNode = (pid, flowId, nodeId, payload) => apiFetch(`${base}/${pid}/flows/${flowId}/nodes/${nodeId}`, { method: "PATCH", body: payload });
export const deleteFlowNode = (pid, flowId, nodeId) => apiFetch(`${base}/${pid}/flows/${flowId}/nodes/${nodeId}`, { method: "DELETE" });
export const detachFlowNode = (pid, flowId, nodeId) => apiFetch(`${base}/${pid}/flows/${flowId}/nodes/${nodeId}/detach`, { method: "POST" });
export const createFlowEdge = (pid, flowId, payload) => apiFetch(`${base}/${pid}/flows/${flowId}/edges`, { method: "POST", body: payload });
export const deleteFlowEdge = (pid, flowId, edgeId) => apiFetch(`${base}/${pid}/flows/${flowId}/edges/${edgeId}`, { method: "DELETE" });
export const listFlowParams = (pid, flowId) => apiFetch(`${base}/${pid}/flows/${flowId}/params`);
export const createFlowParam = (pid, flowId, payload) => apiFetch(`${base}/${pid}/flows/${flowId}/params`, { method: "POST", body: payload });
export const updateFlowParam = (pid, flowId, paramId, payload) => apiFetch(`${base}/${pid}/flows/${flowId}/params/${paramId}`, { method: "PATCH", body: payload });
export const deleteFlowParam = (pid, flowId, paramId) => apiFetch(`${base}/${pid}/flows/${flowId}/params/${paramId}`, { method: "DELETE" });
export const moveDatasetToCanvas = (pid, flowId, did, x = 0, y = 0) => apiFetch(`${base}/${pid}/flows/${flowId}/datasets/${did}/move?x=${x}&y=${y}`, { method: "POST" });
// Module 21 étape 4 §12 — "Exécuter ce flux" : run borné à la fermeture des datasets de ce flux
// (voir run_scope.compute_flow_scope côté backend), même binding home que les autres boutons RUN.
export const runFlow = (pid, flowId) => apiFetch(`${base}/${pid}/flows/${flowId}/run`, { method: "POST" });

// Module 21 extension — sous-dossiers de l'explorateur de flux (purement visuels, voir
// backend/app/services/flow_folders.py).
export const listFolders = (pid, layer_id) => apiFetch(`${base}/${pid}/folders${layer_id != null ? `?layer_id=${layer_id}` : ""}`);
export const createFolder = (pid, payload) => apiFetch(`${base}/${pid}/folders`, { method: "POST", body: payload });
export const updateFolder = (pid, folderId, payload) => apiFetch(`${base}/${pid}/folders/${folderId}`, { method: "PATCH", body: payload });
export const moveFolder = (pid, folderId, payload) => apiFetch(`${base}/${pid}/folders/${folderId}/move`, { method: "POST", body: payload });
export const deleteFolder = (pid, folderId) => apiFetch(`${base}/${pid}/folders/${folderId}`, { method: "DELETE" });
export const runFolder = (pid, folderId) => apiFetch(`${base}/${pid}/folders/${folderId}/run`, { method: "POST" });

// Extension M21 — resynchronise les arêtes de tous les canvas enfants d'un projet depuis la
// vraie lignée (voir flow_crud.sync_lineage_edges_for_flow côté backend).
export const syncLineageEdges = (pid) => apiFetch(`${base}/${pid}/sync-lineage-edges`, { method: "POST" });

// Module 21 étape 2/3 — couches projet (project_layers).
export const listLayers = (pid) => apiFetch(`${base}/${pid}/layers`);
export const createLayer = (pid, payload) => apiFetch(`${base}/${pid}/layers`, { method: "POST", body: payload });
export const renameLayer = (pid, layerId, name) => apiFetch(`${base}/${pid}/layers/${layerId}`, { method: "PATCH", body: { name } });
export const reorderLayers = (pid, layers) => apiFetch(`${base}/${pid}/layers/reorder`, { method: "PATCH", body: { layers } });
export const retargetLayer = (pid, layerId, payload) => apiFetch(`${base}/${pid}/layers/${layerId}/target`, { method: "PATCH", body: payload });
export const deleteLayer = (pid, layerId) => apiFetch(`${base}/${pid}/layers/${layerId}`, { method: "DELETE" });

// Extension M21 — groupes de couches (regroupement purement visuel de plusieurs project_layers,
// voir backend/app/services/layer_groups.py). assignLayerToGroup(pid, layerId, null) dégroupe.
export const listLayerGroups = (pid) => apiFetch(`${base}/${pid}/layer-groups`);
export const createLayerGroup = (pid, payload) => apiFetch(`${base}/${pid}/layer-groups`, { method: "POST", body: payload });
export const updateLayerGroup = (pid, groupId, payload) => apiFetch(`${base}/${pid}/layer-groups/${groupId}`, { method: "PATCH", body: payload });
export const deleteLayerGroup = (pid, groupId) => apiFetch(`${base}/${pid}/layer-groups/${groupId}`, { method: "DELETE" });
export const assignLayerToGroup = (pid, layerId, groupId) => apiFetch(`${base}/${pid}/layers/${layerId}/group`, { method: "PATCH", body: { group_id: groupId } });

// Module 21 étape 2/3 — connexions projet (project_connections).
export const listConnections = (pid) => apiFetch(`${base}/${pid}/connections`);
export const createConnection = (pid, payload) => apiFetch(`${base}/${pid}/connections`, { method: "POST", body: payload });
export const updateConnection = (pid, cid, payload) => apiFetch(`${base}/${pid}/connections/${cid}`, { method: "PATCH", body: payload });
export const deleteConnection = (pid, cid) => apiFetch(`${base}/${pid}/connections/${cid}`, { method: "DELETE" });
export const testConnection = (pid, cid) => apiFetch(`${base}/${pid}/connections/${cid}/test`, { method: "POST" });
export const getConnectionProdMapping = (pid, cid) => apiFetch(`${base}/${pid}/connections/${cid}/prod-mapping`);

// Module 21 étape 6 — domaines et orchestration inter-projets (medallion_domains.py).
const domainsBase = "/api/medallion/domains";

export const listDomains = () => apiFetch(`${domainsBase}/`);
export const createDomain = (payload) => apiFetch(`${domainsBase}/`, { method: "POST", body: payload });
export const getDomain = (did) => apiFetch(`${domainsBase}/${did}`);
export const updateDomain = (did, payload) => apiFetch(`${domainsBase}/${did}`, { method: "PATCH", body: payload });
export const deleteDomain = (did) => apiFetch(`${domainsBase}/${did}`, { method: "DELETE" });

export const listDomainProjects = (did) => apiFetch(`${domainsBase}/${did}/projects`);
export const attachProjectToDomain = (did, projectId) => apiFetch(`${domainsBase}/${did}/projects`, { method: "POST", body: { project_id: projectId } });
export const detachProjectFromDomain = (did, pid) => apiFetch(`${domainsBase}/${did}/projects/${pid}`, { method: "DELETE" });

export const getDomainFlow = (did) => apiFetch(`${domainsBase}/${did}/flow`);
export const createDomainNode = (did, payload) => apiFetch(`${domainsBase}/${did}/flow/nodes`, { method: "POST", body: payload });
export const deleteDomainNode = (did, nodeId) => apiFetch(`${domainsBase}/${did}/flow/nodes/${nodeId}`, { method: "DELETE" });
export const createDomainEdge = (did, payload) => apiFetch(`${domainsBase}/${did}/flow/edges`, { method: "POST", body: payload });
export const deleteDomainEdge = (did, edgeId) => apiFetch(`${domainsBase}/${did}/flow/edges/${edgeId}`, { method: "DELETE" });

export const runDomain = (did, environment) => apiFetch(`${domainsBase}/${did}/run`, { method: "POST", body: environment ? { environment } : {} });
export const listDomainRuns = (did) => apiFetch(`${domainsBase}/${did}/runs`);
export const getDomainRun = (did, runId) => apiFetch(`${domainsBase}/${did}/runs/${runId}`);
// Module 21 étape 8 — reprise au nœud en échec.
export const resumeDomainRun = (did, runId) => apiFetch(`${domainsBase}/${did}/runs/${runId}/resume`, { method: "POST" });
