import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  BookOpen,
  GitBranch,
  History,
  MessageSquare,
  Network,
} from "lucide-react";
import * as api from "./api/client";
import { ChatbotDrawer } from "./components/ChatbotDrawer";
import { CodeHealthPanel } from "./components/CodeHealthPanel";
import { CommitInspector } from "./components/CommitInspector";
import { CommitMetroGraph } from "./components/CommitMetroGraph";
import { DependencyMap } from "./components/DependencyMap";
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
  const [repos, setRepos] = useState<RepoSummary[]>([]);
  const [activeRepoId, setActiveRepoId] = useState<string | null>(null);
  const [activeRepo, setActiveRepo] = useState<RepoSummary | null>(null);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("graph");
  const [activeScope, setActiveScope] = useState<ExplorerScope>({ type: "repo" });
  const [chatOpen, setChatOpen] = useState(false);

  const [llmSettings, setLlmSettings] = useState<LLMSettingsResponse | null>(null);
  const [settingsLoading, setSettingsLoading] = useState(false);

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
    } catch {
      // Backend might be restarting; keep existing settings state
    } finally {
      setSettingsLoading(false);
    }
  }, []);

  const refreshRepos = useCallback(async (): Promise<RepoSummary[]> => {
    const items = await api.listRepos();
    setRepos(items);
    return items;
  }, []);

  const loadCommits = useCallback(
    async (repoId: string, nextFilters: CommitListFilters) => {
      commitsSeqRef.current += 1;
      const reqId = commitsSeqRef.current;
      commitsAbortRef.current?.abort();
      const controller = new AbortController();
      commitsAbortRef.current = controller;

      setCommitsLoading(true);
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
        setCommits([]);
        setTotalCommits(0);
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
          const initialFilters: CommitListFilters = { limit: 100, offset: 0 };
          setFilters(initialFilters);
          await loadCommits(repoId, initialFilters);
        }
      } catch (err) {
        if (isAbortError(err)) return;
        if (repoSwitchSeqRef.current !== reqId || activeRepoIdRef.current !== repoId) {
          return;
        }
        setIngestionError(err instanceof Error ? err.message : "Failed to load repository.");
      }
    },
    [abortInFlightRepoWork, loadCommits],
  );

  useEffect(() => {
    void refreshSettings();
    void (async () => {
      try {
        const items = await refreshRepos();
        const readyRepo = items.find((r) => r.status === "ready") ?? items[0];
        if (readyRepo && activeRepoIdRef.current === null) {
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
              await refreshRepos();
              if (activeRepoIdRef.current === repoId) {
                await selectRepo(repoId);
              }
            })();
          } else if (event.stage === "error") {
            setIngesting(false);
            setIngestionError(event.detail);
            void refreshRepos();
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
    setFilters(nextFilters);
    if (activeRepoId) {
      void loadCommits(activeRepoId, nextFilters);
    }
  };

  const handlePageChange = (nextOffset: number) => {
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

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-slate-950 text-slate-100">
      {/* Top Workbench Header */}
      <header className="flex items-center justify-between border-b border-slate-800 bg-slate-950 px-4 py-2.5">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 ring-1 ring-sky-500/40">
            <GitBranch className="h-4 w-4 text-sky-400" />
          </div>
          <div>
            <h1 className="text-sm font-bold tracking-tight text-slate-100">
              Git History Explorer
            </h1>
            <p className="text-[11px] text-slate-400">
              Commit DAG · Dependency Map · Grounded Codebase Intelligence
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <SettingsPopover
            settings={llmSettings}
            loading={settingsLoading}
            onSave={async (payload) => {
              const updated = await api.updateLLMSettings(payload);
              setLlmSettings(updated);
            }}
            onRefresh={refreshSettings}
          />

          <button
            type="button"
            onClick={() => setChatOpen((prev) => !prev)}
            className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium transition ${
              chatOpen
                ? "border-sky-500 bg-sky-500/20 text-sky-200"
                : "border-slate-700 bg-slate-900 text-slate-200 hover:border-slate-500"
            }`}
          >
            <MessageSquare className="h-3.5 w-3.5" />
            <span>Ask Repo</span>
          </button>
        </div>
      </header>

      {/* Ingestion & Repository Bar */}
      <RepoIngestionBar
        repos={repos}
        activeRepo={activeRepo}
        activeRepoId={activeRepoId}
        progress={progress}
        llmSettings={llmSettings}
        submitting={ingesting}
        error={ingestionError}
        onIngest={handleIngest}
        onSelectRepo={(id) => void selectRepo(id)}
        onDeleteRepo={handleDeleteRepo}
      />

      {/* Primary Tab Navigation */}
      <nav
        aria-label="Workspace views"
        className="flex items-center justify-between border-b border-slate-800 bg-slate-900/40 px-4"
      >
        <div className="flex items-center gap-1">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-xs font-medium transition ${
                  isActive
                    ? "border-sky-400 text-sky-300"
                    : "border-transparent text-slate-400 hover:text-slate-200"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>

        <div className="hidden items-center gap-2 text-[11px] text-slate-400 md:flex">
          <span>Active Scope:</span>
          <span className="rounded bg-slate-900 px-2 py-0.5 font-mono text-slate-200 ring-1 ring-slate-800">
            {formatScopeLabel(activeScope)}
          </span>
        </div>
      </nav>

      {/* Main Split-Pane Workspace */}
      <main className="flex min-h-0 flex-1 overflow-hidden">
        <div className="min-w-0 flex-1 overflow-hidden">
          {!activeRepoId ? (
            <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
              <GitBranch className="h-10 w-10 text-slate-700" />
              <h2 className="text-base font-semibold text-slate-200">
                Analyze a public GitHub repository to begin
              </h2>
              <p className="max-w-md text-xs leading-relaxed text-slate-400">
                Paste a public GitHub repository URL above or click one of the sample chips to
                extract its multi-branch commit DAG, module dependencies, and grounded AI
                explanations.
              </p>
            </div>
          ) : activeTab === "graph" ? (
            <CommitMetroGraph
              key={activeRepoId ?? "none"}
              commits={commits}
              selectedSha={selectedCommit?.sha ?? null}
              branches={branches}
              authors={authors}
              filters={filters}
              total={totalCommits}
              limit={filters.limit ?? 100}
              offset={filters.offset ?? 0}
              loading={commitsLoading}
              repoStatus={activeRepo?.status ?? null}
              ingesting={ingesting}
              ingestionError={ingestionError}
              onSelectCommit={(sha) => void jumpToCommit(sha)}
              onSelectRange={(start, end) => void handleSelectRange(start, end)}
              onFilterChange={handleFilterChange}
              onPageChange={handlePageChange}
            />
          ) : activeTab === "dependencies" ? (
            <DependencyMap
              key={`${activeRepoId ?? "none"}-${dependencyGranularity}`}
              graph={dependencyGraph}
              granularity={dependencyGranularity}
              selectedModuleId={selectedModuleId}
              loading={dependencyLoading}
              error={dependencyError}
              onGranularityChange={handleGranularityChange}
              onSelectModule={(moduleId) => handleSelectModule(moduleId)}
              onSelectFile={jumpToFile}
              onRetry={() => {
                if (activeRepoId) {
                  lastDepRequestKeyRef.current = `${activeRepoId}:${dependencyGranularity}`;
                  void loadDependencies(activeRepoId, dependencyGranularity);
                }
              }}
            />
          ) : activeTab === "health" ? (
            <CodeHealthPanel
              key={activeRepoId ?? "none"}
              health={codeHealth}
              loading={codeHealthLoading}
              error={codeHealthError}
              onSelectFile={jumpToFile}
              onOpenFileTimeline={jumpToFileTimeline}
              onFilterByAuthor={handleFilterByAuthor}
              onAskChatbot={handleAskChatbot}
              onRetry={() => {
                if (activeRepoId) {
                  lastHealthRequestRepoRef.current = activeRepoId;
                  void loadCodeHealth(activeRepoId);
                }
              }}
            />
          ) : activeTab === "evolution" ? (
            <EvolutionStudioPanel
              key={activeRepoId ?? "none"}
              repoId={activeRepoId}
              branches={branches}
              modules={dependencyGraph?.modules ?? []}
              knownFiles={knownEvolutionFiles}
              initialSubView={evolutionSubView}
              initialFilePath={evolutionFileTarget}
              fileNavigationSeq={evolutionFileNavSeq}
              onSelectCommit={(sha) => void jumpToCommit(sha)}
              onExplainBranchDiff={(baseSha, targetSha) =>
                void handleSelectRange(baseSha, targetSha)
              }
              onOpenInMap={handleOpenModuleInMap}
              onAskChatbot={handleAskChatbot}
            />
          ) : (
            <LearningPathPanel
              key={activeRepoId ?? "none"}
              repoId={activeRepoId}
              onOpenInMap={handleOpenModuleInMap}
              onSelectCommit={(sha) => void jumpToCommit(sha)}
              onAskChatbot={handleAskChatbot}
            />
          )}
        </div>

        {/* Right Inspector & Contextual Chat Drawer */}
        <aside className="flex w-[400px] max-w-[44vw] shrink-0 flex-col border-l border-slate-800 bg-slate-900/40">
          <div className="min-h-0 flex-1 overflow-hidden">
            {activeTab === "dependencies" ? (
              <ModuleInspector
                key={activeRepoId ?? "none"}
                module={selectedModule}
                granularity={dependencyGranularity}
                files={selectedModuleFiles}
                outgoing={selectedModuleOutgoing}
                incoming={selectedModuleIncoming}
                explanation={moduleExplanation}
                explanationLoading={moduleExplanationLoading}
                explanationError={moduleExplanationError}
                loading={
                  dependencyLoading &&
                  (!dependencyGraph ||
                    dependencyGraph.granularity !== dependencyGranularity)
                }
                onSelectModule={(moduleId) => handleSelectModule(moduleId)}
                onExplainModule={(moduleId, gran, force) =>
                  void handleExplainModule(moduleId, gran, force)
                }
                onSelectFile={jumpToFile}
                onOpenFileTimeline={jumpToFileTimeline}
                onSelectCommit={(sha) => void jumpToCommit(sha)}
                onAskChatbot={handleAskChatbot}
              />
            ) : (
              <CommitInspector
                key={activeRepoId ?? "none"}
                commit={selectedCommit}
                commitLoading={commitLoading}
                range={selectedRange}
                rangeLoading={rangeLoading}
                explanation={explanation}
                explanationLoading={explanationLoading}
                explanationError={explanationError}
                onSelectCommit={(sha) => void jumpToCommit(sha)}
                onSelectRange={(start, end) => void handleSelectRange(start, end)}
                onExplainCommit={(sha, force) => void handleExplainCommit(sha, force)}
                onExplainRange={(start, end, force) => void handleExplainRange(start, end, force)}
                onSelectFile={jumpToFile}
                onOpenFileTimeline={jumpToFileTimeline}
                onAskChatbot={handleAskChatbot}
              />
            )}
          </div>

          {chatOpen && (
            <ChatbotDrawer
              key={activeRepoId ?? "none"}
              repoId={activeRepoId}
              scope={activeScope}
              messages={chatMessages}
              onMessagesChange={setChatMessages}
              onJumpCommit={(sha) => void jumpToCommit(sha)}
              onJumpFile={jumpToFile}
              onClearScope={() => setActiveScope({ type: "repo" })}
              onClose={() => setChatOpen(false)}
            />
          )}
        </aside>
      </main>
    </div>
  );
}

export default App;
