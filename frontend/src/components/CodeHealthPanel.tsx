import { useMemo, useState } from "react";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  FileCode2,
  Filter,
  Flame,
  FolderTree,
  GitCommitHorizontal,
  History,
  Link2,
  Loader2,
  MessageSquare,
  RefreshCw,
  Search,
  Users,
  X,
} from "lucide-react";
import type { CodeHealthResponse, ExplorerScope } from "../types/explorer";

interface CodeHealthPanelProps {
  health: CodeHealthResponse | null;
  loading?: boolean;
  error?: string | null;
  onSelectFile: (path: string) => void;
  onOpenFileTimeline?: (path: string) => void;
  onFilterByAuthor: (authorEmail: string) => void;
  onAskChatbot: (scope: ExplorerScope) => void;
  onRetry?: () => void;
}

const AUTHOR_BAR_COLORS = [
  "bg-sky-400",
  "bg-emerald-400",
  "bg-violet-400",
  "bg-amber-400",
  "bg-rose-400",
  "bg-slate-500",
];

function formatPercent(ratio: number): string {
  return `${Math.round(ratio * 100)}%`;
}

function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso.slice(0, 10);
  return parsed.toISOString().slice(0, 10);
}

export function CodeHealthPanel({
  health,
  loading = false,
  error = null,
  onSelectFile,
  onOpenFileTimeline,
  onFilterByAuthor,
  onAskChatbot,
  onRetry,
}: CodeHealthPanelProps) {
  const [hotspotView, setHotspotView] = useState<"files" | "modules">("files");
  const [hotspotQuery, setHotspotQuery] = useState("");
  const [defaultBranchOnly, setDefaultBranchOnly] = useState(false);
  const [coChangeFileFilter, setCoChangeFileFilter] = useState("");
  const [singleOwnerOnly, setSingleOwnerOnly] = useState(false);

  const filteredFileHotspots = useMemo(() => {
    if (!health) return [];
    const q = hotspotQuery.trim().toLowerCase();
    return health.file_hotspots.filter((item) => {
      if (defaultBranchOnly && !item.on_default_branch) return false;
      if (!q) return true;
      return (
        item.path.toLowerCase().includes(q) ||
        item.module_id.toLowerCase().includes(q)
      );
    });
  }, [defaultBranchOnly, health, hotspotQuery]);

  const filteredModuleHotspots = useMemo(() => {
    if (!health) return [];
    const q = hotspotQuery.trim().toLowerCase();
    return health.module_hotspots.filter((item) => {
      if (!q) return true;
      return (
        item.module_id.toLowerCase().includes(q) ||
        item.module_name.toLowerCase().includes(q)
      );
    });
  }, [health, hotspotQuery]);

  const filteredCoChanges = useMemo(() => {
    if (!health) return [];
    const q = coChangeFileFilter.trim().toLowerCase();
    if (!q) return health.co_changes;
    return health.co_changes.filter(
      (pair) =>
        pair.file_a.toLowerCase().includes(q) ||
        pair.file_b.toLowerCase().includes(q),
    );
  }, [coChangeFileFilter, health]);

  const filteredOwnership = useMemo(() => {
    if (!health) return [];
    if (!singleOwnerOnly) return health.module_ownership;
    return health.module_ownership.filter((mod) => mod.is_single_owner);
  }, [health, singleOwnerOnly]);

  if (loading && !health) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-slate-400">
        <Loader2 className="h-6 w-6 animate-spin text-sky-400" />
        <p className="text-xs">Computing code health hotspots, co-change coupling, and ownership...</p>
      </div>
    );
  }

  if (error && !health) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
        <AlertCircle className="h-7 w-7 text-rose-400" />
        <div>
          <p className="text-sm font-medium text-rose-200">
            Unable to load Code Health analytics
          </p>
          <p className="mt-1 max-w-md text-xs text-slate-400">{error}</p>
        </div>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-slate-500"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            <span>Retry</span>
          </button>
        )}
      </div>
    );
  }

  if (!health) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center text-slate-400">
        <Activity className="h-8 w-8 text-slate-700" />
        <p className="text-xs">Select a ready repository to inspect Code Health analytics.</p>
      </div>
    );
  }

  const { metadata } = health;
  const maxFileCommits = Math.max(
    1,
    ...health.file_hotspots.map((item) => item.commit_count),
  );
  const maxModuleCommits = Math.max(
    1,
    ...health.module_hotspots.map((item) => item.commit_count),
  );

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-slate-950 p-4 text-slate-100">
      {/* Top KPI Summary Strip */}
      <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span className="inline-flex items-center gap-1.5 font-medium text-slate-300">
              <Flame className="h-3.5 w-3.5 text-amber-400" />
              Hotspot Files
            </span>
            <span>{metadata.total_commits_analyzed} commits</span>
          </div>
          <p className="mt-1 text-lg font-semibold text-slate-100">
            {health.file_hotspots.length}
          </p>
          <p className="truncate text-[11px] text-slate-400">
            {health.file_hotspots[0]
              ? `Top: ${health.file_hotspots[0].path} (${health.file_hotspots[0].commit_count} commits)`
              : "No file churn recorded"}
          </p>
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span className="inline-flex items-center gap-1.5 font-medium text-slate-300">
              <Link2 className="h-3.5 w-3.5 text-sky-400" />
              Co-Change Pairs
            </span>
            <span>support &gt;= {metadata.min_co_change_support}</span>
          </div>
          <p className="mt-1 text-lg font-semibold text-slate-100">
            {health.co_changes.length}
          </p>
          <p className="truncate text-[11px] text-slate-400">
            {metadata.excluded_bulk_commits} bulk commits (&gt;{metadata.bulk_commit_file_limit} files) excluded
          </p>
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span className="inline-flex items-center gap-1.5 font-medium text-slate-300">
              <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />
              Single-Owner Areas
            </span>
            <span>
              &gt;= {metadata.min_owner_commits} commits · &gt;= {formatPercent(metadata.single_owner_threshold)}
            </span>
          </div>
          <p className="mt-1 text-lg font-semibold text-slate-100">
            {health.single_owner_areas.length}
          </p>
          <p className="truncate text-[11px] text-slate-400">
            {health.module_ownership.length} modules analyzed
          </p>
        </div>
      </div>

      {/* Section 1: Hotspots */}
      <section
        aria-label="Hotspots"
        className="mb-4 rounded-lg border border-slate-800 bg-slate-900/40"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-3.5 py-2.5">
          <div className="flex items-center gap-2">
            <Flame className="h-4 w-4 text-amber-400" />
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-200">
              Churn &amp; Recency Hotspots
            </h2>
            {metadata.head_commit_date && (
              <span className="text-[11px] text-slate-400">
                30d / 90d relative to head ({formatShortDate(metadata.head_commit_date)})
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-md border border-slate-700 bg-slate-950 p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setHotspotView("files")}
                className={`rounded px-2 py-0.5 font-medium transition ${
                  hotspotView === "files"
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Files ({health.file_hotspots.length})
              </button>
              <button
                type="button"
                onClick={() => setHotspotView("modules")}
                className={`rounded px-2 py-0.5 font-medium transition ${
                  hotspotView === "modules"
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Modules ({health.module_hotspots.length})
              </button>
            </div>

            {hotspotView === "files" && (
              <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-300">
                <input
                  type="checkbox"
                  checked={defaultBranchOnly}
                  onChange={(e) => setDefaultBranchOnly(e.target.checked)}
                  className="rounded border-slate-700 bg-slate-900 text-sky-500"
                />
                <span>Default branch only</span>
              </label>
            )}

            <div className="relative">
              <Search className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                value={hotspotQuery}
                onChange={(e) => setHotspotQuery(e.target.value)}
                placeholder="Filter hotspots..."
                aria-label="Filter hotspots"
                className="w-44 rounded-md border border-slate-700 bg-slate-950 py-1 pl-6 pr-6 text-[11px] text-slate-200 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
              />
              {hotspotQuery && (
                <button
                  type="button"
                  aria-label="Clear hotspot filter"
                  onClick={() => setHotspotQuery("")}
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </div>
          </div>
        </div>

        <div className="max-h-72 overflow-y-auto divide-y divide-slate-800/80">
          {hotspotView === "files" ? (
            filteredFileHotspots.length === 0 ? (
              <p className="px-4 py-6 text-center text-xs text-slate-400">
                No file hotspots match the active filter.
              </p>
            ) : (
              filteredFileHotspots.slice(0, 50).map((file) => {
                const barWidth = Math.max(
                  6,
                  Math.round((file.commit_count / maxFileCommits) * 100),
                );
                return (
                  <div
                    key={file.path}
                    className="flex items-center justify-between gap-3 px-3.5 py-2 hover:bg-slate-900/70"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <FileCode2 className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                        <button
                          type="button"
                          onClick={() => onSelectFile(file.path)}
                          className="truncate text-left font-mono text-xs font-medium text-sky-300 hover:text-sky-200 hover:underline"
                          title={`Jump to commit history for ${file.path}`}
                        >
                          {file.path}
                        </button>
                        <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                          {file.module_id}
                        </span>
                        {!file.on_default_branch && (
                          <span className="shrink-0 rounded border border-slate-700 px-1.5 py-0.5 text-[10px] text-slate-400">
                            non-default
                          </span>
                        )}
                      </div>
                      <div className="mt-1 flex items-center gap-3 text-[11px] text-slate-400">
                        <div className="h-1.5 w-24 overflow-hidden rounded-full bg-slate-800">
                          <div
                            className="h-full rounded-full bg-amber-400/80"
                            style={{ width: `${barWidth}%` }}
                          />
                        </div>
                        <span>{file.commit_count} commits</span>
                        <span>
                          30d: <strong className="text-slate-200">{file.recent_30d_commits}</strong> · 90d:{" "}
                          <strong className="text-slate-200">{file.recent_90d_commits}</strong>
                        </span>
                        <span className="font-mono">
                          <span className="text-emerald-400">+{file.additions}</span>{" "}
                          <span className="text-rose-400">-{file.deletions}</span>
                        </span>
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-1.5">
                      {onOpenFileTimeline && (
                        <button
                          type="button"
                          onClick={() => onOpenFileTimeline(file.path)}
                          aria-label={`Open File Timeline for ${file.path}`}
                          title={`Open File Timeline for ${file.path}`}
                          className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200 hover:border-sky-500/60 hover:text-sky-200"
                        >
                          <History className="h-3 w-3" />
                          <span>Timeline</span>
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() =>
                          onAskChatbot({
                            type: "file",
                            path: file.path,
                            label: file.path,
                          })
                        }
                        className="inline-flex shrink-0 items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200 hover:border-sky-500/60 hover:text-sky-200"
                        title={`Ask AI about ${file.path}`}
                      >
                        <MessageSquare className="h-3 w-3" />
                        <span>Scope Chat</span>
                      </button>
                    </div>
                  </div>
                );
              })
            )
          ) : filteredModuleHotspots.length === 0 ? (
            <p className="px-4 py-6 text-center text-xs text-slate-400">
              No module hotspots match the active filter.
            </p>
          ) : (
            filteredModuleHotspots.map((mod) => {
              const barWidth = Math.max(
                6,
                Math.round((mod.commit_count / maxModuleCommits) * 100),
              );
              return (
                <div
                  key={mod.module_id}
                  className="flex items-center justify-between gap-3 px-3.5 py-2 hover:bg-slate-900/70"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <FolderTree className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                      <span className="truncate font-mono text-xs font-medium text-slate-100">
                        {mod.module_id}
                      </span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                        {mod.file_count} {mod.file_count === 1 ? "file" : "files"}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center gap-3 text-[11px] text-slate-400">
                      <div className="h-1.5 w-24 overflow-hidden rounded-full bg-slate-800">
                        <div
                          className="h-full rounded-full bg-amber-400/80"
                          style={{ width: `${barWidth}%` }}
                        />
                      </div>
                      <span>{mod.commit_count} commits</span>
                      <span>
                        30d: <strong className="text-slate-200">{mod.recent_30d_commits}</strong> · 90d:{" "}
                        <strong className="text-slate-200">{mod.recent_90d_commits}</strong>
                      </span>
                      <span className="font-mono">
                        <span className="text-emerald-400">+{mod.additions}</span>{" "}
                        <span className="text-rose-400">-{mod.deletions}</span>
                      </span>
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={() =>
                      onAskChatbot({
                        type: "module",
                        moduleId: mod.module_id,
                        granularity: "submodule",
                        label: mod.module_id,
                      })
                    }
                    className="inline-flex shrink-0 items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200 hover:border-sky-500/60 hover:text-sky-200"
                  >
                    <MessageSquare className="h-3 w-3" />
                    <span>Scope Chat</span>
                  </button>
                </div>
              );
            })
          )}
        </div>
      </section>

      {/* Section 2: Co-Change Coupling */}
      <section
        aria-label="Co-Change Coupling"
        className="mb-4 rounded-lg border border-slate-800 bg-slate-900/40"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-3.5 py-2.5">
          <div>
            <div className="flex items-center gap-2">
              <Link2 className="h-4 w-4 text-sky-400" />
              <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-200">
                Co-Change Coupling
              </h2>
            </div>
            <p className="mt-0.5 text-[11px] text-slate-400">
              Pairs with <span className="font-mono text-slate-200">support &gt;= {metadata.min_co_change_support}</span>
              {" · "}
              Commits touching &gt; {metadata.bulk_commit_file_limit} files excluded (
              {metadata.excluded_bulk_commits} excluded).
            </p>
          </div>

          <div className="relative">
            <Filter className="pointer-events-none absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              value={coChangeFileFilter}
              onChange={(e) => setCoChangeFileFilter(e.target.value)}
              placeholder="Filter co-change by file..."
              aria-label="Filter co-change pairs by file"
              className="w-56 rounded-md border border-slate-700 bg-slate-950 py-1 pl-6 pr-6 text-[11px] text-slate-200 placeholder-slate-500 focus:border-sky-500 focus:outline-none"
            />
            {coChangeFileFilter && (
              <button
                type="button"
                aria-label="Clear co-change file filter"
                onClick={() => setCoChangeFileFilter("")}
                className="absolute right-1.5 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-300"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>

        <div className="max-h-64 overflow-y-auto divide-y divide-slate-800/80">
          {filteredCoChanges.length === 0 ? (
            <p className="px-4 py-6 text-center text-xs text-slate-400">
              {health.co_changes.length === 0
                ? `No file pairs reached support >= ${metadata.min_co_change_support} within non-bulk commits.`
                : "No co-change pairs match the current file filter."}
            </p>
          ) : (
            filteredCoChanges.slice(0, 60).map((pair) => (
              <div
                key={`${pair.file_a}::${pair.file_b}`}
                className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 hover:bg-slate-900/70"
              >
                <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5 text-xs">
                  <button
                    type="button"
                    onClick={() => onSelectFile(pair.file_a)}
                    className="truncate font-mono text-sky-300 hover:text-sky-200 hover:underline"
                    title={`Inspect ${pair.file_a} in Commit Graph`}
                  >
                    {pair.file_a}
                  </button>
                  <span className="text-slate-500">&harr;</span>
                  <button
                    type="button"
                    onClick={() => onSelectFile(pair.file_b)}
                    className="truncate font-mono text-sky-300 hover:text-sky-200 hover:underline"
                    title={`Inspect ${pair.file_b} in Commit Graph`}
                  >
                    {pair.file_b}
                  </button>
                </div>

                <div className="flex shrink-0 items-center gap-2 text-[11px]">
                  <span className="rounded bg-sky-500/15 px-2 py-0.5 font-mono text-sky-200">
                    support: {pair.support}
                  </span>
                  <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-slate-200">
                    confidence: {formatPercent(pair.confidence)}
                  </span>
                  <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-slate-300">
                    jaccard: {pair.jaccard.toFixed(2)}
                  </span>
                </div>
              </div>
            ))
          )}
        </div>
      </section>

      {/* Section 3: Ownership & Single-Owner Areas */}
      <section
        aria-label="Module Ownership and Single-Owner Areas"
        className="rounded-lg border border-slate-800 bg-slate-900/40"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-3.5 py-2.5">
          <div>
            <div className="flex items-center gap-2">
              <Users className="h-4 w-4 text-emerald-400" />
              <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-200">
                Module Ownership &amp; Single-Owner Areas
              </h2>
            </div>
            <p className="mt-0.5 text-[11px] text-slate-400">
              Flagged as <strong className="text-amber-300">Single-Owner Area</strong> when module
              commits &gt;= {metadata.min_owner_commits} and top author share &gt;={" "}
              {formatPercent(metadata.single_owner_threshold)}.
            </p>
          </div>

          <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-300">
            <input
              type="checkbox"
              checked={singleOwnerOnly}
              onChange={(e) => setSingleOwnerOnly(e.target.checked)}
              className="rounded border-slate-700 bg-slate-900 text-amber-500"
            />
            <span>Single-Owner Areas only ({health.single_owner_areas.length})</span>
          </label>
        </div>

        <div className="divide-y divide-slate-800/80">
          {filteredOwnership.length === 0 ? (
            <p className="px-4 py-6 text-center text-xs text-slate-400">
              {singleOwnerOnly
                ? "No modules meet the Single-Owner Area thresholds."
                : "No module ownership statistics available."}
            </p>
          ) : (
            filteredOwnership.map((mod) => (
              <div key={mod.module_id} className="space-y-2 px-3.5 py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs font-semibold text-slate-100">
                      {mod.module_id}
                    </span>
                    <span className="text-[11px] text-slate-400">
                      {mod.total_commits} commits · {mod.total_lines_touched} lines
                    </span>
                    {mod.is_single_owner && (
                      <span className="inline-flex items-center gap-1 rounded border border-amber-500/50 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-200">
                        <AlertTriangle className="h-3 w-3 text-amber-400" />
                        <span>{mod.label ?? "Single-Owner Area"}</span>
                      </span>
                    )}
                  </div>

                  <button
                    type="button"
                    onClick={() =>
                      onAskChatbot({
                        type: "module",
                        moduleId: mod.module_id,
                        granularity: "submodule",
                        label: mod.module_id,
                      })
                    }
                    className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[11px] text-slate-200 hover:border-sky-500/60 hover:text-sky-200"
                  >
                    <MessageSquare className="h-3 w-3" />
                    <span>Ask AI</span>
                  </button>
                </div>

                {/* Stacked author share bar */}
                <div
                  className="flex h-2 w-full overflow-hidden rounded-full bg-slate-800"
                  aria-label={`Author share distribution for ${mod.module_id}`}
                >
                  {mod.authors.map((author, idx) => (
                    <div
                      key={author.author_email}
                      className={AUTHOR_BAR_COLORS[idx % AUTHOR_BAR_COLORS.length]}
                      style={{
                        width: `${Math.max(2, Math.round(author.commit_share * 100))}%`,
                      }}
                      title={`${author.author_name} (${author.author_email}): ${formatPercent(author.commit_share)}`}
                    />
                  ))}
                </div>

                {/* Author breakdown with one-click Graph filter */}
                <div className="flex flex-wrap gap-1.5">
                  {mod.authors.map((author, idx) => (
                    <button
                      key={author.author_email}
                      type="button"
                      onClick={() => onFilterByAuthor(author.author_email)}
                      className="inline-flex items-center gap-1.5 rounded-md border border-slate-700/80 bg-slate-950 px-2 py-1 text-[11px] text-slate-200 transition hover:border-sky-500 hover:text-sky-200"
                      title={`Filter Commit Graph by ${author.author_email}`}
                    >
                      <span
                        className={`h-2 w-2 rounded-full ${AUTHOR_BAR_COLORS[idx % AUTHOR_BAR_COLORS.length]}`}
                      />
                      <span className="font-medium">{author.author_name}</span>
                      <span className="font-mono text-slate-400">
                        {formatPercent(author.commit_share)} ({author.commits})
                      </span>
                      <GitCommitHorizontal className="h-3 w-3 text-sky-400" />
                    </button>
                  ))}
                </div>
              </div>
            ))
          )}
        </div>
      </section>
    </div>
  );
}
