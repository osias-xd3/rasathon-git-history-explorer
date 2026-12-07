import { fireEvent, render, screen } from "@testing-library/react";
import { CodeHealthPanel } from "../CodeHealthPanel";
import type { CodeHealthResponse } from "../../types/explorer";

function makeHealth(): CodeHealthResponse {
  return {
    repo_id: "demo-1",
    file_hotspots: [
      {
        path: "src/auth/login.py",
        module_id: "src/auth",
        commit_count: 8,
        additions: 120,
        deletions: 35,
        total_churn: 155,
        recent_30d_commits: 3,
        recent_90d_commits: 6,
        last_commit_at: "2026-05-30T10:00:00Z",
        on_default_branch: true,
      },
      {
        path: "src/billing/invoice.py",
        module_id: "src/billing",
        commit_count: 3,
        additions: 40,
        deletions: 10,
        total_churn: 50,
        recent_30d_commits: 1,
        recent_90d_commits: 3,
        last_commit_at: "2026-05-20T10:00:00Z",
        on_default_branch: true,
      },
    ],
    module_hotspots: [
      {
        module_id: "src/auth",
        module_name: "auth",
        commit_count: 8,
        file_count: 2,
        additions: 150,
        deletions: 40,
        total_churn: 190,
        recent_30d_commits: 3,
        recent_90d_commits: 6,
        last_commit_at: "2026-05-30T10:00:00Z",
      },
    ],
    co_changes: [
      {
        file_a: "src/auth/login.py",
        file_b: "src/auth/tokens.py",
        module_a: "src/auth",
        module_b: "src/auth",
        support: 4,
        confidence: 0.8,
        jaccard: 0.6667,
        commits_a: 8,
        commits_b: 5,
      },
      {
        file_a: "src/billing/invoice.py",
        file_b: "src/billing/tax.py",
        module_a: "src/billing",
        module_b: "src/billing",
        support: 2,
        confidence: 0.6667,
        jaccard: 0.5,
        commits_a: 3,
        commits_b: 3,
      },
    ],
    module_ownership: [
      {
        module_id: "src/auth",
        module_name: "auth",
        total_commits: 8,
        total_lines_touched: 190,
        top_author_name: "Silo Owner",
        top_author_email: "silo@example.com",
        top_author_commits: 7,
        top_author_share: 0.875,
        is_single_owner: true,
        label: "Single-Owner Area",
        last_commit_at: "2026-05-30T10:00:00Z",
        authors: [
          {
            author_email: "silo@example.com",
            author_name: "Silo Owner",
            commits: 7,
            commit_share: 0.875,
            lines_touched: 170,
            last_commit_at: "2026-05-30T10:00:00Z",
          },
          {
            author_email: "reviewer@example.com",
            author_name: "Reviewer",
            commits: 1,
            commit_share: 0.125,
            lines_touched: 20,
            last_commit_at: "2026-05-10T10:00:00Z",
          },
        ],
      },
      {
        module_id: "src/billing",
        module_name: "billing",
        total_commits: 6,
        total_lines_touched: 90,
        top_author_name: "Alice",
        top_author_email: "alice@example.com",
        top_author_commits: 3,
        top_author_share: 0.5,
        is_single_owner: false,
        label: null,
        last_commit_at: "2026-05-20T10:00:00Z",
        authors: [
          {
            author_email: "alice@example.com",
            author_name: "Alice",
            commits: 3,
            commit_share: 0.5,
            lines_touched: 50,
            last_commit_at: "2026-05-20T10:00:00Z",
          },
          {
            author_email: "bob@example.com",
            author_name: "Bob",
            commits: 3,
            commit_share: 0.5,
            lines_touched: 40,
            last_commit_at: "2026-05-18T10:00:00Z",
          },
        ],
      },
    ],
    single_owner_areas: [
      {
        module_id: "src/auth",
        module_name: "auth",
        total_commits: 8,
        total_lines_touched: 190,
        top_author_name: "Silo Owner",
        top_author_email: "silo@example.com",
        top_author_commits: 7,
        top_author_share: 0.875,
        is_single_owner: true,
        label: "Single-Owner Area",
        last_commit_at: "2026-05-30T10:00:00Z",
        authors: [
          {
            author_email: "silo@example.com",
            author_name: "Silo Owner",
            commits: 7,
            commit_share: 0.875,
            lines_touched: 170,
            last_commit_at: "2026-05-30T10:00:00Z",
          },
        ],
      },
    ],
    metadata: {
      bulk_commit_file_limit: 30,
      excluded_bulk_commits: 2,
      min_co_change_support: 2,
      min_owner_commits: 5,
      single_owner_threshold: 0.8,
      head_commit_date: "2026-05-30T10:00:00Z",
      total_commits_analyzed: 14,
    },
  };
}

describe("CodeHealthPanel", () => {
  it("renders hotspots, co-change rules, Single-Owner Area badges, and triggers interactive callbacks", () => {
    const onSelectFile = vi.fn();
    const onFilterByAuthor = vi.fn();
    const onAskChatbot = vi.fn();

    render(
      <CodeHealthPanel
        health={makeHealth()}
        onSelectFile={onSelectFile}
        onFilterByAuthor={onFilterByAuthor}
        onAskChatbot={onAskChatbot}
      />,
    );

    // Never uses "Bus Factor"
    expect(screen.queryByText(/bus factor/i)).not.toBeInTheDocument();

    // Disclosed co-change rules & bulk commit exclusion
    expect(screen.getAllByText(/support >= 2/i).length).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByText(/Commits touching > 30 files excluded \(2 excluded\)/i),
    ).toBeInTheDocument();

    // Single-Owner Area label & author share bars
    expect(screen.getAllByText("Single-Owner Area").length).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByLabelText("Author share distribution for src/auth"),
    ).toBeInTheDocument();

    // Click file hotspot -> jump to file
    const loginButtons = screen.getAllByRole("button", {
      name: "src/auth/login.py",
    });
    fireEvent.click(loginButtons[0]);
    expect(onSelectFile).toHaveBeenCalledWith("src/auth/login.py");

    // Click Scope Chat on file hotspot
    const scopeBtn = screen.getByTitle("Ask AI about src/auth/login.py");
    fireEvent.click(scopeBtn);
    expect(onAskChatbot).toHaveBeenCalledWith({
      type: "file",
      path: "src/auth/login.py",
      label: "src/auth/login.py",
    });

    // Co-change filter by file narrows displayed pairs
    const coFilter = screen.getByLabelText("Filter co-change pairs by file");
    fireEvent.change(coFilter, { target: { value: "billing" } });
    expect(screen.getByText("src/billing/tax.py")).toBeInTheDocument();
    expect(screen.queryByText("src/auth/tokens.py")).not.toBeInTheDocument();

    // One-click author pill filters Graph by author email
    fireEvent.click(screen.getByTitle("Filter Commit Graph by silo@example.com"));
    expect(onFilterByAuthor).toHaveBeenCalledWith("silo@example.com");

    // Switch hotspots view to Modules
    fireEvent.click(screen.getByRole("button", { name: /Modules \(1\)/i }));
    expect(screen.getByText("2 files")).toBeInTheDocument();
  });

  it("renders error state with retry action", () => {
    const onRetry = vi.fn();
    render(
      <CodeHealthPanel
        health={null}
        error="Database unavailable"
        onSelectFile={vi.fn()}
        onFilterByAuthor={vi.fn()}
        onAskChatbot={vi.fn()}
        onRetry={onRetry}
      />,
    );

    expect(
      screen.getByText("Unable to load Code Health analytics"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Retry/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});
