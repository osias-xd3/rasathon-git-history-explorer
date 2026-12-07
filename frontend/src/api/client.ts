import type {
  BranchComparisonResponse,
  ChatHistoryMessage,
  ChatResponse,
  ChatStreamDoneEvent,
  ChatStreamEvent,
  ChatStreamMetaEvent,
  CodeHealthResponse,
  CommitDetail,
  CommitListFilters,
  CommitListResponse,
  DependencyGranularity,
  DependencyGraphResponse,
  ExplanationResult,
  ExplorerScope,
  FileTimelineResponse,
  IngestionProgressEvent,
  LLMSettingsResponse,
  LearningPathOrder,
  LearningPathResponse,
  ModuleEvolutionResponse,
  RepoSummary,
  ResolvedCommitRange,
  UpdateLLMSettingsRequest,
} from "../types/explorer";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function requestJson<T>(input: string, init?: RequestInit): Promise<T> {
  const response = await fetch(input, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const data = (await response.json()) as { detail?: unknown };
      if (typeof data.detail === "string") {
        detail = data.detail;
      } else if (data.detail !== undefined) {
        detail = JSON.stringify(data.detail);
      }
    } catch {
      const text = await response.text().catch(() => "");
      if (text) detail = text;
    }
    throw new ApiError(detail, response.status);
  }
  return (await response.json()) as T;
}

export async function listRepos(): Promise<RepoSummary[]> {
  const data = await requestJson<{ items: RepoSummary[] }>("/api/repos");
  return data.items;
}

export async function createRepo(
  url: string,
  allowOversized = false,
  signal?: AbortSignal,
): Promise<{ repo_id: string }> {
  return requestJson<{ repo_id: string }>("/api/repos", {
    method: "POST",
    body: JSON.stringify({ url, allow_oversized: allowOversized }),
    signal,
  });
}

export async function getRepo(repoId: string, signal?: AbortSignal): Promise<RepoSummary> {
  return requestJson<RepoSummary>(`/api/repos/${encodeURIComponent(repoId)}`, { signal });
}

export async function deleteRepo(
  repoId: string,
): Promise<{ deleted: boolean; repo_id: string }> {
  return requestJson<{ deleted: boolean; repo_id: string }>(
    `/api/repos/${encodeURIComponent(repoId)}`,
    { method: "DELETE" },
  );
}

export function subscribeRepoProgress(
  repoId: string,
  onEvent: (event: IngestionProgressEvent) => void,
  onError?: (err: Error) => void,
): () => void {
  const source = new EventSource(`/api/repos/${encodeURIComponent(repoId)}/progress`);
  let terminated = false;

  source.onmessage = (msg) => {
    try {
      const parsed = JSON.parse(msg.data) as IngestionProgressEvent;
      onEvent(parsed);
      if (parsed.stage === "ready" || parsed.stage === "error") {
        terminated = true;
        source.close();
      }
    } catch (err) {
      onError?.(err instanceof Error ? err : new Error("Invalid SSE payload"));
    }
  };

  source.onerror = () => {
    if (!terminated) {
      onError?.(new Error("Lost connection to ingestion progress stream."));
    }
    source.close();
  };

  return () => {
    terminated = true;
    source.close();
  };
}

export async function listCommits(
  repoId: string,
  filters: CommitListFilters = {},
  signal?: AbortSignal,
): Promise<CommitListResponse> {
  const params = new URLSearchParams();
  if (filters.branch) params.set("branch", filters.branch);
  if (filters.author_email) params.set("author_email", filters.author_email);
  if (filters.date_from) params.set("date_from", filters.date_from);
  if (filters.date_to) params.set("date_to", filters.date_to);
  if (filters.file_path) params.set("file_path", filters.file_path);
  if (filters.q) params.set("q", filters.q);
  if (filters.limit !== undefined) params.set("limit", String(filters.limit));
  if (filters.offset !== undefined) params.set("offset", String(filters.offset));

  const query = params.toString();
  const suffix = query ? `?${query}` : "";
  return requestJson<CommitListResponse>(
    `/api/repos/${encodeURIComponent(repoId)}/commits${suffix}`,
    { signal },
  );
}

