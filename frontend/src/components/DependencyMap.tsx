import { useEffect, useMemo, useState } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "@dagrejs/dagre";
import {
  AlertCircle,
  ArrowRight,
  FileCode2,
  FolderTree,
  Layers,
  Loader2,
  Network,
  X,
} from "lucide-react";
import type {
  DependencyGranularity,
  DependencyGraphResponse,
  ModuleDependencyEdge,
  ModuleInfo,
} from "../types/explorer";

interface DependencyMapProps {
  graph: DependencyGraphResponse | null;
  granularity: DependencyGranularity;
  selectedModuleId: string | null;
  loading?: boolean;
  error?: string | null;
  onGranularityChange: (granularity: DependencyGranularity) => void;
  onSelectModule: (moduleId: string) => void;
  onSelectFile?: (path: string) => void;
  onRetry?: () => void;
}

interface ModuleNodeData extends Record<string, unknown> {
  module: ModuleInfo;
  selected: boolean;
}

type ModuleFlowNode = Node<ModuleNodeData, "moduleNode">;

const NODE_WIDTH = 224;
const NODE_HEIGHT = 82;

function isFallbackMode(parsingMode: string): boolean {
  return parsingMode.toLowerCase().includes("fallback");
}

function ModuleNode({ data }: NodeProps<ModuleFlowNode>) {
  const { module, selected } = data;
  const fallback = isFallbackMode(module.parsing_mode);

  return (
    <div
      className={`w-[224px] rounded-lg border px-3 py-2 shadow-md transition ${
        fallback
          ? "border-dashed border-amber-500/70 bg-amber-950/30 text-amber-50"
          : "border-sky-500/50 bg-slate-900/95 text-slate-100"
      } ${selected ? "ring-2 ring-sky-400 ring-offset-2 ring-offset-slate-950" : ""}`}
    >
      <Handle
        type="target"
        position={Position.Left}
        className="!h-2 !w-2 !border-slate-700 !bg-sky-400"
      />
      <div className="flex items-start justify-between gap-1.5">
        <div className="flex min-w-0 items-center gap-1.5">
          {fallback ? (
            <FolderTree className="h-3.5 w-3.5 shrink-0 text-amber-400" />
          ) : (
            <Layers className="h-3.5 w-3.5 shrink-0 text-sky-400" />
          )}
          <span
            className="truncate font-mono text-xs font-semibold"
            title={module.id}
          >
            {module.name || module.id}
          </span>
        </div>
        <span
          className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[9px] font-medium uppercase ${
            fallback
              ? "bg-amber-500/20 text-amber-200"
              : "bg-sky-500/15 text-sky-300"
          }`}
        >
          {fallback ? "fallback" : module.parsing_mode}
        </span>
      </div>

      <div className="mt-2 flex items-center justify-between text-[10px] text-slate-400">
        <span>
          {module.file_count} {module.file_count === 1 ? "file" : "files"}
        </span>
        <span className="truncate font-mono text-slate-500">
          {module.parser_engine}
        </span>
      </div>
      <Handle
        type="source"
        position={Position.Right}
        className="!h-2 !w-2 !border-slate-700 !bg-sky-400"
      />
    </div>
  );
}

const NODE_TYPES = {
  moduleNode: ModuleNode,
};

function computeLayout(graph: DependencyGraphResponse): { nodes: ModuleFlowNode[]; edges: Edge[] } {
  const dagreGraph = new dagre.graphlib.Graph();
  dagreGraph.setDefaultEdgeLabel(() => ({}));
  dagreGraph.setGraph({
    rankdir: "LR",
    nodesep: 36,
    ranksep: 88,
    marginx: 24,
    marginy: 24,
  });

  const moduleIds = new Set(graph.modules.map((m) => m.id));
  for (const mod of graph.modules) {
    dagreGraph.setNode(mod.id, { width: NODE_WIDTH, height: NODE_HEIGHT });
  }

  for (const dep of graph.dependencies) {
    if (moduleIds.has(dep.source_module) && moduleIds.has(dep.target_module)) {
      dagreGraph.setEdge(dep.source_module, dep.target_module);
    }
  }

  dagre.layout(dagreGraph);

  const nodes: ModuleFlowNode[] = graph.modules.map((mod) => {
    const pos = dagreGraph.node(mod.id);
    return {
      id: mod.id,
      type: "moduleNode",
      initialWidth: NODE_WIDTH,
      initialHeight: NODE_HEIGHT,
      position: {
        x: (pos?.x ?? 0) - NODE_WIDTH / 2,
        y: (pos?.y ?? 0) - NODE_HEIGHT / 2,
      },
      data: {
        module: mod,
        selected: false,
      },
    };
  });

  const edges: Edge[] = graph.dependencies
    .filter(
      (dep) =>
        moduleIds.has(dep.source_module) && moduleIds.has(dep.target_module),
    )
    .map((dep) => {
      const id = `${dep.source_module}-->${dep.target_module}`;
      return {
        id,
        source: dep.source_module,
        target: dep.target_module,
        label: `${dep.weight} ${dep.weight === 1 ? "import" : "imports"}`,
        type: "smoothstep",
        animated: false,
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: "#45A29E",
        },
        style: {
          stroke: "#45A29E",
          strokeWidth: Math.min(3, 1 + dep.weight * 0.25),
        },
        labelStyle: {
          fill: "#C5C6C7",
          fontSize: 10,
          fontFamily: "JetBrains Mono, monospace",
        },
        labelBgStyle: {
          fill: "#1F2833",
          fillOpacity: 0.9,
        },
        data: { dependency: dep },
      };
    });

  return { nodes, edges };
}

export function DependencyMap({
  graph,
  granularity,
  selectedModuleId,
  loading = false,
  error = null,
  onGranularityChange,
  onSelectModule,
  onSelectFile,
  onRetry,
}: DependencyMapProps) {
  const [selectedEdgeKey, setSelectedEdgeKey] = useState<string | null>(null);

  useEffect(() => {
    setSelectedEdgeKey(null);
  }, [graph?.repo_id, granularity]);

  const selectedEdge: ModuleDependencyEdge | null = useMemo(() => {
    if (!graph || !selectedEdgeKey) return null;
    return (
      graph.dependencies.find(
        (dep) => `${dep.source_module}-->${dep.target_module}` === selectedEdgeKey,
      ) ?? null
    );
  }, [graph, selectedEdgeKey]);

  // Dagre runs only when the graph data changes. Selection updates styling in place.
  const layout = useMemo(() => graph?.modules.length ? computeLayout(graph) : { nodes: [], edges: [] }, [graph]);
  const nodes = useMemo(() => layout.nodes.map(node => ({
    ...node, data: { ...node.data, selected: node.id === selectedModuleId },
  })), [layout.nodes, selectedModuleId]);
  const edges = useMemo(() => layout.edges.map(edge => {
    const selected = edge.id === selectedEdgeKey;
    return { ...edge, animated: false, markerEnd: { type: MarkerType.ArrowClosed, color: selected ? "#66FCF1" : "#45A29E" },
      style: { ...edge.style, stroke: selected ? "#66FCF1" : "#45A29E", strokeWidth: selected ? 2.5 : edge.style?.strokeWidth },
      labelStyle: { ...edge.labelStyle, fill: selected ? "#66FCF1" : "#C5C6C7" } };
  }), [layout.edges, selectedEdgeKey]);

  const fallbackCount = useMemo(
    () =>
      graph?.modules.filter((m) => isFallbackMode(m.parsing_mode)).length ?? 0,
    [graph],
  );

  return (
    <div className="flex h-full flex-col bg-slate-950">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900/50 px-4 py-2.5">
        <div className="flex items-center gap-3">
          <div
            role="group"
            aria-label="Dependency granularity"
            className="inline-flex rounded-md border border-slate-700 bg-slate-950 p-0.5 text-xs"
          >
            <button
              type="button"
              onClick={() => onGranularityChange("top_level")}
              className={`rounded px-2.5 py-1 font-medium transition ${
                granularity === "top_level"
                  ? "bg-sky-600 text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Top-Level
            </button>
            <button
              type="button"
              onClick={() => onGranularityChange("submodule")}
              className={`rounded px-2.5 py-1 font-medium transition ${
                granularity === "submodule"
                  ? "bg-sky-600 text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Submodule
            </button>
          </div>

          {graph && (
            <div className="flex items-center gap-2 text-xs text-slate-400">
              <span>
                <strong className="font-mono text-slate-200">
                  {graph.modules.length}
                </strong>{" "}
                modules
              </span>
              <span>·</span>
              <span>
                <strong className="font-mono text-slate-200">
                  {graph.dependencies.length}
                </strong>{" "}
                dependency edges
              </span>
            </div>
          )}
        </div>

        <div className="flex items-center gap-3 text-[11px] text-slate-400">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm border border-sky-500/70 bg-slate-900" />
            Parsed (AST/Regex)
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-sm border border-dashed border-amber-500/80 bg-amber-950/40" />
            Folder Fallback{fallbackCount > 0 ? ` (${fallbackCount})` : ""}
          </span>
        </div>
      </div>

      {/* Let the canvas fill the available panel height at every breakpoint. */}
      <div className="relative min-h-0 flex-1 w-full overflow-hidden">
        {loading ? (
          <div className="flex h-full items-center justify-center gap-2 text-xs text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-sky-400" />
            <span>Loading module dependency graph...</span>
          </div>
        ) : error ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
            <AlertCircle className="h-7 w-7 text-rose-400" />
            <p className="max-w-md text-xs text-rose-200">{error}</p>
            {onRetry && (
              <button
                type="button"
                onClick={onRetry}
                className="rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200 hover:border-slate-500"
              >
                Retry
              </button>
            )}
          </div>
        ) : !graph || graph.modules.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-xs text-slate-400">
            <Network className="h-8 w-8 text-slate-700" />
            <p className="font-medium text-slate-300">
              No module dependency graph available
            </p>
            <p className="max-w-sm text-slate-500">
              No modules were indexed at the{" "}
              <code className="font-mono text-slate-300">{granularity}</code>{" "}
              granularity for this repository.
            </p>
          </div>
        ) : (
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={NODE_TYPES}
            nodesDraggable={false}
            nodesConnectable={false}
            fitView
            fitViewOptions={{ padding: 0.2 }}
            minZoom={0.2}
            maxZoom={1.75}
            proOptions={{ hideAttribution: true }}
            onNodeClick={(_event, node) => {
              setSelectedEdgeKey(null);
              onSelectModule(node.id);
            }}
            onEdgeClick={(_event, edge) => {
              setSelectedEdgeKey(edge.id);
            }}
            onPaneClick={() => {
              setSelectedEdgeKey(null);
            }}
          >
            <Background color="#45A29E" gap={20} size={1} />
            <Controls className="!border-slate-700 !bg-slate-900 !text-slate-200" />
            <MiniMap
              nodeColor={(node) => {
                const mod = (node.data as ModuleNodeData | undefined)?.module;
                return mod && isFallbackMode(mod.parsing_mode)
                  ? "#45A29E"
                  : "#66FCF1";
              }}
              maskColor="rgba(11, 12, 16, 0.75)"
              className="!border !border-slate-800 !bg-slate-900"
            />
          </ReactFlow>
        )}

        {/* Edge Import Evidence Panel */}
        {selectedEdge && (
          <section
            aria-label="Edge Import Evidence"
            className="absolute right-4 bottom-4 left-4 z-10 max-h-[220px] overflow-hidden rounded-lg border border-sky-500/40 bg-slate-950/95 shadow-xl backdrop-blur"
          >
            <div className="flex items-center justify-between border-b border-slate-800 px-3 py-2 text-xs">
              <div className="flex min-w-0 items-center gap-2">
                <span className="font-semibold text-sky-300">
                  Edge Import Evidence
                </span>
                <span className="truncate font-mono text-slate-200">
                  {selectedEdge.source_module}
                </span>
                <ArrowRight className="h-3.5 w-3.5 shrink-0 text-slate-500" />
                <span className="truncate font-mono text-slate-200">
                  {selectedEdge.target_module}
                </span>
                <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                  {selectedEdge.weight}
                </span>
              </div>
              <button
                type="button"
                onClick={() => setSelectedEdgeKey(null)}
                aria-label="Close edge evidence"
                className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>

            <div className="max-h-[168px] overflow-y-auto p-2.5">
              {selectedEdge.evidence.length === 0 ? (
                <p className="text-xs text-slate-400">
                  No import statement evidence recorded for this edge.
                </p>
              ) : (
                <ul className="space-y-1.5">
                  {selectedEdge.evidence.map((item, idx) => (
                    <li
                      key={`${item.source_file}-${item.line}-${item.target_file}-${idx}`}
                      className="rounded border border-slate-800 bg-slate-900/70 p-2 text-[11px]"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => onSelectFile?.(item.source_file)}
                          className="inline-flex items-center gap-1 font-mono text-sky-300 hover:underline"
                        >
                          <FileCode2 className="h-3 w-3 shrink-0" />
                          <span>
                            {item.source_file}
                            {item.line ? `:${item.line}` : ""}
                          </span>
                        </button>
                        <button
                          type="button"
                          onClick={() => onSelectFile?.(item.target_file)}
                          className="inline-flex items-center gap-1 font-mono text-slate-300 hover:text-sky-300"
                        >
                          <ArrowRight className="h-3 w-3 text-slate-500" />
                          <span>{item.target_file}</span>
                        </button>
                      </div>
                      {item.statement && (
                        <pre className="mt-1 overflow-x-auto rounded bg-slate-950 px-2 py-1 font-mono text-[10px] text-emerald-300">
                          {item.statement}
                        </pre>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}
