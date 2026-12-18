"""Live Voice Interaction Engine for Tchiko Assistant (`tchiko/voice_engine.py`).

Uses the local Ollama `lfm3-audio:2b` model (via `/v1/audio/transcriptions` for STT,
`/v1/audio/speech` for TTS, and `/api/chat` for humanized short start/completion speech)
plus native Linux PipeWire/ALSA tools (`pw-record` / `arecord`, `pw-play` / `aplay`)
with zero mandatory third-party Python dependencies.

Features:
- Continuous hands-free Live Voice Mode with adaptive RMS Voice Activity Detection (VAD),
  pre-speech ring buffer, post-speech silence cutoff, and echo suppression while speaking.
- Humanized short start acknowledgements (e.g. "Sure thing! I'll install Obsidian now —
  give me a moment.") for action requests, followed by a natural spoken completion summary
  once the agent finishes.
- Thread-safe callbacks so the GTK3 floating companion and chat window stay responsive.
"""

from __future__ import annotations

import collections
import io
import json
import math
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Callable, Deque, List, Optional

from .config_manager import ConfigManager, ollama_base_urls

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

VOICE_MODELS = ("lfm3-audio:2b", "lfm3-omni:2b")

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
    r"^(?:hi|hey|hello|yo|thanks|thank you|bye|goodbye|good morning|good night|how are you|what'?s up|who are you|stop|cancel|never ?mind)[\s!?.]*$",
    re.IGNORECASE,
)

# Action verbs that clearly benefit from an immediate humanized "starting now" ack.
_ACTION_PROMPT_RE = re.compile(
    r"\b(install|uninstall|remove|update|upgrade|fix|repair|diagnose|check|audit|scan|create|make|setup|set up|configure|restart|start|stop|kill|deploy|build|run|open|launch|clean|vacuum|rotate|delete|backup|clone|pull|push|download)\b",
    re.IGNORECASE,
)


def prepare_speech_text(raw: str, max_chars: int = 360) -> str:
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


_WAKE_WORD_RE = re.compile(
    r"\b(?:tchiko|tico|tiko|chico|cheeko|tcheeko|chiko)\b",
    re.IGNORECASE,
)


def has_wake_word(text: str) -> bool:
    """Return True if the transcript addresses Tchiko by name (including phonetic STT variants)."""
    return bool(_WAKE_WORD_RE.search(text or ""))


