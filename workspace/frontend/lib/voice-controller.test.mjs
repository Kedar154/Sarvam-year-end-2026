import test from "node:test";
import assert from "node:assert/strict";
import {
  NEXT_QUESTION_PAUSE_MS,
  canStartRecordingNow,
  canSubmitOptionNow,
  canTypeNow,
  createInitialVoiceState,
  detectStandaloneOption,
  reduceVoiceState,
} from "./voice-controller.ts";

const TURN_1 = { lessonId: "lesson-1", questionId: "q-1", revision: 1 };
const TURN_2 = { lessonId: "lesson-1", questionId: "q-2", revision: 2 };
const CAPTURE_1 = { captureId: "cap-1", lessonId: "lesson-1", questionId: "q-1", revision: 1, draftVersion: 0, startedAt: 1000 };

function step(state, event) {
  return reduceVoiceState(state, event);
}

test("Starts IDLE with voice disabled and no automatic playback", () => {
  const s = createInitialVoiceState(TURN_1);
  assert.equal(s.speechState, "IDLE");
  assert.equal(s.voiceEnabled, false);
  assert.equal(s.preparingAudio, false);
  assert.equal(s.transitionTimerActive, false);
});

test("Complete journey: question -> record -> transcribe -> review -> submit -> feedback -> 1.25s transition -> next question", () => {
  assert.equal(NEXT_QUESTION_PAUSE_MS, 1250);
  let s = createInitialVoiceState(TURN_1);
  s = step(s, { type: "ENABLE_VOICE" });
  s = step(s, { type: "AUDIO_PREPARE_START", kind: "question", readoutMode: "concise" });
  assert.equal(s.speechState, "IDLE");
  assert.equal(s.preparingAudio, true);
  assert.equal(canSubmitOptionNow(s), true);

  s = step(s, { type: "AUDIO_PLAY_START", kind: "question", generation: s.playbackGeneration, summaryText: "Question text" });
  assert.equal(s.speechState, "PLAYING_QUESTION");
  assert.equal(canSubmitOptionNow(s), true);

  s = step(s, { type: "MIC_REQUEST_START", capture: CAPTURE_1 });
  assert.equal(s.speechState, "IDLE");
  assert.equal(s.micRequestPending, true);
  const blockedStart = step(s, { type: "MIC_REQUEST_START", capture: { ...CAPTURE_1, captureId: "cap-2" } });
  assert.equal(blockedStart.activeCapture.captureId, "cap-1");

  s = step(s, { type: "MIC_PERMISSION_GRANTED", captureId: "cap-1" });
  assert.equal(s.speechState, "RECORDING");
  assert.equal(canTypeNow(s), false);
  assert.equal(canSubmitOptionNow(s), false);

  s = step(s, { type: "MIC_STOP" });
  assert.equal(s.speechState, "TRANSCRIBING");
  assert.equal(canTypeNow(s), true);

  s = step(s, {
    type: "TRANSCRIPT_ARRIVED",
    captureId: "cap-1",
    transcriptId: "tr-1",
    text: "Validate before writing",
    partial: false,
    lessonId: TURN_1.lessonId,
    questionId: TURN_1.questionId,
    revision: TURN_1.revision,
    stale: false,
    suggestedOption: null,
  });
  assert.equal(s.speechState, "REVIEWING_DRAFT");
  assert.equal(s.activeTranscript.transcriptId, "tr-1");

  s = step(s, { type: "SUBMIT_START", inputMethod: "voice" });
  assert.equal(s.speechState, "IDLE");
  assert.equal(s.submissionPending, true);

  s = step(s, { type: "SUBMIT_SUCCESS", outcome: "correct", feedbackId: "fb-1", nextTurn: TURN_2 });
  assert.equal(s.awaitingContinuation, false);

  s = step(s, { type: "AUDIO_PREPARE_START", kind: "feedback", readoutMode: "concise" });
  s = step(s, { type: "AUDIO_PLAY_START", kind: "feedback", generation: s.playbackGeneration });
  assert.equal(s.speechState, "PLAYING_FEEDBACK");

  s = step(s, { type: "AUDIO_PLAY_END", generation: s.playbackGeneration, hasNextQuestion: true });
  assert.equal(s.speechState, "IDLE");
  assert.equal(s.transitionTimerActive, true);

  s = step(s, { type: "TRANSITION_COMPLETE" });
  assert.equal(s.transitionTimerActive, false);
  assert.equal(s.autoQuestionEligible, true);
});

