export const HINGLISH = "hinglish";

export type SpeechMode = "transcribe" | "codemix";

export interface SpeechInput {
  languageCode: string;
  mode: SpeechMode;
}

const LABELS: Record<string, string> = {
  "en-IN": "English",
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

export function speechInputFor(choice: string): SpeechInput {
  return choice === HINGLISH ? { languageCode: "hi-IN", mode: "codemix" } : { languageCode: choice, mode: "transcribe" };
}

export function speechInputOptions(languages: readonly string[], modes: readonly string[]): { value: string; label: string }[] {
  const options: { value: string; label: string }[] = [];
  for (const [code, label] of Object.entries(LABELS)) {
    if (!languages.includes(code)) continue;
    options.push({ value: code, label });
    if (code === "hi-IN" && modes.includes("codemix")) options.push({ value: HINGLISH, label: "Hinglish" });
  }
  return options;
}

const SILENCE_RMS = 0.002;

export function isSilent(pcm: Float32Array, rate: number): boolean {
  const size = Math.max(1, Math.round(rate * 0.02));
  for (let at = 0; at < pcm.length; at += size) {
    const end = Math.min(pcm.length, at + size);
    let sum = 0;
    for (let i = at; i < end; i++) sum += pcm[i] * pcm[i];
    if (Math.sqrt(sum / (end - at)) >= SILENCE_RMS) return false;
  }
  return true;
}
