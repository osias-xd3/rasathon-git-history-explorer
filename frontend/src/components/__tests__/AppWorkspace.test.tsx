import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "../../App";
import * as api from "../../api/client";
import type {
  CodeHealthResponse,
  CommitDetail,
  CommitListResponse,
  DependencyGranularity,
  DependencyGraphResponse,
  ExplanationResult,
  IngestionProgressEvent,
  LLMSettingsResponse,
  RepoSummary,
} from "../../types/explorer";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>("../../api/client");
  return {
    ...actual,
    listRepos: vi.fn(),
    getRepo: vi.fn(),
    createRepo: vi.fn(),
    subscribeRepoProgress: vi.fn(),
    listCommits: vi.fn(),
    getCommitDetail: vi.fn(),
    resolveCommitRange: vi.fn(),
    explainCommit: vi.fn(),
    explainRange: vi.fn(),
    getDependencies: vi.fn(),
    getCodeHealth: vi.fn(),
    explainModule: vi.fn(),
    streamChat: vi.fn(),
    getLLMSettings: vi.fn(),
    updateLLMSettings: vi.fn(),
  };
});

const mockedApi = vi.mocked(api);

function makeSettings(overrides: Partial<LLMSettingsResponse> = {}): LLMSettingsResponse {
  return {
    llm_provider: "ollama",
    ollama_base_url: "http://localhost:11434",
    llm_base_url: null,
    llm_model: "qwen2.5-coder:3b",
    has_api_key: false,
    allow_oversized_repos: false,
    max_repo_size_mb: 50,
    hard_max_repo_size_mb: 250,
    active_profile: {
      name: "local_ollama_small",
      max_diff_chars: 6000,
      num_ctx: 4096,
      max_evidence: 6,
      max_concurrent: 1,
    },
    ollama_reachable: true,
    models: ["qwen2.5-coder:3b"],
    ...overrides,
  };
}

function makeRepo(id: string, name: string, status = "ready"): RepoSummary {
  return {
    id,
    url: `https://github.com/org/${name}`,
    owner: "org",
    name,
    default_branch: "main",
    requested_branch: null,
    bare_size_bytes: 2048,
    status,
    limits_applied: [],
    created_at: "2026-01-01T00:00:00Z",
    stage: status === "ready" ? "ready" : "error",
    percent: status === "ready" ? 100 : 0,
    detail: status === "ready" ? "Repository analysis complete." : "Failed",
    error_code: status === "ready" ? null : "clone_failed",
    updated_at: "2026-01-01T00:00:00Z",
    commit_count: 2,
    branch_count: 1,
    branches: [{ name: "main", head_sha: `${id}-c1`, is_default: true }],
  };
}

function makeCommits(repoPrefix: string): CommitListResponse {
  return {
    total: 2,
    limit: 100,
    offset: 0,
    branches: [{ name: "main", head_sha: `${repoPrefix}111111`, is_default: true }],
    authors: [{ author_name: "Alice", author_email: "a@x.com", commit_count: 2 }],
    items: [
      {
        sha: `${repoPrefix}222222`,
        parents: [`${repoPrefix}111111`],
        subject: `${repoPrefix} second commit`,
        body: "",
        author_name: "Alice",
        author_email: "a@x.com",
        author_date: "2026-01-02T00:00:00Z",
        committer_date: "2026-01-02T00:00:00Z",
        branches: ["main"],
        merged_branch_hint: null,
        row_index: 0,
        lane_index: 0,
        color_index: 0,
        file_count: 1,
      },
      {
        sha: `${repoPrefix}111111`,
        parents: [],
        subject: `${repoPrefix} first commit`,
        body: "",
        author_name: "Alice",
        author_email: "a@x.com",
        author_date: "2026-01-01T00:00:00Z",
        committer_date: "2026-01-01T00:00:00Z",
        branches: [],
        merged_branch_hint: null,
        row_index: 1,
        lane_index: 0,
        color_index: 0,
        file_count: 1,
      },
    ],
  };
}