test("Incorrect and partial answers require explicit continuation", () => {
  for (const outcome of ["incorrect", "partial", "uncertain"]) {
    let s = createInitialVoiceState(TURN_1);
    s = step(s, { type: "ENABLE_VOICE" });
    s = step(s, { type: "SUBMIT_SUCCESS", outcome, feedbackId: "fb-1", nextTurn: TURN_2 });
    assert.equal(s.awaitingContinuation, true);
    assert.equal(canStartRecordingNow(s), false);
    assert.equal(canSubmitOptionNow(s), false);

    s = step(s, { type: "AUDIO_PREPARE_START", kind: "feedback", readoutMode: "concise" });
    s = step(s, { type: "AUDIO_PLAY_START", kind: "feedback", generation: s.playbackGeneration });
    s = step(s, { type: "AUDIO_PLAY_END", generation: s.playbackGeneration, hasNextQuestion: true });
    assert.equal(s.transitionTimerActive, false);
    assert.equal(s.autoQuestionEligible, false);

    s = step(s, { type: "CONTINUE_AFTER_FEEDBACK" });
    assert.equal(s.awaitingContinuation, false);
    assert.equal(s.autoQuestionEligible, true);
  }
});

test("Replay feedback cancels transition and gates next readout behind Continue", () => {
  let s = createInitialVoiceState(TURN_1);
  s = step(s, { type: "ENABLE_VOICE" });
  s = step(s, { type: "SUBMIT_SUCCESS", outcome: "correct", feedbackId: "fb-1", nextTurn: TURN_2 });
  s = step(s, { type: "AUDIO_PREPARE_START", kind: "feedback", readoutMode: "concise" });
  s = step(s, { type: "AUDIO_PLAY_START", kind: "feedback", generation: s.playbackGeneration });
  s = step(s, { type: "AUDIO_PLAY_END", generation: s.playbackGeneration, hasNextQuestion: true });
  assert.equal(s.transitionTimerActive, true);

  s = step(s, { type: "REPLAY_FEEDBACK" });
  assert.equal(s.transitionTimerActive, false);
  assert.equal(s.replayedFeedback, true);
  assert.equal(s.awaitingContinuation, true);

  s = step(s, { type: "AUDIO_PLAY_START", kind: "feedback", generation: s.playbackGeneration });
  s = step(s, { type: "AUDIO_PLAY_END", generation: s.playbackGeneration, hasNextQuestion: true });
  assert.equal(s.transitionTimerActive, false);
  assert.equal(s.awaitingContinuation, true);
});

test("Playback is excluded during recording, transcribing, and draft review", () => {
  let s = createInitialVoiceState(TURN_1);
  s = step(s, { type: "MIC_REQUEST_START", capture: CAPTURE_1 });
  const oldGen = s.playbackGeneration;
  s = step(s, { type: "AUDIO_PREPARE_START", kind: "question", readoutMode: "concise" });
  assert.equal(s.preparingAudio, false);

  s = step(s, { type: "MIC_PERMISSION_GRANTED", captureId: "cap-1" });
  s = step(s, { type: "AUDIO_PLAY_START", kind: "question", generation: oldGen });
  assert.equal(s.speechState, "RECORDING");

  s = step(s, { type: "MIC_STOP" });
  s = step(s, { type: "REPLAY_QUESTION" });
  assert.equal(s.speechState, "TRANSCRIBING");
});

test("Typed edit during transcription keeps arriving transcript separate", () => {
  let s = createInitialVoiceState(TURN_1);
  s = step(s, { type: "MIC_REQUEST_START", capture: CAPTURE_1 });
  s = step(s, { type: "MIC_PERMISSION_GRANTED", captureId: "cap-1" });
  s = step(s, { type: "MIC_STOP" });
  s = step(s, { type: "DRAFT_EDITED" });

  s = step(s, {
    type: "TRANSCRIPT_ARRIVED",
    captureId: "cap-1",
    transcriptId: "tr-edit",
    text: "Spoken draft",
    partial: false,
    lessonId: TURN_1.lessonId,
    questionId: TURN_1.questionId,
    revision: TURN_1.revision,
    stale: false,
    suggestedOption: null,
  });
  assert.equal(s.speechState, "IDLE");
  assert.equal(s.pendingTranscript.reason, "edited");
  assert.equal(s.pendingTranscript.text, "Spoken draft");

  s = step(s, { type: "INSERT_PENDING_TRANSCRIPT" });
  assert.equal(s.speechState, "REVIEWING_DRAFT");
  assert.equal(s.pendingTranscript, null);
  assert.equal(s.activeTranscript.transcriptId, "tr-edit");
  assert.equal(s.activeTranscript.edited, true);
});

