"use client";

import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import type { FeedbackOutcome, LeadState } from "@/lib/classroom";
import { isSilent, speechInputFor } from "@/lib/speech-input";
import { encodeWav } from "@/lib/wav";
import {
  NEXT_QUESTION_PAUSE_MS,
  createInitialVoiceState,
  reduceVoiceState,
  type CaptureMeta,
  type PlaybackKind,
  type ReadoutMode,
  type TurnIdentity,
  type VoiceControllerState,
} from "@/lib/voice-controller";
import { capture, joinFrames, micProblem, resample, type Capture } from "./speech";

export interface SpeechCapabilities {
  tts_available: boolean;
  stt_available: boolean;
  provider_name: string;
  tts_model: string;
  stt_model: string;
  tts_speaker: string;
  tts_codec: string;
  default_language: string;
  tts_languages: string[];
  stt_languages: string[];
  stt_modes: string[];
  max_upload_bytes: number;
  max_duration_seconds: number;
  tts_max_chars: number;
  segment_max_chars: number;
  transcript_ttl_seconds: number;
  supports_streaming: boolean;
}

export interface SpeechSegmentPayload {
  lesson_id: string;
  question_id: string;
  revision: number;
  kind: PlaybackKind;
  readout_mode: ReadoutMode;
  language_code: string;
  content_version: string;
  segment_index: number;
  segment_count: number;
  segment_kind: string;
  segment_text: string;
  full_speech_text: string;
  has_dense_content: boolean;
  audio_base64: string;
  content_type: string;
  codec: string;
  model: string;
  speaker: string;
  latency_ms: number;
  request_id: string;
  ai_generated: boolean;
}

export interface VoiceTimings {
  timeToFirstAudioMs: number | null;
  lastSegmentGapMs: number | null;
  recordingToTranscriptMs: number | null;
  submissionToFeedbackMs: number | null;
}

interface TranscriptResponse {
  ok: boolean;
  transcript_id?: string;
  text?: string;
  language_code?: string | null;
  mode?: string;
  model?: string;
  capture_id?: string;
  lesson_id?: string;
  question_id?: string;
  revision?: number;
  stale?: boolean;
  partial?: boolean;
  suggested_option_id?: string | null;
  suggested_option_text?: string | null;
  error?: string;
  code?: string;
}

interface RetainedRecording {
  blob: Blob;
  capture: CaptureMeta;
  expiresAt: number;
}

const RETAIN_RETRY_MS = 120_000;
const DEFAULT_MAX_RECORDING_SECONDS = 30;
const SILENT_WAV_DATA_URL =
  "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";

function base64ToBlob(b64: string, contentType: string): Blob {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type: contentType || "audio/mpeg" });
}

function turnFromLead(lead: LeadState | undefined): TurnIdentity | null {
  if (!lead) return null;
  return {
    lessonId: lead.lesson_id,
    questionId: lead.question_id,
    revision: lead.revision,
  };
}

