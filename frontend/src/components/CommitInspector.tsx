import {
  AlertTriangle,
  Bot,
  FileCode2,
  GitBranch,
  GitCommit,
  GitMerge,
  History,
  Loader2,
  MessageSquare,
  Quote,
  RefreshCw,
  Split,
} from "lucide-react";
import type {
  ChangedFile,
  CommitDetail,
  ExplanationResult,
  ExplorerScope,
  ResolvedCommitRange,
} from "../types/explorer";

interface CommitInspectorProps {
  commit: CommitDetail | null;
  commitLoading?: boolean;
  range: ResolvedCommitRange | null;
  rangeLoading?: boolean;
  explanation: ExplanationResult | null;
  explanationLoading?: boolean;
  explanationError?: string | null;
  onSelectCommit: (sha: string) => void;
  onSelectRange: (startSha: string, endSha: string) => void;
  onExplainCommit: (sha: string, force?: boolean) => void;
  onExplainRange: (startSha: string, endSha: string, force?: boolean) => void;
  onSelectFile?: (path: string) => void;
  onOpenFileTimeline?: (path: string) => void;
  onAskChatbot: (scope: ExplorerScope) => void;
}

function statusBadgeClasses(status: string): string {
  const code = status.toUpperCase().charAt(0);
  if (code === "A") return "border-emerald-500/40 bg-emerald-500/15 text-emerald-300";
  if (code === "D") return "border-rose-500/40 bg-rose-500/15 text-rose-300";
  if (code === "R") return "border-amber-500/40 bg-amber-500/15 text-amber-300";
  return "border-sky-500/40 bg-sky-500/15 text-sky-300";
}

