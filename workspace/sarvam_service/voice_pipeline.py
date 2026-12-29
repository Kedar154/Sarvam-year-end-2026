from __future__ import annotations

import hashlib
import io
import json
import re
import struct
import wave
from dataclasses import dataclass
from typing import Any, Literal

ALLOWED_AUDIO_MIME_TYPES = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/vnd.wave": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "application/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/m4a": "mp4",
    "audio/x-m4a": "mp4",
    "audio/aac": "aac",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
}

ReadoutMode = Literal["concise", "full", "options_only"]
SpeechKind = Literal["question", "feedback"]

CLOSING_PROMPT = "You can choose an option or explain your own answer."
DENSE_CODE_NOTICE = "Please review the code shown on screen, or choose Full explanation to hear it."
DENSE_OPTIONS_NOTICE = "Please review the options shown on screen, or choose Read all options to hear them."

MAX_CONCISE_OPTION_CHARS = 120
MAX_CONCISE_OPTIONS_TOTAL_CHARS = 320
MAX_CONCISE_EXPLANATION_CHARS = 420

_ORDINAL_WORDS = [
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
]

_REASONING_MARKERS = re.compile(
    r"\b(?:because|since|as|so|therefore|thus|although|though|while|when|if|unless|except|but|however|and|also|with|without|using|where|which|that)\b",
    re.I,
)


class AudioValidationError(ValueError):
    def __init__(self, message: str, *, code: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class ValidatedAudio:
    data: bytes
    content_type: str
    container: str
    duration_seconds: float | None


@dataclass(frozen=True)
class SpeechSegment:
    index: int
    kind: str
    text: str


@dataclass(frozen=True)
class SpeechManifest:
    kind: SpeechKind
    readout_mode: ReadoutMode
    content_version: str
    segments: list[SpeechSegment]
    full_speech_text: str
    has_dense_content: bool


def normalize_audio_mime(raw: str | None) -> str:
    return (raw or "").split(";", 1)[0].strip().lower()


def _detect_container(data: bytes) -> str | None:
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if len(data) >= 4 and data[:4] == b"fLaC":
        return "flac"
    if len(data) >= 4 and data[:4] == b"OggS":
        return "ogg"
    if len(data) >= 4 and data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return "mp4"
    if len(data) >= 3 and data[:3] == b"ID3":
        return "mp3"
    if len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xF6) == 0xF0:
        return "aac"
    if len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:
        return "mp3"
    return None


def _parse_wav_duration(data: bytes) -> float:
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            frame_rate = wf.getframerate()
            frame_count = wf.getnframes()
            if channels <= 0 or sample_width <= 0 or frame_rate <= 0:
                raise AudioValidationError("WAV audio header is invalid.", code="invalid_audio", status_code=400)
            if frame_count <= 0:
                raise AudioValidationError("Audio recording contains no samples.", code="empty_audio", status_code=400)
            expected_bytes = frame_count * channels * sample_width
            actual_frames = wf.readframes(frame_count)
            if len(actual_frames) < min(expected_bytes, channels * sample_width):
                raise AudioValidationError("WAV audio payload is truncated or unreadable.", code="invalid_audio", status_code=400)
            return len(actual_frames) / float(frame_rate * channels * sample_width)
    except AudioValidationError:
        raise
    except (wave.Error, EOFError, struct.error, ValueError) as exc:
        raise AudioValidationError("WAV audio could not be decoded.", code="invalid_audio", status_code=400) from exc


def _parse_flac_duration(data: bytes) -> float | None:
    if len(data) < 42 or data[:4] != b"fLaC":
        return None
    block_header = data[4]
    block_type = block_header & 0x7F
    if block_type != 0:
        return None
    length = int.from_bytes(data[5:8], "big")
    if length < 34 or len(data) < 8 + 34:
        return None
    streaminfo = data[8:42]
    packed = int.from_bytes(streaminfo[10:18], "big")
    sample_rate = (packed >> 44) & 0xFFFFF
    total_samples = packed & 0xFFFFFFFFF
    if sample_rate <= 0 or total_samples <= 0:
        return None
    return total_samples / float(sample_rate)


