import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Bot,
  ChevronLeft,
  ChevronRight,
  FileCode2,
  FolderTree,
  GitBranch,
  GitCompare,
  History,
  Loader2,
  MessageSquare,
  Search,
  Sparkles,
} from "lucide-react";
import * as api from "../api/client";
import type {
  BranchComparisonResponse,
  BranchInfo,
  DependencyGranularity,
  ExplorerScope,
  FileTimelineResponse,
  ModuleEvolutionResponse,
  ModuleInfo,
} from "../types/explorer";

export type EvolutionSubView = "branches" | "module" | "file";

interface EvolutionStudioPanelProps {
  repoId: string;
  branches: BranchInfo[];
  modules: ModuleInfo[];
  knownFiles: string[];
  initialSubView?: EvolutionSubView;
  initialFilePath?: string | null;
  fileNavigationSeq?: number;
  onSelectCommit: (sha: string) => void;
  onExplainBranchDiff: (baseSha: string, targetSha: string) => void;
  onOpenInMap?: (moduleId: string, granularity: DependencyGranularity) => void;
  onAskChatbot: (scope: ExplorerScope) => void;
}

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

function formatDateShort(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso.slice(0, 10);
  return parsed.toISOString().slice(0, 10);
}

function statusBadgeClasses(status: string): string {
  const code = status.toUpperCase().charAt(0);
  if (code === "A") return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
  if (code === "D") return "border-rose-500/40 bg-rose-500/15 text-rose-300";
  if (code === "R") return "border-amber-500/40 bg-amber-500/15 text-amber-300";
  return "border-sky-500/40 bg-sky-500/15 text-sky-300";
}

