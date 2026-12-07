import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  BookOpen,
  Compass,
  FileCode2,
  GitCommit,
  Loader2,
  MapPin,
  MessageSquare,
  Network,
  RefreshCw,
  UserCheck,
} from "lucide-react";
import * as api from "../api/client";
import type {
  DependencyGranularity,
  ExplorerScope,
  LearningPathOrder,
  LearningPathResponse,
} from "../types/explorer";

interface LearningPathPanelProps {
  repoId: string;
  onOpenInMap: (moduleId: string, granularity: DependencyGranularity) => void;
  onSelectCommit: (sha: string) => void;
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

export function LearningPathPanel({
  repoId,
  onOpenInMap,
  onSelectCommit,
  onAskChatbot,
}: LearningPathPanelProps) {
  const [order, setOrder] = useState<LearningPathOrder>("entrypoint_first");
  const [granularity, setGranularity] =
    useState<DependencyGranularity>("submodule");
  const [data, setData] = useState<LearningPathResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const seqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  const loadLearningPath = useCallback(
    async (
      nextOrder: LearningPathOrder,
      nextGranularity: DependencyGranularity,
    ) => {
      seqRef.current += 1;
      const reqId = seqRef.current;
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      setLoading(true);
      setError(null);
      try {
        const res = await api.getLearningPath(
          repoId,
          nextOrder,
          nextGranularity,
          controller.signal,
        );
        if (seqRef.current !== reqId) return;
        setData(res);
      } catch (err) {
        if (isAbortError(err) || seqRef.current !== reqId) return;
        setData(null);
        setError(
          err instanceof Error
            ? err.message
            : "Failed to compute learning path.",
        );
      } finally {
        if (seqRef.current === reqId) {
          setLoading(false);
        }
      }
    },
    [repoId],
  );

  useEffect(() => {
    void loadLearningPath(order, granularity);
    return () => {
      abortRef.current?.abort();
    };
  }, [granularity, loadLearningPath, order]);

  return (
    <div className="flex h-full flex-col overflow-hidden bg-slate-950 text-slate-100">
      {/* Header Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900/40 px-4 py-3">
        <div>
          <div className="flex items-center gap-2">
            <BookOpen className="h-4 w-4 text-sky-400" />
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-200">
              Guided Learning Path
            </h2>
          </div>
          <p className="mt-0.5 text-[11px] text-slate-400">
            {order === "entrypoint_first"
              ? "Starts at detected application entrypoints and walks down to shared dependencies."
              : "Starts with foundational leaf utilities and builds upward toward entrypoints."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            role="group"
            aria-label="Learning path order"
            className="inline-flex rounded-md border border-slate-700 bg-slate-950 p-0.5 text-xs"
          >
            <button
              type="button"
              aria-pressed={order === "entrypoint_first"}
              onClick={() => setOrder("entrypoint_first")}
              className={`inline-flex items-center gap-1 rounded px-2.5 py-1 font-medium transition ${
                order === "entrypoint_first"
                  ? "bg-sky-500/20 text-sky-200"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Compass className="h-3.5 w-3.5" />
              <span>Entrypoint-First</span>
            </button>
            <button
              type="button"
              aria-pressed={order === "bottom_up"}
              onClick={() => setOrder("bottom_up")}
              className={`rounded px-2.5 py-1 font-medium transition ${
                order === "bottom_up"
                  ? "bg-sky-500/20 text-sky-200"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Bottom-Up
            </button>
          </div>

          <div
            role="group"
            aria-label="Learning path granularity"
            className="inline-flex rounded-md border border-slate-700 bg-slate-950 p-0.5 text-xs"
          >
            <button
              type="button"
              aria-pressed={granularity === "submodule"}
              onClick={() => setGranularity("submodule")}
              className={`rounded px-2.5 py-1 font-medium transition ${
                granularity === "submodule"
                  ? "bg-violet-500/20 text-violet-200"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Submodule
            </button>
            <button
              type="button"
              aria-pressed={granularity === "top_level"}
              onClick={() => setGranularity("top_level")}
              className={`rounded px-2.5 py-1 font-medium transition ${
                granularity === "top_level"
                  ? "bg-violet-500/20 text-violet-200"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Top-Level
            </button>
          </div>
        </div>
      </div>

      {/* Body */}
      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {loading && !data && (
          <div className="flex h-full items-center justify-center gap-2 text-xs text-slate-400">
            <Loader2 className="h-5 w-5 animate-spin text-sky-400" />
            <span>Computing cycle-safe guided learning path...</span>
          </div>
        )}

        {error && !data && (
          <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
            <AlertCircle className="h-7 w-7 text-rose-400" />
            <div>
              <p className="text-sm font-medium text-rose-200">
                Unable to load Guided Learning Path
              </p>
              <p className="mt-1 text-xs text-slate-400">{error}</p>
            </div>
            <button
              type="button"
              onClick={() => void loadLearningPath(order, granularity)}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200 hover:border-slate-500"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span>Retry</span>
            </button>
          </div>
        )}

        {data && data.steps.length === 0 && (
          <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-xs text-slate-400">
            <BookOpen className="h-8 w-8 text-slate-700" />
            <p>No modules discovered for this granularity.</p>
          </div>
        )}

        {data && data.steps.length > 0 && (
          <ol className="space-y-3" aria-label="Learning path steps">
            {data.steps.map((step) => (
              <li
                key={`${step.granularity}-${step.order_mode}-${step.module_id}`}
                className="rounded-lg border border-slate-800 bg-slate-900/50 p-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-sky-500/20 font-mono text-xs font-bold text-sky-300 ring-1 ring-sky-500/40">
                        {step.step_index}
                      </span>
                      <span className="font-mono text-sm font-semibold text-slate-100">
                        {step.module_id}
                      </span>
                      {step.is_entrypoint && (
                        <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-300">
                          <MapPin className="h-2.5 w-2.5" />
                          <span>Entrypoint</span>
                        </span>
                      )}
                      <span className="rounded bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300">
                        {step.file_count} {step.file_count === 1 ? "file" : "files"}
                      </span>
                    </div>

                    <p className="mt-2 text-xs leading-relaxed text-slate-300">
                      {step.rationale}
                    </p>
                  </div>

                  <div className="flex shrink-0 items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onOpenInMap(step.module_id, step.granularity)}
                      className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:border-sky-500 hover:text-sky-200"
                    >
                      <Network className="h-3.5 w-3.5 text-sky-400" />
                      <span>Open in Map</span>
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        onAskChatbot({
                          type: "module",
                          moduleId: step.module_id,
                          granularity: step.granularity,
                          label: step.module_id,
                        })
                      }
                      className="inline-flex items-center gap-1 rounded-md bg-sky-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500"
                    >
                      <MessageSquare className="h-3.5 w-3.5" />
                      <span>Ask Chatbot</span>
                    </button>
                  </div>
                </div>

                {/* Metadata Badges */}
                <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px]">
                  {step.entrypoint_files.map((ep) => (
                    <span
                      key={ep}
                      className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-emerald-200"
                    >
                      <FileCode2 className="h-3 w-3" />
                      <span>{ep}</span>
                    </span>
                  ))}

                  {step.primary_owner && (
                    <span className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-200">
                      <UserCheck className="h-3 w-3 text-sky-400" />
                      <span>
                        Owner: {step.primary_owner.author_name} (
                        {Math.round(step.primary_owner.commit_share * 100)}%)
                      </span>
                    </span>
                  )}

                  {step.depends_on.length > 0 && (
                    <span className="rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-slate-400">
                      Depends on: {step.depends_on.join(", ")}
                    </span>
                  )}

                  {step.depended_by.length > 0 && (
                    <span className="rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-slate-400">
                      Used by: {step.depended_by.join(", ")}
                    </span>
                  )}
                </div>

                {/* Milestone Commits */}
                {step.milestone_commits.length > 0 && (
                  <div className="mt-3 border-t border-slate-800/80 pt-2.5">
                    <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold text-slate-400">
                      <GitCommit className="h-3.5 w-3.5 text-sky-400" />
                      <span>Milestone Commits</span>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {step.milestone_commits.map((mc) => (
                        <button
                          key={mc.sha}
                          type="button"
                          onClick={() => onSelectCommit(mc.sha)}
                          className="inline-flex max-w-full items-center gap-1.5 rounded border border-slate-800 bg-slate-950 px-2 py-1 text-left text-[11px] hover:border-sky-500"
                        >
                          <span className="shrink-0 font-mono text-sky-300">
                            {mc.sha.slice(0, 7)}
                          </span>
                          <span className="truncate text-slate-200">
                            {mc.subject}
                          </span>
                          <span className="shrink-0 font-mono text-[10px] text-slate-500">
                            {formatDateShort(mc.author_date)}
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </li>
            ))}
          </ol>
        )}
      </div>
    </div>
  );
}
