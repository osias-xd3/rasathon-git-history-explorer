import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { DependencyMap } from "../DependencyMap";
import { ModuleInspector } from "../ModuleInspector";
import type { DependencyGraphResponse } from "../../types/explorer";

function installReactFlowJsdomMocks() {
  const originalOffsetWidth = Object.getOwnPropertyDescriptor(
    HTMLElement.prototype,
    "offsetWidth",
  );
  const originalOffsetHeight = Object.getOwnPropertyDescriptor(
    HTMLElement.prototype,
    "offsetHeight",
  );
  const originalGetBBox = Object.getOwnPropertyDescriptor(
    HTMLElement.prototype,
    "getBoundingClientRect",
  );
  const OriginalResizeObserver = globalThis.ResizeObserver;
  const OriginalDOMMatrixReadOnly = globalThis.DOMMatrixReadOnly;
  const svgProto = SVGElement.prototype as SVGElement & {
    getBBox?: () => DOMRect;
  };
  const originalGetBBoxSvg = svgProto.getBBox;
  if (!svgProto.getBBox) {
    svgProto.getBBox = () =>
      ({
        x: 0,
        y: 0,
        width: 60,
        height: 16,
        top: 0,
        left: 0,
        bottom: 16,
        right: 60,
        toJSON: () => ({}),
      }) as DOMRect;
  }

  if (typeof globalThis.DOMMatrixReadOnly === "undefined") {
    globalThis.DOMMatrixReadOnly = class DOMMatrixReadOnly {
      m22 = 1;
      m11 = 1;
      m41 = 0;
      m42 = 0;
    } as unknown as typeof DOMMatrixReadOnly;
  }

  Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get() {
      if (this.classList?.contains("react-flow__node")) return 224;
      if (this.classList?.contains("react-flow__handle")) return 8;
      if (this.classList?.contains("react-flow")) return 1000;
      return 200;
    },
  });
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get() {
      if (this.classList?.contains("react-flow__node")) return 82;
      if (this.classList?.contains("react-flow__handle")) return 8;
      if (this.classList?.contains("react-flow")) return 600;
      return 40;
    },
  });
  HTMLElement.prototype.getBoundingClientRect = function () {
    const isNode = this.classList?.contains("react-flow__node");
    const isHandle = this.classList?.contains("react-flow__handle");
    const width = isHandle ? 8 : isNode ? 224 : 1000;
    const height = isHandle ? 8 : isNode ? 82 : 600;
    const left = isHandle && this.classList?.contains("source") ? 216 : 0;
    const top = isHandle ? 37 : 0;
    return {
      x: left,
      y: top,
      top,
      left,
      bottom: top + height,
      right: left + width,
      width,
      height,
      toJSON: () => ({}),
    };
  };

  globalThis.ResizeObserver = class ResizeObserver {
    private cb: ResizeObserverCallback;
    private targets = new Set<Element>();
    constructor(cb: ResizeObserverCallback) {
      this.cb = cb;
    }
    observe(target: Element) {
      this.targets.add(target);
      queueMicrotask(() => {
        if (!this.targets.has(target) || !target.isConnected) return;
        this.cb(
          [
            {
              target,
              contentRect: { width: 1000, height: 600 } as DOMRectReadOnly,
            } as ResizeObserverEntry,
          ],
          this,
        );
      });
    }
    unobserve(target: Element) {
      this.targets.delete(target);
    }
    disconnect() {
      this.targets.clear();
    }
  };

  return () => {
    if (originalOffsetWidth) {
      Object.defineProperty(HTMLElement.prototype, "offsetWidth", originalOffsetWidth);
    }
    if (originalOffsetHeight) {
      Object.defineProperty(HTMLElement.prototype, "offsetHeight", originalOffsetHeight);
    }
    if (originalGetBBox) {
      Object.defineProperty(
        HTMLElement.prototype,
        "getBoundingClientRect",
        originalGetBBox,
      );
    }
    globalThis.ResizeObserver = OriginalResizeObserver;
    globalThis.DOMMatrixReadOnly = OriginalDOMMatrixReadOnly;
    if (originalGetBBoxSvg) {
      svgProto.getBBox = originalGetBBoxSvg;
    } else {
      delete svgProto.getBBox;
    }
  };
}

