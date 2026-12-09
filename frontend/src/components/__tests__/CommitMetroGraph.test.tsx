import { render, screen, fireEvent } from "@testing-library/react";
import { CommitMetroGraph } from "../CommitMetroGraph";
import type { CommitSummary } from "../../types/explorer";

describe("CommitMetroGraph", () => {
  test("renders merge commit multi-parent edges, merged hint badge, and range action", () => {
    const commits: CommitSummary[] = [
      {
        sha: "m111111",
        parents: ["p111111", "p222222"],
        subject: "Merge branch 'feat/auth'",
        body: "",
        author_name: "Alice",
        author_email: "a@x.com",
        author_date: "2026-01-02",
        committer_date: "2026-01-02",
        branches: ["main"],
        merged_branch_hint: "feat/auth",
        row_index: 0,
        lane_index: 0,
        color_index: 0,
        file_count: 2,
      },
      {
        sha: "p222222",
        parents: ["p111111"],
        subject: "Add auth",
        body: "",
        author_name: "Bob",
        author_email: "b@x.com",
        author_date: "2026-01-01",
        committer_date: "2026-01-01",
        branches: [],
        merged_branch_hint: null,
        row_index: 1,
        lane_index: 1,
        color_index: 1,
        file_count: 2,
      },
    ];
    const onSelectCommit = vi.fn();
    const onSelectRange = vi.fn();

    render(
      <CommitMetroGraph
        commits={commits}
        onSelectCommit={onSelectCommit}
        onSelectRange={onSelectRange}
      />,
    );

    expect(screen.getByText(/merged: feat\/auth/i)).toBeInTheDocument();
    // All parent edges are drawn: 2 from m111111 (p111111 stub + p222222 in-page) and 1 stub from p222222
    expect(document.querySelectorAll("path[data-parent-edge]").length).toBeGreaterThanOrEqual(2);
    expect(
      document.querySelectorAll('path[data-parent-edge][data-commit-sha="m111111"]').length,
    ).toBe(2);

    // Compare the merge with its first parent to include the merge result.
    const mergeRangeBtn = screen.getByRole("button", { name: /explain merge changes/i });
    fireEvent.click(mergeRangeBtn);
    expect(onSelectRange).toHaveBeenCalledWith("p111111", "m111111");
  });

  test("supports range selection mode and filter callbacks", () => {
    const commits: CommitSummary[] = [
      {
        sha: "c222222",
        parents: ["c111111"],
        subject: "Second commit",
        body: "",
        author_name: "Alice",
        author_email: "a@x.com",
        author_date: "2026-01-02",
        committer_date: "2026-01-02",
        branches: ["main"],
        merged_branch_hint: null,
        row_index: 0,
        lane_index: 0,
        color_index: 0,
        file_count: 1,
      },
      {
        sha: "c111111",
        parents: [],
        subject: "Initial commit",
        body: "",
        author_name: "Alice",
        author_email: "a@x.com",
        author_date: "2026-01-01",
        committer_date: "2026-01-01",
        branches: [],
        merged_branch_hint: null,
        row_index: 1,
        lane_index: 0,
        color_index: 0,
        file_count: 3,
      },
    ];
    const onSelectRange = vi.fn();
    const onFilterChange = vi.fn();

    render(
      <CommitMetroGraph
        commits={commits}
        branches={[{ name: "main", head_sha: "c222222", is_default: true }]}
        authors={[{ author_name: "Alice", author_email: "a@x.com", commit_count: 2 }]}
        onSelectCommit={vi.fn()}
        onSelectRange={onSelectRange}
        onFilterChange={onFilterChange}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /range mode/i }));
    fireEvent.click(screen.getByText("Initial commit"));
    fireEvent.click(screen.getByText("Second commit"));
    expect(onSelectRange).toHaveBeenCalledWith("c111111", "c222222");

    fireEvent.change(screen.getByLabelText(/branch filter/i), {
      target: { value: "main" },
    });
    expect(onFilterChange).toHaveBeenCalledWith(expect.objectContaining({ branch: "main" }));
  });

  test("shows ingestion and error states instead of misleading filter empty message", () => {
    const { rerender } = render(
      <CommitMetroGraph
        commits={[]}
        ingesting={true}
        repoStatus="cloning"
        onSelectCommit={vi.fn()}
      />,
    );
    expect(screen.getByText(/Analyzing repository/i)).toBeInTheDocument();
    expect(screen.queryByText(/No commits match the active filters/i)).not.toBeInTheDocument();

    rerender(
      <CommitMetroGraph
        commits={[]}
        ingesting={false}
        repoStatus="error"
        ingestionError="Clone failed"
        onSelectCommit={vi.fn()}
      />,
    );
    expect(screen.getByText(/Repository ingestion failed/i)).toBeInTheDocument();
    expect(screen.queryByText(/No commits match the active filters/i)).not.toBeInTheDocument();
  });
});
