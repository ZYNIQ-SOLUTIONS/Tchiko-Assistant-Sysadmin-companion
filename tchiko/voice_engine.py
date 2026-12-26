"""Ultra-Fast Natural Live Voice Interaction Engine for Tchiko (`tchiko/voice_engine.py`).

Live mode defaults to the upgrade stack: vLLM streaming STT (`granite-speech` /
`parakeet`, with Qwen3-ASR / Voxtral alternatives), Silero VAD turn detection and
barge-in, and CosyVoice3 voice-clone TTS (Kokoro/phonon for short acks). Native
Linux PipeWire (`pw-record --latency 20ms`, `pw-cat --playback --raw --latency 25ms`)
with ALSA fallbacks remains the capture/playback path. Ollama `lfm3-audio:2b` is
kept only as an explicit legacy option.

Key low-latency & naturalness features:
- 20ms frame capture with RMS + Zero-Crossing Rate (ZCR) voice-band VAD, 60ms onset guard,
  400ms pre-speech ring buffer, and adaptive speech-length endpointing (420ms-675ms).
- Leading/trailing silence trimming before STT (~80ms transcription, fewer hallucinations).
- True zero-disk chunked raw 24kHz PCM streaming directly into a persistent `pw-cat`
  playback stream (TTFA ~35-50ms vs 700-1500ms buffered WAV).
- Real-time speaker RMS tracking for echo-aware `<15ms` barge-in interruption.
- Live token-to-speech streaming (`VoiceStreamSession`) so Tchiko begins speaking sentence 1
  while the LLM is still streaming sentence 2.
"""

from __future__ import annotations

import base64
import collections
import http.client
import io
import json
import logging
import math
import queue
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import inspect
import urllib.request
import wave
from pathlib import Path
from typing import Any, Callable, Deque, Iterator, List, Optional, Tuple

from .config_manager import (
    ConfigManager,
    local_backend_preference,
    ollama_base_urls,
    vllm_api_key,
    vllm_base_urls,
)
from .live_models import DEFAULT_STT_MODEL, VOICE_MODELS as LIVE_VOICE_MODELS
from .model_probe_cache import (
    clear_probe_failure,
    get_cached_models,
    is_probe_in_backoff,
    pooled_urlopen,
    store_cached_models,
    store_probe_failure,
)

_ORIG_URLOPEN = urllib.request.urlopen
_log = logging.getLogger("tchiko.voice_engine")


def _invoke_transcript_callback(
    callback: Callable[..., Any],
    text: str,
    generation: int,
    session: Optional[int] = None,
) -> None:
    """Call a transcript callback, passing generation and session only when accepted.

    Arity is decided before the call. A ``TypeError`` raised inside the callback
    is not treated as an argument-count mismatch, so the callback is not invoked twice.
    """
    try:
        signature = inspect.signature(callback)
    except (TypeError, ValueError):
        try:
            if not callable(callback) or callback.__call__ is callback:
                raise ValueError("callback signature unavailable")
            signature = inspect.signature(callback.__call__)
        except (AttributeError, TypeError, ValueError):
            # Keep the legacy two-argument contract when neither the callback
            # nor its __call__ can be inspected. A third positional argument
            # breaks two-argument callbacks, and retrying after a TypeError
            # can invoke a callback twice.
            callback(text, generation)
            return
    positional_params = [
        param
        for param in signature.parameters.values()
        if param.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    accepts_varargs = any(
        param.kind == inspect.Parameter.VAR_POSITIONAL for param in signature.parameters.values()
    )
    session_param = signature.parameters.get("session")
    args: list[Any] = []
    if positional_params or accepts_varargs:
        args.append(text)
    if len(positional_params) >= 2 or accepts_varargs:
        args.append(generation)
    kwargs: dict[str, Any] = {}
    if session is not None and session_param is not None:
        if session_param.kind == inspect.Parameter.KEYWORD_ONLY:
            kwargs["session"] = int(session)
        elif (
            session_param.kind
            in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            and len(positional_params) >= 3
            and positional_params[2].name == "session"
        ):
            args.append(int(session))
        elif session_param.kind == inspect.Parameter.POSITIONAL_OR_KEYWORD:
            kwargs["session"] = int(session)
    if kwargs:
        callback(*args, **kwargs)
    elif args:
        callback(*args)
    else:
        callback()

VOICE_CHOICES = (
    ("female-american-english", "Female — American English"),
    ("male-american-english", "Male — American English"),
    ("female-british-english", "Female — British English"),
    ("male-british-english", "Male — British English"),
    ("female-english", "Female — Neutral English"),
    ("male-english", "Male — Neutral English"),
    ("female-arabic", "Female — Arabic"),
    ("male-arabic", "Male — Arabic"),
    ("female-french", "Female — French"),
    ("male-french", "Male — French"),
    ("female-spanish", "Female — Spanish"),
    ("male-spanish", "Male — Spanish"),
    ("female-german", "Female — German"),
    ("male-german", "Male — German"),
    ("female-italian", "Female — Italian"),
    ("male-italian", "Male — Italian"),
    ("female-portuguese", "Female — Portuguese"),
    ("male-portuguese", "Male — Portuguese"),
    ("female-japanese", "Female — Japanese"),
    ("male-japanese", "Male — Japanese"),
    ("female-korean", "Female — Korean"),
    ("male-korean", "Male — Korean"),
    ("female-chinese", "Female — Chinese"),
    ("male-chinese", "Male — Chinese"),
    ("female-turkish", "Female — Turkish"),
    ("male-turkish", "Male — Turkish"),
    ("female-dutch", "Female — Dutch"),
    ("male-dutch", "Male — Dutch"),
    ("female-polish", "Female — Polish"),
    ("male-polish", "Male — Polish"),
    ("female-swedish", "Female — Swedish"),
    ("male-swedish", "Male — Swedish"),
    ("female-danish", "Female — Danish"),
    ("male-danish", "Male — Danish"),
    ("female-finnish", "Female — Finnish"),
    ("male-finnish", "Male — Finnish"),
    ("female-greek", "Female — Greek"),
    ("male-greek", "Male — Greek"),
    ("female-hebrew", "Female — Hebrew"),
    ("male-hebrew", "Male — Hebrew"),
)

VOICE_MODELS = LIVE_VOICE_MODELS

_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U00002600-\U000027BF"
    "\U0001FA00-\U0001FAFF"
    "]+",
    flags=re.UNICODE,
)

# Short casual prompts that don't need a "starting now" acknowledgement before answering.
_CASUAL_NO_ACK_RE = re.compile(
    r"^(?:hi|hey|hello|yo|sup|thanks|thank you|bye|goodbye|good morning|good afternoon|good evening|good night|"
    r"how are you|how(?:'s| is) it going|what'?s up|who are you|stop|cancel|never ?mind|ok|okay|cool|nice|great|awesome)[\s!?.]*$",
    re.IGNORECASE,
)

# Action verbs that clearly benefit from a warm start ack when execution takes >180ms.
_ACTION_PROMPT_RE = re.compile(
    r"\b(install|uninstall|remove|update|upgrade|fix|repair|diagnose|check|audit|scan|create|make|setup|set up|"
    r"configure|restart|start|stop|kill|deploy|build|run|open|launch|navigate|clean|vacuum|rotate|delete|"
    r"backup|clone|pull|push|download|look|inspect|search)\b",
    re.IGNORECASE,
)

_UNIX_PATH_RE = re.compile(r"(?:~|(?:/[A-Za-z0-9._-]+){2,})")
_STT_HALLUCINATION_RE = re.compile(
    r"^(?:\[?blank_audio\]?|\(?silence\)?|\(?music\)?|\(?applause\)?|thank you\.?|thanks for watching\.?|"
    r"you\.?|bye\.?|subtitles by .*|♪+|\.+|,|\?)$",
    re.IGNORECASE,
)

_INSTANT_MUTE_RE = re.compile(
    r"^(?:please\s+)?(?:stop\s+talking|be\s+quiet|quiet|shush|hush|shut\s+up|mute\s+yourself)[\s!?.]*$",
    re.IGNORECASE,
)
_INSTANT_STOP_DESKTOP_RE = re.compile(
    r"^(?:please\s+)?(?:stop\s+(?:desktop\s+control|moving(?:\s+the\s+mouse)?|clicking|the\s+mouse|cursor)|hands\s+off|freeze)[\s!?.]*$",
    re.IGNORECASE,
)
_INSTANT_REPEAT_RE = re.compile(
    r"^(?:please\s+)?(?:repeat\s+that|say\s+that\s+again|what\s+did\s+you\s+say|come\s+again|pardon)[\s!?.]*$",
    re.IGNORECASE,
)

_ACK_TEMPLATES = (
    "Sure thing, I'm {ing} {obj} now.",
    "Got it — {ing} {obj} for you.",
    "Right away, {ing} {obj}.",
    "On it! {ing_cap} {obj} right now.",
)
_GENERIC_ACKS = (
    "On it! Give me just a second.",
    "Got it, checking that right now.",
    "Sure thing, jumping on that now.",
    "Right away, let me handle that.",
)

# Phonetic transcriptions observed from local lfm3-audio:2b STT across accents
_TCHIKO_PHONETIC = (
    r"tchiko|tchico|tico|tiko|chico|chiko|cheeko|cheeco|tcheeko|ticho|choko|teeko|to\s+choke|t-co|t\s+co"
)
_WAKE_WORD_RE = re.compile(
    rf"\b(?:{_TCHIKO_PHONETIC})\b|^(?:hey|ok|okay|hi|yo)[,\s]+teacher\b",
    re.IGNORECASE,
)
_LEADING_WAKE_RE = re.compile(
    rf"^(?:hey|ok|okay|hi|yo)[,\s]+(?:{_TCHIKO_PHONETIC}|teacher)[\s,.:!-]*",
    re.IGNORECASE,
)
_BARE_WAKE_RE = re.compile(
    rf"^(?:{_TCHIKO_PHONETIC})[\s,.:!-]+",
    re.IGNORECASE,
)


_BARE_WAKE_ONLY_RE = re.compile(
    rf"^(?:(?:hey|ok|okay|hi|yo)[,\s]+)?(?:{_TCHIKO_PHONETIC}|teacher)[\s,.:!?]*$",
    re.IGNORECASE,
)

# Trailing words/phrases that strongly indicate the user paused mid-thought and isn't done yet
_INCOMPLETE_TAIL_RE = re.compile(
    r"(?:,|\.\.\.|—|-|"
    r"\b(?:and|or|but|so|then|because|if|when|while|that|which|who|where|to|for|with|from|into|about|on|in|at|of|"
    r"like|uh|um|erm|hmm|wait|hold on|also|actually|can you|could you|would you|i want to|i need to|"
    r"let me|check|open|launch|install|remove|delete|fix|run|find|search|navigate|go))\s*$",
    re.IGNORECASE,
)

_PREP_TAIL_RE = re.compile(r"\b(?:on|in|at|to|for|with|from|into|about|of)\s*$", re.IGNORECASE)
_COMPLETE_PHRASAL_TAIL_RE = re.compile(
    r"\b(?:turn|switch|power|toggle|put|keep|leave|log|sign|plug|zoom|cut|copy|paste)\b"
    r".*\b(?:on|in|off|out|up|down)\s*$",
    re.IGNORECASE,
)
_WH_QUESTION_PREP_RE = re.compile(
    r"^(?:what|which|who|where)\b.*\b(?:on|in|at|to|for|with|from|about)\s*$",
    re.IGNORECASE,
)

# High-confidence system/desktop action patterns that definitely belong to the agent/Gemini
_CLEAR_TASK_RE = re.compile(
    r"(?:^[/\$]|"
    r"\b(?:install|uninstall|remove|purge|upgrade|update|restart|reload|reboot|shutdown|kill|terminate|"
    r"clean\s+up|cleanup|"
    r"create\s+(?:a\s+)?(?:file|folder|dir|directory|project|script|ssh|key)|"
    r"write\s+(?:a\s+)?(?:file|script|code|python|bash)|edit\s+(?:the\s+)?file|"
    r"delete\s+(?:the\s+)?(?:file|files|folder|dir|log|logs|cache)|"
    r"open\s+(?:firefox|chrome|chromium|brave|edge|browser|terminal|code|vscode|settings|files|obsidian|spotify|discord|slack|calculator)|"
    r"launch\s+[a-z0-9._-]+|navigate\s+to|go\s+to\s+\S+\.\S+|"
    r"diagnose|audit|scan|vacuum|rotate\s+logs|"
    r"check\s+(?:my\s+|the\s+)?(?:disk|ram|memory|cpu|gpu|port|ports|docker|container|containers|service|services|logs?|nginx|postgres|git|network|wifi|ip|battery|temp|temps|temperature|temperatures|processes|system|status|files?)|"
    r"show\s+(?:me\s+)?(?:the\s+|my\s+)?(?:disk|ram|memory|cpu|gpu|port|ports|docker|containers?|services?|logs?|processes|files?|status|ip|uptime)|"
    r"list\s+(?:all\s+|the\s+|my\s+)?(?:files?|folders?|directories|dirs?|containers?|services?|processes|ports|packages|apps?)|"
    r"what(?:'s| is)\s+(?:using|on)\s+port\s+\d+|"
    r"what(?:'s| is)\s+my\s+(?:ip|hostname|os|distro|kernel|uptime|disk|ram|memory|cpu|gpu|version)|"
    r"how\s+much\s+(?:disk|ram|memory|space|storage|swap)\b|"
    r"fix\s+(?:my\s+|the\s+|this\s+)?[a-z0-9._-]+|debug\s+|"
    r"(?:start|stop)\s+(?:the\s+|my\s+)?(?:docker|nginx|postgres|redis|service|server|container|app)\b|"
    r"run\s+(?:the\s+)?(?:tests?|build|command|script|pytest|make|npm|cargo|pip|uv)\b|"
    r"systemctl|docker\s+|kubectl|apt\s+|apt-get|snap\s+|flatpak|git\s+|ssh\s+|chmod|chown|grep\s+|find\s+|"
    r"scroll\s+(?:up|down)|click\s+on|double\s+click|right\s+click|close\s+(?:this\s+)?(?:tab|window)|new\s+tab|copy\s+that|paste|screenshot)\b)",
    re.IGNORECASE,
)

