import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ChatbotDrawer } from "../ChatbotDrawer";
import * as api from "../../api/client";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>("../../api/client");
  return {
    ...actual,
    streamChat: vi.fn(),
  };
});

const mockedApi = vi.mocked(api);

describe("ChatbotDrawer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test("renders clickable verified citations and triggers jump handlers", () => {
    const onJumpCommit = vi.fn();
    const onJumpFile = vi.fn();
    render(
      <ChatbotDrawer
        repoId="r1"
        scope={{ type: "repo" }}
        initialMessages={[
          {
            role: "assistant",
            mode: "llm",
            answer: "Added in [commit:abc1234] inside [file:src/retry.py].",
            citations: [
              { type: "commit", ref: "abc1234", label: "abc1234" },
              { type: "file", ref: "src/retry.py", label: "src/retry.py" },
            ],
            evidence: [{ commit_sha: "abc1234", subject: "Add retry" }],
            stripped_unverified: [],
          },
        ]}
        onJumpCommit={onJumpCommit}
        onJumpFile={onJumpFile}
        onClearScope={vi.fn()}
      />,
    );
    expect(screen.getByText(/repo-wide/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /abc1234/i }));
    expect(onJumpCommit).toHaveBeenCalledWith("abc1234");
    fireEvent.click(screen.getByRole("button", { name: /src\/retry\.py/i }));
    expect(onJumpFile).toHaveBeenCalledWith("src/retry.py");
  });

  test("shows active scope pill with clear button back to Repo-wide", () => {
    const onClearScope = vi.fn();
    render(
      <ChatbotDrawer
        repoId="r1"
        scope={{ type: "module", moduleId: "src/auth", granularity: "submodule" }}
        onJumpCommit={vi.fn()}
        onJumpFile={vi.fn()}
        onClearScope={onClearScope}
      />,
    );

    expect(screen.getByText(/src\/auth/i)).toBeInTheDocument();
    const clearBtn = screen.getByRole("button", { name: /clear scope/i });
    fireEvent.click(clearBtn);
    expect(onClearScope).toHaveBeenCalledTimes(1);
  });

  test("streams response and allows cancelling via AbortSignal", async () => {
    let capturedSignal: AbortSignal | undefined;
    let resolveStream!: () => void;

    mockedApi.streamChat.mockImplementation(
      (_repoId, _question, _scope, _history, handlers, signal) => {
        capturedSignal = signal;
        handlers?.onMeta?.({ type: "meta", mode: "llm", evidence: [] });
        handlers?.onToken?.("Partial ");
        return new Promise<void>((resolve, reject) => {
          resolveStream = resolve;
          signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        });
      },
    );

    render(
      <ChatbotDrawer
        repoId="r1"
        scope={{ type: "repo" }}
        onJumpCommit={vi.fn()}
        onJumpFile={vi.fn()}
        onClearScope={vi.fn()}
      />,
    );

    const input = screen.getByPlaceholderText(/ask a question/i);
    fireEvent.change(input, { target: { value: "Why was retry added?" } });
    fireEvent.submit(input.closest("form")!);

    await waitFor(() => expect(mockedApi.streamChat).toHaveBeenCalledTimes(1));
    expect(screen.getByText(/Partial/)).toBeInTheDocument();

    const cancelBtn = screen.getByRole("button", { name: /cancel/i });
    fireEvent.click(cancelBtn);

    expect(capturedSignal?.aborted).toBe(true);
    await waitFor(() => expect(screen.queryByRole("button", { name: /cancel/i })).not.toBeInTheDocument());
    act(() => {
      resolveStream?.();
    });
  });

  test("renders Retrieval-Only badge, stripped warning, and collapsible Verified Evidence Used", () => {
    render(
      <ChatbotDrawer
        repoId="r1"
        scope={{ type: "repo" }}
        initialMessages={[
          {
            role: "assistant",
            mode: "retrieval_only",
            answer: "LLM unavailable; showing retrieved repository evidence: [commit:def5678]",
            citations: [{ type: "commit", ref: "def5678", label: "def5678" }],
            evidence: [
              {
                commit_sha: "def5678",
                subject: "Add exponential backoff",
                path: "src/retry.py",
                source: "fts_commits",
              },
            ],
            stripped_unverified: ["commit:deadbeef"],
          },
        ]}
        onJumpCommit={vi.fn()}
        onJumpFile={vi.fn()}
        onClearScope={vi.fn()}
      />,
    );

    expect(screen.getByText(/Retrieval-Only/i)).toBeInTheDocument();
    expect(screen.getByText(/commit:deadbeef/i)).toBeInTheDocument();

    // Evidence section collapsed initially
    expect(screen.queryByText(/Add exponential backoff/i)).not.toBeInTheDocument();

    const toggleBtn = screen.getByRole("button", { name: /Verified Evidence Used/i });
    fireEvent.click(toggleBtn);
    expect(screen.getByText(/Add exponential backoff/i)).toBeInTheDocument();
  });

  test("blocks same-tick double submit while stream is starting", async () => {
    let resolveStream!: () => void;
    mockedApi.streamChat.mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          resolveStream = resolve;
        }),
    );

    render(
      <ChatbotDrawer
        repoId="r1"
        scope={{ type: "repo" }}
        onJumpCommit={vi.fn()}
        onJumpFile={vi.fn()}
        onClearScope={vi.fn()}
      />,
    );

    const input = screen.getByPlaceholderText(/ask a question/i);
    const form = input.closest("form")!;
    fireEvent.change(input, { target: { value: "Explain this change" } });

    // Fire two submits in the same synchronous tick before React flushes state updates
    fireEvent.submit(form);
    fireEvent.submit(form);

    await waitFor(() => expect(mockedApi.streamChat).toHaveBeenCalledTimes(1));
    await act(async () => {
      resolveStream?.();
    });
  });
});
