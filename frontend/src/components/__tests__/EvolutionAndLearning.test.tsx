import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import * as api from "../../api/client";
import { App } from "../../App";
import { EvolutionStudioPanel } from "../EvolutionStudioPanel";
import { LearningPathPanel } from "../LearningPathPanel";
import type {
  BranchComparisonResponse,
  BranchInfo,
  CodeHealthResponse,
  CommitListResponse,
  DependencyGraphResponse,
  FileTimelineResponse,
  LLMSettingsResponse,
  LearningPathResponse,
  ModuleEvolutionResponse,
  ModuleInfo,
  RepoSummary,
} from "../../types/explorer";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>(
    "../../api/client",
  );
  return {
    ...actual,
    listRepos: vi.fn(),
    getRepo: vi.fn(),
    listCommits: vi.fn(),
    getDependencies: vi.fn(),
    getCodeHealth: vi.fn(),
    getLLMSettings: vi.fn(),
    compareBranches: vi.fn(),
    getModuleEvolution: vi.fn(),
    getFileTimeline: vi.fn(),
    getLearningPath: vi.fn(),
  };
});

const mockedApi = vi.mocked(api);

const BRANCHES: BranchInfo[] = [
  { name: "main", head_sha: "aaaa111111111111", is_default: true },
  { name: "feat/unmerged", head_sha: "bbbb222222222222", is_default: false },
];

const MODULES: ModuleInfo[] = [
  {
    id: "src/app",
    granularity: "submodule",
    name: "app",
    parsing_mode: "ast",
    parser_engine: "stdlib-ast",
    file_count: 1,
  },
  {
    id: "src/core",
    granularity: "submodule",
    name: "core",
    parsing_mode: "ast",
    parser_engine: "stdlib-ast",
    file_count: 1,
  },
];

function makeBranchComparison(): BranchComparisonResponse {
  return {
    repo_id: "repo-1",
    base_branch: "main",
    target_branch: "feat/unmerged",
    base_sha: "aaaa111111111111",
    target_sha: "bbbb222222222222",
    merge_base: "0000111122223333",
    ahead_count: 2,
    behind_count: 1,
    ahead_commits: [
      {
        sha: "bbbb222222222222",
        parents: ["0000111122223333"],
        author_name: "Bob",
        author_email: "bob@example.com",
        author_date: "2026-05-03T10:00:00Z",
        committer_date: "2026-05-03T10:00:00Z",
        subject: "feat: add new feature",
        merged_branch_hint: null,
        row_index: 0,
        lane_index: 1,
        color_index: 1,
        file_count: 1,
        branches: ["feat/unmerged"],
      },
    ],
    behind_commits: [
      {
        sha: "aaaa111111111111",
        parents: ["0000111122223333"],
        author_name: "Alice",
        author_email: "alice@example.com",
        author_date: "2026-05-04T10:00:00Z",
        committer_date: "2026-05-04T10:00:00Z",
        subject: "fix: hotfix on main",
        merged_branch_hint: null,
        row_index: 1,
        lane_index: 0,
        color_index: 0,
        file_count: 1,
        branches: ["main"],
      },
    ],
    diff_files: [
      {
        path: "src/renamed_new.py",
        old_path: "src/old_name.py",
        status: "R",
        additions: 12,
        deletions: 3,
        module_id: "src/core",
      },
    ],
    diff_stats: { files_changed: 1, additions: 12, deletions: 3 },
    touched_modules: [
      {
        module_id: "src/core",
        module_name: "core",
        file_count: 1,
        additions: 12,
        deletions: 3,
      },
    ],
  };
}