_CLEAR_TALK_RE = re.compile(
    r"^(?:hi+|hey+|hello+|yo+|sup|what'?s\s+up|good\s+(?:morning|afternoon|evening|night)|"
    r"how\s+are\s+you(?:\s+doing)?|how'?s\s+(?:it\s+going|everything)|"
    r"thanks?(?:\s+you)?(?:\s+(?:so\s+much|a\s+lot|buddy|tchiko))?|"
    r"haha+|lol|nice|cool|awesome|great|good\s+job|well\s+done|okay|ok|got\s+it|makes\s+sense|i\s+see|alright|bye|goodbye|"
    r"who\s+are\s+you|what\s+can\s+you\s+do|tell\s+me\s+a\s+joke|are\s+you\s+(?:there|listening|awake|ready))[\s!?.]*$",
    re.IGNORECASE,
)


def is_bare_wake_phrase(text: str) -> bool:
    """Return True if the user only said the wake word ('Hey Tchiko') and hasn't spoken the command yet."""
    return bool(_BARE_WAKE_ONLY_RE.match((text or "").strip()))


def matched_live_desktop_command(text: str) -> bool:
    """True when the finished transcript already matches a deterministic desktop executor."""
    clean = (text or "").strip()
    if not clean:
        return False
    try:
        from .desktop_agent import try_instant_desktop_action, try_smart_app_or_url_launch
    except Exception:
        return False
    if try_instant_desktop_action(clean) is not None or try_smart_app_or_url_launch(clean) is not None:
        return True
    try:
        from .live_mode import detect_execution_mode
    except Exception:
        return False
    return detect_execution_mode(clean) == "mouse"


def is_complete_actionable_live_transcript(text: str) -> bool:
    """True when a live transcript looks finished and should skip coalescer grace."""
    clean = (text or "").strip()
    if not clean or is_utterance_incomplete(clean):
        return False
    if matched_live_desktop_command(clean):
        return True
    try:
        from .live_mode import detect_execution_mode
    except Exception:
        detect_execution_mode = None  # type: ignore[assignment]
    if detect_execution_mode is not None and detect_execution_mode(clean) != "auto":
        return True
    return bool(_CLEAR_TASK_RE.search(clean))


def is_utterance_incomplete(text: str) -> bool:
    """Heuristic check: True if the user appears to have paused mid-sentence / mid-command."""
    t = (text or "").strip()
    if not t:
        return True
    if is_bare_wake_phrase(t):
        return True
    # Strip trailing sentence punctuation added by STT when evaluating trailing conjunctions/prepositions
    probe = re.sub(r"[.?!]+$", "", t).strip() if not t.endswith("...") else t
    if _INCOMPLETE_TAIL_RE.search(probe):
        if _PREP_TAIL_RE.search(probe) and (
            _COMPLETE_PHRASAL_TAIL_RE.search(probe) or _WH_QUESTION_PREP_RE.search(probe)
        ):
            pass
        else:
            return True
    # Single-word filler or starter ("well", "actually", "hey", "so")
    words = probe.split()
    if len(words) == 1 and words[0].lower() in ("well", "so", "um", "uh", "wait", "actually", "hey", "please", "tchiko"):
        return True
    return False


def combine_utterance_segments(segments: List[str]) -> str:
    """Combine multiple pause-separated voice segments into one clean, coherent utterance."""
    cleaned: List[str] = []
    for seg in segments:
        s = re.sub(r"\s+", " ", (seg or "")).strip()
        if not s or is_bare_wake_phrase(s):
            continue
        if cleaned:
            prev = cleaned[-1]
            # If previous segment ended with a trailing period added by STT and next starts with a
            # continuation word ("and", "or", "to", "then", "because", "with", "using"), join smoothly.
            if prev.endswith(".") and not prev.endswith("...") and re.match(
                r"^(?:and|or|but|so|then|to|for|with|using|via|by|because|on|in|at|into|from)\b",
                s,
                re.IGNORECASE,
            ):
                cleaned[-1] = prev[:-1].rstrip()
                s = s[0].lower() + s[1:] if len(s) > 1 and not s[:2].isupper() else s
        cleaned.append(s)
    return re.sub(r"\s+", " ", " ".join(cleaned)).strip()


class UtteranceTurnCoalescer:
    """Waits for natural human pauses and combines fragmented speech segments into one coherent turn.

    - Cancels/pauses the flush timer immediately when the user resumes speaking (`notify_speech_started`).
    - Holds longer (~1.55s) when the buffered text looks incomplete (trailing 'and', 'to', 'open', etc.).
    - Uses a short grace window (~0.65s) when the text looks complete so rapid follow-up clauses
      ("open Firefox" ... "and go to Facebook") merge into a single task instead of firing two tasks.
    """

    def __init__(
        self,
        on_flush: Callable[[str], None],
        get_complete_wait: Optional[Callable[[], float]] = None,
        get_incomplete_wait: Optional[Callable[[], float]] = None,
        on_waiting: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._on_flush = on_flush
        self._get_complete_wait = get_complete_wait or (lambda: 0.65)
        self._get_incomplete_wait = get_incomplete_wait or (lambda: 1.55)
        self._on_waiting = on_waiting

        self._lock = threading.Lock()
        self._segments: List[str] = []
        self._segment_gens: List[int] = []
        self._segment_sessions: List[int] = []
        self._timer: Optional[threading.Timer] = None
        self._user_speaking = False
        self._gen = 0

    @property
    def is_user_speaking(self) -> bool:
        with self._lock:
            return self._user_speaking

    @property
    def pending_text(self) -> str:
        with self._lock:
            return combine_utterance_segments(self._segments)

    def notify_speech_started(self) -> None:
        """Called by VAD as soon as the user starts speaking again — pauses any pending flush."""
        with self._lock:
            self._user_speaking = True
            self._cancel_timer_locked()

    def notify_speech_ended_no_text(self) -> None:
        """Called if a speech burst produced no valid transcript — resumes pending flush if buffered."""
        with self._lock:
            self._user_speaking = False
            if self._segments:
                self._schedule_timer_locked()

    def add_segment(self, text: str, generation: int = 0, session: int = 0) -> None:
        """Add a newly transcribed segment and schedule (or extend) the turn completion timer."""
        seg = (text or "").strip()
        with self._lock:
            if seg and not is_bare_wake_phrase(seg):
                incoming_session = int(session)
                if self._segment_sessions and int(self._segment_sessions[-1]) != incoming_session:
                    buffered_session = int(self._segment_sessions[-1])
                    if incoming_session < buffered_session:
                        # A delayed older-session transcript is not the current
                        # speech burst. Leave speaking set so the newer turn
                        # cannot flush while the user is still talking.
                        if (
                            not self._user_speaking
                            and self._segments
                            and self._timer is None
                        ):
                            combined = combine_utterance_segments(self._segments)
                            incomplete = is_utterance_incomplete(combined)
                            self._schedule_timer_locked(incomplete=incomplete)
                        return
                    self._segments.clear()
                    self._segment_gens.clear()
                    self._segment_sessions.clear()
                self._segments.append(seg)
                self._segment_gens.append(int(generation))
                self._segment_sessions.append(incoming_session)
            self._user_speaking = False
            if not self._segments:
                return
            combined = combine_utterance_segments(self._segments)
            incomplete = is_utterance_incomplete(combined)
            self._schedule_timer_locked(incomplete=incomplete)
        if incomplete and self._on_waiting is not None:
            try:
                self._on_waiting(combined)
            except Exception:
                pass

    def flush_now(self) -> Optional[str]:
        """Immediately flush and return the combined utterance (if any)."""
        with self._lock:
            self._cancel_timer_locked()
            self._gen += 1
            if not self._segments:
                return None
            combined = combine_utterance_segments(self._segments)
            generation = int(self._segment_gens[-1]) if self._segment_gens else 0
            session = int(self._segment_sessions[-1]) if self._segment_sessions else 0
            self._segments.clear()
            self._segment_gens.clear()
            self._segment_sessions.clear()
        if combined:
            self._emit_flush(combined, generation, session)
        return combined or None

    def clear(self) -> None:
        """Discard any buffered segments and cancel pending timers."""
        with self._lock:
            self._cancel_timer_locked()
            self._gen += 1
            self._segments.clear()
            self._segment_gens.clear()
            self._segment_sessions.clear()
            self._user_speaking = False

    def _cancel_timer_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _schedule_timer_locked(self, incomplete: Optional[bool] = None) -> None:
        self._cancel_timer_locked()
        self._gen += 1
        my_gen = self._gen
        combined = combine_utterance_segments(self._segments)
        is_inc = is_utterance_incomplete(combined) if incomplete is None else incomplete
        delay = self._get_incomplete_wait() if is_inc else self._get_complete_wait()
        delay = max(0.05, float(delay))
        t = threading.Timer(delay, self._on_timer_fire, args=(my_gen,))
        t.daemon = True
        self._timer = t
        t.start()

    def _on_timer_fire(self, expected_gen: int) -> None:
        with self._lock:
            if expected_gen != self._gen or self._user_speaking or not self._segments:
                return
            combined = combine_utterance_segments(self._segments)
            generation = int(self._segment_gens[-1]) if self._segment_gens else 0
            session = int(self._segment_sessions[-1]) if self._segment_sessions else 0
            self._segments.clear()
            self._segment_gens.clear()
            self._segment_sessions.clear()
            self._timer = None
        if combined:
            try:
                self._emit_flush(combined, generation, session)
            except Exception:
                pass

    def _emit_flush(self, combined: str, generation: int, session: int = 0) -> None:
        """Deliver a flushed turn, including its generation and session when accepted."""
        callback = self._on_flush
        _invoke_transcript_callback(callback, combined, generation, session)


def is_stt_hallucination(text: str) -> bool:
    """Return True if an STT transcript is a known silence/noise hallucination."""
    t = re.sub(r"\s+", " ", (text or "")).strip()
    if not t:
        return True
    return bool(_STT_HALLUCINATION_RE.match(t))


def detect_instant_voice_control(text: str) -> Optional[str]:
    """Recognize zero-latency voice control intents ('mute_speech', 'stop_desktop', 'repeat_last')."""
    t = (text or "").strip()
    if not t:
        return None
    if _INSTANT_MUTE_RE.match(t):
        return "mute_speech"
    if _INSTANT_STOP_DESKTOP_RE.match(t):
        return "stop_desktop"
    if _INSTANT_REPEAT_RE.match(t):
        return "repeat_last"
    return None


def split_speech_sentences(text: str, max_clause_chars: int = 150) -> List[str]:
    """Split clean speech prose into natural sentence/clause chunks for streaming TTS."""
    if not text:
        return []
    raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p.strip()]
    if not raw_parts:
        return [text.strip()]

    out: List[str] = []
    for part in raw_parts:
        if len(part) <= max_clause_chars:
            out.append(part)
            continue
        # Break very long single sentences cleanly at a natural comma/dash/semicolon
        sub = part
        while len(sub) > max_clause_chars:
            window = sub[:max_clause_chars]
            cut = max(window.rfind(", "), window.rfind("; "), window.rfind(" — "), window.rfind(" - "))
            if cut < 40:
                cut = window.rfind(" ")
            if cut < 20:
                break
            out.append(sub[: cut + 1].strip())
            sub = sub[cut + 1 :].strip()
        if sub:
            out.append(sub)
    return out