export async function getCommitDetail(
  repoId: string,
  sha: string,
  signal?: AbortSignal,
): Promise<CommitDetail> {
  return requestJson<CommitDetail>(
    `/api/repos/${encodeURIComponent(repoId)}/commits/${encodeURIComponent(sha)}`,
    { signal },
  );
}

export async function resolveCommitRange(
  repoId: string,
  start: string,
  end: string,
  signal?: AbortSignal,
): Promise<ResolvedCommitRange> {
  const params = new URLSearchParams({ start, end });
  return requestJson<ResolvedCommitRange>(
    `/api/repos/${encodeURIComponent(repoId)}/ranges/resolve?${params.toString()}`,
    { signal },
  );
}

export async function explainCommit(
  repoId: string,
  sha: string,
  force = false,
  signal?: AbortSignal,
): Promise<ExplanationResult> {
  return requestJson<ExplanationResult>(
    `/api/repos/${encodeURIComponent(repoId)}/commits/${encodeURIComponent(sha)}/explain`,
    {
      method: "POST",
      body: JSON.stringify({ force }),
      signal,
    },
  );
}

export async function explainRange(
  repoId: string,
  start: string,
  end: string,
  force = false,
  signal?: AbortSignal,
): Promise<ExplanationResult> {
  return requestJson<ExplanationResult>(
    `/api/repos/${encodeURIComponent(repoId)}/ranges/explain`,
    {
      method: "POST",
      body: JSON.stringify({ start, end, force }),
      signal,
    },
  );
}

export async function explainModule(
  repoId: string,
  moduleId: string,
  granularity: DependencyGranularity = "submodule",
  force = false,
  signal?: AbortSignal,
): Promise<ExplanationResult> {
  const encodedPath = moduleId
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  return requestJson<ExplanationResult>(
    `/api/repos/${encodeURIComponent(repoId)}/modules/${encodedPath}/explain`,
    {
      method: "POST",
      body: JSON.stringify({ granularity, force }),
      signal,
    },
  );
}

export async function getDependencies(
  repoId: string,
  granularity: DependencyGranularity = "submodule",
  signal?: AbortSignal,
): Promise<DependencyGraphResponse> {
  const params = new URLSearchParams({ granularity });
  return requestJson<DependencyGraphResponse>(
    `/api/repos/${encodeURIComponent(repoId)}/dependencies?${params.toString()}`,
    { signal },
  );
}

export async function getCodeHealth(
  repoId: string,
  signal?: AbortSignal,
): Promise<CodeHealthResponse> {
  return requestJson<CodeHealthResponse>(
    `/api/repos/${encodeURIComponent(repoId)}/insights/health`,
    { signal },
  );
}

export async function compareBranches(
  repoId: string,
  base: string,
  target: string,
  signal?: AbortSignal,
): Promise<BranchComparisonResponse> {
  const params = new URLSearchParams({ base, target });
  return requestJson<BranchComparisonResponse>(
    `/api/repos/${encodeURIComponent(repoId)}/insights/branches/compare?${params.toString()}`,
    { signal },
  );
}

export async function getModuleEvolution(
  repoId: string,
  moduleId: string,
  granularity: DependencyGranularity = "submodule",
  signal?: AbortSignal,
): Promise<ModuleEvolutionResponse> {
  const encodedPath = moduleId
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  const params = new URLSearchParams({ granularity });
  return requestJson<ModuleEvolutionResponse>(
    `/api/repos/${encodeURIComponent(repoId)}/insights/modules/${encodedPath}/evolution?${params.toString()}`,
    { signal },
  );
}

export async function getFileTimeline(
  repoId: string,
  path: string,
  signal?: AbortSignal,
): Promise<FileTimelineResponse> {
  const params = new URLSearchParams({ path });
  return requestJson<FileTimelineResponse>(
    `/api/repos/${encodeURIComponent(repoId)}/insights/files/timeline?${params.toString()}`,
    { signal },
  );
}