function makeCommitDetail(sha: string, subject: string): CommitDetail {
  return {
    sha,
    parents: [],
    subject,
    body: "",
    author_name: "Alice",
    author_email: "a@x.com",
    author_date: "2026-01-01T00:00:00Z",
    committer_date: "2026-01-01T00:00:00Z",
    branches: ["main"],
    merged_branch_hint: null,
    row_index: 0,
    lane_index: 0,
    color_index: 0,
    file_count: 1,
    changed_files: [
      { path: "src/app.ts", old_path: null, status: "M", additions: 5, deletions: 1 },
    ],
  };
}

function makeDependencies(
  repoId: string,
  granularity: DependencyGranularity,
): DependencyGraphResponse {
  return {
    repo_id: repoId,
    granularity,
    modules: [
      {
        id: `${repoId}-mod-a`,
        granularity,
        name: `${repoId}-mod-a`,
        parsing_mode: "ast",
        parser_engine: "tree-sitter-typescript",
        file_count: 1,
      },
      {
        id: `${repoId}-mod-b`,
        granularity,
        name: `${repoId}-mod-b`,
        parsing_mode: "ast",
        parser_engine: "tree-sitter-typescript",
        file_count: 1,
      },
    ],
    module_files: [
      {
        module_id: `${repoId}-mod-a`,
        granularity,
        path: "src/a.ts",
        language: "typescript",
        parser_engine: "tree-sitter-typescript",
        symbols: ["fnA"],
      },
    ],
    dependencies: [],
  };
}

