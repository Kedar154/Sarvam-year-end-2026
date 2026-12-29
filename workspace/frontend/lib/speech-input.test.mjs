import test from "node:test";
import assert from "node:assert/strict";
import { HINGLISH, isSilent, speechInputFor, speechInputOptions } from "./speech-input.ts";

const tone = (level, seconds = 1, rate = 16000) => Float32Array.from({ length: rate * seconds }, (_, i) => level * Math.sin((2 * Math.PI * 220 * i) / rate));

test("English, Hindi and Hinglish map to the right Saaras language and mode", () => {
  assert.deepEqual(speechInputFor("en-IN"), { languageCode: "en-IN", mode: "transcribe" });
  assert.deepEqual(speechInputFor("hi-IN"), { languageCode: "hi-IN", mode: "transcribe" });
  assert.deepEqual(speechInputFor(HINGLISH), { languageCode: "hi-IN", mode: "codemix" });
});

test("Hinglish is offered only when the server supports Hindi and codemix", () => {
  assert.deepEqual(speechInputOptions(["en-IN", "hi-IN", "unknown"], ["transcribe", "codemix"]).map((o) => o.label), ["English", "Hindi", "Hinglish"]);
  assert.deepEqual(speechInputOptions(["en-IN", "hi-IN"], ["transcribe"]).map((o) => o.label), ["English", "Hindi"]);
  assert.deepEqual(speechInputOptions(["en-IN"], ["codemix"]).map((o) => o.label), ["English"]);
});

test("A dead mic is silent; quiet speech and a short word are not", () => {
  assert.equal(isSilent(new Float32Array(16000), 16000), true);
  assert.equal(isSilent(tone(0.0005), 16000), true);
  assert.equal(isSilent(tone(0.01), 16000), false);
  const word = new Float32Array(48000);
  word.set(tone(0.05, 0.25), 20000);
  assert.equal(isSilent(word, 16000), false);
});