def validate_audio_bytes(
    data: bytes,
    content_type: str | None,
    *,
    max_bytes: int,
    max_duration_seconds: float,
) -> ValidatedAudio:
    if not data:
        raise AudioValidationError("Audio recording is empty.", code="empty_audio", status_code=400)
    if len(data) > max_bytes:
        raise AudioValidationError(
            f"Audio exceeds the maximum allowed size ({max_bytes} bytes).",
            code="payload_too_large",
            status_code=413,
        )
    mime = normalize_audio_mime(content_type)
    expected_container = ALLOWED_AUDIO_MIME_TYPES.get(mime)
    if mime and expected_container is None:
        raise AudioValidationError(
            f"Unsupported audio media type: {mime}.",
            code="unsupported_media_type",
            status_code=415,
        )
    detected = _detect_container(data)
    if detected is None:
        raise AudioValidationError("Audio file could not be recognized or decoded.", code="invalid_audio", status_code=400)
    if expected_container and expected_container != detected:
        if not ({expected_container, detected} <= {"mp4", "aac"}):
            raise AudioValidationError("Audio content does not match the declared media type.", code="invalid_audio", status_code=400)
    duration: float | None = None
    if detected == "wav":
        duration = _parse_wav_duration(data)
    elif detected == "flac":
        duration = _parse_flac_duration(data)
    if duration is not None and duration > max_duration_seconds:
        raise AudioValidationError(
            f"Audio duration ({duration:.1f}s) exceeds the {max_duration_seconds:.0f}s limit.",
            code="audio_too_long",
            status_code=400,
        )
    canonical_mime = mime or {
        "wav": "audio/wav",
        "mp3": "audio/mpeg",
        "webm": "audio/webm",
        "ogg": "audio/ogg",
        "mp4": "audio/mp4",
        "aac": "audio/aac",
        "flac": "audio/flac",
    }[detected]
    return ValidatedAudio(data=data, content_type=canonical_mime, container=detected, duration_seconds=duration)


def _has_long_code(text: str) -> bool:
    for match in re.finditer(r"```[\s\S]*?```", text):
        if len(match.group(0)) >= 80 or match.group(0).count("\n") >= 3:
            return True
    if text.count("\n") >= 5 and re.search(r"[;{}()=>]", text):
        return True
    return False


