"""Silero VAD turn detection and barge-in, with a deterministic fallback.

When the Silero ONNX weights and ``onnxruntime`` are present, speech
probability comes from the real model. Otherwise a client-side energy
detector keeps live mode working and tests injectable.
"""

from __future__ import annotations

import logging
import math
import struct
from pathlib import Path
from typing import Callable, List, Optional, Sequence

import config

_log = logging.getLogger("tchiko.silero_vad")

from .config_manager import PROJECT_ROOT

SILERO_SAMPLE_RATE = 16000
SILERO_WINDOW = 512  # 32 ms at 16 kHz
DEFAULT_ONNX_CANDIDATES = (
    PROJECT_ROOT / "models" / "silero_vad.onnx",
    Path.home() / ".cache" / "tchiko" / "silero_vad.onnx",
    Path("/usr/share/tchiko/silero_vad.onnx"),
)


def _pcm16_to_floats(pcm: bytes) -> List[float]:
    n = len(pcm) // 2
    if n <= 0:
        return []
    samples = struct.unpack(f"<{n}h", pcm[: n * 2])
    return [s / 32768.0 for s in samples]


def energy_speech_prob(pcm: bytes, threshold_rms: float = 500.0) -> float:
    """Fallback speech probability in ``0..1`` from RMS energy."""
    n = len(pcm) // 2
    if n <= 0:
        return 0.0
    samples = struct.unpack(f"<{n}h", pcm[: n * 2])
    mean_sq = sum(s * s for s in samples) / n
    rms = math.sqrt(mean_sq)
    if rms <= 1.0:
        return 0.0
    return max(0.0, min(1.0, rms / max(threshold_rms * 3.0, 1.0)))


class SileroVAD:
    """Streaming Silero VAD with barge-in and end-of-turn helpers."""

    def __init__(
        self,
        sample_rate: int = SILERO_SAMPLE_RATE,
        speech_threshold: float = 0.5,
        barge_threshold: float = 0.62,
        min_silence_ms: int = 400,
        scorer: Optional[Callable[[bytes], float]] = None,
        onnx_path: Optional[Path] = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.speech_threshold = float(speech_threshold)
        self.barge_threshold = float(barge_threshold)
        self.min_silence_ms = int(min_silence_ms)
        self._scorer = scorer
        self._session = None
        self._state = None
        self.backend = "energy"
        if scorer is None:
            self._try_load_onnx(onnx_path)

    def _try_load_onnx(self, onnx_path: Optional[Path]) -> None:
        path = onnx_path
        if path is None:
            env = (config.get_env("TCHIKO_SILERO_ONNX", "") or "").strip()
            if env:
                path = Path(env)
            else:
                for cand in DEFAULT_ONNX_CANDIDATES:
                    if cand.is_file():
                        path = cand
                        break
        if path is None or not Path(path).is_file():
            return
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]

            self._session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
            self.backend = "silero-onnx"
        except Exception:
            self._session = None
            self.backend = "energy"

    def speech_prob(self, pcm: bytes) -> float:
        """Return speech probability for one PCM16 mono frame."""
        if self._scorer is not None:
            return max(0.0, min(1.0, float(self._scorer(pcm))))
        if self._session is not None:
            try:
                return self._infer_onnx(pcm)
            except Exception:
                _log.debug("Silero ONNX inference failed; using energy fallback", exc_info=True)
        return energy_speech_prob(pcm)

    def _infer_onnx(self, pcm: bytes) -> float:
        import numpy as np  # type: ignore[import-not-found]

        wav = np.array(_pcm16_to_floats(pcm), dtype=np.float32)
        if wav.size < SILERO_WINDOW:
            pad = np.zeros(SILERO_WINDOW, dtype=np.float32)
            pad[: wav.size] = wav
            wav = pad
        else:
            wav = wav[:SILERO_WINDOW]
        inputs = {"input": wav.reshape(1, -1), "sr": np.array(self.sample_rate, dtype=np.int64)}
        # Silero ONNX variants differ in input names; try the common set.
        session = self._session
        assert session is not None
        names = {i.name for i in session.get_inputs()}
        feed = {}
        if "input" in names:
            feed["input"] = inputs["input"]
        elif "x" in names:
            feed["x"] = inputs["input"]
        if "sr" in names:
            feed["sr"] = inputs["sr"]
        if "state" in names:
            state = self._state
            if state is None:
                state = np.zeros((2, 1, 128), dtype=np.float32)
            feed["state"] = state
        outs = session.run(None, feed)
        if len(outs) > 1:
            self._state = outs[1]
        prob = float(np.array(outs[0]).reshape(-1)[0])
        return max(0.0, min(1.0, prob))

    def is_speech(self, pcm: bytes, *, barge_in: bool = False) -> bool:
        thresh = self.barge_threshold if barge_in else self.speech_threshold
        return self.speech_prob(pcm) >= thresh

    def end_of_turn(self, trailing_silence_ms: float) -> bool:
        """True when client-side silence exceeds the configured pause."""
        return float(trailing_silence_ms) >= float(self.min_silence_ms)


class BargeInDetector:
    """Stop TTS as soon as the user starts speaking over playback."""

    def __init__(self, vad: SileroVAD, consecutive_frames: int = 3) -> None:
        self.vad = vad
        self.consecutive_frames = max(1, int(consecutive_frames))
        self._hits = 0

    def reset(self) -> None:
        self._hits = 0

    def observe(self, pcm: bytes, *, speaking: bool) -> bool:
        """Return True when barge-in should fire."""
        if not speaking:
            self._hits = 0
            return False
        if self.vad.is_speech(pcm, barge_in=True):
            self._hits += 1
            if self._hits >= self.consecutive_frames:
                self._hits = 0
                return True
            return False
        self._hits = 0
        return False


def frames_from_pcm(pcm: bytes, frame_bytes: int) -> List[bytes]:
    """Split a PCM buffer into fixed-size frames (drop a short tail)."""
    if frame_bytes <= 0:
        return []
    out: List[bytes] = []
    for off in range(0, len(pcm) - frame_bytes + 1, frame_bytes):
        out.append(pcm[off : off + frame_bytes])
    return out


def detect_barge_in_sequence(
    frames: Sequence[bytes],
    vad: SileroVAD,
    *,
    speaking: bool = True,
    consecutive_frames: int = 3,
) -> bool:
    """Return True if any point in ``frames`` triggers barge-in."""
    det = BargeInDetector(vad, consecutive_frames=consecutive_frames)
    for frame in frames:
        if det.observe(frame, speaking=speaking):
            return True
    return False
