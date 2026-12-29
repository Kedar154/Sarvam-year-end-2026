import type { FeedbackOutcome } from "./classroom";

export type SpeechState =
  | "IDLE"
  | "PLAYING_QUESTION"
  | "RECORDING"
  | "TRANSCRIBING"
  | "REVIEWING_DRAFT"
  | "PLAYING_FEEDBACK";

export type ReadoutMode = "concise" | "full" | "options_only";
export type PlaybackKind = "question" | "feedback";

export interface TurnIdentity {
  lessonId: string;
  questionId: string;
  revision: number;
}

export interface CaptureMeta {
  captureId: string;
  lessonId: string;
  questionId: string;
  revision: number;
  draftVersion: number;
  startedAt: number;
}

export interface OptionChoice {
  id: string;
  text: string;
}

export interface PendingTranscript {
  transcriptId: string;
  text: string;
  partial: boolean;
  lessonId: string;
  questionId: string;
  revision: number;
  stale: boolean;
  reason: "edited" | "stale_question";
  suggestedOption: OptionChoice | null;
}

export interface ActiveTranscriptMeta {
  transcriptId: string;
  originalText: string;
  edited: boolean;
  partial: boolean;
  suggestedOption: OptionChoice | null;
}

export interface BlockedPlayback {
  kind: PlaybackKind;
  segmentIndex: number;
  readoutMode: ReadoutMode;
  generation: number;
}

export interface VoiceControllerState {
  speechState: SpeechState;
  voiceEnabled: boolean;
  preparingAudio: boolean;
  submissionPending: boolean;
  assessmentPending: boolean;
  awaitingContinuation: boolean;
  transitionTimerActive: boolean;
  micRequestPending: boolean;
  playbackGeneration: number;
  captureGeneration: number;
  activePlaybackKind: PlaybackKind | null;
  readoutMode: ReadoutMode;
  turn: TurnIdentity | null;
  draftVersion: number;
  activeCapture: CaptureMeta | null;
  invalidatedCaptureIds: string[];
  pendingTranscript: PendingTranscript | null;
  activeTranscript: ActiveTranscriptMeta | null;
  blockedPlayback: BlockedPlayback | null;
  lastError: string | null;
  speechSummaryText: string;
  hasDenseContent: boolean;
  lastFeedbackOutcome: FeedbackOutcome | null;
  lastFeedbackId: string | null;
  replayedFeedback: boolean;
  autoQuestionEligible: boolean;
}

export type VoiceEvent =
  | { type: "SYNC_TURN"; turn: TurnIdentity | null; feedbackOutcome?: FeedbackOutcome | null; feedbackId?: string | null }
  | { type: "ENABLE_VOICE" }
  | { type: "DISABLE_VOICE" }
  | { type: "SET_READOUT_MODE"; mode: ReadoutMode }
  | { type: "AUDIO_PREPARE_START"; kind: PlaybackKind; readoutMode: ReadoutMode }
  | { type: "AUDIO_PLAY_START"; kind: PlaybackKind; generation: number; summaryText?: string; hasDenseContent?: boolean }
  | { type: "AUDIO_PLAY_BLOCKED"; kind: PlaybackKind; segmentIndex: number; readoutMode: ReadoutMode; generation: number }
  | { type: "AUDIO_PLAY_END"; generation: number; hasNextQuestion?: boolean }
  | { type: "AUDIO_PLAY_ERROR"; generation: number; error: string }
  | { type: "STOP_AUDIO" }
  | { type: "REPLAY_QUESTION"; readoutMode?: ReadoutMode }
  | { type: "REPLAY_FEEDBACK" }
  | { type: "TRANSITION_START" }
  | { type: "TRANSITION_COMPLETE" }
  | { type: "TRANSITION_CANCEL" }
  | { type: "CONTINUE_AFTER_FEEDBACK" }
  | { type: "MIC_REQUEST_START"; capture: CaptureMeta }
  | { type: "MIC_PERMISSION_GRANTED"; captureId: string }
  | { type: "MIC_PERMISSION_FAILED"; captureId: string; error: string }
  | { type: "MIC_STOP" }
  | { type: "MIC_CANCEL" }
  | { type: "DRAFT_EDITED" }
  | {
      type: "TRANSCRIPT_ARRIVED";
      captureId: string;
      transcriptId: string;
      text: string;
      partial: boolean;
      lessonId: string;
      questionId: string;
      revision: number;
      stale: boolean;
      suggestedOption: OptionChoice | null;
    }
  | { type: "TRANSCRIPT_EMPTY"; captureId: string; message: string }
  | { type: "TRANSCRIPT_FAILED"; captureId: string; error: string }
  | { type: "INSERT_PENDING_TRANSCRIPT" }
  | { type: "DISMISS_PENDING_TRANSCRIPT" }
  | { type: "SUBMIT_START"; inputMethod: "text" | "voice" | "option" }
  | { type: "ASSESSMENT_START" }
  | { type: "SUBMIT_SUCCESS"; outcome: FeedbackOutcome | null; feedbackId: string | null; nextTurn: TurnIdentity | null }
  | { type: "SUBMIT_ERROR"; error: string }
  | { type: "CLEAR_ERROR" }
  | { type: "RESET_SESSION" };