function makeFileTimeline(): FileTimelineResponse {
  return {
    repo_id: "repo-1",
    file_path: "src/renamed_new.py",
    module_id: "src/core",
    first_introduced: {
      sha: "1111aaaabbbbcccc",
      subject: "feat: create old_name",
      author_name: "Alice",
      author_email: "alice@example.com",
      author_date: "2026-05-01T10:00:00Z",
      path: "src/old_name.py",
      old_path: "src/old_name.py",
      current_path: "src/renamed_new.py",
    },
    rename_history: [
      {
        sha: "2222ddddeeeeffff",
        author_date: "2026-05-02T10:00:00Z",
        subject: "refactor: rename old_name to renamed_new",
        old_path: "src/old_name.py",
        new_path: "src/renamed_new.py",
      },
    ],
    contributors: [
      {
        author_name: "Alice",
        author_email: "alice@example.com",
        commits: 2,
        additions: 20,
        deletions: 4,
        lines_touched: 24,
      },
    ],
    summary: {
      total_commits: 2,
      total_additions: 20,
      total_deletions: 4,
      total_churn: 24,
      rename_count: 1,
    },
    timeline: [
      {
        sha: "1111aaaabbbbcccc",
        parents: [],
        author_name: "Alice",
        author_email: "alice@example.com",
        author_date: "2026-05-01T10:00:00Z",
        committer_date: "2026-05-01T10:00:00Z",
        subject: "feat: create old_name",
        path: "src/old_name.py",
        old_path: null,
        status: "A",
        additions: 15,
        deletions: 0,
        total_churn: 15,
      },
      {
        sha: "2222ddddeeeeffff",
        parents: ["1111aaaabbbbcccc"],
        author_name: "Alice",
        author_email: "alice@example.com",
        author_date: "2026-05-02T10:00:00Z",
        committer_date: "2026-05-02T10:00:00Z",
        subject: "refactor: rename old_name to renamed_new",
        path: "src/renamed_new.py",
        old_path: "src/old_name.py",
        status: "R",
        additions: 5,
        deletions: 4,
        total_churn: 9,
      },
    ],
  };
}

function makeModuleEvolution(): ModuleEvolutionResponse {
  return {
    repo_id: "repo-1",
    module_id: "src/app",
    module_name: "app",
    granularity: "submodule",
    file_count: 1,
    current_files: ["src/app/main.py"],
    summary: {
      total_commits: 1,
      total_additions: 18,
      total_deletions: 2,
      total_churn: 20,
      first_commit_at: "2026-05-01T10:00:00Z",
      last_commit_at: "2026-05-01T10:00:00Z",
    },
    contributors: [
      {
        author_name: "Alice",
        author_email: "alice@example.com",
        commits: 1,
        lines_touched: 20,
      },
    ],
    timeline: [
      {
        sha: "3333aaaabbbbcccc",
        subject: "feat: wire entrypoint",
        author_name: "Alice",
        author_email: "alice@example.com",
        author_date: "2026-05-01T10:00:00Z",
        committer_date: "2026-05-01T10:00:00Z",
        branches: ["main"],
        additions: 18,
        deletions: 2,
        total_churn: 20,
        files: [
          {
            path: "src/app/main.py",
            old_path: null,
            status: "A",
            additions: 18,
            deletions: 2,
          },
        ],
      },
    ],
  };
}

function makeLearningPath(
  order: "entrypoint_first" | "bottom_up",
  granularity: "submodule" | "top_level" = "submodule",
): LearningPathResponse {
  if (order === "entrypoint_first") {
    return {
      repo_id: "repo-1",
      granularity,
      order,
      steps: [
        {
          step_index: 1,
          module_id: "src/app",
          module_name: "app",
          granularity,
          order_mode: order,
          rationale: "Detected entrypoint (src/app/main.py). Imports src/core.",
          is_entrypoint: true,
          entrypoint_files: ["src/app/main.py"],
          file_count: 1,
          primary_owner: {
            author_name: "Alice",
            author_email: "alice@example.com",
            commits: 4,
            commit_share: 0.8,
          },
          milestone_commits: [
            {
              sha: "1111aaaabbbbcccc",
              subject: "feat: bootstrap app",
              author_name: "Alice",
              author_date: "2026-05-01T10:00:00Z",
            },
          ],
          depends_on: ["src/core"],
          depended_by: [],
        },
        {
          step_index: 2,
          module_id: "src/utils",
          module_name: "utils",
          granularity,
          order_mode: order,
          rationale: "Foundational leaf module with zero internal dependencies.",
          is_entrypoint: false,
          entrypoint_files: [],
          file_count: 1,
          primary_owner: null,
          milestone_commits: [],
          depends_on: [],
          depended_by: ["src/core"],
        },
      ],
    };
  }

  return {
    repo_id: "repo-1",
    granularity,
    order,
    steps: [
      {
        step_index: 1,
        module_id: "src/utils",
        module_name: "utils",
        granularity,
        order_mode: order,
        rationale: "Foundational leaf module with zero internal dependencies.",
        is_entrypoint: false,
        entrypoint_files: [],
        file_count: 1,
        primary_owner: {
          author_name: "Bob",
          author_email: "bob@example.com",
          commits: 3,
          commit_share: 1.0,
        },
        milestone_commits: [],
        depends_on: [],
        depended_by: ["src/core"],
      },
      {
        step_index: 2,
        module_id: "src/app",
        module_name: "app",
        granularity,
        order_mode: order,
        rationale: "Detected entrypoint (src/app/main.py).",
        is_entrypoint: true,
        entrypoint_files: ["src/app/main.py"],
        file_count: 1,
        primary_owner: null,
        milestone_commits: [],
        depends_on: ["src/core"],
        depended_by: [],
      },
    ],
  };
}

