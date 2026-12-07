import { fireEvent, render, screen } from "@testing-library/react";
import { DependencyMap } from "../DependencyMap";
import { ModuleInspector } from "../ModuleInspector";
import type { DependencyGraphResponse } from "../../types/explorer";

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