test("Typed submission during transcription invalidates late capture result", () => {
  let s = createInitialVoiceState(TURN_1);
  s = step(s, { type: "MIC_REQUEST_START", capture: CAPTURE_1 });
  s = step(s, { type: "MIC_PERMISSION_GRANTED", captureId: "cap-1" });
  s = step(s, { type: "MIC_STOP" });
  s = step(s, { type: "SUBMIT_START", inputMethod: "text" });
  s = step(s, { type: "SUBMIT_SUCCESS", outcome: "correct", feedbackId: "fb-1", nextTurn: TURN_2 });

  const after = step(s, {
    type: "TRANSCRIPT_ARRIVED",
    captureId: "cap-1",
    transcriptId: "tr-late",
    text: "Late spoken text",
    partial: false,
    lessonId: TURN_1.lessonId,
    questionId: TURN_1.questionId,
    revision: TURN_1.revision,
    stale: false,
    suggestedOption: null,
  });
  assert.equal(after.pendingTranscript, null);
  assert.equal(after.activeTranscript, null);
  assert.equal(after.speechState, "IDLE");
});

test("Stale transcript from an earlier question is preserved as unsent and never rebound", () => {
  let s = createInitialVoiceState(TURN_1);
  s = step(s, { type: "MIC_REQUEST_START", capture: CAPTURE_1 });
  s = step(s, { type: "MIC_PERMISSION_GRANTED", captureId: "cap-1" });
  s = step(s, { type: "MIC_STOP" });
  s = step(s, { type: "SYNC_TURN", turn: TURN_2 });

  s = step(s, {
    type: "TRANSCRIPT_ARRIVED",
    captureId: "cap-1",
    transcriptId: "tr-old",
    text: "Old answer",
    partial: false,
    lessonId: TURN_1.lessonId,
    questionId: TURN_1.questionId,
    revision: TURN_1.revision,
    stale: true,
    suggestedOption: null,
  });
  assert.equal(s.pendingTranscript.stale, true);
  assert.equal(s.pendingTranscript.reason, "stale_question");
  assert.equal(s.activeTranscript, null);

  const refused = step(s, { type: "INSERT_PENDING_TRANSCRIPT" });
  assert.equal(refused.activeTranscript, null);
  assert.equal(refused.pendingTranscript.stale, true);
});

test("Out-of-order synthesis responses with stale generation are ignored", () => {
  let s = createInitialVoiceState(TURN_1);
  s = step(s, { type: "AUDIO_PREPARE_START", kind: "question", readoutMode: "concise" });
  const staleGen = s.playbackGeneration;
  s = step(s, { type: "STOP_AUDIO" });
  const after = step(s, { type: "AUDIO_PLAY_START", kind: "question", generation: staleGen });
  assert.equal(after.speechState, "IDLE");
});

test("Blocked playback, mic denial, silence, and disable voice recover cleanly", () => {
  let s = createInitialVoiceState(TURN_1);
  s = step(s, { type: "ENABLE_VOICE" });
  s = step(s, { type: "AUDIO_PREPARE_START", kind: "question", readoutMode: "concise" });
  s = step(s, { type: "AUDIO_PLAY_BLOCKED", kind: "question", segmentIndex: 0, readoutMode: "concise", generation: s.playbackGeneration });
  assert.equal(s.speechState, "IDLE");
  assert.equal(s.blockedPlayback.kind, "question");

  s = step(s, { type: "MIC_REQUEST_START", capture: CAPTURE_1 });
  s = step(s, { type: "MIC_PERMISSION_FAILED", captureId: "cap-1", error: "Allow microphone access" });
  assert.equal(s.speechState, "IDLE");
  assert.equal(s.micRequestPending, false);
  assert.equal(s.lastError, "Allow microphone access");

  s = step(s, { type: "MIC_REQUEST_START", capture: { ...CAPTURE_1, captureId: "cap-2" } });
  s = step(s, { type: "MIC_PERMISSION_GRANTED", captureId: "cap-2" });
  s = step(s, { type: "MIC_STOP" });
  s = step(s, { type: "TRANSCRIPT_EMPTY", captureId: "cap-2", message: "No speech detected" });
  assert.equal(s.speechState, "IDLE");
  assert.equal(s.lastError, "No speech detected");

  s = step(s, { type: "DISABLE_VOICE" });
  assert.equal(s.voiceEnabled, false);
  assert.equal(s.blockedPlayback, null);
});

test("detectStandaloneOption handles arbitrary IDs and keeps choice plus reasoning intact", () => {
  const options = [
    { id: "opt1", text: "Store in memory" },
    { id: "opt2", text: "Persist to database" },
    { id: "opt3", text: "Queue asynchronously" },
  ];
  assert.deepEqual(detectStandaloneOption("option opt2", options), options[1]);
  assert.deepEqual(detectStandaloneOption("third option", options), options[2]);
  assert.deepEqual(detectStandaloneOption("Queue asynchronously", options), options[2]);
  assert.equal(detectStandaloneOption("Option opt2 because durability matters", options), null);
  assert.equal(detectStandaloneOption("opt1, since memory is faster", options), null);
});
