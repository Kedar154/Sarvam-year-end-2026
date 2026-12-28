"use client";

import { useMemo, useState, type ReactElement } from "react";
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
  if (attr === "solo") return "#0fa3a3";
  if (attr === "assisted") return "#d99a26";
  if (attr === "exposure") return "#5c7cfa";
  if (attr === "ai") return "#c44d42";
  return "#c9b896";
}

function attributionLabel(attr: string) {
  if (attr === "solo") return "Solo";
  if (attr === "assisted") return "Assisted";
  if (attr === "exposure") return "Exposure";
  if (attr === "ai") return "AI";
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
  if (level === "ai_resolved") return "AI resolved";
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

export function SkillKnowledgeGraph({ graph }: { graph: KnowledgeGraphPayload }) {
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
  const domainIds = graph.domains;
  const summary = graph.summary;

  const renderRadialOverview = () => {
    const w = 900;
    const h = 580;
    const cx = 450;
    const cy = 290;
    const domRx = 250;
    const domRy = 172;
    const subRx = 355;
    const subRy = 238;
    const leafRx = 415;
    const leafRy = 266;

    const edges: ReactElement[] = [];
    const subNodes: ReactElement[] = [];
    const leafNodes: ReactElement[] = [];
    const domNodes: ReactElement[] = [];

    domainIds.forEach((domId, idx) => {
      const dom = nodeById[domId];
      if (!dom) return;
      const angle = -Math.PI / 2 + (idx * 2 * Math.PI) / Math.max(1, domainIds.length);
      const dx = Math.round(cx + domRx * Math.cos(angle));
      const dy = Math.round(cy + domRy * Math.sin(angle));

      edges.push(
        <line
          key={`e-hub-${dom.id}`}
          x1={cx}
          y1={cy}
          x2={dx}
          y2={dy}
          stroke={dom.total_interactions > 0 ? "rgb(var(--w-muted))" : "rgb(var(--w-line))"}
          strokeWidth={dom.total_interactions > 0 ? 2 : 1.4}
        />
      );

      dom.children.forEach((subId, sIdx) => {
        const sub = nodeById[subId];
        if (!sub) return;
        const spread = (sIdx - (dom.children.length - 1) / 2) * 0.14;
        const sAngle = angle + spread;
        const sx = Math.round(cx + subRx * Math.cos(sAngle));
        const sy = Math.round(cy + subRy * Math.sin(sAngle));

        edges.push(
          <line
            key={`e-${dom.id}-${sub.id}`}
            x1={dx}
            y1={dy}
            x2={sx}
            y2={sy}
            stroke={sub.total_interactions > 0 ? "rgb(var(--w-muted))" : "rgb(var(--w-line))"}
            strokeWidth={sub.total_interactions > 0 ? 1.8 : 1.1}
          />
        );

        const subR = Math.max(6.5, Math.round(nodeRadius(1, sub.elo) * 0.56));
        subNodes.push(
          <g
            key={sub.id}
            role="button"
            tabIndex={0}
            aria-label={`${sub.name}, Elo ${sub.elo}`}
            className="cursor-pointer outline-hidden"
            onClick={() => setSelectedId(sub.id)}
            onKeyDown={(ev) => {
              if (ev.key === "Enter" || ev.key === " ") {
                ev.preventDefault();
                setSelectedId(sub.id);
              }
            }}
          >
            <circle
              cx={sx}
              cy={sy}
              r={subR}
              fill={attributionColor(sub.dominant_attribution)}
              fillOpacity={nodeOpacity(sub.confidence)}
              stroke="rgb(var(--w-ink))"
              strokeWidth={activeId === sub.id ? 3 : 1.6}
            />
            <title>{`${dom.name} -> ${sub.name} (Elo ${sub.elo}, confidence ${Math.round(sub.confidence * 100)}%)`}</title>
          </g>
        );

        const activeLeaves = sub.children
          .map((cid) => nodeById[cid])
          .filter((c): c is GraphNode => Boolean(c && c.total_interactions > 0));

        activeLeaves.forEach((leaf, lIdx) => {
          const lAngle = sAngle + (lIdx - (activeLeaves.length - 1) / 2) * 0.06;
          const lx = Math.max(22, Math.min(w - 22, Math.round(cx + leafRx * Math.cos(lAngle))));
          const ly = Math.max(20, Math.min(h - 20, Math.round(cy + leafRy * Math.sin(lAngle))));

          edges.push(
            <line
              key={`e-${sub.id}-${leaf.id}`}
              x1={sx}
              y1={sy}
              x2={lx}
              y2={ly}
              stroke="rgb(var(--w-muted))"
              strokeWidth={1.6}
            />
          );

          leafNodes.push(
            <g
              key={leaf.id}
              role="button"
              tabIndex={0}
              aria-label={`${leaf.name}, Elo ${leaf.elo}`}
              className="cursor-pointer outline-hidden"
              onClick={() => setSelectedId(leaf.id)}
              onKeyDown={(ev) => {
                if (ev.key === "Enter" || ev.key === " ") {
                  ev.preventDefault();
                  setSelectedId(leaf.id);
                }
              }}
            >
              <circle
                cx={lx}
                cy={ly}
                r={Math.max(5.5, Math.round(nodeRadius(2, leaf.elo) * 0.6))}
                fill={attributionColor(leaf.dominant_attribution)}
                fillOpacity={nodeOpacity(leaf.confidence)}
                stroke="rgb(var(--w-ink))"
                strokeWidth={activeId === leaf.id ? 3 : 1.5}
              />
              <title>{`${dom.name} -> ${sub.name} -> ${leaf.name} (Elo ${leaf.elo})`}</title>
            </g>
          );
        });
      });

      const r = nodeRadius(0, dom.elo);
      const anchor = Math.cos(angle) > 0.2 ? "start" : Math.cos(angle) < -0.2 ? "end" : "middle";
      const lDx = anchor === "start" ? r + 7 : anchor === "end" ? -(r + 7) : 0;
      const lDy = anchor === "middle" ? (Math.sin(angle) < 0 ? -(r + 16) : r + 16) : -2;
      const isSelected = activeId === dom.id;

      domNodes.push(
        <g
          key={dom.id}
          role="button"
          tabIndex={0}
          aria-label={`${dom.name}, Elo ${dom.elo}, confidence ${Math.round(dom.confidence * 100)}%`}
          className="cursor-pointer outline-hidden"
          onClick={() => setSelectedId(dom.id)}
          onKeyDown={(ev) => {
            if (ev.key === "Enter" || ev.key === " ") {
              ev.preventDefault();
              setSelectedId(dom.id);
            }
          }}
        >
          {isSelected && (
            <circle
              cx={dx}
              cy={dy}
              r={r + 5}
              fill="none"
              stroke="rgb(var(--w-ink))"
              strokeWidth={2}
              strokeDasharray="4 3"
            />
          )}
          <circle
            cx={dx}
            cy={dy}
            r={r}
            fill={attributionColor(dom.dominant_attribution)}
            fillOpacity={nodeOpacity(dom.confidence)}
            stroke="rgb(var(--w-ink))"
            strokeWidth={isSelected ? 3.2 : 2}
          />
          <text
            x={dx + lDx}
            y={dy + lDy}
            textAnchor={anchor}
            fontSize={11}
            fontWeight={700}
            fill="rgb(var(--w-ink))"
          >
            {truncateText(dom.name, 20)}
          </text>
          <text
            x={dx + lDx}
            y={dy + lDy + 12}
            textAnchor={anchor}
            fontSize={9.5}
            fontWeight={600}
            fill="rgb(var(--w-muted))"
          >
            {dom.total_interactions > 0 ? `Elo ${dom.elo} · ${Math.round(dom.confidence * 100)}%` : "Untested"}
          </text>
        </g>
      );
    });

    return (
      <svg
        viewBox={`0 0 ${w} ${h}`}
        role="img"
        aria-label={`Overview of all ${domainIds.length} knowledge domains branching to subtopics and active concepts`}
        className="block h-auto w-full min-w-[540px]"
      >
        <g>{edges}</g>
        <circle cx={cx} cy={cy} r={30} fill="rgb(var(--w-card))" stroke="rgb(var(--w-ink))" strokeWidth={2} />
        <text x={cx} y={cy + 4} textAnchor="middle" fontSize={11.5} fontWeight={800} fill="rgb(var(--w-ink))">
          KALO
        </text>
        <g>{subNodes}</g>
        <g>{leafNodes}</g>
        <g>{domNodes}</g>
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
          aria-label={`${node.name}, Elo ${node.elo}, confidence ${Math.round(node.confidence * 100)}%`}
          className="cursor-pointer outline-hidden"
          onClick={() => setSelectedId(node.id)}
          onKeyDown={(ev) => {
            if (ev.key === "Enter" || ev.key === " ") {
              ev.preventDefault();
              setSelectedId(node.id);
            }
          }}
        >
          {isSelected && (
            <circle cx={x} cy={y} r={r + 5} fill="none" stroke="rgb(var(--w-ink))" strokeWidth={2} strokeDasharray="4 3" />
          )}
          <circle
            cx={x}
            cy={y}
            r={r}
            fill={attributionColor(node.dominant_attribution)}
            fillOpacity={nodeOpacity(node.confidence)}
            stroke="rgb(var(--w-ink))"
            strokeWidth={isSelected ? 3.2 : 2}
          />
          <text x={x + lDx} y={y + lDy} textAnchor={anchor} fontSize={11.5} fontWeight={700} fill="rgb(var(--w-ink))">
            {truncateText(node.name, node.level === 2 ? 28 : 22)}
          </text>
          <text x={x + lDx} y={y + lDy + 12} textAnchor={anchor} fontSize={9.5} fontWeight={600} fill="rgb(var(--w-muted))">
            {node.total_interactions > 0 ? `Elo ${node.elo} · ${Math.round(node.confidence * 100)}%` : "Untested"}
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
        role="img"
        aria-label={`${domNode.name} 3-level skill hierarchy`}
        className="block h-auto w-full min-w-[540px]"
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
        <span className={PILL_NEUTRAL}>{summary.domain_count} Domains · {summary.total_nodes} Nodes · Depth {graph.max_depth}</span>
        <span className={PILL_INFO}>Active concepts: {summary.active_concepts}</span>
        <span className={PILL_NEUTRAL}>Avg Elo: {summary.average_elo}</span>
        <span className={PILL_OK}>Solo: {summary.solo_count}</span>
        <span className={PILL_WARN}>Assisted: {summary.assisted_count}</span>
        <span className={PILL_INFO}>Exposure: {summary.exposure_count ?? 0}</span>
        <span className={PILL_DANGER}>AI: {summary.ai_count}</span>
      </div>

      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter knowledge graph by domain">
        <button
          type="button"
          aria-pressed={domainFilter === "all"}
          onClick={() => setDomainFilter("all")}
          className={`rounded-full border-2 border-w-ink px-2.5 py-1 text-w-xs font-semibold transition-colors motion-reduce:transition-none ${FOCUS} ${domainFilter === "all" ? "bg-w-invert text-w-oninvert" : "bg-w-field text-w-text hover:bg-w-sand"}`}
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
              className={`rounded-full border-2 border-w-ink px-2.5 py-1 text-w-xs font-semibold transition-colors motion-reduce:transition-none ${FOCUS} ${active ? "bg-w-invert text-w-oninvert" : "bg-w-field text-w-text hover:bg-w-sand"}`}
            >
              {dom.name}{dom.total_interactions > 0 ? ` (${dom.elo})` : ""}
            </button>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-lg border border-w-line bg-w-field px-3 py-2 text-w-xs text-w-text">
        <span className="inline-flex items-center gap-1.5 font-semibold"><span className="inline-block h-2.5 w-2.5 rounded-full border border-w-ink bg-[#0fa3a3]" />Solo (independent 1st try)</span>
        <span className="inline-flex items-center gap-1.5 font-semibold"><span className="inline-block h-2.5 w-2.5 rounded-full border border-w-ink bg-[#d99a26]" />Assisted (hint only)</span>
        <span className="inline-flex items-center gap-1.5 font-semibold"><span className="inline-block h-2.5 w-2.5 rounded-full border border-w-ink bg-[#5c7cfa]" />Exposure (after explanation, no Elo gain)</span>
        <span className="inline-flex items-center gap-1.5 font-semibold"><span className="inline-block h-2.5 w-2.5 rounded-full border border-w-ink bg-[#c44d42]" />AI (mistake / explained)</span>
        <span className="inline-flex items-center gap-1.5 font-semibold"><span className="inline-block h-2.5 w-2.5 rounded-full border border-w-ink bg-[#c9b896] opacity-45" />Untested</span>
        <span className="text-w-muted">Size = Elo · Opacity = Confidence</span>
      </div>

      <div className="overflow-x-auto rounded-xl border-2 border-w-ink bg-w-paper p-2">
        {zoomedDomain ? renderDomainTree(zoomedDomain) : renderRadialOverview()}
      </div>

      {selectedNode && (
        <SettingsCard>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="text-w-xs font-semibold text-w-muted">
                {selectedNode.path.map((step) => step.name).join(" -> ")}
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
            <span className={PILL_NEUTRAL}>Level {selectedNode.level}</span>
            <span className={PILL_INFO}>Elo {selectedNode.elo}</span>
            <span className={PILL_NEUTRAL}>
              Confidence {Math.round(selectedNode.confidence * 100)}%
              {typeof selectedNode.distinct_tasks === "number" ? ` (${selectedNode.distinct_tasks} task${selectedNode.distinct_tasks === 1 ? "" : "s"})` : ""}
            </span>
            <span className={PILL_OK}>Solo: {selectedNode.solo_count}</span>
            <span className={PILL_WARN}>Assisted: {selectedNode.assisted_count}</span>
            <span className={PILL_INFO}>Exposure: {selectedNode.exposure_count ?? 0}</span>
            <span className={PILL_DANGER}>AI: {selectedNode.ai_count}</span>
            {selectedNode.needs_fresh_question && (
              <span className={PILL_WARN}>Fresh unaided question needed for mastery</span>
            )}
          </div>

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
              Concept interaction log ({selectedNode.recent_logs.length})
            </p>
            {selectedNode.recent_logs.length === 0 ? (
              <p className="mt-1 text-w-xs text-w-muted">
                No interactions recorded for this concept yet. Complete a task in Classroom to track concept history.
              </p>
            ) : (
              <div className="mt-2 space-y-2">
                {selectedNode.recent_logs.slice(0, 8).map((entry, index) => (
                  <div key={`${entry.id ?? index}-${entry.created_at ?? index}`} className="rounded-lg border border-w-line bg-w-paper p-2.5 text-w-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className={attributionPillClass(entry.attribution ?? "ai")}>
                          {attributionLabel(entry.attribution ?? "ai")}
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
                      {entry.task_title && <span className="text-w-muted">{truncateText(entry.task_title, 48)}</span>}
                    </div>
                    {entry.objective && <p className="mt-1.5 text-w-text">Focus: {entry.objective}</p>}
                    {entry.user_answer && <p className="mt-1 break-words text-w-muted">Answer: {truncateText(entry.user_answer, 180)}</p>}
                    {entry.feedback && <p className="mt-1 break-words text-w-muted">Note: {truncateText(entry.feedback, 180)}</p>}
                  </div>
                ))}
              </div>
            )}
          </div>
        </SettingsCard>
      )}
    </div>
  );
}
