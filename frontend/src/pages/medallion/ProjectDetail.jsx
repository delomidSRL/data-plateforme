import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import * as medallionApi from "../../api/medallion.js";
import * as sourcesApi from "../../api/sources.js";
import * as qualityApi from "../../api/quality.js";
import * as serversApi from "../../api/servers.js";
import * as promotionApi from "../../api/promotion.js";
import { useToast } from "../../context/ToastContext.jsx";
import { saveBlob } from "../../utils/download.js";
import { Badge } from "../../components/ui/Badge.jsx";
import { Button } from "../../components/ui/Button.jsx";
import { Input } from "../../components/ui/Input.jsx";
import { Icon } from "../../components/icons.jsx";
import LineageCanvas from "./LineageCanvas.jsx";
import ThreeColumnView from "./ThreeColumnView.jsx";
import DatasetPanel from "./DatasetPanel.jsx";
import OriginPanel from "./OriginPanel.jsx";
import StructurationPopup from "./StructurationPopup.jsx";
import SilverPreviewPopup from "./SilverPreviewPopup.jsx";
import PromotionDrawer from "./PromotionDrawer.jsx";
import RunsTab from "./RunsTab.jsx";
import BuildImpactModal from "./BuildImpactModal.jsx";
import QualityTab from "./QualityTab.jsx";
import VersionsTab from "./VersionsTab.jsx";
import AgentTab from "./AgentTab.jsx";
import ConnectionsLayersTab from "./ConnectionsLayersTab.jsx";
// Module 19 — lazy: Monaco (~4 MB) must never land in the app's main bundle for users who
// never open the Code tab (§1 "chargement local des workers", not "chargé au démarrage").
const CodeTab = lazy(() => import("./CodeTab.jsx"));
import ScheduleField, { describeSchedule, isValidSchedule } from "./ScheduleField.jsx";
import ImportWizardDrawer from "../imports/ImportWizardDrawer.jsx";
import SchemaValidationModal from "../imports/SchemaValidationModal.jsx";
import BulkImportWizard from "./BulkImportWizard.jsx";
import RunPreflightModal from "./RunPreflightModal.jsx";
import FlowCopyConfirmModal from "./FlowCopyConfirmModal.jsx";
import FlowWorkspace from "./flowWorkspace/FlowWorkspace.jsx";

const STATUS_TONE = { draft: "neutral", built: "accent", deployed: "accent", paused: "neutral", error: "neutral" };

