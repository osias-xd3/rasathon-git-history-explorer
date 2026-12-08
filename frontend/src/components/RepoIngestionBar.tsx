import { useState, type FormEvent } from "react";
import {
  AlertCircle,
  CheckCircle2,
  FolderGit2,
  Info,
  Loader2,
  Sparkles,
  Trash2,
} from "lucide-react";
import type {
  IngestionProgressEvent,
  IngestionStage,
  LLMSettingsResponse,
  RepoSummary,
} from "../types/explorer";

const SAMPLE_REPOS = [
  {
    label: "Book-Store-Project",
    url: "https://github.com/JosephDoUrden/Book-Store-Project",
  },
  {
    label: "jstack",
    url: "https://github.com/upstash/jstack/tree/main",
  },
] as const;

const PIPELINE_STAGES: Array<{ id: IngestionStage; label: string }> = [
  { id: "validating", label: "Validate" },
  { id: "cloning", label: "Bare Clone" },
  { id: "extracting_git_history", label: "Git DAG" },
  { id: "mapping_dependencies", label: "Dependencies" },
  { id: "computing_insights", label: "Insights" },
  { id: "indexing_search", label: "FTS Index" },
  { id: "ready", label: "Ready" },
];

interface RepoIngestionBarProps {
  repos: RepoSummary[];
  activeRepo: RepoSummary | null;
  activeRepoId: string | null;
  progress: IngestionProgressEvent | null;
  llmSettings: LLMSettingsResponse | null;
  submitting: boolean;
  error: string | null;
  onIngest: (url: string, allowOversized: boolean) => Promise<void>;
  onSelectRepo: (repoId: string) => void;
  onDeleteRepo: (repoId: string) => Promise<void>;
}

