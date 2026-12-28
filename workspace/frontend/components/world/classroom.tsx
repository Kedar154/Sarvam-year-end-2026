"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowRight, Chalkboard, Microphone, PaperPlaneRight } from "@phosphor-icons/react";
import type { ClassroomLesson, LeadState, LeadSubmission } from "@/lib/classroom";
import type { WorldAgent } from "@/lib/world";
import { cn } from "@/lib/utils";
import { AgentFace } from "./channel-ui";
import { MessageStamp, RichText } from "./chat-kit";
import { TextArea } from "./controls";
import { useDraft } from "./drafts";
import { CloseButton } from "./settings-shell";
import { Shimmer } from "./shimmer";
import { useDictation } from "./voice-ui";
import { BTN_PRIMARY_SM, BTN_SECONDARY_SM, FOCUS, PILL_INFO, PILL_NEUTRAL } from "./styles";

export function BlackboardCard({ lesson, onOpen }: { lesson: ClassroomLesson; onOpen: () => void }) {
  return (
    <button type="button" onClick={onOpen} aria-label={`Open Classroom: ${lesson.title}`} className={cn("group my-4 flex w-full items-center gap-3 rounded-xl border border-w-line2 bg-w-card px-4 py-3.5 text-left transition-colors hover:border-w-teal/60 hover:bg-w-aqua/25 motion-reduce:transition-none", FOCUS)}>
      <span className="grid size-10 shrink-0 place-items-center rounded-lg border border-w-teal/20 bg-w-aqua/45 text-w-link"><Chalkboard size={22} weight="duotone" /></span>
      <span className="min-w-0 flex-1"><span className="block text-w-sm font-semibold text-w-strong">used blackboard</span><span className="mt-0.5 block truncate text-w-xs text-w-muted">{lesson.title}</span></span>
      {lesson.active && <span className={cn(PILL_INFO, "hidden @xl:inline-flex")}>Classroom</span>}
      <ArrowRight size={18} weight="bold" className="shrink-0 text-w-muted transition-transform group-hover:translate-x-0.5 motion-reduce:transform-none" />
    </button>
  );
}