export const NEXT_QUESTION_PAUSE_MS = 1250;

export function createInitialVoiceState(turn: TurnIdentity | null = null): VoiceControllerState {
  return {
    speechState: "IDLE",
    voiceEnabled: false,
    preparingAudio: false,
    submissionPending: false,
    assessmentPending: false,
    awaitingContinuation: false,
    transitionTimerActive: false,
    micRequestPending: false,
    playbackGeneration: 0,
    captureGeneration: 0,
    activePlaybackKind: null,
    readoutMode: "concise",
    turn,
    draftVersion: 0,
    activeCapture: null,
    invalidatedCaptureIds: [],
    pendingTranscript: null,
    activeTranscript: null,
    blockedPlayback: null,
    lastError: null,
    speechSummaryText: "",
    hasDenseContent: false,
    lastFeedbackOutcome: null,
    lastFeedbackId: null,
    replayedFeedback: false,
    autoQuestionEligible: false,
  };
}

function sameTurn(a: TurnIdentity | null, b: TurnIdentity | null): boolean {
  if (!a || !b) return a === b;
  return a.lessonId === b.lessonId && a.questionId === b.questionId && a.revision === b.revision;
}

function isCaptureActive(state: VoiceControllerState, captureId: string): boolean {
  if (state.invalidatedCaptureIds.includes(captureId)) return false;
  return state.activeCapture?.captureId === captureId;
}

function canPlayAudio(state: VoiceControllerState): boolean {
  return (
    state.speechState !== "RECORDING" &&
    state.speechState !== "TRANSCRIBING" &&
    state.speechState !== "REVIEWING_DRAFT" &&
    !state.micRequestPending
  );
}

function rememberInvalidated(existing: string[], captureId: string | undefined): string[] {
  if (!captureId || existing.includes(captureId)) return existing;
  return [...existing.slice(-19), captureId];
}