def normalize_transcript(text: str) -> str:
    """Clean up STT transcript whitespace and phonetic variants of 'Tchiko'."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return ""
    # Fix common phonetic transcriptions of Tchiko
    cleaned = re.sub(r"\b(?:tico|tiko|chico|cheeko|tcheeko|chiko)\b", "Tchiko", cleaned, flags=re.IGNORECASE)
    # Strip leading wake phrase ("Hey Tchiko, ..." or "Tchiko, ...") so the agent receives a crisp command
    stripped = re.sub(r"^(?:hey|ok|okay|hi|yo)\s+tchiko[\s,.:!-]*", "", cleaned, flags=re.IGNORECASE).strip()
    if stripped != cleaned and len(stripped) >= 2:
        return stripped
    stripped2 = re.sub(r"^tchiko[\s,.:!-]+", "", cleaned, flags=re.IGNORECASE).strip()
    return stripped2 if stripped2 != cleaned and len(stripped2) >= 2 else cleaned


class TchikoVoiceEngine:
    """Live hands-free STT + TTS + humanized ack engine powered by Ollama `lfm3-audio:2b`."""

    SAMPLE_RATE = 16000
    CHUNK_MS = 50
    CHUNK_BYTES = (SAMPLE_RATE * 2 * CHUNK_MS) // 1000  # 1600 bytes per 50ms frame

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
        self._stop_event = threading.Event()
        self._listen_thread: Optional[threading.Thread] = None
        self._record_proc: Optional[subprocess.Popen[bytes]] = None
        self._play_proc: Optional[subprocess.Popen[bytes]] = None
        self._play_lock = threading.Lock()
        self._speak_queue_lock = threading.Lock()
        self._is_speaking = False
        self._last_speak_end = 0.0
        self._last_narration_ts = 0.0
        self._awake_until = 0.0
        self._busy_agent = False

    # ── Config helpers ───────────────────────────────────────────────────────
    def _voice_cfg(self) -> dict:
        return self.config.data.get("voice", {})

    @property
    def model_name(self) -> str:
        return str(self._voice_cfg().get("model") or "lfm3-audio:2b")

    @property
    def voice_name(self) -> str:
        return str(self._voice_cfg().get("voice") or "female-american-english")

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def is_speaking(self) -> bool:
        return self._is_speaking

    def set_agent_busy(self, busy: bool) -> None:
        """Notify voice engine when the agent is executing a task so VAD doesn't double-trigger."""
        self._busy_agent = bool(busy)

    def _emit_state(self, state: str, detail: str = "") -> None:
        if self.on_voice_state is not None:
            try:
                self.on_voice_state(state, detail)
            except Exception:
                pass

    def _ollama_url(self) -> str:
        return ollama_base_urls()[0].rstrip("/")

    # ── Live listening lifecycle ─────────────────────────────────────────────
    def start_live(self) -> bool:
        """Start continuous live voice listening."""
        if self._active:
            return True
        if not (shutil.which("pw-record") or shutil.which("arecord")):
            self._emit_state("error", "No microphone recorder (pw-record / arecord) found")
            return False

        self._active = True
        self._stop_event.clear()
        voice_cfg = self.config.data.setdefault("voice", {})
        if not bool(voice_cfg.get("enabled", False)):
            voice_cfg["enabled"] = True
            self.config.save(notify=True)

        self._listen_thread = threading.Thread(
            target=self._listen_loop, daemon=True, name="tchiko-live-voice"
        )
        self._listen_thread.start()
        self._emit_state("listening", "Listening…")
        return True

    def stop_live(self) -> None:
        """Stop live voice listening and cancel any active playback."""
        was_active = self._active
        self._active = False
        self._stop_event.set()
        self._terminate_recorder()
        self.stop_speaking()
        if was_active:
            voice_cfg = self.config.data.setdefault("voice", {})
            if bool(voice_cfg.get("enabled", False)):
                voice_cfg["enabled"] = False
                self.config.save(notify=True)
        self._emit_state("off", "Voice off")

    def toggle_live(self) -> bool:
        """Toggle live voice mode on/off and return the new active state."""
        if self._active:
            self.stop_live()
            return False
        return self.start_live()

    def _terminate_recorder(self) -> None:
        proc = self._record_proc
        self._record_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _spawn_recorder(self) -> Optional[subprocess.Popen[bytes]]:
        if shutil.which("pw-record"):
            argv = [
                "pw-record",
                "--format", "s16",
                "--rate", str(self.SAMPLE_RATE),
                "--channels", "1",
                "-",
            ]
        elif shutil.which("arecord"):
            argv = [
                "arecord",
                "-q",
                "-f", "S16_LE",
                "-r", str(self.SAMPLE_RATE),
                "-c", "1",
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

    def _listen_loop(self) -> None:
        """Continuously stream microphone PCM, run adaptive VAD, and transcribe utterances."""
        proc = self._spawn_recorder()
        if proc is None or proc.stdout is None:
            self._active = False
            self._emit_state("error", "Could not open microphone")
            return
        self._record_proc = proc

        pre_buf: Deque[bytes] = collections.deque(maxlen=8)  # 400ms pre-speech buffer
        speech_frames: List[bytes] = []
        in_speech = False
        silence_chunks = 0
        speech_chunks = 0
        noise_floor = 260.0
        calib_count = 0

        # Post-speech silence cutoff (~1.1s) and max utterance duration (14s)
        max_silence_chunks = int(1100 / self.CHUNK_MS)
        max_speech_chunks = int(14000 / self.CHUNK_MS)
        min_speech_chunks = int(300 / self.CHUNK_MS)

        barge_chunks = 0

        try:
            while not self._stop_event.is_set() and self._active:
                chunk = proc.stdout.read(self.CHUNK_BYTES)
                if not chunk:
                    if proc.poll() is not None:
                        self._emit_state("error", "Microphone recorder exited unexpectedly")
                        break
                    time.sleep(0.02)
                    continue
                if len(chunk) < self.CHUNK_BYTES // 2:
                    time.sleep(0.02)
                    continue

                rms = compute_pcm16_rms(chunk)
                sens = float(self._voice_cfg().get("vad_sensitivity", 1.0) or 1.0)
                sens = max(0.4, min(2.5, sens))
                threshold = max(320.0 / sens, (noise_floor * 2.5) / sens)

                # While Tchiko is speaking: support optional instant barge-in if user speaks clearly
                if self._is_speaking:
                    allow_barge = bool(self._voice_cfg().get("barge_in", True))
                    if allow_barge and rms >= max(1600.0, threshold * 2.4):
                        barge_chunks += 1
                        pre_buf.append(chunk)
                        if barge_chunks >= 4:
                            self.stop_speaking()
                            barge_chunks = 0
                            in_speech = True
                            speech_frames = list(pre_buf)
                            speech_chunks = len(speech_frames)
                            silence_chunks = 0
                            self._emit_state("hearing", "Listening (interrupted)…")
                            continue
                    else:
                        barge_chunks = 0
                    continue

                if (time.monotonic() - self._last_speak_end) < 0.35:
                    pre_buf.clear()
                    speech_frames.clear()
                    in_speech = False
                    silence_chunks = 0
                    speech_chunks = 0
                    continue

                if not in_speech:
                    # Update ambient noise floor slowly while quiet
                    if calib_count < 12:
                        noise_floor = (noise_floor * calib_count + rms) / (calib_count + 1)
                        calib_count += 1
                    elif rms < threshold * 0.9:
                        noise_floor = noise_floor * 0.96 + rms * 0.04

                    pre_buf.append(chunk)
                    if rms >= threshold:
                        in_speech = True
                        speech_frames = list(pre_buf)
                        speech_chunks = 1
                        silence_chunks = 0
                        self._emit_state("hearing", "Hearing you…")
                else:
                    speech_frames.append(chunk)
                    speech_chunks += 1
                    if rms < threshold * 0.72:
                        silence_chunks += 1
                    else:
                        silence_chunks = 0

                    if silence_chunks >= max_silence_chunks or speech_chunks >= max_speech_chunks:
                        captured = b"".join(speech_frames)
                        in_speech = False
                        speech_frames = []
                        pre_buf.clear()
                        dur_chunks = speech_chunks - silence_chunks
                        speech_chunks = 0
                        silence_chunks = 0

                        if dur_chunks >= min_speech_chunks:
                            self._handle_captured_pcm(captured)
                        if self._active and not self._stop_event.is_set():
                            self._emit_state("listening", "Listening…")
        except Exception as exc:
            if self._active:
                self._emit_state("error", f"Mic stream error: {exc}")
        finally:
            self._terminate_recorder()

    def _handle_captured_pcm(self, pcm_bytes: bytes) -> None:
        self._emit_state("transcribing", "Understanding…")
        wav_bytes = pcm16_to_wav_bytes(pcm_bytes, sample_rate=self.SAMPLE_RATE, channels=1)
        raw_text = self.transcribe_wav(wav_bytes) or ""
        if not raw_text.strip():
            return

        # Wake-word gate (if enabled): require "Hey Tchiko" / "Tchiko" unless within 15s follow-up window
        wake_only = bool(self._voice_cfg().get("wake_word_only", False))
        now = time.monotonic()
        if wake_only and not has_wake_word(raw_text) and now > self._awake_until:
            return
        self._awake_until = now + 15.0

        text = normalize_transcript(raw_text)
        if not text or len(text) < 2:
            return
        # Ignore pure punctuation / filler hallucinations
        if not re.search(r"[A-Za-z0-9\u0600-\u06FF]", text):
            return
        if self.on_transcript is not None:
            try:
                self.on_transcript(text)
            except Exception:
                pass

    # ── Ollama STT & TTS ─────────────────────────────────────────────────────
    def transcribe_wav(self, wav_bytes: bytes, timeout: int = 45) -> Optional[str]:
        """Transcribe WAV audio bytes using Ollama `/v1/audio/transcriptions` (`lfm3-audio:2b`)."""
        boundary = "----TchikoVoiceBoundary918273"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="model"\r\n\r\n'
            f"{self.model_name}\r\n"
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="utterance.wav"\r\n'
            f"Content-Type: audio/wav\r\n\r\n"
        ).encode("utf-8") + wav_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

        url = f"{self._ollama_url()}/v1/audio/transcriptions"
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                return str(data.get("text") or "").strip() or None
        except Exception:
            return None

    def synthesize_wav(self, text: str, timeout: int = 45) -> Optional[bytes]:
        """Synthesize natural speech WAV bytes via Ollama `/v1/audio/speech` (`lfm3-audio:2b`)."""
        clean = prepare_speech_text(text)
        if not clean:
            return None
        url = f"{self._ollama_url()}/v1/audio/speech"
        payload = {
            "model": self.model_name,
            "input": clean,
            "voice": self.voice_name,
            "response_format": "wav",
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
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

    def stop_speaking(self) -> None:
        """Immediately stop any in-progress TTS audio playback."""
        with self._play_lock:
            proc = self._play_proc
            self._play_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._is_speaking = False

    def speak(self, text: str, blocking: bool = False) -> None:
        """Speak `text` aloud using `lfm3-audio:2b` TTS (with `spd-say` fallback)."""
        clean = prepare_speech_text(text)
        if not clean:
            return

        def _worker() -> None:
            with self._speak_queue_lock:
                self._is_speaking = True
                self._emit_state("speaking", "Speaking…")
                try:
                    wav = self.synthesize_wav(clean)
                    if wav:
                        self.play_wav_bytes(wav)
                    elif shutil.which("spd-say"):
                        subprocess.run(["spd-say", "-w", clean], timeout=20, check=False)
                finally:
                    self._is_speaking = False
                    self._last_speak_end = time.monotonic()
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

    def _quick_llm_humanize(self, system_prompt: str, user_text: str, timeout: int = 8) -> Optional[str]:
        """Ask `lfm3-audio:2b` for a super-fast 1-sentence humanized spoken line."""
        url = f"{self._ollama_url()}/api/chat"
        payload = {
            "model": self.model_name,
            "stream": False,
            "keep_alive": "15m",
            "options": {"num_predict": 48, "temperature": 0.6},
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
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                out = str((data.get("message") or {}).get("content") or "").strip()
                out = prepare_speech_text(out, max_chars=200)
                return out or None
        except Exception:
            return None

    def generate_start_ack(self, user_prompt: str) -> str:
        """Generate a warm, chatty, humanized start acknowledgement before kicking off a task."""
        clean_prompt = user_prompt.strip()
        llm_line = self._quick_llm_humanize(
            (
                "You are Tchiko, a warm, chatty, enthusiastic Linux desktop companion and sysadmin buddy. "
                "The user just asked you to do something by voice. Reply with 1 lively, friendly, natural spoken sentence "
                "(10 to 20 words) confirming you're jumping on it right now and will keep them posted. "
                "Sound genuinely human and conversational. No markdown, no emojis."
            ),
            f"User command: {clean_prompt}",
            timeout=6,
        )
        if llm_line:
            return llm_line

        m = re.search(
            r"\b(install|update|fix|check|diagnose|create|open|restart|remove)\s+([A-Za-z0-9._ -]{2,32})",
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
                "restart": "restarting",
                "remove": "removing",
            }.get(verb, f"{verb}ing")
            return f"Sure thing! I'm {ing} {obj} for you right now, I'll keep you posted as I go."
        return "You got it! Jumping on that right now, give me just a moment."

    def narrate_action(self, tool_name: str, tool_args: str = "", min_interval_sec: float = 4.2) -> Optional[str]:
        """Produce a short, natural spoken brief describing an in-progress action/tool call.

        Rate-limited so rapid tool bursts stay conversational instead of queueing a backlog.
        Returns the spoken line if narration was triggered, or None if skipped.
        """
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
                return f"Installing {pkg} right now, hang tight while it downloads and sets up."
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
            return f"Running the package manager to {act} {pkg}." if pkg else f"Checking system packages now."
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
        return f"Working on {t.replace('_', ' ')} right now."

    def generate_done_summary(self, user_prompt: str, full_reply: str) -> str:
        """Distill a completed agent reply into a warm, chatty spoken update."""
        clean_reply = prepare_speech_text(full_reply, max_chars=600)
        if not clean_reply:
            return "All done! Let me know what you'd like to tackle next."
        if len(clean_reply) <= 170 and "\n" not in full_reply.strip():
            return clean_reply

        llm_line = self._quick_llm_humanize(
            (
                "You are Tchiko, a warm, chatty, friendly Linux desktop companion speaking out loud to the user. "
                "Give a natural, conversational 1 to 2 sentence spoken wrap-up (under 36 words) explaining what "
                "happened, whether it succeeded or hit a snag, and any helpful next step. "
                "No markdown, no code blocks, no emojis."
            ),
            f"Task: {user_prompt[:140]}\nResult: {clean_reply[:520]}",
            timeout=8,
        )
        if llm_line:
            return llm_line
        return prepare_speech_text(clean_reply, max_chars=200)
