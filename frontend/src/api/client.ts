import type {
  ChatHistoryMessage,
  ChatResponse,
  CommitDetail,
  CommitListFilters,
  CommitListResponse,
  DependencyGranularity,
  DependencyGraphResponse,
  ExplanationResult,
  ExplorerScope,
  IngestionProgressEvent,
  LLMSettingsResponse,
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
    },
  );
}

export async function getDependencies(
  repoId: string,
  granularity: DependencyGranularity = "submodule",
): Promise<DependencyGraphResponse> {
  const params = new URLSearchParams({ granularity });
  return requestJson<DependencyGraphResponse>(
    `/api/repos/${encodeURIComponent(repoId)}/dependencies?${params.toString()}`,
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

export async function askChat(
  repoId: string,
  question: string,
  scope: ExplorerScope = { type: "repo" },
  history: ChatHistoryMessage[] = [],
): Promise<ChatResponse> {
  return requestJson<ChatResponse>(
    `/api/repos/${encodeURIComponent(repoId)}/chat`,
    {
      method: "POST",
      body: JSON.stringify({ question, scope, history }),
    },
  );
}