export function reduceVoiceState(state: VoiceControllerState, event: VoiceEvent): VoiceControllerState {
  switch (event.type) {
    case "RESET_SESSION":
      return {
        ...createInitialVoiceState(null),
        playbackGeneration: state.playbackGeneration + 1,
        captureGeneration: state.captureGeneration + 1,
      };

    case "ENABLE_VOICE":
      return {
        ...state,
        voiceEnabled: true,
        lastError: null,
        blockedPlayback: null,
      };

    case "DISABLE_VOICE":
      return {
        ...state,
        voiceEnabled: false,
        speechState: state.speechState === "PLAYING_QUESTION" || state.speechState === "PLAYING_FEEDBACK" || state.speechState === "RECORDING" ? "IDLE" : state.speechState,
        preparingAudio: false,
        activePlaybackKind: null,
        micRequestPending: false,
        transitionTimerActive: false,
        autoQuestionEligible: false,
        blockedPlayback: null,
        playbackGeneration: state.playbackGeneration + 1,
        captureGeneration: state.captureGeneration + 1,
        invalidatedCaptureIds: rememberInvalidated(state.invalidatedCaptureIds, state.activeCapture?.captureId),
        activeCapture: null,
      };

    case "SET_READOUT_MODE":
      return { ...state, readoutMode: event.mode };

    case "SYNC_TURN": {
      if (sameTurn(state.turn, event.turn)) return state;
      const lessonChanged = !state.turn || !event.turn || state.turn.lessonId !== event.turn.lessonId;
      if (lessonChanged) {
        return {
          ...createInitialVoiceState(event.turn),
          playbackGeneration: state.playbackGeneration + 1,
          captureGeneration: state.captureGeneration + 1,
          lastFeedbackOutcome: event.feedbackOutcome ?? null,
          lastFeedbackId: event.feedbackId ?? null,
        };
      }
      const nextFeedback = Boolean(event.feedbackId && event.feedbackId !== state.lastFeedbackId);
      const outcome = event.feedbackOutcome ?? state.lastFeedbackOutcome;
      const needsGate = nextFeedback && (outcome === "incorrect" || outcome === "partial" || outcome === "uncertain");
      return {
        ...state,
        turn: event.turn,
        playbackGeneration: state.playbackGeneration + 1,
        preparingAudio: false,
        activePlaybackKind: null,
        transitionTimerActive: false,
        blockedPlayback: null,
        speechState: state.speechState === "PLAYING_QUESTION" || state.speechState === "PLAYING_FEEDBACK" ? "IDLE" : state.speechState,
        activeTranscript: null,
        lastFeedbackOutcome: event.feedbackOutcome ?? state.lastFeedbackOutcome,
        lastFeedbackId: event.feedbackId ?? state.lastFeedbackId,
        awaitingContinuation: needsGate ? true : state.awaitingContinuation,
        autoQuestionEligible: false,
      };
    }

    case "AUDIO_PREPARE_START": {
      if (!canPlayAudio(state)) return state;
      return {
        ...state,
        speechState: "IDLE",
        preparingAudio: true,
        activePlaybackKind: event.kind,
        readoutMode: event.readoutMode,
        transitionTimerActive: false,
        blockedPlayback: null,
        lastError: null,
        playbackGeneration: state.playbackGeneration + 1,
      };
    }

    case "AUDIO_PLAY_START": {
      if (event.generation !== state.playbackGeneration || !canPlayAudio(state)) return state;
      return {
        ...state,
        speechState: event.kind === "question" ? "PLAYING_QUESTION" : "PLAYING_FEEDBACK",
        preparingAudio: false,
        activePlaybackKind: event.kind,
        blockedPlayback: null,
        transitionTimerActive: false,
        speechSummaryText: event.summaryText ?? state.speechSummaryText,
        hasDenseContent: event.hasDenseContent ?? state.hasDenseContent,
      };
    }

    case "AUDIO_PLAY_BLOCKED": {
      if (event.generation !== state.playbackGeneration || !canPlayAudio(state)) return state;
      return {
        ...state,
        speechState: "IDLE",
        preparingAudio: false,
        activePlaybackKind: null,
        blockedPlayback: {
          kind: event.kind,
          segmentIndex: event.segmentIndex,
          readoutMode: event.readoutMode,
          generation: event.generation,
        },
      };
    }

    case "AUDIO_PLAY_END": {
      if (event.generation !== state.playbackGeneration) return state;
      const wasFeedback = state.speechState === "PLAYING_FEEDBACK";
      const startAutoTransition =
        wasFeedback &&
        state.voiceEnabled &&
        !state.replayedFeedback &&
        !state.awaitingContinuation &&
        state.lastFeedbackOutcome === "correct" &&
        event.hasNextQuestion !== false &&
        state.turn !== null;
      return {
        ...state,
        speechState: "IDLE",
        preparingAudio: false,
        activePlaybackKind: null,
        transitionTimerActive: startAutoTransition,
        autoQuestionEligible: false,
      };
    }

    case "AUDIO_PLAY_ERROR": {
      if (event.generation !== state.playbackGeneration) return state;
      return {
        ...state,
        speechState: state.speechState === "PLAYING_QUESTION" || state.speechState === "PLAYING_FEEDBACK" ? "IDLE" : state.speechState,
        preparingAudio: false,
        activePlaybackKind: null,
        lastError: event.error,
        transitionTimerActive: false,
      };
    }

    case "STOP_AUDIO":
      return {
        ...state,
        speechState: state.speechState === "PLAYING_QUESTION" || state.speechState === "PLAYING_FEEDBACK" ? "IDLE" : state.speechState,
        preparingAudio: false,
        activePlaybackKind: null,
        transitionTimerActive: false,
        autoQuestionEligible: false,
        blockedPlayback: null,
        playbackGeneration: state.playbackGeneration + 1,
      };

    case "REPLAY_QUESTION": {
      if (!canPlayAudio(state)) return state;
      return {
        ...state,
        speechState: "IDLE",
        preparingAudio: true,
        activePlaybackKind: "question",
        readoutMode: event.readoutMode ?? state.readoutMode,
        transitionTimerActive: false,
        autoQuestionEligible: false,
        blockedPlayback: null,
        lastError: null,
        playbackGeneration: state.playbackGeneration + 1,
      };
    }

    case "REPLAY_FEEDBACK": {
      if (!canPlayAudio(state)) return state;
      return {
        ...state,
        speechState: "IDLE",
        preparingAudio: true,
        activePlaybackKind: "feedback",
        transitionTimerActive: false,
        autoQuestionEligible: false,
        replayedFeedback: true,
        awaitingContinuation: state.turn !== null ? true : state.awaitingContinuation,
        blockedPlayback: null,
        lastError: null,
        playbackGeneration: state.playbackGeneration + 1,
      };
    }

    case "TRANSITION_START":
      return {
        ...state,
        transitionTimerActive: true,
        autoQuestionEligible: false,
      };

    case "TRANSITION_CANCEL":
      return {
        ...state,
        transitionTimerActive: false,
        autoQuestionEligible: false,
      };

    case "TRANSITION_COMPLETE":
      if (!state.transitionTimerActive || !state.voiceEnabled || state.awaitingContinuation) {
        return { ...state, transitionTimerActive: false, autoQuestionEligible: false };
      }
      return {
        ...state,
        transitionTimerActive: false,
        autoQuestionEligible: true,
      };

    case "CONTINUE_AFTER_FEEDBACK":
      return {
        ...state,
        awaitingContinuation: false,
        replayedFeedback: false,
        transitionTimerActive: false,
        autoQuestionEligible: state.voiceEnabled,
      };

    case "MIC_REQUEST_START": {
      if (state.micRequestPending || state.speechState === "RECORDING" || state.speechState === "TRANSCRIBING") {
        return state;
      }
      if (state.submissionPending || state.assessmentPending || state.awaitingContinuation) {
        return state;
      }
      return {
        ...state,
        speechState: "IDLE",
        preparingAudio: false,
        activePlaybackKind: null,
        blockedPlayback: null,
        transitionTimerActive: false,
        autoQuestionEligible: false,
        playbackGeneration: state.playbackGeneration + 1,
        captureGeneration: state.captureGeneration + 1,
        micRequestPending: true,
        activeCapture: event.capture,
        lastError: null,
      };
    }

    case "MIC_PERMISSION_GRANTED": {
      if (!state.micRequestPending || state.activeCapture?.captureId !== event.captureId) return state;
      return {
        ...state,
        micRequestPending: false,
        speechState: "RECORDING",
        preparingAudio: false,
        activePlaybackKind: null,
      };
    }

    case "MIC_PERMISSION_FAILED": {
      if (state.activeCapture?.captureId !== event.captureId) return state;
      return {
        ...state,
        micRequestPending: false,
        activeCapture: null,
        speechState: state.activeTranscript ? "REVIEWING_DRAFT" : "IDLE",
        lastError: event.error,
      };
    }

    case "MIC_STOP": {
      if (state.speechState !== "RECORDING" || !state.activeCapture) return state;
      return {
        ...state,
        speechState: "TRANSCRIBING",
        micRequestPending: false,
      };
    }

    case "MIC_CANCEL": {
      return {
        ...state,
        micRequestPending: false,
        speechState: state.activeTranscript ? "REVIEWING_DRAFT" : "IDLE",
        captureGeneration: state.captureGeneration + 1,
        invalidatedCaptureIds: rememberInvalidated(state.invalidatedCaptureIds, state.activeCapture?.captureId),
        activeCapture: null,
      };
    }

    case "DRAFT_EDITED":
      return {
        ...state,
        draftVersion: state.draftVersion + 1,
        activeTranscript: state.activeTranscript ? { ...state.activeTranscript, edited: true } : null,
      };

    case "TRANSCRIPT_ARRIVED": {
      if (!isCaptureActive(state, event.captureId)) return state;
      const capture = state.activeCapture!;
      const turnChanged =
        event.stale ||
        !state.turn ||
        state.turn.lessonId !== event.lessonId ||
        state.turn.questionId !== event.questionId ||
        state.turn.revision !== event.revision;
      if (turnChanged) {
        return {
          ...state,
          speechState: "IDLE",
          activeCapture: null,
          pendingTranscript: {
            transcriptId: event.transcriptId,
            text: event.text,
            partial: event.partial,
            lessonId: event.lessonId,
            questionId: event.questionId,
            revision: event.revision,
            stale: true,
            reason: "stale_question",
            suggestedOption: null,
          },
          lastError: "This transcript belongs to an earlier question and was kept as an unsent draft.",
        };
      }
      if (state.draftVersion !== capture.draftVersion) {
        return {
          ...state,
          speechState: "IDLE",
          activeCapture: null,
          pendingTranscript: {
            transcriptId: event.transcriptId,
            text: event.text,
            partial: event.partial,
            lessonId: event.lessonId,
            questionId: event.questionId,
            revision: event.revision,
            stale: false,
            reason: "edited",
            suggestedOption: event.suggestedOption,
          },
        };
      }
      return {
        ...state,
        speechState: "REVIEWING_DRAFT",
        activeCapture: null,
        pendingTranscript: null,
        activeTranscript: {
          transcriptId: event.transcriptId,
          originalText: event.text,
          edited: false,
          partial: event.partial,
          suggestedOption: event.suggestedOption,
        },
        lastError: null,
      };
    }

    case "TRANSCRIPT_EMPTY": {
      if (!isCaptureActive(state, event.captureId)) return state;
      return {
        ...state,
        speechState: state.activeTranscript ? "REVIEWING_DRAFT" : "IDLE",
        activeCapture: null,
        lastError: event.message,
      };
    }

    case "TRANSCRIPT_FAILED": {
      if (!isCaptureActive(state, event.captureId)) return state;
      return {
        ...state,
        speechState: state.activeTranscript ? "REVIEWING_DRAFT" : "IDLE",
        activeCapture: null,
        lastError: event.error,
      };
    }

    case "INSERT_PENDING_TRANSCRIPT": {
      if (!state.pendingTranscript || state.pendingTranscript.stale) return state;
      const pending = state.pendingTranscript;
      return {
        ...state,
        speechState: "REVIEWING_DRAFT",
        pendingTranscript: null,
        draftVersion: state.draftVersion + 1,
        activeTranscript: {
          transcriptId: pending.transcriptId,
          originalText: pending.text,
          edited: true,
          partial: pending.partial,
          suggestedOption: pending.suggestedOption,
        },
      };
    }

    case "DISMISS_PENDING_TRANSCRIPT":
      return {
        ...state,
        pendingTranscript: null,
      };

    case "SUBMIT_START": {
      const invalidated = rememberInvalidated(state.invalidatedCaptureIds, state.activeCapture?.captureId);
      const shouldCancelCapture = state.activeCapture !== null || state.micRequestPending;
      return {
        ...state,
        submissionPending: true,
        assessmentPending: true,
        preparingAudio: false,
        activePlaybackKind: null,
        blockedPlayback: null,
        transitionTimerActive: false,
        autoQuestionEligible: false,
        playbackGeneration: state.playbackGeneration + 1,
        captureGeneration: shouldCancelCapture ? state.captureGeneration + 1 : state.captureGeneration,
        micRequestPending: false,
        activeCapture: null,
        invalidatedCaptureIds: invalidated,
        speechState: "IDLE",
        lastError: null,
      };
    }

    case "ASSESSMENT_START":
      return {
        ...state,
        assessmentPending: true,
      };

    case "SUBMIT_SUCCESS": {
      const needsGate =
        event.outcome === "incorrect" ||
        event.outcome === "partial" ||
        event.outcome === "uncertain";
      return {
        ...state,
        submissionPending: false,
        assessmentPending: false,
        speechState: "IDLE",
        activeTranscript: null,
        pendingTranscript: null,
        turn: event.nextTurn,
        lastFeedbackOutcome: event.outcome,
        lastFeedbackId: event.feedbackId,
        replayedFeedback: false,
        awaitingContinuation: needsGate,
        transitionTimerActive: false,
        autoQuestionEligible: false,
      };
    }

    case "SUBMIT_ERROR":
      return {
        ...state,
        submissionPending: false,
        assessmentPending: false,
        lastError: event.error,
      };

    case "CLEAR_ERROR":
      return { ...state, lastError: null };
  }
}

