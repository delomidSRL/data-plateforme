import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import * as medallionApi from "../../../api/medallion.js";
import { useToast } from "../../../context/ToastContext.jsx";
import { Icon } from "../../../components/icons.jsx";
import useFlowWorkspaceShortcuts from "../../../hooks/useFlowWorkspaceShortcuts.js";
import Explorer from "./Explorer.jsx";
import CanvasTabBar from "./CanvasTabBar.jsx";
import Breadcrumb from "./Breadcrumb.jsx";
import FlowCanvas from "./FlowCanvas.jsx";
import CommandPalette from "./CommandPalette.jsx";
import NewCanvasModal from "./NewCanvasModal.jsx";
import RenameFlowModal from "./RenameFlowModal.jsx";
import DeleteFlowModal from "./DeleteFlowModal.jsx";
import FlowParamsModal from "./FlowParamsModal.jsx";
import FlowNodeBindingsModal from "./FlowNodeBindingsModal.jsx";
import CopyCanvasModal from "./CopyCanvasModal.jsx";
import MoveNodeToCanvasModal from "./MoveNodeToCanvasModal.jsx";
import MoveNodesToCanvasModal from "./MoveNodesToCanvasModal.jsx";
import FlowValidateModal from "./FlowValidateModal.jsx";
import NewFlowFolderModal from "./NewFlowFolderModal.jsx";
import RenameFlowFolderModal from "./RenameFlowFolderModal.jsx";
import MoveFlowFolderModal from "./MoveFlowFolderModal.jsx";
import DeleteFlowFolderModal from "./DeleteFlowFolderModal.jsx";
import RenameLayerGroupModal from "./RenameLayerGroupModal.jsx";