def prepare_speech_text(raw: str, max_chars: int = 380) -> str:
    """Convert Markdown/CLI output into clean, natural spoken prose suitable for TTS."""
    if not raw:
        return ""
    text = _CODE_FENCE_RE.sub(" ", raw)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = _HTML_TAG_RE.sub(" ", text)
    text = _EMOJI_RE.sub("", text)
    text = re.sub(r"(?m)^\s*#{1,6}\s*", "", text)
    text = re.sub(r"(?m)^\s*[-*•]\s*", "", text)
    text = text.replace("**", "").replace("__", "").replace("*", "")
    text = re.sub(r"https?://\S+", "", text)
    # Shorten long Unix paths to just the filename so TTS doesn't spell out directories
    text = _UNIX_PATH_RE.sub(lambda m: Path(m.group(0)).name or m.group(0), text)
    # Naturalize technical symbols, slash pairs, and units
    text = text.replace("->", ", ").replace("→", ", ").replace("·", ", ").replace("|", ", ")
    text = re.sub(r"\b(CPU|RAM|GPU|SSD|HDD|DNS|TLS|HTTP|HTTPS)/([A-Z]{2,5})\b", r"\1 and \2", text)
    text = re.sub(r"\bon/off\b", "on or off", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(\d+(?:\.\d+)?)\s*ms\b", r"\1 milliseconds", text)
    text = re.sub(r"\b(\d+(?:\.\d+)?)\s*GHz\b", r"\1 gigahertz", text)
    text = re.sub(r"\b(\d+(?:\.\d+)?)\s*MHz\b", r"\1 megahertz", text)
    text = re.sub(r"\b(\d+(?:\.\d+)?)\s*GB\b", r"\1 gigabytes", text)
    text = re.sub(r"\b(\d+(?:\.\d+)?)\s*MB\b", r"\1 megabytes", text)
    text = re.sub(r"\b(\d+(?:\.\d+)?)\s*KB\b", r"\1 kilobytes", text)
    text = re.sub(r"\s*,\s*,+", ", ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_chars:
        cut = text[:max_chars]
        last_stop = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
        text = cut[: last_stop + 1] if last_stop > 60 else cut.rstrip() + "."
    return text


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000, channels: int = 1) -> bytes:
    """Wrap raw 16-bit signed little-endian PCM bytes into a standard RIFF WAV buffer."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def compute_pcm16_rms(pcm_chunk: bytes) -> float:
    """Compute root-mean-square amplitude (0..32768) of a 16-bit signed LE PCM buffer."""
    n = len(pcm_chunk) // 2
    if n <= 0:
        return 0.0
    samples = struct.unpack(f"<{n}h", pcm_chunk[: n * 2])
    mean_sq = sum(s * s for s in samples) / n
    return math.sqrt(mean_sq)


def compute_pcm16_zcr(pcm_chunk: bytes) -> float:
    """Compute Zero-Crossing Rate (0.0..1.0) of a 16-bit signed LE PCM frame for voice-band VAD."""
    n = len(pcm_chunk) // 2
    if n <= 1:
        return 0.0
    samples = struct.unpack(f"<{n}h", pcm_chunk[: n * 2])
    crossings = 0
    prev_neg = samples[0] < 0
    for s in samples[1:]:
        neg = s < 0
        if neg != prev_neg:
            crossings += 1
            prev_neg = neg
    return crossings / (n - 1)


def is_voice_like_frame(rms: float, zcr: float, threshold: float) -> bool:
    """Return True if a PCM frame has both speech-level energy and human-voice ZCR."""
    if rms < threshold:
        return False
    # Loud fricatives ('s', 'sh', 'f') can reach higher ZCR; normal vowels sit around 0.02..0.28
    max_zcr = 0.56 if rms >= threshold * 2.4 else 0.46
    return 0.010 <= zcr <= max_zcr


def trim_pcm16_silence(
    pcm_bytes: bytes,
    sample_rate: int = 16000,
    threshold: float = 220.0,
    pad_ms: int = 120,
) -> bytes:
    """Trim excess leading/trailing silence from 16-bit mono PCM while preserving `pad_ms` margin."""
    frame_bytes = max(2, (sample_rate * 2 * 20) // 1000)  # 20ms frames
    total_frames = len(pcm_bytes) // frame_bytes
    if total_frames <= 4:
        return pcm_bytes

    first_active: Optional[int] = None
    last_active: Optional[int] = None
    for idx in range(total_frames):
        seg = pcm_bytes[idx * frame_bytes : (idx + 1) * frame_bytes]
        if compute_pcm16_rms(seg) >= threshold:
            if first_active is None:
                first_active = idx
            last_active = idx

    if first_active is None or last_active is None:
        return pcm_bytes

    pad_frames = max(1, int(pad_ms // 20))
    start_f = max(0, first_active - pad_frames)
    end_f = min(total_frames, last_active + pad_frames + 1)
    return pcm_bytes[start_f * frame_bytes : end_f * frame_bytes]


def has_wake_word(text: str) -> bool:
    """Return True if the transcript addresses Tchiko by name (including phonetic STT variants)."""
    return bool(_WAKE_WORD_RE.search(text or ""))


def normalize_transcript(text: str) -> str:
    """Clean up STT transcript whitespace, phonetic variants of 'Tchiko', and leading wake phrases."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return ""
    # Strip leading wake phrase ("Hey, Chico, ...", "Hey to choke ...", "Hey, teacher, ...") first
    stripped = _LEADING_WAKE_RE.sub("", cleaned).strip()
    if stripped != cleaned and len(stripped) >= 2:
        cleaned = stripped
    else:
        stripped2 = _BARE_WAKE_RE.sub("", cleaned).strip()
        if stripped2 != cleaned and len(stripped2) >= 2:
            cleaned = stripped2
    # Normalize any remaining phonetic mentions of Tchiko in the body
    cleaned = re.sub(rf"\b(?:{_TCHIKO_PHONETIC})\b", "Tchiko", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


class _PersistentPCMPlayer:
    """Streams raw 24kHz 16-bit mono PCM directly to PipeWire (`pw-cat`) or ALSA (`aplay`)."""

    def __init__(
        self,
        sample_rate: int = 24000,
        on_rms: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.on_rms = on_rms
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._lock = threading.Lock()
        self._odd_byte = b""
        self._closed = False

    @staticmethod
    def _build_argv(sample_rate: int) -> Optional[List[str]]:
        if shutil.which("pw-cat"):
            return [
                "pw-cat",
                "--playback",
                "--raw",
                "--format", "s16",
                "--rate", str(sample_rate),
                "--channels", "1",
                "--latency", "25ms",
                "--media-role", "Assistant",
                "-",
            ]
        if shutil.which("aplay"):
            return [
                "aplay",
                "-q",
                "-f", "S16_LE",
                "-r", str(sample_rate),
                "-c", "1",
                "-t", "raw",
                "-",
            ]
        return None

    @classmethod
    def is_available(cls) -> bool:
        return cls._build_argv(24000) is not None

    def start(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            if self._proc is not None and self._proc.poll() is None:
                return True
            argv = self._build_argv(self.sample_rate)
            if not argv:
                return False
            self._odd_byte = b""
            self._proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
            return True

    def write_pcm(self, chunk: bytes) -> bool:
        if not chunk or self._closed:
            return False
        data = self._odd_byte + chunk
        if len(data) % 2 == 1:
            self._odd_byte = data[-1:]
            data = data[:-1]
        else:
            self._odd_byte = b""
        if not data:
            return True
        if self.on_rms is not None:
            try:
                self.on_rms(compute_pcm16_rms(data))
            except Exception:
                pass
        with self._lock:
            proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            return False
        try:
            proc.stdin.write(data)
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def write_pause(self, duration_ms: int = 80) -> None:
        """Insert a tiny natural breath pause between streamed sentences."""
        n_bytes = ((self.sample_rate * 2 * max(0, duration_ms)) // 1000) & ~1
        if n_bytes > 0:
            self.write_pcm(b"\x00" * n_bytes)

    def finish(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._closed = True
        if proc is not None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=10.0)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        if self.on_rms is not None:
            try:
                self.on_rms(0.0)
            except Exception:
                pass

    def abort(self) -> None:
        """Immediately halt audio playback (<15ms) on barge-in or cancel."""
        with self._lock:
            proc = self._proc
            self._proc = None
            self._closed = True
        if proc is not None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=0.4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self.on_rms is not None:
            try:
                self.on_rms(0.0)
            except Exception:
                pass


class VoiceStreamSession:
    """Streams incremental LLM tokens directly into low-latency sentence-by-sentence PCM TTS.

    Skips fenced code blocks and XML tool tags so Tchiko speaks natural prose as soon as the
    first clause/sentence arrives, without waiting for the entire LLM turn to complete.
    """

    def __init__(
        self,
        engine: "TchikoVoiceEngine",
        max_spoken_chars: int = 380,
        on_first_spoken: Optional[Callable[[], None]] = None,
    ) -> None:
        self._engine = engine
        self._max_spoken_chars = int(max_spoken_chars)
        self._on_first_spoken = on_first_spoken
        self._epoch = engine._speak_epoch
        self._lock = threading.Lock()
        self._buf = ""
        self._in_code_fence = False
        self._spoken_chars = 0
        self._spoken_parts: List[str] = []
        self._finished = False
        self._cancelled = False
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._worker_started = False
        self._worker_thread: Optional[threading.Thread] = None

    @property
    def spoken_any(self) -> bool:
        return bool(self._spoken_parts)

    @property
    def spoken_text(self) -> str:
        return " ".join(self._spoken_parts).strip()

    def _ensure_worker(self) -> None:
        if self._worker_started:
            return
        self._worker_started = True
        self._worker_thread = threading.Thread(
            target=self._run_worker,
            daemon=True,
            name="tchiko-stream-tts",
        )
        self._worker_thread.start()

    def _enqueue_clause(self, raw_clause: str) -> None:
        if self._cancelled or self._spoken_chars >= self._max_spoken_chars:
            return
        clean = prepare_speech_text(raw_clause, max_chars=self._max_spoken_chars - self._spoken_chars)
        if not clean or len(clean) < 2:
            return
        is_first = not self._spoken_parts
        self._spoken_parts.append(clean)
        self._spoken_chars += len(clean) + 1
        if is_first and self._on_first_spoken is not None:
            try:
                self._on_first_spoken()
            except Exception:
                pass
        self._ensure_worker()
        self._queue.put(clean)

    def feed(self, token: str) -> None:
        """Feed a newly streamed LLM token; flushes complete sentences immediately to TTS."""
        if not token or self._cancelled or self._finished:
            return
        if self._epoch != self._engine._speak_epoch:
            self.cancel()
            return
        with self._lock:
            if self._cancelled or self._finished or self._spoken_chars >= self._max_spoken_chars:
                return
            self._buf += token

            # Handle fenced code blocks ```...``` cleanly so raw code is never spoken
            while "```" in self._buf:
                before, after = self._buf.split("```", 1)
                if not self._in_code_fence:
                    # Only flush prose before a code fence if it is real conversational text,
                    # not just a markdown heading / tool-result header like "### Disk Space" or "✅ **...**".
                    non_hdr = "\n".join(
                        ln
                        for ln in before.splitlines()
                        if ln.strip()
                        and not ln.lstrip().startswith("#")
                        and not re.match(r"^[✅⚠️❌🔧🚀⚙️💾]\s*\*\*", ln.strip())
                    ).strip()
                    if len(non_hdr) >= 24 and re.search(r"[.!?]", non_hdr):
                        self._extract_ready_clauses(non_hdr, flush_all=True)
                    self._in_code_fence = True
                    self._buf = after
                else:
                    self._in_code_fence = False
                    self._buf = after

            if self._in_code_fence:
                return

            # Skip while accumulating an unfinished XML tool tag (<bash>...</bash>)
            if "<" in self._buf and ">" not in self._buf[self._buf.rfind("<") :]:
                return

            self._buf = self._extract_ready_clauses(self._buf, flush_all=False)

    def _extract_ready_clauses(self, text: str, flush_all: bool) -> str:
        # Strip pure markdown heading lines so we never read "### Disk Space" as a standalone sentence
        lines = text.splitlines(keepends=True)
        filtered_lines = [
            ln
            for ln in lines
            if not (ln.lstrip().startswith("#") and ln.endswith("\n"))
            and not (re.match(r"^[✅⚠️❌🔧🚀⚙️💾]\s*\*\*.*\(`exit=", ln.strip()) and ln.endswith("\n"))
        ]
        rem = "".join(filtered_lines)

        # 1. Flush any complete sentences ending in . ! ? or double-newline
        while True:
            m = re.search(r"([.!?](?:\s+|\n+)|\n{2,})", rem)
            if not m:
                break
            cut_idx = m.end()
            candidate = rem[:cut_idx].strip()
            rem = rem[cut_idx:]
            if candidate and not candidate.lstrip().startswith("#"):
                self._enqueue_clause(candidate)

        # 2. For the VERY FIRST spoken clause, also flush at a natural comma/dash once >= 65 chars
        #    so time-to-first-audio stays ultra-low even on long opening sentences.
        if not self._spoken_parts and len(rem) >= 65 and not rem.lstrip().startswith("#"):
            m_cl = re.search(r"(?:,\s+|;\s+|\s+—\s+|\s+-\s+)", rem[45:])
            if m_cl:
                cut_idx = 45 + m_cl.end()
                candidate = rem[:cut_idx].strip()
                rem = rem[cut_idx:]
                if candidate:
                    self._enqueue_clause(candidate)

        if flush_all and rem.strip() and not rem.lstrip().startswith("#"):
            # Skip bare command status lines with no prose
            if not re.match(r"^[✅⚠️❌🔧🚀⚙️💾]\s*\*\*.*\(`exit=", rem.strip()):
                self._enqueue_clause(rem.strip())
            return ""
        return rem

    def finish(self) -> bool:
        """Flush remaining buffered text and close the stream session cleanly."""
        with self._lock:
            if self._finished:
                return self.spoken_any
            self._finished = True
            if not self._cancelled and not self._in_code_fence and self._buf.strip():
                self._extract_ready_clauses(self._buf, flush_all=True)
                self._buf = ""
            if self._worker_started:
                self._queue.put(None)
        return self.spoken_any

    def cancel(self) -> None:
        """Abort this stream session immediately."""
        with self._lock:
            self._cancelled = True
            self._finished = True
            self._buf = ""
            if self._worker_started:
                self._queue.put(None)

    def _run_worker(self) -> None:
        self._engine._run_streaming_queue(self._queue, self._epoch, self)


class TchikoVoiceEngine:
    """Ultra-fast hands-free STT + streaming PCM TTS engine powered by Ollama `lfm3-audio:2b`."""

    SAMPLE_RATE = 16000
    TTS_SAMPLE_RATE = 24000
    CHUNK_MS = 20
    CHUNK_BYTES = (SAMPLE_RATE * 2 * CHUNK_MS) // 1000  # 640 bytes per 20ms frame

    def __init__(
        self,
        config: ConfigManager,
        on_transcript: Optional[Callable[[str], None]] = None,
        on_voice_state: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        """
        Args:
            config: Shared Tchiko ConfigManager.
            on_transcript: Callback invoked with recognized user voice command text.
            on_voice_state: Callback(state, detail) where state is one of:
                'off' | 'listening' | 'hearing' | 'transcribing' | 'speaking' | 'error'
        """
        self.config = config
        self.on_transcript = on_transcript
        self.on_voice_state = on_voice_state

        self._active = False
        self._live_log_session = False
        self._stop_event = threading.Event()
        self._listen_thread: Optional[threading.Thread] = None
        self._listen_gen = 0
        self._record_proc: Optional[subprocess.Popen[bytes]] = None
        self._recorder_lock = threading.Lock()
        self._play_proc: Optional[subprocess.Popen[bytes]] = None
        self._active_player: Optional[_PersistentPCMPlayer] = None
        self._active_http_conn: Optional[http.client.HTTPConnection] = None
        self._play_lock = threading.Lock()
        self._speak_queue_lock = threading.Lock()
        self._is_speaking = False
        self._playback_rms = 0.0
        self._speak_epoch = 0
        self._last_ack_idx = -1
        self._last_spoken_text = ""
        self._last_speak_end = 0.0
        self._last_narration_ts = 0.0
        self._awake_until = 0.0
        self._busy_agent = False
        self._stt_sem = threading.Semaphore(1)
        self._stt_queue: Deque[Tuple[bytes, float, int, int]] = collections.deque()
        self._stt_queue_lock = threading.Lock()
        self._direct_execute_mode: Optional[bool] = None
        self.on_partial_transcript: Optional[Callable[[str], None]] = None
        self.on_speech_onset: Optional[Callable[[], None]] = None
        self.live_upgrade = None
        self.speech_timer = None
        self._active_speech_gen = 0
        self._live_session = 0
        # Held while a transcript callback routes, so stop/restart cannot
        # invalidate the session between the acceptance check and the command.
        self._live_session_lock = threading.RLock()
        self._partial_stt_lock = threading.Lock()
        self._silero = None
        self._barge_detector = None
        self._turn_coalescer = UtteranceTurnCoalescer(
            on_flush=self._dispatch_combined_turn,
            get_complete_wait=lambda: max(0.15, min(2.0, float(self._voice_cfg().get("turn_combine_ms") or 650) / 1000.0)),
            get_incomplete_wait=lambda: max(0.5, min(3.5, float(self._voice_cfg().get("incomplete_wait_ms") or 1550) / 1000.0)),
            on_waiting=lambda _buf: self._emit_state("listening", "Listening (finish your thought)…"),
        )

    # ── Config helpers ───────────────────────────────────────────────────────
    def _voice_cfg(self) -> dict:
        return self.config.data.get("voice", {})

    @property
    def model_name(self) -> str:
        return str(self._voice_cfg().get("stt_model") or self._voice_cfg().get("model") or DEFAULT_STT_MODEL)

    @property
    def voice_name(self) -> str:
        return str(self._voice_cfg().get("voice") or "female-american-english")

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def is_speaking(self) -> bool:
        return self._is_speaking

    @property
    def last_spoken_text(self) -> str:
        return self._last_spoken_text

    def set_agent_busy(self, busy: bool) -> None:
        """Notify voice engine when the agent is executing a task."""
        self._busy_agent = bool(busy)

    def set_direct_execute_mode(self, enabled: bool) -> None:
        """Enable or disable 0ms coalescer flush for complete Live Mode utterances."""
        self._direct_execute_mode = bool(enabled)

    def _is_direct_execute_mode(self) -> bool:
        if self._direct_execute_mode is not None:
            return self._direct_execute_mode
        live_cfg = self.config.data.get("live_mode") or {}
        return bool(live_cfg.get("direct_execute", True))

    def _emit_state(self, state: str, detail: str = "") -> None:
        try:
            from .live_monitor import record_live_step

            if self._active or getattr(self, "_live_log_session", False):
                record_live_step("VOICE", detail or state)
        except Exception:
            pass
        if self.on_voice_state is not None:
            try:
                self.on_voice_state(state, detail)
            except Exception:
                pass

    def _ollama_url(self) -> str:
        return ollama_base_urls()[0].rstrip("/")

    def _voice_backend(self) -> str:
        """Effective voice backend: 'vllm', 'ollama', or 'auto' (upgrade stack / vLLM first)."""
        vb = str(self._voice_cfg().get("backend") or "auto").strip().lower()
        if vb in ("vllm", "ollama"):
            return vb
        if vb in ("legacy", "lfm3"):
            return "ollama"
        return local_backend_preference(self.config.data)

    def _legacy_ollama_voice(self) -> bool:
        model = str(self._voice_cfg().get("model") or "").strip()
        return self._voice_backend() == "ollama" or model in ("lfm3-audio:2b", "lfm3-omni:2b")

    def _vllm_tts_url(self) -> Optional[str]:
        from .tts_runtime import configured_vllm_tts_url

        raw = configured_vllm_tts_url(self._voice_cfg())
        if not raw:
            return None
        if raw.endswith("/v1"):
            raw = raw[:-3].rstrip("/")
        if not (raw.startswith("http://") or raw.startswith("https://")):
            raw = "http://" + raw
        return raw

    def _find_vllm_models(self) -> Optional[Tuple[str, List[str]]]:
        """Probe configured vLLM endpoints for live served model IDs via shared cache."""
        api_key = vllm_api_key(self.config.data)
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        for base_url in vllm_base_urls(self.config.data):
            if is_probe_in_backoff("llm", base_url):
                continue
            cached = get_cached_models("llm", base_url)
            if cached is not None:
                return base_url, cached
            try:
                req = urllib.request.Request(f"{base_url}/v1/models", headers=headers, method="GET")
                with pooled_urlopen(
                    req,
                    timeout=1.0,
                    urlopen_fn=urllib.request.urlopen,
                    orig_urlopen=_ORIG_URLOPEN,
                ) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                    ids = [str(m.get("id", "")).strip() for m in (data.get("data") or []) if m.get("id")]
                if ids:
                    store_cached_models("llm", base_url, ids)
                    return base_url, ids
                store_probe_failure("llm", base_url, cooldown_sec=6.0)
            except Exception:
                store_probe_failure("llm", base_url, cooldown_sec=10.0)
        return None

    def _pick_vllm_chat_target(self) -> Optional[Tuple[str, str]]:
        if self._voice_backend() == "ollama":
            return None
        hit = self._find_vllm_models()
        if hit is None:
            return None
        base_url, ids = hit
        override = str(self.config.data.get("agent", {}).get("vllm_model") or "").strip()
        if override and override in ids:
            return base_url, override
        chat_ids = [m for m in ids if not any(k in m.lower() for k in ("whisper", "asr", "embed", "tts"))]
        return (base_url, chat_ids[0]) if chat_ids else None

    def _pick_vllm_stt_target(self) -> Optional[Tuple[str, str, str]]:
        """Return `(base_url, model_id, mode)` where mode is 'whisper' or 'chat_audio' (MiniCPM-o / Omni)."""
        if self._voice_backend() == "ollama":
            return None
        hit = self._find_vllm_models()
        if hit is None:
            return None
        base_url, ids = hit
        override = str(self._voice_cfg().get("vllm_stt_model") or "").strip()
        if override and override in ids:
            low = override.lower()
            mode = "chat_audio" if any(k in low for k in ("minicpm", "omni", "gemma-4", "gemma4")) else "whisper"
            return base_url, override, mode
        for mid in ids:
            low = mid.lower()
            if any(k in low for k in ("whisper", "asr", "transcri")):
                return base_url, mid, "whisper"
        for mid in ids:
            low = mid.lower()
            if any(k in low for k in ("minicpm-o", "minicpmo", "omni", "audio")):
                return base_url, mid, "chat_audio"
        return None

    def _pick_vllm_omni_tts_target(self) -> Optional[Tuple[str, str]]:
        """Return `(base_url, model_id)` if vLLM-Omni is serving a speech-output model (e.g. MiniCPM-o-4_5)."""
        if self._voice_backend() == "ollama":
            return None
        hit = self._find_vllm_models()
        if hit is None:
            return None
        base_url, ids = hit
        for mid in ids:
            low = mid.lower()
            if "minicpm-o-4_5" in low or "minicpm-o-4.5" in low or "qwen3-omni" in low or "qwen2.5-omni" in low:
                return base_url, mid
        return None

    def _ollama_host_port(self, base_url: Optional[str] = None) -> Tuple[str, int]:
        parsed = urllib.parse.urlparse((base_url or self._ollama_url()).rstrip("/"))
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 11434)
        return host, port

    def _use_streaming_pcm(self) -> bool:
        """Use raw 24kHz PCM streaming unless WAV methods were explicitly patched or disabled."""
        if not bool(self._voice_cfg().get("stream_tts", True)):
            return False
        if "synthesize_wav" in self.__dict__ or "play_wav_bytes" in self.__dict__:
            return False
        return _PersistentPCMPlayer.is_available()

    # ── Live listening lifecycle ─────────────────────────────────────────────
    def start_live(self) -> bool:
        """Start continuous low-latency live voice listening."""
        if self._active:
            return True
        self._live_log_session = True
        if not (shutil.which("pw-record") or shutil.which("arecord")):
            self._emit_state("error", "No microphone recorder (pw-record / arecord) found")
            self._live_log_session = False
            return False

        previous = self._listen_thread
        if previous is not None and previous.is_alive() and previous is not threading.current_thread():
            self._stop_event.set()
            previous.join(timeout=1.5)
            if previous.is_alive():
                self._emit_state("error", "Microphone listener is still stopping")
                self._live_log_session = False
                return False

        self._listen_gen += 1
        listen_gen = self._listen_gen
        with self._live_session_lock:
            self._live_session += 1
            self._active = True
        self._stop_event.clear()
        voice_cfg = self.config.data.setdefault("voice", {})
        if not bool(voice_cfg.get("enabled", False)):
            voice_cfg["enabled"] = True
            self.config.save(notify=True)

        self._listen_thread = threading.Thread(
            target=self._listen_loop, args=(listen_gen,), daemon=True, name="tchiko-live-voice"
        )
        self._listen_thread.start()
        threading.Thread(target=self._warm_up_model, daemon=True, name="tchiko-voice-warmup").start()
        self._emit_state("listening", "Listening…")
        return True

    def _ensure_silero(self) -> Any:
        if self._silero is None:
            from .silero_vad import BargeInDetector, SileroVAD

            cutoff_ms = max(250, min(1800, int(self._voice_cfg().get("silence_cutoff_ms") or 520)))
            self._silero = SileroVAD(min_silence_ms=cutoff_ms)
            self._barge_detector = BargeInDetector(self._silero, consecutive_frames=3)
        return self._silero

    def _warm_up_model(self) -> None:
        """Probe the live STT/TTS servers; only warm Ollama when legacy voice is selected."""
        if not self._legacy_ollama_voice():
            try:
                from .streaming_stt import pick_stt_target
                from .tts_runtime import pick_tts_target

                pick_stt_target(self.config.data)
                pick_tts_target(self.config.data)
            except Exception:
                _log.debug("live STT/TTS warmup probe failed", exc_info=True)
            return
        url = f"{self._ollama_url()}/api/chat"
        payload = {
            "model": self.model_name,
            "stream": False,
            "keep_alive": "15m",
            "messages": [],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with pooled_urlopen(
                req,
                timeout=4,
                urlopen_fn=urllib.request.urlopen,
                orig_urlopen=_ORIG_URLOPEN,
            ):
                pass
        except Exception:
            pass

    def invalidate_live_session(self) -> None:
        """Drop in-flight transcripts before Live Mode teardown can block."""
        with self._live_session_lock:
            self._active = False
            self._live_session += 1
            self._turn_coalescer.clear()
        with self._stt_queue_lock:
            self._stt_queue.clear()

    def stop_live(self) -> None:
        """Stop live voice listening and cancel any active playback."""
        with self._live_session_lock:
            was_active = self._active
            self._active = False
            self._live_session += 1
        self._stop_event.set()
        self._turn_coalescer.clear()
        with self._stt_queue_lock:
            self._stt_queue.clear()
        self._active_speech_gen = 0
        self._terminate_recorder()
        self.stop_speaking()
        try:
            from .streaming_stt import close_realtime_ws_pool

            close_realtime_ws_pool()
        except Exception:
            pass
        self._listen_gen += 1
        listen_thread = self._listen_thread
        if listen_thread is not None and listen_thread.is_alive() and listen_thread is not threading.current_thread():
            listen_thread.join(timeout=1.5)
        if listen_thread is None or not listen_thread.is_alive():
            self._listen_thread = None
        if was_active:
            voice_cfg = self.config.data.setdefault("voice", {})
            if bool(voice_cfg.get("enabled", False)):
                voice_cfg["enabled"] = False
                self.config.save(notify=True)
        self._emit_state("off", "Voice off")
        self._live_log_session = False

    def toggle_live(self) -> bool:
        """Toggle live voice mode on/off and return the new active state."""
        if self._active:
            self.stop_live()
            return False
        return self.start_live()

    def _close_recorder_proc(self, proc: Optional[subprocess.Popen[bytes]]) -> None:
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _terminate_recorder(self) -> None:
        with self._recorder_lock:
            proc = self._record_proc
            self._record_proc = None
        self._close_recorder_proc(proc)

    def _adopt_recorder(self, proc: subprocess.Popen[bytes], listen_gen: int) -> bool:
        """Keep a freshly spawned recorder only if this listen generation is still current."""
        with self._recorder_lock:
            if listen_gen != self._listen_gen or self._stop_event.is_set() or not self._active:
                stale = True
            else:
                self._record_proc = proc
                stale = False
        if stale:
            self._close_recorder_proc(proc)
            return False
        return True

    def _release_listen_recorder(self, proc: Optional[subprocess.Popen[bytes]]) -> None:
        """Drop this loop's recorder without stopping a newer session's process."""
        if proc is None:
            return
        with self._recorder_lock:
            owned = self._record_proc is proc
            if owned:
                self._record_proc = None
        if owned:
            self._close_recorder_proc(proc)
        elif proc.poll() is None:
            self._close_recorder_proc(proc)

    def _spawn_recorder(self) -> Optional[subprocess.Popen[bytes]]:
        if shutil.which("pw-record"):
            argv = [
                "pw-record",
                "--raw",
                "--format", "s16",
                "--rate", str(self.SAMPLE_RATE),
                "--channels", "1",
                "--latency", "20ms",
                "-",
            ]
        elif shutil.which("arecord"):
            argv = [
                "arecord",
                "-q",
                "-f", "S16_LE",
                "-r", str(self.SAMPLE_RATE),
                "-c", "1",
                "--buffer-time=40000",
                "-t", "raw",
                "-",
            ]
        else:
            return None
        return subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=self.CHUNK_BYTES,
        )

    def _adaptive_silence_chunks(self, speech_chunks: int) -> int:
        """Return natural silence cutoff tailored to utterance length (allows brief breathing pauses)."""
        base_ms = max(250, min(1800, int(self._voice_cfg().get("silence_cutoff_ms") or 520)))
        speech_ms = speech_chunks * self.CHUNK_MS
        if speech_ms < 1600:
            target_ms = min(base_ms, 520)
        elif speech_ms > 4500:
            target_ms = min(1800, int(base_ms * 1.35))
        else:
            target_ms = base_ms
        return max(12, int(target_ms / self.CHUNK_MS))

    def _listen_loop(self, listen_gen: int = 0) -> None:
        """Continuously stream 20ms mic PCM, run RMS+ZCR adaptive VAD, and transcribe off-thread."""
        proc = self._spawn_recorder()
        if proc is None or proc.stdout is None:
            if proc is not None:
                self._close_recorder_proc(proc)
            if listen_gen == self._listen_gen:
                self._active = False
                self._emit_state("error", "Could not open microphone")
            return
        if not self._adopt_recorder(proc, listen_gen):
            return

        pre_buf: Deque[bytes] = collections.deque(maxlen=20)  # 400ms pre-speech ring buffer (20 * 20ms)
        speech_frames: List[bytes] = []
        in_speech = False
        silence_chunks = 0
        speech_chunks = 0
        noise_floor = 240.0
        calib_count = 0

        max_speech_chunks = int(14000 / self.CHUNK_MS)
        min_speech_chunks = int(220 / self.CHUNK_MS)  # 220ms minimum active speech

        barge_chunks = 0
        onset_chunks = 0
        resume_hits = 0
        restarts = 0
        partial_ms = 0

        try:
            while listen_gen == self._listen_gen and not self._stop_event.is_set() and self._active:
                chunk = proc.stdout.read(self.CHUNK_BYTES)
                if not chunk:
                    if proc.poll() is not None:
                        if self._active and not self._stop_event.is_set() and restarts < 3:
                            restarts += 1
                            self._terminate_recorder()
                            time.sleep(0.4)
                            proc = self._spawn_recorder()
                            if proc is not None and proc.stdout is not None and self._adopt_recorder(proc, listen_gen):
                                in_speech = False
                                speech_frames = []
                                pre_buf.clear()
                                partial_ms = 0
                                resume_hits = 0
                                continue
                            if proc is not None:
                                self._release_listen_recorder(proc)
                            if listen_gen != self._listen_gen or self._stop_event.is_set() or not self._active:
                                break
                        if listen_gen == self._listen_gen:
                            self._active = False
                            self._emit_state("error", "Microphone recorder exited unexpectedly")
                        break
                    time.sleep(0.01)
                    continue
                if len(chunk) < self.CHUNK_BYTES // 2:
                    time.sleep(0.01)
                    continue

                rms = compute_pcm16_rms(chunk)
                zcr = compute_pcm16_zcr(chunk)
                sens = float(self._voice_cfg().get("vad_sensitivity", 1.0) or 1.0)
                sens = max(0.4, min(2.5, sens))
                threshold = max(300.0 / sens, (noise_floor * 2.45) / sens)

                # Silero VAD barge-in while Tchiko is speaking (energy fallback if ONNX missing)
                if self._is_speaking:
                    allow_barge = bool(self._voice_cfg().get("barge_in", True))
                    barge_thresh = max(1450.0, threshold * 2.3, self._playback_rms * 0.24)
                    silero_hit = False
                    try:
                        self._ensure_silero()
                        if self._barge_detector is not None:
                            silero_hit = self._barge_detector.observe(chunk, speaking=True)
                    except Exception:
                        silero_hit = False
                    energy_hit = is_voice_like_frame(rms, zcr, barge_thresh)
                    if allow_barge and (silero_hit or energy_hit):
                        barge_chunks += 1
                        pre_buf.append(chunk)
                        if silero_hit or barge_chunks >= 6:  # 120ms clear human voice over speaker
                            self.stop_speaking()
                            barge_chunks = 0
                            onset_chunks = 0
                            resume_hits = 0
                            in_speech = True
                            speech_frames = list(pre_buf)
                            speech_chunks = len(speech_frames)
                            silence_chunks = 0
                            partial_ms = 0
                            self._emit_state("hearing", "Listening (interrupted)…")
                            self._begin_heard_speech()
                            continue
                    else:
                        barge_chunks = 0
                    continue

                # Post-speak echo guard (Bluetooth A2DP speakers need ~280ms); never wipe an active barge-in!
                echo_guard_sec = max(0.10, min(0.80, float(self._voice_cfg().get("echo_guard_ms") or 280) / 1000.0))
                if not in_speech and (time.monotonic() - self._last_speak_end) < echo_guard_sec:
                    pre_buf.clear()
                    speech_frames.clear()
                    silence_chunks = 0
                    speech_chunks = 0
                    onset_chunks = 0
                    resume_hits = 0
                    continue

                if not in_speech:
                    # Calibrate ambient noise floor smoothly during quiet intervals
                    if calib_count < 25:
                        noise_floor = (noise_floor * calib_count + rms) / (calib_count + 1)
                        calib_count += 1
                    elif rms < threshold * 0.9:
                        noise_floor = noise_floor * 0.97 + rms * 0.03

                    pre_buf.append(chunk)
                    silero_speech = False
                    try:
                        silero_speech = bool(self._ensure_silero().is_speech(chunk))
                    except Exception:
                        silero_speech = False
                    if silero_speech or is_voice_like_frame(rms, zcr, threshold):
                        onset_chunks += 1
                        if onset_chunks >= 3:  # 60ms continuous voice rejects keystrokes/clicks
                            in_speech = True
                            onset_chunks = 0
                            resume_hits = 0
                            speech_frames = list(pre_buf)
                            speech_chunks = 3
                            silence_chunks = 0
                            partial_ms = 0
                            self._emit_state("hearing", "Hearing you…")
                            self._begin_heard_speech()
                    else:
                        onset_chunks = 0
                else:
                    speech_frames.append(chunk)
                    speech_chunks += 1
                    silero = self._ensure_silero()
                    still_speech = False
                    try:
                        still_speech = bool(silero.is_speech(chunk))
                    except Exception:
                        still_speech = False
                    is_onnx = getattr(silero, "backend", "") == "silero-onnx"
                    voice_energy = is_voice_like_frame(rms, zcr, threshold)
                    is_silence_frame = (not still_speech) and (
                        (not voice_energy) if is_onnx else (rms < threshold * 0.85)
                    )
                    if is_silence_frame:
                        silence_chunks += 1
                        resume_hits = 0
                    else:
                        if silence_chunks > 0:
                            resume_hits += 1
                            if resume_hits >= 2 or (still_speech and voice_energy):
                                silence_chunks = 0
                                resume_hits = 0
                        else:
                            resume_hits = 0

                    partial_ms += self.CHUNK_MS
                    speech_ms = max(0, (speech_chunks - silence_chunks) * self.CHUNK_MS)
                    try:
                        from .streaming_stt import should_probe_partial

                        if should_probe_partial(speech_ms, silence_chunks, partial_ms):
                            partial_ms = 0
                            self._schedule_partial_transcript(
                                b"".join(speech_frames),
                                utterance_gen=int(self._active_speech_gen),
                                session=int(self._live_session),
                            )
                    except Exception:
                        _log.debug("mid-utterance partial STT schedule failed", exc_info=True)

                    active_chunks = max(0, speech_chunks - silence_chunks)
                    max_sil = self._adaptive_silence_chunks(active_chunks)
                    silero.min_silence_ms = max_sil * self.CHUNK_MS
                    sil_ms = silence_chunks * self.CHUNK_MS
                    try:
                        if silero.end_of_turn(sil_ms) and active_chunks >= min_speech_chunks:
                            silence_chunks = max(silence_chunks, max_sil)
                    except Exception:
                        _log.debug("Silero end-of-turn check failed", exc_info=True)
                    if silence_chunks >= max_sil or speech_chunks >= max_speech_chunks:
                        timer = getattr(self, "speech_timer", None)
                        if timer is not None:
                            try:
                                timer.mark_end_of_speech()
                            except Exception:
                                pass
                        captured = b"".join(speech_frames)
                        in_speech = False
                        speech_frames = []
                        pre_buf.clear()
                        partial_ms = 0
                        dur_chunks = speech_chunks - silence_chunks
                        speech_chunks = 0
                        silence_chunks = 0
                        resume_hits = 0
                        trim_thresh = max(180.0, noise_floor * 1.6)

                        if dur_chunks >= min_speech_chunks:
                            # Dispatch or queue STT off-thread so the mic pipe is continuously drained.
                            finished_gen = int(self._active_speech_gen)
                            finished_session = int(self._live_session)
                            self._enqueue_or_start_stt(captured, trim_thresh, finished_gen, finished_session)
                        elif self._active and not self._stop_event.is_set():
                            self._emit_state("listening", "Listening…")
        except Exception as exc:
            if listen_gen == self._listen_gen and self._active:
                self._active = False
                self._emit_state("error", f"Mic stream error: {exc}")
        finally:
            self._release_listen_recorder(proc)
            if listen_gen == self._listen_gen and not self._stop_event.is_set():
                self._active = False

    def _enqueue_or_start_stt(
        self,
        captured: bytes,
        trim_thresh: float,
        finished_gen: int,
        finished_session: int,
    ) -> None:
        with self._stt_queue_lock:
            if self._stt_sem.acquire(blocking=False):
                threading.Thread(
                    target=self._run_stt_worker,
                    args=(captured, trim_thresh, finished_gen, finished_session),
                    daemon=True,
                    name="tchiko-stt",
                ).start()
                return
            if len(self._stt_queue) >= 4:
                prev_pcm, prev_thresh, _, _ = self._stt_queue.pop()
                captured = prev_pcm + captured
                trim_thresh = min(prev_thresh, trim_thresh)
            self._stt_queue.append((captured, trim_thresh, finished_gen, finished_session))

    def _session_is_current(self, session: Optional[int]) -> bool:
        """True when ``session`` is absent or still the active Live Mode session."""
        if session is None:
            return True
        return int(session) == int(self._live_session)

    def _deliver_partial(self, text: str, generation: int, session: Optional[int] = None) -> None:
        """Send a partial transcript tagged with the utterance that produced its audio."""
        if not self._session_is_current(session):
            return
        callback = self.on_partial_transcript
        if callback is None:
            return
        if not self._session_is_current(session):
            return
        _invoke_transcript_callback(callback, text, generation, session)

    def _schedule_partial_transcript(
        self, pcm_bytes: bytes, utterance_gen: int = 0, session: Optional[int] = None
    ) -> None:
        """Transcribe a growing utterance prefix without waiting for end-of-turn."""
        if self.on_partial_transcript is None or self._legacy_ollama_voice():
            return
        if len(pcm_bytes) < self.SAMPLE_RATE:  # need ~0.5 s of audio
            return
        try:
            from .streaming_stt import has_live_stt_candidate

            if not has_live_stt_candidate(self.config.data):
                return
        except Exception:
            pass
        if not self._partial_stt_lock.acquire(blocking=False):
            return
        bound_gen = int(utterance_gen)
        bound_session = int(self._live_session if session is None else session)

        def _worker() -> None:
            try:
                wav_bytes = pcm16_to_wav_bytes(pcm_bytes, sample_rate=self.SAMPLE_RATE, channels=1)
                text = ""
                delivered_text = ""

                def _on_probe_partial(
                    partial: str, gen: int = bound_gen, sess: int = bound_session
                ) -> None:
                    nonlocal delivered_text
                    clean_partial = (partial or "").strip()
                    if not clean_partial or clean_partial == delivered_text:
                        return
                    delivered_text = clean_partial
                    self._deliver_partial(clean_partial, gen, sess)

                try:
                    from .streaming_stt import transcribe_live

                    text = transcribe_live(
                        wav_bytes,
                        self.config.data,
                        timeout=4,
                        on_partial=_on_probe_partial,
                    ) or ""
                except Exception:
                    _log.debug("partial STT failed", exc_info=True)
                text = (text or "").strip()
                if text and text != delivered_text:
                    try:
                        self._deliver_partial(text, bound_gen, bound_session)
                    except Exception:
                        _log.debug("partial transcript callback failed", exc_info=True)
            finally:
                self._partial_stt_lock.release()

        threading.Thread(target=_worker, daemon=True, name="tchiko-partial-stt").start()

    def _run_stt_worker(
        self,
        pcm_bytes: Optional[bytes] = None,
        trim_thresh: float = 220.0,
        utterance_gen: int = 0,
        session: Optional[int] = None,
    ) -> None:
        released = False
        try:
            if pcm_bytes is not None:
                try:
                    self._handle_captured_pcm(
                        pcm_bytes,
                        trim_thresh=trim_thresh,
                        utterance_gen=utterance_gen,
                        session=session,
                    )
                except Exception:
                    _log.warning("STT worker failed for utterance", exc_info=True)
            while True:
                with self._stt_queue_lock:
                    if not self._stt_queue:
                        self._stt_sem.release()
                        released = True
                        break
                    next_item = self._stt_queue.popleft()
                try:
                    self._handle_captured_pcm(
                        next_item[0],
                        trim_thresh=next_item[1],
                        utterance_gen=next_item[2],
                        session=next_item[3],
                    )
                except Exception:
                    _log.warning("STT worker failed for queued utterance", exc_info=True)
        finally:
            if not released:
                self._stt_sem.release()
            if self._active and not self._stop_event.is_set() and not self._is_speaking:
                self._emit_state("listening", "Listening…")

    def _is_self_echo(self, transcript: str, now: Optional[float] = None) -> bool:
        """Return True if a short transcript right after TTS finishes is Tchiko's own speaker echo."""
        t_now = time.monotonic() if now is None else now
        if (t_now - self._last_speak_end) > 2.2 or not self._last_spoken_text:
            return False
        norm_t = re.sub(r"[^a-z0-9\s]", "", transcript.lower()).strip()
        words = norm_t.split()
        if not words or len(words) > 6:
            return False
        norm_last = re.sub(r"[^a-z0-9\s]", "", self._last_spoken_text.lower()).strip()
        tail = norm_last[-120:]
        return norm_t in tail

    def _finish_utterance(self, generation: int) -> None:
        """Close early-start partials for ``generation`` after its final text."""
        upgrade = self.live_upgrade
        finish = getattr(upgrade, "finish_utterance", None) if upgrade is not None else None
        if not callable(finish):
            return
        try:
            finish(int(generation))
        except Exception:
            _log.debug("utterance finish hook failed", exc_info=True)

    def _begin_heard_speech(self) -> None:
        """Bind the next utterance immediately, then warm vision off the mic loop."""
        self._turn_coalescer.notify_speech_started()
        timer = getattr(self, "speech_timer", None)
        if timer is not None:
            try:
                timer.mark_speech_onset()
            except Exception:
                _log.debug("speech onset timer mark failed", exc_info=True)
        upgrade = self.live_upgrade
        begin = getattr(upgrade, "begin_utterance", None) if upgrade is not None else None
        if callable(begin):
            try:
                self._active_speech_gen = int(begin() or 0)
            except Exception:
                _log.debug("utterance bind failed", exc_info=True)
                self._active_speech_gen = 0
        else:
            self._active_speech_gen = 0
        onset_cb = self.on_speech_onset
        if onset_cb is None:
            return

        def _warm() -> None:
            try:
                onset_cb()
            except Exception:
                _log.debug("speech onset callback failed", exc_info=True)

        threading.Thread(target=_warm, daemon=True, name="tchiko-speech-onset").start()

    def _dispatch_combined_turn(
        self, combined_text: str, utterance_gen: int = 0, session: Optional[int] = None
    ) -> None:
        """Deliver a complete, coalesced user turn to `on_transcript`."""
        if not combined_text or not self._active:
            return
        if not self._session_is_current(session):
            return
        timer = getattr(self, "speech_timer", None)
        if timer is not None:
            try:
                timer.mark_coalescer()
                timer.set_intent(combined_text)
            except Exception:
                _log.debug("coalescer timer mark failed", exc_info=True)
        callback = self.on_transcript
        if callback is None:
            return
        if not self._session_is_current(session):
            return
        try:
            _invoke_transcript_callback(callback, combined_text, int(utterance_gen), session)
        except Exception:
            pass

    def _handle_captured_pcm(
        self,
        pcm_bytes: bytes,
        trim_thresh: float = 220.0,
        utterance_gen: Optional[int] = None,
        session: Optional[int] = None,
    ) -> None:
        self._emit_state("transcribing", "Understanding…")
        # Bind the generation and session to the captured audio before any blocking STT work.
        finished_gen = int(self._active_speech_gen if utterance_gen is None else utterance_gen)
        finished_session = int(self._live_session if session is None else session)
        trimmed = trim_pcm16_silence(pcm_bytes, sample_rate=self.SAMPLE_RATE, threshold=trim_thresh, pad_ms=120)
        wav_bytes = pcm16_to_wav_bytes(trimmed, sample_rate=self.SAMPLE_RATE, channels=1)
        raw_text = (
            self.transcribe_wav(
                wav_bytes,
                on_partial=lambda partial, gen=finished_gen, sess=finished_session: self._deliver_partial(
                    partial, gen, sess
                ),
            )
            or ""
        )
        timer = getattr(self, "speech_timer", None)
        if timer is not None:
            try:
                timer.mark_final_stt()
            except Exception:
                pass
        if not self._session_is_current(finished_session):
            return
        if not raw_text.strip():
            self._turn_coalescer.notify_speech_ended_no_text()
            return

        # Wake-word gate (if enabled): require "Hey Tchiko" / "Tchiko" unless within 20s follow-up window
        wake_only = bool(self._voice_cfg().get("wake_word_only", False))
        now = time.monotonic()
        if wake_only and not has_wake_word(raw_text) and now > self._awake_until:
            self._turn_coalescer.notify_speech_ended_no_text()
            return
        self._awake_until = now + 20.0

        # If user only said "Hey Tchiko" and paused to think, stay awake & wait for their actual command!
        if is_bare_wake_phrase(raw_text):
            self._turn_coalescer.notify_speech_ended_no_text()
            self._emit_state("hearing", "Listening for your command…")
            return

        text = normalize_transcript(raw_text)
        if text and self.on_partial_transcript is not None:
            try:
                self._deliver_partial(text, finished_gen, finished_session)
            except Exception:
                _log.debug("partial transcript callback failed", exc_info=True)
        if not text or len(text) < 2 or is_stt_hallucination(text):
            self._turn_coalescer.notify_speech_ended_no_text()
            return
        if self._is_self_echo(text, now=now):
            self._turn_coalescer.notify_speech_ended_no_text()
            return
        if not re.search(r"[A-Za-z0-9\u0600-\u06FF]", text):
            self._turn_coalescer.notify_speech_ended_no_text()
            return

        self._finish_utterance(finished_gen)

        # Instant voice controls ("stop talking", "stop desktop control", "repeat that") execute immediately
        if detect_instant_voice_control(text) is not None:
            if not self._session_is_current(finished_session):
                return
            self._turn_coalescer.clear()
            self._dispatch_combined_turn(text, finished_gen, finished_session)
            return

        # Recheck before mutating the coalescer. A restart can clear the buffer
        # after the earlier session check and before this segment is stored.
        if not self._session_is_current(finished_session):
            return
        # Buffer first so a trailing fragment can still join an unfinished turn.
        self._turn_coalescer.add_segment(text, finished_gen, finished_session)
        pending = self._turn_coalescer.pending_text
        if pending and self._session_is_current(finished_session) and (
            (self._is_direct_execute_mode() and not is_utterance_incomplete(pending))
            or is_complete_actionable_live_transcript(pending)
        ):
            # Complete commands (and non-incomplete commands in direct-execute mode)
            # flush immediately without waiting for coalescer grace.
            self._turn_coalescer.flush_now()

    def classify_voice_turn(self, text: str, history: Optional[List[dict]] = None) -> str:
        """Understand whether a spoken turn is casual `'talk'` (handle locally in ~90ms)
        or an actionable `'task'` (pass to Gemini / Antigravity SDK / system tools).

        Uses fast deterministic rules (<1ms) first, then a ~35ms local GPU semantic check
        (vLLM or Ollama `lfm3-audio:2b`) for natural human sentences. Defaults safely to `'task'`
        if uncertain so real commands are never dropped.
        """
        from .desktop_agent import try_instant_desktop_action, try_smart_app_or_url_launch
        from .live_mode import detect_execution_mode

        clean = (text or "").strip()
        if not clean:
            return "talk"
        if detect_execution_mode(clean) != "auto":
            return "task"
        if try_instant_desktop_action(clean) is not None or try_smart_app_or_url_launch(clean) is not None:
            return "task"
        if _CLEAR_TASK_RE.search(clean):
            return "task"
        if _CLEAR_TALK_RE.match(clean):
            return "talk"

        # Nuanced natural speech -> ask local GPU model (~35ms) whether it needs system tools / Gemini
        hist_hint = ""
        if history:
            last_turns = [
                f"{t.get('role')}: {str(t.get('content') or '')[:100]}"
                for t in history[-2:]
                if t.get("role") in ("user", "assistant")
            ]
            if last_turns:
                hist_hint = "Recent context:\n" + "\n".join(last_turns) + "\n"

        cls_prompt = (
            "Reply with ONLY one word: TALK or TASK.\n"
            "TALK = casual chat, feelings, jokes, reactions, opinions, or general knowledge questions (no PC action needed).\n"
            "TASK = user asks you to run a command, open an app/website, check files/system/screen, or fix something on their PC.\n"
            "Examples:\n"
            "User: I'm tired today -> TALK\n"
            "User: What is TCP vs UDP? -> TALK\n"
            "User: Open Firefox -> TASK\n"
            "User: My wifi keeps dropping, fix it -> TASK"
        )
        verdict = self._quick_llm_humanize(
            cls_prompt,
            f"{hist_hint}User: {clean}",
            timeout=0.45,
            max_tokens=4,
            temperature=0.0,
        )
        if verdict:
            head = verdict.strip().upper().split()[0].strip(".,!?:;")
            if head == "TALK":
                return "talk"
            if head == "TASK":
                return "task"
        return "task"

    # ── Ollama / vLLM STT & Streaming PCM TTS ────────────────────────────────
    def _post_transcription(
        self,
        base_url: str,
        model_name: str,
        wav_bytes: bytes,
        api_key: str = "",
        timeout: int = 30,
    ) -> Optional[str]:
        boundary = "----TchikoVoiceBoundary918273"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="model"\r\n\r\n'
            f"{model_name}\r\n"
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="utterance.wav"\r\n'
            f"Content-Type: audio/wav\r\n\r\n"
        ).encode("utf-8") + wav_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            f"{base_url.rstrip('/')}/v1/audio/transcriptions",
            data=body,
            headers=headers,
            method="POST",
        )
        try:
            with pooled_urlopen(
                req,
                timeout=timeout,
                urlopen_fn=urllib.request.urlopen,
                orig_urlopen=_ORIG_URLOPEN,
            ) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                return str(data.get("text") or "").strip() or None
        except Exception:
            return None

    def _transcribe_via_vllm_chat_audio(
        self,
        base_url: str,
        model_name: str,
        wav_bytes: bytes,
        api_key: str = "",
        timeout: int = 30,
    ) -> Optional[str]:
        """Transcribe WAV audio via multimodal `/v1/chat/completions` `input_audio` (MiniCPM-o-4_5 / 2_6)."""
        b64_wav = base64.b64encode(wav_bytes).decode("ascii")
        payload = {
            "model": model_name,
            "stream": False,
            "temperature": 0.0,
            "max_tokens": 128,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "Transcribe the user's speech verbatim. Output only the spoken words, nothing else.",
                        },
                        {
                            "type": "input_audio",
                            "input_audio": {"data": b64_wav, "format": "wav"},
                        },
                    ],
                }
            ],
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            f"{base_url.rstrip('/')}/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with pooled_urlopen(
                req,
                timeout=timeout,
                urlopen_fn=urllib.request.urlopen,
                orig_urlopen=_ORIG_URLOPEN,
            ) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                choices = data.get("choices") or []
                txt = str(((choices[0].get("message") or {}).get("content") or "")).strip() if choices else ""
                return txt or None
        except Exception:
            return None

    def _synthesize_via_vllm_omni(
        self,
        base_url: str,
        model_name: str,
        text: str,
        api_key: str = "",
        timeout: int = 30,
    ) -> Optional[bytes]:
        """Synthesize 24kHz WAV speech via vLLM-Omni `/v1/chat/completions` (MiniCPM-o-4_5 Talker+Code2Wav)."""
        clean = prepare_speech_text(text)
        if not clean:
            return None
        payload = {
            "model": model_name,
            "stream": False,
            "modalities": ["text", "audio"],
            "chat_template_kwargs": {"use_tts_template": True},
            "messages": [
                {
                    "role": "system",
                    "content": "Repeat the user's sentence naturally out loud verbatim without adding extra words.",
                },
                {"role": "user", "content": clean},
            ],
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            f"{base_url.rstrip('/')}/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with pooled_urlopen(
                req,
                timeout=timeout,
                urlopen_fn=urllib.request.urlopen,
                orig_urlopen=_ORIG_URLOPEN,
            ) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                choices = data.get("choices") or []
                if not choices:
                    return None
                msg = choices[0].get("message") or {}
                audio_obj = msg.get("audio") or {}
                b64_data = str(audio_obj.get("data") or "").strip()
                if not b64_data:
                    return None
                raw_audio = base64.b64decode(b64_data)
                return raw_audio if len(raw_audio) > 44 else None
        except Exception:
            return None

    @staticmethod
    def _wav_to_raw_pcm(audio_bytes: bytes) -> bytes:
        """Extract raw PCM frames if `audio_bytes` starts with a RIFF/WAV header, else return as-is."""
        if audio_bytes[:4] == b"RIFF" and len(audio_bytes) > 44:
            try:
                with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
                    return wf.readframes(wf.getnframes())
            except Exception:
                return audio_bytes[44:]
        return audio_bytes

    def transcribe_wav(
        self,
        wav_bytes: bytes,
        timeout: int = 30,
        on_partial: Optional[Callable[..., None]] = None,
    ) -> Optional[str]:
        """Transcribe WAV via the live STT runtime, then MiniCPM chat-audio, then legacy Ollama."""
        try:
            from .gemini_speech import gemini_speech_enabled, transcribe_wav as gemini_transcribe

            if gemini_speech_enabled():
                gemini_text = gemini_transcribe(wav_bytes, timeout=min(float(timeout), 8.0))
                if gemini_text:
                    return gemini_text
        except Exception:
            _log.debug("optional Gemini STT failed; using the current Live Mode STT path", exc_info=True)
        if not self._legacy_ollama_voice():
            try:
                from . import streaming_stt as _sst_mod

                partial_cb = self.on_partial_transcript if on_partial is None else on_partial
                if _sst_mod.transcribe_live is _sst_mod._ORIG_TRANSCRIBE_LIVE:
                    live, healthy_empty = _sst_mod.transcribe_live_with_status(
                        wav_bytes,
                        self.config.data,
                        timeout=timeout,
                        on_partial=partial_cb,
                    )
                else:
                    live = _sst_mod.transcribe_live(
                        wav_bytes,
                        self.config.data,
                        timeout=timeout,
                        on_partial=partial_cb,
                    )
                    healthy_empty = False
                if live:
                    return live
                if healthy_empty:
                    return None
            except Exception:
                _log.debug("live STT transcription failed; falling back", exc_info=True)
        vllm_stt = self._pick_vllm_stt_target()
        if vllm_stt is not None:
            v_url, v_model, mode = vllm_stt
            api_key = vllm_api_key(self.config.data)
            if mode == "chat_audio":
                res = self._transcribe_via_vllm_chat_audio(v_url, v_model, wav_bytes, api_key=api_key, timeout=timeout)
            else:
                res = self._post_transcription(v_url, v_model, wav_bytes, api_key=api_key, timeout=timeout)
            if res:
                return res
        if self._legacy_ollama_voice() or self._voice_backend() != "vllm":
            return self._post_transcription(self._ollama_url(), "lfm3-audio:2b", wav_bytes, timeout=timeout)
        return None

    def stream_pcm_chunks(self, text: str, timeout: int = 30) -> Iterator[bytes]:
        """Stream raw 24kHz 16-bit mono PCM chunks from vLLM-Omni (MiniCPM-o-4_5 / OpenAI TTS) or Ollama."""
        clean = prepare_speech_text(text)
        if not clean:
            return
        try:
            from .gemini_speech import gemini_speech_enabled, synthesize_wav as gemini_tts

            if gemini_speech_enabled():
                gemini_wav = gemini_tts(clean, timeout=float(timeout))
                if gemini_wav:
                    raw_pcm = self._wav_to_raw_pcm(gemini_wav)
                    for off in range(0, len(raw_pcm), 4096):
                        yield raw_pcm[off : off + 4096]
                    return
        except Exception:
            _log.debug("optional Gemini TTS stream failed; using the current Live Mode TTS path", exc_info=True)
        if not self._legacy_ollama_voice():
            try:
                from .tts_runtime import synthesize_clone_wav

                wav = synthesize_clone_wav(clean, self.config.data, ack=False)
                if wav:
                    raw_pcm = self._wav_to_raw_pcm(wav)
                    for off in range(0, len(raw_pcm), 4096):
                        yield raw_pcm[off : off + 4096]
                    return
            except Exception:
                _log.debug("clone TTS stream failed; falling back", exc_info=True)
            if not getattr(self, "_clone_tts_warned", False):
                self._clone_tts_warned = True
                _log.warning(
                    "CosyVoice clone TTS unavailable (see logs/live-tts.log, :8003, and config/voice_sample.wav); "
                    "trying alternate TTS backends (vLLM-Omni, vLLM speech API, Ollama)"
                )
        # 1. Native vLLM-Omni MiniCPM-o-4_5 (`modalities: ["text", "audio"]` + `use_tts_template: true`)
        omni_tts = self._pick_vllm_omni_tts_target()
        if omni_tts is not None:
            o_url, o_model = omni_tts
            wav_or_pcm = self._synthesize_via_vllm_omni(
                o_url, o_model, clean, api_key=vllm_api_key(self.config.data), timeout=timeout
            )
            if wav_or_pcm:
                raw_pcm = self._wav_to_raw_pcm(wav_or_pcm)
                for off in range(0, len(raw_pcm), 4096):
                    yield raw_pcm[off : off + 4096]
                return

        targets: List[Tuple[str, str, str]] = []
        v_tts = self._vllm_tts_url()
        if v_tts and self._voice_backend() != "ollama":
            targets.append((v_tts, self.model_name, vllm_api_key(self.config.data)))
        targets.append((self._ollama_url(), self.model_name, ""))

        for base_url, model_name, api_key in targets:
            host, port = self._ollama_host_port(base_url)
            tts_model = model_name if base_url != self._ollama_url() else "lfm3-audio:2b"
            if not self._legacy_ollama_voice() and base_url == self._ollama_url():
                continue
            payload_dict: dict = {
                "model": tts_model,
                "input": clean,
                "voice": self.voice_name,
                "response_format": "pcm",
            }
            if base_url == self._ollama_url():
                payload_dict["keep_alive"] = "15m"
            payload = json.dumps(payload_dict).encode("utf-8")
            headers = {"Content-Type": "application/json", "Connection": "close"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"

            conn = http.client.HTTPConnection(host, port, timeout=timeout)
            with self._play_lock:
                self._active_http_conn = conn
            yielded = False
            try:
                conn.request("POST", "/v1/audio/speech", body=payload, headers=headers)
                resp = conn.getresponse()
                if resp.status != 200:
                    continue
                while True:
                    chunk = resp.read(2048)
                    if not chunk:
                        break
                    yielded = True
                    yield chunk
                if yielded:
                    return
            except Exception:
                if yielded:
                    return
                continue
            finally:
                with self._play_lock:
                    if self._active_http_conn is conn:
                        self._active_http_conn = None
                try:
                    conn.close()
                except Exception:
                    pass

    def synthesize_wav(self, text: str, timeout: int = 30) -> Optional[bytes]:
        """Synthesize natural speech WAV bytes via vLLM-Omni (`MiniCPM-o-4_5`) or Ollama (`lfm3-audio:2b`)."""
        clean = prepare_speech_text(text)
        if not clean:
            return None
        try:
            from .gemini_speech import gemini_speech_enabled, synthesize_wav as gemini_tts

            if gemini_speech_enabled():
                gemini_wav = gemini_tts(clean, timeout=float(timeout))
                if gemini_wav:
                    return gemini_wav
        except Exception:
            _log.debug("optional Gemini TTS failed; using the current Live Mode TTS path", exc_info=True)
        if not self._legacy_ollama_voice():
            try:
                from .tts_runtime import synthesize_clone_wav

                cloned = synthesize_clone_wav(clean, self.config.data, ack=False)
                if cloned:
                    return cloned
            except Exception:
                _log.debug("clone TTS synthesis failed; falling back", exc_info=True)
        omni_tts = self._pick_vllm_omni_tts_target()
        if omni_tts is not None:
            o_url, o_model = omni_tts
            omni_wav = self._synthesize_via_vllm_omni(
                o_url, o_model, clean, api_key=vllm_api_key(self.config.data), timeout=timeout
            )
            if omni_wav:
                return omni_wav
        if not self._legacy_ollama_voice() and self._voice_backend() == "vllm":
            return None
        url = f"{self._ollama_url()}/v1/audio/speech"
        payload = {
            "model": "lfm3-audio:2b" if not self._legacy_ollama_voice() else self.model_name,
            "input": clean,
            "voice": self.voice_name,
            "response_format": "wav",
            "keep_alive": "15m",
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with pooled_urlopen(
                req,
                timeout=timeout,
                urlopen_fn=urllib.request.urlopen,
                orig_urlopen=_ORIG_URLOPEN,
            ) as resp:
                wav_bytes = resp.read()
                if wav_bytes and len(wav_bytes) > 44:
                    return wav_bytes
        except Exception:
            return None
        return None

    def play_wav_bytes(self, wav_bytes: bytes) -> bool:
        """Play WAV audio bytes using `pw-play` (PipeWire) or `aplay` (ALSA)."""
        player = shutil.which("pw-play") or shutil.which("aplay")
        if not player:
            return False
        tmp_path: Optional[Path] = None
        try:
            with tempfile.NamedTemporaryFile(prefix="tchiko_tts_", suffix=".wav", delete=False) as tf:
                tf.write(wav_bytes)
                tmp_path = Path(tf.name)
            argv = [player, str(tmp_path)] if Path(player).name == "pw-play" else [player, "-q", str(tmp_path)]
            with self._play_lock:
                proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._play_proc = proc
            proc.wait()
            return proc.returncode == 0
        except Exception:
            return False
        finally:
            with self._play_lock:
                self._play_proc = None
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _on_playback_rms(self, rms: float) -> None:
        self._playback_rms = rms

    def stop_speaking(self) -> None:
        """Immediately stop any in-progress TTS audio playback (<15ms) and cancel queued sentences."""
        self._speak_epoch += 1
        with self._play_lock:
            player = self._active_player
            self._active_player = None
            proc = self._play_proc
            self._play_proc = None
            conn = self._active_http_conn
            self._active_http_conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if player is not None:
            player.abort()
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._playback_rms = 0.0
        self._is_speaking = False

    def _speak_sentences_streaming_pcm(self, sentences: List[str], my_epoch: int) -> bool:
        """Stream all sentences seamlessly through a single persistent `pw-cat` raw PCM pipe."""
        player = _PersistentPCMPlayer(sample_rate=self.TTS_SAMPLE_RATE, on_rms=self._on_playback_rms)
        if not player.start():
            return False
        with self._play_lock:
            self._active_player = player
        wrote_any = False
        try:
            for idx, sent in enumerate(sentences):
                if my_epoch != self._speak_epoch:
                    player.abort()
                    return wrote_any
                sent_wrote = False
                for pcm_chunk in self.stream_pcm_chunks(sent):
                    if my_epoch != self._speak_epoch:
                        player.abort()
                        return wrote_any
                    if player.write_pcm(pcm_chunk):
                        sent_wrote = True
                        wrote_any = True
                    else:
                        break
                if sent_wrote and idx + 1 < len(sentences) and my_epoch == self._speak_epoch:
                    player.write_pause(75)
            if my_epoch == self._speak_epoch:
                player.finish()
            else:
                player.abort()
            return wrote_any
        finally:
            with self._play_lock:
                if self._active_player is player:
                    self._active_player = None
            self._playback_rms = 0.0

    def _run_streaming_queue(
        self,
        q: "queue.Queue[Optional[str]]",
        my_epoch: int,
        session: VoiceStreamSession,
    ) -> None:
        """Consume sentences from a `VoiceStreamSession` and stream them over one persistent PCM pipe."""
        with self._speak_queue_lock:
            if my_epoch != self._speak_epoch:
                return
            self._is_speaking = True
            self._emit_state("speaking", "Speaking…")
            use_pcm = self._use_streaming_pcm()
            player: Optional[_PersistentPCMPlayer] = None
            if use_pcm:
                player = _PersistentPCMPlayer(sample_rate=self.TTS_SAMPLE_RATE, on_rms=self._on_playback_rms)
                if player.start():
                    with self._play_lock:
                        self._active_player = player
                else:
                    player = None
            spoken_count = 0
            try:
                while my_epoch == self._speak_epoch:
                    try:
                        clause = q.get(timeout=15.0)
                    except queue.Empty:
                        break
                    if clause is None or my_epoch != self._speak_epoch:
                        break
                    if player is not None:
                        wrote = False
                        for pcm_chunk in self.stream_pcm_chunks(clause):
                            if my_epoch != self._speak_epoch:
                                break
                            if player.write_pcm(pcm_chunk):
                                wrote = True
                            else:
                                break
                        if wrote:
                            spoken_count += 1
                            player.write_pause(70)
                        elif shutil.which("spd-say") and my_epoch == self._speak_epoch:
                            subprocess.run(["spd-say", "-w", clause], timeout=20, check=False)
                    else:
                        wav = self.synthesize_wav(clause)
                        if my_epoch != self._speak_epoch:
                            break
                        if wav:
                            self.play_wav_bytes(wav)
                            spoken_count += 1
                        elif shutil.which("spd-say"):
                            subprocess.run(["spd-say", "-w", clause], timeout=20, check=False)
                if player is not None:
                    if my_epoch == self._speak_epoch:
                        player.finish()
                    else:
                        player.abort()
            finally:
                with self._play_lock:
                    if self._active_player is player:
                        self._active_player = None
                self._playback_rms = 0.0
                if my_epoch == self._speak_epoch:
                    self._is_speaking = False
                now = time.monotonic()
                self._last_speak_end = now
                if spoken_count > 0:
                    self._awake_until = max(self._awake_until, now + 20.0)
                    if session.spoken_text:
                        self._last_spoken_text = session.spoken_text
                if my_epoch == self._speak_epoch:
                    if self._active:
                        self._emit_state("listening", "Listening…")
                    else:
                        self._emit_state("off", "Voice off")

    def start_stream_session(
        self,
        max_spoken_chars: int = 380,
        on_first_spoken: Optional[Callable[[], None]] = None,
    ) -> VoiceStreamSession:
        """Create a live token-to-speech streaming session for an in-progress agent response."""
        return VoiceStreamSession(
            engine=self,
            max_spoken_chars=max_spoken_chars,
            on_first_spoken=on_first_spoken,
        )

    def speak(
        self,
        text: str,
        blocking: bool = False,
        interrupt: bool = False,
        tone: str = "",
    ) -> None:
        """Speak `text` aloud using ~35ms streaming raw PCM TTS (with WAV & `spd-say` fallbacks).

        Optional `tone` (e.g. ``warm``, ``excited``, ``calm``, ``concerned``, ``brief``) adjusts
        subtle prosody pacing hints (never spoken aloud as text).
        """
        clean = prepare_speech_text(text)
        if not clean:
            return
        if interrupt:
            self.stop_speaking()
        self._last_tone = (tone or "warm").strip().lower()
        my_epoch = self._speak_epoch
        sentences = split_speech_sentences(clean)

        def _worker() -> None:
            from concurrent.futures import ThreadPoolExecutor, wait as futures_wait

            with self._speak_queue_lock:
                if my_epoch != self._speak_epoch:
                    return
                self._is_speaking = True
                self._emit_state("speaking", "Speaking…")
                spoke_ok = False
                pool: Optional[ThreadPoolExecutor] = None
                try:
                    if self._use_streaming_pcm():
                        spoke_ok = self._speak_sentences_streaming_pcm(sentences, my_epoch)
                    if not spoke_ok and my_epoch == self._speak_epoch:
                        pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tchiko-tts-synth")
                        futures = [pool.submit(self.synthesize_wav, s) for s in sentences]
                        for idx, fut in enumerate(futures):
                            while not fut.done():
                                if my_epoch != self._speak_epoch:
                                    break
                                futures_wait([fut], timeout=0.05)
                            if my_epoch != self._speak_epoch:
                                break
                            wav = fut.result()
                            if my_epoch != self._speak_epoch:
                                break
                            if wav:
                                self.play_wav_bytes(wav)
                                spoke_ok = True
                            elif shutil.which("spd-say"):
                                subprocess.run(["spd-say", "-w", sentences[idx]], timeout=20, check=False)
                                spoke_ok = True
                finally:
                    if pool is not None:
                        pool.shutdown(wait=False, cancel_futures=True)
                    self._playback_rms = 0.0
                    if my_epoch == self._speak_epoch:
                        self._is_speaking = False
                    now = time.monotonic()
                    self._last_speak_end = now
                    if spoke_ok:
                        self._last_spoken_text = clean
                        self._awake_until = max(self._awake_until, now + 20.0)
                    if my_epoch == self._speak_epoch:
                        if self._active:
                            self._emit_state("listening", "Listening…")
                        else:
                            self._emit_state("off", "Voice off")

        if blocking:
            _worker()
        else:
            threading.Thread(target=_worker, daemon=True, name="tchiko-tts").start()

    # ── Humanized Start-Ack & Completion Summaries ───────────────────────────
    @staticmethod
    def should_speak_ack(prompt: str) -> bool:
        """Return True if the prompt is an actionable task that benefits from a quick start ack."""
        p = prompt.strip()
        if not p or _CASUAL_NO_ACK_RE.match(p):
            return False
        if p.startswith("/") or p.startswith("$"):
            return True
        return bool(_ACTION_PROMPT_RE.search(p)) or len(p.split()) >= 4

    def stream_casual_reply(
        self,
        user_prompt: str,
        on_token: Callable[[str], None],
        history: Optional[List[dict]] = None,
        timeout: float = 2.0,
    ) -> Optional[str]:
        """Stream a warm, natural 1-sentence conversational reply from vLLM or Ollama `lfm3-audio:2b`."""
        msgs: List[dict] = [
            {
                "role": "system",
                "content": (
                    "You are Tchiko, a warm, witty, genuinely human-sounding Linux desktop companion. "
                    "You are speaking out loud in Live Voice Mode. Reply in 1 short, natural, conversational "
                    "sentence (under 22 words). Vary your phrasing naturally. No markdown, no emojis, no lists."
                ),
            }
        ]
        if history:
            for turn in history[-4:]:
                role = turn.get("role")
                content = str(turn.get("content") or "").strip()
                if role in ("user", "assistant") and content:
                    msgs.append({"role": role, "content": content[:220]})
        msgs.append({"role": "user", "content": user_prompt.strip()[:240]})

        # 1. Try vLLM OpenAI-compatible SSE chat when preferred or available in 'auto' mode
        vllm_chat = self._pick_vllm_chat_target()
        if vllm_chat is not None:
            v_url, v_model = vllm_chat
            api_key = vllm_api_key(self.config.data)
            v_headers = {"Content-Type": "application/json"}
            if api_key:
                v_headers["Authorization"] = f"Bearer {api_key}"
            v_payload = {
                "model": v_model,
                "stream": True,
                "max_tokens": 60,
                "temperature": 0.75,
                "chat_template_kwargs": {"enable_thinking": False},
                "messages": msgs,
            }
            v_parts: List[str] = []
            try:
                v_req = urllib.request.Request(
                    f"{v_url}/v1/chat/completions",
                    data=json.dumps(v_payload).encode("utf-8"),
                    headers=v_headers,
                    method="POST",
                )
                with pooled_urlopen(
                    v_req,
                    timeout=timeout,
                    urlopen_fn=urllib.request.urlopen,
                    orig_urlopen=_ORIG_URLOPEN,
                ) as v_resp:
                    for raw_line in v_resp:
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line or not line.startswith("data:"):
                            continue
                        body = line[5:].strip()
                        if body == "[DONE]":
                            break
                        obj = json.loads(body)
                        choices = obj.get("choices") or []
                        tok = str(((choices[0].get("delta") or {}).get("content") or "")) if choices else ""
                        if tok:
                            v_parts.append(tok)
                            on_token(tok)
                v_full = "".join(v_parts).strip()
                if v_full:
                    return v_full
            except Exception:
                store_probe_failure("llm", v_url, cooldown_sec=10.0)
                if self._voice_backend() == "vllm":
                    return None

        # 2. Ollama fallback (or explicit 'ollama' backend)
        if not self._legacy_ollama_voice() and self._voice_backend() == "vllm":
            return None
        url = f"{self._ollama_url()}/api/chat"
        payload = {
            "model": "lfm3-audio:2b" if not self._legacy_ollama_voice() else self.model_name,
            "stream": True,
            "keep_alive": "15m",
            "options": {"num_predict": 48, "temperature": 0.75},
            "messages": msgs,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        parts: List[str] = []
        try:
            with pooled_urlopen(
                req,
                timeout=timeout,
                urlopen_fn=urllib.request.urlopen,
                orig_urlopen=_ORIG_URLOPEN,
            ) as resp:
                for raw_line in resp:
                    if not raw_line.strip():
                        continue
                    obj = json.loads(raw_line.decode("utf-8", errors="replace"))
                    tok = str((obj.get("message") or {}).get("content") or "")
                    if tok:
                        parts.append(tok)
                        on_token(tok)
                    if obj.get("done"):
                        break
            full = "".join(parts).strip()
            return full or None
        except Exception:
            return None

    def _quick_llm_humanize(
        self,
        system_prompt: str,
        user_text: str,
        timeout: float = 4.0,
        max_tokens: int = 48,
        temperature: float = 0.6,
    ) -> Optional[str]:
        """Ask local vLLM or Ollama `lfm3-audio:2b` for a super-fast 1-sentence line or classifier token."""
        vllm_chat = self._pick_vllm_chat_target()
        if vllm_chat is not None:
            v_url, v_model = vllm_chat
            if not is_probe_in_backoff("llm", v_url):
                api_key = vllm_api_key(self.config.data)
                v_headers = {"Content-Type": "application/json"}
                if api_key:
                    v_headers["Authorization"] = f"Bearer {api_key}"
                v_payload = {
                    "model": v_model,
                    "stream": False,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "chat_template_kwargs": {"enable_thinking": False},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_text},
                    ],
                }
                try:
                    v_req = urllib.request.Request(
                        f"{v_url}/v1/chat/completions",
                        data=json.dumps(v_payload).encode("utf-8"),
                        headers=v_headers,
                        method="POST",
                    )
                    with pooled_urlopen(
                        v_req,
                        timeout=timeout,
                        urlopen_fn=urllib.request.urlopen,
                        orig_urlopen=_ORIG_URLOPEN,
                    ) as resp:
                        data = json.loads(resp.read().decode("utf-8", errors="replace"))
                        choices = data.get("choices") or []
                        out = str(((choices[0].get("message") or {}).get("content") or "")).strip() if choices else ""
                        out = prepare_speech_text(out, max_chars=220)
                        clear_probe_failure("llm", v_url)
                        if out:
                            return out
                except Exception:
                    store_probe_failure("llm", v_url, cooldown_sec=10.0)
                    if self._voice_backend() == "vllm":
                        return None
            elif self._voice_backend() == "vllm":
                return None

        if not self._legacy_ollama_voice() and self._voice_backend() == "vllm":
            return None
        base_ollama = self._ollama_url()
        if is_probe_in_backoff("llm", base_ollama):
            return None
        url = f"{base_ollama}/api/chat"
        payload = {
            "model": "lfm3-audio:2b" if not self._legacy_ollama_voice() else self.model_name,
            "stream": False,
            "keep_alive": "15m",
            "options": {"num_predict": max_tokens, "temperature": temperature},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_text},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with pooled_urlopen(
                req,
                timeout=timeout,
                urlopen_fn=urllib.request.urlopen,
                orig_urlopen=_ORIG_URLOPEN,
            ) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                out = str((data.get("message") or {}).get("content") or "").strip()
                out = prepare_speech_text(out, max_chars=220)
                clear_probe_failure("llm", base_ollama)
                return out or None
        except Exception:
            store_probe_failure("llm", base_ollama, cooldown_sec=10.0)
            return None

    def generate_start_ack(self, user_prompt: str) -> str:
        """Generate an instant (<1ms) varied, warm start acknowledgement before kicking off a task."""
        clean_prompt = user_prompt.strip()
        if bool(self._voice_cfg().get("llm_acks", False)):
            llm_line = self._quick_llm_humanize(
                (
                    "You are Tchiko, a warm, chatty, enthusiastic Linux desktop companion and sysadmin buddy. "
                    "The user just asked you to do something by voice. Reply with 1 lively, friendly, natural spoken sentence "
                    "(8 to 16 words) confirming you're jumping on it right now. No markdown, no emojis."
                ),
                f"User command: {clean_prompt}",
                timeout=2,
            )
            if llm_line:
                return llm_line

        self._last_ack_idx = (self._last_ack_idx + 1) % len(_ACK_TEMPLATES)
        m = re.search(
            r"\b(install|update|fix|check|diagnose|create|open|launch|navigate|restart|start|stop|kill|remove)\s+([A-Za-z0-9._ -]{2,32})",
            clean_prompt,
            re.IGNORECASE,
        )
        if m:
            verb = m.group(1).lower()
            obj = m.group(2).strip().rstrip(".!?")
            ing = {
                "install": "installing",
                "update": "updating",
                "fix": "fixing",
                "check": "checking",
                "diagnose": "diagnosing",
                "create": "creating",
                "open": "opening",
                "launch": "launching",
                "navigate": "navigating to",
                "restart": "restarting",
                "start": "starting",
                "stop": "stopping",
                "kill": "stopping",
                "remove": "removing",
            }.get(verb, f"{verb}ing")
            tmpl = _ACK_TEMPLATES[self._last_ack_idx]
            return tmpl.format(ing=ing, ing_cap=ing.capitalize(), obj=obj)
        ack = _GENERIC_ACKS[self._last_ack_idx % len(_GENERIC_ACKS)]
        return ack

    def speak_ack(self, text: str) -> None:
        """Speak a short acknowledgment, preferring Kokoro/phonon when those servers are up."""
        clean = prepare_speech_text(text)
        if not clean:
            return
        try:
            from .tts_runtime import synthesize_clone_wav

            wav = synthesize_clone_wav(clean, self.config.data, ack=True)
            if wav:
                self.play_wav_bytes(wav)
                return
        except Exception:
            _log.debug("ack TTS clone failed; using default speak path", exc_info=True)
        self.speak(clean, blocking=False)

    def narrate_action(self, tool_name: str, tool_args: str = "", min_interval_sec: float = 4.2) -> Optional[str]:
        """Produce a short, natural spoken brief describing an in-progress action/tool call."""
        now = time.monotonic()
        if self._is_speaking or (now - self._last_narration_ts) < min_interval_sec:
            return None
        brief = self.describe_action_brief(tool_name, tool_args)
        if not brief:
            return None
        self._last_narration_ts = now
        self.speak(brief, blocking=False)
        return brief

    @staticmethod
    def describe_action_brief(tool_name: str, tool_args: str = "") -> str:
        """Turn a raw tool name & arguments into a friendly, human-sounding 1-sentence progress brief."""
        t = (tool_name or "").strip().lower()
        a = (tool_args or "").strip()

        def _extract_quoted(key: str) -> str:
            m = re.search(rf"['\"]?{key}['\"]?\s*[:=]\s*['\"]([^'\"]+)['\"]", a)
            return m.group(1).strip() if m else ""

        if t in ("run_shell_command", "bash"):
            cmd = _extract_quoted("command") or a
            cmd_l = cmd.lower()
            if any(k in cmd_l for k in ("apt install", "apt-get install", "snap install", "flatpak install", "dnf install", "pacman -s")):
                pkg_m = re.search(r"install\s+(?:-[a-z-]+\s+)*([A-Za-z0-9._-]+)", cmd_l)
                pkg = pkg_m.group(1) if pkg_m else "the package"
                return f"Installing {pkg} right now, hang tight while it sets up."
            if "apt update" in cmd_l or "apt-get update" in cmd_l:
                return "Refreshing the package index first so we get the latest version."
            if "systemctl" in cmd_l:
                return "Checking systemd service status and logs for you."
            if "docker" in cmd_l or "podman" in cmd_l:
                return "Inspecting your containers right now."
            if "git " in cmd_l:
                return "Running a quick Git check on the repository."
            if "ss " in cmd_l or "lsof" in cmd_l or "netstat" in cmd_l:
                return "Scanning open ports and network sockets."
            if "df " in cmd_l or "du " in cmd_l:
                return "Checking disk usage on your machine."
            if "ps " in cmd_l or "top" in cmd_l:
                return "Checking running processes and resource usage."
            first_bin = re.split(r"[\s|;&]+", cmd.strip())[0] if cmd.strip() else "a command"
            first_bin = Path(first_bin).name
            return f"Running {first_bin} on your machine right now."

        if t in ("view_file", "view_file_lines"):
            p = Path(_extract_quoted("path") or "that file").name
            return f"Taking a quick look inside {p}."
        if t in ("grep", "grep_files"):
            pat = _extract_quoted("pattern")
            return f"Searching your files for {pat}." if pat else "Searching through the files now."
        if t in ("patch_file", "patch_file_content"):
            p = Path(_extract_quoted("path") or "the file").name
            return f"Applying a quick update to {p}."
        if t in ("write_file", "write_file_content"):
            p = Path(_extract_quoted("path") or "the file").name
            return f"Writing out {p} for you now."
        if t == "diagnose_kubernetes":
            ns = _extract_quoted("namespace")
            return f"Checking Kubernetes pods and events in {ns}." if ns else "Checking your Kubernetes cluster health and pods."
        if t == "package_manager":
            pkg = _extract_quoted("pkg") or _extract_quoted("name")
            act = _extract_quoted("action") or "checking"
            return f"Running the package manager to {act} {pkg}." if pkg else "Checking system packages now."
        if t in ("diagnose_and_heal_app", "find_binaries", "scan_crash_logs"):
            return "Running a deep diagnostic scan to spot what went wrong."
        if t == "run_experience":
            slug = _extract_quoted("slug").replace("-", " ")
            return f"Running my saved {slug} tool for you." if slug else "Running a saved automation tool."
        if t in ("manage_logs", "audit_log_sizes", "vacuum_journald", "rotate_logs"):
            return "Checking your system logs and journal disk usage."
        if t in ("diagnose_dns_and_tls", "tls"):
            host = _extract_quoted("host")
            return f"Checking DNS and TLS certificates for {host}." if host else "Auditing DNS and TLS certificates."
        if t in ("diagnose_gpu_and_ai", "gpu"):
            return "Checking your GPU and local AI servers."
        if t in ("inspect_git_repo", "git"):
            return "Inspecting the Git repository status and recent commits."
        if t in ("analyze_screen", "screen"):
            return "Taking a quick look at your screen right now."
        if t in ("desktop_control", "desktop"):
            return "Guiding your cursor to handle that now."
        return f"Working on {t.replace('_', ' ')} right now."

    def generate_done_summary(self, user_prompt: str, full_reply: str) -> str:
        """Distill a completed agent reply into a warm, natural spoken update."""
        clean_reply = prepare_speech_text(full_reply, max_chars=600)
        if not clean_reply:
            return "All done! Let me know what you'd like to tackle next."
        if len(clean_reply) <= 220 and "\n" not in full_reply.strip():
            return clean_reply

        llm_line = self._quick_llm_humanize(
            (
                "You are Tchiko, a warm, chatty, friendly Linux desktop companion speaking out loud to the user. "
                "Give a natural, conversational 1 to 2 sentence spoken wrap-up (under 36 words) explaining what "
                "happened, whether it succeeded or hit a snag, and any helpful next step. "
                "No markdown, no code blocks, no emojis."
            ),
            f"Task: {user_prompt[:140]}\nResult: {clean_reply[:520]}",
            timeout=3,
        )
        if llm_line:
            return llm_line
        return prepare_speech_text(clean_reply, max_chars=220)
