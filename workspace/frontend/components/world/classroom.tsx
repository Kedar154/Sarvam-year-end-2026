"use client";

import { useEffect, useRef, useState } from "react";
import {
  ArrowCounterClockwise,
  ArrowRight,
  Chalkboard,
  Microphone,
  PaperPlaneRight,
  Play,
  SpeakerHigh,
  SpeakerSlash,
  Stop,
  WarningCircle,
} from "@phosphor-icons/react";
import type { ClassroomLesson, LeadState, LeadSubmission, ModeBadge } from "@/lib/classroom";
import { classroomQuestionReady, modeBadgeFromLead } from "@/lib/classroom";
import { canStartRecordingNow, canSubmitOptionNow, canTypeNow, detectStandaloneOption } from "@/lib/voice-controller";
import type { WorldAgent } from "@/lib/world";
import { cn } from "@/lib/utils";
import { AgentFace } from "./channel-ui";
import { MessageStamp, RichText } from "./chat-kit";
import { speechInputOptions } from "@/lib/speech-input";
import { useClassroomVoice } from "./classroom-voice";
import { TextArea, WSelect } from "./controls";
import { useDraft } from "./drafts";
import { CloseButton } from "./settings-shell";
import { Shimmer } from "./shimmer";
import { BTN_PRIMARY_SM, BTN_SECONDARY_SM, FOCUS, PILL_INFO, PILL_NEUTRAL, PILL_WARN } from "./styles";

export function ModePill({ badge, className }: { badge: ModeBadge; className?: string }) {
  const tone =
    badge.mode === "assist"
      ? PILL_WARN
      : badge.mode === "direct"
        ? PILL_NEUTRAL
        : PILL_INFO;
  return (
    <span className={cn(tone, "shrink-0", className)} title={badge.reason}>
      {badge.label}
    </span>
  );
}

export function DirectModeNotice({ badge }: { badge: ModeBadge }) {
  return (
    <div
      data-mode-notice={badge.mode}
      className="mt-1.5 flex flex-wrap items-center justify-end gap-2 text-w-xs text-w-muted"
    >
      <ModePill badge={badge} />
      <span className="max-w-[min(85%,42rem)] text-right leading-snug">{badge.reason}</span>
    </div>
  );
}

export function BlackboardCard({ lesson, onOpen }: { lesson: ClassroomLesson; onOpen: () => void }) {
  const badge = modeBadgeFromLead(lesson.lead);
  return (
    <button type="button" onClick={onOpen} aria-label={`Open Classroom: ${lesson.title}`} className={cn("group my-4 flex w-full items-center gap-3 rounded-xl border border-w-line2 bg-w-card px-4 py-3.5 text-left transition-colors hover:border-w-teal/60 hover:bg-w-aqua/25 motion-reduce:transition-none", FOCUS)}>
      <span className="grid size-10 shrink-0 place-items-center rounded-lg border border-w-teal/20 bg-w-aqua/45 text-w-link"><Chalkboard size={22} weight="duotone" /></span>
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-2">
          <span className="text-w-sm font-semibold text-w-strong">Classroom</span>
          <ModePill badge={badge} />
        </span>
        <span className="mt-0.5 block truncate text-w-xs text-w-muted">{lesson.title}</span>
        {badge.reason && <span className="mt-0.5 block text-w-2xs leading-snug text-w-text2">{badge.reason}</span>}
      </span>
      <ArrowRight size={18} weight="bold" className="shrink-0 text-w-muted transition-transform group-hover:translate-x-0.5 motion-reduce:transform-none" />
    </button>
  );
}