export async function getLearningPath(
  repoId: string,
  order: LearningPathOrder = "entrypoint_first",
  granularity: DependencyGranularity = "submodule",
  signal?: AbortSignal,
): Promise<LearningPathResponse> {
  const params = new URLSearchParams({ order, granularity });
  return requestJson<LearningPathResponse>(
    `/api/repos/${encodeURIComponent(repoId)}/insights/learning-path?${params.toString()}`,
    { signal },
  );
}

export async function getLLMSettings(): Promise<LLMSettingsResponse> {
  return requestJson<LLMSettingsResponse>("/api/settings/llm");
}

export async function updateLLMSettings(
  payload: UpdateLLMSettingsRequest,
): Promise<LLMSettingsResponse> {
  return requestJson<LLMSettingsResponse>("/api/settings/llm", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function serializeScopeForApi(scope: ExplorerScope): Record<string, unknown> {
  switch (scope.type) {
    case "repo":
      return { type: "repo" };
    case "commit":
      return { type: "commit", id: scope.sha, sha: scope.sha };
    case "range":
      return {
        type: "range",
        id: `${scope.start}..${scope.end}`,
        start: scope.start,
        end: scope.end,
      };
    case "file":
      return { type: "file", id: scope.path, path: scope.path };
    case "module":
      return {
        type: "module",
        id: scope.moduleId,
        granularity: scope.granularity ?? "submodule",
      };
  }
}

export async function askChat(
  repoId: string,
  question: string,
  scope: ExplorerScope = { type: "repo" },
  history: ChatHistoryMessage[] = [],
  signal?: AbortSignal,
): Promise<ChatResponse> {
  return requestJson<ChatResponse>(
    `/api/repos/${encodeURIComponent(repoId)}/chat`,
    {
      method: "POST",
      body: JSON.stringify({
        question,
        scope: serializeScopeForApi(scope),
        history,
      }),
      signal,
    },
  );
}

export interface ChatStreamHandlers {
  onMeta?: (event: ChatStreamMetaEvent) => void;
  onToken?: (delta: string) => void;
  onDone?: (event: ChatStreamDoneEvent) => void;
}

export async function streamChat(
  repoId: string,
  question: string,
  scope: ExplorerScope = { type: "repo" },
  history: ChatHistoryMessage[] = [],
  handlers: ChatStreamHandlers = {},
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(
    `/api/repos/${encodeURIComponent(repoId)}/chat/stream`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        scope: serializeScopeForApi(scope),
        history,
      }),
      signal,
    },
  );

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const data = (await response.json()) as { detail?: unknown };
      if (typeof data.detail === "string") {
        detail = data.detail;
      } else if (data.detail !== undefined) {
        detail = JSON.stringify(data.detail);
      }
    } catch {
      const text = await response.text().catch(() => "");
      if (text) detail = text;
    }
    throw new ApiError(detail, response.status);
  }

  if (!response.body) {
    throw new Error("Streaming response body is unavailable.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const dispatchFrame = (frame: string) => {
    const dataLines = frame
      .split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart());
    if (dataLines.length === 0) return;

    const payload = dataLines.join("\n").trim();
    if (!payload) return;

    const event = JSON.parse(payload) as ChatStreamEvent;
    if (event.type === "meta") {
      handlers.onMeta?.(event);
    } else if (event.type === "token") {
      handlers.onToken?.(event.delta);
    } else if (event.type === "done") {
      handlers.onDone?.(event);
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let match: RegExpExecArray | null;
    const separator = /\r?\n\r?\n/;
    while ((match = separator.exec(buffer)) !== null) {
      const frame = buffer.slice(0, match.index);
      buffer = buffer.slice(match.index + match[0].length);
      if (frame.trim()) {
        dispatchFrame(frame);
      }
    }
  }

  buffer += decoder.decode();
  if (buffer.trim()) {
    dispatchFrame(buffer);
  }
}
