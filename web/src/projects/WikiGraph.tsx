import { useEffect, useMemo, useRef, useState } from "react";
import { Background, Controls, Handle, MarkerType, Position, ReactFlow, useNodesState, type Node, type NodeProps, type ReactFlowInstance } from "@xyflow/react";
import { forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation, type SimulationNodeDatum } from "d3-force";
import type { WikiEdge, WikiGraphData, WikiNode } from "./collaboration-api";
import "@xyflow/react/dist/style.css";

export const wikiTypes: Record<string, string> = { entity: "实体", concept: "概念", source: "来源摘要", synthesis: "综合分析", comparison: "对比分析", requirement: "需求", decision: "决策", risk: "风险", topic: "主题", memory: "项目记忆", approved: "正式状态", document: "文档", note: "记事" };
export const relationTypes: Record<string, string> = { relates_to: "关联", depends_on: "依赖", supports: "支持", contradicts: "冲突", defines: "定义", decides: "决策", links_to: "知识链接", shared_source: "共同依据", cites: "引用" };
const colors: Record<string, string> = { entity: "#4263c7", concept: "#287db4", source: "#64748b", synthesis: "#6e57b2", comparison: "#8b68b0", requirement: "#247f85", decision: "#33775d", risk: "#b14b53", topic: "#536482", memory: "#a7752a", approved: "#33775d", document: "#818993", note: "#8a806d" };
type KnowledgeNode = Node<{ item: WikiNode }, "knowledge">;

function KnowledgeNodeView({ data, selected }: NodeProps<KnowledgeNode>) {
  const item = data.item;
  return <div className={`knowledge-node${selected ? " selected" : ""}${item.stale ? " stale" : ""}`} style={{ borderColor: colors[item.type] }}>
    <Handle type="target" position={Position.Left} isConnectable={false} />
    <i style={{ background: colors[item.type] }} /><span><strong>{item.title}</strong><small>{wikiTypes[item.type]}{item.stale ? " · 待复核" : ""}</small></span>
    <Handle type="source" position={Position.Right} isConnectable={false} />
  </div>;
}
const nodeTypes = { knowledge: KnowledgeNodeView };
interface LayoutNode extends SimulationNodeDatum { id: string }

function layout(nodes: WikiNode[], edges: WikiEdge[]): KnowledgeNode[] {
  const simulationNodes: LayoutNode[] = nodes.map(node => ({ id: node.id }));
  // D3 computes a stable layout once. There is no perpetual animation loop.
  const simulation = forceSimulation(simulationNodes)
    .force("charge", forceManyBody().strength(-1700)).force("collision", forceCollide(105))
    .force("link", forceLink(edges.map(edge => ({ source: edge.source, target: edge.target }))).id(node => (node as LayoutNode).id).distance(240).strength(0.35))
    .force("center", forceCenter(0, 0)).stop();
  simulation.tick(250);
  const positions = new Map(simulationNodes.map(node => [node.id, node]));
  return nodes.map(item => { const position = positions.get(item.id)!; return { id: item.id, type: "knowledge", data: { item }, position: { x: position.x!, y: position.y! } }; });
}