function ChangedFilesList({
  files,
  onSelectFile,
  onOpenFileTimeline,
}: {
  files: ChangedFile[];
  onSelectFile?: (path: string) => void;
  onOpenFileTimeline?: (path: string) => void;
}) {
  if (files.length === 0) {
    return <p className="text-xs text-slate-500">No changed files recorded.</p>;
  }

  return (
    <ul className="space-y-1">
      {files.map((file) => (
        <li
          key={`${file.status}-${file.old_path ?? ""}-${file.path}`}
          className="flex items-center justify-between gap-2 rounded-md border border-slate-800/80 bg-slate-950/70 px-2.5 py-1.5 text-xs"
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
              onClick={() => onSelectFile?.(file.path)}
              className="truncate text-left font-mono text-[11px] text-slate-200 hover:text-sky-300"
              title={file.old_path ? `${file.old_path} -> ${file.path}` : file.path}
            >
              {file.old_path ? `${file.old_path} → ${file.path}` : file.path}
            </button>
          </div>
          <div className="flex shrink-0 items-center gap-1.5 font-mono text-[11px]">
            <span className="text-emerald-400">+{file.additions}</span>
            <span className="text-rose-400">-{file.deletions}</span>
            {onOpenFileTimeline && (
              <button
                type="button"
                onClick={() => onOpenFileTimeline(file.path)}
                aria-label={`Open File Timeline for ${file.path}`}
                title={`Open File Timeline for ${file.path}`}
                className="ml-1 rounded border border-slate-700 bg-slate-900 p-0.5 text-slate-300 hover:border-sky-500 hover:text-sky-200"
              >
                <History className="h-3 w-3" />
              </button>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

function ExplanationCard({
  explanation,
  loading,
  error,
  onRegenerate,
  onSelectCommit,
  onSelectFile,
}: {
  explanation: ExplanationResult | null;
  loading: boolean;
  error: string | null;
  onRegenerate: () => void;
  onSelectCommit: (sha: string) => void;
  onSelectFile?: (path: string) => void;
}) {
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
      <div className="mb-2.5 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Bot className="h-4 w-4 text-sky-400" />
          <h3 className="text-xs font-semibold tracking-wide text-slate-200 uppercase">
            Grounded Explanation
          </h3>
          {explanation && (
            <span
              className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                explanation.mode === "llm"
                  ? "bg-emerald-500/15 text-emerald-300"
                  : "bg-amber-500/15 text-amber-200"
              }`}
            >
              {explanation.mode === "llm" ? "LLM Grounded" : "Template Fallback"}
            </span>
          )}
        </div>

        <button
          type="button"
          onClick={onRegenerate}
          disabled={loading}
          className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-300 transition hover:border-slate-500 disabled:opacity-50"
          title="Regenerate explanation (bypass cache)"
        >
          <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
          <span>{explanation ? "Regenerate" : "Explain"}</span>
        </button>
      </div>

      {loading && !explanation && (
        <div className="flex items-center gap-2 py-3 text-xs text-slate-400">
          <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
          <span>Generating grounded diff summary...</span>
        </div>
      )}

      {error && (
        <div className="rounded border border-rose-500/40 bg-rose-500/10 p-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {explanation && (
        <div className="space-y-3 text-xs">
          <div>
            <div className="mb-1 text-[11px] font-semibold text-slate-400">What Changed</div>
            <p className="leading-relaxed text-slate-200">{explanation.what_changed}</p>
          </div>

          <div>
            <div className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-slate-400">
              <Quote className="h-3 w-3 text-emerald-400" />
              <span>Stated Rationale (&quot;Why&quot;)</span>
            </div>
            {explanation.stated_why_items.length > 0 ? (
              <div className="space-y-1.5">
                {explanation.stated_why_items.map((item, idx) => (
                  <blockquote
                    key={`${item.sha ?? "msg"}-${idx}`}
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
            ) : explanation.stated_why ? (
              <blockquote className="rounded-r border-l-2 border-emerald-500 bg-emerald-500/10 px-2.5 py-1.5 text-emerald-100">
                &ldquo;{explanation.stated_why}&rdquo;
              </blockquote>
            ) : (
              <p className="rounded border border-slate-800 bg-slate-950/60 px-2.5 py-1.5 italic text-slate-400">
                No rationale (&apos;why&apos;) stated in the commit message.
              </p>
            )}
          </div>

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
                    <span className="font-sans text-amber-300/80">({part.reason})</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {(explanation.cited_files.length > 0 || explanation.cited_commits.length > 0) && (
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
                  onClick={() => onSelectFile?.(path)}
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
  );
}

export function CommitInspector({
  commit,
  commitLoading = false,
  range,
  rangeLoading = false,
  explanation,
  explanationLoading = false,
  explanationError = null,
  onSelectCommit,
  onSelectRange,
  onExplainCommit,
  onExplainRange,
  onSelectFile,
  onOpenFileTimeline,
  onAskChatbot,
}: CommitInspectorProps) {
  if (rangeLoading) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-xs text-slate-400">
        <Loader2 className="mr-2 h-4 w-4 animate-spin text-violet-400" />
        <span>Resolving commit range...</span>
      </div>
    );
  }

  if (range) {
    return (
      <div className="flex h-full flex-col gap-4 overflow-y-auto p-4">
        <div className="flex items-start justify-between gap-2 border-b border-slate-800 pb-3">
          <div>
            <div className="flex items-center gap-2">
              <Split className="h-4 w-4 text-violet-400" />
              <span className="rounded bg-violet-500/20 px-2 py-0.5 text-[11px] font-semibold uppercase text-violet-200">
                {range.mode} range
              </span>
            </div>
            <h2 className="mt-1.5 font-mono text-sm font-semibold text-slate-100">
              {range.start_sha.slice(0, 7)} .. {range.end_sha.slice(0, 7)}
            </h2>
            {range.merge_base && (
              <p className="mt-1 text-xs text-slate-400">
                Merge base:{" "}
                <button
                  type="button"
                  onClick={() => onSelectCommit(range.merge_base!)}
                  className="font-mono text-sky-300 hover:underline"
                >
                  {range.merge_base.slice(0, 7)}
                </button>
              </p>
            )}
          </div>

          <button
            type="button"
            onClick={() =>
              onAskChatbot({
                type: "range",
                start: range.start_sha,
                end: range.end_sha,
                label: `${range.start_sha.slice(0, 7)}..${range.end_sha.slice(0, 7)}`,
              })
            }
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-sky-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500"
          >
            <MessageSquare className="h-3.5 w-3.5" />
            <span>Ask Chatbot about this</span>
          </button>
        </div>

        <ExplanationCard
          explanation={explanation}
          loading={explanationLoading}
          error={explanationError}
          onRegenerate={() => onExplainRange(range.start_sha, range.end_sha, true)}
          onSelectCommit={onSelectCommit}
          onSelectFile={onSelectFile}
        />

        {range.mode === "divergent" ? (
          <div className="grid gap-3">
            <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
              <h3 className="mb-2 text-xs font-semibold text-sky-300">
                Left Branch ({range.left_commits.length} commits from merge-base)
              </h3>
              <ul className="space-y-1 text-xs">
                {range.left_commits.map((c) => (
                  <li key={c.sha} className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onSelectCommit(c.sha)}
                      className="font-mono text-sky-300 hover:underline"
                    >
                      {c.sha.slice(0, 7)}
                    </button>
                    <span className="truncate text-slate-200">{c.subject}</span>
                  </li>
                ))}
              </ul>
            </div>

            <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
              <h3 className="mb-2 text-xs font-semibold text-violet-300">
                Right Branch ({range.right_commits.length} commits from merge-base)
              </h3>
              <ul className="space-y-1 text-xs">
                {range.right_commits.map((c) => (
                  <li key={c.sha} className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onSelectCommit(c.sha)}
                      className="font-mono text-violet-300 hover:underline"
                    >
                      {c.sha.slice(0, 7)}
                    </button>
                    <span className="truncate text-slate-200">{c.subject}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        ) : (
          <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <h3 className="mb-2 text-xs font-semibold text-slate-300">
              Commits in Range ({range.commits.length})
            </h3>
            <ul className="space-y-1 text-xs">
              {range.commits.map((c) => (
                <li key={c.sha} className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => onSelectCommit(c.sha)}
                    className="font-mono text-sky-300 hover:underline"
                  >
                    {c.sha.slice(0, 7)}
                  </button>
                  <span className="truncate text-slate-200">{c.subject}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div>
          <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-300">
            <FileCode2 className="h-3.5 w-3.5 text-slate-400" />
            <span>Combined Changed Files ({range.combined_files.length})</span>
          </div>
          <ChangedFilesList
            files={range.combined_files}
            onSelectFile={onSelectFile}
            onOpenFileTimeline={onOpenFileTimeline}
          />
        </div>
      </div>
    );
  }

  if (commitLoading) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-xs text-slate-400">
        <Loader2 className="mr-2 h-4 w-4 animate-spin text-sky-400" />
        <span>Loading commit details...</span>
      </div>
    );
  }

  if (!commit) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-xs text-slate-400">
        <GitCommit className="h-7 w-7 text-slate-600" />
        <p className="font-medium text-slate-300">Select a commit in the Metro DAG</p>
        <p className="max-w-xs text-slate-500">
          Inspect changed files, parents, branch tips, and grounded AI explanations with verified
          rationale quotes.
        </p>
      </div>
    );
  }

  const showSeparateCommitterDate =
    Boolean(commit.committer_date) && commit.committer_date !== commit.author_date;

  return (
    <div className="flex h-full flex-col gap-4 overflow-y-auto p-4">
      <div className="border-b border-slate-800 pb-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <code className="rounded bg-slate-900 px-2 py-0.5 font-mono text-xs text-sky-300 ring-1 ring-slate-800">
                {commit.sha.slice(0, 7)}
              </code>
              {commit.branches.map((branch) => (
                <span
                  key={branch}
                  className="inline-flex items-center gap-1 rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300"
                >
                  <GitBranch className="h-2.5 w-2.5" />
                  {branch}
                </span>
              ))}
              {commit.merged_branch_hint && (
                <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 text-[10px] font-medium text-amber-200">
                  <GitMerge className="h-2.5 w-2.5" />
                  merged: {commit.merged_branch_hint}
                </span>
              )}
            </div>
            <h2 className="mt-2 text-sm font-semibold text-slate-100">{commit.subject}</h2>
          </div>

          <button
            type="button"
            onClick={() =>
              onAskChatbot({
                type: "commit",
                sha: commit.sha,
                label: `${commit.sha.slice(0, 7)} — ${commit.subject}`,
              })
            }
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-sky-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500"
          >
            <MessageSquare className="h-3.5 w-3.5" />
            <span>Ask Chatbot about this</span>
          </button>
        </div>

        {commit.body && commit.body.trim() && (
          <pre className="mt-2 whitespace-pre-wrap rounded-md border border-slate-800 bg-slate-950/70 p-2.5 font-sans text-xs text-slate-300">
            {commit.body.trim()}
          </pre>
        )}

        <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-1.5 text-[11px]">
          <div>
            <dt className="text-slate-500">Author</dt>
            <dd className="truncate text-slate-200">
              {commit.author_name} &lt;{commit.author_email}&gt;
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Author Date</dt>
            <dd className="font-mono text-slate-300">{commit.author_date}</dd>
          </div>
          {showSeparateCommitterDate && (
            <div className="col-span-2">
              <dt className="text-slate-500">Committer Date</dt>
              <dd className="font-mono text-slate-300">{commit.committer_date}</dd>
            </div>
          )}
          <div className="col-span-2">
            <dt className="mb-1 text-slate-500">Parents ({commit.parents.length})</dt>
            <dd className="flex flex-wrap items-center gap-1.5">
              {commit.parents.length === 0 ? (
                <span className="text-slate-500">Root commit</span>
              ) : (
                commit.parents.map((parentSha, idx) => (
                  <button
                    key={parentSha}
                    type="button"
                    onClick={() => onSelectCommit(parentSha)}
                    className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono text-[11px] text-sky-300 hover:border-sky-500"
                  >
                    p{idx + 1}: {parentSha.slice(0, 7)}
                  </button>
                ))
              )}

              {commit.parents.length >= 2 && (
                <button
                  type="button"
                  onClick={() => onSelectRange(commit.parents[0], commit.parents[1])}
                  className="ml-auto inline-flex items-center gap-1 rounded border border-violet-500/40 bg-violet-500/15 px-2 py-0.5 text-[11px] font-medium text-violet-200 hover:bg-violet-500/25"
                >
                  <GitMerge className="h-3 w-3" />
                  <span>Explain Merged Branch (p1..p2)</span>
                </button>
              )}
            </dd>
          </div>
        </dl>
      </div>

      <ExplanationCard
        explanation={explanation}
        loading={explanationLoading}
        error={explanationError}
        onRegenerate={() => onExplainCommit(commit.sha, true)}
        onSelectCommit={onSelectCommit}
        onSelectFile={onSelectFile}
      />

      <div>
        <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-300">
          <FileCode2 className="h-3.5 w-3.5 text-slate-400" />
          <span>Changed Files ({commit.changed_files.length})</span>
        </div>
        <ChangedFilesList
          files={commit.changed_files}
          onSelectFile={onSelectFile}
          onOpenFileTimeline={onOpenFileTimeline}
        />
      </div>
    </div>
  );
}
