"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState, type ReactElement } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { SkillLinks, type SkillLink } from "./github-skills";
import { SettingsCard } from "./settings-shell";
import { BTN_SECONDARY_SM, FOCUS, PILL_DANGER, PILL_INFO, PILL_NEUTRAL, PILL_OK, PILL_WARN } from "./styles";

export type GraphPathStep = {
  id: string;
  name: string;
  level: string;
};

export type GraphLogEntry = {
  id?: number;
  concept_id?: string;
  task_title?: string;
  mode?: string;
  attempt?: number;
  accepted?: boolean;
  assistance_level?: string;
  attribution?: string;
  pending_retry?: boolean;
  question?: string;
  user_answer?: string;
  objective?: string;
  feedback?: string;
  created_at?: string;
};

export type GraphNode = {
  id: string;
  name: string;
  level: number;
  parent_id: string | null;
  domain_id: string;
  description: string;
  path: GraphPathStep[];
  children: string[];
  elo: number;
  score: number;
  confidence: number;
  distinct_tasks?: number;
  solo_count: number;
  assisted_count: number;
  exposure_count?: number;
  ai_count: number;
  total_interactions: number;
  needs_fresh_question?: boolean;
  what_user_knows: string;
  what_user_mistakes: string;
  dominant_attribution: string;
  last_practiced_at: string | null;
  recent_logs: GraphLogEntry[];
  provisional_count?: number;
  provisional_evidence?: { source: string; login: string; links: SkillLink[]; accepted_at: string } | null;
};

export type KnowledgeGraphPayload = {
  max_depth: number;
  domains: string[];
  nodes: GraphNode[];
  edges: { source: string; target: string; level: number; domain_id: string }[];
  summary: {
    total_nodes: number;
    domain_count: number;
    active_concepts: number;
    provisional_concepts?: number;
    distinct_tasks?: number;
    solo_count: number;
    assisted_count: number;
    exposure_count?: number;
    ai_count: number;
    total_interactions: number;
    average_elo: number;
  };
};

function attributionColor(attr: string) {
  if (attr === "solo") return "rgb(var(--w-link))";
  if (attr === "assisted") return "rgb(var(--w-warn))";
  if (attr === "exposure") return "rgb(var(--w-violet))";
  if (attr === "ai") return "rgb(var(--w-danger))";
  return "rgb(var(--w-muted))";
}

function attributionLabel(attr: string) {
  if (attr === "solo") return "Solo";
  if (attr === "assisted") return "Assisted";
  if (attr === "exposure") return "Introduced";
  if (attr === "ai") return "Needs practice";
  return "Untested";
}

function attributionPillClass(attr: string) {
  if (attr === "solo") return PILL_OK;
  if (attr === "assisted") return PILL_WARN;
  if (attr === "exposure") return PILL_INFO;
  if (attr === "ai") return PILL_DANGER;
  return PILL_NEUTRAL;
}

function assistanceLabel(level?: string) {
  if (level === "none") return "No help";
  if (level === "hint") return "Hint";
  if (level === "explanation") return "Explanation shown";
  if (level === "ai_resolved") return "Needs practice";
  return "";
}

function nodeRadius(level: number, elo: number) {
  const base = level === 0 ? 22 : level === 1 ? 16 : 12;
  const delta = ((elo - 1000) / 350) * (level === 0 ? 9 : 7);
  const minR = level === 0 ? 17 : level === 1 ? 12 : 9;
  const maxR = level === 0 ? 32 : level === 1 ? 24 : 20;
  return Math.max(minR, Math.min(maxR, Math.round((base + delta) * 10) / 10));
}

function nodeOpacity(confidence: number) {
  const clamped = Math.max(0, Math.min(1, confidence || 0));
  return Number((0.24 + 0.76 * clamped).toFixed(2));
}

function truncateText(text: string, maxLen: number) {
  if (text.length <= maxLen) return text;
  return `${text.slice(0, maxLen - 1).trim()}...`;
}