const SAMPLE_GRAPH: DependencyGraphResponse = {
  repo_id: "r1",
  granularity: "submodule",
  modules: [
    {
      id: "src/api",
      granularity: "submodule",
      name: "src/api",
      parsing_mode: "ast",
      parser_engine: "tree-sitter-typescript",
      file_count: 2,
    },
    {
      id: "src/legacy",
      granularity: "submodule",
      name: "src/legacy",
      parsing_mode: "folder_fallback",
      parser_engine: "folder_fallback",
      file_count: 1,
    },
  ],
  module_files: [
    {
      module_id: "src/api",
      granularity: "submodule",
      path: "src/api/client.ts",
      language: "typescript",
      parser_engine: "tree-sitter-typescript",
      symbols: ["fetchUsers"],
    },
  ],
  dependencies: [
    {
      source_module: "src/api",
      target_module: "src/legacy",
      weight: 1,
      evidence: [
        {
          source_file: "src/api/client.ts",
          target_file: "src/legacy/helpers.ts",
          line: 3,
          statement: 'import { helper } from "../legacy/helpers";',
        },
      ],
    },
  ],
};

describe("DependencyMap and ModuleInspector", () => {
  test("DependencyMap renders modules, granularity toggle, and folder fallback legend", () => {
    const onGranularityChange = vi.fn();
    render(
      <DependencyMap
        graph={SAMPLE_GRAPH}
        granularity="submodule"
        selectedModuleId="src/api"
        onGranularityChange={onGranularityChange}
        onSelectModule={vi.fn()}
      />,
    );

    expect(screen.getByText(/Folder Fallback \(1\)/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Top-Level/i }));
    expect(onGranularityChange).toHaveBeenCalledWith("top_level");
  });

  test("DependencyMap selects module on node click and shows Edge Import Evidence on edge click", async () => {
    const cleanupMocks = installReactFlowJsdomMocks();
    try {
      const onSelectModule = vi.fn();
      const onSelectFile = vi.fn();
      const { container, unmount } = render(
        <DependencyMap
          graph={SAMPLE_GRAPH}
          granularity="submodule"
          selectedModuleId={null}
          onGranularityChange={vi.fn()}
          onSelectModule={onSelectModule}
          onSelectFile={onSelectFile}
        />,
      );

      fireEvent.click(screen.getByText("src/legacy"));
      expect(onSelectModule).toHaveBeenCalledWith("src/legacy");

      await waitFor(() => {
        expect(container.querySelector(".react-flow__edge")).not.toBeNull();
      });
      const edgeEl = container.querySelector(".react-flow__edge")!;
      fireEvent.click(edgeEl);

      expect(screen.getByText(/Edge Import Evidence/i)).toBeInTheDocument();
      expect(screen.getByText("src/api/client.ts:3")).toBeInTheDocument();
      expect(screen.getByText("src/legacy/helpers.ts")).toBeInTheDocument();
      expect(
        screen.getByText('import { helper } from "../legacy/helpers";'),
      ).toBeInTheDocument();

      fireEvent.click(screen.getByText("src/api/client.ts:3"));
      expect(onSelectFile).toHaveBeenCalledWith("src/api/client.ts");
      unmount();
    } finally {
      cleanupMocks();
    }
  });

  test("ModuleInspector shows dependencies, fallback badge, Not Analyzed in Full, and Ask Chatbot", () => {
    const onSelectModule = vi.fn();
    const onExplainModule = vi.fn();
    const onAskChatbot = vi.fn();

    render(
      <ModuleInspector
        module={SAMPLE_GRAPH.modules[0]}
        granularity="submodule"
        files={SAMPLE_GRAPH.module_files}
        outgoing={SAMPLE_GRAPH.dependencies}
        incoming={[]}
        explanation={{
          mode: "template_fallback",
          what_changed: "Module src/api handles HTTP calls.",
          stated_why: null,
          stated_why_items: [],
          unanalyzed_parts: [
            { path: "src/api/huge.lock", reason: "skipped_context_budget" },
          ],
          cited_files: ["src/api/client.ts"],
          cited_commits: [],
          cached: false,
        }}
        onSelectModule={onSelectModule}
        onExplainModule={onExplainModule}
        onSelectFile={vi.fn()}
        onSelectCommit={vi.fn()}
        onAskChatbot={onAskChatbot}
      />,
    );

    expect(screen.getByText(/Template Fallback/i)).toBeInTheDocument();
    expect(screen.getByText(/Not Analyzed in Full/i)).toBeInTheDocument();
    expect(screen.getByText(/src\/api\/huge\.lock/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /src\/legacy/i }));
    expect(onSelectModule).toHaveBeenCalledWith("src/legacy");

    fireEvent.click(screen.getByRole("button", { name: /Regenerate/i }));
    expect(onExplainModule).toHaveBeenCalledWith("src/api", "submodule", true);

    fireEvent.click(
      screen.getByRole("button", { name: /Ask Chatbot about this module/i }),
    );
    expect(onAskChatbot).toHaveBeenCalledWith({
      type: "module",
      moduleId: "src/api",
      granularity: "submodule",
      label: "src/api",
    });
  });
});
