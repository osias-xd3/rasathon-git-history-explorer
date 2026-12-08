import { useMemo, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Filter,
  GitBranch,
  GitMerge,
  Search,
  Split,
  X,
} from "lucide-react";
import type {
  AuthorFacet,
  BranchInfo,
  CommitListFilters,
  CommitSummary,
} from "../types/explorer";

const LANE_COLORS = [
  "#38bdf8", // sky
  "#a78bfa", // violet
  "#34d399", // emerald
  "#fbbf24", // amber
  "#f472b6", // pink
  "#fb7185", // rose
  "#22d3ee", // cyan
  "#a3e635", // lime
];

const ROW_HEIGHT = 52;
const LANE_WIDTH = 20;
const LEFT_PAD = 18;

export interface CommitMetroGraphProps {
  commits: CommitSummary[];
  selectedSha?: string | null;
  branches?: BranchInfo[];
  authors?: AuthorFacet[];
  filters?: CommitListFilters;
  total?: number;
  limit?: number;
  offset?: number;
  loading?: boolean;
  repoStatus?: string | null;
  ingesting?: boolean;
  ingestionError?: string | null;
  onSelectCommit: (sha: string) => void;
  onSelectRange?: (startSha: string, endSha: string) => void;
  onFilterChange?: (nextFilters: CommitListFilters) => void;
  onPageChange?: (nextOffset: number) => void;
}

function colorForCommit(commit: CommitSummary): string {
  const idx = Math.abs(commit.color_index ?? commit.lane_index ?? 0);
  return LANE_COLORS[idx % LANE_COLORS.length];
}

function formatShortDate(raw: string): string {
  if (!raw) return "";
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw.slice(0, 10);
  return parsed.toISOString().slice(0, 10);
}

