"use client";

import { useQuery } from "@tanstack/react-query";
import { lokaApi, useWorldEvent } from "./loka-client";
import { useCallback, useState } from "react";
import { SettingsCard, SettingsGroup } from "./settings-shell";
import { ErrorState } from "./error-ui";
import { Shimmer } from "./shimmer";
import { BTN_SECONDARY_SM } from "./styles";
import { GithubSkills } from "./github-skills";
import { SkillKnowledgeGraph, type KnowledgeGraphPayload } from "./skill-knowledge-graph";

type Assessment = {
  timestamp: string;
  previous_skill: number;
  new_skill: number;
  source: string;
  evidence_excerpt: string;
};

type Skill = {
  topic: string;
  skill_score: number;
  confidence_score: number;
  times_worked_on: number;
  history: Assessment[];
};

type SkillProfile = {
  user_id: string;
  company_work_summary: string;
  personal_work_summary: string;
  topics: Record<string, Skill>;
};

type TaskLearning = {
  skills: Record<string, { tasks_practiced: number; independent_successes: number; assisted_successes: number; learning_exposures?: number; needs_practice: number }>;
  contributions: { lesson_id: string; task_id: string | null; task_title: string; skill_id: string; skill_name: string; mode: string; outcome: string; support: string; summary: string; updated_at: string }[];
};

async function skillsFor(userId: string, signal: AbortSignal): Promise<SkillProfile> {
  const response = await fetch(`/api/sarvam/skills/${encodeURIComponent(userId)}`, { cache: "no-store", signal });
  if (!response.ok) throw new Error("Could not load skill assessments");
  const profile: SkillProfile = await response.json();
  if (profile.user_id !== userId) throw new Error("Skill profile does not match your account");
  return profile;
}