const LANGUAGE_LABELS: Record<string, string> = {
  "en-IN": "English (IN)",
  "hi-IN": "Hindi",
  "bn-IN": "Bengali",
  "ta-IN": "Tamil",
  "te-IN": "Telugu",
  "kn-IN": "Kannada",
  "ml-IN": "Malayalam",
  "mr-IN": "Marathi",
  "gu-IN": "Gujarati",
  "pa-IN": "Punjabi",
  "od-IN": "Odia",
};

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
  const scroll = useRef<HTMLDivElement>(null);
  const follow = useRef(true);

  const voice = useClassroomVoice({
    classroomId: lesson.rootMessageId,
    lead,
    active: lesson.active,
    onDraftFromTranscript: (text) => setDraft(text),
  });

  const refreshLead = async (): Promise<LeadState | undefined> => {
    const response = await fetch(`/api/sarvam/classrooms/${lesson.rootMessageId}`, { cache: "no-store" });
    if (response.ok) {
      const next = (await response.json()) as LeadState;
      setLead(next);
      return next;
    }
    return undefined;
  };

  useEffect(() => {
    setLead(lesson.lead);
    if (lesson.lead) void refreshLead().catch(() => {});
  }, [lesson.rootMessageId, lesson.lead?.revision]);

  useEffect(() => {
    if (follow.current && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [lesson.messages.length, lesson.pendingReply, pendingText]);

  const speechState = voice.state.speechState;
  const awaitingContinuation = voice.state.awaitingContinuation;
  const isPlaying = speechState === "PLAYING_QUESTION" || speechState === "PLAYING_FEEDBACK";
  const isRecording = speechState === "RECORDING";
  const isTranscribing = speechState === "TRANSCRIBING";
  const isReviewing = speechState === "REVIEWING_DRAFT";

  const submissionLocked =
    sending ||
    busy ||
    (lesson.pendingReply && !(lesson.active && classroomQuestionReady(lead))) ||
    voice.state.submissionPending ||
    voice.state.assessmentPending;

  const optionAllowed = canSend && !submissionLocked && canSubmitOptionNow(voice.state);
  const recordAllowed = canSend && !submissionLocked && canStartRecordingNow(voice.state);
  const typingAllowed = canSend && !submissionLocked && canTypeNow(voice.state);

  const send = async (
    text: string,
    clear = true,
    action: LeadSubmission["action"] = "answer",
    optionId?: string,
    inputMethod?: "text" | "voice" | "option",
  ) => {
    const trimmed = text.trim();
    if (!trimmed || !canSend || submissionLocked) return;
    if (action !== "skip" && action !== "cancel" && action !== "retry" && awaitingContinuation) return;
    if (isRecording || isTranscribing || voice.state.micRequestPending) {
      if (optionId) return;
    }

    const effectiveMethod: "text" | "voice" | "option" =
      inputMethod ?? (optionId ? "option" : voice.state.activeTranscript ? "voice" : "text");

    voice.notifySubmitStart(effectiveMethod);
    setSending(true);
    setPendingText(trimmed);
    setError(null);
    follow.current = true;
    try {
      let submission: LeadSubmission | undefined;
      if (lead && lesson.active) {
        const key = JSON.stringify([trimmed, action, optionId, lead.revision, effectiveMethod]);
        if (retry.current?.key !== key) {
          submission = {
            event_id: crypto.randomUUID(),
            question_id: lead.question_id,
            revision: lead.revision,
            action,
            option_id: optionId,
            input_method: effectiveMethod,
            transcript_id: effectiveMethod === "voice" ? voice.state.activeTranscript?.transcriptId : undefined,
            transcript_edited: effectiveMethod === "voice" ? voice.state.activeTranscript?.edited : undefined,
          };
          retry.current = { key, submission };
        } else {
          submission = retry.current.submission;
        }
      }
      await onSend(trimmed, submission);
      retry.current = null;
      const nextLead = await refreshLead().catch(() => undefined);
      voice.notifySubmitSuccess(nextLead);
      if (clear) setDraft("");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Your message could not be sent. Please try again.";
      setError(msg);
      voice.notifySubmitError(msg);
      void refreshLead().catch(() => {});
    } finally {
      setSending(false);
      setPendingText(null);
    }
  };

  const suggestedOption =
    voice.state.activeTranscript?.suggestedOption ??
    (isReviewing && lead?.question ? detectStandaloneOption(draft, lead.question.options) : null);

  const showQuestionAudio = Boolean(lead?.question && lesson.active);
  const showFeedbackAudio = Boolean(lead?.feedback);
  const ttsAvailable = voice.capabilities?.tts_available ?? false;
  const sttAvailable = voice.capabilities?.stt_available ?? true;
  const spokenLanguages = voice.capabilities ? speechInputOptions(voice.capabilities.stt_languages, voice.capabilities.stt_modes) : [];
  const providerLabel = voice.capabilities?.provider_name
    ? `${voice.capabilities.provider_name} voice`
    : "AI voice";

  const statusText = isRecording
    ? "Recording your answer"
    : isTranscribing
      ? "Transcribing audio"
      : voice.state.preparingAudio
        ? "Preparing AI voice"
        : speechState === "PLAYING_QUESTION"
          ? "AI voice reading question"
          : speechState === "PLAYING_FEEDBACK"
            ? "AI voice reading feedback"
            : isReviewing
              ? "Review transcript before sending"
              : null;

  const isCorrectFeedback = lead?.last_outcome === "correct";
  const showContinueGate = awaitingContinuation && Boolean(lead?.question || lead?.feedback);
  const modeBadge = modeBadgeFromLead(lead);

  return (
    <section
      aria-label="Classroom"
      data-classroom=""
      data-speech-state={speechState}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          voice.cleanupAll();
          onClose();
        }
      }}
      className="flex h-full min-h-0 min-w-0 flex-1 flex-col bg-w-paper @container"
    >
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-w-line bg-w-aqua/20 px-4">
        <Chalkboard size={19} weight="duotone" className="shrink-0 text-w-link" />
        <h2 className="min-w-0 flex-1 truncate text-w-sm font-semibold text-w-strong">Classroom</h2>
        {lead && lesson.active && !voice.state.voiceEnabled && (
          <button
            type="button"
            aria-label="Enable voice"
            onClick={voice.enableVoice}
            className={BTN_SECONDARY_SM}
          >
            <SpeakerHigh size={14} weight="duotone" />
            <span>Start voice lesson</span>
          </button>
        )}
        {voice.state.voiceEnabled && (
          <span className={PILL_INFO}>AI voice</span>
        )}
        {voice.state.voiceEnabled && (
          <button
            type="button"
            aria-label="Turn voice off"
            onClick={voice.disableVoice}
            className={BTN_SECONDARY_SM}
          >
            <SpeakerSlash size={14} />
            <span className="hidden @lg:inline">Turn voice off</span>
          </button>
        )}
        <ModePill badge={modeBadge} />
        <CloseButton label="Close Classroom" onClose={() => { voice.cleanupAll(); onClose(); }} className="h-7 w-7" />
      </header>

      {modeBadge.reason && (
        <div data-classroom-mode={modeBadge.mode} className="flex shrink-0 flex-wrap items-center gap-2 border-b border-w-line/70 bg-w-card/45 px-4 py-1.5 text-w-xs text-w-text2">
          <span className="font-medium text-w-strong">Mode: {modeBadge.label}</span>
          <span>{modeBadge.reason}</span>
        </div>
      )}

      {lead && (voice.state.voiceEnabled || showQuestionAudio || showFeedbackAudio || statusText) && (
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-w-line/70 bg-w-card/50 px-4 py-2 text-w-xs">
          {showQuestionAudio && (
            <button
              type="button"
              disabled={(voice.capabilities !== null && !ttsAvailable) || isRecording || isTranscribing || voice.state.micRequestPending}
              onClick={() => voice.replayQuestion("concise")}
              className={BTN_SECONDARY_SM}
            >
              <Play size={13} weight="fill" />
              <span>Replay question</span>
            </button>
          )}
          {showQuestionAudio && (
            <button
              type="button"
              disabled={(voice.capabilities !== null && !ttsAvailable) || isRecording || isTranscribing || voice.state.micRequestPending}
              onClick={() => voice.replayQuestion("options_only")}
              className={BTN_SECONDARY_SM}
            >
              <span>Read all options</span>
            </button>
          )}
          {showQuestionAudio && (voice.state.hasDenseContent || lead.question?.explanation) && (
            <button
              type="button"
              disabled={(voice.capabilities !== null && !ttsAvailable) || isRecording || isTranscribing || voice.state.micRequestPending}
              onClick={() => voice.replayQuestion("full")}
              className={BTN_SECONDARY_SM}
            >
              <span>Full explanation</span>
            </button>
          )}
          {showFeedbackAudio && (
            <button
              type="button"
              disabled={(voice.capabilities !== null && !ttsAvailable) || isRecording || isTranscribing || voice.state.micRequestPending}
              onClick={voice.replayFeedback}
              className={BTN_SECONDARY_SM}
            >
              <ArrowCounterClockwise size={13} />
              <span>Replay feedback</span>
            </button>
          )}
          {(isPlaying || voice.state.preparingAudio) && (
            <button type="button" onClick={voice.stopAudio} className={BTN_SECONDARY_SM}>
              <Stop size={13} weight="fill" />
              <span>Stop audio</span>
            </button>
          )}
          {voice.capabilities && voice.capabilities.tts_languages.length > 1 && (
            <WSelect
              size="sm"
              ariaLabel="Lesson voice language"
              value={voice.language}
              onChange={voice.setLanguage}
              options={voice.capabilities.tts_languages.map((code) => ({
                value: code,
                label: LANGUAGE_LABELS[code] ?? code,
              }))}
              className="w-36"
            />
          )}
          <span className="ml-auto flex items-center gap-2 text-w-muted">
            {statusText ? (
              <Shimmer className="text-w-xs font-medium">{statusText}</Shimmer>
            ) : (
              <span className="hidden @xl:inline">{providerLabel}</span>
            )}
          </span>
        </div>
      )}

      {voice.state.blockedPlayback && (
        <div role="alert" className="flex shrink-0 items-center justify-between gap-2 border-b border-w-warn/40 bg-w-lemon px-4 py-2 text-w-xs text-w-warn">
          <span>Browser paused automatic playback. Start audio directly below.</span>
          <button type="button" onClick={voice.playBlocked} className={BTN_SECONDARY_SM}>
            <Play size={13} weight="fill" />
            <span>{voice.state.blockedPlayback.kind === "feedback" ? "Play feedback" : "Play question"}</span>
          </button>
        </div>
      )}

      {voice.state.transitionTimerActive && (
        <div role="status" className="flex shrink-0 items-center justify-between gap-2 border-b border-w-teal/30 bg-w-aqua/30 px-4 py-2 text-w-xs text-w-text">
          <Shimmer>Moving to the next question readout shortly...</Shimmer>
          <div className="flex items-center gap-2">
            <button type="button" onClick={voice.replayFeedback} className={BTN_SECONDARY_SM}>
              Replay feedback
            </button>
            <button type="button" onClick={voice.stopAudio} className={BTN_SECONDARY_SM}>
              Stop
            </button>
          </div>
        </div>
      )}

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
              {teacher && message.meta?.kind === "ask" && message.meta.choices?.length && <div className="mt-3 grid gap-2">{message.meta.choices.map((choice) => <button key={choice} type="button" disabled={submissionLocked || !canSend || !!message.input_resolved_at} onClick={() => void send(choice, false, "answer", undefined, "option")} className={cn(BTN_SECONDARY_SM, "h-auto justify-start whitespace-normal py-2 text-left")}>{choice}</button>)}</div>}
            </div>
          </article>;
        })}

        {lead?.feedback && (
          <div role="status" className="space-y-2 rounded-xl border border-w-teal/20 bg-w-aqua/25 p-3 text-w-sm text-w-text">
            <div className="flex items-center justify-between gap-2">
              <span className="text-w-xs font-semibold text-w-strong">
                {lead.last_outcome === "correct"
                  ? "Feedback (decision resolved)"
                  : lead.last_outcome === "incorrect"
                    ? "Feedback (needs another look)"
                    : lead.last_outcome === "partial"
                      ? "Feedback (partially addressed)"
                      : lead.last_outcome === "uncertain"
                        ? "Explanation and guidance"
                        : "Feedback"}
              </span>
              <button type="button" onClick={voice.replayFeedback} className={BTN_SECONDARY_SM}>
                Replay feedback
              </button>
            </div>
            <p>{lead.feedback}</p>
            {showContinueGate && (
              <div className="flex flex-wrap gap-2 pt-1">
                <button type="button" onClick={voice.continueAfterFeedback} className={BTN_PRIMARY_SM}>
                  {isCorrectFeedback ? "Continue" : "Try again"}
                </button>
              </div>
            )}
          </div>
        )}

        {lead?.error && <div role="alert" className="rounded-xl border border-w-line2 p-3 text-w-sm text-w-text"><p>{lead.error}</p><button type="button" disabled={submissionLocked || !canSend} onClick={() => void send("retry teaching", false, "retry")} className={cn(BTN_SECONDARY_SM, "mt-3")}>Retry teaching</button></div>}

        {lead?.question && lesson.active && (
          <section aria-label="Current design decision" className="space-y-3 rounded-xl border border-w-teal/30 bg-w-card p-4 text-w-sm">
            <div className="flex items-center justify-between gap-2">
              <h3 className="font-semibold text-w-strong">{lead.question.skill_name}</h3>
              <span className="text-w-2xs text-w-muted">AI voice reads public content only</span>
            </div>
            {lead.question.explanation && <p className="text-w-text">{lead.question.explanation}</p>}
            {lead.question.example && <p className="text-w-muted">{lead.question.example}</p>}
            <p className="text-w-text">{lead.question.context}</p>
            <p className="font-medium text-w-strong">{lead.question.question}</p>
            {voice.state.speechSummaryText && (
              <details className="rounded-lg border border-w-line bg-w-field/60 px-3 py-2 text-w-xs text-w-muted">
                <summary className="cursor-pointer font-medium text-w-text2">AI voice readout text</summary>
                <p className="mt-1.5 whitespace-pre-wrap leading-relaxed">{voice.state.speechSummaryText}</p>
              </details>
            )}
            <div className="grid gap-2">
              {lead.question.options.map((option) => (
                <button
                  key={option.id}
                  type="button"
                  disabled={!optionAllowed}
                  onClick={() => void send(`${option.id}. ${option.text}`, false, "answer", option.id, "option")}
                  className={cn(BTN_SECONDARY_SM, "h-auto justify-start whitespace-normal py-2 text-left")}
                >
                  {option.id}. {option.text}
                </button>
              ))}
              <button
                type="button"
                disabled={submissionLocked || !canSend || awaitingContinuation}
                onClick={() => custom.current?.focus()}
                className={cn(BTN_SECONDARY_SM, "justify-start")}
              >
                Write my own answer
              </button>
            </div>
            <div className="flex flex-wrap gap-2">
              <button type="button" disabled={submissionLocked || !canSend || awaitingContinuation} onClick={() => void send("I don't know yet. Please explain with a smaller example.", false, "uncertainty")} className={BTN_SECONDARY_SM}>I am not sure</button>
              <button type="button" disabled={submissionLocked || !canSend || awaitingContinuation} onClick={() => void send("Please clarify this question and its context.", false, "clarification")} className={BTN_SECONDARY_SM}>Explain the question</button>
            </div>
          </section>
        )}

        {pendingText && <p className="ml-auto max-w-[90%] rounded-xl border border-w-teal/20 bg-w-aqua/40 px-3.5 py-2.5 text-w-sm text-w-muted">{pendingText}</p>}
        {(lesson.pendingReply || busy) && <div role="status" className="flex items-center gap-2 text-w-sm text-w-muted"><AgentFace agent={agent} size={22} soft /><Shimmer>{agent.name} is writing</Shimmer></div>}
      </div>

      <div className="shrink-0 border-t border-w-line bg-w-card/40 p-3 @lg:p-4">
        {lesson.active && (
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <span className="text-w-xs text-w-muted">Work through it at your pace.</span>
            <button
              type="button"
              disabled={submissionLocked || !canSend}
              onClick={() => void send("skip teaching", false, "skip")}
              className={cn("rounded-md px-1 py-0.5 text-w-xs font-medium text-w-muted underline decoration-w-line2 underline-offset-4 hover:text-w-text disabled:opacity-40", FOCUS)}
            >
              End learning and let AI continue
            </button>
          </div>
        )}

        {error && (
          <div role="alert" className="mb-2 flex items-start gap-2 rounded-lg border border-w-danger/40 bg-w-rose/60 px-3 py-2 text-w-xs text-w-danger">
            <WarningCircle size={14} className="mt-0.5 shrink-0" />
            <span className="flex-1">{error}</span>
          </div>
        )}

        {voice.state.lastError && (
          <div role="alert" className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-w-warn/40 bg-w-lemon px-3 py-2 text-w-xs text-w-warn">
            <span>{voice.state.lastError} You can type your answer or pick an option instead.</span>
            <div className="flex items-center gap-2">
              {voice.hasRetryAudio && (
                <button type="button" onClick={voice.retryTranscription} className={BTN_SECONDARY_SM}>
                  Retry transcription
                </button>
              )}
              <button type="button" onClick={voice.clearError} className={BTN_SECONDARY_SM}>
                Dismiss
              </button>
            </div>
          </div>
        )}

        {voice.state.pendingTranscript && (
          <div role="status" className="mb-2 space-y-2 rounded-lg border border-w-teal/40 bg-w-aqua/25 px-3 py-2 text-w-xs text-w-text">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-w-strong">
                {voice.state.pendingTranscript.stale
                  ? "Unsent transcript from an earlier question"
                  : "New transcript ready (you edited your draft)"}
              </span>
              {voice.state.pendingTranscript.partial && <span className={PILL_WARN}>Incomplete</span>}
            </div>
            <p className="whitespace-pre-wrap text-w-text2">{voice.state.pendingTranscript.text}</p>
            <div className="flex flex-wrap gap-2">
              {!voice.state.pendingTranscript.stale && (
                <button type="button" onClick={voice.insertPendingTranscript} className={BTN_PRIMARY_SM}>
                  Insert transcript
                </button>
              )}
              <button type="button" onClick={voice.dismissPendingTranscript} className={BTN_SECONDARY_SM}>
                Dismiss
              </button>
            </div>
          </div>
        )}

        {voice.state.activeTranscript?.partial && (
          <div className="mb-2">
            <span className={PILL_WARN}>Incomplete transcript. Please review carefully before sending.</span>
          </div>
        )}

        {suggestedOption && isReviewing && lead?.question && !awaitingContinuation && (
          <div role="status" className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-w-teal/30 bg-w-aqua/20 px-3 py-2 text-w-xs text-w-text">
            <span>Detected standalone option reference: <strong>{suggestedOption.id}</strong> ({suggestedOption.text})</span>
            <button
              type="button"
              disabled={!optionAllowed}
              onClick={() => void send(`${suggestedOption.id}. ${suggestedOption.text}`, true, "answer", suggestedOption.id, "voice")}
              className={BTN_PRIMARY_SM}
            >
              Confirm option {suggestedOption.id}
            </button>
          </div>
        )}

        <form onSubmit={(event) => { event.preventDefault(); void send(draft); }} className="rounded-xl border border-w-line2 bg-w-field p-2 focus-within:border-w-teal">
          <TextArea
            ref={custom}
            aria-label="Message Classroom"
            placeholder="Ask a question or share your answer..."
            value={draft}
            onChange={(event) => {
              voice.markDraftEdited();
              setDraft(event.target.value);
            }}
            disabled={!typingAllowed}
            minRows={2}
            maxRows={7}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                void send(draft);
              }
            }}
            className="w-full resize-none border-0 bg-transparent px-1.5 py-1 text-w-sm text-w-text outline-none placeholder:text-w-faint"
          />
          <div className="flex flex-wrap items-center gap-2 px-1.5 py-1">
            {isRecording ? (
              <>
                <button type="button" onClick={() => void voice.stopRecording()} className={BTN_PRIMARY_SM}>
                  <Stop size={14} weight="fill" />
                  <span>Finish speaking</span>
                </button>
                <button type="button" onClick={voice.cancelRecording} className={BTN_SECONDARY_SM}>
                  Cancel
                </button>
                <Shimmer className="text-w-xs font-medium">Recording</Shimmer>
                <span className="text-w-2xs text-w-muted">Stops at {Math.round(voice.maxRecordingSeconds)} seconds</span>
              </>
            ) : isTranscribing ? (
              <>
                <Shimmer className="text-w-xs font-medium">Transcribing your answer</Shimmer>
                <button type="button" onClick={voice.cancelRecording} className={BTN_SECONDARY_SM}>
                  Cancel
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  aria-label={isReviewing ? "Re-record" : "Speak answer"}
                  disabled={!recordAllowed || !sttAvailable}
                  onClick={voice.startRecording}
                  className={BTN_SECONDARY_SM}
                >
                  <Microphone size={14} />
                  <span>{isReviewing ? "Re-record" : voice.state.micRequestPending ? "Starting mic" : "Speak answer"}</span>
                </button>
                {spokenLanguages.length > 1 && (
                  <WSelect
                    size="sm"
                    ariaLabel="Language you will speak"
                    value={voice.speechInput}
                    onChange={voice.setSpeechInput}
                    disabled={!recordAllowed || !sttAvailable}
                    options={spokenLanguages}
                    className="w-28"
                  />
                )}
                <span className="text-w-2xs text-w-muted">
                  {isReviewing
                    ? "Edit the transcript if needed, then send."
                    : "Review the transcript before sending."}
                </span>
              </>
            )}
          </div>
          <div className="mt-1 flex items-center justify-between gap-2 pl-1.5">
            <span className="text-w-2xs text-w-faint">Enter to send · Shift Enter for a new line</span>
            <button
              type="submit"
              disabled={submissionLocked || !canSend || !draft.trim() || awaitingContinuation || isRecording}
              className={BTN_PRIMARY_SM}
              aria-label="Send answer"
            >
              <PaperPlaneRight size={14} weight="bold" />
              <span>Send answer</span>
            </button>
          </div>
        </form>
      </div>
    </section>
  );
}