export function EvolutionStudioPanel({
  repoId,
  branches,
  modules,
  knownFiles,
  initialSubView = "branches",
  initialFilePath = null,
  fileNavigationSeq = 0,
  onSelectCommit,
  onExplainBranchDiff,
  onOpenInMap,
  onAskChatbot,
}: EvolutionStudioPanelProps) {
  const [subView, setSubView] = useState<EvolutionSubView>(
    initialFilePath ? "file" : initialSubView,
  );

  // Branch comparison state
  const defaultBranch = useMemo(
    () => branches.find((b) => b.is_default)?.name ?? branches[0]?.name ?? "",
    [branches],
  );
  const secondaryBranch = useMemo(
    () =>
      branches.find((b) => b.name !== defaultBranch)?.name ?? defaultBranch,
    [branches, defaultBranch],
  );
  const [baseBranch, setBaseBranch] = useState(defaultBranch);
  const [targetBranch, setTargetBranch] = useState(secondaryBranch);
  const [branchComparison, setBranchComparison] =
    useState<BranchComparisonResponse | null>(null);
  const [branchLoading, setBranchLoading] = useState(false);
  const [branchError, setBranchError] = useState<string | null>(null);

  // Module evolution state
  const [moduleGranularity, setModuleGranularity] =
    useState<DependencyGranularity>("submodule");
  const [fetchedModulesByGran, setFetchedModulesByGran] = useState<
    Partial<Record<DependencyGranularity, ModuleInfo[]>>
  >({});
  const [modulesListLoading, setModulesListLoading] = useState(false);
  const [modulesListError, setModulesListError] = useState<string | null>(null);

  const propModulesForGran = useMemo(
    () => modules.filter((m) => m.granularity === moduleGranularity),
    [moduleGranularity, modules],
  );
  const hasModulesForGran =
    propModulesForGran.length > 0 ||
    fetchedModulesByGran[moduleGranularity] !== undefined;
  const filteredModules = useMemo(() => {
    if (propModulesForGran.length > 0) return propModulesForGran;
    return fetchedModulesByGran[moduleGranularity] ?? [];
  }, [fetchedModulesByGran, moduleGranularity, propModulesForGran]);

  const [selectedModuleId, setSelectedModuleId] = useState<string>(
    filteredModules[0]?.id ?? "",
  );
  const [moduleEvolution, setModuleEvolution] =
    useState<ModuleEvolutionResponse | null>(null);
  const [moduleLoading, setModuleLoading] = useState(false);
  const [moduleError, setModuleError] = useState<string | null>(null);

  // File provenance & timeline state
  const [fileQuery, setFileQuery] = useState<string>(
    initialFilePath ?? knownFiles[0] ?? "",
  );
  const [activeFilePath, setActiveFilePath] = useState<string>(
    initialFilePath ?? "",
  );
  const [fileTimeline, setFileTimeline] =
    useState<FileTimelineResponse | null>(null);
  const [fileLoading, setFileLoading] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const [scrubberIndex, setScrubberIndex] = useState(0);

  const branchSeqRef = useRef(0);
  const branchAbortRef = useRef<AbortController | null>(null);
  const depListSeqRef = useRef(0);
  const depListAbortRef = useRef<AbortController | null>(null);
  const moduleSeqRef = useRef(0);
  const moduleAbortRef = useRef<AbortController | null>(null);
  const fileSeqRef = useRef(0);
  const fileAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      branchAbortRef.current?.abort();
      depListAbortRef.current?.abort();
      moduleAbortRef.current?.abort();
      fileAbortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!baseBranch && defaultBranch) setBaseBranch(defaultBranch);
    if (!targetBranch && secondaryBranch) setTargetBranch(secondaryBranch);
  }, [baseBranch, defaultBranch, secondaryBranch, targetBranch]);

  useEffect(() => {
    if (
      subView !== "module" ||
      propModulesForGran.length > 0 ||
      fetchedModulesByGran[moduleGranularity] !== undefined
    ) {
      if (depListAbortRef.current) {
        depListSeqRef.current += 1;
        depListAbortRef.current.abort();
        depListAbortRef.current = null;
        setModulesListLoading(false);
      }
      return;
    }

    depListSeqRef.current += 1;
    const reqId = depListSeqRef.current;
    depListAbortRef.current?.abort();
    const controller = new AbortController();
    depListAbortRef.current = controller;

    setModulesListLoading(true);
    setModulesListError(null);
    void (async () => {
      try {
        const res = await api.getDependencies(
          repoId,
          moduleGranularity,
          controller.signal,
        );
        if (depListSeqRef.current !== reqId) return;
        setFetchedModulesByGran((prev) => ({
          ...prev,
          [moduleGranularity]: res.modules,
        }));
      } catch (err) {
        if (isAbortError(err) || depListSeqRef.current !== reqId) return;
        setModulesListError(
          err instanceof Error
            ? err.message
            : "Failed to load module list for granularity.",
        );
      } finally {
        if (depListSeqRef.current === reqId) {
          setModulesListLoading(false);
        }
      }
    })();
  }, [
    fetchedModulesByGran,
    moduleGranularity,
    propModulesForGran.length,
    repoId,
    subView,
  ]);

  useEffect(() => {
    if (modulesListLoading || !hasModulesForGran) {
      return;
    }
    if (filteredModules.length === 0) {
      if (selectedModuleId !== "") {
        setSelectedModuleId("");
      }
      return;
    }
    if (!filteredModules.some((m) => m.id === selectedModuleId)) {
      setSelectedModuleId(filteredModules[0].id);
    }
  }, [filteredModules, hasModulesForGran, modulesListLoading, selectedModuleId]);

  const loadBranchCompare = useCallback(
    async (base: string, target: string) => {
      if (!base || !target) return;
      branchSeqRef.current += 1;
      const reqId = branchSeqRef.current;
      branchAbortRef.current?.abort();
      const controller = new AbortController();
      branchAbortRef.current = controller;

      setBranchLoading(true);
      setBranchError(null);
      try {
        const res = await api.compareBranches(
          repoId,
          base,
          target,
          controller.signal,
        );
        if (branchSeqRef.current !== reqId) return;
        setBranchComparison(res);
      } catch (err) {
        if (isAbortError(err) || branchSeqRef.current !== reqId) return;
        setBranchComparison(null);
        setBranchError(
          err instanceof Error ? err.message : "Failed to compare branches.",
        );
      } finally {
        if (branchSeqRef.current === reqId) {
          setBranchLoading(false);
        }
      }
    },
    [repoId],
  );

  const resetModuleEvolution = useCallback(() => {
    moduleSeqRef.current += 1;
    moduleAbortRef.current?.abort();
    moduleAbortRef.current = null;
    setModuleLoading(false);
    setModuleEvolution(null);
    setModuleError(null);
  }, []);

  const loadModuleEvolution = useCallback(
    async (moduleId: string, granularity: DependencyGranularity) => {
      if (!moduleId) return;
      moduleSeqRef.current += 1;
      const reqId = moduleSeqRef.current;
      moduleAbortRef.current?.abort();
      const controller = new AbortController();
      moduleAbortRef.current = controller;

      setModuleLoading(true);
      setModuleError(null);
      try {
        const res = await api.getModuleEvolution(
          repoId,
          moduleId,
          granularity,
          controller.signal,
        );
        if (moduleSeqRef.current !== reqId) return;
        setModuleEvolution(res);
      } catch (err) {
        if (isAbortError(err) || moduleSeqRef.current !== reqId) return;
        setModuleEvolution(null);
        setModuleError(
          err instanceof Error
            ? err.message
            : "Failed to load module evolution.",
        );
      } finally {
        if (moduleSeqRef.current === reqId) {
          setModuleLoading(false);
        }
      }
    },
    [repoId],
  );

  const loadFileTimeline = useCallback(
    async (path: string) => {
      const cleaned = path.trim();
      if (!cleaned) return;
      fileSeqRef.current += 1;
      const reqId = fileSeqRef.current;
      fileAbortRef.current?.abort();
      const controller = new AbortController();
      fileAbortRef.current = controller;

      setActiveFilePath(cleaned);
      setFileLoading(true);
      setFileError(null);
      try {
        const res = await api.getFileTimeline(
          repoId,
          cleaned,
          controller.signal,
        );
        if (fileSeqRef.current !== reqId) return;
        setFileTimeline(res);
        setScrubberIndex(Math.max(0, res.timeline.length - 1));
      } catch (err) {
        if (isAbortError(err) || fileSeqRef.current !== reqId) return;
        setFileTimeline(null);
        setFileError(
          err instanceof Error ? err.message : "Failed to load file timeline.",
        );
      } finally {
        if (fileSeqRef.current === reqId) {
          setFileLoading(false);
        }
      }
    },
    [repoId],
  );

  // Auto-load branch comparison when entering branches sub-view
  useEffect(() => {
    if (subView === "branches" && baseBranch && targetBranch) {
      void loadBranchCompare(baseBranch, targetBranch);
    }
  }, [baseBranch, loadBranchCompare, subView, targetBranch]);

  // Auto-load module evolution when entering module sub-view with a valid module for the active granularity
  useEffect(() => {
    if (
      subView === "module" &&
      selectedModuleId &&
      filteredModules.some((m) => m.id === selectedModuleId)
    ) {
      void loadModuleEvolution(selectedModuleId, moduleGranularity);
    }
  }, [
    filteredModules,
    loadModuleEvolution,
    moduleGranularity,
    selectedModuleId,
    subView,
  ]);

  // Respond to external jump-to-file-timeline triggers
  useEffect(() => {
    if (initialFilePath) {
      setSubView("file");
      setFileQuery(initialFilePath);
      void loadFileTimeline(initialFilePath);
    }
  }, [fileNavigationSeq, initialFilePath, loadFileTimeline]);

  // Auto-load initial file when user opens file sub-view with a known file and no loaded timeline
  useEffect(() => {
    if (
      subView === "file" &&
      !activeFilePath &&
      !fileTimeline &&
      !fileLoading &&
      knownFiles.length > 0
    ) {
      const firstFile = knownFiles[0];
      setFileQuery(firstFile);
      void loadFileTimeline(firstFile);
    }
  }, [activeFilePath, fileLoading, fileTimeline, knownFiles, loadFileTimeline, subView]);

  const fileSuggestions = useMemo(() => {
    const q = fileQuery.trim().toLowerCase();
    const unique = Array.from(new Set(knownFiles));
    if (!q) return unique.slice(0, 12);
    return unique.filter((p) => p.toLowerCase().includes(q)).slice(0, 12);
  }, [fileQuery, knownFiles]);

  const scrubbedEntry = useMemo(() => {
    if (!fileTimeline || fileTimeline.timeline.length === 0) return null;
    const bounded = Math.min(
      Math.max(0, scrubberIndex),
      fileTimeline.timeline.length - 1,
    );
    return fileTimeline.timeline[bounded];
  }, [fileTimeline, scrubberIndex]);

  const maxModuleCommitChurn = useMemo(() => {
    if (!moduleEvolution || moduleEvolution.timeline.length === 0) return 1;
    return Math.max(
      1,
      ...moduleEvolution.timeline.map((c) => c.total_churn || 1),
    );
  }, [moduleEvolution]);

  const openFileInTimeline = (path: string) => {
    setSubView("file");
    setFileQuery(path);
    void loadFileTimeline(path);
  };

  return (
    <div className="flex h-full flex-col overflow-hidden bg-slate-950 text-slate-100">
      {/* Studio Sub-Navigation */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/40 px-4 py-2.5">
        <div className="flex items-center gap-2">
          <History className="h-4 w-4 text-sky-400" />
          <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-200">
            Evolution Studio
          </h2>
        </div>

        <div
          role="tablist"
          aria-label="Evolution Studio views"
          className="inline-flex rounded-md border border-slate-700 bg-slate-950 p-0.5 text-xs"
        >
          <button
            type="button"
            role="tab"
            aria-selected={subView === "branches"}
            onClick={() => setSubView("branches")}
            className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 font-medium transition ${
              subView === "branches"
                ? "bg-sky-500/20 text-sky-200"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <GitCompare className="h-3.5 w-3.5" />
            <span>Branch Comparison</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subView === "module"}
            onClick={() => setSubView("module")}
            className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 font-medium transition ${
              subView === "module"
                ? "bg-sky-500/20 text-sky-200"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <FolderTree className="h-3.5 w-3.5" />
            <span>Module Evolution</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subView === "file"}
            onClick={() => setSubView("file")}
            className={`inline-flex items-center gap-1.5 rounded px-2.5 py-1 font-medium transition ${
              subView === "file"
                ? "bg-sky-500/20 text-sky-200"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <FileCode2 className="h-3.5 w-3.5" />
            <span>File Provenance &amp; Timeline</span>
          </button>
        </div>
      </div>

      {/* Main Content */}
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {subView === "branches" && (
          <section aria-label="Branch Comparison" className="space-y-4">
            <div className="flex flex-wrap items-end justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/50 p-3">
              <div className="flex flex-wrap items-end gap-3">
                <label className="flex flex-col gap-1 text-[11px] text-slate-400">
                  <span>Base branch</span>
                  <select
                    aria-label="Base branch"
                    value={baseBranch}
                    onChange={(e) => setBaseBranch(e.target.value)}
                    className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
                  >
                    {branches.map((b) => (
                      <option key={b.name} value={b.name}>
                        {b.name}
                        {b.is_default ? " (default)" : ""}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="flex flex-col gap-1 text-[11px] text-slate-400">
                  <span>Target branch</span>
                  <select
                    aria-label="Target branch"
                    value={targetBranch}
                    onChange={(e) => setTargetBranch(e.target.value)}
                    className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
                  >
                    {branches.map((b) => (
                      <option key={b.name} value={b.name}>
                        {b.name}
                        {b.is_default ? " (default)" : ""}
                      </option>
                    ))}
                  </select>
                </label>

                <button
                  type="button"
                  onClick={() => void loadBranchCompare(baseBranch, targetBranch)}
                  disabled={!baseBranch || !targetBranch || branchLoading}
                  className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-sky-500 disabled:opacity-50"
                >
                  <GitCompare className="h-3.5 w-3.5 text-sky-400" />
                  <span>Compare</span>
                </button>
              </div>

              {branchComparison && (
                <button
                  type="button"
                  disabled={branchComparison.base_sha === branchComparison.target_sha}
                  onClick={() =>
                    onExplainBranchDiff(
                      branchComparison.base_sha,
                      branchComparison.target_sha,
                    )
                  }
                  className="inline-flex items-center gap-1.5 rounded-md bg-violet-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-violet-500 disabled:opacity-40"
                >
                  <Bot className="h-3.5 w-3.5" />
                  <span>Explain Branch Diff</span>
                </button>
              )}
            </div>

            {branches.length === 0 && (
              <p className="rounded-lg border border-slate-800 bg-slate-900/40 p-6 text-center text-xs text-slate-400">
                No branches found in this repository.
              </p>
            )}

            {branchLoading && !branchComparison && (
              <div className="flex items-center justify-center gap-2 py-8 text-xs text-slate-400">
                <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
                <span>Comparing branches via merge-base...</span>
              </div>
            )}

            {branchError && (
              <div className="flex items-center gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
                <span>{branchError}</span>
              </div>
            )}

            {branchComparison && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
                  <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
                    <div className="text-[11px] text-slate-400">Merge Base</div>
                    {branchComparison.merge_base ? (
                      <button
                        type="button"
                        onClick={() => onSelectCommit(branchComparison.merge_base!)}
                        className="mt-1 font-mono text-sm font-semibold text-sky-300 hover:underline"
                      >
                        {branchComparison.merge_base.slice(0, 7)}
                      </button>
                    ) : (
                      <div className="mt-1 text-xs text-slate-500">Unrelated</div>
                    )}
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
                    <div className="text-[11px] text-slate-400">Ahead / Behind</div>
                    <div className="mt-1 flex items-center gap-2 font-mono text-sm font-semibold">
                      <span className="text-emerald-300">
                        +{branchComparison.ahead_count} ahead
                      </span>
                      <span className="text-amber-300">
                        -{branchComparison.behind_count} behind
                      </span>
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
                    <div className="text-[11px] text-slate-400">Diff Footprint</div>
                    <div className="mt-1 font-mono text-xs text-slate-200">
                      {branchComparison.diff_stats.files_changed} files ·{" "}
                      <span className="text-emerald-400">
                        +{branchComparison.diff_stats.additions}
                      </span>{" "}
                      <span className="text-rose-400">
                        -{branchComparison.diff_stats.deletions}
                      </span>
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
                    <div className="text-[11px] text-slate-400">Touched Modules</div>
                    <div className="mt-1 text-lg font-semibold text-slate-100">
                      {branchComparison.touched_modules.length}
                    </div>
                  </div>
                </div>

                {branchComparison.touched_modules.length > 0 && (
                  <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
                    <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-300">
                      Touched Modules
                    </h3>
                    <div className="flex flex-wrap gap-2">
                      {branchComparison.touched_modules.map((mod) => (
                        <button
                          key={mod.module_id}
                          type="button"
                          onClick={() => {
                            resetModuleEvolution();
                            setModuleGranularity("submodule");
                            setSelectedModuleId(mod.module_id);
                            setSubView("module");
                          }}
                          className="inline-flex items-center gap-2 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs hover:border-sky-500"
                        >
                          <span className="font-mono text-sky-300">{mod.module_id}</span>
                          <span className="text-[11px] text-slate-400">
                            {mod.file_count} files
                          </span>
                          <span className="font-mono text-[11px]">
                            <span className="text-emerald-400">+{mod.additions}</span>{" "}
                            <span className="text-rose-400">-{mod.deletions}</span>
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                  <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
                    <h3 className="mb-2 text-xs font-semibold text-emerald-300">
                      Ahead Commits ({branchComparison.ahead_commits.length})
                    </h3>
                    {branchComparison.ahead_commits.length === 0 ? (
                      <p className="text-xs text-slate-500">
                        No commits ahead of {branchComparison.base_branch}.
                      </p>
                    ) : (
                      <ul className="max-h-56 space-y-1.5 overflow-y-auto text-xs">
                        {branchComparison.ahead_commits.map((c) => (
                          <li
                            key={c.sha}
                            className="flex items-center justify-between gap-2 rounded border border-slate-800/80 bg-slate-950/70 px-2.5 py-1.5"
                          >
                            <div className="flex min-w-0 items-center gap-2">
                              <button
                                type="button"
                                onClick={() => onSelectCommit(c.sha)}
                                className="shrink-0 font-mono text-sky-300 hover:underline"
                              >
                                {c.sha.slice(0, 7)}
                              </button>
                              <span className="truncate text-slate-200">{c.subject}</span>
                            </div>
                            <span className="shrink-0 text-[10px] text-slate-500">
                              {formatDateShort(c.author_date)}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
                    <h3 className="mb-2 text-xs font-semibold text-amber-300">
                      Behind Commits ({branchComparison.behind_commits.length})
                    </h3>
                    {branchComparison.behind_commits.length === 0 ? (
                      <p className="text-xs text-slate-500">
                        Up to date with {branchComparison.base_branch}.
                      </p>
                    ) : (
                      <ul className="max-h-56 space-y-1.5 overflow-y-auto text-xs">
                        {branchComparison.behind_commits.map((c) => (
                          <li
                            key={c.sha}
                            className="flex items-center justify-between gap-2 rounded border border-slate-800/80 bg-slate-950/70 px-2.5 py-1.5"
                          >
                            <div className="flex min-w-0 items-center gap-2">
                              <button
                                type="button"
                                onClick={() => onSelectCommit(c.sha)}
                                className="shrink-0 font-mono text-sky-300 hover:underline"
                              >
                                {c.sha.slice(0, 7)}
                              </button>
                              <span className="truncate text-slate-200">{c.subject}</span>
                            </div>
                            <span className="shrink-0 text-[10px] text-slate-500">
                              {formatDateShort(c.author_date)}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>

                <div className="rounded-lg border border-slate-800 bg-slate-900/40 p-3">
                  <h3 className="mb-2 text-xs font-semibold text-slate-200">
                    Diff Files ({branchComparison.diff_files.length})
                  </h3>
                  {branchComparison.diff_files.length === 0 ? (
                    <p className="text-xs text-slate-500">
                      No file differences between {branchComparison.base_branch} and{" "}
                      {branchComparison.target_branch}.
                    </p>
                  ) : (
                    <ul className="max-h-64 space-y-1 overflow-y-auto text-xs">
                      {branchComparison.diff_files.map((file) => (
                        <li
                          key={`${file.status}-${file.old_path ?? ""}-${file.path}`}
                          className="flex items-center justify-between gap-2 rounded border border-slate-800/80 bg-slate-950/70 px-2.5 py-1.5"
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            <span
                              className={`inline-flex h-5 w-5 shrink-0 items-center justify-center rounded border font-mono text-[10px] font-bold ${statusBadgeClasses(
                                file.status,
                              )}`}
                            >
                              {file.status}
                            </span>
                            <button
                              type="button"
                              onClick={() => openFileInTimeline(file.path)}
                              className="truncate text-left font-mono text-sky-300 hover:underline"
                              title={`Open File Timeline for ${file.path}`}
                            >
                              {file.old_path ? `${file.old_path} → ${file.path}` : file.path}
                            </button>
                            <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                              {file.module_id}
                            </span>
                          </div>
                          <div className="shrink-0 font-mono text-[11px]">
                            <span className="text-emerald-400">+{file.additions}</span>{" "}
                            <span className="text-rose-400">-{file.deletions}</span>
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            )}
          </section>
        )}

        {subView === "module" && (
          <section aria-label="Module Evolution" className="space-y-4">
            <div className="flex flex-wrap items-end justify-between gap-3 rounded-lg border border-slate-800 bg-slate-900/50 p-3">
              <div className="flex flex-wrap items-end gap-3">
                <label className="flex flex-col gap-1 text-[11px] text-slate-400">
                  <span>Module</span>
                  <select
                    aria-label="Select module"
                    value={selectedModuleId}
                    onChange={(e) => setSelectedModuleId(e.target.value)}
                    className="min-w-[220px] rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
                  >
                    {filteredModules.map((m) => (
                      <option key={`${m.granularity}-${m.id}`} value={m.id}>
                        {m.id} ({m.file_count} files)
                      </option>
                    ))}
                  </select>
                </label>

                <div className="inline-flex rounded-md border border-slate-700 bg-slate-950 p-0.5 text-[11px]">
                  <button
                    type="button"
                    onClick={() => {
                      if (moduleGranularity !== "submodule") {
                        resetModuleEvolution();
                        setModuleGranularity("submodule");
                      }
                    }}
                    className={`rounded px-2.5 py-1 font-medium ${
                      moduleGranularity === "submodule"
                        ? "bg-sky-500/20 text-sky-200"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Submodule
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (moduleGranularity !== "top_level") {
                        resetModuleEvolution();
                        setModuleGranularity("top_level");
                      }
                    }}
                    className={`rounded px-2.5 py-1 font-medium ${
                      moduleGranularity === "top_level"
                        ? "bg-sky-500/20 text-sky-200"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Top-Level
                  </button>
                </div>
              </div>

              {moduleEvolution && (
                <div className="flex items-center gap-2">
                  {onOpenInMap && (
                    <button
                      type="button"
                      onClick={() =>
                        onOpenInMap(
                          moduleEvolution.module_id,
                          moduleEvolution.granularity,
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-200 hover:border-sky-500"
                    >
                      <GitBranch className="h-3.5 w-3.5 text-sky-400" />
                      <span>Open in Map</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() =>
                      onAskChatbot({
                        type: "module",
                        moduleId: moduleEvolution.module_id,
                        granularity: moduleEvolution.granularity,
                        label: moduleEvolution.module_id,
                      })
                    }
                    className="inline-flex items-center gap-1 rounded-md bg-sky-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500"
                  >
                    <MessageSquare className="h-3.5 w-3.5" />
                    <span>Ask Chatbot</span>
                  </button>
                </div>
              )}
            </div>

            {modulesListLoading && filteredModules.length === 0 && (
              <div className="flex items-center justify-center gap-2 py-8 text-xs text-slate-400">
                <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
                <span>Loading modules for {moduleGranularity}...</span>
              </div>
            )}

            {modulesListError && filteredModules.length === 0 && (
              <div className="flex items-center gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
                <span>{modulesListError}</span>
              </div>
            )}

            {!modulesListLoading && !modulesListError && filteredModules.length === 0 && (
              <p className="rounded-lg border border-slate-800 bg-slate-900/40 p-6 text-center text-xs text-slate-400">
                No modules indexed yet for this repository.
              </p>
            )}

            {moduleLoading && !moduleEvolution && (
              <div className="flex items-center justify-center gap-2 py-8 text-xs text-slate-400">
                <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
                <span>Loading module evolution timeline...</span>
              </div>
            )}

            {moduleError && (
              <div className="flex items-center gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
                <span>{moduleError}</span>
              </div>
            )}

            {moduleEvolution && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
                  <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
                    <div className="text-[11px] text-slate-400">Module Commits</div>
                    <div className="mt-1 text-lg font-semibold text-slate-100">
                      {moduleEvolution.summary.total_commits}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
                    <div className="text-[11px] text-slate-400">Total Churn</div>
                    <div className="mt-1 font-mono text-sm font-semibold">
                      <span className="text-emerald-400">
                        +{moduleEvolution.summary.total_additions}
                      </span>{" "}
                      <span className="text-rose-400">
                        -{moduleEvolution.summary.total_deletions}
                      </span>
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
                    <div className="text-[11px] text-slate-400">Active Span</div>
                    <div className="mt-1 font-mono text-xs text-slate-200">
                      {formatDateShort(moduleEvolution.summary.first_commit_at)} →{" "}
                      {formatDateShort(moduleEvolution.summary.last_commit_at)}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
                    <div className="text-[11px] text-slate-400">Contributors</div>
                    <div className="mt-1 text-lg font-semibold text-slate-100">
                      {moduleEvolution.contributors.length}
                    </div>
                  </div>
                </div>

                {moduleEvolution.contributors.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {moduleEvolution.contributors.map((c) => (
                      <span
                        key={c.author_email}
                        className="rounded-md border border-slate-800 bg-slate-900/70 px-2.5 py-1 text-[11px] text-slate-200"
                      >
                        {c.author_name}{" "}
                        <span className="font-mono text-slate-400">
                          ({c.commits} commits · {c.lines_touched} lines)
                        </span>
                      </span>
                    ))}
                  </div>
                )}

                <div className="space-y-2">
                  {moduleEvolution.timeline.map((commit) => {
                    const barWidth = Math.max(
                      6,
                      Math.round((commit.total_churn / maxModuleCommitChurn) * 100),
                    );
                    return (
                      <div
                        key={commit.sha}
                        className="rounded-lg border border-slate-800 bg-slate-900/40 p-3"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex min-w-0 items-center gap-2">
                            <button
                              type="button"
                              onClick={() => onSelectCommit(commit.sha)}
                              className="shrink-0 rounded bg-slate-950 px-2 py-0.5 font-mono text-xs text-sky-300 ring-1 ring-slate-800 hover:ring-sky-500"
                            >
                              {commit.sha.slice(0, 7)}
                            </button>
                            <button
                              type="button"
                              onClick={() => onSelectCommit(commit.sha)}
                              className="truncate text-left text-xs font-medium text-slate-100 hover:text-sky-300"
                            >
                              {commit.subject}
                            </button>
                          </div>
                          <div className="flex items-center gap-2 text-[11px] text-slate-400">
                            <span>{commit.author_name}</span>
                            <span className="font-mono">
                              {formatDateShort(commit.author_date)}
                            </span>
                            <span className="font-mono">
                              <span className="text-emerald-400">+{commit.additions}</span>{" "}
                              <span className="text-rose-400">-{commit.deletions}</span>
                            </span>
                          </div>
                        </div>
                        <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                          <div
                            className="h-full rounded-full bg-sky-400/80"
                            style={{ width: `${barWidth}%` }}
                          />
                        </div>
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {commit.files.map((f) => (
                            <button
                              key={`${commit.sha}-${f.path}`}
                              type="button"
                              onClick={() => openFileInTimeline(f.path)}
                              className="rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-300 hover:border-sky-500 hover:text-sky-200"
                            >
                              {f.old_path ? `${f.old_path} → ${f.path}` : f.path}
                            </button>
                          ))}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </section>
        )}

        {subView === "file" && (
          <section aria-label="File Provenance and Timeline" className="space-y-4">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void loadFileTimeline(fileQuery);
              }}
              className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-800 bg-slate-900/50 p-3"
            >
              <div className="relative min-w-[240px] flex-1">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                <input
                  type="text"
                  aria-label="File path for timeline"
                  value={fileQuery}
                  onChange={(e) => setFileQuery(e.target.value)}
                  placeholder="Enter repo file path (e.g. src/app/main.py)..."
                  className="w-full rounded-md border border-slate-700 bg-slate-950 py-1.5 pl-8 pr-3 font-mono text-xs text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <button
                type="submit"
                disabled={!fileQuery.trim() || fileLoading}
                className="inline-flex items-center gap-1.5 rounded-md bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
              >
                <History className="h-3.5 w-3.5" />
                <span>Trace File Timeline</span>
              </button>

              {fileTimeline && (
                <button
                  type="button"
                  onClick={() =>
                    onAskChatbot({
                      type: "file",
                      path: fileTimeline.file_path,
                      label: fileTimeline.file_path,
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-sky-500"
                >
                  <MessageSquare className="h-3.5 w-3.5 text-sky-400" />
                  <span>Ask Chatbot about file</span>
                </button>
              )}
            </form>

            {fileSuggestions.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-slate-500">Suggestions:</span>
                {fileSuggestions.map((path) => (
                  <button
                    key={path}
                    type="button"
                    onClick={() => openFileInTimeline(path)}
                    className={`rounded border px-2 py-0.5 font-mono text-[11px] transition ${
                      activeFilePath === path
                        ? "border-sky-500 bg-sky-500/15 text-sky-200"
                        : "border-slate-800 bg-slate-900/70 text-slate-300 hover:border-slate-600"
                    }`}
                  >
                    {path}
                  </button>
                ))}
              </div>
            )}

            {fileLoading && !fileTimeline && (
              <div className="flex items-center justify-center gap-2 py-8 text-xs text-slate-400">
                <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
                <span>Tracing file rename &amp; commit provenance...</span>
              </div>
            )}

            {fileError && (
              <div className="flex items-center gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
                <span>{fileError}</span>
              </div>
            )}

            {fileTimeline && (
              <div className="space-y-4">
                {/* First Introduced & Rename Provenance */}
                <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3.5">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <Sparkles className="h-3.5 w-3.5 text-emerald-400" />
                        <span className="text-[11px] font-semibold uppercase tracking-wide text-emerald-300">
                          First Introduced
                        </span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                          {fileTimeline.module_id}
                        </span>
                      </div>
                      <p className="mt-1 text-xs font-medium text-slate-100">
                        {fileTimeline.first_introduced.subject}
                      </p>
                      <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                        <button
                          type="button"
                          onClick={() =>
                            onSelectCommit(fileTimeline.first_introduced.sha)
                          }
                          className="font-mono text-sky-300 hover:underline"
                        >
                          {fileTimeline.first_introduced.sha.slice(0, 7)}
                        </button>
                        <span>by {fileTimeline.first_introduced.author_name}</span>
                        <span className="font-mono">
                          {formatDateShort(fileTimeline.first_introduced.author_date)}
                        </span>
                        {fileTimeline.first_introduced.old_path && (
                          <span className="rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[10px] text-amber-200">
                            Originally: {fileTimeline.first_introduced.old_path} →{" "}
                            {fileTimeline.first_introduced.current_path}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="text-right font-mono text-xs">
                      <div className="text-slate-300">
                        {fileTimeline.summary.total_commits} commits
                      </div>
                      <div>
                        <span className="text-emerald-400">
                          +{fileTimeline.summary.total_additions}
                        </span>{" "}
                        <span className="text-rose-400">
                          -{fileTimeline.summary.total_deletions}
                        </span>
                      </div>
                    </div>
                  </div>

                  {fileTimeline.rename_history.length > 0 && (
                    <div className="mt-3 border-t border-slate-800 pt-2.5">
                      <div className="mb-1.5 text-[11px] font-semibold text-amber-300">
                        Rename Trail ({fileTimeline.rename_history.length})
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {fileTimeline.rename_history.map((ren) => (
                          <button
                            key={`${ren.sha}-${ren.old_path}-${ren.new_path}`}
                            type="button"
                            onClick={() => onSelectCommit(ren.sha)}
                            className="inline-flex items-center gap-1.5 rounded border border-amber-500/35 bg-amber-500/10 px-2 py-1 font-mono text-[11px] text-amber-100 hover:border-amber-400"
                          >
                            <span>{ren.old_path}</span>
                            <span>→</span>
                            <span>{ren.new_path}</span>
                            <span className="text-[10px] text-amber-300">
                              ({ren.sha.slice(0, 7)})
                            </span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>

                {/* Timeline Scrubber */}
                {fileTimeline.timeline.length > 0 && scrubbedEntry && (
                  <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3.5">
                    <div className="mb-2 flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-200">
                        Timeline Scrubber (Revision{" "}
                        {Math.min(
                          scrubberIndex + 1,
                          fileTimeline.timeline.length,
                        )}{" "}
                        of {fileTimeline.timeline.length})
                      </span>
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          aria-label="Previous revision"
                          disabled={scrubberIndex <= 0}
                          onClick={() =>
                            setScrubberIndex((prev) => Math.max(0, prev - 1))
                          }
                          className="rounded border border-slate-700 bg-slate-950 p-1 text-slate-300 hover:border-sky-500 disabled:opacity-40"
                        >
                          <ChevronLeft className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          aria-label="Next revision"
                          disabled={
                            scrubberIndex >= fileTimeline.timeline.length - 1
                          }
                          onClick={() =>
                            setScrubberIndex((prev) =>
                              Math.min(
                                fileTimeline.timeline.length - 1,
                                prev + 1,
                              ),
                            )
                          }
                          className="rounded border border-slate-700 bg-slate-950 p-1 text-slate-300 hover:border-sky-500 disabled:opacity-40"
                        >
                          <ChevronRight className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    <input
                      type="range"
                      aria-label="Scrub file history timeline"
                      min={0}
                      max={Math.max(0, fileTimeline.timeline.length - 1)}
                      value={Math.min(
                        scrubberIndex,
                        Math.max(0, fileTimeline.timeline.length - 1),
                      )}
                      onChange={(e) => setScrubberIndex(Number(e.target.value))}
                      className="w-full accent-sky-400"
                    />

                    <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-800 bg-slate-950 px-3 py-2 text-xs">
                      <div className="flex min-w-0 items-center gap-2">
                        <span
                          className={`inline-flex h-5 w-5 shrink-0 items-center justify-center rounded border font-mono text-[10px] font-bold ${statusBadgeClasses(
                            scrubbedEntry.status,
                          )}`}
                        >
                          {scrubbedEntry.status}
                        </span>
                        <button
                          type="button"
                          onClick={() => onSelectCommit(scrubbedEntry.sha)}
                          className="shrink-0 font-mono text-sky-300 hover:underline"
                        >
                          {scrubbedEntry.sha.slice(0, 7)}
                        </button>
                        <span className="truncate font-medium text-slate-100">
                          {scrubbedEntry.subject}
                        </span>
                      </div>
                      <div className="flex shrink-0 items-center gap-2 font-mono text-[11px] text-slate-400">
                        <span>{formatDateShort(scrubbedEntry.author_date)}</span>
                        <span className="text-emerald-400">
                          +{scrubbedEntry.additions}
                        </span>
                        <span className="text-rose-400">
                          -{scrubbedEntry.deletions}
                        </span>
                      </div>
                    </div>
                  </div>
                )}

                {/* Full Commit List */}
                <div className="rounded-lg border border-slate-800 bg-slate-900/40 divide-y divide-slate-800/80">
                  {fileTimeline.timeline.map((entry, idx) => (
                    <div
                      key={entry.sha}
                      className={`flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-xs ${
                        idx === scrubberIndex ? "bg-sky-500/10" : "hover:bg-slate-900/70"
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span
                          className={`inline-flex h-5 w-5 shrink-0 items-center justify-center rounded border font-mono text-[10px] font-bold ${statusBadgeClasses(
                            entry.status,
                          )}`}
                        >
                          {entry.status}
                        </span>
                        <button
                          type="button"
                          onClick={() => onSelectCommit(entry.sha)}
                          className="shrink-0 font-mono text-sky-300 hover:underline"
                        >
                          {entry.sha.slice(0, 7)}
                        </button>
                        <button
                          type="button"
                          onClick={() => onSelectCommit(entry.sha)}
                          className="truncate text-left text-slate-100 hover:text-sky-300"
                        >
                          {entry.subject}
                        </button>
                        {entry.old_path && (
                          <span className="shrink-0 font-mono text-[10px] text-amber-300">
                            ({entry.old_path} → {entry.path})
                          </span>
                        )}
                      </div>
                      <div className="flex shrink-0 items-center gap-2 text-[11px] text-slate-400">
                        <span>{entry.author_name}</span>
                        <span className="font-mono">
                          {formatDateShort(entry.author_date)}
                        </span>
                        <span className="font-mono">
                          <span className="text-emerald-400">+{entry.additions}</span>{" "}
                          <span className="text-rose-400">-{entry.deletions}</span>
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
