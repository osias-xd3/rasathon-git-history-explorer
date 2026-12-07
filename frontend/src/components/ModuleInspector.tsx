import {
  AlertTriangle,
  ArrowDownLeft,
  ArrowUpRight,
  Bot,
  FileCode2,
  FolderTree,
  History,
  Layers,
  Loader2,
  MessageSquare,
  Quote,
  RefreshCw,
} from "lucide-react";
import type {
  DependencyGranularity,
  ExplanationResult,
  ExplorerScope,
  ModuleDependencyEdge,
  ModuleFileInfo,
  ModuleInfo,
} from "../types/explorer";

interface ModuleInspectorProps {
  module: ModuleInfo | null;
  granularity: DependencyGranularity;
  files: ModuleFileInfo[];
  outgoing: ModuleDependencyEdge[];
  incoming: ModuleDependencyEdge[];
  explanation: ExplanationResult | null;
  explanationLoading?: boolean;
  explanationError?: string | null;
  loading?: boolean;
  onSelectModule: (moduleId: string) => void;
  onExplainModule: (
    moduleId: string,
    granularity: DependencyGranularity,
    force?: boolean,
  ) => void;
  onSelectFile: (path: string) => void;
  onOpenFileTimeline?: (path: string) => void;
  onSelectCommit: (sha: string) => void;
  onAskChatbot: (scope: ExplorerScope) => void;
}

function isFallbackMode(parsingMode: string): boolean {
  return parsingMode.toLowerCase().includes("fallback");
}