export function useClassroomVoice(params: {
  classroomId: string;
  lead: LeadState | undefined;
  active: boolean;
  onDraftFromTranscript: (text: string) => void;
}) {
  const { classroomId, lead, active, onDraftFromTranscript } = params;
  const [state, dispatch] = useReducer(
    reduceVoiceState,
    turnFromLead(lead),
    createInitialVoiceState,
  );
  const [capabilities, setCapabilities] = useState<SpeechCapabilities | null>(null);
  const [language, setLanguage] = useState<string>("en-IN");
  const [pickedSpeechInput, setSpeechInput] = useState<string | null>(null);
  const speechInput = pickedSpeechInput ?? language;
  const [timings, setTimings] = useState<VoiceTimings>({
    timeToFirstAudioMs: null,
    lastSegmentGapMs: null,
    recordingToTranscriptMs: null,
    submissionToFeedbackMs: null,
  });
  const [hasRetryAudio, setHasRetryAudio] = useState(false);

  const stateRef = useRef<VoiceControllerState>(state);
  stateRef.current = state;
  const sendEvent = useCallback((event: Parameters<typeof reduceVoiceState>[1]) => {
    const next = reduceVoiceState(stateRef.current, event);
    stateRef.current = next;
    dispatch(event);
    return next;
  }, []);
  const leadRef = useRef<LeadState | undefined>(lead);
  leadRef.current = lead;
  const onDraftRef = useRef(onDraftFromTranscript);
  onDraftRef.current = onDraftFromTranscript;
  const languageRef = useRef(language);
  languageRef.current = language;
  const speechInputRef = useRef(speechInput);
  speechInputRef.current = speechInput;
  const capabilitiesRef = useRef<SpeechCapabilities | null>(null);
  capabilitiesRef.current = capabilities;
  const maxRecordingSeconds = capabilities?.max_duration_seconds ?? DEFAULT_MAX_RECORDING_SECONDS;

  const audioElRef = useRef<HTMLAudioElement | null>(null);
  const objectUrlRef = useRef<string | null>(null);
  const playAbortRef = useRef<AbortController | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const transitionTimerRef = useRef<number | null>(null);
  const lastSegmentEndedAtRef = useRef<number | null>(null);
  const cachedBlockedRef = useRef<{ segment: SpeechSegmentPayload; kind: PlaybackKind; mode: ReadoutMode; generation: number } | null>(null);
  const lastFeedbackPlayedRef = useRef<string | null>(null);
  const lastQuestionPlayedRef = useRef<string | null>(null);
  const submitStartedAtRef = useRef<number | null>(null);

  const micCaptureRef = useRef<Capture | null>(null);
  const micRateRef = useRef(16000);
  const micFramesRef = useRef<Float32Array[]>([]);
  const micStartInFlightRef = useRef(false);
  const sttAbortRef = useRef<AbortController | null>(null);
  const retainedAudioRef = useRef<RetainedRecording | null>(null);

  const clearTransitionTimer = useCallback(() => {
    if (transitionTimerRef.current !== null) {
      window.clearTimeout(transitionTimerRef.current);
      transitionTimerRef.current = null;
    }
  }, []);

  const releaseObjectUrl = useCallback(() => {
    if (objectUrlRef.current) {
      URL.revokeObjectURL(objectUrlRef.current);
      objectUrlRef.current = null;
    }
  }, []);

  const stopAudioElement = useCallback(() => {
    playAbortRef.current?.abort();
    playAbortRef.current = null;
    const el = audioElRef.current;
    if (el) {
      el.onended = null;
      el.onerror = null;
      el.pause();
      el.removeAttribute("src");
      el.load();
    }
    releaseObjectUrl();
    cachedBlockedRef.current = null;
  }, [releaseObjectUrl]);

  const stopMicTracks = useCallback(() => {
    const cap = micCaptureRef.current;
    micCaptureRef.current = null;
    if (cap) cap.stop();
    micFramesRef.current = [];
    micStartInFlightRef.current = false;
  }, []);

  const clearRetainedAudio = useCallback(() => {
    retainedAudioRef.current = null;
    setHasRetryAudio(false);
  }, []);

  const cleanupAll = useCallback(() => {
    clearTransitionTimer();
    stopAudioElement();
    stopMicTracks();
    sttAbortRef.current?.abort();
    sttAbortRef.current = null;
    clearRetainedAudio();
  }, [clearRetainedAudio, clearTransitionTimer, stopAudioElement, stopMicTracks]);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/sarvam/speech/capabilities", { cache: "no-store" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: SpeechCapabilities | null) => {
        if (cancelled || !data) return;
        setCapabilities(data);
        setLanguage((prev) => (data.tts_languages.includes(prev) ? prev : data.default_language));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    sendEvent({
      type: "SYNC_TURN",
      turn: turnFromLead(lead),
      feedbackOutcome: lead?.last_outcome ?? null,
      feedbackId: lead?.last_feedback_id ?? null,
    });
  }, [lead?.lesson_id, lead?.question_id, lead?.revision, lead?.last_feedback_id, lead?.last_outcome, sendEvent]);

  useEffect(() => {
    if (!state.transitionTimerActive) {
      clearTransitionTimer();
      return;
    }
    clearTransitionTimer();
    transitionTimerRef.current = window.setTimeout(() => {
      transitionTimerRef.current = null;
      sendEvent({ type: "TRANSITION_COMPLETE" });
    }, NEXT_QUESTION_PAUSE_MS);
    return clearTransitionTimer;
  }, [state.transitionTimerActive, clearTransitionTimer, sendEvent]);

  useEffect(() => {
    return () => {
      cleanupAll();
      if (audioCtxRef.current) {
        void audioCtxRef.current.close().catch(() => {});
        audioCtxRef.current = null;
      }
    };
  }, [cleanupAll]);

  useEffect(() => {
    cleanupAll();
    lastFeedbackPlayedRef.current = null;
    lastQuestionPlayedRef.current = null;
  }, [classroomId, cleanupAll]);

  useEffect(() => {
    if (!active && state.voiceEnabled) {
      cleanupAll();
      sendEvent({ type: "DISABLE_VOICE" });
    }
  }, [active, state.voiceEnabled, cleanupAll, sendEvent]);

  const ensureAudioElement = useCallback((): HTMLAudioElement => {
    if (!audioElRef.current) {
      audioElRef.current = new Audio();
      audioElRef.current.preload = "auto";
    }
    return audioElRef.current;
  }, []);

  const unlockPlayback = useCallback(() => {
    const el = ensureAudioElement();
    el.src = SILENT_WAV_DATA_URL;
    const playAttempt = el.play();
    if (playAttempt && typeof playAttempt.then === "function") {
      playAttempt.then(() => {
        el.pause();
        el.currentTime = 0;
      }).catch(() => {});
    }
    if (typeof AudioContext !== "undefined") {
      try {
        if (!audioCtxRef.current) audioCtxRef.current = new AudioContext();
        if (audioCtxRef.current.state === "suspended") {
          void audioCtxRef.current.resume().catch(() => {});
        }
      } catch {}
    }
  }, [ensureAudioElement]);

  const fetchSegment = useCallback(
    async (
      turn: TurnIdentity,
      kind: PlaybackKind,
      readoutMode: ReadoutMode,
      segmentIndex: number,
      contentVersion: string | undefined,
      signal: AbortSignal,
    ): Promise<SpeechSegmentPayload> => {
      const response = await fetch(`/api/sarvam/classrooms/${encodeURIComponent(classroomId)}/speech`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        signal,
        body: JSON.stringify({
          question_id: turn.questionId,
          revision: turn.revision,
          kind,
          readout_mode: readoutMode,
          language_code: languageRef.current,
          segment_index: segmentIndex,
          content_version: contentVersion,
        }),
      });
      const body = (await response.json().catch(() => null)) as (SpeechSegmentPayload & { error?: string }) | null;
      if (!response.ok || !body?.audio_base64) {
        throw new Error(body?.error || "AI voice is temporarily unavailable.");
      }
      return body;
    },
    [classroomId],
  );

  const playOneBlob = useCallback(
    (segment: SpeechSegmentPayload, generation: number, kind: PlaybackKind, mode: ReadoutMode): Promise<"ended" | "blocked" | "aborted"> => {
      return new Promise((resolve) => {
        if (stateRef.current.playbackGeneration !== generation) {
          resolve("aborted");
          return;
        }
        const el = ensureAudioElement();
        releaseObjectUrl();
        const url = URL.createObjectURL(base64ToBlob(segment.audio_base64, segment.content_type));
        objectUrlRef.current = url;
        let settled = false;
        const done = (result: "ended" | "blocked" | "aborted") => {
          if (settled) return;
          settled = true;
          el.onended = null;
          el.onerror = null;
          if (result !== "blocked") releaseObjectUrl();
          resolve(result);
        };
        el.onended = () => done("ended");
        el.onerror = () => done("aborted");
        el.src = url;
        const p = el.play();
        if (p && typeof p.then === "function") {
          p.then(() => {
            if (stateRef.current.playbackGeneration !== generation) {
              el.pause();
              done("aborted");
            }
          }).catch((err: unknown) => {
            const name = err instanceof DOMException || err instanceof Error ? err.name : "";
            if (name === "NotAllowedError" || name === "AbortError") {
              cachedBlockedRef.current = { segment, kind, mode, generation };
              done("blocked");
            } else {
              done("aborted");
            }
          });
        }
      });
    },
    [ensureAudioElement, releaseObjectUrl],
  );

  const startPlayback = useCallback(
    async (
      kind: PlaybackKind,
      readoutMode: ReadoutMode = "concise",
      options?: { isReplay?: boolean; startIndex?: number; preloaded?: SpeechSegmentPayload },
    ) => {
      const currentLead = leadRef.current;
      const turn = turnFromLead(currentLead);
      if (!turn) return;
      if (kind === "question" && !currentLead?.question) return;
      if (kind === "feedback" && !currentLead?.feedback?.trim()) return;
      const snap = stateRef.current;
      if (
        snap.speechState === "RECORDING" ||
        snap.speechState === "TRANSCRIBING" ||
        snap.speechState === "REVIEWING_DRAFT" ||
        snap.micRequestPending
      ) {
        return;
      }

      stopAudioElement();
      clearTransitionTimer();
      const abort = new AbortController();
      playAbortRef.current = abort;

      const nextState = options?.isReplay
        ? sendEvent(
            kind === "question"
              ? { type: "REPLAY_QUESTION", readoutMode }
              : { type: "REPLAY_FEEDBACK" },
          )
        : sendEvent({ type: "AUDIO_PREPARE_START", kind, readoutMode });
      const generation = nextState.playbackGeneration;
      if (kind === "question") lastQuestionPlayedRef.current = turn.questionId;
      if (kind === "feedback" && currentLead?.last_feedback_id) {
        lastFeedbackPlayedRef.current = currentLead.last_feedback_id;
      }
      const startedAt = performance.now();
      const startIndex = options?.startIndex ?? 0;

      const isValid = () => {
        const cur = stateRef.current;
        if (cur.playbackGeneration !== generation) return false;
        if (abort.signal.aborted) return false;
        if (
          cur.speechState === "RECORDING" ||
          cur.speechState === "TRANSCRIBING" ||
          cur.speechState === "REVIEWING_DRAFT" ||
          cur.micRequestPending
        ) {
          return false;
        }
        return (
          cur.turn?.lessonId === turn.lessonId &&
          cur.turn?.questionId === turn.questionId &&
          cur.turn?.revision === turn.revision
        );
      };

      const fetched = new Map<number, SpeechSegmentPayload>();
      let contentVersion: string | undefined;
      let segmentCount = 1;
      lastSegmentEndedAtRef.current = null;

      try {
        const first = options?.preloaded ?? (await fetchSegment(turn, kind, readoutMode, startIndex, undefined, abort.signal));
        if (!isValid()) return;
        contentVersion = first.content_version;
        segmentCount = first.segment_count;
        fetched.set(startIndex, first);

        let inflightIndex: number | null = null;
        let inflightPromise: Promise<void> | null = null;
        const prefetchNext = (idx: number) => {
          if (idx >= segmentCount || fetched.has(idx) || inflightIndex === idx) return;
          inflightIndex = idx;
          inflightPromise = fetchSegment(turn, kind, readoutMode, idx, contentVersion, abort.signal)
            .then((seg) => {
              if (!isValid() || seg.content_version !== contentVersion) return;
              fetched.set(seg.segment_index, seg);
            })
            .catch(() => {})
            .finally(() => {
              if (inflightIndex === idx) {
                inflightIndex = null;
                inflightPromise = null;
              }
            });
        };

        for (let idx = startIndex; idx < segmentCount; idx++) {
          if (!isValid()) return;
          if (!fetched.has(idx)) {
            if (inflightIndex === idx && inflightPromise) await inflightPromise;
            if (!fetched.has(idx)) {
              const seg = await fetchSegment(turn, kind, readoutMode, idx, contentVersion, abort.signal);
              if (!isValid()) return;
              fetched.set(seg.segment_index, seg);
            }
          }
          const segment = fetched.get(idx);
          if (!segment || !isValid()) return;
          prefetchNext(idx + 1);

          if (idx === startIndex) {
            const ttfa = Math.round(performance.now() - startedAt);
            setTimings((prev) => ({ ...prev, timeToFirstAudioMs: ttfa }));
            sendEvent({
              type: "AUDIO_PLAY_START",
              kind,
              generation,
              summaryText: segment.full_speech_text,
              hasDenseContent: segment.has_dense_content,
            });
          } else if (lastSegmentEndedAtRef.current !== null) {
            const gap = Math.round(performance.now() - lastSegmentEndedAtRef.current);
            setTimings((prev) => ({ ...prev, lastSegmentGapMs: gap }));
          }

          const outcome = await playOneBlob(segment, generation, kind, readoutMode);
          if (outcome === "blocked") {
            sendEvent({ type: "AUDIO_PLAY_BLOCKED", kind, segmentIndex: idx, readoutMode, generation });
            return;
          }
          if (outcome === "aborted" || !isValid()) return;
          lastSegmentEndedAtRef.current = performance.now();
          fetched.delete(idx);
        }

        if (isValid()) {
          if (kind === "feedback" && currentLead?.last_feedback_id) {
            lastFeedbackPlayedRef.current = currentLead.last_feedback_id;
          }
          if (kind === "question") {
            lastQuestionPlayedRef.current = turn.questionId;
          }
          sendEvent({ type: "AUDIO_PLAY_END", generation, hasNextQuestion: Boolean(leadRef.current?.question) });
        }
      } catch (err) {
        if (abort.signal.aborted || stateRef.current.playbackGeneration !== generation) return;
        sendEvent({
          type: "AUDIO_PLAY_ERROR",
          generation,
          error: err instanceof Error ? err.message : "AI voice is temporarily unavailable.",
        });
      } finally {
        if (playAbortRef.current === abort) playAbortRef.current = null;
      }
    },
    [clearTransitionTimer, fetchSegment, playOneBlob, sendEvent, stopAudioElement],
  );

  const playBlocked = useCallback(() => {
    const blocked = stateRef.current.blockedPlayback;
    const cached = cachedBlockedRef.current;
    if (!blocked) return;
    unlockPlayback();
    void startPlayback(blocked.kind, blocked.readoutMode, {
      startIndex: blocked.segmentIndex,
      preloaded: cached && cached.segment.segment_index === blocked.segmentIndex ? cached.segment : undefined,
    });
  }, [startPlayback, unlockPlayback]);

  const enableVoice = useCallback(() => {
    unlockPlayback();
    const next = sendEvent({ type: "ENABLE_VOICE" });
    const currentLead = leadRef.current;
    if (!currentLead) return;
    if (currentLead.feedback && next.awaitingContinuation) {
      void startPlayback("feedback", "concise");
    } else if (currentLead.question && active) {
      void startPlayback("question", next.readoutMode);
    }
  }, [active, sendEvent, startPlayback, unlockPlayback]);

  const disableVoice = useCallback(() => {
    cleanupAll();
    sendEvent({ type: "DISABLE_VOICE" });
  }, [cleanupAll, sendEvent]);

  const stopAudio = useCallback(() => {
    stopAudioElement();
    clearTransitionTimer();
    sendEvent({ type: "STOP_AUDIO" });
  }, [clearTransitionTimer, sendEvent, stopAudioElement]);

  const replayQuestion = useCallback(
    (mode?: ReadoutMode) => {
      unlockPlayback();
      void startPlayback("question", mode ?? stateRef.current.readoutMode, { isReplay: true });
    },
    [startPlayback, unlockPlayback],
  );

  const replayFeedback = useCallback(() => {
    unlockPlayback();
    void startPlayback("feedback", "concise", { isReplay: true });
  }, [startPlayback, unlockPlayback]);

  const continueAfterFeedback = useCallback(() => {
    unlockPlayback();
    const next = sendEvent({ type: "CONTINUE_AFTER_FEEDBACK" });
    if (next.voiceEnabled && leadRef.current?.question) {
      void startPlayback("question", next.readoutMode);
    }
  }, [sendEvent, startPlayback, unlockPlayback]);

  const uploadRecording = useCallback(
    async (wavBlob: Blob, meta: CaptureMeta) => {
      const abort = new AbortController();
      sttAbortRef.current?.abort();
      sttAbortRef.current = abort;
      const startedAt = performance.now();
      retainedAudioRef.current = {
        blob: wavBlob,
        capture: meta,
        expiresAt: Date.now() + RETAIN_RETRY_MS,
      };
      setHasRetryAudio(true);

      const form = new FormData();
      form.append("file", wavBlob, "answer.wav");
      form.append("question_id", meta.questionId);
      form.append("revision", String(meta.revision));
      form.append("capture_id", meta.captureId);
      const spoken = speechInputFor(speechInputRef.current);
      form.append("mode", spoken.mode);
      form.append("language_code", spoken.languageCode);

      try {
        const response = await fetch(`/api/sarvam/classrooms/${encodeURIComponent(classroomId)}/transcripts`, {
          method: "POST",
          body: form,
          signal: abort.signal,
        });
        const data = (await response.json().catch(() => null)) as TranscriptResponse | null;
        if (abort.signal.aborted) return;
        const rtt = Math.round(performance.now() - startedAt);
        setTimings((prev) => ({ ...prev, recordingToTranscriptMs: rtt }));

        if (!response.ok || !data) {
          sendEvent({
            type: "TRANSCRIPT_FAILED",
            captureId: meta.captureId,
            error: data?.error || "Could not transcribe right now. Retry or type your answer.",
          });
          return;
        }
        if (!data.ok || !data.text?.trim()) {
          clearRetainedAudio();
          sendEvent({
            type: "TRANSCRIPT_EMPTY",
            captureId: meta.captureId,
            message: data.error || "No speech was detected. Record again or type your answer.",
          });
          return;
        }
        clearRetainedAudio();
        const suggested =
          data.suggested_option_id && data.suggested_option_text
            ? { id: data.suggested_option_id, text: data.suggested_option_text }
            : null;
        const wasEdited = stateRef.current.draftVersion !== meta.draftVersion;
        const curTurn = stateRef.current.turn;
        const isStale =
          Boolean(data.stale) ||
          !curTurn ||
          curTurn.lessonId !== meta.lessonId ||
          curTurn.questionId !== meta.questionId ||
          curTurn.revision !== meta.revision;
        const shouldPopulate =
          !isStale &&
          !wasEdited &&
          !stateRef.current.invalidatedCaptureIds.includes(meta.captureId) &&
          stateRef.current.activeCapture?.captureId === meta.captureId;

        sendEvent({
          type: "TRANSCRIPT_ARRIVED",
          captureId: meta.captureId,
          transcriptId: data.transcript_id || "",
          text: data.text.trim(),
          partial: Boolean(data.partial),
          lessonId: meta.lessonId,
          questionId: meta.questionId,
          revision: meta.revision,
          stale: isStale,
          suggestedOption: suggested,
        });
        if (shouldPopulate) {
          onDraftRef.current(data.text.trim());
        }
      } catch {
        if (abort.signal.aborted) return;
        sendEvent({
          type: "TRANSCRIPT_FAILED",
          captureId: meta.captureId,
          error: "Could not reach transcription service. Retry or type your answer.",
        });
      } finally {
        if (sttAbortRef.current === abort) sttAbortRef.current = null;
      }
    },
    [classroomId, clearRetainedAudio, sendEvent],
  );

  const startRecording = useCallback(() => {
    const turn = turnFromLead(leadRef.current);
    if (!turn) return;
    if (micStartInFlightRef.current || stateRef.current.micRequestPending) return;
    if (
      stateRef.current.speechState === "RECORDING" ||
      stateRef.current.speechState === "TRANSCRIBING" ||
      stateRef.current.submissionPending ||
      stateRef.current.assessmentPending ||
      stateRef.current.awaitingContinuation
    ) {
      return;
    }

    stopAudioElement();
    clearTransitionTimer();
    micStartInFlightRef.current = true;
    const captureMeta: CaptureMeta = {
      captureId: crypto.randomUUID(),
      lessonId: turn.lessonId,
      questionId: turn.questionId,
      revision: turn.revision,
      draftVersion: stateRef.current.draftVersion,
      startedAt: Date.now(),
    };
    const nextState = sendEvent({ type: "MIC_REQUEST_START", capture: captureMeta });
    const myGen = nextState.captureGeneration;

    capture((frame) => {
      if (stateRef.current.captureGeneration !== myGen) return;
      micFramesRef.current.push(frame);
    })
      .then((cap) => {
        micStartInFlightRef.current = false;
        if (stateRef.current.captureGeneration !== myGen || stateRef.current.activeCapture?.captureId !== captureMeta.captureId) {
          cap.stop();
          return;
        }
        micCaptureRef.current = cap;
        micRateRef.current = cap.rate;
        micFramesRef.current = [];
        sendEvent({ type: "MIC_PERMISSION_GRANTED", captureId: captureMeta.captureId });
      })
      .catch((err: unknown) => {
        micStartInFlightRef.current = false;
        if (stateRef.current.activeCapture?.captureId !== captureMeta.captureId) return;
        sendEvent({
          type: "MIC_PERMISSION_FAILED",
          captureId: captureMeta.captureId,
          error: micProblem(err),
        });
      });
  }, [clearTransitionTimer, sendEvent, stopAudioElement]);

  const stopRecording = useCallback(async () => {
    const activeCap = stateRef.current.activeCapture;
    if (!activeCap || stateRef.current.speechState !== "RECORDING") return;
    const cap = micCaptureRef.current;
    micCaptureRef.current = null;
    const frames = micFramesRef.current;
    micFramesRef.current = [];
    const rate = micRateRef.current;
    cap?.stop();
    sendEvent({ type: "MIC_STOP" });

    if (!frames.length) {
      sendEvent({
        type: "TRANSCRIPT_EMPTY",
        captureId: activeCap.captureId,
        message: "No audio was captured. Record again or type your answer.",
      });
      return;
    }
    const maxSec = capabilitiesRef.current?.max_duration_seconds ?? DEFAULT_MAX_RECORDING_SECONDS;
    const joined = joinFrames(frames);
    if (joined.length < rate * 0.25) {
      sendEvent({
        type: "TRANSCRIPT_EMPTY",
        captureId: activeCap.captureId,
        message: "Recording was too short. Hold your answer briefly or type instead.",
      });
      return;
    }
    if (isSilent(joined, rate)) {
      sendEvent({
        type: "TRANSCRIPT_EMPTY",
        captureId: activeCap.captureId,
        message: "No speech was detected. Check your microphone and record again.",
      });
      return;
    }
    const pcm16k = await resample(joined.subarray(0, Math.floor(rate * maxSec)), rate);
    const wavBytes = encodeWav(pcm16k, 16000);
    const copy = new Uint8Array(wavBytes.byteLength);
    copy.set(wavBytes);
    const wavBlob = new Blob([copy.buffer], { type: "audio/wav" });
    await uploadRecording(wavBlob, activeCap);
  }, [sendEvent, uploadRecording]);

  useEffect(() => {
    if (state.speechState !== "RECORDING") return;
    const timer = window.setTimeout(() => void stopRecording(), maxRecordingSeconds * 1000);
    return () => window.clearTimeout(timer);
  }, [maxRecordingSeconds, state.speechState, stopRecording]);

  const cancelRecording = useCallback(() => {
    stopMicTracks();
    sttAbortRef.current?.abort();
    sttAbortRef.current = null;
    sendEvent({ type: "MIC_CANCEL" });
  }, [sendEvent, stopMicTracks]);

  const retryTranscription = useCallback(() => {
    const retained = retainedAudioRef.current;
    if (!retained || Date.now() > retained.expiresAt) {
      clearRetainedAudio();
      return;
    }
    const captureMeta: CaptureMeta = {
      ...retained.capture,
      captureId: crypto.randomUUID(),
      draftVersion: stateRef.current.draftVersion,
    };
    sendEvent({ type: "MIC_REQUEST_START", capture: captureMeta });
    sendEvent({ type: "MIC_PERMISSION_GRANTED", captureId: captureMeta.captureId });
    sendEvent({ type: "MIC_STOP" });
    void uploadRecording(retained.blob, captureMeta);
  }, [clearRetainedAudio, sendEvent, uploadRecording]);

  const markDraftEdited = useCallback(() => {
    sendEvent({ type: "DRAFT_EDITED" });
  }, [sendEvent]);

  const insertPendingTranscript = useCallback(() => {
    const pending = stateRef.current.pendingTranscript;
    if (!pending || pending.stale) return;
    onDraftRef.current(pending.text);
    sendEvent({ type: "INSERT_PENDING_TRANSCRIPT" });
  }, [sendEvent]);

  const dismissPendingTranscript = useCallback(() => {
    sendEvent({ type: "DISMISS_PENDING_TRANSCRIPT" });
  }, [sendEvent]);

  const notifySubmitStart = useCallback(
    (inputMethod: "text" | "voice" | "option") => {
      stopAudioElement();
      clearTransitionTimer();
      stopMicTracks();
      sttAbortRef.current?.abort();
      sttAbortRef.current = null;
      submitStartedAtRef.current = performance.now();
      sendEvent({ type: "SUBMIT_START", inputMethod });
    },
    [clearTransitionTimer, sendEvent, stopAudioElement, stopMicTracks],
  );

  const notifySubmitSuccess = useCallback((nextLead: LeadState | undefined) => {
    if (submitStartedAtRef.current !== null) {
      const elapsed = Math.round(performance.now() - submitStartedAtRef.current);
      setTimings((prev) => ({ ...prev, submissionToFeedbackMs: elapsed }));
      submitStartedAtRef.current = null;
    }
    clearRetainedAudio();
    sendEvent({
      type: "SUBMIT_SUCCESS",
      outcome: nextLead?.last_outcome ?? null,
      feedbackId: nextLead?.last_feedback_id ?? null,
      nextTurn: turnFromLead(nextLead),
    });
  }, [clearRetainedAudio, sendEvent]);

  const notifySubmitError = useCallback((error: string) => {
    submitStartedAtRef.current = null;
    sendEvent({ type: "SUBMIT_ERROR", error });
  }, [sendEvent]);

  useEffect(() => {
    if (!state.voiceEnabled || !active || !lead) return;
    if (
      state.speechState !== "IDLE" ||
      state.preparingAudio ||
      state.micRequestPending ||
      state.submissionPending ||
      state.assessmentPending ||
      state.transitionTimerActive ||
      state.blockedPlayback
    ) {
      return;
    }
    const feedbackId = lead.last_feedback_id ?? null;
    if (feedbackId && lead.feedback && lastFeedbackPlayedRef.current !== feedbackId) {
      lastFeedbackPlayedRef.current = feedbackId;
      void startPlayback("feedback", "concise");
      return;
    }
    if (
      state.autoQuestionEligible &&
      !state.awaitingContinuation &&
      lead.question &&
      lastQuestionPlayedRef.current !== lead.question_id
    ) {
      lastQuestionPlayedRef.current = lead.question_id;
      void startPlayback("question", state.readoutMode);
    }
  }, [
    active,
    lead,
    state.voiceEnabled,
    state.speechState,
    state.preparingAudio,
    state.micRequestPending,
    state.submissionPending,
    state.assessmentPending,
    state.transitionTimerActive,
    state.blockedPlayback,
    state.autoQuestionEligible,
    state.awaitingContinuation,
    state.readoutMode,
    startPlayback,
  ]);

  return {
    state,
    capabilities,
    language,
    setLanguage,
    speechInput,
    setSpeechInput,
    maxRecordingSeconds,
    timings,
    hasRetryAudio,
    enableVoice,
    disableVoice,
    stopAudio,
    playBlocked,
    replayQuestion,
    replayFeedback,
    continueAfterFeedback,
    startRecording,
    stopRecording,
    cancelRecording,
    retryTranscription,
    markDraftEdited,
    insertPendingTranscript,
    dismissPendingTranscript,
    notifySubmitStart,
    notifySubmitSuccess,
    notifySubmitError,
    clearError: () => sendEvent({ type: "CLEAR_ERROR" }),
    cleanupAll,
  };
}