function dateLabel(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Date unavailable" : date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function ExperiencePage({ userId }: { userId: string }) {
  const [taskPage, setTaskPage] = useState(0);
  const learning = useQuery({
    queryKey: ["world", "experience", userId, "learning"],
    queryFn: async () => {
      const [progress, cards] = await Promise.all([lokaApi.progress(), lokaApi.challenges()]);
      const details = await Promise.all(cards.filter((card) => card.attempts > 0).map((card) => lokaApi.challenge(card.id)));
      const attempts = details.flatMap((detail) => detail.attempts.filter((attempt) => attempt.user_id === userId).map((attempt) => ({ ...attempt, title: detail.card.title, skill: detail.card.skill })));
      return { progress, attempts: attempts.sort((a, b) => b.created_at.localeCompare(a.created_at)) };
    },
  });
  const skills = useQuery({ queryKey: ["world", "experience", userId, "skills"], queryFn: ({ signal }) => skillsFor(userId, signal) });
  const taskLearning = useQuery({ queryKey: ["world", "experience", userId, "task-learning", taskPage], queryFn: async ({ signal }): Promise<TaskLearning> => {
    const response = await fetch(`/api/sarvam/learning/history?limit=20&offset=${taskPage * 20}`, { cache: "no-store", signal });
    if (!response.ok) throw new Error("Could not load task learning history");
    return response.json();
  } });
  const knowledgeGraph = useQuery({ queryKey: ["world", "experience", userId, "knowledge-graph"], queryFn: async ({ signal }): Promise<KnowledgeGraphPayload> => {
    const response = await fetch("/api/sarvam/learning/graph", { cache: "no-store", signal });
    if (response.ok) return response.json();
    const fallback = await fetch(`/api/sarvam/skills/graph/${encodeURIComponent(userId)}`, { cache: "no-store", signal });
    if (!fallback.ok) throw new Error("Could not load skill knowledge graph");
    return fallback.json();
  } });
  const refresh = useCallback(() => {
    void learning.refetch();
    void skills.refetch();
    void taskLearning.refetch();
    void knowledgeGraph.refetch();
  }, [learning.refetch, skills.refetch, taskLearning.refetch, knowledgeGraph.refetch]);
  useWorldEvent(useCallback((event) => {
    if (["challenge.graded", "challenge.submitted", "adventure.completed", "practice.updated"].includes(event.type)) refresh();
  }, [refresh]));
  const progress = learning.data?.progress;
  const profile = skills.data;
  const topics = Object.values(profile?.topics ?? {}).sort((a, b) => a.topic.localeCompare(b.topic));
  const names = Array.from(new Set([...Object.keys(progress?.skills ?? {}), ...topics.map((topic) => topic.topic)])).sort();
  const assessments = topics.flatMap((topic) => topic.history.map((entry, index) => ({ ...entry, topic: topic.topic, index }))).sort((a, b) => b.timestamp.localeCompare(a.timestamp));
  return (
    <div className="space-y-8">
      <SettingsGroup title="Experience" description="Your skills and the learning work you have submitted. Coding tasks completed by agents do not count as your practice." action={<button type="button" className={BTN_SECONDARY_SM} disabled={learning.isFetching || skills.isFetching || knowledgeGraph.isFetching} onClick={refresh}>Refresh</button>}>
        {learning.isPending ? <Shimmer>Loading your experience</Shimmer> : learning.isError ? <ErrorState title="Could not load your learning record" onRetry={() => learning.refetch()} /> : progress && (
          <div className="grid grid-cols-2 gap-3 @2xl:grid-cols-4">
            {[{ label: "Total XP", value: progress.xp }, { label: "Level", value: progress.level }, { label: "Challenges solved", value: progress.solved }, { label: "Practice attempts", value: progress.attempts }].map(({ label, value }) => <SettingsCard key={label}><p className="text-w-xs text-w-muted">{label}</p><p className="mt-2 text-2xl font-semibold tabular-nums text-w-strong">{value}</p></SettingsCard>)}
          </div>
        )}
      </SettingsGroup>
      <SettingsGroup title="Your skill map" description="Explore a domain, topic, or concept to see related tasks and practice. Larger circles reflect skill ratings; stronger colours mean more evidence.">
        {knowledgeGraph.isPending && <Shimmer>Loading skill knowledge graph</Shimmer>}
        {knowledgeGraph.isError && <ErrorState title="Skill knowledge graph is unavailable" onRetry={() => knowledgeGraph.refetch()} />}
        {knowledgeGraph.data && <SkillKnowledgeGraph graph={knowledgeGraph.data} userId={userId} />}
      </SettingsGroup>
      <SettingsGroup title="Skills from GitHub" description="Suggest skills from your public repositories. They stay provisional until you practice them in Classroom.">
        <SettingsCard><GithubSkills /></SettingsCard>
      </SettingsGroup>
      <SettingsGroup title="Learning through tasks" description="Concepts you discussed in Classroom, recorded once per task and skill. Assisted practice and independent verification are kept separate.">
        {taskLearning.isPending && <Shimmer>Loading task learning</Shimmer>}
        {taskLearning.isError && <ErrorState title="Task learning history is unavailable" onRetry={() => taskLearning.refetch()} />}
        {taskLearning.data && <div className="space-y-3">{Object.entries(taskLearning.data.skills).map(([skillId, summary]) => <SettingsCard key={skillId}><h4 className="font-semibold capitalize text-w-strong">{skillId.replaceAll("_", " ")}</h4><p className="mt-2 text-w-sm text-w-muted">{summary.tasks_practiced} tasks practiced · {summary.independent_successes} independent verifications · {summary.assisted_successes} assisted outcomes · {summary.learning_exposures ?? 0} learning exposures · {summary.needs_practice} need more practice</p></SettingsCard>)}{taskLearning.data.contributions.map((entry) => <SettingsCard key={`${entry.lesson_id}:${entry.skill_id}`}><h4 className="font-semibold text-w-strong">{entry.task_title}</h4><p className="mt-1 text-w-xs text-w-muted">{entry.skill_name} · {entry.mode === "lead" ? "Lead" : "Partial Assist"} · {dateLabel(entry.updated_at)}</p><p className="mt-2 text-w-sm text-w-text">{entry.summary}</p><p className="mt-2 text-w-xs text-w-muted">{entry.outcome.replaceAll("_", " ")} · {entry.support.replaceAll("_", " ")}</p></SettingsCard>)}{!taskLearning.data.contributions.length && <SettingsCard><p className="text-w-sm text-w-muted">No Classroom task contributions on this page.</p></SettingsCard>}</div>}
        {taskLearning.data && <nav aria-label="Task learning history pages" className="flex items-center gap-3"><button type="button" className={BTN_SECONDARY_SM} disabled={taskPage === 0 || taskLearning.isFetching} onClick={() => setTaskPage(taskPage - 1)}>Previous</button><span className="text-w-xs text-w-muted">Page {taskPage + 1}</span><button type="button" className={BTN_SECONDARY_SM} disabled={taskLearning.isFetching || taskLearning.data.contributions.length < 20} onClick={() => setTaskPage(taskPage + 1)}>Next</button></nav>}
      </SettingsGroup>
      <SettingsGroup title="Skills" description="Practice XP and assessed skill are shown separately. Confidence describes how certain the assessment is.">
        {skills.isPending && <Shimmer>Loading skill assessments</Shimmer>}
        {skills.isError && <ErrorState title="Skill assessments are unavailable" onRetry={() => skills.refetch()} />}
        {names.length > 0 ? <div className="grid gap-3 @2xl:grid-cols-2">{names.map((name) => {
          const topic = profile?.topics[name];
          return <SettingsCard key={name}><h4 className="font-semibold capitalize text-w-strong">{name.replaceAll("_", " ")}</h4><p className="mt-2 text-w-sm text-w-muted">{progress?.skills[name] ?? 0} practice XP</p>{topic ? <><div className="mt-3 flex justify-between gap-3 text-w-sm"><span>Assessed skill</span><span className="tabular-nums">{topic.skill_score} / 100</span></div><progress aria-label={`${name} assessed skill`} max={100} value={topic.skill_score} className="mt-2 h-2 w-full accent-w-teal" /><p className="mt-2 text-w-xs text-w-muted">Confidence {Math.round(topic.confidence_score * 100)}% · {topic.times_worked_on} recorded experiences</p></> : <p className="mt-3 text-w-xs text-w-muted">No skill assessment recorded yet.</p>}</SettingsCard>;
        })}</div> : !learning.isPending && !skills.isPending && !skills.isError && !learning.isError && <SettingsCard><p className="text-w-sm text-w-muted">No skills recorded for your account yet. Your practice and saved assessments will appear here.</p></SettingsCard>}
      </SettingsGroup>
      {(profile?.personal_work_summary || profile?.company_work_summary) && <SettingsGroup title="Work you have recorded" description="Work summaries supplied for your skill profile."><SettingsCard>{profile.personal_work_summary && <div><h4 className="font-semibold text-w-strong">Personal work</h4><p className="mt-2 whitespace-pre-wrap break-words text-w-sm text-w-muted">{profile.personal_work_summary}</p></div>}{profile.company_work_summary && <div className="mt-4"><h4 className="font-semibold text-w-strong">Company work</h4><p className="mt-2 whitespace-pre-wrap break-words text-w-sm text-w-muted">{profile.company_work_summary}</p></div>}</SettingsCard></SettingsGroup>}
      <SettingsGroup title="Your practice" description="Your submitted answers, scores and feedback, including work still being reviewed.">
        {learning.data && (learning.data.attempts.length ? <div className="space-y-3">{learning.data.attempts.map((attempt) => <SettingsCard key={attempt.id}><div className="flex flex-wrap items-start justify-between gap-2"><h4 className="font-semibold text-w-strong">{attempt.title}</h4><span className="text-w-xs capitalize text-w-muted">{attempt.status} · {attempt.score === null ? "Not scored" : `${attempt.score} / 100`}</span></div><p className="mt-1 text-w-xs text-w-muted">{dateLabel(attempt.created_at)} · {attempt.xp_awarded} XP earned</p><details className="mt-3 text-w-sm"><summary className="cursor-pointer text-w-text">Your answer and feedback</summary><p className="mt-3 whitespace-pre-wrap break-words">{attempt.answer}</p>{attempt.feedback && <p className="mt-3 whitespace-pre-wrap break-words text-w-muted">{attempt.feedback}</p>}</details></SettingsCard>)}</div> : <SettingsCard><p className="text-w-sm text-w-muted">No practice submitted yet. Your own learning attempts will appear here.</p></SettingsCard>)}
      </SettingsGroup>
      <SettingsGroup title="Assessment history" description="The evidence you supplied and how your assessed skills changed.">
        {assessments.length ? <div className="space-y-3">{assessments.map((entry) => <SettingsCard key={`${entry.topic}-${entry.timestamp}-${entry.index}`}><div className="flex flex-wrap justify-between gap-2"><h4 className="font-semibold capitalize text-w-strong">{entry.topic}</h4><span className="text-w-sm tabular-nums text-w-text">{entry.previous_skill} → {entry.new_skill} / 100</span></div><p className="mt-1 text-w-xs text-w-muted">{dateLabel(entry.timestamp)} · {entry.source.replaceAll("_", " ")}</p><p className="mt-3 whitespace-pre-wrap break-words text-w-sm text-w-text">{entry.evidence_excerpt}</p></SettingsCard>)}</div> : skills.data && <SettingsCard><p className="text-w-sm text-w-muted">No assessments recorded for your account yet.</p></SettingsCard>}
      </SettingsGroup>
    </div>
  );
}