export function ModuleInspector({
  module,
  granularity,
  files,
  outgoing,
  incoming,
  explanation,
  explanationLoading = false,
  explanationError = null,
  loading = false,
  onSelectModule,
  onExplainModule,
  onSelectFile,
  onOpenFileTimeline,
  onSelectCommit,
  onAskChatbot,
}: ModuleInspectorProps) {
  if (loading) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-xs text-slate-400">
        <Loader2 className="mr-2 h-4 w-4 animate-spin text-sky-400" />
        <span>Loading module metadata...</span>
      </div>
    );
  }

  if (!module) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-xs text-slate-400">
        <Layers className="h-7 w-7 text-slate-600" />
        <p className="font-medium text-slate-300">
          Select a module in the Dependency Map
        </p>
        <p className="max-w-xs text-slate-500">
          Inspect parsed files, symbols, outgoing dependencies, incoming
          dependents, and a grounded module responsibility summary.
        </p>
      </div>
    );
  }

  const fallback = isFallbackMode(module.parsing_mode);

  return (
    <div className="flex h-full flex-col gap-4 overflow-y-auto p-4">
      {/* Header */}
      <div className="border-b border-slate-800 pb-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                  fallback
                    ? "border-amber-500/40 bg-amber-500/15 text-amber-200"
                    : "border-sky-500/40 bg-sky-500/15 text-sky-300"
                }`}
              >
                {fallback ? (
                  <FolderTree className="h-2.5 w-2.5" />
                ) : (
                  <Layers className="h-2.5 w-2.5" />
                )}
                {module.parsing_mode}
              </span>
              <span className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-300">
                {module.parser_engine}
              </span>
              <span className="rounded border border-slate-800 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-400">
                {granularity}
              </span>
            </div>
            <h2
              className="mt-2 truncate font-mono text-sm font-semibold text-slate-100"
              title={module.id}
            >
              {module.id}
            </h2>
            <p className="mt-0.5 text-[11px] text-slate-400">
              {module.file_count} {module.file_count === 1 ? "file" : "files"} in
              module
            </p>
          </div>

          <button
            type="button"
            onClick={() =>
              onAskChatbot({
                type: "module",
                moduleId: module.id,
                granularity,
                label: module.id,
              })
            }
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-sky-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500"
          >
            <MessageSquare className="h-3.5 w-3.5" />
            <span>Ask Chatbot about this module</span>
          </button>
        </div>

        {fallback && (
          <div className="mt-2.5 flex items-start gap-1.5 rounded border border-amber-500/35 bg-amber-500/10 p-2 text-[11px] text-amber-200">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
            <span>
              Grouped via <code className="font-mono">folder_fallback</code>{" "}
              because cross-file imports were sparse or unparsed for this
              language.
            </span>
          </div>
        )}
      </div>

      {/* Module Responsibility Summary */}
      <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
        <div className="mb-2.5 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Bot className="h-4 w-4 text-sky-400" />
            <h3 className="text-xs font-semibold tracking-wide text-slate-200 uppercase">
              Module Responsibility Summary
            </h3>
            {explanation && (
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                  explanation.mode === "llm"
                    ? "bg-emerald-500/15 text-emerald-300"
                    : "bg-amber-500/15 text-amber-200"
                }`}
              >
                {explanation.mode === "llm"
                  ? "LLM Grounded"
                  : "Template Fallback"}
              </span>
            )}
          </div>

          <button
            type="button"
            onClick={() =>
              onExplainModule(module.id, granularity, Boolean(explanation))
            }
            disabled={explanationLoading}
            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-300 transition hover:border-slate-500 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3 w-3 ${explanationLoading ? "animate-spin" : ""}`}
            />
            <span>{explanation ? "Regenerate" : "Explain"}</span>
          </button>
        </div>

        {explanationLoading && !explanation && (
          <div className="flex items-center gap-2 py-3 text-xs text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
            <span>Summarizing module responsibility...</span>
          </div>
        )}

        {explanationError && (
          <div className="rounded border border-rose-500/40 bg-rose-500/10 p-2 text-xs text-rose-200">
            {explanationError}
          </div>
        )}

        {explanation && (
          <div className="space-y-3 text-xs">
            <p className="leading-relaxed text-slate-200">
              {explanation.what_changed}
            </p>

            {(explanation.stated_why_items.length > 0 ||
              explanation.stated_why) && (
              <div>
                <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-slate-400">
                  <Quote className="h-3 w-3 text-emerald-400" />
                  <span>Stated Rationale (&quot;Why&quot;)</span>
                </div>
                {explanation.stated_why_items.length > 0 ? (
                  <div className="space-y-1.5">
                    {explanation.stated_why_items.map((item, idx) => (
                      <blockquote
                        key={`${item.sha ?? "mod"}-${idx}`}
                        className="rounded-r border-l-2 border-emerald-500 bg-emerald-500/10 px-2.5 py-1.5 text-emerald-100"
                      >
                        {item.sha && (
                          <button
                            type="button"
                            onClick={() => onSelectCommit(item.sha!)}
                            className="mr-1.5 font-mono text-[10px] text-emerald-300 underline"
                          >
                            [{item.sha.slice(0, 7)}]
                          </button>
                        )}
                        <span>&ldquo;{item.quote}&rdquo;</span>
                      </blockquote>
                    ))}
                  </div>
                ) : (
                  <blockquote className="rounded-r border-l-2 border-emerald-500 bg-emerald-500/10 px-2.5 py-1.5 text-emerald-100">
                    &ldquo;{explanation.stated_why}&rdquo;
                  </blockquote>
                )}
              </div>
            )}

            {explanation.unanalyzed_parts.length > 0 && (
              <div className="rounded-md border border-amber-500/35 bg-amber-500/10 p-2.5">
                <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-amber-200">
                  <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />
                  <span>Not Analyzed in Full</span>
                </div>
                <ul className="space-y-0.5 text-[11px] text-amber-100/90">
                  {explanation.unanalyzed_parts.map((part) => (
                    <li key={`${part.path}-${part.reason}`} className="font-mono">
                      {part.path}{" "}
                      <span className="font-sans text-amber-300/80">
                        ({part.reason})
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {(explanation.cited_commits.length > 0 ||
              explanation.cited_files.length > 0) && (
              <div className="flex flex-wrap gap-1.5 pt-1">
                {explanation.cited_commits.map((sha) => (
                  <button
                    key={sha}
                    type="button"
                    onClick={() => onSelectCommit(sha)}
                    className="rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[10px] text-sky-300 hover:border-sky-500"
                  >
                    commit:{sha.slice(0, 7)}
                  </button>
                ))}
                {explanation.cited_files.map((path) => (
                  <button
                    key={path}
                    type="button"
                    onClick={() => onSelectFile(path)}
                    className="rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[10px] text-slate-300 hover:border-sky-500"
                  >
                    file:{path}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Outgoing Dependencies */}
      <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
        <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-300">
          <ArrowUpRight className="h-3.5 w-3.5 text-sky-400" />
          <span>What it depends on ({outgoing.length})</span>
        </div>
        {outgoing.length === 0 ? (
          <p className="text-xs text-slate-500">
            No outgoing module dependencies detected.
          </p>
        ) : (
          <ul className="space-y-1">
            {outgoing.map((edge) => (
              <li key={edge.target_module}>
                <button
                  type="button"
                  onClick={() => onSelectModule(edge.target_module)}
                  className="flex w-full items-center justify-between gap-2 rounded border border-slate-800 bg-slate-950/70 px-2.5 py-1.5 text-left text-xs transition hover:border-sky-500/60"
                >
                  <span className="truncate font-mono text-sky-300">
                    {edge.target_module}
                  </span>
                  <span className="shrink-0 rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                    {edge.weight} {edge.weight === 1 ? "import" : "imports"}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Incoming Dependents */}
      <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
        <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-300">
          <ArrowDownLeft className="h-3.5 w-3.5 text-violet-400" />
          <span>What depends on it ({incoming.length})</span>
        </div>
        {incoming.length === 0 ? (
          <p className="text-xs text-slate-500">
            No other modules import from this module.
          </p>
        ) : (
          <ul className="space-y-1">
            {incoming.map((edge) => (
              <li key={edge.source_module}>
                <button
                  type="button"
                  onClick={() => onSelectModule(edge.source_module)}
                  className="flex w-full items-center justify-between gap-2 rounded border border-slate-800 bg-slate-950/70 px-2.5 py-1.5 text-left text-xs transition hover:border-violet-500/60"
                >
                  <span className="truncate font-mono text-violet-300">
                    {edge.source_module}
                  </span>
                  <span className="shrink-0 rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                    {edge.weight} {edge.weight === 1 ? "import" : "imports"}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Files in Module */}
      <div>
        <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-300">
          <FileCode2 className="h-3.5 w-3.5 text-slate-400" />
          <span>Files in Module ({files.length})</span>
        </div>
        {files.length === 0 ? (
          <p className="text-xs text-slate-500">No files recorded.</p>
        ) : (
          <ul className="space-y-1">
            {files.map((file) => (
              <li
                key={file.path}
                className="rounded-md border border-slate-800/80 bg-slate-950/70 px-2.5 py-1.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => onSelectFile(file.path)}
                    className="truncate text-left font-mono text-[11px] text-slate-200 hover:text-sky-300"
                    title={`Inspect history & scope chat to ${file.path}`}
                  >
                    {file.path}
                  </button>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <span className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                      {file.language}
                    </span>
                    {onOpenFileTimeline && (
                      <button
                        type="button"
                        onClick={() => onOpenFileTimeline(file.path)}
                        aria-label={`Open File Timeline for ${file.path}`}
                        title={`Open File Timeline for ${file.path}`}
                        className="rounded border border-slate-700 bg-slate-900 p-0.5 text-slate-300 hover:border-sky-500 hover:text-sky-200"
                      >
                        <History className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                </div>
                {file.symbols.length > 0 && (
                  <div className="mt-1 truncate font-mono text-[10px] text-slate-500">
                    {file.symbols.slice(0, 6).join(", ")}
                    {file.symbols.length > 6
                      ? ` (+${file.symbols.length - 6})`
                      : ""}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