function formatBytesMb(bytes: number): string {
  if (!bytes) return "0.0 MB";
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function RepoIngestionBar({
  repos,
  activeRepo,
  activeRepoId,
  progress,
  llmSettings,
  submitting,
  error,
  onIngest,
  onSelectRepo,
  onDeleteRepo,
}: RepoIngestionBarProps) {
  const [url, setUrl] = useState("");
  const [allowOversizedLocal, setAllowOversizedLocal] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const globalOversized = Boolean(llmSettings?.allow_oversized_repos);
  const effectiveOversized = globalOversized || allowOversizedLocal;
  const maxDefaultMb = llmSettings?.max_repo_size_mb ?? 50;
  const maxHardMb = llmSettings?.hard_max_repo_size_mb ?? 250;

  const matchingProgress =
    progress && activeRepoId && progress.repo_id === activeRepoId ? progress : null;
  const matchingRepo =
    activeRepo && activeRepoId && activeRepo.id === activeRepoId ? activeRepo : null;

  const activeStage: IngestionStage | null =
    matchingProgress?.stage ?? matchingRepo?.stage ?? null;
  const isIngesting =
    submitting ||
    (activeStage !== null && activeStage !== "ready" && activeStage !== "error");

  const activeStageIdx = activeStage
    ? PIPELINE_STAGES.findIndex((s) => s.id === activeStage)
    : -1;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!url.trim() || submitting) return;
    await onIngest(url.trim(), effectiveOversized);
  };

  const handleDelete = async () => {
    if (!activeRepoId || deleting) return;
    setDeleting(true);
    try {
      await onDeleteRepo(activeRepoId);
    } finally {
      setDeleting(false);
    }
  };

  const limitsApplied = matchingRepo?.limits_applied ?? [];
  const activeError =
    error ||
    (matchingProgress?.stage === "error"
      ? `${matchingProgress.error_code ? `[${matchingProgress.error_code}] ` : ""}${matchingProgress.detail}`
      : matchingRepo?.stage === "error"
        ? `${matchingRepo.error_code ? `[${matchingRepo.error_code}] ` : ""}${matchingRepo.detail}`
        : null);

  return (
    <section
      aria-label="Repository ingestion and switcher"
      className="border-b border-slate-800/90 bg-slate-900/70 px-4 py-3"
    >
      <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between">
        <form
          onSubmit={(e) => void handleSubmit(e)}
          className="flex flex-1 flex-wrap items-center gap-2"
        >
          <div className="relative min-w-[260px] flex-1">
            <FolderGit2 className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              inputMode="url"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="Paste public GitHub URL (e.g. https://github.com/owner/repo)"
              aria-label="GitHub repository URL"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 py-1.5 pr-3 pl-9 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
            />
          </div>

          <label
            title={
              globalOversized
                ? "Oversized repo override is globally enabled in Settings"
                : "Allow ingesting a repository up to 250 MB for this request"
            }
            className={`flex items-center gap-1.5 rounded-md border border-slate-800 bg-slate-950/70 px-2.5 py-1.5 text-[11px] ${
              globalOversized ? "cursor-not-allowed text-slate-400" : "cursor-pointer text-slate-300"
            }`}
          >
            <input
              type="checkbox"
              checked={effectiveOversized}
              disabled={globalOversized}
              onChange={(e) => setAllowOversizedLocal(e.target.checked)}
              className="rounded border-slate-600 bg-slate-900 text-sky-500 disabled:opacity-60"
            />
            <span>
              250 MB override
              {globalOversized && (
                <span className="ml-1 text-sky-300">(Enabled in Settings)</span>
              )}
            </span>
          </label>

          <button
            type="submit"
            disabled={!url.trim() || submitting}
            className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-1.5 text-xs font-semibold text-white shadow-sm transition hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                <span>Starting...</span>
              </>
            ) : (
              <span>Analyze Repo</span>
            )}
          </button>
        </form>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] font-medium text-slate-400">Samples:</span>
            {SAMPLE_REPOS.map((sample) => (
              <button
                key={sample.url}
                type="button"
                onClick={() => setUrl(sample.url)}
                className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] font-medium text-slate-300 transition hover:border-sky-500/60 hover:text-sky-300"
              >
                <Sparkles className="h-3 w-3 text-sky-400" />
                <span>{sample.label}</span>
              </button>
            ))}
          </div>

          {repos.length > 0 && (
            <div className="flex items-center gap-1.5 border-l border-slate-800 pl-2">
              <select
                aria-label="Recent repositories"
                value={activeRepoId ?? ""}
                onChange={(e) => {
                  if (e.target.value) onSelectRepo(e.target.value);
                }}
                className="max-w-[240px] rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
              >
                <option value="" disabled>
                  Select repository...
                </option>
                {repos.map((repo) => (
                  <option key={repo.id} value={repo.id}>
                    {repo.owner}/{repo.name} ({repo.commit_count} commits · {repo.status})
                  </option>
                ))}
              </select>

              {activeRepoId && (
                <button
                  type="button"
                  onClick={() => void handleDelete()}
                  disabled={deleting}
                  title="Delete indexed repository"
                  aria-label="Delete active repository"
                  className="rounded-md border border-slate-700 bg-slate-950 p-1.5 text-slate-400 transition hover:border-rose-500/50 hover:bg-rose-500/10 hover:text-rose-300 disabled:opacity-50"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Live SSE progress stepper */}
      {isIngesting && matchingProgress && (
        <div className="mt-2.5 rounded-lg border border-sky-500/30 bg-slate-950/90 p-2.5">
          <div className="mb-2 flex items-center justify-between text-xs">
            <div className="flex items-center gap-2 font-medium text-sky-200">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-400" />
              <span>{matchingProgress.detail}</span>
            </div>
            <span className="font-mono text-[11px] text-sky-300">{matchingProgress.percent}%</span>
          </div>
          <div className="mb-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
            <div
              className="h-full bg-sky-500 transition-all duration-300"
              style={{ width: `${Math.max(4, Math.min(100, matchingProgress.percent))}%` }}
            />
          </div>
          <div className="grid grid-cols-7 gap-1">
            {PIPELINE_STAGES.map((stage, idx) => {
              const completed = activeStageIdx > idx || activeStage === "ready";
              const current = activeStageIdx === idx && activeStage !== "ready";
              return (
                <div
                  key={stage.id}
                  className={`flex items-center gap-1 rounded px-1.5 py-1 text-[10px] font-medium ${
                    completed
                      ? "bg-emerald-500/15 text-emerald-300"
                      : current
                        ? "bg-sky-500/20 text-sky-200 ring-1 ring-sky-500/40"
                        : "bg-slate-900 text-slate-500"
                  }`}
                >
                  {completed ? (
                    <CheckCircle2 className="h-3 w-3 shrink-0" />
                  ) : (
                    <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-current" />
                  )}
                  <span className="truncate">{stage.label}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Error callout */}
      {activeError && (
        <div
          role="alert"
          className="mt-2.5 flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <div>
            <span className="font-semibold">Ingestion error: </span>
            <span>{activeError}</span>
          </div>
        </div>
      )}

      {/* Explicit size limits & analysis disclosures */}
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 text-slate-400">
            <Info className="h-3.5 w-3.5 text-slate-500" />
            <span>
              Repo size limit:{" "}
              <strong className="text-slate-200">
                {effectiveOversized ? `${maxHardMb} MB (oversized override)` : `${maxDefaultMb} MB`}
              </strong>
              {" · "}
              Max {maxHardMb} MB hard cap
            </span>
          </span>

          {matchingRepo && matchingRepo.status === "ready" && (
            <span className="rounded bg-slate-800/80 px-2 py-0.5 font-mono text-slate-300">
              {matchingRepo.owner}/{matchingRepo.name} · default{" "}
              {matchingRepo.default_branch || "HEAD"} · {formatBytesMb(matchingRepo.bare_size_bytes)} ·{" "}
              {matchingRepo.commit_count} commits · {matchingRepo.branch_count} branches
            </span>
          )}
        </div>

        {limitsApplied.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            {limitsApplied.map((item) => (
              <span
                key={item}
                className="rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[11px] text-amber-200"
              >
                {item}
              </span>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
