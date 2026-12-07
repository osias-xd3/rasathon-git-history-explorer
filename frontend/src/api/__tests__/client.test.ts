import { ApiError, askChat, serializeScopeForApi, streamChat } from "../client";
import type { ChatStreamDoneEvent, ChatStreamMetaEvent } from "../../types/explorer";

describe("serializeScopeForApi", () => {
  test("serializes all ExplorerScope variants including moduleId -> id", () => {
    expect(serializeScopeForApi({ type: "repo" })).toEqual({ type: "repo" });
    expect(serializeScopeForApi({ type: "commit", sha: "abc1234" })).toEqual({
      type: "commit",
      id: "abc1234",
      sha: "abc1234",
    });
    expect(
      serializeScopeForApi({ type: "range", start: "aaa", end: "bbb" }),
    ).toEqual({
      type: "range",
      id: "aaa..bbb",
      start: "aaa",
      end: "bbb",
    });
    expect(
      serializeScopeForApi({ type: "file", path: "src/retry.py" }),
    ).toEqual({
      type: "file",
      id: "src/retry.py",
      path: "src/retry.py",
    });
    expect(
      serializeScopeForApi({
        type: "module",
        moduleId: "src/auth",
        granularity: "top_level",
      }),
    ).toEqual({
      type: "module",
      id: "src/auth",
      granularity: "top_level",
    });
    expect(
      serializeScopeForApi({ type: "module", moduleId: "src/core" }),
    ).toEqual({
      type: "module",
      id: "src/core",
      granularity: "submodule",
    });
  });
});

describe("streamChat and askChat", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  test("askChat sends serialized module scope with id", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          mode: "fast_path",
          answer: "Module src/auth depends on src/db.",
          citations: [],
          evidence: [],
          stripped_unverified: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    globalThis.fetch = fetchMock;

    const res = await askChat("repo-1", "What does it depend on?", {
      type: "module",
      moduleId: "src/auth",
      granularity: "submodule",
    });

    expect(res.mode).toBe("fast_path");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/repos/repo-1/chat",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          question: "What does it depend on?",
          scope: { type: "module", id: "src/auth", granularity: "submodule" },
          history: [],
        }),
      }),
    );
  });

  test("streamChat parses chunked meta, token, and done SSE frames across boundaries", async () => {
    const encoder = new TextEncoder();
    const chunks = [
      'data: {"type":"meta","mode":"llm",',
      '"evidence":[{"commit_sha":"abc1234"}]}\r\n\r\ndata: {"type":"token","delta":"Hel',
      'lo "}\n\ndata: {"type":"token","delta":"world"}\n\n',
      'data: {"type":"done","mode":"llm","answer":"Hello world [commit:abc1234]","citations":[{"type":"commit","ref":"abc1234","label":"abc1234"}],"evidence":[{"commit_sha":"abc1234"}],"stripped_unverified":[]}\n\n',
    ];

    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) {
          controller.enqueue(encoder.encode(chunk));
        }
        controller.close();
      },
    });

    const fetchMock = vi.fn().mockResolvedValue(
      new Response(stream, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );
    globalThis.fetch = fetchMock;

    const metas: ChatStreamMetaEvent[] = [];
    const tokens: string[] = [];
    const dones: ChatStreamDoneEvent[] = [];

    await streamChat(
      "repo-1",
      "Explain retry",
      { type: "module", moduleId: "src/retry" },
      [{ role: "user", content: "hi" }],
      {
        onMeta: (ev) => metas.push(ev),
        onToken: (delta) => tokens.push(delta),
        onDone: (ev) => dones.push(ev),
      },
    );

    expect(metas).toEqual([
      { type: "meta", mode: "llm", evidence: [{ commit_sha: "abc1234" }] },
    ]);
    expect(tokens).toEqual(["Hello ", "world"]);
    expect(dones).toHaveLength(1);
    expect(dones[0].answer).toBe("Hello world [commit:abc1234]");
    expect(dones[0].citations).toEqual([
      { type: "commit", ref: "abc1234", label: "abc1234" },
    ]);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/repos/repo-1/chat/stream",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          question: "Explain retry",
          scope: { type: "module", id: "src/retry", granularity: "submodule" },
          history: [{ role: "user", content: "hi" }],
        }),
      }),
    );
  });

  test("streamChat forwards AbortSignal and rejects with AbortError on cancel", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn((_url: string, init?: RequestInit) => {
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          reject(new DOMException("Aborted", "AbortError"));
        });
      });
    });
    globalThis.fetch = fetchMock as typeof fetch;

    const promise = streamChat(
      "repo-1",
      "Why?",
      { type: "repo" },
      [],
      {},
      controller.signal,
    );
    controller.abort();

    await expect(promise).rejects.toMatchObject({ name: "AbortError" });
  });

  test("streamChat throws ApiError with detail when response is not ok", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "Question must not be empty." }), {
        status: 400,
        headers: { "Content-Type": "application/json" },
      }),
    );

    await expect(
      streamChat("repo-1", "   ", { type: "repo" }, [], {}),
    ).rejects.toEqual(new ApiError("Question must not be empty.", 400));
  });
});