export function Classroom({ lesson, agent, handles, canSend, busy, onSend, onClose, onOpenAgent }: {
  lesson: ClassroomLesson;
  agent: WorldAgent;
  handles: Map<string, WorldAgent>;
  canSend: boolean;
  busy: boolean;
  onSend: (text: string, teaching?: LeadSubmission) => Promise<void>;
  onClose: () => void;
  onOpenAgent: (id: string) => void;
}) {
  const [draft, setDraft] = useDraft(`classroom:${agent.id}:${lesson.id}`);
  const [sending, setSending] = useState(false);
  const [pendingText, setPendingText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lead, setLead] = useState<LeadState | undefined>(lesson.lead);
  const retry = useRef<{ key: string; submission: LeadSubmission } | null>(null);
  const custom = useRef<HTMLTextAreaElement>(null);
  const beforeSpeech = useRef("");
  const dictation = useDictation({
    onText: () => {},
    onDone: (text) => { if (text.trim()) setDraft([beforeSpeech.current.trim(), text.trim()].filter(Boolean).join(" ")); },
    onCancel: () => {},
  }, "wispr");
  const refreshLead = async () => {
    const response = await fetch(`/api/sarvam/classrooms/${lesson.rootMessageId}`, { cache: "no-store" });
    if (response.ok) setLead(await response.json());
  };
  useEffect(() => {
    setLead(lesson.lead);
    if (lesson.lead) void refreshLead().catch(() => {});
  }, [lesson.rootMessageId, lesson.lead?.revision]);
  const scroll = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const locked = sending || busy || lesson.pendingReply || dictation.state !== "idle";
  useEffect(() => {
    if (follow.current && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [lesson.messages.length, lesson.pendingReply, pendingText]);
  const send = async (text: string, clear = true, action: LeadSubmission["action"] = "answer", optionId?: string) => {
    if (!text.trim() || locked || !canSend) return;
    setSending(true);
    setPendingText(text);
    setError(null);
    follow.current = true;
    try {
      let submission: LeadSubmission | undefined;
      if (lead && lesson.active) {
        const key = JSON.stringify([text.trim(), action, optionId, lead.revision]);
        if (retry.current?.key !== key) retry.current = { key, submission: { event_id: crypto.randomUUID(), question_id: lead.question_id, revision: lead.revision, action, option_id: optionId } };
        submission = retry.current.submission;
      }
      await onSend(text.trim(), submission);
      retry.current = null;
      await refreshLead().catch(() => {});
      if (clear) setDraft("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Your message could not be sent. Please try again.");
      void refreshLead().catch(() => {});
    } finally {
      setSending(false);
      setPendingText(null);
    }
  };
  return (
    <section aria-label="Classroom" data-classroom="" onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); onClose(); } }} className="flex h-full min-h-0 min-w-0 flex-1 flex-col bg-w-paper @container">
      <header className="flex h-12 shrink-0 items-center gap-2.5 border-b border-w-line bg-w-aqua/20 px-4">
        <Chalkboard size={19} weight="duotone" className="shrink-0 text-w-link" />
        <h2 className="min-w-0 flex-1 text-w-sm font-semibold text-w-strong">Classroom</h2>
        <span className={cn(PILL_NEUTRAL, "hidden @lg:inline-flex")}>{lesson.active ? "Learning together" : "Discussion"}</span>
        <CloseButton label="Close Classroom" onClose={onClose} className="h-7 w-7" />
      </header>
      <details className="shrink-0 border-b border-w-line/70 px-4 py-3 text-w-sm">
        <summary className="cursor-pointer list-none truncate font-medium text-w-text">{lesson.title}<span className="ml-2 text-w-xs font-normal text-w-muted">Task context</span></summary>
        <p className="mt-3 max-h-40 overflow-y-auto whitespace-pre-wrap break-words text-w-xs leading-relaxed text-w-muted">{lesson.task}</p>
      </details>
      <div ref={scroll} role="log" aria-label="Classroom conversation" aria-live="polite" onScroll={() => { const el = scroll.current; if (el) follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 96; }} className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-5 @lg:px-5">
        {lead && <details className="rounded-xl border border-w-line2 bg-w-card p-3 text-w-sm" open><summary className="cursor-pointer font-medium text-w-strong">Design plan: {lead.completed} of {lead.total} decisions resolved</summary><ol className="mt-3 space-y-2">{lead.decisions.map((decision) => <li key={decision.id}><span className="font-medium">{decision.component}</span><span className="ml-2 text-w-xs text-w-muted">{decision.resolution ? decision.source === "ai" ? "AI decision" : "Discussed" : "To discuss"}</span>{decision.resolution && <p className="mt-1 text-w-xs text-w-muted">{decision.resolution}</p>}</li>)}</ol></details>}
        {!!lead?.proposed_plan?.length && <details className="rounded-xl border border-w-line2 bg-w-card p-3 text-w-sm" open><summary className="cursor-pointer font-medium text-w-strong">Proposed plan to review together</summary><ol className="mt-3 space-y-2">{lead.proposed_plan.map((item) => <li key={item.component}><span className="font-medium text-w-text">{item.component}</span><p className="mt-1 text-w-xs text-w-muted">{item.proposal}</p></li>)}</ol></details>}
        {!lesson.messages.length && <div className="mx-auto flex max-w-sm flex-col items-center px-4 py-8 text-center"><span className="mb-4 grid size-14 place-items-center rounded-2xl bg-w-aqua/45 text-w-link"><Chalkboard size={30} weight="duotone" /></span><h3 className="font-semibold text-w-strong">A little room to think together</h3><p className="mt-2 text-w-sm leading-relaxed text-w-muted">Ask questions, explore the design and work through decisions with {agent.name}.</p></div>}
        {lesson.messages.map((message) => {
          const teacher = message.author_kind === "agent";
          return <article key={message.id} data-classroom-message={message.id} className={cn("flex min-w-0 gap-2.5", !teacher && "flex-row-reverse")}>
            {teacher && <span className="mt-1 shrink-0"><AgentFace agent={agent} size={26} soft rounded="rounded-lg" /></span>}
            <div className={cn("min-w-0", teacher ? "flex-1" : "max-w-[90%]")}>
              <div className={cn("mb-1.5 flex items-center gap-2 text-w-xs text-w-muted", !teacher && "justify-end")}><span className="font-medium">{teacher ? agent.name : "You"}</span><MessageStamp createdAt={message.created_at} /></div>
              <div className={cn("break-words text-w-sm leading-relaxed", !teacher && "rounded-xl rounded-tr-sm border border-w-teal/20 bg-w-aqua/40 px-3.5 py-2.5")}><RichText text={message.body} handles={handles} onOpenAgent={onOpenAgent} className="select-text text-w-text" /></div>
              {teacher && message.meta?.kind === "ask" && message.meta.choices?.length && <div className="mt-3 grid gap-2">{message.meta.choices.map((choice) => <button key={choice} type="button" disabled={locked || !canSend || !!message.input_resolved_at} onClick={() => void send(choice, false)} className={cn(BTN_SECONDARY_SM, "h-auto justify-start whitespace-normal py-2 text-left")}>{choice}</button>)}</div>}
            </div>
          </article>;
        })}
        {lead?.feedback && <p role="status" className="rounded-xl border border-w-teal/20 bg-w-aqua/25 p-3 text-w-sm text-w-text">{lead.feedback}</p>}
        {lead?.error && <div role="alert" className="rounded-xl border border-w-line2 p-3 text-w-sm text-w-text"><p>{lead.error}</p><button type="button" disabled={locked || !canSend} onClick={() => void send("retry teaching", false, "retry")} className={cn(BTN_SECONDARY_SM, "mt-3")}>Retry teaching</button></div>}
        {lead?.question && lesson.active && <section aria-label="Current design decision" className="space-y-3 rounded-xl border border-w-teal/30 bg-w-card p-4 text-w-sm"><h3 className="font-semibold text-w-strong">{lead.question.skill_name}</h3>{lead.question.explanation && <p className="text-w-text">{lead.question.explanation}</p>}{lead.question.example && <p className="text-w-muted">{lead.question.example}</p>}<p className="text-w-text">{lead.question.context}</p><p className="font-medium text-w-strong">{lead.question.question}</p><div className="grid gap-2">{lead.question.options.map((option) => <button key={option.id} type="button" disabled={locked || !canSend} onClick={() => void send(`${option.id}. ${option.text}`, false, "answer", option.id)} className={cn(BTN_SECONDARY_SM, "h-auto justify-start whitespace-normal py-2 text-left")}>{option.id}. {option.text}</button>)}<button type="button" disabled={locked || !canSend} onClick={() => custom.current?.focus()} className={cn(BTN_SECONDARY_SM, "justify-start")}>E. Write my own answer</button></div><div className="flex flex-wrap gap-2"><button type="button" disabled={locked || !canSend} onClick={() => void send("I don't know yet. Please explain with a smaller example.", false, "uncertainty")} className={BTN_SECONDARY_SM}>I’m not sure</button><button type="button" disabled={locked || !canSend} onClick={() => void send("Please clarify this question and its context.", false, "clarification")} className={BTN_SECONDARY_SM}>Explain the question</button></div></section>}
        {pendingText && <p className="ml-auto max-w-[90%] rounded-xl border border-w-teal/20 bg-w-aqua/40 px-3.5 py-2.5 text-w-sm text-w-muted">{pendingText}</p>}
        {(lesson.pendingReply || busy) && <div role="status" className="flex items-center gap-2 text-w-sm text-w-muted"><AgentFace agent={agent} size={22} soft /><Shimmer>{agent.name} is writing</Shimmer></div>}
      </div>
      <div className="shrink-0 border-t border-w-line bg-w-card/40 p-3 @lg:p-4">
        {lesson.active && <div className="mb-3 flex flex-wrap items-center justify-between gap-2"><span className="text-w-xs text-w-muted">Work through it at your pace.</span><button type="button" disabled={locked || !canSend} onClick={() => void send("skip teaching", false, "skip")} className={cn("rounded-md px-1 py-0.5 text-w-xs font-medium text-w-muted underline decoration-w-line2 underline-offset-4 hover:text-w-text disabled:opacity-40", FOCUS)}>End learning and let AI continue</button></div>}
        {error && <p role="alert" className="mb-2 text-w-xs text-w-danger">{error}</p>}
        {dictation.error && <p role="alert" className="mb-2 text-w-xs text-w-danger">{dictation.error} You can type your answer instead.</p>}
        <form onSubmit={(event) => { event.preventDefault(); void send(draft); }} className="rounded-xl border border-w-line2 bg-w-field p-2 focus-within:border-w-teal">
          <TextArea ref={custom} aria-label="Message Classroom" placeholder="Ask a question or share your answer…" value={draft} onChange={(event) => setDraft(event.target.value)} disabled={!canSend || dictation.state !== "idle"} minRows={2} maxRows={7} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void send(draft); } }} className="w-full resize-none border-0 bg-transparent px-1.5 py-1 text-w-sm text-w-text outline-none placeholder:text-w-faint" />
          <div className="flex items-center gap-2 px-1.5 py-1"><button type="button" aria-label={dictation.state === "idle" ? "Speak answer" : "Finish speaking"} disabled={!canSend || sending || busy || lesson.pendingReply || dictation.state === "transcribing"} onClick={() => { if (dictation.state === "idle") { beforeSpeech.current = draft; dictation.start(); } else dictation.stop(); }} className={BTN_SECONDARY_SM}><Microphone size={14} />{dictation.state === "idle" ? "Speak answer" : dictation.state === "transcribing" ? "Transcribing" : "Finish speaking"}</button><span className="text-w-2xs text-w-muted">Review the transcript before sending.</span></div>
          <div className="mt-1 flex items-center justify-between gap-2 pl-1.5"><span className="text-w-2xs text-w-faint">Enter to send · Shift Enter for a new line</span><button type="submit" disabled={locked || !canSend || !draft.trim()} className={BTN_PRIMARY_SM} aria-label="Send to Classroom"><PaperPlaneRight size={14} weight="bold" /><span>Send</span></button></div>
        </form>
      </div>
    </section>
  );
}