def render_speakable_text(text: str, *, concise: bool = True) -> tuple[str, bool]:
    if not text:
        return "", False
    dense = _has_long_code(text)
    cleaned = re.sub(r"<!--[\s\S]*?-->", " ", text)
    if concise:
        def _code_repl(match: re.Match[str]) -> str:
            block = match.group(0)
            if len(block) >= 80 or block.count("\n") >= 3:
                return f" {DENSE_CODE_NOTICE} "
            inner = re.sub(r"^```[a-zA-Z0-9_-]*\s*|\s*```$", "", block).strip()
            return f" {inner} "
        cleaned = re.sub(r"```[\s\S]*?```", _code_repl, cleaned)
    else:
        cleaned = re.sub(r"```[a-zA-Z0-9_-]*\s*|\s*```", " ", cleaned)
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cleaned)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"^\s{0,3}#{1,6}\s+", "", cleaned, flags=re.M)
    cleaned = re.sub(r"^\s*>\s?", "", cleaned, flags=re.M)
    cleaned = re.sub(r"^\s*[-*+\u2022]\s+", "", cleaned, flags=re.M)
    cleaned = re.sub(r"(\*\*|~~)(\S[\s\S]*?)\1", r"\2", cleaned)
    cleaned = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"\1", cleaned)
    cleaned = re.sub(r"\s+->\s+|\s+=>\s+", " to ", cleaned)
    cleaned = re.sub(r"\u2014|\u2013", ", ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, dense


def split_bounded_segments(kind: str, text: str, max_chars: int) -> list[tuple[str, str]]:
    normalized = re.sub(r"\s+", " ", (text or "").strip())
    if not normalized:
        return []
    if len(normalized) <= max_chars:
        return [(kind, normalized)]
    sentences = re.split(r"(?<=[.!?])\s+", normalized)
    chunks: list[tuple[str, str]] = []
    current = ""
    for sentence in sentences:
        if not sentence:
            continue
        if len(sentence) > max_chars:
            if current:
                chunks.append((kind, current))
                current = ""
            clauses = re.split(r"(?<=[,;:])\s+", sentence)
            part = ""
            for clause in clauses:
                if len(clause) > max_chars:
                    if part:
                        chunks.append((kind, part))
                        part = ""
                    words = clause.split(" ")
                    buf = ""
                    for word in words:
                        candidate = f"{buf} {word}".strip() if buf else word
                        if len(candidate) <= max_chars:
                            buf = candidate
                        else:
                            if buf:
                                chunks.append((kind, buf))
                            while len(word) > max_chars:
                                chunks.append((kind, word[:max_chars]))
                                word = word[max_chars:]
                            buf = word
                    part = buf
                elif not part:
                    part = clause
                elif len(part) + 1 + len(clause) <= max_chars:
                    part = f"{part} {clause}"
                else:
                    chunks.append((kind, part))
                    part = clause
            if part:
                chunks.append((kind, part))
            continue
        if not current:
            current = sentence
        elif len(current) + 1 + len(sentence) <= max_chars:
            current = f"{current} {sentence}"
        else:
            chunks.append((kind, current))
            current = sentence
    if current:
        chunks.append((kind, current))
    return chunks


def _options_are_dense(options: list[dict[str, Any]]) -> bool:
    if len(options) > 5:
        return True
    total = 0
    for opt in options:
        text = str(opt.get("text") or "")
        if _has_long_code(text) or len(text) > MAX_CONCISE_OPTION_CHARS:
            return True
        total += len(text)
    return total > MAX_CONCISE_OPTIONS_TOTAL_CHARS


def _content_version(kind: str, readout_mode: str, identity: dict[str, Any], raw_segments: list[tuple[str, str]]) -> str:
    payload = {
        "kind": kind,
        "readout_mode": readout_mode,
        "question_id": identity.get("question_id"),
        "revision": identity.get("revision"),
        "segments": raw_segments,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def build_segment_manifest(
    public_state: dict[str, Any],
    *,
    kind: SpeechKind,
    readout_mode: ReadoutMode = "concise",
    max_chars: int = 450,
) -> SpeechManifest:
    concise = readout_mode == "concise"
    raw_segments: list[tuple[str, str]] = []
    has_dense = False

    if kind == "feedback":
        feedback_text = str(public_state.get("feedback") or "").strip()
        rendered, dense = render_speakable_text(feedback_text, concise=concise)
        has_dense = has_dense or dense
        raw_segments.extend(split_bounded_segments("feedback", rendered, max_chars))
    else:
        question = public_state.get("question")
        if not isinstance(question, dict):
            return SpeechManifest(
                kind=kind,
                readout_mode=readout_mode,
                content_version=_content_version(kind, readout_mode, public_state, []),
                segments=[],
                full_speech_text="",
                has_dense_content=False,
            )
        options = question.get("options") or []
        if readout_mode == "options_only":
            for opt in options:
                opt_id = str(opt.get("id") or "").strip()
                opt_text, dense = render_speakable_text(str(opt.get("text") or ""), concise=False)
                has_dense = has_dense or dense
                if opt_text:
                    label = f"Option {opt_id}: {opt_text}." if opt_id else f"{opt_text}."
                    raw_segments.extend(split_bounded_segments("option", label, max_chars))
            raw_segments.extend(split_bounded_segments("prompt", CLOSING_PROMPT, max_chars))
        else:
            explanation_text = str(question.get("explanation") or "").strip()
            example_text = str(question.get("example") or "").strip()
            context_text = str(question.get("context") or "").strip()
            prompt_text = str(question.get("question") or "").strip()

            if explanation_text:
                rendered_exp, dense_exp = render_speakable_text(explanation_text, concise=concise)
                has_dense = has_dense or dense_exp
                if concise and len(rendered_exp) > MAX_CONCISE_EXPLANATION_CHARS:
                    has_dense = True
                    first_sentence = re.split(r"(?<=[.!?])\s+", rendered_exp)[0]
                    snippet = first_sentence[:MAX_CONCISE_EXPLANATION_CHARS].strip()
                    rendered_exp = f"{snippet} For the full explanation, check the screen or choose Full explanation."
                raw_segments.extend(split_bounded_segments("explanation", rendered_exp, max_chars))

            if example_text and not concise:
                rendered_ex, dense_ex = render_speakable_text(example_text, concise=False)
                has_dense = has_dense or dense_ex
                raw_segments.extend(split_bounded_segments("example", f"Example: {rendered_ex}", max_chars))

            if context_text:
                rendered_ctx, dense_ctx = render_speakable_text(context_text, concise=concise)
                has_dense = has_dense or dense_ctx
                raw_segments.extend(split_bounded_segments("context", rendered_ctx, max_chars))

            if prompt_text:
                rendered_q, dense_q = render_speakable_text(prompt_text, concise=concise)
                has_dense = has_dense or dense_q
                raw_segments.extend(split_bounded_segments("question", rendered_q, max_chars))

            if options:
                dense_opts = _options_are_dense(options)
                has_dense = has_dense or dense_opts
                if concise and dense_opts:
                    raw_segments.extend(split_bounded_segments("options_notice", DENSE_OPTIONS_NOTICE, max_chars))
                else:
                    rendered_options: list[str] = []
                    for opt in options:
                        opt_id = str(opt.get("id") or "").strip()
                        opt_text, opt_dense = render_speakable_text(str(opt.get("text") or ""), concise=concise)
                        has_dense = has_dense or opt_dense
                        if opt_text:
                            rendered_options.append(f"Option {opt_id}: {opt_text}." if opt_id else f"{opt_text}.")
                    joined = " ".join(rendered_options)
                    raw_segments.extend(split_bounded_segments("options", joined, max_chars))

            raw_segments.extend(split_bounded_segments("prompt", CLOSING_PROMPT, max_chars))

    segments = [
        SpeechSegment(index=idx, kind=seg_kind, text=seg_text)
        for idx, (seg_kind, seg_text) in enumerate(raw_segments)
    ]
    full_text = " ".join(seg.text for seg in segments).strip()
    version = _content_version(kind, readout_mode, public_state, raw_segments)
    return SpeechManifest(
        kind=kind,
        readout_mode=readout_mode,
        content_version=version,
        segments=segments,
        full_speech_text=full_text,
        has_dense_content=has_dense,
    )


def _normalize_utterance(text: str) -> str:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^(?:please|um|uh|well|okay|ok)\b[\s,]*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"[.!?\s]+$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def detect_standalone_option(text: str, options: list[dict[str, Any]]) -> dict[str, str] | None:
    if not text or not options:
        return None
    raw_trimmed = text.strip()
    if "," in raw_trimmed or ";" in raw_trimmed or ":" in raw_trimmed or "\n" in raw_trimmed:
        return None
    normalized = _normalize_utterance(raw_trimmed)
    if not normalized:
        return None
    lowered = normalized.lower()

    by_id: dict[str, dict[str, str]] = {}
    by_text: dict[str, list[dict[str, str]]] = {}
    by_ordinal: dict[str, dict[str, str]] = {}

    count = len(options)
    for idx, opt in enumerate(options):
        opt_id = str(opt.get("id") or "").strip()
        opt_text = str(opt.get("text") or "").strip()
        if not opt_id:
            continue
        entry = {"id": opt_id, "text": opt_text}
        by_id[opt_id.lower()] = entry
        norm_text = _normalize_utterance(opt_text).lower()
        if norm_text:
            by_text.setdefault(norm_text, []).append(entry)
        num_str = str(idx + 1)
        by_ordinal[num_str] = entry
        if idx < len(_ORDINAL_WORDS):
            by_ordinal[_ORDINAL_WORDS[idx]] = entry
        if idx == count - 1 and count >= 2:
            by_ordinal["last"] = entry

    if lowered in by_text and len(by_text[lowered]) == 1:
        return by_text[lowered][0]

    if _REASONING_MARKERS.search(lowered):
        return None

    prefix = r"(?:(?:i\s+(?:choose|pick|select|want|think|go\s+with)|go\s+with|choose|pick|select|answer|it\s+is|it's)\s+)?"
    id_wrapper = re.compile(
        rf"^{prefix}(?:(?:the\s+)?(?:option|choice|letter|answer)\s+)?([a-z0-9_-]+)(?:\s*(?:[.)]))?(?:\s+(?:option|choice))?$",
        re.I,
    )
    match = id_wrapper.match(lowered)
    if match:
        token = match.group(1).lower()
        matches: dict[str, dict[str, str]] = {}
        if token in by_id:
            matches[by_id[token]["id"]] = by_id[token]
        if token in by_ordinal:
            matches[by_ordinal[token]["id"]] = by_ordinal[token]
        if len(matches) == 1:
            return next(iter(matches.values()))

    ordinal_wrapper = re.compile(
        rf"^{prefix}(?:the\s+)?([a-z0-9]+)\s+(?:one|option|choice|answer)$",
        re.I,
    )
    ord_match = ordinal_wrapper.match(lowered)
    if ord_match:
        token = ord_match.group(1).lower()
        if token in by_ordinal:
            return by_ordinal[token]

    return None


def extract_question_keyterms(public_state: dict[str, Any], limit: int = 24) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        val = raw.strip(".,:;()[]{}\"'` ")
        if 2 <= len(val) <= 64 and val.lower() not in seen:
            seen.add(val.lower())
            terms.append(val)

    question = public_state.get("question")
    if isinstance(question, dict):
        skill_name = str(question.get("skill_name") or "").strip()
        if skill_name:
            _add(skill_name)
        combined = " ".join(
            [
                str(question.get("context") or ""),
                str(question.get("question") or ""),
                " ".join(str(o.get("text") or "") for o in (question.get("options") or [])),
            ]
        )
        for token in re.findall(r"\b(?:[a-z]+_[a-z0-9_]+|[a-z]+[A-Z][a-zA-Z0-9]*|[A-Z]{2,}[A-Z0-9]*)\b", combined):
            _add(token)
            if len(terms) >= limit:
                return terms[:limit]
    return terms[:limit]
