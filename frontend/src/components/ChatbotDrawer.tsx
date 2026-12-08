import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import type { Dispatch, FormEvent, ReactNode, SetStateAction } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  FileCode2,
  GitCommit,
  Loader2,
  MessageSquare,
  Send,
  Square,
  X,
} from "lucide-react";
import * as api from "../api/client";
import type {
  ChatCitation,
  ChatHistoryMessage,
  ChatMessage,
  ExplorerScope,
} from "../types/explorer";

interface ChatbotDrawerProps {
  repoId: string | null;
  scope: ExplorerScope;
  initialMessages?: ChatMessage[];
  messages?: ChatMessage[];
  onMessagesChange?: Dispatch<SetStateAction<ChatMessage[]>>;
  onJumpCommit: (sha: string) => void;
  onJumpFile: (path: string) => void;
  onClearScope: () => void;
  onClose?: () => void;
}

const CITATION_TOKEN_RE = /(`?)\[(commit|file):([^\[\]\n]+?)\]\1/gi;

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

function formatScopePill(scope: ExplorerScope): string {
  switch (scope.type) {
    case "repo":
      return "Repo-wide";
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

function modeBadgeInfo(mode: ChatMessage["mode"]): { label: string; className: string } | null {
  switch (mode) {
    case "fast_path":
      return {
        label: "Fast-Path",
        className: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
      };
    case "llm":
      return {
        label: "LLM Grounded",
        className: "border-sky-500/40 bg-sky-500/15 text-sky-300",
      };
    case "retrieval_only":
      return {
        label: "Retrieval-Only",
        className: "border-amber-500/40 bg-amber-500/15 text-amber-200",
      };
    default:
      return null;
  }
}

function findVerifiedCitation(
  citations: ChatCitation[],
  kind: "commit" | "file",
  rawRef: string,
): ChatCitation | undefined {
  const normalized = rawRef.trim();
  const lower = normalized.toLowerCase();
  return citations.find((cit) => {
    if (cit.type !== kind) return false;
    const refLower = cit.ref.toLowerCase();
    const labelLower = (cit.label ?? "").toLowerCase();
    if (refLower === lower || (labelLower && labelLower === lower)) {
      return true;
    }
    if (kind === "commit") {
      return refLower.startsWith(lower) || lower.startsWith(refLower);
    }
    return false;
  });
}

function renderAnswerWithCitations(
  text: string,
  citations: ChatCitation[],
  onJumpCommit: (sha: string) => void,
  onJumpFile: (path: string) => void,
): { nodes: ReactNode[]; extraCitations: ChatCitation[] } {
  const nodes: ReactNode[] = [];
  const matchedRefs = new Set<string>();
  const re = new RegExp(CITATION_TOKEN_RE.source, "gi");
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let partIdx = 0;

  while ((match = re.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(
        <Fragment key={`txt-${partIdx++}`}>
          {text.slice(lastIndex, match.index)}
        </Fragment>,
      );
    }

    const kind = match[2].toLowerCase() as "commit" | "file";
    const rawVal = match[3].trim();
    const verified = findVerifiedCitation(citations, kind, rawVal);

    if (verified) {
      matchedRefs.add(`${verified.type}:${verified.ref}`);
      const displayLabel = verified.label ?? rawVal;
      const isCommit = verified.type === "commit";
      nodes.push(
        <button
          key={`cit-${partIdx++}`}
          type="button"
          onClick={() =>
            isCommit ? onJumpCommit(verified.ref) : onJumpFile(verified.ref)
          }
          className={`mx-0.5 inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium align-baseline transition ${
            isCommit
              ? "border-sky-500/40 bg-sky-500/15 text-sky-200 hover:border-sky-400 hover:bg-sky-500/25"
              : "border-violet-500/40 bg-violet-500/15 text-violet-200 hover:border-violet-400 hover:bg-violet-500/25"
          }`}
          title={
            isCommit
              ? `Jump to commit ${verified.ref}`
              : `Filter history by ${verified.ref}`
          }
        >
          {isCommit ? (
            <GitCommit className="h-2.5 w-2.5 shrink-0" />
          ) : (
            <FileCode2 className="h-2.5 w-2.5 shrink-0" />
          )}
          <span>{isCommit ? `commit:${displayLabel}` : `file:${displayLabel}`}</span>
        </button>,
      );
    } else {
      nodes.push(
        <Fragment key={`raw-${partIdx++}`}>{match[0]}</Fragment>,
      );
    }

    lastIndex = re.lastIndex;
  }

  if (lastIndex < text.length) {
    nodes.push(
      <Fragment key={`txt-${partIdx++}`}>{text.slice(lastIndex)}</Fragment>,
    );
  }

  const extraCitations = citations.filter(
    (cit) => !matchedRefs.has(`${cit.type}:${cit.ref}`),
  );

  return { nodes, extraCitations };
}

function EvidenceSection({
  evidence,
  onJumpCommit,
  onJumpFile,
}: {
  evidence: Array<Record<string, unknown>>;
  onJumpCommit: (sha: string) => void;
  onJumpFile: (path: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);

  if (evidence.length === 0) return null;

  return (
    <div className="mt-2 border-t border-slate-800/80 pt-1.5">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        aria-expanded={expanded}
        className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-400 hover:text-slate-200"
      >
        {expanded ? (
          <ChevronDown className="h-3 w-3" />
        ) : (
          <ChevronRight className="h-3 w-3" />
        )}
        <span>Verified Evidence Used ({evidence.length})</span>
      </button>

      {expanded && (
        <ul className="mt-1.5 space-y-1.5">
          {evidence.map((ev, idx) => {
            const sha =
              typeof ev.commit_sha === "string" ? ev.commit_sha : null;
            const path = typeof ev.path === "string" ? ev.path : null;
            const subject =
              typeof ev.subject === "string" ? ev.subject : null;
            const snippet =
              typeof ev.snippet === "string" ? ev.snippet : null;
            const source = typeof ev.source === "string" ? ev.source : null;

            return (
              <li
                key={`${sha ?? path ?? "ev"}-${idx}`}
                className="rounded border border-slate-800 bg-slate-950/70 p-2 text-[11px]"
              >
                <div className="flex flex-wrap items-center gap-1.5">
                  {sha && (
                    <button
                      type="button"
                      onClick={() => onJumpCommit(sha)}
                      className="rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] text-sky-300 hover:border-sky-400"
                    >
                      {sha.slice(0, 7)}
                    </button>
                  )}
                  {path && (
                    <button
                      type="button"
                      onClick={() => onJumpFile(path)}
                      className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300 hover:border-sky-500"
                    >
                      {path}
                    </button>
                  )}
                  {source && (
                    <span className="ml-auto rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[9px] text-slate-500">
                      {source}
                    </span>
                  )}
                </div>
                {subject && (
                  <p className="mt-1 font-medium text-slate-200">{subject}</p>
                )}
                {snippet && snippet !== subject && (
                  <p className="mt-1 line-clamp-3 whitespace-pre-wrap font-mono text-[10px] text-slate-400">
                    {snippet}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export function ChatbotDrawer({
  repoId,
  scope,
  initialMessages = [],
  messages: controlledMessages,
  onMessagesChange,
  onJumpCommit,
  onJumpFile,
  onClearScope,
  onClose,
}: ChatbotDrawerProps) {
  const [internalMessages, setInternalMessages] =
    useState<ChatMessage[]>(initialMessages);
  const [question, setQuestion] = useState("");
  const [streaming, setStreaming] = useState(false);

  const streamAbortRef = useRef<AbortController | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  const messages = controlledMessages ?? internalMessages;

  const updateMessages = useCallback(
    (updater: ChatMessage[] | ((prev: ChatMessage[]) => ChatMessage[])) => {
      if (onMessagesChange) {
        onMessagesChange(updater);
      } else {
        setInternalMessages(updater);
      }
    },
    [onMessagesChange],
  );

  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort();
      streamAbortRef.current = null;
    };
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView?.({ behavior: "smooth" });
  }, [messages.length]);

  const handleCancel = () => {
    const controller = streamAbortRef.current;
    if (!controller) return;
    controller.abort();
    streamAbortRef.current = null;
    setStreaming(false);
    updateMessages((prev) =>
      prev.map((msg) =>
        msg.streaming
          ? {
              ...msg,
              streaming: false,
              cancelled: true,
              answer: msg.answer || "Cancelled.",
            }
          : msg,
      ),
    );
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = question.trim();
    if (!repoId || !trimmed || streaming || streamAbortRef.current) return;

    const history: ChatHistoryMessage[] = messages
      .filter((msg) => !msg.error && (msg.content ?? msg.answer ?? "").trim())
      .slice(-6)
      .map((msg) => ({
        role: msg.role,
        content: (msg.content ?? msg.answer ?? "").trim(),
      }));

    const userMsgId = `u-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const assistantMsgId = `a-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

    setQuestion("");
    setStreaming(true);

    const controller = new AbortController();
    streamAbortRef.current = controller;

    updateMessages((prev) => [
      ...prev,
      { id: userMsgId, role: "user", content: trimmed },
      {
        id: assistantMsgId,
        role: "assistant",
        answer: "",
        citations: [],
        evidence: [],
        stripped_unverified: [],
        streaming: true,
      },
    ]);

    try {
      await api.streamChat(
        repoId,
        trimmed,
        scope,
        history,
        {
          onMeta: (event) => {
            updateMessages((prev) =>
              prev.map((msg) =>
                msg.id === assistantMsgId
                  ? { ...msg, mode: event.mode, evidence: event.evidence }
                  : msg,
              ),
            );
          },
          onToken: (delta) => {
            updateMessages((prev) =>
              prev.map((msg) =>
                msg.id === assistantMsgId
                  ? { ...msg, answer: `${msg.answer ?? ""}${delta}` }
                  : msg,
              ),
            );
          },
          onDone: (event) => {
            updateMessages((prev) =>
              prev.map((msg) =>
                msg.id === assistantMsgId
                  ? {
                      ...msg,
                      mode: event.mode,
                      answer: event.answer,
                      citations: event.citations,
                      evidence: event.evidence,
                      stripped_unverified: event.stripped_unverified,
                      streaming: false,
                    }
                  : msg,
              ),
            );
          },
        },
        controller.signal,
      );
    } catch (err) {
      if (isAbortError(err)) {
        updateMessages((prev) =>
          prev.map((msg) =>
            msg.id === assistantMsgId
              ? {
                  ...msg,
                  streaming: false,
                  cancelled: true,
                  answer: msg.answer || "Cancelled.",
                }
              : msg,
          ),
        );
      } else {
        const message =
          err instanceof Error ? err.message : "Failed to stream answer.";
        updateMessages((prev) =>
          prev.map((msg) =>
            msg.id === assistantMsgId
              ? { ...msg, streaming: false, error: message }
              : msg,
          ),
        );
      }
    } finally {
      updateMessages((prev) =>
        prev.map((msg) =>
          msg.id === assistantMsgId && msg.streaming
            ? { ...msg, streaming: false }
            : msg,
        ),
      );
      if (streamAbortRef.current === controller) {
        streamAbortRef.current = null;
        setStreaming(false);
      }
    }
  };

  return (
    <section
      aria-label="Ask the Repository Chatbot"
      className="flex h-[360px] shrink-0 flex-col border-t border-slate-800 bg-slate-950 text-xs"
    >
      {/* Header & Scope Pill */}
      <div className="flex items-center justify-between gap-2 border-b border-slate-800 px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <MessageSquare className="h-3.5 w-3.5 shrink-0 text-sky-400" />
          <span className="font-semibold text-slate-100">Ask Repository</span>
          <span className="inline-flex max-w-[190px] items-center gap-1 rounded-full border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 text-[10px] font-medium text-sky-200">
            <span className="truncate font-mono">{formatScopePill(scope)}</span>
            {scope.type !== "repo" && (
              <button
                type="button"
                onClick={onClearScope}
                aria-label="Clear scope"
                title="Clear scope to Repo-wide"
                className="rounded-full p-0.5 text-sky-300 hover:bg-sky-500/30 hover:text-white"
              >
                <X className="h-2.5 w-2.5" />
              </button>
            )}
          </span>
        </div>

        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close chatbot drawer"
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {/* Messages Feed */}
      <div className="flex-1 space-y-2.5 overflow-y-auto p-3">
        {messages.length === 0 ? (
          <div className="rounded-md border border-dashed border-slate-800 bg-slate-900/40 p-3 text-[11px] leading-relaxed text-slate-400">
            Ask grounded questions about commits, ranges, files, or module dependencies. Every
            answer is verified against retrieved repository evidence.
          </div>
        ) : (
          messages.map((msg, idx) => {
            if (msg.role === "user") {
              return (
                <div
                  key={msg.id ?? `user-${idx}`}
                  className="ml-6 rounded-lg border border-sky-500/30 bg-sky-500/10 px-3 py-2 text-slate-100"
                >
                  {msg.content ?? msg.answer}
                </div>
              );
            }

            const badge = modeBadgeInfo(msg.mode);
            const answerText = msg.answer ?? "";
            const citations = msg.citations ?? [];
            const evidence = msg.evidence ?? [];
            const stripped = msg.stripped_unverified ?? [];
            const { nodes, extraCitations } = renderAnswerWithCitations(
              answerText,
              citations,
              onJumpCommit,
              onJumpFile,
            );

            return (
              <div
                key={msg.id ?? `assistant-${idx}`}
                className="rounded-lg border border-slate-800 bg-slate-900/70 p-2.5 text-slate-200"
              >
                <div className="mb-1.5 flex items-center gap-2">
                  <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                    Assistant
                  </span>
                  {badge && (
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${badge.className}`}
                    >
                      {badge.label}
                    </span>
                  )}
                  {msg.streaming && (
                    <span className="inline-flex items-center gap-1 text-[10px] text-sky-400">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      Streaming...
                    </span>
                  )}
                  {msg.cancelled && (
                    <span className="text-[10px] text-slate-400">(Cancelled)</span>
                  )}
                </div>

                {msg.error ? (
                  <div className="rounded border border-rose-500/40 bg-rose-500/10 p-2 text-[11px] text-rose-200">
                    {msg.error}
                  </div>
                ) : (
                  <div className="whitespace-pre-wrap leading-relaxed text-slate-200">
                    {nodes.length > 0 ? nodes : msg.streaming ? "..." : ""}
                  </div>
                )}

                {extraCitations.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {extraCitations.map((cit) => {
                      const isCommit = cit.type === "commit";
                      return (
                        <button
                          key={`${cit.type}-${cit.ref}`}
                          type="button"
                          onClick={() =>
                            isCommit ? onJumpCommit(cit.ref) : onJumpFile(cit.ref)
                          }
                          className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] ${
                            isCommit
                              ? "border-sky-500/40 bg-sky-500/15 text-sky-200 hover:border-sky-400"
                              : "border-violet-500/40 bg-violet-500/15 text-violet-200 hover:border-violet-400"
                          }`}
                        >
                          {isCommit ? (
                            <GitCommit className="h-2.5 w-2.5" />
                          ) : (
                            <FileCode2 className="h-2.5 w-2.5" />
                          )}
                          <span>
                            {isCommit
                              ? `commit:${cit.label ?? cit.ref.slice(0, 7)}`
                              : `file:${cit.label ?? cit.ref}`}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                )}

                {stripped.length > 0 && (
                  <div className="mt-2 flex items-start gap-1.5 rounded border border-amber-500/35 bg-amber-500/10 px-2 py-1.5 text-[10px] text-amber-200">
                    <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0 text-amber-400" />
                    <span>
                      Stripped unverified citations:{" "}
                      <span className="font-mono">{stripped.join(", ")}</span>
                    </span>
                  </div>
                )}

                <EvidenceSection
                  evidence={evidence}
                  onJumpCommit={onJumpCommit}
                  onJumpFile={onJumpFile}
                />
              </div>
            );
          })
        )}
        <div ref={messagesEndRef} />
      </div>

      {/* Input / Streaming Cancel Form */}
      <form
        onSubmit={handleSubmit}
        className="flex items-center gap-2 border-t border-slate-800 bg-slate-950 p-2.5"
      >
        <input
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          disabled={!repoId || streaming}
          placeholder={
            repoId
              ? "Ask a question about this repository..."
              : "Analyze or select a repository first..."
          }
          className="min-w-0 flex-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-sky-500 focus:outline-none disabled:opacity-50"
        />
        {streaming ? (
          <button
            type="button"
            onClick={handleCancel}
            className="inline-flex shrink-0 items-center gap-1 rounded-md border border-rose-500/50 bg-rose-500/20 px-2.5 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/30"
          >
            <Square className="h-3 w-3 fill-current" />
            <span>Cancel</span>
          </button>
        ) : (
          <button
            type="submit"
            disabled={!repoId || !question.trim()}
            aria-label="Send question"
            className="inline-flex shrink-0 items-center gap-1 rounded-md bg-sky-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
          >
            <Send className="h-3 w-3" />
            <span>Ask</span>
          </button>
        )}
      </form>
    </section>
  );
}
