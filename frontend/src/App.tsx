import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import {
  Activity,
  ArrowLeft,
  FolderGit2,
  PanelRight,
  X,
  Loader2,
  BookOpen,
  GitBranch,
  History,
  MessageSquare,
  Network,
} from "lucide-react";
import { LandingPage } from "./components/LandingPage";
import { Modal } from "./components/Modal";
import { useMediaQuery } from "./hooks/useMediaQuery";
import * as api from "./api/client";
import { ChatbotDrawer } from "./components/ChatbotDrawer";
import { CodeHealthPanel } from "./components/CodeHealthPanel";
import { CommitInspector } from "./components/CommitInspector";
import { CommitMetroGraph } from "./components/CommitMetroGraph";
import {
  EvolutionStudioPanel,
  type EvolutionSubView,
} from "./components/EvolutionStudioPanel";
import { LearningPathPanel } from "./components/LearningPathPanel";
import { ModuleInspector } from "./components/ModuleInspector";
import { RepoIngestionBar } from "./components/RepoIngestionBar";
import { SettingsPopover } from "./components/SettingsPopover";
import type {
  AuthorFacet,
  BranchInfo,
  ChatMessage,
  CodeHealthResponse,
  CommitDetail,
  CommitListFilters,
  CommitSummary,
  DependencyGranularity,
  DependencyGraphResponse,
  ExplanationResult,
  ExplorerScope,
  IngestionProgressEvent,
  LLMSettingsResponse,
  RepoSummary,
  ResolvedCommitRange,
  WorkspaceTab,
} from "./types/explorer";

const DependencyMap = lazy(() => import("./components/DependencyMap").then(module => ({ default: module.DependencyMap })));

const TABS: Array<{ id: WorkspaceTab; label: string; icon: typeof GitBranch }> = [
  { id: "graph", label: "Graph", icon: GitBranch },
  { id: "dependencies", label: "Dependency Map", icon: Network },
  { id: "health", label: "Code Health", icon: Activity },
  { id: "evolution", label: "Evolution", icon: History },
  { id: "learning", label: "Learning Path", icon: BookOpen },
];

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

function formatScopeLabel(scope: ExplorerScope): string {
  switch (scope.type) {
    case "repo":
      return "Repository-wide";
    case "commit":
      return `Commit ${scope.sha.slice(0, 7)}`;
    case "range":
      return `Range ${scope.start.slice(0, 7)}..${scope.end.slice(0, 7)}`;
    case "file":
      return `File ${scope.path}`;
    case "module":
      return `Module ${scope.moduleId}`;
  }
}