export default function WikiGraph({ graph, selected, onNode, onEdge }: { graph: WikiGraphData; selected: string | null; onNode: (node: WikiNode) => void; onEdge: (edge: WikiEdge) => void }) {
  const [search, setSearch] = useState("");
  const [type, setType] = useState("");
  const [sources, setSources] = useState(true);
  const [shared, setShared] = useState(false);
  const [local, setLocal] = useState(false);
  const [nodes, setNodes, onNodesChange] = useNodesState<KnowledgeNode>([]);
  const canvas = useRef<HTMLDivElement>(null);
  const [instance, setInstance] = useState<ReactFlowInstance<KnowledgeNode> | null>(null);
  const filtered = useMemo(() => {
    const adjacent = new Set([selected]);
    if (local) for (const edge of graph.edges) {
      if (edge.source === selected) adjacent.add(edge.target);
      if (edge.target === selected) adjacent.add(edge.source);
    }
    const next = graph.nodes.filter(node => (!type || node.type === type) && (sources || node.key)
      && (!search || `${node.title} ${node.tags.join(" ")}`.toLocaleLowerCase().includes(search.toLocaleLowerCase())) && (!local || adjacent.has(node.id)));
    const ids = new Set(next.map(node => node.id));
    return { nodes: next, edges: graph.edges.filter(edge => ids.has(edge.source) && ids.has(edge.target) && (shared || edge.kind !== "shared_source")) };
  }, [graph, type, sources, search, local, selected, shared]);
  const positioned = useMemo(() => layout(filtered.nodes, filtered.edges), [filtered]);
  useEffect(() => setNodes(positioned.map(node => ({ ...node, selected: node.id === selected }))), [positioned, selected, setNodes]);
  useEffect(() => {
    if (!instance || !canvas.current) return;
    let frame: number;
    const fit = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => void instance.fitView({ padding: 0.15, minZoom: canvas.current!.clientWidth < 500 ? 0.8 : 0.15, maxZoom: 1 })); };
    const observer = new ResizeObserver(fit);
    observer.observe(canvas.current); fit();
    return () => { observer.disconnect(); cancelAnimationFrame(frame); };
  }, [instance, positioned]);
  const edges = useMemo(() => filtered.edges.map(edge => ({ ...edge, label: relationTypes[edge.kind],
    markerEnd: ["cites", "shared_source", "relates_to"].includes(edge.kind) ? undefined : { type: MarkerType.ArrowClosed, color: edge.kind === "contradicts" ? "#b14b53" : "#8393a5" },
    style: { stroke: edge.kind === "contradicts" ? "#b14b53" : "#a9b5c3", strokeWidth: edge.kind === "contradicts" ? 1.8 : 1.2,
      strokeDasharray: ["cites", "shared_source"].includes(edge.kind) ? "4 5" : undefined },
    labelStyle: { fill: "#556174", fontSize: 11 }, labelBgStyle: { fill: "#fff", fillOpacity: 0.92 }, labelBgPadding: [5, 3] as [number, number],
  })), [filtered]);
  return <div className="knowledge-graph"><div className="knowledge-graph-controls">
    <input aria-label="搜索知识图谱" placeholder="搜索知识与记忆" value={search} onChange={e => setSearch(e.target.value)} />
    <select aria-label="知识类型" value={type} onChange={e => setType(e.target.value)}><option value="">全部类型</option>{Object.entries(wikiTypes).filter(([key]) => graph.nodes.some(node => node.type === key)).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select>
    <label><input type="checkbox" checked={sources} onChange={e => setSources(e.target.checked)} />显示原始依据</label>
    <label><input type="checkbox" checked={shared} onChange={e => setShared(e.target.checked)} />共同依据</label>
    <label><input type="checkbox" checked={local} disabled={!selected} onChange={e => setLocal(e.target.checked)} />仅相邻节点</label>
  </div><div className="knowledge-graph-canvas" ref={canvas}>
    {!filtered.nodes.length ? <div className="collab-empty">没有匹配的知识节点</div> : <ReactFlow<KnowledgeNode> key={`${search}:${type}:${sources}:${local}`} nodes={nodes} edges={edges} nodeTypes={nodeTypes} onInit={setInstance}
      onNodesChange={onNodesChange} nodesConnectable={false} edgesFocusable={true} fitView minZoom={0.15} maxZoom={1.8}
      fitViewOptions={{ padding: 0.2, maxZoom: 1 }} onNodeClick={(_, node) => onNode(node.data.item)}
      onEdgeClick={(_, edge) => { const value = graph.edges.find(item => item.id === edge.id); if (value) onEdge(value); }}
      ariaLabelConfig={{ "controls.zoomIn.ariaLabel": "放大", "controls.zoomOut.ariaLabel": "缩小", "controls.fitView.ariaLabel": "适应画布", "controls.interactive.ariaLabel": "切换交互", "node.a11yDescription.default": "按 Enter 选择知识节点，使用方向键移动节点。" }}>
      <Background gap={24} size={1} color="#d7dee6" /><Controls showInteractive={false} />
    </ReactFlow>}
  </div><div className="knowledge-graph-legend">{Object.entries(wikiTypes).filter(([key]) => filtered.nodes.some(node => node.type === key)).map(([key, label]) => <span key={key}><i style={{ background: colors[key] }} />{label}</span>)}<span>{filtered.nodes.length} 个节点 · {filtered.edges.length} 条关联</span></div></div>;
}
