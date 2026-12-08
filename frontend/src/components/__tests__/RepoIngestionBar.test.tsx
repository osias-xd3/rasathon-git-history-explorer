import { fireEvent, render, screen } from "@testing-library/react";
import { RepoIngestionBar } from "../RepoIngestionBar";
import type { LLMSettingsResponse, RepoSummary } from "../../types/explorer";

const BASE_SETTINGS: LLMSettingsResponse = {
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

const HEALTHY_REPO: RepoSummary = {
  id: "repo-b",
  url: "https://github.com/org/repo-b",
  owner: "org",
  name: "repo-b",
  default_branch: "main",
  requested_branch: null,
  bare_size_bytes: 1024 * 1024,
  status: "ready",
  limits_applied: [],
  created_at: "2026-01-01T00:00:00Z",
  stage: "ready",
  percent: 100,
  detail: "Repository analysis complete.",
  error_code: null,
  updated_at: "2026-01-01T00:00:00Z",
  commit_count: 10,
  branch_count: 2,
  branches: [{ name: "main", head_sha: "abc1234", is_default: true }],
};

describe("RepoIngestionBar", () => {
  test("disables 250 MB override checkbox with clear indicator when global setting is enabled", () => {
    render(
      <RepoIngestionBar
        repos={[HEALTHY_REPO]}
        activeRepo={HEALTHY_REPO}
        activeRepoId={HEALTHY_REPO.id}
        progress={null}
        llmSettings={{ ...BASE_SETTINGS, allow_oversized_repos: true }}
        submitting={false}
        error={null}
        onIngest={vi.fn()}
        onSelectRepo={vi.fn()}
        onDeleteRepo={vi.fn()}
      />,
    );

    const checkbox = screen.getByRole("checkbox", { name: /250 mb override/i });
    expect(checkbox).toBeChecked();
    expect(checkbox).toBeDisabled();
    expect(screen.getByText(/enabled in settings/i)).toBeInTheDocument();
  });

  test("ignores progress events from a different repo_id", () => {
    render(
      <RepoIngestionBar
        repos={[HEALTHY_REPO]}
        activeRepo={HEALTHY_REPO}
        activeRepoId={HEALTHY_REPO.id}
        progress={{
          repo_id: "repo-a",
          stage: "error",
          percent: 0,
          detail: "Repo A clone failed",
          error_code: "clone_failed",
        }}
        llmSettings={BASE_SETTINGS}
        submitting={false}
        error={null}
        onIngest={vi.fn()}
        onSelectRepo={vi.fn()}
        onDeleteRepo={vi.fn()}
      />,
    );

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByText(/Repo A clone failed/i)).not.toBeInTheDocument();
  });

  test("allows submitting non-HTTP malformed URLs like git@github.com:a/b.git to backend validation", () => {
    const onIngest = vi.fn().mockResolvedValue(undefined);
    render(
      <RepoIngestionBar
        repos={[HEALTHY_REPO]}
        activeRepo={HEALTHY_REPO}
        activeRepoId={HEALTHY_REPO.id}
        progress={null}
        llmSettings={BASE_SETTINGS}
        submitting={false}
        error={null}
        onIngest={onIngest}
        onSelectRepo={vi.fn()}
        onDeleteRepo={vi.fn()}
      />,
    );

    const input = screen.getByLabelText(/github repository url/i);
    expect(input).toHaveAttribute("type", "text");
    expect(input).toHaveAttribute("inputmode", "url");

    fireEvent.change(input, { target: { value: "git@github.com:a/b.git" } });
    fireEvent.submit(input.closest("form")!);
    expect(onIngest).toHaveBeenCalledWith("git@github.com:a/b.git", false);
  });
});