export function App() {
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const [repositoryManagerOpen, setRepositoryManagerOpen] = useState(false);
  const [inspectorOpen, setInspectorOpen] = useState(false);
  const [visitedTabs, setVisitedTabs] = useState<Set<WorkspaceTab>>(() => new Set(["graph"]));
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [commitsError, setCommitsError] = useState<string | null>(null);
  const [submittedUrl, setSubmittedUrl] = useState("");
  const compact = useMediaQuery("(max-width: 1100px)");
  const filterTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const ingestPendingRef = useRef(false);
  const dependencyCache = useRef(new Map<string, DependencyGraphResponse>());
  const pageHeadingRef = useRef<HTMLHeadingElement>(null);
  const reducedMotion = useMediaQuery("(prefers-reduced-motion: reduce)");
  const switchView = (update: () => void) => {
    const transitionDocument = document as Document & { startViewTransition?: (callback: () => void) => { finished: Promise<void> } };
    if (!reducedMotion && transitionDocument.startViewTransition) {
      void transitionDocument.startViewTransition(() => flushSync(update)).finished.catch(() => {});
    } else update();
  };
  const openWorkspace = () => switchView(() => setWorkspaceOpen(true));
  const closeWorkspace = () => switchView(() => setWorkspaceOpen(false));

  const [repos, setRepos] = useState<RepoSummary[]>([]);
  const [activeRepoId, setActiveRepoId] = useState<string | null>(null);
  const [activeRepo, setActiveRepo] = useState<RepoSummary | null>(null);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("graph");
  const [activeScope, setActiveScope] = useState<ExplorerScope>({ type: "repo" });
  const [chatOpen, setChatOpen] = useState(false);

  const [llmSettings, setLlmSettings] = useState<LLMSettingsResponse | null>(null);
  const [settingsLoading, setSettingsLoading] = useState(false);
  const [settingsError, setSettingsError] = useState<string | null>(null);

  const [ingesting, setIngesting] = useState(false);
  const [ingestionError, setIngestionError] = useState<string | null>(null);
  const [progress, setProgress] = useState<IngestionProgressEvent | null>(null);

  const [commits, setCommits] = useState<CommitSummary[]>([]);
  const [branches, setBranches] = useState<BranchInfo[]>([]);
  const [authors, setAuthors] = useState<AuthorFacet[]>([]);
  const [totalCommits, setTotalCommits] = useState(0);
  const [filters, setFilters] = useState<CommitListFilters>({ limit: 100, offset: 0 });
  const [commitsLoading, setCommitsLoading] = useState(false);

  const [selectedCommit, setSelectedCommit] = useState<CommitDetail | null>(null);
  const [commitLoading, setCommitLoading] = useState(false);
  const [selectedRange, setSelectedRange] = useState<ResolvedCommitRange | null>(null);
  const [rangeLoading, setRangeLoading] = useState(false);

  const [explanation, setExplanation] = useState<ExplanationResult | null>(null);
  const [explanationLoading, setExplanationLoading] = useState(false);
  const [explanationError, setExplanationError] = useState<string | null>(null);

  const [dependencyGranularity, setDependencyGranularity] =
    useState<DependencyGranularity>("submodule");
  const [dependencyGraph, setDependencyGraph] =
    useState<DependencyGraphResponse | null>(null);
  const [dependencyLoading, setDependencyLoading] = useState(false);
  const [dependencyError, setDependencyError] = useState<string | null>(null);
  const [selectedModuleId, setSelectedModuleId] = useState<string | null>(null);
  const [moduleExplanation, setModuleExplanation] =
    useState<ExplanationResult | null>(null);
  const [moduleExplanationLoading, setModuleExplanationLoading] = useState(false);
  const [moduleExplanationError, setModuleExplanationError] = useState<
    string | null
  >(null);

  const [codeHealth, setCodeHealth] = useState<CodeHealthResponse | null>(null);
  const [codeHealthLoading, setCodeHealthLoading] = useState(false);
  const [codeHealthError, setCodeHealthError] = useState<string | null>(null);

  const [evolutionSubView, setEvolutionSubView] =
    useState<EvolutionSubView>("branches");
  const [evolutionFileTarget, setEvolutionFileTarget] = useState<string | null>(
    null,
  );
  const [evolutionFileNavSeq, setEvolutionFileNavSeq] = useState(0);

  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);

  const sseCleanupRef = useRef<(() => void) | null>(null);
  const activeRepoIdRef = useRef<string | null>(null);
  const repoSwitchSeqRef = useRef(0);
  const repoSwitchAbortRef = useRef<AbortController | null>(null);
  const commitsSeqRef = useRef(0);
  const commitsAbortRef = useRef<AbortController | null>(null);
  const selectionSeqRef = useRef(0);
  const selectionAbortRef = useRef<AbortController | null>(null);
  const explanationSeqRef = useRef(0);
  const explanationAbortRef = useRef<AbortController | null>(null);
  const dependenciesSeqRef = useRef(0);
  const dependenciesAbortRef = useRef<AbortController | null>(null);
  const lastDepRequestKeyRef = useRef<string | null>(null);
  const moduleExplanationSeqRef = useRef(0);
  const moduleExplanationAbortRef = useRef<AbortController | null>(null);
  const codeHealthSeqRef = useRef(0);
  const codeHealthAbortRef = useRef<AbortController | null>(null);
  const lastHealthRequestRepoRef = useRef<string | null>(null);

  const abortInFlightRepoWork = useCallback(() => {
    if (filterTimerRef.current) clearTimeout(filterTimerRef.current);
    repoSwitchSeqRef.current += 1;
    repoSwitchAbortRef.current?.abort();
    repoSwitchAbortRef.current = null;

    commitsSeqRef.current += 1;
    commitsAbortRef.current?.abort();
    commitsAbortRef.current = null;
    setCommitsLoading(false);

    selectionSeqRef.current += 1;
    selectionAbortRef.current?.abort();
    selectionAbortRef.current = null;

    explanationSeqRef.current += 1;
    explanationAbortRef.current?.abort();
    explanationAbortRef.current = null;

    dependenciesSeqRef.current += 1;
    dependenciesAbortRef.current?.abort();
    dependenciesAbortRef.current = null;

    moduleExplanationSeqRef.current += 1;
    moduleExplanationAbortRef.current?.abort();
    moduleExplanationAbortRef.current = null;

    codeHealthSeqRef.current += 1;
    codeHealthAbortRef.current?.abort();
    codeHealthAbortRef.current = null;
  }, []);

  const refreshSettings = useCallback(async () => {
    setSettingsLoading(true);
    try {
      const data = await api.getLLMSettings();
      setLlmSettings(data);
      setSettingsError(null);
    } catch {
      setSettingsError("Could not load settings. Retry before saving changes.");
    } finally {
      setSettingsLoading(false);
    }
  }, []);

  const refreshRepos = useCallback(async (): Promise<RepoSummary[]> => {
    try {
      const items = await api.listRepos();
      setRepos(items);
      setConnectionError(null);
      return items;
    } catch (error) {
      setConnectionError("GitWorld could not reach the backend. Start the backend and try again.");
      throw error;
    }
  }, []);

  const loadCommits = useCallback(
    async (repoId: string, nextFilters: CommitListFilters) => {
      commitsSeqRef.current += 1;
      const reqId = commitsSeqRef.current;
      commitsAbortRef.current?.abort();
      const controller = new AbortController();
      commitsAbortRef.current = controller;

      setCommitsLoading(true);
      setCommitsError(null);
      try {
        const res = await api.listCommits(repoId, nextFilters, controller.signal);
        if (commitsSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setCommits(res.items);
        setBranches(res.branches);
        setAuthors(res.authors);
        setTotalCommits(res.total);
      } catch (err) {
        if (isAbortError(err)) return;
        if (commitsSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setCommitsError(err instanceof Error ? err.message : "Unable to load commit history.");
      } finally {
        if (commitsSeqRef.current === reqId) {
          setCommitsLoading(false);
        }
      }
    },
    [],
  );

  const selectRepo = useCallback(
    async (repoId: string) => {
      sseCleanupRef.current?.();
      sseCleanupRef.current = null;
      abortInFlightRepoWork();
      const reqId = repoSwitchSeqRef.current;
      const controller = new AbortController();
      repoSwitchAbortRef.current = controller;

      activeRepoIdRef.current = repoId;
      setActiveRepoId(repoId);
      setActiveRepo(null);
      setCommitsError(null);
      dependencyCache.current.clear();
      setIngesting(false);
      setProgress(null);
      setActiveScope({ type: "repo" });
      setSelectedCommit(null);
      setSelectedRange(null);
      setCommitLoading(false);
      setRangeLoading(false);
      setExplanation(null);
      setExplanationLoading(false);
      setExplanationError(null);
      lastDepRequestKeyRef.current = null;
      setDependencyGraph(null);
      setDependencyLoading(false);
      setDependencyError(null);
      setSelectedModuleId(null);
      setModuleExplanation(null);
      setModuleExplanationLoading(false);
      setModuleExplanationError(null);
      lastHealthRequestRepoRef.current = null;
      setCodeHealth(null);
      setCodeHealthLoading(false);
      setCodeHealthError(null);
      setEvolutionSubView("branches");
      setEvolutionFileTarget(null);
      setChatMessages([]);
      setIngestionError(null);
      setCommits([]);
      setBranches([]);
      setAuthors([]);
      setTotalCommits(0);

      try {
        const summary = await api.getRepo(repoId, controller.signal);
        if (repoSwitchSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setActiveRepo(summary);
        if (summary.status === "ready") {
          const initialFilters: CommitListFilters = { limit: 100, offset: 0, ...(summary.requested_branch ? { branch: summary.requested_branch } : {}) };
          setFilters(initialFilters);
          await loadCommits(repoId, initialFilters);
        } else if (summary.status === "error") {
          setIngestionError(summary.detail || "Repository analysis failed.");
        } else {
          setIngesting(true);
          sseCleanupRef.current = api.subscribeRepoProgress(repoId, event => {
            if (repoSwitchSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) return;
            setProgress(event);
            if (event.stage === "ready") {
              setIngesting(false);
              void refreshRepos().catch(() => {});
              void selectRepo(repoId);
            } else if (event.stage === "error") {
              setIngesting(false);
              setIngestionError(event.detail);
              void refreshRepos().catch(() => {});
            }
          }, error => {
            if (activeRepoIdRef.current === repoId && repoSwitchSeqRef.current === reqId) {
              setIngesting(false);
              setIngestionError(error.message);
            }
          });
        }
      } catch (err) {
        if (isAbortError(err)) return;
        if (repoSwitchSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setIngestionError(err instanceof Error ? err.message : "Failed to load repository.");
      }
    },
    [abortInFlightRepoWork, loadCommits, refreshRepos],
  );

  useEffect(() => {
    void refreshSettings();
    void (async () => {
      try {
        const items = await refreshRepos();
        const readyRepo = items.find((r) => r.status === "ready") ?? items[0];
        if (readyRepo && activeRepoIdRef.current === null && !ingestPendingRef.current) {
          await selectRepo(readyRepo.id);
        }
      } catch {
        // Ignore initial load errors when backend is offline
      }
    })();

    return () => {
      sseCleanupRef.current?.();
      abortInFlightRepoWork();
    };
  }, [abortInFlightRepoWork, refreshRepos, refreshSettings, selectRepo]);

  const handleIngest = async (url: string, allowOversized: boolean) => {
    if (ingestPendingRef.current) return;
    ingestPendingRef.current = true;
    setSubmittedUrl(url);
    openWorkspace();
    setRepositoryManagerOpen(false);
    setActiveTab("graph");
    if (filterTimerRef.current) clearTimeout(filterTimerRef.current);
    repoSwitchSeqRef.current += 1;
    const reqId = repoSwitchSeqRef.current;
    repoSwitchAbortRef.current?.abort();
    const controller = new AbortController();
    repoSwitchAbortRef.current = controller;

    setIngesting(true);
    setIngestionError(null);

    try {
      const { repo_id: repoId } = await api.createRepo(
        url,
        allowOversized,
        controller.signal,
      );
      if (repoSwitchSeqRef.current !== reqId) {
        return;
      }

      sseCleanupRef.current?.();
      sseCleanupRef.current = null;

      commitsSeqRef.current += 1;
      commitsAbortRef.current?.abort();
      commitsAbortRef.current = null;
      setCommitsLoading(false);

      selectionSeqRef.current += 1;
      selectionAbortRef.current?.abort();
      selectionAbortRef.current = null;

      explanationSeqRef.current += 1;
      explanationAbortRef.current?.abort();
      explanationAbortRef.current = null;

      dependenciesSeqRef.current += 1;
      dependenciesAbortRef.current?.abort();
      dependenciesAbortRef.current = null;

      moduleExplanationSeqRef.current += 1;
      moduleExplanationAbortRef.current?.abort();
      moduleExplanationAbortRef.current = null;

      codeHealthSeqRef.current += 1;
      codeHealthAbortRef.current?.abort();
      codeHealthAbortRef.current = null;

      activeRepoIdRef.current = repoId;
      dependencyCache.current.clear();
      setCommitsError(null);
      setActiveRepoId(repoId);
      setActiveRepo(null);
      setProgress(null);
      setActiveScope({ type: "repo" });
      setSelectedCommit(null);
      setSelectedRange(null);
      setCommitLoading(false);
      setRangeLoading(false);
      setExplanation(null);
      setExplanationLoading(false);
      setExplanationError(null);
      lastDepRequestKeyRef.current = null;
      setDependencyGraph(null);
      setDependencyLoading(false);
      setDependencyError(null);
      setSelectedModuleId(null);
      setModuleExplanation(null);
      setModuleExplanationLoading(false);
      setModuleExplanationError(null);
      lastHealthRequestRepoRef.current = null;
      setCodeHealth(null);
      setCodeHealthLoading(false);
      setCodeHealthError(null);
      setEvolutionSubView("branches");
      setEvolutionFileTarget(null);
      setChatMessages([]);
      setCommits([]);
      setBranches([]);
      setAuthors([]);
      setTotalCommits(0);

      sseCleanupRef.current = api.subscribeRepoProgress(
        repoId,
        (event) => {
          if (activeRepoIdRef.current !== repoId) {
            return;
          }
          setProgress(event);
          if (event.stage === "ready") {
            setIngesting(false);
            void (async () => {
              await refreshRepos().catch(() => {});
              if (activeRepoIdRef.current === repoId) {
                await selectRepo(repoId);
              }
            })();
          } else if (event.stage === "error") {
            setIngesting(false);
            setIngestionError(event.detail);
            void refreshRepos().catch(() => {});
          }
        },
        (err) => {
          if (activeRepoIdRef.current !== repoId) {
            return;
          }
          setIngesting(false);
          setIngestionError(err.message);
        },
      );
    } catch (err) {
      if (isAbortError(err) || repoSwitchSeqRef.current !== reqId) {
        return;
      }
      setIngesting(false);
      setIngestionError(err instanceof Error ? err.message : "Failed to start ingestion.");
    } finally {
      ingestPendingRef.current = false;
    }
  };

  const handleDeleteRepo = async (repoId: string) => {
    if (activeRepoIdRef.current === repoId) {
      sseCleanupRef.current?.();
      sseCleanupRef.current = null;
      abortInFlightRepoWork();
      setIngesting(false);
    }
    await api.deleteRepo(repoId);
    const remaining = await refreshRepos();
    if (activeRepoIdRef.current === repoId) {
      const next = remaining.find((r) => r.status === "ready") ?? remaining[0] ?? null;
      if (next) {
        await selectRepo(next.id);
      } else {
        activeRepoIdRef.current = null;
        setActiveRepoId(null);
        setActiveRepo(null);
        setActiveScope({ type: "repo" });
        setCommits([]);
        setBranches([]);
        setAuthors([]);
        setTotalCommits(0);
        setSelectedCommit(null);
        setSelectedRange(null);
        setExplanation(null);
        setExplanationError(null);
        lastDepRequestKeyRef.current = null;
        setDependencyGraph(null);
        setDependencyLoading(false);
        setDependencyError(null);
        setSelectedModuleId(null);
        setModuleExplanation(null);
        setModuleExplanationLoading(false);
        setModuleExplanationError(null);
        lastHealthRequestRepoRef.current = null;
        setCodeHealth(null);
        setCodeHealthLoading(false);
        setCodeHealthError(null);
        setEvolutionSubView("branches");
        setEvolutionFileTarget(null);
        setChatMessages([]);
        setProgress(null);
        setIngestionError(null);
      }
    }
  };

  const loadDependencies = useCallback(
    async (repoId: string, granularity: DependencyGranularity) => {
      dependenciesSeqRef.current += 1;
      const reqId = dependenciesSeqRef.current;
      dependenciesAbortRef.current?.abort();
      const controller = new AbortController();
      dependenciesAbortRef.current = controller;

      const cacheKey = `${repoId}:${granularity}`;
      const cached = dependencyCache.current.get(cacheKey);
      if (cached) {
        setDependencyGraph(cached);
        setDependencyLoading(false);
        setDependencyError(null);
        return;
      }
      setDependencyLoading(true);
      setDependencyError(null);
      try {
        const res = await api.getDependencies(repoId, granularity, controller.signal);
        if (
          dependenciesSeqRef.current !== reqId ||
          activeRepoIdRef.current !== repoId
        ) {
          return;
        }
        dependencyCache.current.set(cacheKey, res);
        setDependencyGraph(res);
      } catch (err) {
        if (isAbortError(err)) return;
        if (
          dependenciesSeqRef.current !== reqId ||
          activeRepoIdRef.current !== repoId
        ) {
          return;
        }
        setDependencyGraph(null);
        setDependencyError(
          err instanceof Error ? err.message : "Failed to load dependencies.",
        );
      } finally {
        if (dependenciesSeqRef.current === reqId) {
          setDependencyLoading(false);
        }
      }
    },
    [],
  );

  const handleExplainModule = useCallback(
    async (
      moduleId: string,
      granularity: DependencyGranularity,
      force = false,
    ) => {
      const repoId = activeRepoIdRef.current;
      if (!repoId) return;
      moduleExplanationSeqRef.current += 1;
      const reqId = moduleExplanationSeqRef.current;
      moduleExplanationAbortRef.current?.abort();
      const controller = new AbortController();
      moduleExplanationAbortRef.current = controller;

      setModuleExplanationLoading(true);
      setModuleExplanationError(null);
      try {
        const res = await api.explainModule(
          repoId,
          moduleId,
          granularity,
          force,
          controller.signal,
        );
        if (
          moduleExplanationSeqRef.current !== reqId ||
          activeRepoIdRef.current !== repoId
        ) {
          return;
        }
        setModuleExplanation(res);
      } catch (err) {
        if (isAbortError(err)) return;
        if (
          moduleExplanationSeqRef.current !== reqId ||
          activeRepoIdRef.current !== repoId
        ) {
          return;
        }
        setModuleExplanationError(
          err instanceof Error ? err.message : "Failed to explain module.",
        );
      } finally {
        if (moduleExplanationSeqRef.current === reqId) {
          setModuleExplanationLoading(false);
        }
      }
    },
    [],
  );

  const handleSelectModule = useCallback(
    (moduleId: string, granularityOverride?: DependencyGranularity) => {
      const effectiveGranularity = granularityOverride ?? dependencyGranularity;
      moduleExplanationSeqRef.current += 1;
      moduleExplanationAbortRef.current?.abort();
      moduleExplanationAbortRef.current = null;
      setModuleExplanationLoading(false);
      setModuleExplanation(null);
      setModuleExplanationError(null);

      setSelectedModuleId(moduleId);
      setInspectorOpen(true);
      setActiveScope({
        type: "module",
        moduleId,
        granularity: effectiveGranularity,
        label: moduleId,
      });
      void handleExplainModule(moduleId, effectiveGranularity, false);
    },
    [dependencyGranularity, handleExplainModule],
  );

  const handleGranularityChange = useCallback(
    (nextGranularity: DependencyGranularity) => {
      setDependencyGranularity(nextGranularity);
      setSelectedModuleId(null);
      setDependencyError(null);
      moduleExplanationSeqRef.current += 1;
      moduleExplanationAbortRef.current?.abort();
      moduleExplanationAbortRef.current = null;
      setModuleExplanation(null);
      setModuleExplanationLoading(false);
      setModuleExplanationError(null);
    },
    [],
  );

  useEffect(() => {
    if (
      (activeTab !== "dependencies" && activeTab !== "evolution") ||
      !activeRepoId ||
      activeRepo?.status !== "ready"
    ) {
      return;
    }
    const requestKey = `${activeRepoId}:${dependencyGranularity}`;
    if (lastDepRequestKeyRef.current === requestKey) {
      return;
    }
    if (
      dependencyGraph !== null &&
      dependencyGraph.repo_id === activeRepoId &&
      dependencyGraph.granularity === dependencyGranularity
    ) {
      lastDepRequestKeyRef.current = requestKey;
      return;
    }
    lastDepRequestKeyRef.current = requestKey;
    void loadDependencies(activeRepoId, dependencyGranularity);
  }, [
    activeRepo?.status,
    activeRepoId,
    activeTab,
    dependencyGranularity,
    dependencyGraph,
    loadDependencies,
  ]);

  const loadCodeHealth = useCallback(async (repoId: string) => {
    codeHealthSeqRef.current += 1;
    const reqId = codeHealthSeqRef.current;
    codeHealthAbortRef.current?.abort();
    const controller = new AbortController();
    codeHealthAbortRef.current = controller;

    setCodeHealthLoading(true);
    setCodeHealthError(null);
    try {
      const res = await api.getCodeHealth(repoId, controller.signal);
      if (
        codeHealthSeqRef.current !== reqId ||
        activeRepoIdRef.current !== repoId
      ) {
        return;
      }
      setCodeHealth(res);
    } catch (err) {
      if (isAbortError(err)) return;
      if (
        codeHealthSeqRef.current !== reqId ||
        activeRepoIdRef.current !== repoId
      ) {
        return;
      }
      setCodeHealth(null);
      setCodeHealthError(
        err instanceof Error ? err.message : "Failed to load code health.",
      );
    } finally {
      if (codeHealthSeqRef.current === reqId) {
        setCodeHealthLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (
      activeTab !== "health" ||
      !activeRepoId ||
      activeRepo?.status !== "ready"
    ) {
      return;
    }
    if (lastHealthRequestRepoRef.current === activeRepoId) {
      return;
    }
    if (codeHealth !== null && codeHealth.repo_id === activeRepoId) {
      lastHealthRequestRepoRef.current = activeRepoId;
      return;
    }
    lastHealthRequestRepoRef.current = activeRepoId;
    void loadCodeHealth(activeRepoId);
  }, [
    activeRepo?.status,
    activeRepoId,
    activeTab,
    codeHealth,
    loadCodeHealth,
  ]);

  const handleExplainCommit = useCallback(
    async (sha: string, force = false) => {
      const repoId = activeRepoIdRef.current;
      if (!repoId) return;
      explanationSeqRef.current += 1;
      const reqId = explanationSeqRef.current;
      explanationAbortRef.current?.abort();
      const controller = new AbortController();
      explanationAbortRef.current = controller;

      setExplanationLoading(true);
      setExplanationError(null);
      try {
        const res = await api.explainCommit(repoId, sha, force, controller.signal);
        if (explanationSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setExplanation(res);
      } catch (err) {
        if (isAbortError(err)) return;
        if (explanationSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setExplanationError(err instanceof Error ? err.message : "Failed to explain commit.");
      } finally {
        if (explanationSeqRef.current === reqId) {
          setExplanationLoading(false);
        }
      }
    },
    [],
  );

  const handleExplainRange = useCallback(
    async (startSha: string, endSha: string, force = false) => {
      const repoId = activeRepoIdRef.current;
      if (!repoId) return;
      explanationSeqRef.current += 1;
      const reqId = explanationSeqRef.current;
      explanationAbortRef.current?.abort();
      const controller = new AbortController();
      explanationAbortRef.current = controller;

      setExplanationLoading(true);
      setExplanationError(null);
      try {
        const res = await api.explainRange(repoId, startSha, endSha, force, controller.signal);
        if (explanationSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setExplanation(res);
      } catch (err) {
        if (isAbortError(err)) return;
        if (explanationSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setExplanationError(err instanceof Error ? err.message : "Failed to explain range.");
      } finally {
        if (explanationSeqRef.current === reqId) {
          setExplanationLoading(false);
        }
      }
    },
    [],
  );

  const jumpToCommit = useCallback(
    async (sha: string) => {
      const repoId = activeRepoIdRef.current;
      if (!repoId) return;
      selectionSeqRef.current += 1;
      const reqId = selectionSeqRef.current;
      selectionAbortRef.current?.abort();
      const controller = new AbortController();
      selectionAbortRef.current = controller;

      // Cancel any previous commit/range explanation immediately
      explanationSeqRef.current += 1;
      explanationAbortRef.current?.abort();
      explanationAbortRef.current = null;
      setExplanationLoading(false);

      setActiveTab("graph");
      setInspectorOpen(true);
      setSelectedRange(null);
      setRangeLoading(false);
      setExplanation(null);
      setExplanationError(null);
      setCommitLoading(true);
      try {
        const detail = await api.getCommitDetail(repoId, sha, controller.signal);
        if (selectionSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setSelectedCommit(detail);
        setActiveScope({
          type: "commit",
          sha: detail.sha,
          label: `${detail.sha.slice(0, 7)} — ${detail.subject}`,
        });
        void handleExplainCommit(detail.sha, false);
      } catch (err) {
        if (isAbortError(err)) return;
        if (selectionSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setExplanationError(err instanceof Error ? err.message : "Failed to load commit.");
      } finally {
        if (selectionSeqRef.current === reqId) {
          setCommitLoading(false);
        }
      }
    },
    [handleExplainCommit],
  );

  const handleSelectRange = useCallback(
    async (startSha: string, endSha: string) => {
      const repoId = activeRepoIdRef.current;
      if (!repoId) return;
      selectionSeqRef.current += 1;
      const reqId = selectionSeqRef.current;
      selectionAbortRef.current?.abort();
      const controller = new AbortController();
      selectionAbortRef.current = controller;

      // Cancel any previous commit/range explanation immediately
      explanationSeqRef.current += 1;
      explanationAbortRef.current?.abort();
      explanationAbortRef.current = null;
      setExplanationLoading(false);

      setActiveTab("graph");
      setInspectorOpen(true);
      setSelectedCommit(null);
      setCommitLoading(false);
      setExplanation(null);
      setExplanationError(null);
      setRangeLoading(true);
      try {
        const resolved = await api.resolveCommitRange(
          repoId,
          startSha,
          endSha,
          controller.signal,
        );
        if (selectionSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setSelectedRange(resolved);
        setActiveScope({
          type: "range",
          start: resolved.start_sha,
          end: resolved.end_sha,
          label: `${resolved.start_sha.slice(0, 7)}..${resolved.end_sha.slice(0, 7)}`,
        });
        void handleExplainRange(resolved.start_sha, resolved.end_sha, false);
      } catch (err) {
        if (isAbortError(err)) return;
        if (selectionSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setExplanationError(err instanceof Error ? err.message : "Failed to resolve range.");
      } finally {
        if (selectionSeqRef.current === reqId) {
          setRangeLoading(false);
        }
      }
    },
    [handleExplainRange],
  );

  const jumpToFile = useCallback(
    (path: string) => {
      if (filterTimerRef.current) clearTimeout(filterTimerRef.current);
      setActiveTab("graph");
      setActiveScope({ type: "file", path, label: path });
      if (activeRepoId) {
        const nextFilters: CommitListFilters = {
          limit: filters.limit ?? 100,
          offset: 0,
          file_path: path,
        };
        setFilters(nextFilters);
        void loadCommits(activeRepoId, nextFilters);
      }
    },
    [activeRepoId, filters.limit, loadCommits],
  );

  const jumpToFileTimeline = useCallback((path: string) => {
    setActiveScope({ type: "file", path, label: path });
    setEvolutionSubView("file");
    setEvolutionFileTarget(path);
    setEvolutionFileNavSeq((prev) => prev + 1);
    setActiveTab("evolution");
  }, []);

  const handleOpenModuleInMap = useCallback(
    (moduleId: string, granularity: DependencyGranularity) => {
      setDependencyGranularity(granularity);
      setActiveTab("dependencies");
      handleSelectModule(moduleId, granularity);
    },
    [handleSelectModule],
  );

  const knownEvolutionFiles = useMemo(() => {
    const paths = new Set<string>();
    for (const mf of dependencyGraph?.module_files ?? []) {
      paths.add(mf.path);
    }
    for (const fh of codeHealth?.file_hotspots ?? []) {
      paths.add(fh.path);
    }
    for (const cf of selectedCommit?.changed_files ?? []) {
      paths.add(cf.path);
    }
    return Array.from(paths).sort();
  }, [codeHealth, dependencyGraph, selectedCommit]);

  const handleFilterByAuthor = useCallback(
    (authorEmail: string) => {
      if (filterTimerRef.current) clearTimeout(filterTimerRef.current);
      setActiveTab("graph");
      if (activeRepoId) {
        const nextFilters: CommitListFilters = {
          limit: filters.limit ?? 100,
          offset: 0,
          author_email: authorEmail,
        };
        setFilters(nextFilters);
        void loadCommits(activeRepoId, nextFilters);
      }
    },
    [activeRepoId, filters.limit, loadCommits],
  );

  const selectedModule = useMemo(
    () =>
      dependencyGraph?.modules.find((m) => m.id === selectedModuleId) ?? null,
    [dependencyGraph, selectedModuleId],
  );

  const selectedModuleFiles = useMemo(
    () =>
      dependencyGraph?.module_files.filter(
        (f) => f.module_id === selectedModuleId,
      ) ?? [],
    [dependencyGraph, selectedModuleId],
  );

  const selectedModuleOutgoing = useMemo(
    () =>
      dependencyGraph?.dependencies.filter(
        (d) => d.source_module === selectedModuleId,
      ) ?? [],
    [dependencyGraph, selectedModuleId],
  );

  const selectedModuleIncoming = useMemo(
    () =>
      dependencyGraph?.dependencies.filter(
        (d) => d.target_module === selectedModuleId,
      ) ?? [],
    [dependencyGraph, selectedModuleId],
  );

  const handleFilterChange = (nextFilters: CommitListFilters) => {
    if (filterTimerRef.current) clearTimeout(filterTimerRef.current);
    const typed = nextFilters.q !== filters.q || nextFilters.file_path !== filters.file_path;
    setFilters(nextFilters);
    if (!activeRepoId) return;
    if (typed) {
      // Invalidate an old response immediately; only defer the new request.
      commitsSeqRef.current += 1;
      commitsAbortRef.current?.abort();
      setCommitsLoading(true);
      filterTimerRef.current = setTimeout(() => void loadCommits(activeRepoId, nextFilters), 220);
    } else void loadCommits(activeRepoId, nextFilters);
  };

  const handlePageChange = (nextOffset: number) => {
    if (filterTimerRef.current) clearTimeout(filterTimerRef.current);
    const nextFilters = { ...filters, offset: nextOffset };
    setFilters(nextFilters);
    if (activeRepoId) {
      void loadCommits(activeRepoId, nextFilters);
    }
  };

  const handleAskChatbot = (scope: ExplorerScope) => {
    setActiveScope(scope);
    setChatOpen(true);
  };

  useEffect(() => {
    setVisitedTabs(previous => previous.has(activeTab) ? previous : new Set([...previous, activeTab]));
    document.title = workspaceOpen ? `${TABS.find(tab => tab.id === activeTab)?.label} · GitWorld` : "GitWorld";
  }, [activeTab, workspaceOpen]);

  useEffect(() => {
    setVisitedTabs(new Set(["graph"]));
    setInspectorOpen(false);
  }, [activeRepoId]);

  const descriptions: Record<WorkspaceTab, string> = {
    graph: "Follow the commits and branches that shaped this repository.",
    dependencies: "See how modules connect, then explore the evidence behind each import.",
    health: "Find change hotspots, shared ownership, and patterns worth exploring.",
    evolution: "Compare branches and follow the journey of a module or file.",
    learning: "Find your starting point and build a clear understanding of the codebase.",
  };
  const showInspector = inspectorOpen && (activeTab === "graph" || activeTab === "dependencies");
  const repoReady = activeRepo?.status === "ready";
  const stage = progress?.stage ?? activeRepo?.stage;
  const analysisPercent = Math.max(0, Math.min(100, progress?.percent ?? activeRepo?.percent ?? 0));
  const inspector = activeTab === "dependencies" ? (
    <ModuleInspector key={activeRepoId ?? "none"} module={selectedModule} granularity={dependencyGranularity}
      files={selectedModuleFiles} outgoing={selectedModuleOutgoing} incoming={selectedModuleIncoming}
      explanation={moduleExplanation} explanationLoading={moduleExplanationLoading} explanationError={moduleExplanationError}
      loading={dependencyLoading && (!dependencyGraph || dependencyGraph.granularity !== dependencyGranularity)}
      onSelectModule={moduleId => handleSelectModule(moduleId)}
      onExplainModule={(moduleId, gran, force) => void handleExplainModule(moduleId, gran, force)}
      onSelectFile={jumpToFile} onOpenFileTimeline={jumpToFileTimeline}
      onSelectCommit={sha => void jumpToCommit(sha)} onAskChatbot={handleAskChatbot} />
  ) : (
    <CommitInspector key={activeRepoId ?? "none"} commit={selectedCommit} commitLoading={commitLoading}
      range={selectedRange} rangeLoading={rangeLoading} explanation={explanation} explanationLoading={explanationLoading}
      explanationError={explanationError} onSelectCommit={sha => void jumpToCommit(sha)}
      onSelectRange={(start, end) => void handleSelectRange(start, end)}
      onExplainCommit={(sha, force) => void handleExplainCommit(sha, force)}
      onExplainRange={(start, end, force) => void handleExplainRange(start, end, force)}
      onSelectFile={jumpToFile} onOpenFileTimeline={jumpToFileTimeline} onAskChatbot={handleAskChatbot} />
  );

  return (
    <>
      <a className="gw-skip" href={workspaceOpen ? "#workspace-heading" : "#landing-repo"}>Skip to main content</a>
      <LandingPage visible={!workspaceOpen} busy={ingesting} repos={repos} error={connectionError}
        onSubmit={url => void handleIngest(url, Boolean(llmSettings?.allow_oversized_repos))}
        onResume={id => { openWorkspace(); if (activeRepoId !== id || !activeRepo) void selectRepo(id); }}
        onRetry={() => { void refreshRepos().catch(() => {}); void refreshSettings(); }} />
      <div className="gw-workspace" hidden={!workspaceOpen}>
        <header className="gw-floating-top">
          <button type="button" className="gw-floating-action gw-home" onClick={() => { closeWorkspace(); setChatOpen(false); }} aria-label="GitWorld — new repository"><ArrowLeft size={16} /><GitBranch size={19} /><span>GitWorld</span></button>
          <div className="gw-top-actions">
            <button type="button" className="gw-floating-action" onClick={() => setRepositoryManagerOpen(true)} aria-label="Manage repositories"><FolderGit2 size={17} /><span>Repositories</span></button>
            {settingsError && <button type="button" role="alert" onClick={() => void refreshSettings()}>{settingsError}</button>}
            <SettingsPopover compact settings={llmSettings} loading={settingsLoading}
              onSave={async payload => { const updated = await api.updateLLMSettings(payload); setLlmSettings(updated); }} onRefresh={refreshSettings} />
          </div>
        </header>

        <main className="gw-workspace-main">
          <header className="gw-page-heading">
            <div className="gw-repo-context"><FolderGit2 size={14} /><span>{activeRepo ? `${activeRepo.owner} / ${activeRepo.name}` : submittedUrl ? submittedUrl.replace("https://github.com/", "") : "Your workspace"}</span>{activeRepo?.default_branch && <span className="gw-branch-badge"><GitBranch size={11} />{activeRepo.requested_branch || activeRepo.default_branch}</span>}</div>
            <h1 id="workspace-heading" ref={pageHeadingRef} tabIndex={-1}>{TABS.find(tab => tab.id === activeTab)?.label === "Graph" ? "Commit history" : TABS.find(tab => tab.id === activeTab)?.label}</h1>
            <p>{descriptions[activeTab]}</p>
            {repoReady && <div className="gw-repo-facts"><span>{activeRepo.commit_count.toLocaleString()} commits</span><span>{activeRepo.branch_count} branches</span><span>{(activeRepo.bare_size_bytes / 1024 / 1024).toFixed(1)} MB indexed</span></div>}
          </header>

          {connectionError && <div className="gw-notice" role="status">{connectionError}<button type="button" onClick={() => void refreshRepos().catch(() => {})}>Retry</button></div>}
          {ingestionError && <div className="gw-notice" role="alert"><span>{ingestionError}</span><button type="button" onClick={() => activeRepoId && !repoReady ? void selectRepo(activeRepoId) : setRepositoryManagerOpen(true)}>Try again</button></div>}
          {ingesting && <section className="gw-ingestion" aria-label="Repository analysis progress" aria-live="polite"><div><Loader2 size={18} className="animate-spin" /><strong>{progress?.detail ?? activeRepo?.detail ?? "Starting repository analysis…"}</strong><span>{Math.round(analysisPercent)}%</span></div><progress value={analysisPercent} max={100} aria-label="Analysis progress" /><p>{stage ? stage.replaceAll("_", " ") : "Validating your repository link"} · This reflects actual backend progress.</p></section>}
          {activeRepo?.limits_applied?.length ? <details className="gw-limits"><summary>Analysis limits applied ({activeRepo.limits_applied.length})</summary><ul>{activeRepo.limits_applied.map(limit => <li key={limit}>{limit}</li>)}</ul></details> : null}

          {!activeRepoId && !ingesting ? <div className="gw-empty"><GitBranch size={34} /><h2>Start with a repository.</h2><p>Use the floating repository button to analyze a public GitHub project.</p></div> : (
            <div className={`gw-workarea ${showInspector && !compact ? "with-inspector" : ""}`}>
              <div className="gw-pages">
                <section className="gw-view" hidden={activeTab !== "graph"} aria-label="Commit history view">
                  {commitsError && <div className="gw-notice" role="alert"><span>{commitsError}</span><button type="button" onClick={() => activeRepoId && void loadCommits(activeRepoId, filters)}>Retry commits</button></div>}
                  <CommitMetroGraph key={activeRepoId ?? "none"} commits={commits} selectedSha={selectedCommit?.sha ?? null}
                    branches={branches} authors={authors} filters={filters} total={totalCommits} limit={filters.limit ?? 100} offset={filters.offset ?? 0}
                    loading={commitsLoading} repoStatus={activeRepo?.status ?? null} ingesting={ingesting} ingestionError={ingestionError}
                    onSelectCommit={sha => void jumpToCommit(sha)} onSelectRange={(start, end) => void handleSelectRange(start, end)}
                    onFilterChange={handleFilterChange} onPageChange={handlePageChange} />
                </section>
                {(visitedTabs.has("dependencies") || activeTab === "dependencies") && <section className="gw-view" hidden={activeTab !== "dependencies"} aria-label="Dependency map view">
                  <Suspense fallback={<div className="gw-panel-loading"><Loader2 size={19} className="animate-spin" /><span>Preparing dependency map…</span></div>}>
                    <DependencyMap key={activeRepoId ?? "none"} graph={dependencyGraph} granularity={dependencyGranularity} selectedModuleId={selectedModuleId}
                      loading={dependencyLoading} error={dependencyError} onGranularityChange={handleGranularityChange}
                      onSelectModule={moduleId => handleSelectModule(moduleId)} onSelectFile={jumpToFile}
                      onRetry={() => { if (activeRepoId) { dependencyCache.current.delete(`${activeRepoId}:${dependencyGranularity}`); lastDepRequestKeyRef.current = `${activeRepoId}:${dependencyGranularity}`; void loadDependencies(activeRepoId, dependencyGranularity); } }} />
                  </Suspense>
                </section>}
                {(visitedTabs.has("health") || activeTab === "health") && <section className="gw-view" hidden={activeTab !== "health"} aria-label="Code health view">
                  <CodeHealthPanel key={activeRepoId ?? "none"} health={codeHealth} loading={codeHealthLoading} error={codeHealthError}
                    onSelectFile={jumpToFile} onOpenFileTimeline={jumpToFileTimeline} onFilterByAuthor={handleFilterByAuthor} onAskChatbot={handleAskChatbot}
                    onRetry={() => { if (activeRepoId) { lastHealthRequestRepoRef.current = activeRepoId; void loadCodeHealth(activeRepoId); } }} />
                </section>}
                {(visitedTabs.has("evolution") || activeTab === "evolution") && activeRepoId && repoReady && <section className="gw-view" hidden={activeTab !== "evolution"} aria-label="Evolution view">
                  <EvolutionStudioPanel key={activeRepoId} repoId={activeRepoId} branches={branches} modules={dependencyGraph?.modules ?? []} knownFiles={knownEvolutionFiles}
                    initialSubView={evolutionSubView} initialFilePath={evolutionFileTarget} fileNavigationSeq={evolutionFileNavSeq}
                    onSelectCommit={sha => void jumpToCommit(sha)} onExplainBranchDiff={(base, target) => void handleSelectRange(base, target)}
                    onOpenInMap={handleOpenModuleInMap} onAskChatbot={handleAskChatbot} />
                </section>}
                {(visitedTabs.has("learning") || activeTab === "learning") && activeRepoId && repoReady && <section className="gw-view" hidden={activeTab !== "learning"} aria-label="Learning path view">
                  <LearningPathPanel key={activeRepoId} repoId={activeRepoId} onOpenInMap={handleOpenModuleInMap} onSelectCommit={sha => void jumpToCommit(sha)} onAskChatbot={handleAskChatbot} />
                </section>}
                {!repoReady && (activeTab === "evolution" || activeTab === "learning") && <div className="gw-empty"><Loader2 size={25} /><h2>Repository analysis is not ready yet.</h2><p>This view will become available when indexing finishes.</p></div>}
              </div>
              {showInspector && !compact && <aside className="gw-inspector"><header><h2>{activeTab === "dependencies" ? "Module details" : "Commit details"}</h2><button type="button" className="gw-icon-button" aria-label="Close inspector" onClick={() => setInspectorOpen(false)}><X size={17} /></button></header><div className="gw-inspector-body">{inspector}</div></aside>}
            </div>
          )}
          <footer className="gw-workspace-footer"><span>{formatScopeLabel(activeScope)}</span><span>{llmSettings?.ollama_reachable || llmSettings?.llm_provider === "openai_compatible" ? "Grounded codebase intelligence" : "AI offline · Retrieval and deterministic views available"}</span></footer>
        </main>

        <div className="gw-dock-wrap"><nav className="gw-dock" aria-label="Workspace views" onKeyDown={event => {
          if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
          const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>("button"));
          const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
          if (index < 0) return;
          event.preventDefault();
          const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 : (index + (event.key === "ArrowRight" ? 1 : -1) + buttons.length) % buttons.length;
          buttons[next].focus();
        }}>
          {TABS.map(tab => { const Icon = tab.icon; return <button type="button" key={tab.id} className="gw-dock-button" aria-current={activeTab === tab.id ? "page" : undefined} aria-label={tab.label} onClick={() => { if (tab.id !== activeTab) switchView(() => setActiveTab(tab.id)); setChatOpen(false); }}><Icon size={19} /><span>{tab.label === "Dependency Map" ? "Dependencies" : tab.label === "Learning Path" ? "Learning" : tab.label === "Graph" ? "History" : tab.label}</span></button>; })}
          <button type="button" className="gw-dock-button" aria-label="Ask Repo" aria-expanded={chatOpen} onClick={() => setChatOpen(true)}><MessageSquare size={19} /><span>Ask repo</span></button>
          {(activeTab === "graph" || activeTab === "dependencies") && <button type="button" className="gw-dock-button" aria-label="Toggle inspector" aria-expanded={showInspector} onClick={() => setInspectorOpen(previous => !previous)}><PanelRight size={19} /><span>Inspector</span></button>}
        </nav></div>
      </div>
      <Modal open={repositoryManagerOpen} title="Repositories" onClose={() => setRepositoryManagerOpen(false)} className="gw-repository-modal">
        <RepoIngestionBar repos={repos} activeRepo={activeRepo} activeRepoId={activeRepoId} progress={progress} llmSettings={llmSettings}
          submitting={ingesting} error={null} onIngest={handleIngest}
          onSelectRepo={id => { setRepositoryManagerOpen(false); openWorkspace(); void selectRepo(id); }} onDeleteRepo={handleDeleteRepo} />
      </Modal>
      <Modal open={showInspector && compact && workspaceOpen} title={activeTab === "dependencies" ? "Module details" : "Commit details"} onClose={() => setInspectorOpen(false)} className="gw-inspector-modal">{inspector}</Modal>
      <Modal open={chatOpen && workspaceOpen} title="Ask your repository" onClose={() => setChatOpen(false)} className="gw-chat-modal">
        <ChatbotDrawer key={activeRepoId ?? "none"} repoId={activeRepoId} scope={activeScope} messages={chatMessages}
          onMessagesChange={setChatMessages} onJumpCommit={sha => { setChatOpen(false); void jumpToCommit(sha); }}
          onJumpFile={path => { setChatOpen(false); jumpToFile(path); }} onClearScope={() => setActiveScope({ type: "repo" })} onClose={() => setChatOpen(false)} />
      </Modal>
    </>
  );
}

export default App;