describe("EvolutionStudioPanel & LearningPathPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders branch comparison, triggers Explain Branch Diff, and traces file rename timeline", async () => {
    mockedApi.compareBranches.mockResolvedValue(makeBranchComparison());
    mockedApi.getModuleEvolution.mockResolvedValue(makeModuleEvolution());
    mockedApi.getFileTimeline.mockResolvedValue(makeFileTimeline());

    const onSelectCommit = vi.fn();
    const onExplainBranchDiff = vi.fn();
    const onAskChatbot = vi.fn();

    render(
      <EvolutionStudioPanel
        repoId="repo-1"
        branches={BRANCHES}
        modules={MODULES}
        knownFiles={["src/renamed_new.py", "src/app/main.py"]}
        onSelectCommit={onSelectCommit}
        onExplainBranchDiff={onExplainBranchDiff}
        onAskChatbot={onAskChatbot}
      />,
    );

    await waitFor(() =>
      expect(mockedApi.compareBranches).toHaveBeenCalledWith(
        "repo-1",
        "main",
        "feat/unmerged",
        expect.any(AbortSignal),
      ),
    );

    expect(screen.getByText("0000111")).toBeInTheDocument();
    expect(screen.getByText("+2 ahead")).toBeInTheDocument();
    expect(screen.getByText("-1 behind")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Explain Branch Diff/i }));
    expect(onExplainBranchDiff).toHaveBeenCalledWith(
      "aaaa111111111111",
      "bbbb222222222222",
    );

    // Clicking a renamed diff file opens File Provenance & Timeline directly
    fireEvent.click(
      screen.getByRole("button", { name: /src\/old_name\.py → src\/renamed_new\.py/i }),
    );

    await waitFor(() =>
      expect(mockedApi.getFileTimeline).toHaveBeenCalledWith(
        "repo-1",
        "src/renamed_new.py",
        expect.any(AbortSignal),
      ),
    );

    expect(screen.getByText(/First Introduced/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Originally: src\/old_name\.py → src\/renamed_new\.py/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/Rename Trail \(1\)/i)).toBeInTheDocument();

    // Scrubber controls move between revisions
    expect(screen.getByText(/Revision 2 of 2/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Previous revision/i }));
    expect(screen.getByText(/Revision 1 of 2/i)).toBeInTheDocument();

    // Ask Chatbot about file
    fireEvent.click(screen.getByRole("button", { name: /Ask Chatbot about file/i }));
    expect(onAskChatbot).toHaveBeenCalledWith({
      type: "file",
      path: "src/renamed_new.py",
      label: "src/renamed_new.py",
    });

    // Switch to Module Evolution sub-tab
    fireEvent.click(screen.getByRole("tab", { name: /Module Evolution/i }));
    await waitFor(() =>
      expect(mockedApi.getModuleEvolution).toHaveBeenCalledWith(
        "repo-1",
        "src/app",
        "submodule",
        expect.any(AbortSignal),
      ),
    );
    expect(screen.getByText("feat: wire entrypoint")).toBeInTheDocument();
  });

  it("toggles Entrypoint-First vs Bottom-Up and Submodule vs Top-Level in LearningPathPanel", async () => {
    mockedApi.getLearningPath.mockImplementation(
      async (_repoId, order = "entrypoint_first", granularity = "submodule") =>
        makeLearningPath(order, granularity),
    );

    const onOpenInMap = vi.fn();
    const onSelectCommit = vi.fn();
    const onAskChatbot = vi.fn();

    render(
      <LearningPathPanel
        repoId="repo-1"
        onOpenInMap={onOpenInMap}
        onSelectCommit={onSelectCommit}
        onAskChatbot={onAskChatbot}
      />,
    );

    await waitFor(() =>
      expect(mockedApi.getLearningPath).toHaveBeenCalledWith(
        "repo-1",
        "entrypoint_first",
        "submodule",
        expect.any(AbortSignal),
      ),
    );

    const steps = screen.getAllByRole("listitem");
    expect(steps[0]).toHaveTextContent("src/app");
    expect(steps[0]).toHaveTextContent("Entrypoint");
    expect(steps[0]).toHaveTextContent("src/app/main.py");
    expect(steps[0]).toHaveTextContent("Owner: Alice (80%)");

    fireEvent.click(screen.getAllByRole("button", { name: /Open in Map/i })[0]);
    expect(onOpenInMap).toHaveBeenCalledWith("src/app", "submodule");

    fireEvent.click(screen.getAllByRole("button", { name: /Ask Chatbot/i })[0]);
    expect(onAskChatbot).toHaveBeenCalledWith({
      type: "module",
      moduleId: "src/app",
      granularity: "submodule",
      label: "src/app",
    });

    // Toggle to Bottom-Up
    fireEvent.click(screen.getByRole("button", { name: "Bottom-Up" }));
    await waitFor(() =>
      expect(mockedApi.getLearningPath).toHaveBeenCalledWith(
        "repo-1",
        "bottom_up",
        "submodule",
        expect.any(AbortSignal),
      ),
    );
    await waitFor(() => {
      const updatedSteps = screen.getAllByRole("listitem");
      expect(updatedSteps[0]).toHaveTextContent("src/utils");
    });

    // Toggle to Top-Level
    fireEvent.click(screen.getByRole("button", { name: "Top-Level" }));
    await waitFor(() =>
      expect(mockedApi.getLearningPath).toHaveBeenCalledWith(
        "repo-1",
        "bottom_up",
        "top_level",
        expect.any(AbortSignal),
      ),
    );
  });

  it("renders Evolution and Learning Path panels once in main pane and jumps from Health Timeline button", async () => {
    const repo: RepoSummary = {
      id: "repo-1",
      url: "https://github.com/org/demo",
      owner: "org",
      name: "demo",
      default_branch: "main",
      requested_branch: null,
      bare_size_bytes: 2048,
      status: "ready",
      limits_applied: [],
      created_at: "2026-05-01T00:00:00Z",
      stage: "ready",
      percent: 100,
      detail: "Repository analysis complete.",
      error_code: null,
      updated_at: "2026-05-01T00:00:00Z",
      commit_count: 1,
      branch_count: 2,
      branches: BRANCHES,
    };
    const settings: LLMSettingsResponse = {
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
    };
    const commits: CommitListResponse = {
      total: 1,
      limit: 100,
      offset: 0,
      branches: BRANCHES,
      authors: [
        { author_name: "Alice", author_email: "alice@example.com", commit_count: 1 },
      ],
      items: [
        {
          sha: "aaaa111111111111",
          parents: [],
          author_name: "Alice",
          author_email: "alice@example.com",
          author_date: "2026-05-01T00:00:00Z",
          committer_date: "2026-05-01T00:00:00Z",
          subject: "initial commit",
          merged_branch_hint: null,
          row_index: 0,
          lane_index: 0,
          color_index: 0,
          file_count: 1,
          branches: ["main"],
        },
      ],
    };
    const deps: DependencyGraphResponse = {
      repo_id: "repo-1",
      granularity: "submodule",
      modules: MODULES,
      module_files: [
        {
          module_id: "src/app",
          granularity: "submodule",
          path: "src/app/main.py",
          language: "python",
          parser_engine: "stdlib-ast",
          symbols: ["main"],
        },
      ],
      dependencies: [],
    };
    const health: CodeHealthResponse = {
      repo_id: "repo-1",
      file_hotspots: [
        {
          path: "src/renamed_new.py",
          module_id: "src/core",
          commit_count: 4,
          additions: 20,
          deletions: 4,
          total_churn: 24,
          recent_30d_commits: 2,
          recent_90d_commits: 4,
          last_commit_at: "2026-05-02T10:00:00Z",
          on_default_branch: true,
        },
      ],
      module_hotspots: [],
      co_changes: [],
      module_ownership: [],
      single_owner_areas: [],
      metadata: {
        bulk_commit_file_limit: 30,
        excluded_bulk_commits: 0,
        min_co_change_support: 2,
        min_owner_commits: 5,
        single_owner_threshold: 0.8,
        head_commit_date: "2026-05-02T10:00:00Z",
        total_commits_analyzed: 4,
      },
    };

    mockedApi.getLLMSettings.mockResolvedValue(settings);
    mockedApi.listRepos.mockResolvedValue([repo]);
    mockedApi.getRepo.mockResolvedValue(repo);
    mockedApi.listCommits.mockResolvedValue(commits);
    mockedApi.getDependencies.mockResolvedValue(deps);
    mockedApi.getCodeHealth.mockResolvedValue(health);
    mockedApi.compareBranches.mockResolvedValue(makeBranchComparison());
    mockedApi.getFileTimeline.mockResolvedValue(makeFileTimeline());
    mockedApi.getLearningPath.mockResolvedValue(makeLearningPath("entrypoint_first"));

    render(<App />);
    await waitFor(() => expect(document.querySelector(".gw-recent button")).toBeTruthy());
    fireEvent.click(document.querySelector(".gw-recent button")!);
    await waitFor(() =>
      expect(screen.getByText("initial commit")).toBeInTheDocument(),
    );

    // Jump from Code Health -> Open File Timeline
    fireEvent.click(screen.getByRole("button", { name: /Code Health/i }));
    await waitFor(() =>
      expect(
        screen.getByRole("button", {
          name: "Open File Timeline for src/renamed_new.py",
        }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(
      screen.getByRole("button", {
        name: "Open File Timeline for src/renamed_new.py",
      }),
    );

    await waitFor(() =>
      expect(screen.getAllByLabelText("Evolution Studio views")).toHaveLength(1),
    );
    expect(mockedApi.getFileTimeline).toHaveBeenCalledWith(
      "repo-1",
      "src/renamed_new.py",
      expect.any(AbortSignal),
    );

    // Switch to Learning Path tab -> renders once while CommitInspector stays in right aside
    fireEvent.click(screen.getByRole("button", { name: /Learning Path/i }));
    await waitFor(() =>
      expect(screen.getAllByLabelText("Learning path steps")).toHaveLength(1),
    );
    expect(screen.getAllByRole("heading", { name: /Learning Path/i }).length).toBeGreaterThan(0);
  });

  it("fetches top_level modules when toggling Module Evolution granularity and resets to submodule from touched_modules chips", async () => {
    mockedApi.compareBranches.mockResolvedValue(makeBranchComparison());
    mockedApi.getDependencies.mockResolvedValue({
      repo_id: "repo-1",
      granularity: "top_level",
      modules: [
        {
          id: "src",
          granularity: "top_level",
          name: "src",
          parsing_mode: "ast",
          parser_engine: "stdlib-ast",
          file_count: 2,
        },
      ],
      module_files: [
        {
          module_id: "src",
          granularity: "top_level",
          path: "src/app/main.py",
          language: "python",
          parser_engine: "stdlib-ast",
          symbols: ["main"],
        },
      ],
      dependencies: [],
    });
    mockedApi.getModuleEvolution.mockImplementation(
      async (_repoId, moduleId, granularity = "submodule") => ({
        ...makeModuleEvolution(),
        module_id: moduleId,
        module_name: moduleId,
        granularity,
      }),
    );

    render(
      <EvolutionStudioPanel
        repoId="repo-1"
        branches={BRANCHES}
        modules={MODULES}
        knownFiles={["src/app/main.py"]}
        onSelectCommit={vi.fn()}
        onExplainBranchDiff={vi.fn()}
        onAskChatbot={vi.fn()}
      />,
    );

    await waitFor(() =>
      expect(mockedApi.compareBranches).toHaveBeenCalledTimes(1),
    );

    // Switch to Module Evolution -> loads submodule src/app
    fireEvent.click(screen.getByRole("tab", { name: /Module Evolution/i }));
    await waitFor(() =>
      expect(mockedApi.getModuleEvolution).toHaveBeenCalledWith(
        "repo-1",
        "src/app",
        "submodule",
        expect.any(AbortSignal),
      ),
    );

    // Toggle to Top-Level -> must fetch top_level modules and query "src", NEVER "src/app"
    fireEvent.click(screen.getByRole("button", { name: "Top-Level" }));
    await waitFor(() =>
      expect(mockedApi.getDependencies).toHaveBeenCalledWith(
        "repo-1",
        "top_level",
        expect.any(AbortSignal),
      ),
    );
    await waitFor(() =>
      expect(mockedApi.getModuleEvolution).toHaveBeenCalledWith(
        "repo-1",
        "src",
        "top_level",
        expect.any(AbortSignal),
      ),
    );
    expect(mockedApi.getModuleEvolution).not.toHaveBeenCalledWith(
      "repo-1",
      "src/app",
      "top_level",
      expect.anything(),
    );

    // Return to Branch Comparison and click a touched_modules chip ("src/core") -> resets to submodule
    fireEvent.click(screen.getByRole("tab", { name: /Branch Comparison/i }));
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /src\/core/i }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: /src\/core/i }));

    await waitFor(() =>
      expect(mockedApi.getModuleEvolution).toHaveBeenCalledWith(
        "repo-1",
        "src/core",
        "submodule",
        expect.any(AbortSignal),
      ),
    );
  });

  it("preserves clicked touched_modules selection while module list loads and clears loading spinner when aborting granularity toggle", async () => {
    mockedApi.compareBranches.mockResolvedValue(makeBranchComparison());

    let resolveSubDeps!: (val: DependencyGraphResponse) => void;
    let resolveTopDeps!: (val: DependencyGraphResponse) => void;
    mockedApi.getDependencies.mockImplementation((_repoId, gran = "submodule") => {
      if (gran === "submodule") {
        return new Promise((res) => {
          resolveSubDeps = res;
        });
      }
      return new Promise((res) => {
        resolveTopDeps = res;
      });
    });

    let rejectOrNeverSubEvo: (() => void) | null = null;
    mockedApi.getModuleEvolution.mockImplementation(
      (_repoId, moduleId, granularity = "submodule", signal) => {
        if (granularity === "submodule" && moduleId === "src/core") {
          return new Promise((_res, rej) => {
            rejectOrNeverSubEvo = () => rej(new DOMException("Aborted", "AbortError"));
            signal?.addEventListener("abort", () => {
              rej(new DOMException("Aborted", "AbortError"));
            });
          });
        }
        return Promise.resolve({
          ...makeModuleEvolution(),
          module_id: moduleId,
          module_name: moduleId,
          granularity,
        });
      },
    );

    render(
      <EvolutionStudioPanel
        repoId="repo-1"
        branches={BRANCHES}
        modules={[]}
        knownFiles={["src/app/main.py"]}
        onSelectCommit={vi.fn()}
        onExplainBranchDiff={vi.fn()}
        onAskChatbot={vi.fn()}
      />,
    );

    await waitFor(() =>
      expect(screen.getByRole("button", { name: /src\/core/i })).toBeInTheDocument(),
    );

    // Click touched module chip "src/core" BEFORE submodule list resolves (modules prop is empty)
    fireEvent.click(screen.getByRole("button", { name: /src\/core/i }));
    await waitFor(() =>
      expect(mockedApi.getDependencies).toHaveBeenCalledWith(
        "repo-1",
        "submodule",
        expect.any(AbortSignal),
      ),
    );

    act(() => {
      resolveSubDeps({
        repo_id: "repo-1",
        granularity: "submodule",
        modules: MODULES,
        module_files: [],
        dependencies: [],
      });
    });

    // Must preserve clicked "src/core" rather than falling back to filteredModules[0] ("src/app")
    await waitFor(() =>
      expect(mockedApi.getModuleEvolution).toHaveBeenCalledWith(
        "repo-1",
        "src/core",
        "submodule",
        expect.any(AbortSignal),
      ),
    );
    expect(mockedApi.getModuleEvolution).not.toHaveBeenCalledWith(
      "repo-1",
      "src/app",
      "submodule",
      expect.anything(),
    );
    expect(screen.getByText(/Loading module evolution timeline/i)).toBeInTheDocument();

    // Toggle to Top-Level while getModuleEvolution is in flight, and top_level returns []
    fireEvent.click(screen.getByRole("button", { name: "Top-Level" }));
    expect(
      screen.queryByText(/Loading module evolution timeline/i),
    ).not.toBeInTheDocument();

    act(() => {
      resolveTopDeps({
        repo_id: "repo-1",
        granularity: "top_level",
        modules: [],
        module_files: [],
        dependencies: [],
      });
    });

    await waitFor(() =>
      expect(screen.getByText(/No modules indexed yet for this repository/i)).toBeInTheDocument(),
    );
    expect(
      screen.queryByText(/Loading module evolution timeline/i),
    ).not.toBeInTheDocument();
    void rejectOrNeverSubEvo;
  });
});