export function CommitMetroGraph({
  commits,
  selectedSha = null,
  branches = [],
  authors = [],
  filters = {},
  total,
  limit = 100,
  offset = 0,
  loading = false,
  repoStatus = null,
  ingesting = false,
  ingestionError = null,
  onSelectCommit,
  onSelectRange,
  onFilterChange,
  onPageChange,
}: CommitMetroGraphProps) {
  const [rangeMode, setRangeMode] = useState(false);
  const [rangeStart, setRangeStart] = useState<string | null>(null);
  const [rangeEnd, setRangeEnd] = useState<string | null>(null);
  const [showMoreFilters, setShowMoreFilters] = useState(false);

  const orderedCommits = useMemo(() => {
    return [...commits].sort((a, b) => {
      const ra = a.row_index ?? Number.MAX_SAFE_INTEGER;
      const rb = b.row_index ?? Number.MAX_SAFE_INTEGER;
      return ra - rb;
    });
  }, [commits]);

  const { rowBySha, maxLane } = useMemo(() => {
    const map = new Map<string, { row: number; lane: number; color: string }>();
    let highestLane = 0;
    orderedCommits.forEach((commit, idx) => {
      const lane = Math.max(0, commit.lane_index ?? 0);
      highestLane = Math.max(highestLane, lane);
      map.set(commit.sha, {
        row: idx,
        lane,
        color: colorForCommit(commit),
      });
    });
    return { rowBySha: map, maxLane: highestLane };
  }, [orderedCommits]);

  const svgWidth = Math.max(76, LEFT_PAD * 2 + (maxLane + 1) * LANE_WIDTH);
  const svgHeight = Math.max(ROW_HEIGHT, orderedCommits.length * ROW_HEIGHT);

  const updateFilter = (patch: Partial<CommitListFilters>) => {
    if (!onFilterChange) return;
    onFilterChange({
      ...filters,
      ...patch,
      offset: 0,
    });
  };

  const clearAllFilters = () => {
    if (!onFilterChange) return;
    onFilterChange({
      limit: filters.limit ?? limit,
      offset: 0,
    });
  };

  const handleRowClick = (commit: CommitSummary) => {
    if (!rangeMode) {
      onSelectCommit(commit.sha);
      return;
    }

    if (!rangeStart || (rangeStart && rangeEnd)) {
      setRangeStart(commit.sha);
      setRangeEnd(null);
      return;
    }

    if (rangeStart === commit.sha) {
      return;
    }

    setRangeEnd(commit.sha);
    onSelectRange?.(rangeStart, commit.sha);
  };

  const hasActiveFilters = Boolean(
    filters.branch ||
      filters.author_email ||
      filters.date_from ||
      filters.date_to ||
      filters.file_path ||
      filters.q,
  );

  const effectiveTotal = total ?? orderedCommits.length;
  const pageEnd = Math.min(effectiveTotal, offset + orderedCommits.length);

  return (
    <div className="flex h-full flex-col bg-slate-950">
      {/* Filter & range controls */}
      <div className="border-b border-slate-800 bg-slate-900/60 px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[200px] flex-1">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
            <input
              type="search"
              aria-label="Search commits"
              value={filters.q ?? ""}
              onChange={(e) => updateFilter({ q: e.target.value || undefined })}
              placeholder="Search message, SHA prefix, author, or file..."
              className="w-full rounded-md border border-slate-700 bg-slate-950 py-1 pr-2.5 pl-8 text-xs text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
            />
          </div>

          <select
            aria-label="Branch filter"
            value={filters.branch ?? ""}
            onChange={(e) => updateFilter({ branch: e.target.value || undefined })}
            className="rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
          >
            <option value="">All branches</option>
            {branches.map((b) => (
              <option key={b.name} value={b.name}>
                {b.name}
                {b.is_default ? " (default)" : ""}
              </option>
            ))}
          </select>

          <select
            aria-label="Author filter"
            value={filters.author_email ?? ""}
            onChange={(e) => updateFilter({ author_email: e.target.value || undefined })}
            className="max-w-[200px] rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
          >
            <option value="">All authors</option>
            {authors.map((a) => (
              <option key={a.author_email} value={a.author_email}>
                {a.author_name} ({a.commit_count})
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => setShowMoreFilters((prev) => !prev)}
            className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-xs transition ${
              showMoreFilters || filters.date_from || filters.date_to || filters.file_path
                ? "border-sky-500/50 bg-sky-500/10 text-sky-300"
                : "border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-600"
            }`}
          >
            <Filter className="h-3.5 w-3.5" />
            <span>Date / Path</span>
          </button>

          {hasActiveFilters && (
            <button
              type="button"
              onClick={clearAllFilters}
              className="inline-flex items-center gap-1 rounded-md border border-slate-700 px-2 py-1 text-xs text-slate-300 hover:bg-slate-800"
            >
              <X className="h-3 w-3" />
              <span>Clear</span>
            </button>
          )}

          <button
            type="button"
            aria-pressed={rangeMode}
            onClick={() => {
              const next = !rangeMode;
              setRangeMode(next);
              setRangeStart(null);
              setRangeEnd(null);
            }}
            className={`ml-auto inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition ${
              rangeMode
                ? "border-violet-500 bg-violet-500/20 text-violet-200"
                : "border-slate-700 bg-slate-950 text-slate-200 hover:border-slate-500"
            }`}
          >
            <Split className="h-3.5 w-3.5" />
            <span>Range Mode</span>
          </button>
        </div>

        {showMoreFilters && (
          <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-slate-800/80 pt-2 text-xs">
            <label className="flex items-center gap-1.5 text-slate-400">
              <span>From</span>
              <input
                type="date"
                aria-label="Date from"
                value={filters.date_from ?? ""}
                onChange={(e) => updateFilter({ date_from: e.target.value || undefined })}
                className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-200 focus:border-sky-500 focus:outline-none"
              />
            </label>
            <label className="flex items-center gap-1.5 text-slate-400">
              <span>To</span>
              <input
                type="date"
                aria-label="Date to"
                value={filters.date_to ?? ""}
                onChange={(e) => updateFilter({ date_to: e.target.value || undefined })}
                className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-200 focus:border-sky-500 focus:outline-none"
              />
            </label>
            <input
              type="text"
              aria-label="File path filter"
              value={filters.file_path ?? ""}
              onChange={(e) => updateFilter({ file_path: e.target.value || undefined })}
              placeholder="Filter by file or folder (e.g. src/auth/)"
              className="min-w-[220px] flex-1 rounded border border-slate-700 bg-slate-950 px-2.5 py-1 font-mono text-xs text-slate-200 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
            />
          </div>
        )}

        {rangeMode && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-violet-500/30 bg-violet-500/10 px-3 py-1.5 text-xs text-violet-200">
            <div>
              {!rangeStart ? (
                <span>Click Commit A in the graph below to start a range comparison.</span>
              ) : !rangeEnd ? (
                <span>
                  Commit A: <code className="font-mono font-semibold">{rangeStart.slice(0, 7)}</code>{" "}
                  — now click Commit B.
                </span>
              ) : (
                <span>
                  Comparing{" "}
                  <code className="font-mono font-semibold">{rangeStart.slice(0, 7)}</code> ..{" "}
                  <code className="font-mono font-semibold">{rangeEnd.slice(0, 7)}</code>
                </span>
              )}
            </div>
            {(rangeStart || rangeEnd) && (
              <button
                type="button"
                onClick={() => {
                  setRangeStart(null);
                  setRangeEnd(null);
                }}
                className="rounded border border-violet-400/40 px-2 py-0.5 text-[11px] hover:bg-violet-500/20"
              >
                Reset Selection
              </button>
            )}
          </div>
        )}
      </div>

      {/* Commit Metro DAG Canvas */}
      <div className="relative flex-1 overflow-auto">
        {loading && orderedCommits.length === 0 ? (
          <div className="flex h-48 items-center justify-center text-xs text-slate-400">
            Loading commit graph...
          </div>
        ) : orderedCommits.length === 0 ? (
          (() => {
            const isRepoIngesting =
              ingesting ||
              (Boolean(repoStatus) && repoStatus !== "ready" && repoStatus !== "error");
            const isRepoError =
              repoStatus === "error" || (Boolean(ingestionError) && repoStatus !== "ready");
            return (
              <div className="flex h-48 flex-col items-center justify-center gap-2 px-4 text-center text-xs text-slate-400">
                <span>
                  {isRepoIngesting
                    ? "Analyzing repository — commit graph will appear once ingestion completes."
                    : isRepoError
                      ? "Repository ingestion failed — commit graph is unavailable."
                      : hasActiveFilters
                        ? "No commits match the active filters."
                        : "No commits found in this repository."}
                </span>
                {!isRepoIngesting && !isRepoError && hasActiveFilters && (
                  <button
                    type="button"
                    onClick={clearAllFilters}
                    className="rounded border border-slate-700 px-2.5 py-1 text-slate-200 hover:bg-slate-800"
                  >
                    Reset filters
                  </button>
                )}
              </div>
            );
          })()
        ) : (
          <div className="relative flex min-w-[640px]" style={{ minHeight: svgHeight }}>
            {/* Left SVG Metro Track */}
            <svg
              width={svgWidth}
              height={svgHeight}
              className="shrink-0 select-none"
              aria-label="Commit metro DAG edges and nodes"
            >
              {/* Parent edges drawn behind commit nodes */}
              {orderedCommits.map((commit, rowIdx) => {
                const lane = Math.max(0, commit.lane_index ?? 0);
                const cx = LEFT_PAD + lane * LANE_WIDTH;
                const cy = rowIdx * ROW_HEIGHT + ROW_HEIGHT / 2;
                const commitColor = colorForCommit(commit);

                return commit.parents.map((parentSha, parentOrder) => {
                  const parentPos = rowBySha.get(parentSha);
                  const isMainline = parentOrder === 0;

                  if (parentPos) {
                    const px = LEFT_PAD + parentPos.lane * LANE_WIDTH;
                    const py = parentPos.row * ROW_HEIGHT + ROW_HEIGHT / 2;
                    const midY = (cy + py) / 2;
                    const d =
                      cx === px
                        ? `M ${cx} ${cy} L ${px} ${py}`
                        : `M ${cx} ${cy} C ${cx} ${midY}, ${px} ${midY}, ${px} ${py}`;
                    const strokeColor = isMainline ? commitColor : parentPos.color;

                    return (
                      <path
                        key={`${commit.sha}->${parentSha}-${parentOrder}`}
                        data-parent-edge="in-page"
                        data-commit-sha={commit.sha}
                        data-parent-sha={parentSha}
                        data-parent-order={parentOrder}
                        d={d}
                        fill="none"
                        stroke={strokeColor}
                        strokeWidth={isMainline ? 2.5 : 2}
                        strokeDasharray={isMainline ? undefined : "5 3"}
                        strokeLinecap="round"
                        opacity={isMainline ? 0.9 : 0.85}
                      />
                    );
                  }

                  // Parent lies outside current page/filter window: draw stub connector
                  const stubEndX = isMainline ? cx : cx + Math.min(14, LANE_WIDTH * 0.7);
                  const stubEndY = Math.min(svgHeight - 4, cy + ROW_HEIGHT * 0.65);
                  const d = isMainline
                    ? `M ${cx} ${cy} L ${cx} ${stubEndY}`
                    : `M ${cx} ${cy} Q ${stubEndX} ${cy + ROW_HEIGHT * 0.28}, ${stubEndX} ${stubEndY}`;

                  return (
                    <path
                      key={`${commit.sha}->${parentSha}-stub-${parentOrder}`}
                      data-parent-edge="stub"
                      data-commit-sha={commit.sha}
                      data-parent-sha={parentSha}
                      data-parent-order={parentOrder}
                      d={d}
                      fill="none"
                      stroke={commitColor}
                      strokeWidth={isMainline ? 2 : 1.75}
                      strokeDasharray={isMainline ? "2 3" : "4 3"}
                      strokeLinecap="round"
                      opacity={0.7}
                    />
                  );
                });
              })}

              {/* Commit nodes */}
              {orderedCommits.map((commit, rowIdx) => {
                const lane = Math.max(0, commit.lane_index ?? 0);
                const cx = LEFT_PAD + lane * LANE_WIDTH;
                const cy = rowIdx * ROW_HEIGHT + ROW_HEIGHT / 2;
                const color = colorForCommit(commit);
                const isMerge = commit.parents.length >= 2;
                const isSelected = commit.sha === selectedSha;
                const isRangePin = commit.sha === rangeStart || commit.sha === rangeEnd;

                return (
                  <g key={commit.sha}>
                    {(isSelected || isRangePin) && (
                      <circle
                        cx={cx}
                        cy={cy}
                        r={isMerge ? 10 : 9}
                        fill="none"
                        stroke={isRangePin ? "#c4b5fd" : "#f8fafc"}
                        strokeWidth={2}
                      />
                    )}
                    <circle
                      cx={cx}
                      cy={cy}
                      r={isMerge ? 6.5 : 5}
                      fill={isMerge ? "#090d16" : color}
                      stroke={color}
                      strokeWidth={isMerge ? 2.5 : 1.5}
                    />
                  </g>
                );
              })}
            </svg>

            {/* Right Commit Rows */}
            <div className="min-w-0 flex-1">
              {orderedCommits.map((commit) => {
                const isMerge = commit.parents.length >= 2;
                const isSelected = commit.sha === selectedSha;
                const isRangeA = commit.sha === rangeStart;
                const isRangeB = commit.sha === rangeEnd;

                return (
                  <div
                    key={commit.sha}
                    style={{ height: ROW_HEIGHT }}
                    className={`flex items-center justify-between gap-2 border-b border-slate-800/60 px-3 transition ${
                      isSelected
                        ? "bg-sky-500/12"
                        : isRangeA || isRangeB
                          ? "bg-violet-500/15"
                          : "hover:bg-slate-900/75"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => handleRowClick(commit)}
                      className="flex min-w-0 flex-1 cursor-pointer items-center justify-between gap-3 py-1 text-left focus:outline-none"
                    >
                      <div className="flex min-w-0 flex-1 items-center gap-2">
                        <code className="shrink-0 rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[11px] text-sky-300 ring-1 ring-slate-800">
                          {commit.sha.slice(0, 7)}
                        </code>

                        {isRangeA && (
                          <span className="shrink-0 rounded bg-violet-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-violet-200">
                            A
                          </span>
                        )}
                        {isRangeB && (
                          <span className="shrink-0 rounded bg-violet-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-violet-200">
                            B
                          </span>
                        )}

                        <span className="truncate text-xs font-medium text-slate-100">
                          {commit.subject}
                        </span>

                        {commit.branches.map((branchName) => (
                          <span
                            key={branchName}
                            className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300"
                          >
                            <GitBranch className="h-2.5 w-2.5" />
                            {branchName}
                          </span>
                        ))}

                        {commit.merged_branch_hint && (
                          <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 text-[10px] font-medium text-amber-200">
                            <GitMerge className="h-2.5 w-2.5" />
                            merged: {commit.merged_branch_hint}
                          </span>
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-2.5 text-[11px] text-slate-400">
                        <span className="hidden max-w-[120px] truncate sm:inline">
                          {commit.author_name}
                        </span>
                        <span className="font-mono text-[10px] text-slate-500">
                          {formatShortDate(commit.author_date)}
                        </span>
                        <span className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                          {commit.file_count}f
                        </span>
                      </div>
                    </button>

                    {isMerge && onSelectRange && (
                      <button
                        type="button"
                        onClick={() => onSelectRange(commit.parents[0], commit.parents[1])}
                        className="inline-flex shrink-0 items-center gap-1 rounded border border-violet-500/40 bg-violet-500/10 px-2 py-0.5 text-[10px] font-medium text-violet-200 transition hover:bg-violet-500/20"
                      >
                        <GitMerge className="h-2.5 w-2.5" />
                        <span>Explain Merged Branch</span>
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Pagination Footer */}
      {effectiveTotal > 0 && (
        <div className="flex items-center justify-between border-t border-slate-800 bg-slate-900/60 px-4 py-2 text-xs text-slate-400">
          <span>
            Showing{" "}
            <strong className="text-slate-200">
              {offset + 1}–{pageEnd}
            </strong>{" "}
            of <strong className="text-slate-200">{effectiveTotal}</strong> commits
          </span>
          {onPageChange && (
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={offset <= 0}
                onClick={() => onPageChange(Math.max(0, offset - limit))}
                className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2.5 py-1 text-slate-200 transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                <span>Prev</span>
              </button>
              <button
                type="button"
                disabled={offset + limit >= effectiveTotal}
                onClick={() => onPageChange(offset + limit)}
                className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2.5 py-1 text-slate-200 transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40"
              >
                <span>Next</span>
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
