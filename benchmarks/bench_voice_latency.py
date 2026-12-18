"""End-to-end latency benchmark for Tchiko's Live Voice pipeline (`lfm3-audio:2b`).

Measures:
1. Streaming PCM TTS Time-to-First-Audio (TTFA) vs legacy buffered WAV synthesis
2. STT transcription latency (with silence trimming)
3. Streaming casual conversational reply TTFT & total time
4. End-to-end voice turn (STT -> casual chat stream -> first PCM TTS chunk)
5. Instant barge-in abort latency (`stop_speaking()`)
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tchiko.config_manager import ConfigManager
from tchiko.voice_engine import (
    TchikoVoiceEngine,
    normalize_transcript,
    pcm16_to_wav_bytes,
    trim_pcm16_silence,
)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        cfg = ConfigManager(config_path=Path(tmp) / "settings.json")
        ve = TchikoVoiceEngine(cfg)

        sample_sentence = (
            "Sure thing! I opened Firefox and loaded Facebook for you. "
            "Let me know if you want me to check anything else on your desktop."
        )

        # 1. Legacy buffered WAV TTS
        t0 = time.perf_counter()
        wav = ve.synthesize_wav(sample_sentence)
        t_wav_ms = (time.perf_counter() - t0) * 1000.0
        if not wav:
            print("ERROR: Ollama lfm3-audio:2b not reachable for benchmark.")
            return 1

        # 2. Streaming raw 24kHz PCM TTS (Time-to-First-Audio)
        t0 = time.perf_counter()
        ttfa_ms = None
        pcm_total = 0
        for chunk in ve.stream_pcm_chunks(sample_sentence):
            if ttfa_ms is None:
                ttfa_ms = (time.perf_counter() - t0) * 1000.0
            pcm_total += len(chunk)
        t_pcm_total_ms = (time.perf_counter() - t0) * 1000.0

        # 3. STT latency on a spoken command WAV
        cmd_wav = ve.synthesize_wav("Hey Tchiko, open Firefox and navigate to Facebook.")
        assert cmd_wav is not None
        t0 = time.perf_counter()
        raw_transcript = ve.transcribe_wav(cmd_wav) or ""
        t_stt_ms = (time.perf_counter() - t0) * 1000.0
        clean_transcript = normalize_transcript(raw_transcript)

        # 4. Streaming casual chat TTFT & total
        t0 = time.perf_counter()
        chat_ttft_ms = None
        tokens: list[str] = []

        def _on_tok(tok: str) -> None:
            nonlocal chat_ttft_ms
            if chat_ttft_ms is None:
                chat_ttft_ms = (time.perf_counter() - t0) * 1000.0
            tokens.append(tok)

        reply = ve.stream_casual_reply("Hey, how are you doing today?", on_token=_on_tok) or ""
        t_chat_total_ms = (time.perf_counter() - t0) * 1000.0

        # 5. End-to-end live turn: STT -> Casual Chat -> First Streaming PCM Audio Byte
        hi_wav = ve.synthesize_wav("Hey Tchiko, how's it going?")
        assert hi_wav is not None
        t_e2e_start = time.perf_counter()
        hi_txt = normalize_transcript(ve.transcribe_wav(hi_wav) or "")
        e2e_reply = ve.stream_casual_reply(hi_txt or "how is it going", on_token=lambda _t: None) or "Doing great!"
        e2e_ttfa_ms = None
        for _chunk in ve.stream_pcm_chunks(e2e_reply):
            e2e_ttfa_ms = (time.perf_counter() - t_e2e_start) * 1000.0
            break

        # 6. Instant barge-in abort latency
        t0 = time.perf_counter()
        ve.stop_speaking()
        t_abort_ms = (time.perf_counter() - t0) * 1000.0

        print("=== Tchiko Live Voice Latency Benchmark (lfm3-audio:2b) ===")
        print(f"1. Legacy buffered WAV TTS total:      {t_wav_ms:6.1f} ms  ({len(wav):,} bytes)")
        print(f"2. Streaming PCM TTS TTFA:             {ttfa_ms or 0:6.1f} ms  (total {t_pcm_total_ms:.1f} ms, {pcm_total:,} bytes)")
        print(f"   -> Speedup to first spoken audio:   {t_wav_ms / max(1.0, ttfa_ms or 1.0):5.1f}x faster!")
        print(f"3. STT transcription latency:          {t_stt_ms:6.1f} ms  ({raw_transcript!r} -> {clean_transcript!r})")
        print(f"4. Casual chat stream TTFT / total:    {chat_ttft_ms or 0:6.1f} ms / {t_chat_total_ms:.1f} ms  ({reply!r})")
        print(f"5. Full E2E (STT -> Chat -> 1st PCM):  {e2e_ttfa_ms or 0:6.1f} ms  ({hi_txt!r} -> {e2e_reply!r})")
        print(f"6. Instant barge-in abort:             {t_abort_ms:6.2f} ms")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