// Module 21 étape 3 — shell racine du Workspace de flux (remplace l'ancien onglet canvas unique,
// décision 10 du plan). Possède flows/layers/connections (chargés une fois), un graphCache
// (Map flowId→FlowGraphOut, chargement à la demande — décision 6), les onglets façon IDE avec
// historique de drill-down par onglet en mémoire (décision 14) et persistance localStorage de
// la LISTE des onglets + l'onglet actif seulement (décision 3 — le viewport, décision 2, et
// l'historique de drill-down restent en mémoire, perdus au rechargement, ce qui est voulu).
export default function FlowWorkspace({
  project, datasets = [], readOnly = false, initialFlowId, initialNodeId, onOpenDataset,
  onOpenStructuration, onCreateStandardized, onCreateAnnotated, onCreateValidated, onCreateQuarantine,
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const showToast = useToast();
  const storageKey = `medallion.flowWorkspace.tabs.${project.id}`;
  const [contextMenu, setContextMenu] = useState(null);
  const [activeModal, setActiveModal] = useState(null);
  // Sélection multiple de nœuds sur le canvas actif (rectangle Shift+glisser ou Ctrl/Cmd+clic,
  // voir FlowCanvas.jsx) — nœuds bruts (kind/dataset_id/is_ghost), vidée au changement d'onglet
  // ci-dessous pour ne jamais proposer de déplacer des nœuds d'un canvas qui n'est plus affiché.
  const [selectedNodes, setSelectedNodes] = useState([]);
  // Erreur inline près du canvas (décision 8) — réutilisée pour tout échec de mutation ponctuelle
  // sans modale dédiée (glisser-déposer, "Dupliquer").
  const [actionError, setActionError] = useState(null);
  // Module 21 étape 3, étape de construction 8 — routage profond. Base selon la variante admin
  // en lecture seule (même pattern que readOnly aujourd'hui, décision 15 du plan).
  const basePath = readOnly ? `/medallion/overview/${project.id}` : `/medallion/${project.id}`;
  const [centeredNodeId, setCenteredNodeId] = useState(initialNodeId ?? null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const appliedDeepLinkRef = useRef(false);

  const [flows, setFlows] = useState([]);
  const [layers, setLayers] = useState([]);
  const [layerGroups, setLayerGroups] = useState([]);
  const [connections, setConnections] = useState([]);
  const [folders, setFolders] = useState([]);
  const [loadError, setLoadError] = useState(null);

  // Module 21 extension — sous-dossiers : replis de l'explorateur (couches ET dossiers, même
  // Set) persistés en localStorage, clé dédiée par projet (décision 6 du plan). Déplacé ici
  // depuis l'état local d'Explorer.jsx pour survivre au rechargement de page.
  const explorerCollapsedKey = `medallion.flowWorkspace.explorerCollapsed.${project.id}`;
  const [collapsedGroups, setCollapsedGroups] = useState(() => {
    try {
      const raw = localStorage.getItem(explorerCollapsedKey);
      return raw ? new Set(JSON.parse(raw)) : new Set();
    } catch {
      return new Set();
    }
  });
  const toggleExplorerGroup = (key) => {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key); else next.add(key);
      try { localStorage.setItem(explorerCollapsedKey, JSON.stringify([...next])); } catch { /* non bloquant */ }
      return next;
    });
  };

  const [tabs, setTabs] = useState([]);
  const [activeTabIndex, setActiveTabIndex] = useState(0);
  const initializedTabsRef = useRef(false);
  const nextTabIdRef = useRef(0);

  const [graphCache, setGraphCache] = useState(() => new Map());
  const [graphErrors, setGraphErrors] = useState(() => new Map());
  const pendingFetchesRef = useRef(new Set());
  // Décision 2 — en mémoire seulement, par flowId (pas par onglet) : deux onglets sur le même
  // flux partagent le dernier viewport connu, exactement comme nommé dans le plan.
  const viewportByFlowIdRef = useRef(new Map());

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [flowsList, layersList, layerGroupsList, connectionsList, foldersList] = await Promise.all([
          medallionApi.listFlows(project.id), medallionApi.listLayers(project.id), medallionApi.listLayerGroups(project.id),
          medallionApi.listConnections(project.id), medallionApi.listFolders(project.id),
        ]);
        if (!cancelled) { setFlows(flowsList); setLayers(layersList); setLayerGroups(layerGroupsList); setConnections(connectionsList); setFolders(foldersList); }
      } catch (err) {
        if (!cancelled) setLoadError(err.message);
      }
    })();
    return () => { cancelled = true; };
  }, [project.id]);

  // Initialise les onglets une fois les flux chargés — restauration localStorage défensive :
  // une valeur corrompue, absente, ou référençant des flux supprimés depuis ne doit jamais
  // faire planter la page, juste retomber sur le Master Flow projet.
  useEffect(() => {
    if (initializedTabsRef.current || flows.length === 0) return;
    initializedTabsRef.current = true;
    const validIds = new Set(flows.map((f) => f.id));
    let restored = null;
    try {
      const raw = localStorage.getItem(storageKey);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed?.tabIds)) {
          const kept = parsed.tabIds.filter((id) => validIds.has(id));
          if (kept.length > 0) restored = { tabIds: kept, activeIndex: parsed.activeIndex };
        }
      }
    } catch { /* corrompu — on retombe sur le défaut ci-dessous */ }

    const projectMasterId = flows.find((f) => f.scope === "project_master")?.id;
    const tabIds = restored?.tabIds ?? (projectMasterId != null ? [projectMasterId] : []);
    nextTabIdRef.current = tabIds.length;
    setTabs(tabIds.map((flowId, i) => ({ id: i, history: [flowId], historyIndex: 0 })));
    const rawActive = restored?.activeIndex;
    const safeActive = typeof rawActive === "number" && rawActive >= 0 && rawActive < tabIds.length ? rawActive : 0;
    setActiveTabIndex(safeActive);
  }, [flows, storageKey]);

  useEffect(() => {
    if (!initializedTabsRef.current || tabs.length === 0) return;
    try {
      localStorage.setItem(storageKey, JSON.stringify({ tabIds: tabs.map((t) => t.history[t.historyIndex]), activeIndex: activeTabIndex }));
    } catch { /* stockage indisponible — non bloquant, les onglets ne survivront pas au rechargement */ }
  }, [tabs, activeTabIndex, storageKey]);

  const ensureGraphLoaded = (flowId) => {
    if (flowId == null || graphCache.has(flowId) || pendingFetchesRef.current.has(flowId)) return;
    pendingFetchesRef.current.add(flowId);
    medallionApi.getFlowGraph(project.id, flowId)
      .then((graph) => {
        setGraphCache((prev) => {
          const next = new Map(prev);
          next.set(flowId, graph);
          return next;
        });
        setGraphErrors((prev) => {
          if (!prev.has(flowId)) return prev;
          const next = new Map(prev);
          next.delete(flowId);
          return next;
        });
      })
      // Un nœud FLOW replié dont le flux référencé échoue reste juste "…" (best-effort) — mais si
      // c'est LE flux actif de l'onglet qui échoue (ex. lien profond obsolète vers un flux
      // supprimé), on le signale au lieu de laisser un spinner infini (voir le rendu plus bas).
      .catch((err) => {
        setGraphErrors((prev) => {
          const next = new Map(prev);
          next.set(flowId, err.message);
          return next;
        });
      })
      .finally(() => { pendingFetchesRef.current.delete(flowId); });
  };

  const activeTab = tabs[activeTabIndex] ?? null;
  const activeFlowId = activeTab ? activeTab.history[activeTab.historyIndex] : null;

  useEffect(() => {
    if (activeFlowId != null) ensureGraphLoaded(activeFlowId);
    setSelectedNodes([]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeFlowId]);

  // Module 21 — correctif pré-recette, point 5 : statut en direct des nœuds du canvas VISIBLE
  // uniquement (décision explicite — pas de polling pour les onglets en arrière-plan). Même
  // mécanisme que ProjectDetail.jsx (poll .../node-status en boucle via setTimeout auto-replanifié
  // jusqu'à état terminal), mais par flowId plutôt que par run global projet, et avec en plus une
  // "découverte" best-effort : si on ouvre/revient sur un onglet sans avoir nous-mêmes déclenché
  // de run depuis cette session (RUN déclenché ailleurs — bouton RUN d'un nœud, onglet Runs, cron,
  // watch), on retrouve le run project-wide le plus récent encore non terminal et on s'y raccroche.
  // Limite assumée : si deux runs tournent en même temps sur deux canvas différents du même
  // projet, seul le plus récent des deux est retrouvé par la découverte (RunOut n'expose pas
  // node_plan — rien ne permet de savoir depuis le frontend lequel cible quel canvas avant de
  // l'avoir interrogé) ; sans impact visuel si c'est le mauvais (aucun des node_key ne matche
  // alors les datasets de CE canvas, donc aucune fausse couleur, juste pas de statut affiché.
  const [flowRunStatus, setFlowRunStatus] = useState(() => new Map()); // flowId -> { runId, nodes }
  const activeFlowIdRef = useRef(null);
  const trackedRunIdRef = useRef(new Map()); // flowId -> runId suivi (déclenché ici ou découvert)
  const discoveryAttemptedRef = useRef(new Set()); // flowId déjà sondés une fois (pas de re-poll listRuns en boucle)
  const flowRunPollTimerRef = useRef(null);

  const pollFlowRunStatus = (flowId, runId) => {
    medallionApi.getRunNodeStatus(project.id, runId).then((res) => {
      setFlowRunStatus((prev) => {
        const next = new Map(prev);
        next.set(flowId, { runId, nodes: res.nodes });
        return next;
      });
      const terminal = res.run_state === "success" || res.run_state === "failed";
      if (!terminal && activeFlowIdRef.current === flowId) {
        flowRunPollTimerRef.current = setTimeout(() => pollFlowRunStatus(flowId, runId), 2500);
      }
    }).catch(() => {
      if (activeFlowIdRef.current === flowId) {
        flowRunPollTimerRef.current = setTimeout(() => pollFlowRunStatus(flowId, runId), 4000);
      }
    });
  };

  useEffect(() => {
    activeFlowIdRef.current = activeFlowId;
    if (flowRunPollTimerRef.current) { clearTimeout(flowRunPollTimerRef.current); flowRunPollTimerRef.current = null; }
    if (activeFlowId == null) return;
    const tracked = trackedRunIdRef.current.get(activeFlowId);
    if (tracked != null) { pollFlowRunStatus(activeFlowId, tracked); return; }
    if (discoveryAttemptedRef.current.has(activeFlowId)) return;
    discoveryAttemptedRef.current.add(activeFlowId);
    medallionApi.listRuns(project.id).then((runs) => {
      if (activeFlowIdRef.current !== activeFlowId) return;
      const live = runs.find((r) => r.state === "queued" || r.state === "running");
      if (live) {
        trackedRunIdRef.current.set(activeFlowId, live.id);
        pollFlowRunStatus(activeFlowId, live.id);
      }
    }).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeFlowId]);
  useEffect(() => () => { if (flowRunPollTimerRef.current) clearTimeout(flowRunPollTimerRef.current); }, []);

  // Applique le lien profond (/flows/:flowId, ?node=) une seule fois, par-dessus les onglets
  // déjà restaurés depuis localStorage : réutilise un onglet existant sur ce flux s'il y en a
  // un, sinon en ouvre un nouveau — ne remplace jamais l'ensemble des onglets ouverts.
  useEffect(() => {
    if (appliedDeepLinkRef.current || !initializedTabsRef.current || tabs.length === 0) return;
    appliedDeepLinkRef.current = true;
    if (initialFlowId == null) return;
    const existingIndex = tabs.findIndex((tab) => tab.history[tab.historyIndex] === initialFlowId);
    if (existingIndex !== -1) setActiveTabIndex(existingIndex);
    else openNewTab(initialFlowId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tabs]);

  // Décision 4 — seul l'onglet actif est reflété dans l'URL (replace, jamais push : pas une
  // entrée d'historique navigateur par pan/tab-switch, Alt+←/→ gère déjà la navigation interne).
  useEffect(() => {
    if (activeFlowId == null) return;
    const qs = centeredNodeId != null ? `?node=${centeredNodeId}` : "";
    navigate(`${basePath}/flows/${activeFlowId}${qs}`, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeFlowId, centeredNodeId]);

  // Navigation unifiée (clic Explorer, fil d'Ariane, drill-down même onglet) : si le flux cible
  // est déjà un ancêtre dans l'historique de cet onglet, on y revient simplement (comme un
  // retour arrière) ; sinon on tronque le "redo" au-delà du curseur actuel et on empile.
  const navigateTo = (tabIndex, flowId) => {
    setTabs((prev) => prev.map((tab, i) => {
      if (i !== tabIndex) return tab;
      const existingIdx = tab.history.lastIndexOf(flowId);
      if (existingIdx !== -1 && existingIdx <= tab.historyIndex) return { ...tab, historyIndex: existingIdx };
      const truncated = tab.history.slice(0, tab.historyIndex + 1);
      return { ...tab, history: [...truncated, flowId], historyIndex: truncated.length };
    }));
  };

  const openNewTab = (flowId) => {
    const id = nextTabIdRef.current++;
    setTabs((prev) => {
      const next = [...prev, { id, history: [flowId], historyIndex: 0 }];
      setActiveTabIndex(next.length - 1);
      return next;
    });
  };

  // Palette Ctrl+K sur un résultat dataset — un dataset n'a pas de pointeur direct vers son
  // canvas (c'est le FlowNode qui porte ce lien), donc on parcourt les canvas enfants du projet
  // à la demande (pas d'index construit par avance) jusqu'à trouver le nœud qui le référence.
  const resolveAndOpenDataset = async (datasetId, { newTab = false } = {}) => {
    const childFlows = flows.filter((f) => f.scope === "child");
    for (const childFlow of childFlows) {
      let graph = graphCache.get(childFlow.id);
      if (!graph) {
        try {
          graph = await medallionApi.getFlowGraph(project.id, childFlow.id);
          setGraphCache((prev) => {
            const next = new Map(prev);
            next.set(childFlow.id, graph);
            return next;
          });
        } catch {
          continue; // un canvas illisible ne doit pas bloquer la recherche des autres
        }
      }
      const node = graph.nodes.find((n) => n.kind === "DATASET" && n.dataset_id === datasetId);
      if (node) {
        if (newTab) openNewTab(childFlow.id); else navigateTo(activeTabIndex, childFlow.id);
        setCenteredNodeId(node.id);
        return;
      }
    }
  };

  // Glisser-déposer Explorateur → canvas (étape de construction 10, décision 8) — n'altère que
  // le flux ACTIF (FlowCanvas ne permet le drop que si son scope est project_master/layer_master,
  // voir FlowCanvas.jsx), jamais le flux glissé lui-même.
  const handleDropFlowNode = async (refFlowId, x, y) => {
    if (activeFlowId == null) return;
    setActionError(null);
    try {
      await medallionApi.createFlowNode(project.id, activeFlowId, { kind: "FLOW", ref_flow_id: refFlowId, x, y });
      const graph = await medallionApi.getFlowGraph(project.id, activeFlowId);
      setGraphCache((prev) => {
        const next = new Map(prev);
        next.set(activeFlowId, graph);
        return next;
      });
    } catch (err) {
      setActionError(err.message);
    }
  };

  // Module 21 étape 4 §12 — "Exécuter ce flux" : même convention d'erreur inline que le reste
  // du workspace (pas de modale pour ça), succès signalé par un toast (comme les autres actions
  // de run/déclenchement ailleurs dans l'app).
  const handleRunFlow = async (flowId) => {
    setActionError(null);
    try {
      const run = await medallionApi.runFlow(project.id, flowId);
      showToast(t("medallion.flowWorkspace.runFlow.started"));
      trackedRunIdRef.current.set(flowId, run.id);
      discoveryAttemptedRef.current.add(flowId);
      if (flowRunPollTimerRef.current) clearTimeout(flowRunPollTimerRef.current);
      if (activeFlowIdRef.current === flowId) pollFlowRunStatus(flowId, run.id);
    } catch (err) {
      setActionError(err.message);
    }
  };

  // Module 21 — correctif pré-recette, point 3 : recharge le graphe actif après toute mutation
  // de nœuds/arêtes (créer/supprimer une arête, retirer/déplacer/supprimer un nœud) — même
  // convention que handleDropFlowNode ci-dessus, pas de diff incrémental côté client.
  const reloadActiveGraph = async () => {
    if (activeFlowId == null) return;
    const graph = await medallionApi.getFlowGraph(project.id, activeFlowId);
    setGraphCache((prev) => {
      const next = new Map(prev);
      next.set(activeFlowId, graph);
      return next;
    });
  };

  // Réorganisation Erasmus / §0 suite — la chaîne "+" (ProjectDetail.jsx) crée ses datasets via
  // DatasetPanel/StructurationPanel, pas via ce fichier : `datasets` change d'identité à chaque
  // onDatasetSaved/onStructurationSaved, ce qui recharge le canvas actif pour que le nouveau
  // nœud apparaisse sans changer d'onglet — même convention "pas de diff incrémental, on
  // recharge" que reloadActiveGraph() partout ailleurs dans ce fichier.
  useEffect(() => {
    reloadActiveGraph();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [datasets]);

  const handleCreateEdge = async (fromNodeId, toNodeId) => {
    if (activeFlowId == null) return;
    setActionError(null);
    try {
      await medallionApi.createFlowEdge(project.id, activeFlowId, { from_node_id: Number(fromNodeId), to_node_id: Number(toNodeId) });
      await reloadActiveGraph();
    } catch (err) {
      setActionError(err.message);
    }
  };

  const handleDeleteEdge = async (edge) => {
    if (activeFlowId == null) return;
    if (!window.confirm(t("medallion.flowWorkspace.edge.deleteConfirm"))) return;
    setActionError(null);
    try {
      await medallionApi.deleteFlowEdge(project.id, activeFlowId, edge.id);
      await reloadActiveGraph();
    } catch (err) {
      setActionError(err.message);
    }
  };

  const handleNodeContextMenu = (event, node) => {
    setContextMenu({ x: event.clientX, y: event.clientY, target: { kind: "node", node } });
  };

  const handleDetachNode = async (node) => {
    setContextMenu(null);
    if (activeFlowId == null) return;
    setActionError(null);
    try {
      await medallionApi.detachFlowNode(project.id, activeFlowId, node.id);
      await reloadActiveGraph();
    } catch (err) {
      setActionError(err.message);
    }
  };

  const handleDeleteNode = async (node) => {
    setContextMenu(null);
    if (activeFlowId == null) return;
    if (!window.confirm(t("medallion.flowWorkspace.contextMenu.deleteNodeConfirm"))) return;
    setActionError(null);
    try {
      await medallionApi.deleteFlowNode(project.id, activeFlowId, node.id);
      await reloadActiveGraph();
    } catch (err) {
      setActionError(err.message);
    }
  };

  const handleValidateFlow = async () => {
    if (activeFlowId == null) return;
    setActionError(null);
    try {
      const result = await medallionApi.validateFlow(project.id, activeFlowId);
      if (result.ok) showToast(t("medallion.flowWorkspace.validate.ok"));
      else setActiveModal({ type: "validate", result });
    } catch (err) {
      setActionError(err.message);
    }
  };

  const handleDuplicateFlow = async (flowId) => {
    setContextMenu(null);
    setActionError(null);
    try {
      const dup = await medallionApi.duplicateFlow(project.id, flowId);
      setFlows((prev) => [...prev, dup]);
      showToast(t("medallion.flowWorkspace.contextMenu.duplicated"));
    } catch (err) {
      setActionError(err.message);
    }
  };

  const handleFlowCreated = (flow) => {
    setFlows((prev) => [...prev, flow]);
    setActiveModal(null);
    showToast(t("medallion.flowWorkspace.newCanvasModal.created"));
  };

  const handleFlowRenamed = (flow) => {
    setFlows((prev) => prev.map((f) => (f.id === flow.id ? flow : f)));
    setActiveModal(null);
    showToast(t("medallion.flowWorkspace.renameModal.renamed"));
  };

  const handleFlowDeleted = (deletedId) => {
    setFlows((prev) => prev.filter((f) => f.id !== deletedId));
    setGraphCache((prev) => {
      if (!prev.has(deletedId)) return prev;
      const next = new Map(prev);
      next.delete(deletedId);
      return next;
    });
    setTabs((prev) => prev.map((tab) => {
      const idx = tab.history.lastIndexOf(deletedId);
      if (idx === -1 || idx !== tab.historyIndex) return tab;
      if (tab.historyIndex > 0) return { ...tab, historyIndex: tab.historyIndex - 1 };
      return { ...tab, history: projectMasterId != null ? [projectMasterId] : [], historyIndex: 0 };
    }));
    setActiveModal(null);
    showToast(t("medallion.flowWorkspace.deleteModal.deleted"));
  };

  // Module 21 extension — sous-dossiers : création/renommage/déplacement/suppression,
  // callbacks des modales dédiées (même convention que handleFlowCreated/Renamed/Deleted
  // ci-dessus — mise à jour optimiste de l'état local, pas de re-fetch complet).
  const handleFolderCreated = (folder) => {
    setFolders((prev) => [...prev, folder]);
    setActiveModal(null);
    showToast(t("medallion.flowWorkspace.folderModal.created"));
  };

  const handleFolderRenamed = (folder) => {
    setFolders((prev) => prev.map((f) => (f.id === folder.id ? folder : f)));
    setActiveModal(null);
    showToast(t("medallion.flowWorkspace.folderModal.renamed"));
  };

  const handleFolderMoved = (folder) => {
    setFolders((prev) => prev.map((f) => (f.id === folder.id ? folder : f)));
    setActiveModal(null);
    showToast(t("medallion.flowWorkspace.folderModal.moved"));
  };

  // Suppression d'un dossier : son contenu (sous-dossiers ET canvas) remonte explicitement au
  // parent côté backend (flow_folders.delete_folder) — reflété ici sans re-fetch, en réassignant
  // parent_id/folder_id localement, même esprit que handleFlowDeleted ci-dessus.
  const handleFolderDeleted = (deletedId) => {
    const deleted = folderById.get(deletedId);
    const parentId = deleted?.parent_id ?? null;
    setFolders((prev) => prev.filter((f) => f.id !== deletedId).map((f) => (f.parent_id === deletedId ? { ...f, parent_id: parentId } : f)));
    setFlows((prev) => prev.map((f) => (f.folder_id === deletedId ? { ...f, folder_id: parentId } : f)));
    setActiveModal(null);
    showToast(t("medallion.flowWorkspace.folderModal.deleted"));
  };

  // Extension M21 — "Synchroniser les arêtes depuis la lignée" : répare d'un coup tous les
  // canvas enfants existants (bouton visible même sans sélection), puis vide tout le cache de
  // graphes puisque plusieurs canvas peuvent avoir changé, pas seulement l'onglet actif.
  const [syncingLineage, setSyncingLineage] = useState(false);
  const handleSyncLineageEdges = async () => {
    setSyncingLineage(true);
    setActionError(null);
    try {
      const result = await medallionApi.syncLineageEdges(project.id);
      setGraphCache(new Map());
      showToast(t("medallion.flowWorkspace.syncLineage.done", { count: result.edges_created }));
    } catch (err) {
      setActionError(err.message);
    } finally {
      setSyncingLineage(false);
    }
  };

  const handleRunFolder = async (folderId) => {
    setContextMenu(null);
    setActionError(null);
    try {
      await medallionApi.runFolder(project.id, folderId);
      showToast(t("medallion.flowWorkspace.runFlow.started"));
    } catch (err) {
      setActionError(err.message);
    }
  };

  const handleDeleteLayerGroup = async (group) => {
    setContextMenu(null);
    if (!group || !window.confirm(t("medallion.connectionsLayers.groups.deleteConfirm", { name: group.name }))) return;
    setActionError(null);
    try {
      await medallionApi.deleteLayerGroup(project.id, group.id);
      setLayerGroups((prev) => prev.filter((g) => g.id !== group.id));
      setLayers((prev) => prev.map((l) => (l.group_id === group.id ? { ...l, group_id: null } : l)));
    } catch (err) {
      setActionError(err.message);
    }
  };

  // Glisser-déposer de réorganisation (canvas/dossier → dossier ou racine de couche) — garde
  // côté client la contrainte "jamais de changement de couche" (le backend ne la vérifie même
  // pas pour folder_id=null puisqu'un flux sans dossier n'a par définition pas de couche à
  // comparer ; sans ce garde, déposer un canvas sur la racine d'une AUTRE couche le détacherait
  // silencieusement de son dossier d'origine sans le déplacer visuellement nulle part).
  const handleMoveExplorerItem = async (item, target) => {
    setActionError(null);
    try {
      if (item.itemType === "flow") {
        const flow = flowById.get(item.id);
        if (!flow || flow.layer_id !== target.layerId || flow.folder_id === target.folderId) return;
        const updated = await medallionApi.updateFlow(project.id, item.id, { folder_id: target.folderId });
        setFlows((prev) => prev.map((f) => (f.id === updated.id ? updated : f)));
      } else if (item.itemType === "folder") {
        const folder = folderById.get(item.id);
        if (!folder || folder.layer_id !== target.layerId || folder.id === target.folderId || folder.parent_id === target.folderId) return;
        const updated = await medallionApi.moveFolder(project.id, item.id, { parent_id: target.folderId, position: 0 });
        setFolders((prev) => prev.map((f) => (f.id === updated.id ? updated : f)));
      } else if (item.itemType === "layer" && "groupId" in target) {
        // Extension M21 (groupes de couches) — glisser une couche sur un nœud "layerGroup"
        // l'affecte à ce groupe (même route que le picker « Grouper… » de Connexions & Couches).
        // Garde explicite sur "groupId" in target : une couche déposée ailleurs (folder/racine
        // de couche, qui ne portent pas cette clé) ne doit jamais être traitée comme un
        // group-assign (target.groupId y serait undefined, donc un dégroupage accidentel).
        const layer = layerById.get(item.id);
        if (!layer || layer.group_id === target.groupId) return;
        const updated = await medallionApi.assignLayerToGroup(project.id, item.id, target.groupId);
        setLayers((prev) => prev.map((l) => (l.id === updated.id ? updated : l)));
      }
    } catch (err) {
      setActionError(err.message);
    }
  };

  // Drag-reorder (étape de construction 7) — l'onglet actif suit son contenu, pas sa position.
  const reorderTabs = (fromIndex, toIndex) => {
    setTabs((prev) => {
      const next = [...prev];
      const [moved] = next.splice(fromIndex, 1);
      next.splice(toIndex, 0, moved);
      return next;
    });
    setActiveTabIndex((prevActive) => {
      if (prevActive === fromIndex) return toIndex;
      if (fromIndex < prevActive && toIndex >= prevActive) return prevActive - 1;
      if (fromIndex > prevActive && toIndex <= prevActive) return prevActive + 1;
      return prevActive;
    });
  };

  const closeTab = (index) => {
    setTabs((prev) => {
      if (prev.length <= 1) return prev;
      const next = prev.filter((_, i) => i !== index);
      setActiveTabIndex((prevActive) => {
        if (index < prevActive) return prevActive - 1;
        if (index === prevActive) return Math.min(prevActive, next.length - 1);
        return prevActive;
      });
      return next;
    });
  };

  const flowById = useMemo(() => new Map(flows.map((f) => [f.id, f])), [flows]);
  const layerById = useMemo(() => new Map(layers.map((l) => [l.id, l])), [layers]);
  const layerGroupById = useMemo(() => new Map(layerGroups.map((g) => [g.id, g])), [layerGroups]);
  const folderById = useMemo(() => new Map(folders.map((f) => [f.id, f])), [folders]);
  const projectMasterId = useMemo(() => flows.find((f) => f.scope === "project_master")?.id ?? null, [flows]);

  const breadcrumbSegments = useMemo(() => {
    if (!activeTab) return [];
    const rootFlow = flowById.get(activeTab.history[0]);
    const segments = [{
      key: "project", label: project.name,
      onClick: projectMasterId != null ? () => navigateTo(activeTabIndex, projectMasterId) : undefined,
    }];
    if (rootFlow?.layer_id != null) {
      const layer = layerById.get(rootFlow.layer_id);
      if (layer) {
        const layerMaster = flows.find((f) => f.scope === "layer_master" && f.layer_id === layer.id);
        segments.push({
          key: `layer-${layer.id}`, label: layer.name,
          onClick: layerMaster ? () => navigateTo(activeTabIndex, layerMaster.id) : undefined,
        });
      }
    }
    for (let i = 0; i <= activeTab.historyIndex; i++) {
      const fid = activeTab.history[i];
      const flow = flowById.get(fid);
      segments.push({
        key: `hist-${i}-${fid}`, label: flow?.name || `#${fid}`,
        onClick: i < activeTab.historyIndex ? () => navigateTo(activeTabIndex, fid) : undefined,
      });
    }
    return segments;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, activeTabIndex, flowById, layerById, flows, project.name, projectMasterId]);

  const activeGraph = activeFlowId != null ? graphCache.get(activeFlowId) : null;
  // Seuls les nœuds DATASET non-fantômes sont déplaçables (même garde que le menu contextuel
  // mono-nœud ci-dessous) — un nœud FLOW/PROJECT dans la sélection ne bloque pas le bouton, il
  // est juste ignoré par MoveNodesToCanvasModal.
  const movableSelection = useMemo(() => selectedNodes.filter((n) => n.kind === "DATASET" && !n.is_ghost), [selectedNodes]);

  useFlowWorkspaceShortcuts({
    enabled: !!activeTab,
    onBack: () => setTabs((prev) => prev.map((tab, i) => (i !== activeTabIndex || tab.historyIndex <= 0) ? tab : { ...tab, historyIndex: tab.historyIndex - 1 })),
    onForward: () => setTabs((prev) => prev.map((tab, i) => (i !== activeTabIndex || tab.historyIndex >= tab.history.length - 1) ? tab : { ...tab, historyIndex: tab.historyIndex + 1 })),
    onOpenPalette: () => setPaletteOpen(true),
  });

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }} onClick={() => setContextMenu(null)}>
      {loadError && <div className="error-banner">{loadError}</div>}
      {tabs.length > 0 && (
        <CanvasTabBar tabs={tabs} activeIndex={activeTabIndex} flowById={flowById} onActivate={setActiveTabIndex} onClose={closeTab} onReorder={reorderTabs} />
      )}
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
        <Breadcrumb segments={breadcrumbSegments} />
        {!readOnly && (
          <button
            type="button" className="btn-ghost" style={{ padding: "4px 10px", fontSize: 11.5, flexShrink: 0 }}
            onClick={handleSyncLineageEdges} disabled={syncingLineage}
            title={t("medallion.flowWorkspace.syncLineage.hint")}
          >
            {Icon.flow()} {syncingLineage ? t("medallion.flowWorkspace.syncLineage.syncing") : t("medallion.flowWorkspace.syncLineage.button")}
          </button>
        )}
      </div>
      {actionError && (
        <div className="error-banner">
          {Icon.warn()}<span>{actionError}</span>
          <button type="button" className="btn-icon" style={{ marginLeft: "auto" }} onClick={() => setActionError(null)}>{Icon.x({ width: 12, height: 12 })}</button>
        </div>
      )}
      {!readOnly && movableSelection.length > 1 && (
        <div
          style={{
            display: "flex", alignItems: "center", gap: 10, padding: "6px 10px",
            background: "var(--surface)", border: "1px solid var(--border)", borderRadius: "var(--radius)",
          }}
        >
          <span style={{ fontSize: 12.5 }}>{t("medallion.flowWorkspace.node.selectionCount", { count: movableSelection.length })}</span>
          <button
            type="button" className="btn-primary" style={{ padding: "4px 10px", fontSize: 11.5 }}
            onClick={() => setActiveModal({ type: "moveNodes", nodes: movableSelection })}
          >
            {t("medallion.flowWorkspace.node.selectionMove")}
          </button>
          <button
            type="button" className="btn-icon" style={{ marginLeft: "auto" }} onClick={() => setSelectedNodes([])}
            title={t("medallion.flowWorkspace.node.selectionClear")}
          >
            {Icon.x({ width: 12, height: 12 })}
          </button>
        </div>
      )}
      <div style={{ display: "flex", gap: 12 }}>
        {!readOnly && (
          <Explorer
            layers={layers} layerGroups={layerGroups} flows={flows} connections={connections} folders={folders} activeFlowId={activeFlowId}
            collapsedGroups={collapsedGroups} onToggleGroup={toggleExplorerGroup} onMoveItem={handleMoveExplorerItem}
            onSelectFlow={(flowId, opts) => (opts?.newTab ? openNewTab(flowId) : navigateTo(activeTabIndex, flowId))}
            onContextMenu={(e, target) => setContextMenu({ x: e.clientX, y: e.clientY, target })}
          />
        )}
        <div style={{ flex: 1, minWidth: 0 }}>
          {!activeGraph ? (
            graphErrors.has(activeFlowId) ? (
              <div className="error-banner">{graphErrors.get(activeFlowId)}</div>
            ) : (
              <div style={{ padding: 24, color: "var(--text-muted)" }}>{t("common.loading")}</div>
            )
          ) : (
            <FlowCanvas
              key={activeFlowId}
              flow={activeGraph.flow} nodes={activeGraph.nodes} edges={activeGraph.edges}
              datasets={datasets} flows={flows} layers={layers}
              datasetRunStatus={flowRunStatus.get(activeFlowId)?.nodes}
              graphCache={graphCache} ensureGraphLoaded={ensureGraphLoaded}
              onDoubleClickFlowNode={(refFlowId, { newTab } = {}) => (newTab ? openNewTab(refFlowId) : navigateTo(activeTabIndex, refFlowId))}
              onDropFlowNode={readOnly ? undefined : handleDropFlowNode}
              onRunFlow={readOnly ? undefined : () => handleRunFlow(activeFlowId)}
              onOpenParams={readOnly ? undefined : () => setActiveModal({ type: "params", flow: activeGraph.flow })}
              onEditNodeBindings={readOnly ? undefined : (node) => setActiveModal({ type: "bindings", node, ownFlow: activeGraph.flow, refFlow: flowById.get(node.ref_flow_id) })}
              onCreateEdge={readOnly ? undefined : handleCreateEdge}
              onDeleteEdge={readOnly ? undefined : handleDeleteEdge}
              onNodeContextMenu={readOnly ? undefined : handleNodeContextMenu}
              onValidateFlow={readOnly ? undefined : handleValidateFlow}
              onOpenDataset={onOpenDataset}
              onOpenStructuration={readOnly ? undefined : onOpenStructuration}
              onCreateStandardized={readOnly ? undefined : onCreateStandardized}
              onCreateAnnotated={readOnly ? undefined : onCreateAnnotated}
              onCreateValidated={readOnly ? undefined : onCreateValidated}
              onCreateQuarantine={readOnly ? undefined : onCreateQuarantine}
              onSelectionChange={readOnly ? undefined : setSelectedNodes}
              defaultViewport={viewportByFlowIdRef.current.get(activeFlowId)}
              onMoveEnd={(viewport) => { viewportByFlowIdRef.current.set(activeFlowId, viewport); }}
              centerNodeId={centeredNodeId} onCenterDone={() => setCenteredNodeId(null)}
              readOnly={readOnly}
            />
          )}
        </div>
      </div>
      {paletteOpen && (
        <CommandPalette
          open={paletteOpen} onClose={() => setPaletteOpen(false)} flows={flows} datasets={datasets} folders={folders}
          onSelectFlow={(flowId, opts) => (opts?.newTab ? openNewTab(flowId) : navigateTo(activeTabIndex, flowId))}
          onSelectDataset={resolveAndOpenDataset}
        />
      )}

      {contextMenu && (
        <div
          onClick={(e) => e.stopPropagation()}
          style={{
            position: "fixed", top: contextMenu.y, left: contextMenu.x, zIndex: 200,
            background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 8,
            boxShadow: "0 12px 30px -10px rgba(21,27,33,.3)", padding: 4, minWidth: 190,
          }}
        >
          {contextMenu.target.kind === "flow" && (
            <>
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                onClick={() => { openNewTab(contextMenu.target.flowId); setContextMenu(null); }}
              >
                {Icon.externalLink()} {t("medallion.flowWorkspace.contextMenu.openNewTab")}
              </button>
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                onClick={() => { setActiveModal({ type: "rename", flow: flowById.get(contextMenu.target.flowId) }); setContextMenu(null); }}
              >
                {Icon.edit()} {t("medallion.flowWorkspace.contextMenu.rename")}
              </button>
              {contextMenu.target.scope === "child" && (
                <>
                  <button
                    type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                    onClick={() => handleDuplicateFlow(contextMenu.target.flowId)}
                  >
                    {Icon.flow()} {t("medallion.flowWorkspace.contextMenu.duplicate")}
                  </button>
                  <button
                    type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                    onClick={() => { setActiveModal({ type: "copyCanvas", flow: flowById.get(contextMenu.target.flowId) }); setContextMenu(null); }}
                  >
                    {Icon.share()} {t("medallion.flowWorkspace.contextMenu.copyTo")}
                  </button>
                  <button
                    type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px", color: "var(--danger)" }}
                    onClick={() => { setActiveModal({ type: "delete", flow: flowById.get(contextMenu.target.flowId) }); setContextMenu(null); }}
                  >
                    {Icon.trash()} {t("medallion.flowWorkspace.contextMenu.delete")}
                  </button>
                </>
              )}
            </>
          )}
          {contextMenu.target.kind === "layer" && (
            <>
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                onClick={() => { setActiveModal({ type: "newCanvas", layer: layerById.get(contextMenu.target.layerId) }); setContextMenu(null); }}
              >
                {Icon.plus()} {t("medallion.flowWorkspace.contextMenu.newCanvas")}
              </button>
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                onClick={() => { setActiveModal({ type: "newFolder", layer: layerById.get(contextMenu.target.layerId) }); setContextMenu(null); }}
              >
                {Icon.folder()} {t("medallion.flowWorkspace.contextMenu.newFolder")}
              </button>
            </>
          )}
          {contextMenu.target.kind === "folder" && (
            <>
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                onClick={() => { setActiveModal({ type: "renameFolder", folder: folderById.get(contextMenu.target.folderId) }); setContextMenu(null); }}
              >
                {Icon.edit()} {t("medallion.flowWorkspace.contextMenu.rename")}
              </button>
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                onClick={() => { setActiveModal({ type: "moveFolder", folder: folderById.get(contextMenu.target.folderId) }); setContextMenu(null); }}
              >
                {Icon.share()} {t("medallion.flowWorkspace.folderModal.moveTo")}
              </button>
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                onClick={() => handleRunFolder(contextMenu.target.folderId)}
              >
                {Icon.play()} {t("medallion.flowWorkspace.folderModal.run")}
              </button>
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px", color: "var(--danger)" }}
                onClick={() => { setActiveModal({ type: "deleteFolder", folder: folderById.get(contextMenu.target.folderId) }); setContextMenu(null); }}
              >
                {Icon.trash()} {t("medallion.flowWorkspace.contextMenu.delete")}
              </button>
            </>
          )}
          {contextMenu.target.kind === "layerGroup" && (
            <>
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                onClick={() => { setActiveModal({ type: "renameLayerGroup", group: layerGroupById.get(contextMenu.target.groupId) }); setContextMenu(null); }}
              >
                {Icon.edit()} {t("medallion.flowWorkspace.contextMenu.rename")}
              </button>
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px", color: "var(--danger)" }}
                onClick={() => handleDeleteLayerGroup(layerGroupById.get(contextMenu.target.groupId))}
              >
                {Icon.trash()} {t("medallion.flowWorkspace.contextMenu.delete")}
              </button>
            </>
          )}
          {contextMenu.target.kind === "node" && (
            <>
              {contextMenu.target.node.kind === "FLOW" && (
                <button
                  type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                  onClick={() => handleDetachNode(contextMenu.target.node)}
                >
                  {Icon.x({ width: 14, height: 14 })} {t("medallion.flowWorkspace.contextMenu.detachNode")}
                </button>
              )}
              {contextMenu.target.node.kind === "DATASET" && !contextMenu.target.node.is_ghost && (
                <button
                  type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px" }}
                  onClick={() => { setActiveModal({ type: "moveNode", node: contextMenu.target.node }); setContextMenu(null); }}
                >
                  {Icon.share()} {t("medallion.flowWorkspace.contextMenu.moveNode")}
                </button>
              )}
              <button
                type="button" className="btn-ghost" style={{ display: "block", width: "100%", textAlign: "left", padding: "6px 10px", color: "var(--danger)" }}
                onClick={() => handleDeleteNode(contextMenu.target.node)}
              >
                {Icon.trash()} {t("medallion.flowWorkspace.contextMenu.deleteNode")}
              </button>
            </>
          )}
        </div>
      )}

      {activeModal?.type === "newCanvas" && (
        <NewCanvasModal projectId={project.id} layer={activeModal.layer} onClose={() => setActiveModal(null)} onCreated={handleFlowCreated} />
      )}
      {activeModal?.type === "rename" && (
        <RenameFlowModal projectId={project.id} flow={activeModal.flow} onClose={() => setActiveModal(null)} onRenamed={handleFlowRenamed} />
      )}
      {activeModal?.type === "delete" && (
        <DeleteFlowModal projectId={project.id} flow={activeModal.flow} flowById={flowById} onClose={() => setActiveModal(null)} onDeleted={handleFlowDeleted} />
      )}
      {activeModal?.type === "copyCanvas" && (
        <CopyCanvasModal
          project={project} flow={activeModal.flow} layers={layers}
          onClose={() => setActiveModal(null)}
          onCopied={(target) => {
            setActiveModal(null);
            if (target.id === project.id) {
              medallionApi.listFlows(project.id).then(setFlows).catch(() => {});
              medallionApi.listLayers(project.id).then(setLayers).catch(() => {});
              showToast(t("medallion.flowWorkspace.copyCanvas.copied"));
            } else {
              showToast(t("medallion.flowWorkspace.copyCanvas.copied"));
              navigate(`/medallion/${target.id}`);
            }
          }}
        />
      )}
      {activeModal?.type === "params" && (
        <FlowParamsModal projectId={project.id} flow={activeModal.flow} onClose={() => setActiveModal(null)} />
      )}
      {activeModal?.type === "moveNode" && (
        <MoveNodeToCanvasModal
          project={project} node={activeModal.node} dataset={datasets.find((d) => d.id === activeModal.node.dataset_id)}
          currentFlowId={activeFlowId} flows={flows} layers={layers}
          onClose={() => setActiveModal(null)}
          onMoved={(targetFlowId) => {
            reloadActiveGraph();
            setGraphCache((prev) => {
              if (!prev.has(targetFlowId)) return prev;
              const next = new Map(prev);
              next.delete(targetFlowId);
              return next;
            });
            setActiveModal(null);
            showToast(t("medallion.flowWorkspace.node.moved"));
          }}
        />
      )}
      {activeModal?.type === "moveNodes" && (
        <MoveNodesToCanvasModal
          project={project} nodes={activeModal.nodes} datasets={datasets}
          currentFlowId={activeFlowId} flows={flows} layers={layers}
          onClose={() => setActiveModal(null)}
          onMoved={(targetFlowId, count) => {
            reloadActiveGraph();
            setGraphCache((prev) => {
              if (!prev.has(targetFlowId)) return prev;
              const next = new Map(prev);
              next.delete(targetFlowId);
              return next;
            });
            setSelectedNodes([]);
            setActiveModal(null);
            showToast(t("medallion.flowWorkspace.node.movedMany", { count }));
          }}
        />
      )}
      {activeModal?.type === "validate" && (
        <FlowValidateModal
          result={activeModal.result} onClose={() => setActiveModal(null)}
          onGoToNode={(nodeId) => { setActiveModal(null); setCenteredNodeId(nodeId); }}
        />
      )}
      {activeModal?.type === "newFolder" && (
        <NewFlowFolderModal projectId={project.id} layer={activeModal.layer} onClose={() => setActiveModal(null)} onCreated={handleFolderCreated} />
      )}
      {activeModal?.type === "renameFolder" && (
        <RenameFlowFolderModal projectId={project.id} folder={activeModal.folder} onClose={() => setActiveModal(null)} onRenamed={handleFolderRenamed} />
      )}
      {activeModal?.type === "moveFolder" && (
        <MoveFlowFolderModal projectId={project.id} folder={activeModal.folder} folders={folders} onClose={() => setActiveModal(null)} onMoved={handleFolderMoved} />
      )}
      {activeModal?.type === "deleteFolder" && (
        <DeleteFlowFolderModal projectId={project.id} folder={activeModal.folder} onClose={() => setActiveModal(null)} onDeleted={handleFolderDeleted} />
      )}
      {activeModal?.type === "renameLayerGroup" && (
        <RenameLayerGroupModal
          projectId={project.id} group={activeModal.group} onClose={() => setActiveModal(null)}
          onRenamed={(g) => { setLayerGroups((prev) => prev.map((x) => (x.id === g.id ? g : x))); setActiveModal(null); }}
        />
      )}
      {activeModal?.type === "bindings" && activeModal.refFlow && (
        <FlowNodeBindingsModal
          projectId={project.id} ownFlow={activeModal.ownFlow} node={activeModal.node} refFlow={activeModal.refFlow}
          onClose={() => setActiveModal(null)}
          onSaved={(updatedNode) => {
            setGraphCache((prev) => {
              const graph = prev.get(activeModal.ownFlow.id);
              if (!graph) return prev;
              const next = new Map(prev);
              next.set(activeModal.ownFlow.id, { ...graph, nodes: graph.nodes.map((n) => (n.id === updatedNode.id ? updatedNode : n)) });
              return next;
            });
            setActiveModal(null);
          }}
        />
      )}
    </div>
  );
}