export function canSubmitOptionNow(state: VoiceControllerState): boolean {
  return (
    !state.submissionPending &&
    !state.assessmentPending &&
    !state.awaitingContinuation &&
    !state.micRequestPending &&
    state.speechState !== "RECORDING" &&
    state.speechState !== "TRANSCRIBING"
  );
}

export function canStartRecordingNow(state: VoiceControllerState): boolean {
  return (
    !state.submissionPending &&
    !state.assessmentPending &&
    !state.awaitingContinuation &&
    !state.micRequestPending &&
    (state.speechState === "IDLE" || state.speechState === "PLAYING_QUESTION" || state.speechState === "REVIEWING_DRAFT")
  );
}

export function canTypeNow(state: VoiceControllerState): boolean {
  return !state.submissionPending && !state.assessmentPending && state.speechState !== "RECORDING";
}

const ORDINAL_WORDS = [
  "first",
  "second",
  "third",
  "fourth",
  "fifth",
  "sixth",
  "seventh",
  "eighth",
  "ninth",
  "tenth",
  "eleventh",
  "twelfth",
];

const REASONING_MARKERS =
  /\b(?:because|since|as|so|therefore|thus|although|though|while|when|if|unless|except|but|however|and|also|with|without|using|where|which|that)\b/i;

function normalizeUtterance(text: string): string {
  return text
    .trim()
    .replace(/^(?:please|um|uh|well|okay|ok)\b[\s,]*/i, "")
    .replace(/[.!?\s]+$/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function detectStandaloneOption(text: string, options: readonly OptionChoice[]): OptionChoice | null {
  if (!text || !options.length) return null;
  const raw = text.trim();
  if (/[,;:\n]/.test(raw)) return null;
  const normalized = normalizeUtterance(raw);
  if (!normalized) return null;
  const lowered = normalized.toLowerCase();

  const byId = new Map<string, OptionChoice>();
  const byText = new Map<string, OptionChoice[]>();
  const byOrdinal = new Map<string, OptionChoice>();
  const count = options.length;

  options.forEach((opt, idx) => {
    const id = String(opt.id ?? "").trim();
    const label = String(opt.text ?? "").trim();
    if (!id) return;
    const entry: OptionChoice = { id, text: label };
    byId.set(id.toLowerCase(), entry);
    const normLabel = normalizeUtterance(label).toLowerCase();
    if (normLabel) {
      const list = byText.get(normLabel) ?? [];
      list.push(entry);
      byText.set(normLabel, list);
    }
    byOrdinal.set(String(idx + 1), entry);
    if (idx < ORDINAL_WORDS.length) byOrdinal.set(ORDINAL_WORDS[idx], entry);
    if (idx === count - 1 && count >= 2) byOrdinal.set("last", entry);
  });

  const exactText = byText.get(lowered);
  if (exactText && exactText.length === 1) return exactText[0];
  if (REASONING_MARKERS.test(lowered)) return null;

  const prefix = "(?:(?:i\\s+(?:choose|pick|select|want|think|go\\s+with)|go\\s+with|choose|pick|select|answer|it\\s+is|it's)\\s+)?";
  const idMatch = lowered.match(new RegExp(`^${prefix}(?:(?:the\\s+)?(?:option|choice|letter|answer)\\s+)?([a-z0-9_-]+)(?:\\s*[.)])?(?:\\s+(?:option|choice))?$`, "i"));
  if (idMatch) {
    const token = idMatch[1].toLowerCase();
    const unique = new Map<string, OptionChoice>();
    const fromId = byId.get(token);
    if (fromId) unique.set(fromId.id, fromId);
    const fromOrd = byOrdinal.get(token);
    if (fromOrd) unique.set(fromOrd.id, fromOrd);
    if (unique.size === 1) return [...unique.values()][0];
  }

  const ordMatch = lowered.match(new RegExp(`^${prefix}(?:the\\s+)?([a-z0-9]+)\\s+(?:one|option|choice|answer)$`, "i"));
  if (ordMatch) {
    const fromOrd = byOrdinal.get(ordMatch[1].toLowerCase());
    if (fromOrd) return fromOrd;
  }

  return null;
}