describe("App workspace state safety", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedApi.getLLMSettings.mockResolvedValue(makeSettings());
  });

  test("submits a GitHub link with Enter and opens the indexed workspace", async () => {
    const repo = makeRepo("repo-new", "demo", "ready");
    mockedApi.listRepos.mockResolvedValue([]);
    mockedApi.createRepo.mockResolvedValue({ repo_id: repo.id });
    mockedApi.getRepo.mockResolvedValue(repo);
    mockedApi.listCommits.mockResolvedValue(makeCommits("new"));

    let emitProgress: ((event: IngestionProgressEvent) => void) | null = null;
    mockedApi.subscribeRepoProgress.mockImplementation((_repoId, onEvent) => {
      emitProgress = onEvent;
      return vi.fn();
    });

    render(<App />);
    const input = screen.getByRole("textbox", { name: /public GitHub repository link/i });
    fireEvent.change(input, { target: { value: "github.com/org/demo" } });
    fireEvent.submit(input.closest("form")!);

    await waitFor(() => expect(mockedApi.createRepo).toHaveBeenCalledWith(
      "https://github.com/org/demo", false, expect.anything(),
    ));
    expect(screen.getByRole("heading", { name: "Commit history" })).toBeInTheDocument();
    await waitFor(() => expect(mockedApi.subscribeRepoProgress).toHaveBeenCalledWith(
      repo.id, expect.any(Function), expect.any(Function),
    ));

    act(() => emitProgress?.({
      repo_id: repo.id,
      stage: "ready",
      percent: 100,
      detail: "Repository analysis complete.",
      error_code: null,
    }));

    expect(await screen.findByText("new second commit")).toBeInTheDocument();
    expect(mockedApi.getRepo).toHaveBeenCalledWith(repo.id, expect.anything());
  });

  test("clears stale ingestion error and progress when switching from failed ingestion to healthy repo", async () => {
    const repoB = makeRepo("repo-b", "healthy-repo", "ready");
    mockedApi.listRepos.mockResolvedValue([repoB]);
    mockedApi.getRepo.mockResolvedValue(repoB);
    mockedApi.listCommits.mockResolvedValue(makeCommits("bbb"));
    mockedApi.createRepo.mockResolvedValue({ repo_id: "repo-a-new" });

    let emitSse: ((ev: IngestionProgressEvent) => void) | null = null;
    mockedApi.subscribeRepoProgress.mockImplementation((_repoId, onEvent) => {
      emitSse = onEvent;
      return vi.fn();
    });

    render(<App />);
    await waitFor(() => expect(document.querySelector(".gw-recent button")).toBeTruthy());
    fireEvent.click(document.querySelector(".gw-recent button")!);
    await waitFor(() => expect(screen.getByText("bbb second commit")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    const urlInput = screen.getByLabelText(/GitHub repository URL/i);
    fireEvent.change(urlInput, { target: { value: "https://github.com/org/broken" } });
    fireEvent.click(screen.getByRole("button", { name: /Analyze Repo/i }));

    await waitFor(() => expect(mockedApi.subscribeRepoProgress).toHaveBeenCalled());
    act(() => {
      emitSse?.({
        repo_id: "repo-a-new",
        stage: "error",
        percent: 0,
        detail: "Repository exceeded 50 MB cap",
        error_code: "repo_too_large",
      });
    });

    expect(await screen.findByRole("alert")).toHaveTextContent(/Repository exceeded 50 MB cap/i);

    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    const switcher = screen.getByLabelText(/recent repositories/i);
    fireEvent.change(switcher, { target: { value: "repo-b" } });

    await waitFor(() => expect(screen.getByText("bbb second commit")).toBeInTheDocument());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("ignores stale explainCommit resolution when user selects a newer commit", async () => {
    const repo = makeRepo("repo-1", "demo", "ready");
    mockedApi.listRepos.mockResolvedValue([repo]);
    mockedApi.getRepo.mockResolvedValue(repo);
    mockedApi.listCommits.mockResolvedValue(makeCommits("ccc"));

    mockedApi.getCommitDetail.mockImplementation(async (_repoId, sha) =>
      makeCommitDetail(sha, `Subject for ${sha}`),
    );

    let resolveFirst!: (val: ExplanationResult) => void;
    let resolveSecond!: (val: ExplanationResult) => void;
    mockedApi.explainCommit.mockImplementation((_repoId, sha) => {
      if (sha === "ccc222222") {
        return new Promise((res) => {
          resolveFirst = res;
        });
      }
      return new Promise((res) => {
        resolveSecond = res;
      });
    });

    render(<App />);
    await waitFor(() => expect(document.querySelector(".gw-recent button")).toBeTruthy());
    fireEvent.click(document.querySelector(".gw-recent button")!);
    await waitFor(() => expect(screen.getByText("ccc second commit")).toBeInTheDocument());

    // Click commit 2 first (slow response), then commit 1 (fast response)
    fireEvent.click(screen.getByText("ccc second commit"));
    await waitFor(() => expect(mockedApi.explainCommit).toHaveBeenCalledWith("repo-1", "ccc222222", false, expect.anything()));

    fireEvent.click(screen.getByText("ccc first commit"));
    await waitFor(() => expect(mockedApi.explainCommit).toHaveBeenCalledWith("repo-1", "ccc111111", false, expect.anything()));

    act(() => {
      resolveSecond({
        mode: "llm",
        what_changed: "Fresh explanation for ccc111111",
        stated_why: null,
        stated_why_items: [],
        unanalyzed_parts: [],
        cited_files: [],
        cited_commits: ["ccc111111"],
        cached: false,
      });
    });

    expect(await screen.findByText("Fresh explanation for ccc111111")).toBeInTheDocument();

    // Now resolve the slower first request — it MUST NOT overwrite ccc111111's explanation
    act(() => {
      resolveFirst({
        mode: "llm",
        what_changed: "Stale explanation for ccc222222",
        stated_why: null,
        stated_why_items: [],
        unanalyzed_parts: [],
        cited_files: [],
        cited_commits: ["ccc222222"],
        cached: false,
      });
    });

    expect(screen.getByText("Fresh explanation for ccc111111")).toBeInTheDocument();
    expect(screen.queryByText("Stale explanation for ccc222222")).not.toBeInTheDocument();
  });

  test("resets Range Mode selection when switching repositories", async () => {
    const repo1 = makeRepo("repo-1", "alpha", "ready");
    const repo2 = makeRepo("repo-2", "beta", "ready");
    mockedApi.listRepos.mockResolvedValue([repo1, repo2]);
    mockedApi.getRepo.mockImplementation(async (id) => (id === "repo-1" ? repo1 : repo2));
    mockedApi.listCommits.mockImplementation(async (id) =>
      id === "repo-1" ? makeCommits("aaa") : makeCommits("bbb"),
    );
    mockedApi.getCommitDetail.mockImplementation(async (_id, sha) =>
      makeCommitDetail(sha, `Detail ${sha}`),
    );
    mockedApi.explainCommit.mockResolvedValue({
      mode: "template_fallback",
      what_changed: "Normal commit inspection",
      stated_why: null,
      stated_why_items: [],
      unanalyzed_parts: [],
      cited_files: [],
      cited_commits: [],
      cached: false,
    });

    render(<App />);
    await waitFor(() => expect(document.querySelector(".gw-recent button")).toBeTruthy());
    fireEvent.click(document.querySelector(".gw-recent button")!);
    await waitFor(() => expect(screen.getByText("aaa second commit")).toBeInTheDocument());

    // Enter Range Mode and pick commit A in repo-1
    fireEvent.click(screen.getByRole("button", { name: /range mode/i }));
    fireEvent.click(screen.getByText("aaa first commit"));
    expect(screen.getByText(/Commit A:/i)).toBeInTheDocument();

    // Switch to repo-2
    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    fireEvent.change(screen.getByLabelText(/recent repositories/i), {
      target: { value: "repo-2" },
    });
    await waitFor(() => expect(screen.getByText("bbb second commit")).toBeInTheDocument());

    // Range Mode banner should be gone; clicking commit in repo-2 must inspect it, NOT resolve cross-repo range
    expect(screen.queryByText(/Commit A:/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("bbb second commit"));
    await waitFor(() =>
      expect(mockedApi.getCommitDetail).toHaveBeenCalledWith(
        "repo-2",
        "bbb222222",
        expect.anything(),
      ),
    );
    expect(mockedApi.resolveCommitRange).not.toHaveBeenCalled();
  });

  test("keeps active repo intact on failed createRepo and ignores late createRepo after repo switch", async () => {
    const repo1 = makeRepo("repo-1", "alpha", "ready");
    const repo2 = makeRepo("repo-2", "beta", "ready");
    mockedApi.listRepos.mockResolvedValue([repo1, repo2]);
    mockedApi.getRepo.mockImplementation(async (id) => (id === "repo-1" ? repo1 : repo2));
    mockedApi.listCommits.mockImplementation(async (id) =>
      id === "repo-1" ? makeCommits("aaa") : makeCommits("bbb"),
    );

    // (a) Invalid URL fails createRepo while repo-1 is active -> repo-1 remains visible
    mockedApi.createRepo.mockRejectedValueOnce(new Error("Invalid GitHub URL"));

    render(<App />);
    await waitFor(() => expect(document.querySelector(".gw-recent button")).toBeTruthy());
    fireEvent.click(document.querySelector(".gw-recent button")!);
    await waitFor(() => expect(screen.getByText("aaa second commit")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    const urlInput = screen.getByLabelText(/GitHub repository URL/i);
    fireEvent.change(urlInput, { target: { value: "https://github.com/org/not-github" } });
    fireEvent.click(screen.getByRole("button", { name: /Analyze Repo/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/Invalid GitHub URL/i);
    expect(screen.getByText("aaa second commit")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    expect(screen.getByLabelText(/recent repositories/i)).toHaveValue("repo-1");

    // (b) Pending createRepo superseded by selectRepo(repo-2) must not hijack activeRepoId or subscribe SSE
    let resolvePendingCreate!: (val: { repo_id: string }) => void;
    mockedApi.createRepo.mockImplementationOnce(
      () =>
        new Promise((res) => {
          resolvePendingCreate = res;
        }),
    );

    fireEvent.change(screen.getByLabelText(/GitHub repository URL/i), { target: { value: "https://github.com/org/slow-repo" } });
    fireEvent.click(screen.getByRole("button", { name: /Analyze Repo/i }));
    await waitFor(() => expect(mockedApi.createRepo).toHaveBeenCalledTimes(2));

    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    fireEvent.change(screen.getByLabelText(/recent repositories/i), {
      target: { value: "repo-2" },
    });
    await waitFor(() => expect(screen.getByText("bbb second commit")).toBeInTheDocument());

    act(() => {
      resolvePendingCreate({ repo_id: "slow-repo-999" });
    });

    expect(mockedApi.subscribeRepoProgress).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    expect(screen.getByLabelText(/recent repositories/i)).toHaveValue("repo-2");
    expect(screen.getByText("bbb second commit")).toBeInTheDocument();
  });

  test("fetches dependencies once per granularity toggle and does not auto-retry on error", async () => {
    const repo = makeRepo("repo-1", "alpha", "ready");
    mockedApi.listRepos.mockResolvedValue([repo]);
    mockedApi.getRepo.mockResolvedValue(repo);
    mockedApi.listCommits.mockResolvedValue(makeCommits("aaa"));

    const signals: Array<AbortSignal | undefined> = [];
    mockedApi.getDependencies.mockImplementation(
      async (repoId, granularity = "submodule", signal) => {
        signals.push(signal);
        return makeDependencies(repoId, granularity);
      },
    );

    render(<App />);
    await waitFor(() => expect(document.querySelector(".gw-recent button")).toBeTruthy());
    fireEvent.click(document.querySelector(".gw-recent button")!);
    await waitFor(() => expect(screen.getByText("aaa second commit")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Dependency Map" }));
    await waitFor(() => expect(screen.getByText("repo-1-mod-a")).toBeInTheDocument());
    expect(mockedApi.getDependencies).toHaveBeenCalledTimes(1);
    expect(mockedApi.getDependencies).toHaveBeenLastCalledWith(
      "repo-1",
      "submodule",
      expect.anything(),
    );

    fireEvent.click(screen.getByRole("button", { name: /top-level/i }));
    await waitFor(() => expect(mockedApi.getDependencies).toHaveBeenCalledTimes(2));
    expect(mockedApi.getDependencies).toHaveBeenLastCalledWith(
      "repo-1",
      "top_level",
      expect.anything(),
    );
    expect(signals[1]?.aborted).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: /submodule/i }));
    await waitFor(() => expect(screen.getByText("repo-1-mod-a")).toBeInTheDocument());
    expect(mockedApi.getDependencies).toHaveBeenCalledTimes(2);
  });

  test("ignores stale explainModule resolutions across module and repo switches", async () => {
    const repo1 = makeRepo("repo-1", "alpha", "ready");
    const repo2 = makeRepo("repo-2", "beta", "ready");
    mockedApi.listRepos.mockResolvedValue([repo1, repo2]);
    mockedApi.getRepo.mockImplementation(async (id) => (id === "repo-1" ? repo1 : repo2));
    mockedApi.listCommits.mockImplementation(async (id) =>
      id === "repo-1" ? makeCommits("aaa") : makeCommits("bbb"),
    );
    mockedApi.getDependencies.mockImplementation(async (id, gran = "submodule") =>
      makeDependencies(id, gran),
    );

    let resolveModA!: (val: ExplanationResult) => void;
    let resolveModB!: (val: ExplanationResult) => void;
    mockedApi.explainModule.mockImplementation((_repoId, modId) => {
      if (modId === "repo-1-mod-a") {
        return new Promise((res) => {
          resolveModA = res;
        });
      }
      return new Promise((res) => {
        resolveModB = res;
      });
    });

    render(<App />);
    await waitFor(() => expect(document.querySelector(".gw-recent button")).toBeTruthy());
    fireEvent.click(document.querySelector(".gw-recent button")!);
    await waitFor(() => expect(screen.getByText("aaa second commit")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Dependency Map" }));
    await waitFor(() => expect(screen.getByText("repo-1-mod-a")).toBeInTheDocument());

    fireEvent.click(screen.getByText("repo-1-mod-a"));
    await waitFor(() =>
      expect(mockedApi.explainModule).toHaveBeenCalledWith(
        "repo-1",
        "repo-1-mod-a",
        "submodule",
        false,
        expect.anything(),
      ),
    );

    fireEvent.click(screen.getByText("repo-1-mod-b"));
    await waitFor(() =>
      expect(mockedApi.explainModule).toHaveBeenCalledWith(
        "repo-1",
        "repo-1-mod-b",
        "submodule",
        false,
        expect.anything(),
      ),
    );

    act(() => {
      resolveModB({
        mode: "llm",
        what_changed: "Fresh module B summary",
        stated_why: null,
        stated_why_items: [],
        unanalyzed_parts: [],
        cited_files: [],
        cited_commits: [],
        cached: false,
      });
    });
    expect(await screen.findByText("Fresh module B summary")).toBeInTheDocument();

    act(() => {
      resolveModA({
        mode: "llm",
        what_changed: "Stale module A summary",
        stated_why: null,
        stated_why_items: [],
        unanalyzed_parts: [],
        cited_files: [],
        cited_commits: [],
        cached: false,
      });
    });
    expect(screen.getByText("Fresh module B summary")).toBeInTheDocument();
    expect(screen.queryByText("Stale module A summary")).not.toBeInTheDocument();

    // Switch repos while explainModule is pending -> resets inspector & ignores late resolution
    let resolveSlowRepo1!: (val: ExplanationResult) => void;
    mockedApi.explainModule.mockImplementationOnce(
      () =>
        new Promise((res) => {
          resolveSlowRepo1 = res;
        }),
    );
    fireEvent.click(screen.getByText("repo-1-mod-a"));
    await waitFor(() => expect(mockedApi.explainModule).toHaveBeenCalledTimes(3));

    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    fireEvent.change(screen.getByLabelText(/recent repositories/i), {
      target: { value: "repo-2" },
    });
    await waitFor(() => expect(screen.getByText("repo-2-mod-a")).toBeInTheDocument());

    act(() => {
      resolveSlowRepo1({
        mode: "llm",
        what_changed: "Cross-repo stale module summary",
        stated_why: null,
        stated_why_items: [],
        unanalyzed_parts: [],
        cited_files: [],
        cited_commits: [],
        cached: false,
      });
    });
    expect(screen.queryByText("Cross-repo stale module summary")).not.toBeInTheDocument();
  });

  test("aborts active chat stream and resets chat messages when switching repositories", async () => {
    const repo1 = makeRepo("repo-1", "alpha", "ready");
    const repo2 = makeRepo("repo-2", "beta", "ready");
    mockedApi.listRepos.mockResolvedValue([repo1, repo2]);
    mockedApi.getRepo.mockImplementation(async (id) => (id === "repo-1" ? repo1 : repo2));
    mockedApi.listCommits.mockImplementation(async (id) =>
      id === "repo-1" ? makeCommits("aaa") : makeCommits("bbb"),
    );

    let capturedSignal: AbortSignal | undefined;
    mockedApi.streamChat.mockImplementation(
      (_repoId, _q, _scope, _hist, handlers, signal) => {
        capturedSignal = signal;
        handlers?.onMeta?.({ type: "meta", mode: "llm", evidence: [] });
        handlers?.onToken?.("Repo1 answer in progress");
        return new Promise<void>(() => {
          // keep open until aborted
        });
      },
    );

    render(<App />);
    await waitFor(() => expect(document.querySelector(".gw-recent button")).toBeTruthy());
    fireEvent.click(document.querySelector(".gw-recent button")!);
    await waitFor(() => expect(screen.getByText("aaa second commit")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /ask repo/i }));
    const input = screen.getByPlaceholderText(/ask a question/i);
    fireEvent.change(input, { target: { value: "What changed in repo 1?" } });
    fireEvent.submit(input.closest("form")!);

    await waitFor(() => expect(mockedApi.streamChat).toHaveBeenCalledTimes(1));
    expect(screen.getByText(/Repo1 answer in progress/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    fireEvent.change(screen.getByLabelText(/recent repositories/i), {
      target: { value: "repo-2" },
    });
    await waitFor(() => expect(screen.getByText("bbb second commit")).toBeInTheDocument());

    expect(capturedSignal?.aborted).toBe(true);
    expect(screen.queryByText("What changed in repo 1?")).not.toBeInTheDocument();
    expect(screen.queryByText(/Repo1 answer in progress/)).not.toBeInTheDocument();
  });

  test("renders CodeHealthPanel exactly once when switching to Code Health tab", async () => {
    const repo1 = makeRepo("repo-1", "alpha", "ready");
    mockedApi.listRepos.mockResolvedValue([repo1]);
    mockedApi.getRepo.mockResolvedValue(repo1);
    mockedApi.listCommits.mockResolvedValue(makeCommits("aaa"));

    const healthPayload: CodeHealthResponse = {
      repo_id: "repo-1",
      file_hotspots: [
        {
          path: "src/app.py",
          module_id: "src",
          commit_count: 5,
          additions: 50,
          deletions: 10,
          total_churn: 60,
          recent_30d_commits: 2,
          recent_90d_commits: 5,
          last_commit_at: "2026-01-02T00:00:00Z",
          on_default_branch: true,
        },
      ],
      module_hotspots: [
        {
          module_id: "src",
          module_name: "src",
          commit_count: 5,
          file_count: 1,
          additions: 50,
          deletions: 10,
          total_churn: 60,
          recent_30d_commits: 2,
          recent_90d_commits: 5,
          last_commit_at: "2026-01-02T00:00:00Z",
        },
      ],
      co_changes: [],
      module_ownership: [],
      single_owner_areas: [],
      metadata: {
        bulk_commit_file_limit: 30,
        excluded_bulk_commits: 0,
        min_co_change_support: 2,
        min_owner_commits: 5,
        single_owner_threshold: 0.8,
        head_commit_date: "2026-01-02T00:00:00Z",
        total_commits_analyzed: 5,
      },
    };
    mockedApi.getCodeHealth.mockResolvedValue(healthPayload);

    render(<App />);
    await waitFor(() => expect(document.querySelector(".gw-recent button")).toBeTruthy());
    fireEvent.click(document.querySelector(".gw-recent button")!);
    await waitFor(() => expect(screen.getByText("aaa second commit")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /Code Health/i }));
    await waitFor(() => expect(mockedApi.getCodeHealth).toHaveBeenCalledWith("repo-1", expect.any(AbortSignal)));
    await waitFor(() =>
      expect(screen.getAllByText(/Churn & Recency Hotspots/i)).toHaveLength(1),
    );
    expect(screen.getAllByLabelText("Hotspots")).toHaveLength(1);
    expect(screen.getAllByLabelText("Co-Change Coupling")).toHaveLength(1);
    expect(screen.getAllByLabelText("Module Ownership and Single-Owner Areas")).toHaveLength(1);
  });

  test("resets commitsLoading on aborted commit load and clears stale cross-filters on jumpToFile and author filter", async () => {
    const repoReady = makeRepo("repo-1", "alpha", "ready");
    const repoFailed = makeRepo("repo-2", "broken", "error");
    mockedApi.listRepos.mockResolvedValue([repoReady, repoFailed]);
    mockedApi.getRepo.mockImplementation(async (id) =>
      id === "repo-1" ? repoReady : repoFailed,
    );

    let callCount = 0;
    mockedApi.listCommits.mockImplementation(async (_repoId, _filters, signal) => {
      callCount += 1;
      if (callCount === 1) {
        return makeCommits("aaa");
      }
      if (callCount === 2) {
        return new Promise((_resolve, reject) => {
          signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        });
      }
      return makeCommits("aaa");
    });

    const healthPayload: CodeHealthResponse = {
      repo_id: "repo-1",
      file_hotspots: [
        {
          path: "src/app.ts",
          module_id: "src",
          commit_count: 2,
          additions: 10,
          deletions: 2,
          total_churn: 12,
          recent_30d_commits: 1,
          recent_90d_commits: 2,
          last_commit_at: "2026-01-02T00:00:00Z",
          on_default_branch: true,
        },
      ],
      module_hotspots: [],
      co_changes: [],
      module_ownership: [
        {
          module_id: "src",
          module_name: "src",
          total_commits: 2,
          total_lines_touched: 12,
          top_author_name: "Alice",
          top_author_email: "alice@example.com",
          top_author_commits: 2,
          top_author_share: 1.0,
          is_single_owner: true,
          label: "Single-Owner Area",
          last_commit_at: "2026-01-02T00:00:00Z",
          authors: [
            {
              author_email: "alice@example.com",
              author_name: "Alice",
              commits: 2,
              commit_share: 1.0,
              lines_touched: 12,
              last_commit_at: "2026-01-02T00:00:00Z",
            },
          ],
        },
      ],
      single_owner_areas: [],
      metadata: {
        bulk_commit_file_limit: 30,
        excluded_bulk_commits: 0,
        min_co_change_support: 2,
        min_owner_commits: 5,
        single_owner_threshold: 0.8,
        head_commit_date: "2026-01-02T00:00:00Z",
        total_commits_analyzed: 2,
      },
    };
    mockedApi.getCodeHealth.mockResolvedValue(healthPayload);

    render(<App />);
    await waitFor(() => expect(document.querySelector(".gw-recent button")).toBeTruthy());
    fireEvent.click(document.querySelector(".gw-recent button")!);
    await waitFor(() => expect(screen.getByText("aaa second commit")).toBeInTheDocument());

    // 1. Trigger a file filter, then jump to author filter -> file_path must be cleared
    fireEvent.click(screen.getByRole("button", { name: /Code Health/i }));
    await waitFor(() => expect(screen.getByText("src/app.ts")).toBeInTheDocument());
    fireEvent.click(screen.getByTitle("Jump to commit history for src/app.ts"));
    await waitFor(() => expect(mockedApi.listCommits).toHaveBeenCalledTimes(2));
    expect(mockedApi.listCommits).toHaveBeenLastCalledWith(
      "repo-1",
      { limit: 100, offset: 0, file_path: "src/app.ts" },
      expect.any(AbortSignal),
    );

    // 2. Abort in-flight listCommits by switching to a failed repo -> commitsLoading must reset
    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    fireEvent.change(screen.getByLabelText(/recent repositories/i), {
      target: { value: "repo-2" },
    });
    await waitFor(() =>
      expect(screen.getByText(/Repository ingestion failed — commit graph is unavailable/i)).toBeInTheDocument(),
    );
    expect(screen.queryByText(/Loading commit graph/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/No commits match the active filters/i)).not.toBeInTheDocument();

    // 3. Switch back to repo-1, jump to file then filter by author -> cross-filters reset cleanly
    fireEvent.click(screen.getByRole("button", { name: "Manage repositories" }));
    fireEvent.change(screen.getByLabelText(/recent repositories/i), {
      target: { value: "repo-1" },
    });
    await waitFor(() => expect(screen.getByText("aaa second commit")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText(/branch filter/i), { target: { value: "main" } });
    await waitFor(() =>
      expect(mockedApi.listCommits).toHaveBeenLastCalledWith(
        "repo-1",
        expect.objectContaining({ branch: "main" }),
        expect.any(AbortSignal),
      ),
    );

    fireEvent.click(screen.getByRole("button", { name: /Code Health/i }));
    await waitFor(() => expect(screen.getByText("src/app.ts")).toBeInTheDocument());
    fireEvent.click(screen.getByTitle("Jump to commit history for src/app.ts"));
    await waitFor(() =>
      expect(mockedApi.listCommits).toHaveBeenLastCalledWith(
        "repo-1",
        { limit: 100, offset: 0, file_path: "src/app.ts" },
        expect.any(AbortSignal),
      ),
    );

    fireEvent.click(screen.getByRole("button", { name: /Code Health/i }));
    await waitFor(() =>
      expect(screen.getByTitle("Filter Commit Graph by alice@example.com")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTitle("Filter Commit Graph by alice@example.com"));
    await waitFor(() =>
      expect(mockedApi.listCommits).toHaveBeenLastCalledWith(
        "repo-1",
        { limit: 100, offset: 0, author_email: "alice@example.com" },
        expect.any(AbortSignal),
      ),
    );
  });
});