export function SkillKnowledgeGraph({ graph, userId }: { graph: KnowledgeGraphPayload; userId: string }) {
  const queryClient = useQueryClient();
  const [removing, setRemoving] = useState(false);
  const [removeFailed, setRemoveFailed] = useState(false);
  const removeProvisional = async (conceptId: string) => {
    setRemoving(true);
    setRemoveFailed(false);
    try {
      const response = await fetch(`/api/sarvam/onboarding/github/skills/${encodeURIComponent(conceptId)}`, { method: "DELETE" });
      if (!response.ok && response.status !== 404) throw new Error();
      await queryClient.invalidateQueries({ queryKey: ["world", "experience"] });
    } catch {
      setRemoveFailed(true);
    } finally {
      setRemoving(false);
    }
  };
  const [domainFilter, setDomainFilter] = useState<string>("all");
  const nodeById = useMemo(() => {
    const map: Record<string, GraphNode> = {};
    for (const node of graph.nodes) map[node.id] = node;
    return map;
  }, [graph.nodes]);

  const defaultSelectedId = useMemo(() => {
    const firstActive = graph.nodes.find((n) => n.level === 2 && n.total_interactions > 0);
    return firstActive?.id ?? graph.domains[0] ?? graph.nodes[0]?.id ?? "";
  }, [graph.nodes, graph.domains]);

  const [selectedId, setSelectedId] = useState<string>("");
  const activeId = selectedId && nodeById[selectedId] ? selectedId : defaultSelectedId;
  const selectedNode = activeId ? nodeById[activeId] : null;
  const [historyPosition, setHistoryPosition] = useState({ id: "", page: 0 });
  const historyPage = historyPosition.id === activeId ? historyPosition.page : 0;
  const history = useQuery({
    queryKey: ["world", "experience", "graph-history", userId, activeId, historyPage, graph],
    enabled: Boolean(activeId),
    queryFn: async ({ signal }): Promise<{ entries: GraphLogEntry[]; total: number }> => {
      const response = await fetch(`/api/sarvam/learning/graph/history?concept_id=${encodeURIComponent(activeId)}&limit=8&offset=${historyPage * 8}`, { signal, cache: "no-store" });
      if (!response.ok) throw new Error("Could not load practice history");
      return response.json();
    },
  });
  const domainIds = graph.domains;
  const summary = graph.summary;

  const renderRadialOverview = () => {
    const centerX = 450;
    const centerY = 310;
    const positions = domainIds.map((id, index) => ({
      node: nodeById[id],
      left: index < Math.ceil(domainIds.length / 2),
      y: 64 + (index % Math.ceil(domainIds.length / 2)) * 80,
    })).filter((item) => item.node);

    return (
      <svg viewBox="0 0 900 620" role="group" aria-label="Knowledge domains. Select a domain to explore its subtopics and concepts." className="block h-auto max-h-[42rem] w-full min-w-[48rem]">
        {positions.map(({ node, left, y }) => (
          <path key={`edge-${node.id}`} d={`M ${centerX} ${centerY} C ${left ? 360 : 540} ${centerY}, ${left ? 385 : 515} ${y}, ${left ? 300 : 600} ${y}`} fill="none" stroke={activeId === node.id ? "rgb(var(--w-link))" : "rgb(var(--w-line2))"} strokeWidth={activeId === node.id ? 2 : 1} />
        ))}
        <circle cx={centerX} cy={centerY} r={43} fill="rgb(var(--w-card))" stroke="rgb(var(--w-link))" strokeWidth={1.5} />
        <text x={centerX} y={centerY - 1} textAnchor="middle" fontSize={14} fontWeight={700} fill="rgb(var(--w-strong))">Your skills</text>
        <text x={centerX} y={centerY + 17} textAnchor="middle" fontSize={10} fill="rgb(var(--w-muted))">{domainIds.length} domains</text>
        {positions.map(({ node, left, y }) => {
          const x = left ? 300 : 600;
          const labelX = left ? 44 : 640;
          const selected = activeId === node.id;
          const words = node.name.split(" ");
          const lines: string[] = [""];
          for (const word of words) {
            const last = lines.length - 1;
            if ((lines[last] + " " + word).trim().length > 28 && lines[last]) lines.push(word);
            else lines[last] = (lines[last] + " " + word).trim();
          }
          return (
            <g key={node.id} role="button" tabIndex={0} aria-label={`Explore ${node.name}`} className="group cursor-pointer outline-hidden" onClick={() => { setSelectedId(node.id); setDomainFilter(node.id); }} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setSelectedId(node.id); setDomainFilter(node.id); } }}>
              <rect x={left ? 24 : 566} y={y - 32} width={310} height={64} rx={12} fill="rgb(var(--w-card))" stroke={selected ? "rgb(var(--w-link))" : "rgb(var(--w-line))"} strokeWidth={selected ? 1.5 : 1} className="group-hover:stroke-w-link group-focus-visible:stroke-w-link" />
              <circle cx={x} cy={y} r={nodeRadius(0, node.elo) * 0.72} fill={attributionColor(node.dominant_attribution)} fillOpacity={nodeOpacity(node.confidence)} stroke={selected ? "rgb(var(--w-link))" : "rgb(var(--w-muted))"} strokeWidth={1.2} />
              <text x={labelX} y={y - (lines.length > 1 ? 11 : 5)} fontSize={12} fontWeight={600} fill="rgb(var(--w-strong))">
                {lines.map((line, index) => <tspan key={index} x={labelX} dy={index === 0 ? 0 : 15}>{line}</tspan>)}
              </text>
              <text x={labelX} y={y + 21} fontSize={10} fill="rgb(var(--w-muted))">{node.total_interactions > 0 ? `Rating ${node.elo} · ${Math.round(node.confidence * 100)}% confidence` : `${node.children.length} subtopics · ${node.provisional_count ? `${node.provisional_count} from GitHub` : "Not assessed yet"}`}</text>
              <title>{node.name}. Select to explore subtopics and concepts.</title>
            </g>
          );
        })}
      </svg>
    );
  };

  const renderDomainTree = (domNode: GraphNode) => {
    const subIds = domNode.children;
    const leafGroups = subIds.map((sid) => {
      const sub = nodeById[sid];
      return (sub?.children ?? []).map((cid) => nodeById[cid]).filter((n): n is GraphNode => Boolean(n));
    });
    const totalLeaves = leafGroups.reduce((acc, list) => acc + Math.max(1, list.length), 0);
    const rowStep = 46;
    const svgH = Math.max(420, totalLeaves * rowStep + 56);
    const svgW = 840;
    const domX = 105;
    const domY = Math.round(svgH / 2);
    const subX = 335;
    const leafX = 575;

    const edges: ReactElement[] = [];
    const nodes: ReactElement[] = [];
    let cursorY = 38;

    const pushNode = (node: GraphNode, x: number, y: number, anchor: "start" | "middle" | "end", lDx: number, lDy: number) => {
      const r = nodeRadius(node.level, node.elo);
      const isSelected = activeId === node.id;
      nodes.push(
        <g
          key={node.id}
          role="button"
          tabIndex={0}
          aria-label={`${node.name}, skill rating ${node.elo}, confidence ${Math.round(node.confidence * 100)}%`}
          className="group cursor-pointer outline-hidden focus-visible:[&>circle]:stroke-w-link"
          onClick={() => setSelectedId(node.id)}
          onKeyDown={(ev) => {
            if (ev.key === "Enter" || ev.key === " ") {
              ev.preventDefault();
              setSelectedId(node.id);
            }
          }}
        >
          {isSelected && (
            <circle cx={x} cy={y} r={r + 5} fill="none" stroke="rgb(var(--w-line2))" strokeWidth={2} strokeDasharray="4 3" />
          )}
          <circle
            cx={x}
            cy={y}
            r={r}
            fill={attributionColor(node.dominant_attribution)}
            fillOpacity={nodeOpacity(node.confidence)}
            stroke="rgb(var(--w-line2))"
            strokeWidth={isSelected ? 3.2 : 2}
          />
          <text x={x + lDx} y={y + lDy} textAnchor={anchor} fontSize={11.5} fontWeight={700} fill="rgb(var(--w-strong))">
            {truncateText(node.name, node.level === 2 ? 28 : 22)}
          </text>
          <text x={x + lDx} y={y + lDy + 12} textAnchor={anchor} fontSize={9.5} fontWeight={600} fill="rgb(var(--w-muted))">
            {node.total_interactions > 0 ? `Rating ${node.elo} · ${Math.round(node.confidence * 100)}%` : node.provisional_count ? "From GitHub · Untested" : "Untested"}
          </text>
        </g>
      );
    };

    subIds.forEach((sid, sIdx) => {
      const sub = nodeById[sid];
      if (!sub) return;
      const leaves = leafGroups[sIdx];
      const leafYs: number[] = [];
      if (leaves.length) {
        leaves.forEach(() => {
          leafYs.push(cursorY);
          cursorY += rowStep;
        });
      } else {
        leafYs.push(cursorY);
        cursorY += rowStep;
      }
      const subY = Math.round((leafYs[0] + leafYs[leafYs.length - 1]) / 2);

      edges.push(
        <path
          key={`p-${domNode.id}-${sub.id}`}
          d={`M ${domX} ${domY} C ${domX + 110} ${domY}, ${subX - 110} ${subY}, ${subX} ${subY}`}
          fill="none"
          stroke={sub.total_interactions > 0 ? "rgb(var(--w-muted))" : "rgb(var(--w-line))"}
          strokeWidth={sub.total_interactions > 0 ? 2 : 1.5}
        />
      );

      leaves.forEach((leaf, lIdx) => {
        const ly = leafYs[lIdx];
        edges.push(
          <path
            key={`p-${sub.id}-${leaf.id}`}
            d={`M ${subX} ${subY} C ${subX + 105} ${subY}, ${leafX - 105} ${ly}, ${leafX} ${ly}`}
            fill="none"
            stroke={leaf.total_interactions > 0 ? "rgb(var(--w-muted))" : "rgb(var(--w-line))"}
            strokeWidth={leaf.total_interactions > 0 ? 2 : 1.4}
          />
        );
        pushNode(leaf, leafX, ly, "start", 22, -2);
      });

      pushNode(sub, subX, subY, "middle", 0, -24);
    });

    pushNode(domNode, domX, domY, "middle", 0, 40);

    return (
      <svg
        viewBox={`0 0 ${svgW} ${svgH}`}
        role="group"
        aria-label={`${domNode.name} 3-level skill hierarchy`}
        className="block h-auto w-full min-w-[52.5rem]"
      >
        <g>{edges}</g>
        <g>{nodes}</g>
      </svg>
    );
  };

  const zoomedDomain = domainFilter !== "all" ? nodeById[domainFilter] : null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className={PILL_NEUTRAL}>{summary.domain_count} Domains · {summary.total_nodes} topics and concepts</span>
        <span className={PILL_INFO}>Active concepts: {summary.active_concepts}</span>
        <span className={PILL_NEUTRAL}>Average skill rating: {summary.average_elo}</span>
        <span className={PILL_OK}>Solo: {summary.solo_count}</span>
        <span className={PILL_WARN}>Assisted: {summary.assisted_count}</span>
        <span className={PILL_INFO}>Introduced: {summary.exposure_count ?? 0}</span>
        <span className={PILL_DANGER}>Needs practice: {summary.ai_count}</span>
        {Boolean(summary.provisional_concepts) && <span className={PILL_NEUTRAL}>Provisional from GitHub: {summary.provisional_concepts}</span>}
      </div>

      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter knowledge graph by domain">
        <button
          type="button"
          aria-pressed={domainFilter === "all"}
          onClick={() => setDomainFilter("all")}
          className={`rounded-full border border-w-line px-2.5 py-1 text-w-xs font-semibold transition-colors motion-reduce:transition-none ${FOCUS} ${domainFilter === "all" ? "bg-w-invert text-w-oninvert" : "bg-w-field text-w-text hover:bg-w-sand"}`}
        >
          All {domainIds.length} domains
        </button>
        {domainIds.map((domId) => {
          const dom = nodeById[domId];
          if (!dom) return null;
          const active = domainFilter === domId;
          return (
            <button
              key={dom.id}
              type="button"
              aria-pressed={active}
              onClick={() => {
                setDomainFilter(dom.id);
                setSelectedId(dom.id);
              }}
              className={`rounded-full border border-w-line px-2.5 py-1 text-w-xs font-semibold transition-colors motion-reduce:transition-none ${FOCUS} ${active ? "bg-w-invert text-w-oninvert" : "bg-w-field text-w-text hover:bg-w-sand"}`}
            >
              {dom.name}{dom.total_interactions > 0 ? ` (${dom.elo})` : ""}
            </button>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-lg border border-w-line bg-w-field px-3 py-2 text-w-xs text-w-text">
        <span className="inline-flex items-center gap-1.5 font-semibold"><span className="inline-block h-2.5 w-2.5 rounded-full border border-w-line2 bg-w-link" />Solo (independent 1st try)</span>
        <span className="inline-flex items-center gap-1.5 font-semibold"><span className="inline-block h-2.5 w-2.5 rounded-full border border-w-line2 bg-w-warn" />Assisted (hint only)</span>
        <span className="inline-flex items-center gap-1.5 font-semibold"><span className="inline-block h-2.5 w-2.5 rounded-full border border-w-line2 bg-w-violet" />Introduced (explanation shown)</span>
        <span className="inline-flex items-center gap-1.5 font-semibold"><span className="inline-block h-2.5 w-2.5 rounded-full border border-w-line2 bg-w-danger" />Needs more practice</span>
        <span className="inline-flex items-center gap-1.5 font-semibold"><span className="inline-block h-2.5 w-2.5 rounded-full border border-w-line2 bg-w-muted opacity-45" />Untested</span>
        <span className="text-w-muted">Size shows skill rating; colour strength shows confidence</span>
      </div>

      <div className="overflow-x-auto rounded-xl border border-w-line bg-w-paper p-3">
        {zoomedDomain ? renderDomainTree(zoomedDomain) : renderRadialOverview()}
      </div>

      {selectedNode && (
        <SettingsCard>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="text-w-xs font-semibold text-w-muted">
                {selectedNode.path.map((step) => step.name).join(" › ")}
              </p>
              <h4 className="mt-0.5 text-base font-semibold text-w-strong">{selectedNode.name}</h4>
              {selectedNode.description && <p className="mt-1 text-w-xs text-w-muted">{selectedNode.description}</p>}
            </div>
            <div className="flex flex-wrap gap-2">
              {domainFilter === "all" && selectedNode.domain_id && (
                <button
                  type="button"
                  className={BTN_SECONDARY_SM}
                  onClick={() => setDomainFilter(selectedNode.domain_id)}
                >
                  Zoom into {nodeById[selectedNode.domain_id]?.name ?? selectedNode.domain_id}
                </button>
              )}
              {domainFilter !== "all" && (
                <button type="button" className={BTN_SECONDARY_SM} onClick={() => setDomainFilter("all")}>
                  Back to all domains
                </button>
              )}
            </div>
          </div>

          <div className="mt-3 flex flex-wrap gap-2">
            <span className={PILL_NEUTRAL}>{["Domain", "Topic", "Concept"][selectedNode.level] ?? "Concept"}</span>
            <span className={PILL_INFO}>Skill rating {selectedNode.elo}</span>
            <span className={PILL_NEUTRAL}>
              Confidence {Math.round(selectedNode.confidence * 100)}%
              {typeof selectedNode.distinct_tasks === "number" ? ` (${selectedNode.distinct_tasks} task${selectedNode.distinct_tasks === 1 ? "" : "s"})` : ""}
            </span>
            <span className={PILL_OK}>Solo: {selectedNode.solo_count}</span>
            <span className={PILL_WARN}>Assisted: {selectedNode.assisted_count}</span>
            <span className={PILL_INFO}>Introduced: {selectedNode.exposure_count ?? 0}</span>
            <span className={PILL_DANGER}>Needs practice: {selectedNode.ai_count}</span>
            {selectedNode.needs_fresh_question && (
              <span className={PILL_WARN}>Fresh unaided question needed for mastery</span>
            )}
          </div>

          {selectedNode.provisional_evidence && (
            <div className="mt-4 rounded-lg border border-dashed border-w-line2 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-w-xs font-semibold text-w-strong">Provisional, from GitHub</p>
                <button type="button" disabled={removing} className={BTN_SECONDARY_SM} onClick={() => void removeProvisional(selectedNode.id)}>Remove</button>
              </div>
              <p className="mt-1 text-w-xs text-w-muted">You have worked with this in a repository. It does not count toward your skill rating.</p>
              <SkillLinks links={selectedNode.provisional_evidence.links} />
              {removeFailed && <p role="alert" className="mt-1 text-w-xs text-w-danger">Could not remove it. Try again.</p>}
            </div>
          )}

          <div className="mt-4 grid gap-3 @xl:grid-cols-2">
            <div className="rounded-lg border border-w-line bg-w-field p-3">
              <p className="text-w-xs font-semibold text-w-strong">What your answers demonstrate</p>
              <p className="mt-1 break-words text-w-sm text-w-text">{selectedNode.what_user_knows}</p>
            </div>
            <div className="rounded-lg border border-w-line bg-w-field p-3">
              <p className="text-w-xs font-semibold text-w-strong">Mistakes and explanations needed</p>
              <p className="mt-1 break-words text-w-sm text-w-text">{selectedNode.what_user_mistakes}</p>
            </div>
          </div>

          <div className="mt-4">
            <p className="text-w-xs font-semibold text-w-strong">
              Related task history ({history.data?.total ?? "…"})
            </p>
            {history.isPending ? <p className="mt-2 text-w-xs text-w-muted">Loading practice history…</p> : history.isError ? <button type="button" className={BTN_SECONDARY_SM} onClick={() => history.refetch()}>Retry loading history</button> : !history.data?.entries.length ? (
              <p className="mt-1 text-w-xs text-w-muted">
                No practice recorded here yet. Classroom tasks for this topic and its concepts will appear here.
              </p>
            ) : (
              <div className="mt-2 space-y-2">
                {history.data.entries.map((entry, index) => (
                  <div key={`${entry.id ?? index}-${entry.created_at ?? index}`} className="rounded-lg border border-w-line bg-w-paper p-2.5 text-w-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className={attributionPillClass(entry.attribution ?? "")}>
                          {attributionLabel(entry.attribution ?? "")}
                        </span>
                        <span className={PILL_NEUTRAL}>
                          {entry.mode === "assist" || entry.mode === "partial_assist" ? "Assist" : "You Lead"} · Try {entry.attempt ?? 1}
                        </span>
                        {assistanceLabel(entry.assistance_level) && (
                          <span className={PILL_NEUTRAL}>{assistanceLabel(entry.assistance_level)}</span>
                        )}
                        <span className="text-w-muted">
                          {entry.pending_retry ? "Incorrect (retry pending)" : entry.accepted ? "Correct" : "Incorrect / explained"}
                        </span>
                      </div>
                      {entry.task_title && <span className="text-w-muted">{entry.task_title}</span>}
                    </div>
                    {entry.objective && <p className="mt-1.5 text-w-text">Focus: {entry.objective}</p>}
                    {entry.user_answer && <p className="mt-1 break-words text-w-muted">Answer: {truncateText(entry.user_answer, 180)}</p>}
                    {entry.feedback && <p className="mt-1 break-words text-w-muted">Note: {truncateText(entry.feedback, 180)}</p>}
                  </div>
                ))}
              </div>
            )}
            {history.data && history.data.total > 8 && <nav aria-label="Practice history pages" className="mt-3 flex items-center gap-3"><button type="button" className={BTN_SECONDARY_SM} disabled={historyPage === 0} onClick={() => setHistoryPosition({ id: activeId, page: historyPage - 1 })}>Previous</button><span className="text-w-xs text-w-muted" aria-live="polite">Page {historyPage + 1} of {Math.ceil(history.data.total / 8)}</span><button type="button" className={BTN_SECONDARY_SM} disabled={(historyPage + 1) * 8 >= history.data.total} onClick={() => setHistoryPosition({ id: activeId, page: historyPage + 1 })}>Next</button></nav>}
          </div>
        </SettingsCard>
      )}
    </div>
  );
}
