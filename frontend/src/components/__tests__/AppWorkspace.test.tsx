import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { App } from "../../App";
import * as api from "../../api/client";
import type {
  CommitDetail,
  CommitListResponse,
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

describe("App workspace state safety", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedApi.getLLMSettings.mockResolvedValue(makeSettings());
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
    await waitFor(() => expect(screen.getByText("bbb second commit")).toBeInTheDocument());

    const urlInput = screen.getByLabelText(/github repository url/i);
    fireEvent.change(urlInput, { target: { value: "https://github.com/org/broken" } });
    fireEvent.click(screen.getByRole("button", { name: /analyze repo/i }));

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
    await waitFor(() => expect(screen.getByText("aaa second commit")).toBeInTheDocument());

    // Enter Range Mode and pick commit A in repo-1
    fireEvent.click(screen.getByRole("button", { name: /range mode/i }));
    fireEvent.click(screen.getByText("aaa first commit"));
    expect(screen.getByText(/Commit A:/i)).toBeInTheDocument();

    // Switch to repo-2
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
    await waitFor(() => expect(screen.getByText("aaa second commit")).toBeInTheDocument());

    const urlInput = screen.getByLabelText(/github repository url/i);
    fireEvent.change(urlInput, { target: { value: "https://example.com/not-github" } });
    fireEvent.click(screen.getByRole("button", { name: /analyze repo/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/Invalid GitHub URL/i);
    expect(screen.getByText("aaa second commit")).toBeInTheDocument();
    expect(screen.getByLabelText(/recent repositories/i)).toHaveValue("repo-1");

    // (b) Pending createRepo superseded by selectRepo(repo-2) must not hijack activeRepoId or subscribe SSE
    let resolvePendingCreate!: (val: { repo_id: string }) => void;
    mockedApi.createRepo.mockImplementationOnce(
      () =>
        new Promise((res) => {
          resolvePendingCreate = res;
        }),
    );

    fireEvent.change(urlInput, { target: { value: "https://github.com/org/slow-repo" } });
    fireEvent.click(screen.getByRole("button", { name: /analyze repo/i }));
    await waitFor(() => expect(mockedApi.createRepo).toHaveBeenCalledTimes(2));

    fireEvent.change(screen.getByLabelText(/recent repositories/i), {
      target: { value: "repo-2" },
    });
    await waitFor(() => expect(screen.getByText("bbb second commit")).toBeInTheDocument());

    act(() => {
      resolvePendingCreate({ repo_id: "slow-repo-999" });
    });

    expect(mockedApi.subscribeRepoProgress).not.toHaveBeenCalled();
    expect(screen.getByLabelText(/recent repositories/i)).toHaveValue("repo-2");
    expect(screen.getByText("bbb second commit")).toBeInTheDocument();
  });
});