export default function ProjectDetail({ readOnly = false }) {
  const { t } = useTranslation();
  const { id, flowId: deepLinkFlowId } = useParams();
  // Module 21 étape 3 — ?node= pilote le centrage du canvas dans FlowWorkspace (lien profond,
  // palette Ctrl+K à venir) ; 2e usage de useSearchParams dans toute l'app, 1er pour de l'état UI.
  const [searchParams] = useSearchParams();
  const deepLinkNodeId = searchParams.get("node");
  const navigate = useNavigate();
  const showToast = useToast();

  const STATUS_LABEL = t("medallion.status", { returnObjects: true });
  const BUILD_STEPS = t("medallion.buildSteps", { returnObjects: true });

  const [project, setProject] = useState(null);
  const [owner, setOwner] = useState(null); // Module 9 — only set in readOnly (admin) mode
  const [datasets, setDatasets] = useState([]);
  const [lineage, setLineage] = useState({ nodes: [], edges: [] });
  const [sources, setSources] = useState([]);
  const [quality, setQuality] = useState({ datasets: [] });
  const [openAlerts, setOpenAlerts] = useState([]);
  const [publications, setPublications] = useState([]); // Module 11 — "Publié" badges on gold nodes
  const [dashboards, setDashboards] = useState([]); // Module 12 — "Dashboard" badges on gold nodes
  const [loading, setLoading] = useState(true);

  // Module 21 étape 3, décision 10 — "flows" (FlowWorkspace) remplace le canvas comme vue par
  // défaut ; "canvas" (LineageCanvas) devient la vue secondaire "Lignée complète".
  const [view, setView] = useState("flows");
  const [tab, setTab] = useState("pipeline");
  const [panel, setPanel] = useState(null); // { dataset } | { defaultLayer } | null
  const [codeInitialDatasetId, setCodeInitialDatasetId] = useState(null); // Module 19 — "Voir le code" from a node
  const [previewData, setPreviewData] = useState(null);
  const [previewing, setPreviewing] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [building, setBuilding] = useState(false);
  const [buildImpact, setBuildImpact] = useState(null); // Module 19 §7.3 — pending impact review before a build
  const [buildStep, setBuildStep] = useState(0);
  const [deployWatch, setDeployWatch] = useState(null); // { status: "polling"|"detected"|"timeout", elapsed }
  const deployWatchTimer = useRef(null);
  const [restoredBanner, setRestoredBanner] = useState(null); // version_number restored from, or null
  const [pausing, setPausing] = useState(false);
  const [retryingActivation, setRetryingActivation] = useState(false);
  const [editingSchedule, setEditingSchedule] = useState(false);
  const [scheduleDraft, setScheduleDraft] = useState(null);
  const [savingSchedule, setSavingSchedule] = useState(false);
  const [editingWatchEmail, setEditingWatchEmail] = useState(false);
  const [watchEmailDraft, setWatchEmailDraft] = useState("");
  const [savingWatchEmail, setSavingWatchEmail] = useState(false);
  // Module 21 étape 7 §a — planification du Master Flow (orchestration_mode=flows, projet hors
  // domaine) ; distinct de project.schedule ci-dessus (le cron Airflow natif du DAG legacy).
  const [masterFlow, setMasterFlow] = useState(null);
  const [editingFlowSchedule, setEditingFlowSchedule] = useState(false);
  const [flowScheduleDraft, setFlowScheduleDraft] = useState(null);
  const [savingFlowSchedule, setSavingFlowSchedule] = useState(false);
  const [importWizardOpen, setImportWizardOpen] = useState(false);
  const [importValidating, setImportValidating] = useState(null);
  const [bulkImportOpen, setBulkImportOpen] = useState(false);
  const [structurationTargetId, setStructurationTargetId] = useState(null); // Module 6 extension — canvas node click
  const [structurationStage, setStructurationStage] = useState(null); // Module 18 §7 — which 01..05 stage node was clicked
  const [structurationGuided, setStructurationGuided] = useState(false); // Module 18 §7 UX — "+" button: walk 01..05 step by step
  const openStructuration = (datasetId, stage = null, guided = false) => {
    setStructurationTargetId(datasetId);
    setStructurationStage(stage);
    setStructurationGuided(guided);
  };
  const [silverPreviewTarget, setSilverPreviewTarget] = useState(null); // Module 18 §7 UX — {datasetId, stage} | null
  // UX ask — the guided popup's "Terminer" creates silver.01_unpacked_<name>/02_typed_<name>
  // synchronously server-side, so the canvas's `structured` flag (and thus the two new nodes)
  // only exist AFTER that request returns — re-fetching lineage here is what replaces the
  // manual page refresh the engineer had to do until now.
  const onStructurationSaved = () => {
    setStructurationTargetId(null);
    setStructurationStage(null);
    setStructurationGuided(false);
    // Réorganisation Erasmus / §0 suite — "Terminer" matérialise 01_unpacked/02_typed comme de
    // vraies lignes MedallionDataset (upsert_dataset_internal) ; sans ce refresh, `datasets`
    // (état de ProjectDetail) ne les contient pas encore, donc tout ce qui en dépend échoue
    // silencieusement : l'onglet Flows résout ses nœuds via `datasets` (pas `lineage`) et
    // affiche ces deux nœuds comme vides/non cliquables, et ouvrir l'un ou l'autre (Flows ou
    // Lignée complète, via selectedDataset = datasets.find(...)) retombe sur le formulaire
    // générique "Ajouter un dataset" (bronze) faute de le trouver.
    fetchLineage().then(setLineage);
    medallionApi.listDatasets(id).then(setDatasets);
  };
  const [hasProdEnvironment, setHasProdEnvironment] = useState(false); // Module 17 §5.3.1
  const [hasProdBinding, setHasProdBinding] = useState(false);
  const [promotionOpen, setPromotionOpen] = useState(false);

  // Module 20 — env switcher: which binding's canvas/runs/versions this page currently shows.
  // Persisted per-viewer/per-project (never synced, safe to lose) — same localStorage-best-
  // effort spirit as LineageCanvas.jsx's own canvas position overrides.
  const [bindings, setBindings] = useState([]); // full ProjectEnvironmentBinding rows, not just the booleans above
  const [selectedEnvironment, setSelectedEnvironment] = useState(() => {
    try {
      return localStorage.getItem(`medallion.env.${id}`) || "dev";
    } catch {
      return "dev";
    }
  });
  const prodBinding = bindings.find((b) => b.environment === "prod") || null;
  const devBinding = bindings.find((b) => b.is_home) || null;
  const activeBinding = selectedEnvironment === "prod" ? prodBinding : devBinding;

  const setEnvironment = (env) => {
    setSelectedEnvironment(env);
    try {
      localStorage.setItem(`medallion.env.${id}`, env);
    } catch {
      // private window, quota exceeded, etc. — a lost preference is harmless
    }
  };

  // A stale "prod" selection from a previous visit must never silently break anything once
  // the prod binding it pointed at no longer exists (e.g. viewed before any promotion, or
  // after some other project's prod binding was removed — localStorage is keyed by id but
  // nothing stops a user from visiting a project that lost its binding since).
  useEffect(() => {
    if (selectedEnvironment === "prod" && !prodBinding && bindings.length > 0) setEnvironment("dev");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prodBinding, bindings.length]);

  // Module 20 — every lineage re-fetch across this file goes through this one helper so the
  // canvas always reflects whichever environment is currently selected, consistently (dataset
  // edits, structuration saves, workspace syncs — not just the initial load()).
  const fetchLineage = () => medallionApi.getLineageForEnv(id, selectedEnvironment === "prod" ? "prod" : undefined);

  const load = async () => {
    setLoading(true);
    try {
      if (readOnly) {
        // One bundled admin call plus sources — sources are shared platform-wide connections
        // (not owned per-project), needed here so the read-only DatasetPanel can show the
        // source name instead of a blank picker.
        const [detail, src] = await Promise.all([
          medallionApi.getAdminProjectDetail(id),
          sourcesApi.listSources(),
        ]);
        setProject(detail.project);
        setOwner(detail.owner);
        setDatasets(detail.datasets);
        setLineage(detail.lineage);
        setSources(src);
      } else {
        const [p, ds, lg, src] = await Promise.all([
          medallionApi.getProject(id),
          medallionApi.listDatasets(id),
          fetchLineage(),
          sourcesApi.listSources(),
        ]);
        setProject(p);
        setDatasets(ds);
        setLineage(lg);
        setSources(src);
      }
    } finally {
      setLoading(false);
    }
  };

  // Module 19 étape 2 — refreshes just what a workspace write can change (the project's
  // workspace_parse_status/errors, and every dataset's code_modified/origin/lineage), without
  // `load()`'s full-page loading gate — a save in the Code tab must never unmount it.
  const refreshWorkspaceState = async () => {
    if (readOnly) return;
    try {
      const [p, ds, lg] = await Promise.all([medallionApi.getProject(id), medallionApi.listDatasets(id), fetchLineage()]);
      setProject(p);
      setDatasets(ds);
      setLineage(lg);
    } catch {
      // best-effort — the Code tab already reflects its own save result regardless
    }
  };

  const loadQuality = async () => {
    try {
      const [q, alerts] = await Promise.all([qualityApi.getProjectQuality(id), qualityApi.listQualityAlerts(id, "open")]);
      setQuality(q);
      setOpenAlerts(alerts);
    } catch {
      // best-effort — quality collection is optional and must never block the pipeline view
    }
  };

  const loadPublications = async () => {
    try {
      setPublications(await medallionApi.listPublications(id));
    } catch {
      // best-effort — the badge is a convenience, never blocks the pipeline view
    }
  };

  const loadDashboards = async () => {
    try {
      setDashboards(await medallionApi.listDashboards(id));
    } catch {
      // best-effort — the badge is a convenience, never blocks the pipeline view
    }
  };

  // Module 21 étape 7 §a — charge le Master Flow pour son éditeur de planification ; readOnly
  // (admin) n'a pas de raison de modifier un cron, et legacy n'a pas de Master Flow du tout.
  const loadMasterFlow = async () => {
    if (readOnly) return;
    try {
      const flows = await medallionApi.listFlows(id, { scope: "project_master" });
      setMasterFlow(flows[0] ?? null);
    } catch {
      // best-effort — l'éditeur reste simplement masqué si ça échoue
    }
  };

  // Module 17 §5.3.1 — "Déployer sur la prod" only shows when a prod-tagged server exists
  // at all; whether THIS project already has a prod binding just changes the button's label.
  const loadPromotionEligibility = async () => {
    try {
      const [servers, fetchedBindings] = await Promise.all([serversApi.listServers(), promotionApi.listBindings(id)]);
      setHasProdEnvironment(servers.some((s) => s.environment === "prod"));
      setHasProdBinding(fetchedBindings.some((b) => b.environment === "prod"));
      setBindings(fetchedBindings);
    } catch {
      // best-effort — never blocks the pipeline view
    }
  };

  useEffect(() => { load(); loadQuality(); loadPublications(); loadDashboards(); loadPromotionEligibility(); loadMasterFlow(); }, [id]);
  useEffect(() => () => { if (deployWatchTimer.current) clearTimeout(deployWatchTimer.current); }, []);
  // Switching Dev/Prod re-fetches just the canvas (row counts/test status differ per
  // binding) — everything else on the page (datasets, quality, publications...) is already
  // environment-agnostic (see ProjectEnvironmentBinding's own docstring) and stays as-is.
  useEffect(() => {
    if (!loading) fetchLineage().then(setLineage).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedEnvironment]);

  // Depositing the DAG file over SFTP isn't the same as Airflow knowing about it — the
  // dag-processor only picks it up on its next scan (up to dag_dir_list_interval, 300s by
  // default). Polls the same get_dag() lookup the preflight reparse check already uses, so
  // "Build & déployer" gives real feedback on this step instead of going silent.
  const watchAirflowDetection = () => {
    setDeployWatch({ status: "polling", elapsed: 0 });
    const poll = async (elapsed) => {
      try {
        const res = await medallionApi.getDeployStatus(id);
        if (res.known_to_airflow) { setDeployWatch({ status: "detected", elapsed, activated: res.activated }); return; }
      } catch {
        // transient Airflow API hiccup — keep retrying rather than giving up on one failure
      }
      if (elapsed >= 330) { setDeployWatch({ status: "timeout", elapsed }); return; }
      setDeployWatch({ status: "polling", elapsed });
      deployWatchTimer.current = setTimeout(() => poll(elapsed + 5), 5000);
    };
    poll(0);
  };

  const degradedDatasetIds = new Set(openAlerts.map((a) => a.dataset_id));
  const qualityByDataset = Object.fromEntries(
    quality.datasets.map((dq) => [dq.dataset_id, { degraded: degradedDatasetIds.has(dq.dataset_id) }])
  );
  const publishedByDataset = Object.fromEntries(publications.map((p) => [p.dataset_id, p]));
  const dashboardByDataset = Object.fromEntries(dashboards.map((d) => [d.dataset_id, d]));
  // UX ask — a silver/gold dataset's real upstream_dataset_ids can only ever point to another
  // MedallionDataset row, never a synthetic 01_unpacked/02_typed preview node (it has no real
  // id) — so a hand-written 03_standardized whose SQL actually reads {{ ref('02_typed_<name>') }}
  // still only records its bronze as the upstream, and the canvas edge would draw straight from
  // bronze, skipping the stage it actually builds on. LineageCanvas reroutes that one edge using
  // this SQL text, purely for display — the real upstream_dataset_ids never changes.
  const sqlByDataset = Object.fromEntries(datasets.filter((d) => d.sql).map((d) => [d.id, d.sql]));

  const handlePreview = async () => {
    setPreviewing(true);
    try {
      const res = await medallionApi.previewProject(id);
      setPreviewData(res);
    } catch (err) {
      showToast(err.message || t("medallion.previewFailed"));
    } finally {
      setPreviewing(false);
    }
  };

  const handleExportProject = async () => {
    setExporting(true);
    try {
      const blob = await medallionApi.exportProject(id);
      saveBlob(blob, `${project.dbt_project_name}.medallion.json`);
      showToast(t("medallion.exportProject.started"));
    } catch (err) {
      showToast(err.message || t("medallion.exportProject.failed"));
    } finally {
      setExporting(false);
    }
  };

  const handleBuild = async (confirmImpact = false) => {
    setBuilding(true);
    setBuildStep(1);
    if (deployWatchTimer.current) clearTimeout(deployWatchTimer.current);
    setDeployWatch(null);
    try {
      await new Promise((r) => setTimeout(r, 400));
      setBuildStep(2);
      const report = selectedEnvironment === "prod"
        ? await medallionApi.buildBinding(id, "prod", confirmImpact)
        : await medallionApi.buildProject(id, confirmImpact);
      setBuildStep(3);
      await new Promise((r) => setTimeout(r, 400));
      setBuildStep(4);
      setBuildImpact(null);
      showToast(t("medallion.deployedToast", { count: report.connections_created.length }));
      await load();
      if (report.dag_deposited) watchAirflowDetection();
    } catch (err) {
      // Module 19 §7.3 — "Revue des changements de code" : a 409 here carries the impact
      // preview instead of a plain message; show it and let the user explicitly confirm
      // rather than surfacing it as a generic failure toast.
      if (err.status === 409 && err.detail?.impact) {
        setBuildImpact(err.detail.impact);
      } else {
        showToast(err.message || t("medallion.deployFailed"));
      }
    } finally {
      setTimeout(() => { setBuilding(false); setBuildStep(0); }, 800);
    }
  };

  const handlePauseToggle = async () => {
    setPausing(true);
    try {
      if (project.status === "paused") {
        await medallionApi.unpauseProject(id);
        showToast(t("medallion.projectResumed"));
      } else {
        await medallionApi.pauseProject(id);
        showToast(t("medallion.projectPaused"));
      }
      await load();
    } catch (err) {
      showToast(err.message || t("medallion.actionFailed"));
    } finally {
      setPausing(false);
    }
  };

  const retryActivation = async () => {
    setRetryingActivation(true);
    try {
      await medallionApi.unpauseProject(id);
      setDeployWatch((w) => (w ? { ...w, activated: true } : w));
      showToast(t("medallion.activation.retrySuccess"));
    } catch (err) {
      showToast(err.message || t("medallion.actionFailed"));
    } finally {
      setRetryingActivation(false);
    }
  };

  const openScheduleEditor = () => { setScheduleDraft(project.schedule ?? null); setEditingSchedule(true); };

  const doSaveSchedule = async () => {
    setSavingSchedule(true);
    try {
      const updated = await medallionApi.updateProject(id, { schedule: scheduleDraft });
      setProject(updated);
      setEditingSchedule(false);
      showToast(t("medallion.schedule.saved"));
    } catch (err) {
      showToast(err.message || t("medallion.actionFailed"));
    } finally {
      setSavingSchedule(false);
    }
  };

  // Popup de pré-lancement — avant d'activer un schedule, mêmes sources bronze (tout le
  // projet) qu'un "Exécuter maintenant", pour les relire/réimporter avant que les
  // déclenchements automatiques futurs ne partent sans personne devant l'écran.
  const saveSchedule = () => setPreflight({ target: { items: [] }, onConfirm: doSaveSchedule });

  const openWatchEmailEditor = () => { setWatchEmailDraft(project.watch_alert_email ?? ""); setEditingWatchEmail(true); };

  const doSaveWatchEmail = async () => {
    setSavingWatchEmail(true);
    try {
      const updated = await medallionApi.updateProject(id, { watch_alert_email: watchEmailDraft.trim() || null });
      setProject(updated);
      setEditingWatchEmail(false);
      showToast(t("medallion.watchEmail.saved"));
    } catch (err) {
      showToast(err.message || t("medallion.actionFailed"));
    } finally {
      setSavingWatchEmail(false);
    }
  };

  const openFlowScheduleEditor = () => { setFlowScheduleDraft(masterFlow.schedule ?? null); setEditingFlowSchedule(true); };

  const doSaveFlowSchedule = async () => {
    setSavingFlowSchedule(true);
    try {
      const updated = await medallionApi.updateFlow(id, masterFlow.id, { schedule: flowScheduleDraft });
      setMasterFlow(updated);
      setEditingFlowSchedule(false);
      showToast(t("medallion.schedule.saved"));
    } catch (err) {
      showToast(err.message || t("medallion.actionFailed"));
    } finally {
      setSavingFlowSchedule(false);
    }
  };

  const onDatasetSaved = (ds) => {
    setDatasets((list) => {
      const exists = list.some((d) => d.id === ds.id);
      return exists ? list.map((d) => (d.id === ds.id ? ds : d)) : [...list, ds];
    });
    setPanel(null);
    fetchLineage().then(setLineage);
    showToast(t("medallion.datasetSaved"));
    medallionApi.getProject(id).then(setProject);
  };

  const onDatasetDeleted = (did) => {
    setDatasets((list) => list.filter((d) => d.id !== did));
    setPanel(null);
    fetchLineage().then(setLineage);
    showToast(t("medallion.datasetDeleted"));
    medallionApi.getProject(id).then(setProject);
  };

  const handleSelectNode = (nid) => {
    setPanel({ selectedId: nid });
  };

  // Bouton RUN par nœud — un clic déclenche un run Airflow borné à ce nœud (voir
  // run_scope.py côté backend) et poll son statut par nœud en quasi temps réel (même idée
  // que AgentTab.jsx : un setTimeout qui se replanifie lui-même tant que le run n'est pas
  // terminé, pas un setInterval qui continuerait à tourner après démontage sans le clearTimeout
  // ci-dessous).
  const [nodeRunStatus, setNodeRunStatus] = useState({}); // { [nodeKey]: {status, error} }
  const runPollTimer = useRef(null);
  useEffect(() => () => { if (runPollTimer.current) clearTimeout(runPollTimer.current); }, []);

  const pollNodeRunStatus = (runId) => {
    medallionApi.getRunNodeStatus(id, runId).then((res) => {
      setNodeRunStatus((prev) => ({ ...prev, ...res.nodes }));
      if (res.run_state === "queued" || res.run_state === "running") {
        runPollTimer.current = setTimeout(() => pollNodeRunStatus(runId), 2500);
      } else {
        if (res.run_state === "success") showToast(t("medallion.run.success"));
        else if (res.run_state === "failed") showToast(t("medallion.run.failed"));
        load();
      }
    }).catch(() => {
      runPollTimer.current = setTimeout(() => pollNodeRunStatus(runId), 4000);
    });
  };

  // Popup de pré-lancement — ouverte avant TOUT déclenchement (nœud, sélection, tout le
  // projet, ou l'enregistrement d'un schedule) ; `preflight` porte la cible et ce qu'il faut
  // faire une fois confirmée (doRunNode/doLaunchSelection/doSaveSchedule/runNow du parent).
  const [preflight, setPreflight] = useState(null);

  const doRunNode = async (datasetId, stage = null) => {
    // Optimistic: color the clicked node immediately rather than wait for the first poll —
    // same node-key convention the canvas itself already uses (String(id) / silver-<stage>-<id>).
    const nodeKey = stage ? `silver-${stage}-${datasetId}` : String(datasetId);
    setNodeRunStatus((prev) => ({ ...prev, [nodeKey]: { status: "running", error: null } }));
    try {
      const run = selectedEnvironment === "prod"
        ? await medallionApi.runDatasetNodeForBinding(id, "prod", datasetId, stage)
        : await medallionApi.runDatasetNode(id, datasetId, stage);
      if (runPollTimer.current) clearTimeout(runPollTimer.current);
      pollNodeRunStatus(run.id);
    } catch (err) {
      setNodeRunStatus((prev) => ({ ...prev, [nodeKey]: { status: "failed", error: err.message || t("medallion.run.triggerFailed") } }));
      showToast(err.message || t("medallion.run.triggerFailed"));
    }
  };

  const handleRunNode = (datasetId, stage = null) => {
    setPreflight({ target: { items: [{ dataset_id: datasetId, stage }] }, onConfirm: () => doRunNode(datasetId, stage) });
  };

  // UX ask — "Lancer la sélection" : plusieurs pipelines (chacune bronze + sa propre chaîne
  // amont) choisies sur le canvas, exécutées en un seul run borné à leur union (voir
  // run_scope.merge_scopes côté backend) — pas un clic RUN répété pipeline par pipeline, et
  // sans rebuild/redéploiement (le projet doit déjà être déployé, comme pour le RUN simple).
  const [selectionMode, setSelectionMode] = useState(false);
  const [runSelection, setRunSelection] = useState(new Map()); // nodeKey -> { datasetId, stage }

  const toggleSelectForRun = (datasetId, stage = null) => {
    const key = stage ? `silver-${stage}-${datasetId}` : String(datasetId);
    setRunSelection((prev) => {
      const next = new Map(prev);
      if (next.has(key)) next.delete(key);
      else next.set(key, { datasetId, stage });
      return next;
    });
  };

  const exitSelectionMode = () => {
    setSelectionMode(false);
    setRunSelection(new Map());
  };

  // Flow-copy feature — checkbox multi-select on the canvas (same mechanism as "Lancer la
  // sélection" above), validated into `flowDatasetIds` which mounts FlowCopyConfirmModal (does
  // the upstream-closure preview fetch), then offers "copier vers un projet existant" /
  // "créer un nouveau projet". Named distinctly from the existing `importWizardOpen` (per-FILE
  // import drawer) to avoid confusion.
  const [flowPickMode, setFlowPickMode] = useState(false);
  const [flowSelection, setFlowSelection] = useState(new Set());
  const [flowDatasetIds, setFlowDatasetIds] = useState(null);

  const toggleFlowSelect = (datasetId) => {
    setFlowSelection((prev) => {
      const next = new Set(prev);
      if (next.has(datasetId)) next.delete(datasetId);
      else next.add(datasetId);
      return next;
    });
  };

  const exitFlowPickMode = () => {
    setFlowPickMode(false);
    setFlowSelection(new Set());
  };

  const validateFlowSelection = () => {
    if (flowSelection.size === 0) return;
    setFlowDatasetIds([...flowSelection]);
    exitFlowPickMode();
  };

  const doLaunchSelection = async (items) => {
    setNodeRunStatus((prev) => {
      const next = { ...prev };
      for (const it of items) next[it.stage ? `silver-${it.stage}-${it.dataset_id}` : String(it.dataset_id)] = { status: "running", error: null };
      return next;
    });
    try {
      const run = selectedEnvironment === "prod"
        ? await medallionApi.runSelectionForBinding(id, "prod", items)
        : await medallionApi.runSelection(id, items);
      exitSelectionMode();
      if (runPollTimer.current) clearTimeout(runPollTimer.current);
      pollNodeRunStatus(run.id);
    } catch (err) {
      showToast(err.message || t("medallion.run.triggerFailed"));
    }
  };

  const launchSelection = () => {
    if (runSelection.size === 0) return;
    const items = [...runSelection.values()].map((v) => ({ dataset_id: v.datasetId, stage: v.stage }));
    setPreflight({ target: { items }, onConfirm: () => doLaunchSelection(items) });
  };

  // UX ask — the "02 typed" node's "+": straight into authoring 03_standardized_<name> as a
  // real silver dataset, upstream already checked and a starter SELECT already pointed at
  // this exact typed table (not 05_validated like referenceSnippetFor elsewhere — the
  // engineer explicitly wants 02_typed, the pre-standardization shape, here).
  //
  // Réorganisation Erasmus / §0 — called either with the bronze's own (id, name) when 02_typed
  // is still a synthetic preview node (contract not yet resaved since this fix), or with the
  // real 02_typed dataset's own (id, name) once it's a real silver row — same convention
  // openAnnotatedDataset/openValidatedDataset/openQuarantineDataset already use one stage later
  // (strip the known prefix if present; a no-op for the bare bronze name).
  // `flowId` (3rd arg, optional) — Flows tab's "+" chain passes its own active canvas id here so
  // every stage lands together in the SAME canvas (medallion_crud._attach_dataset_to_canvas
  // already validates/honors DatasetCreate.flow_id); Lignée complète never passes it, so its
  // behavior is unchanged — the dataset falls back to the layer's default canvas, as before.
  const openStandardizedDataset = (upstreamId, name, flowId) => {
    const bronzeName = name.replace(/^02_typed_/, "");
    setPanel({
      defaultLayer: "silver",
      prefill: {
        name: `03_standardized_${bronzeName}`,
        dbtModelName: `03_standardized_${bronzeName}`,
        upstreamIds: [upstreamId],
        sql: `SELECT *\nFROM {{ ref('02_typed_${bronzeName}') }}\n`,
        flowId,
      },
    });
  };

  // Same "+"-authoring pattern, one stage further each time: a real 03_standardized_<name>'s
  // "+" authors 04_annotated_<name> off it; a real 04_annotated_<name>'s "+" authors either
  // 05_validated_<name> or 05_quarantine_<name> off it (two independent children, never linked
  // to each other — both read 04_annotated directly). The bronze name is recovered from the
  // clicked node's own name/prefix rather than passed separately, same convention
  // LineageCanvas.jsx's badge detection and dbt_project.py's file naming both already use.
  const openAnnotatedDataset = (standardizedId, standardizedName, flowId) => {
    const bronzeName = standardizedName.replace(/^03_standardized_/, "");
    setPanel({
      defaultLayer: "silver",
      prefill: {
        name: `04_annotated_${bronzeName}`,
        dbtModelName: `04_annotated_${bronzeName}`,
        upstreamIds: [standardizedId],
        sql: `SELECT *\nFROM {{ ref('${standardizedName}') }}\n`,
        flowId,
      },
    });
  };
  const openValidatedDataset = (annotatedId, annotatedName, flowId) => {
    const bronzeName = annotatedName.replace(/^04_annotated_/, "");
    setPanel({
      defaultLayer: "silver",
      prefill: {
        name: `05_validated_${bronzeName}`,
        dbtModelName: `05_validated_${bronzeName}`,
        upstreamIds: [annotatedId],
        sql: `SELECT *\nFROM {{ ref('${annotatedName}') }}\n`,
        flowId,
      },
    });
  };
  const openQuarantineDataset = (annotatedId, annotatedName, flowId) => {
    const bronzeName = annotatedName.replace(/^04_annotated_/, "");
    setPanel({
      defaultLayer: "silver",
      prefill: {
        name: `05_quarantine_${bronzeName}`,
        dbtModelName: `05_quarantine_${bronzeName}`,
        upstreamIds: [annotatedId],
        sql: `SELECT *\nFROM {{ ref('${annotatedName}') }}\n`,
        flowId,
      },
    });
  };

  // Module 13's Agent tab manages its own execution/plan state independently of this
  // component's own datasets/lineage/publications/dashboards (fetched once on mount, §load
  // effect below) — without this, a project built/run/published/dashboarded entirely from the
  // Agent tab left the Pipeline tab showing stale data until a full page reload.
  const handleExecutionUpdate = () => {
    load();
    loadPublications();
    loadDashboards();
  };

  const handleImportAnalyzed = (fi) => {
    setImportWizardOpen(false);
    // Payload mode (§3.5) comes back status=imported directly — no mapping to validate, so
    // the schema modal must be skipped entirely; only "typed" analysis needs it (mirrors
    // ImportsList.jsx's onAnalyzed, which already branches the same way).
    if (fi.status === "awaiting_validation") setImportValidating(fi);
    else if (fi.status === "imported") handleImportValidated(fi);
    else showToast(t("imports.wizard.analyzeFailed"));
  };

  const handleImportValidated = async (fi) => {
    setImportValidating(null);
    try {
      await medallionApi.createDataset(id, {
        layer: "bronze", name: fi.target_table, source_id: fi.target_source_id,
        source_object: `${fi.target_schema}.${fi.target_table}`, load_mode: "full", upstream_dataset_ids: [],
      });
      showToast(t("medallion.origin.bronzeCreated"));
      await load();
    } catch (err) {
      showToast(err.message || t("medallion.origin.bronzeCreateFailed"));
    }
  };

  if (loading) return <div style={{ color: "var(--text-muted)" }}>{t("common.loading")}</div>;
  if (!project) return <div style={{ color: "var(--text-muted)" }}>{t("medallion.notFound")}</div>;

  const selectedDataset = panel?.dataset || (panel?.selectedId != null && panel.selectedId >= 0 ? datasets.find((d) => d.id === panel.selectedId) : null);
  const selectedOrigin = panel?.selectedId != null && panel.selectedId < 0 ? lineage.nodes.find((n) => n.id === panel.selectedId) : null;
  // Module 10 — an origin has no table of its own; preview it via any bronze dataset that
  // declares it as its source (same source_id/source_object, so any match is equivalent).
  const originPreviewDatasetId = selectedOrigin ? lineage.edges.find((e) => e.source === selectedOrigin.id)?.target ?? null : null;

  return (
    <>
      <div className="page-head">
        <div>
          <button className="link" style={{ display: "inline-flex", alignItems: "center", gap: 6, marginBottom: 10 }} onClick={() => navigate("/medallion")}>
            {Icon.arrowLeft({ width: 14, height: 14 })} {t("medallion.projects")}
          </button>
          <h1 className="page-title" style={{ display: "flex", alignItems: "center", gap: 10 }}>
            {project.name}
            <Badge tone={project.environment === "prod" ? "danger" : "neutral"}>
              {project.environment === "prod" ? t("servers.environmentProd") : t("servers.environmentDev")}
            </Badge>
          </h1>
          <p className="page-desc" style={{ fontFamily: "var(--font-m)", fontSize: 12.5, display: "flex", alignItems: "center", gap: 6 }}>
            <span>
              {project.dbt_project_name} ·{" "}
              {project.schedule
                ? `${t("medallion.schedule.scheduled")} · ${describeSchedule(project.schedule, t) || project.schedule}`
                : t("medallion.manual")}
            </span>
            {!readOnly && !editingSchedule && (
              <button type="button" className="link" style={{ fontSize: 11.5 }} onClick={openScheduleEditor}>{t("common.edit")}</button>
            )}
          </p>
          <p className="page-desc" style={{ fontFamily: "var(--font-m)", fontSize: 12.5, display: "flex", alignItems: "center", gap: 6 }}>
            <span>
              {t("medallion.watchEmail.label")} ·{" "}
              {project.watch_alert_email || t("medallion.watchEmail.notConfigured")}
            </span>
            {!readOnly && !editingWatchEmail && (
              <button type="button" className="link" style={{ fontSize: 11.5 }} onClick={openWatchEmailEditor}>{t("common.edit")}</button>
            )}
          </p>
          {project.orchestration_mode === "flows" && project.domain_id == null && masterFlow && (
            <p className="page-desc" style={{ fontFamily: "var(--font-m)", fontSize: 12.5, display: "flex", alignItems: "center", gap: 6 }}>
              <span>
                {t("medallion.masterFlowSchedule.label")} ·{" "}
                {masterFlow.schedule
                  ? `${t("medallion.schedule.scheduled")} · ${describeSchedule(masterFlow.schedule, t) || masterFlow.schedule}`
                  : t("medallion.manual")}
              </span>
              {!readOnly && !editingFlowSchedule && (
                <button type="button" className="link" style={{ fontSize: 11.5 }} onClick={openFlowScheduleEditor}>{t("common.edit")}</button>
              )}
            </p>
          )}
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          {prodBinding && (
            <div className="seg">
              <button type="button" className={"seg-opt" + (selectedEnvironment === "dev" ? " selected" : "")} onClick={() => setEnvironment("dev")}>
                <div className="seg-role">{t("servers.environmentDev")}</div>
              </button>
              <button type="button" className={"seg-opt" + (selectedEnvironment === "prod" ? " selected" : "")} onClick={() => setEnvironment("prod")}>
                <div className="seg-role">{t("servers.environmentProd")}</div>
              </button>
            </div>
          )}
          {project.has_pending_changes && <Badge tone="neutral">{t("medallion.toRedeploy")}</Badge>}
          {project.orchestration_mode === "flows" && (
            <Badge tone="accent">{t("medallion.flowWorkspace.orchestrationBanner")}</Badge>
          )}
          <Badge tone={STATUS_TONE[project.status]}>{STATUS_LABEL[project.status]}</Badge>
          {!readOnly && project.status !== "draft" && (
            <Button variant="ghost" className="inline" disabled={pausing} onClick={handlePauseToggle}>
              {project.status === "paused" ? Icon.play() : Icon.pause()} {project.status === "paused" ? t("medallion.resume") : t("medallion.pause")}
            </Button>
          )}
          {!readOnly && (
            <Button
              variant="ghost" className="inline"
              disabled={!hasProdEnvironment}
              title={!hasProdEnvironment ? t("medallion.promotion.noProdEnvironment") : undefined}
              onClick={() => setPromotionOpen(true)}
            >
              {Icon.upload()} {hasProdBinding ? t("medallion.promotion.manageAction") : t("medallion.promotion.deployAction")}
            </Button>
          )}
        </div>
      </div>

      {editingSchedule && (
        <div className="card" style={{ padding: 16, marginBottom: 16 }}>
          <ScheduleField value={scheduleDraft} onChange={setScheduleDraft} disabled={savingSchedule} />
          {project.status !== "draft" && (
            <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 4 }}>{t("medallion.schedule.editHint")}</div>
          )}
          <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
            <Button className="inline" disabled={savingSchedule || (scheduleDraft != null && !isValidSchedule(scheduleDraft))} onClick={saveSchedule}>
              {savingSchedule ? t("common.saving") : t("common.save")}
            </Button>
            <Button variant="ghost" className="inline" disabled={savingSchedule} onClick={() => setEditingSchedule(false)}>{t("common.cancel")}</Button>
          </div>
        </div>
      )}

      {editingWatchEmail && (
        <div className="card" style={{ padding: 16, marginBottom: 16 }}>
          <Input
            type="email" value={watchEmailDraft} onChange={(e) => setWatchEmailDraft(e.target.value)}
            placeholder={t("medallion.watchEmail.placeholder")} disabled={savingWatchEmail}
          />
          <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 4 }}>{t("medallion.watchEmail.hint")}</div>
          <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
            <Button className="inline" disabled={savingWatchEmail} onClick={doSaveWatchEmail}>
              {savingWatchEmail ? t("common.saving") : t("common.save")}
            </Button>
            <Button variant="ghost" className="inline" disabled={savingWatchEmail} onClick={() => setEditingWatchEmail(false)}>{t("common.cancel")}</Button>
          </div>
        </div>
      )}

      {editingFlowSchedule && (
        <div className="card" style={{ padding: 16, marginBottom: 16 }}>
          <ScheduleField value={flowScheduleDraft} onChange={setFlowScheduleDraft} disabled={savingFlowSchedule} />
          <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
            <Button className="inline" disabled={savingFlowSchedule || (flowScheduleDraft != null && !isValidSchedule(flowScheduleDraft))} onClick={doSaveFlowSchedule}>
              {savingFlowSchedule ? t("common.saving") : t("common.save")}
            </Button>
            <Button variant="ghost" className="inline" disabled={savingFlowSchedule} onClick={() => setEditingFlowSchedule(false)}>{t("common.cancel")}</Button>
          </div>
        </div>
      )}

      {readOnly && (
        <div className="card" style={{ padding: "10px 14px", marginBottom: 16, display: "flex", alignItems: "center", gap: 8, fontSize: 12.5, color: "var(--text-muted)" }}>
          {Icon.eye({ width: 14, height: 14 })}
          {t("medallion.readOnly.banner", { owner: owner?.name || "…" })}
        </div>
      )}

      <div style={{ display: "flex", gap: 10, marginBottom: 18, flexWrap: "wrap" }}>
        {!readOnly && (
          <>
            <Button variant="ghost" className="inline" onClick={() => setPanel({ defaultLayer: "bronze" })}>{Icon.plus()} {t("medallion.addDataset")}</Button>
            <Button variant="ghost" className="inline" onClick={() => setImportWizardOpen(true)}>{Icon.upload()} {t("medallion.origin.importFile")}</Button>
            <Button variant="ghost" className="inline" onClick={() => setBulkImportOpen(true)}>{Icon.upload()} {t("medallion.bulkImport.entryButton")}</Button>
            <Button variant="ghost" className="inline" disabled={previewing} onClick={handlePreview}>{previewing ? t("medallion.previewing") : t("medallion.preview")}</Button>
            <Button className="inline" disabled={building} onClick={() => handleBuild()}>{building ? t("medallion.deploying") : t("medallion.buildAndDeploy")}</Button>
            <Button variant="ghost" className="inline" disabled={exporting} onClick={handleExportProject}>
              {Icon.download()} {exporting ? t("medallion.exportProject.exporting") : t("medallion.exportProject.button")}
            </Button>
            {/* Module 21 étape 3 — ces deux modes pilotent des cases à cocher sur les nœuds dataset de
                LineageCanvas/ThreeColumnView, absentes de FlowCanvas ; masqués sur la vue "flows". */}
            {view !== "flows" && (
              <>
                <Button
                  variant="ghost" className="inline"
                  onClick={() => (selectionMode ? exitSelectionMode() : setSelectionMode(true))}
                >
                  {Icon.play()} {selectionMode ? t("medallion.run.selectionCancel") : t("medallion.run.selectionStart")}
                </Button>
                <Button variant="ghost" className="inline" onClick={() => (flowPickMode ? exitFlowPickMode() : setFlowPickMode(true))}>
                  {Icon.flow()} {flowPickMode ? t("medallion.flowCopy.pickCancel") : t("medallion.flowCopy.pickStart")}
                </Button>
              </>
            )}
          </>
        )}

        <div style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
          <button className={"btn-ghost" + (tab === "pipeline" ? "" : "")} style={{ opacity: tab === "pipeline" ? 1 : 0.6 }} onClick={() => setTab("pipeline")}>{t("medallion.tabPipeline")}</button>
          <button className="btn-ghost" style={{ opacity: tab === "runs" ? 1 : 0.6 }} onClick={() => setTab("runs")}>{t("medallion.tabRuns")}</button>
          <button className="btn-ghost" style={{ opacity: tab === "quality" ? 1 : 0.6 }} onClick={() => setTab("quality")}>{t("medallion.tabQuality")}</button>
          <button className="btn-ghost" style={{ opacity: tab === "versions" ? 1 : 0.6 }} onClick={() => setTab("versions")}>{t("medallion.tabVersions")}</button>
          <button className="btn-ghost" style={{ opacity: tab === "agent" ? 1 : 0.6 }} onClick={() => setTab("agent")}>{t("medallion.tabAgent")}</button>
          <button className="btn-ghost" style={{ opacity: tab === "code" ? 1 : 0.6 }} onClick={() => setTab("code")}>{Icon.code()} {t("medallion.tabCode")}</button>
          <button className="btn-ghost" style={{ opacity: tab === "connectionsLayers" ? 1 : 0.6 }} onClick={() => setTab("connectionsLayers")}>{t("medallion.tabConnectionsLayers")}</button>
        </div>
      </div>

      {(building || deployWatch) && (
        <div className="card" style={{ padding: 16, marginBottom: 16 }}>
          <div className="field-label" style={{ marginBottom: 10 }}>{t("medallion.buildTitle")}</div>
          {building && (
            <div style={{ display: "flex", gap: 18, fontSize: 12.5, flexWrap: "wrap" }}>
              {BUILD_STEPS.map((label, i) => (
                <div key={label} style={{ display: "flex", alignItems: "center", gap: 6, color: buildStep > i ? "var(--text)" : "var(--text-muted)" }}>
                  <span style={{
                    width: 16, height: 16, borderRadius: "50%", display: "flex", alignItems: "center", justifyContent: "center",
                    background: buildStep > i + 1 || buildStep === 4 ? "var(--ember)" : "var(--bg)", border: "1px solid var(--border)",
                    color: buildStep > i + 1 || buildStep === 4 ? "#14181d" : "var(--text-muted)", fontSize: 10,
                  }}>{buildStep > i + 1 || (buildStep === 4) ? "✓" : i + 1}</span>
                  {label}
                </div>
              ))}
            </div>
          )}
          {deployWatch && (
            <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12.5, marginTop: building ? 12 : 0 }}>
              <span style={{
                width: 16, height: 16, borderRadius: "50%", display: "flex", alignItems: "center", justifyContent: "center",
                background: deployWatch.status === "detected" ? "var(--ember)" : "var(--bg)", border: "1px solid var(--border)",
                color: deployWatch.status === "detected" ? "#14181d" : "var(--text-muted)", fontSize: 10,
              }}>{deployWatch.status === "detected" ? "✓" : deployWatch.status === "timeout" ? "!" : "…"}</span>
              <span style={{ color: deployWatch.status === "polling" ? "var(--text-muted)" : "var(--text)" }}>
                {deployWatch.status === "polling" && t("medallion.airflowDetecting", { elapsed: deployWatch.elapsed })}
                {deployWatch.status === "detected" && t("medallion.airflowDetected", { elapsed: deployWatch.elapsed })}
                {deployWatch.status === "timeout" && t("medallion.airflowDetectTimeout")}
              </span>
            </div>
          )}
          {deployWatch?.status === "detected" && project.schedule && (
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12.5, marginTop: 8 }}>
              <span style={{
                width: 16, height: 16, borderRadius: "50%", display: "flex", alignItems: "center", justifyContent: "center",
                background: deployWatch.activated ? "var(--ember)" : "var(--bg)", border: "1px solid var(--border)",
                color: deployWatch.activated ? "#14181d" : "var(--text-muted)", fontSize: 10,
              }}>{deployWatch.activated ? "✓" : "!"}</span>
              <span>{deployWatch.activated ? t("medallion.activation.activated", { schedule: describeSchedule(project.schedule, t) || project.schedule }) : t("medallion.activation.failed")}</span>
              {!deployWatch.activated && (
                <button type="button" className="link" onClick={retryActivation} disabled={retryingActivation}>
                  {retryingActivation ? t("common.saving") : t("medallion.activation.retry")}
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {restoredBanner != null && (
        <div className="card" style={{ padding: 12, marginBottom: 16, display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <span style={{ fontSize: 12.5 }}>{t("medallion.versions.restoredBanner", { n: restoredBanner })}</span>
          <div style={{ display: "flex", gap: 8 }}>
            <Button variant="ghost" className="inline" onClick={() => { setTab("runs"); setRestoredBanner(null); }}>{t("medallion.runs.runNow")}</Button>
            <button className="btn-icon" onClick={() => setRestoredBanner(null)}>{Icon.x()}</button>
          </div>
        </div>
      )}

      {tab === "pipeline" && (
        <>
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 6, marginBottom: 10 }}>
            <button className="btn-ghost" style={{ padding: "6px 10px", opacity: view === "flows" ? 1 : 0.6 }} onClick={() => setView("flows")}>{Icon.flow()} {t("medallion.flowsView")}</button>
            <button className="btn-ghost" style={{ padding: "6px 10px", opacity: view === "canvas" ? 1 : 0.6 }} onClick={() => setView("canvas")}>{Icon.share()} {t("medallion.canvas")}</button>
            <button className="btn-ghost" style={{ padding: "6px 10px", opacity: view === "columns" ? 1 : 0.6 }} onClick={() => setView("columns")}>{Icon.columns()} {t("medallion.threeColumns")}</button>
          </div>

          {selectionMode && (
            <div className="card" style={{ padding: "10px 14px", marginBottom: 14, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
              <span style={{ fontSize: 13 }}>{t("medallion.run.selectionCount", { count: runSelection.size })}</span>
              <div style={{ display: "flex", gap: 8 }}>
                <Button variant="ghost" className="inline" onClick={exitSelectionMode}>{t("common.cancel")}</Button>
                <Button className="inline" disabled={runSelection.size === 0} onClick={launchSelection}>{t("medallion.run.selectionLaunch")}</Button>
              </div>
            </div>
          )}

          {flowPickMode && (
            <div className="card" style={{ padding: "10px 14px", marginBottom: 14, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
              <span style={{ fontSize: 13 }}>
                {flowSelection.size === 0 ? t("medallion.flowCopy.pickHint") : t("medallion.flowCopy.pickCount", { count: flowSelection.size })}
              </span>
              <div style={{ display: "flex", gap: 8 }}>
                <Button variant="ghost" className="inline" onClick={exitFlowPickMode}>{t("common.cancel")}</Button>
                <Button className="inline" disabled={flowSelection.size === 0} onClick={validateFlowSelection}>{t("medallion.flowCopy.pickValidate")}</Button>
              </div>
            </div>
          )}

          {view === "flows" ? (
            <FlowWorkspace
              project={project} datasets={datasets} readOnly={readOnly}
              initialFlowId={deepLinkFlowId ? Number(deepLinkFlowId) : undefined}
              initialNodeId={deepLinkNodeId ? Number(deepLinkNodeId) : undefined}
              onOpenDataset={handleSelectNode}
              onOpenStructuration={openStructuration}
              onCreateStandardized={openStandardizedDataset}
              onCreateAnnotated={openAnnotatedDataset}
              onCreateValidated={openValidatedDataset}
              onCreateQuarantine={openQuarantineDataset}
            />
          ) : view === "canvas" ? (
            <LineageCanvas
              nodes={lineage.nodes} edges={lineage.edges} selectedId={selectedDataset?.id} onSelect={handleSelectNode}
              projectId={project.id} onOpenStructuration={openStructuration}
              onOpenSilverPreview={(datasetId, stage) => setSilverPreviewTarget({ datasetId, stage })}
              onCreateStandardized={openStandardizedDataset}
              onCreateAnnotated={openAnnotatedDataset}
              onCreateValidated={openValidatedDataset}
              onCreateQuarantine={openQuarantineDataset}
              qualityByDataset={qualityByDataset} publishedByDataset={publishedByDataset} dashboardByDataset={dashboardByDataset}
              sqlByDataset={sqlByDataset}
              onRunNode={readOnly ? undefined : handleRunNode} runStatuses={nodeRunStatus}
              selectionMode={selectionMode} runSelection={runSelection} onToggleSelect={toggleSelectForRun}
              flowPickMode={flowPickMode} flowSelection={flowSelection} onToggleFlowSelect={toggleFlowSelect}
            />
          ) : (
            <ThreeColumnView
              nodes={lineage.nodes} selectedId={selectedDataset?.id} onSelect={handleSelectNode} qualityByDataset={qualityByDataset}
              onOpenSilverPreview={(datasetId, stage) => setSilverPreviewTarget({ datasetId, stage })}
              onRunNode={readOnly ? undefined : handleRunNode} runStatuses={nodeRunStatus}
              selectionMode={selectionMode} runSelection={runSelection} onToggleSelect={toggleSelectForRun}
            />
          )}
        </>
      )}

      {tab === "runs" && <RunsTab project={project} readOnly={readOnly} environment={selectedEnvironment} binding={activeBinding} datasets={datasets} />}

      {tab === "quality" && <QualityTab project={project} quality={quality} openAlerts={openAlerts} onReload={loadQuality} readOnly={readOnly} />}
      {tab === "versions" && (
        <VersionsTab project={project} readOnly={readOnly} binding={activeBinding} onRestored={(v) => { setRestoredBanner(v.is_restore_of_version_number); load(); }} />
      )}
      {tab === "agent" && <AgentTab project={project} readOnly={readOnly} onExecutionUpdate={handleExecutionUpdate} />}
      {tab === "connectionsLayers" && <ConnectionsLayersTab project={project} readOnly={readOnly} onProjectUpdated={setProject} />}
      {tab === "code" && (
        <Suspense fallback={<div className="card" style={{ padding: 16, color: "var(--text-muted)", fontSize: 12.5 }}>{t("medallion.code.loading")}</div>}>
          <CodeTab
            project={project} readOnly={readOnly} initialDatasetId={codeInitialDatasetId}
            onConsumedInitialDataset={() => setCodeInitialDatasetId(null)}
            onSynced={refreshWorkspaceState}
            prodBinding={prodBinding}
          />
        </Suspense>
      )}

      {previewData && (
        <div className="card" style={{ padding: 16, marginTop: 16 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
            <div className="field-label" style={{ margin: 0 }}>{t("medallion.generatedPreview")}</div>
            <button className="modal-close" onClick={() => setPreviewData(null)}>{Icon.x()}</button>
          </div>
          {previewData.warnings.map((w, i) => (
            <div key={i} className="error-banner" style={{ background: "rgba(229,114,0,.08)", borderColor: "rgba(229,114,0,.3)", color: "var(--ember-600)" }}>{Icon.warn()}<span>{w}</span></div>
          ))}
          {Object.entries(previewData.dbt_sql).map(([path, content]) => (
            <div key={path} style={{ marginBottom: 14 }}>
              <div style={{ fontFamily: "var(--font-m)", fontSize: 11.5, color: "var(--text-muted)", marginBottom: 4 }}>{path}</div>
              <pre style={{ fontFamily: "var(--font-m)", fontSize: 11.5, whiteSpace: "pre-wrap", background: "var(--bg)", padding: 10, borderRadius: 8, maxHeight: 180, overflowY: "auto" }}>{content}</pre>
            </div>
          ))}
          {Object.entries(previewData.python_tasks || {}).map(([name, content]) => (
            <div key={name} style={{ marginBottom: 14 }}>
              <div style={{ fontFamily: "var(--font-m)", fontSize: 11.5, color: "var(--text-muted)", marginBottom: 4 }}>{t("medallion.mlNode", { name })}</div>
              <pre style={{ fontFamily: "var(--font-m)", fontSize: 11.5, whiteSpace: "pre-wrap", background: "var(--bg)", padding: 10, borderRadius: 8, maxHeight: 180, overflowY: "auto" }}>{content}</pre>
            </div>
          ))}
          <div style={{ fontFamily: "var(--font-m)", fontSize: 11.5, color: "var(--text-muted)", marginBottom: 4 }}>{t("medallion.dagAirflow")}</div>
          <pre style={{ fontFamily: "var(--font-m)", fontSize: 11.5, whiteSpace: "pre-wrap", background: "var(--bg)", padding: 10, borderRadius: 8, maxHeight: 300, overflowY: "auto" }}>{previewData.dag_py}</pre>
        </div>
      )}

      {panel && selectedOrigin && (
        <OriginPanel origin={selectedOrigin} project={project} previewDatasetId={originPreviewDatasetId} onClose={() => setPanel(null)} readOnly={readOnly} />
      )}

      {panel && !selectedOrigin && (
        <DatasetPanel
          project={project}
          datasets={datasets}
          dataset={selectedDataset}
          defaultLayer={panel.defaultLayer}
          initialTab={panel.openTab}
          prefill={panel.prefill}
          sources={sources}
          onClose={() => { setPanel(null); loadPublications(); loadDashboards(); }}
          onSaved={onDatasetSaved}
          onDeleted={onDatasetDeleted}
          onStructurationSaved={() => { fetchLineage().then(setLineage); medallionApi.listDatasets(id).then(setDatasets); }}
          readOnly={readOnly}
          onViewCode={(datasetId) => { setPanel(null); setCodeInitialDatasetId(datasetId); setTab("code"); }}
        />
      )}

      {!readOnly && buildImpact && (
        <BuildImpactModal impact={buildImpact} busy={building} onClose={() => setBuildImpact(null)} onConfirm={() => handleBuild(true)} />
      )}

      {!readOnly && importWizardOpen && (
        <ImportWizardDrawer onClose={() => setImportWizardOpen(false)} onAnalyzed={handleImportAnalyzed} />
      )}

      {!readOnly && bulkImportOpen && (
        <BulkImportWizard
          project={project}
          sources={sources}
          onClose={() => setBulkImportOpen(false)}
          onImported={async () => { showToast(t("medallion.bulkImport.doneToast")); await load(); }}
        />
      )}

      {!readOnly && flowDatasetIds != null && (
        <FlowCopyConfirmModal
          project={project} datasetIds={flowDatasetIds} sources={sources}
          onClose={() => setFlowDatasetIds(null)}
          onCopied={(targetProject) => { setFlowDatasetIds(null); showToast(t("medallion.flowCopy.copySuccess")); navigate(`/medallion/${targetProject.id}`); }}
          onCreated={(createdProject) => { setFlowDatasetIds(null); showToast(t("medallion.flowCopy.copySuccess")); navigate(`/medallion/${createdProject.id}`); }}
        />
      )}

      {!readOnly && importValidating && (
        <SchemaValidationModal
          fileImport={importValidating}
          onClose={() => setImportValidating(null)}
          onValidated={handleImportValidated}
        />
      )}

      {!readOnly && preflight && (
        <RunPreflightModal
          project={project}
          target={preflight.target}
          onClose={() => setPreflight(null)}
          onConfirm={() => { const { onConfirm } = preflight; setPreflight(null); onConfirm(); }}
        />
      )}

      {promotionOpen && (
        <PromotionDrawer
          project={project}
          onClose={() => setPromotionOpen(false)}
          onPromoted={() => loadPromotionEligibility()}
        />
      )}

      {structurationTargetId != null && (() => {
        const structurationDataset = datasets.find((d) => d.id === structurationTargetId);
        return structurationDataset ? (
          <StructurationPopup
            project={project} dataset={structurationDataset} stage={structurationStage} guided={structurationGuided}
            onFinish={onStructurationSaved}
            onClose={() => { setStructurationTargetId(null); setStructurationStage(null); setStructurationGuided(false); }}
          />
        ) : null;
      })()}

      {silverPreviewTarget != null && (() => {
        const bronzeDataset = datasets.find((d) => d.id === silverPreviewTarget.datasetId);
        return bronzeDataset ? (
          <SilverPreviewPopup
            project={project} bronzeDatasetId={bronzeDataset.id} bronzeName={bronzeDataset.name} stage={silverPreviewTarget.stage}
            onClose={() => setSilverPreviewTarget(null)}
          />
        ) : null;
      })()}
    </>
  );
}
