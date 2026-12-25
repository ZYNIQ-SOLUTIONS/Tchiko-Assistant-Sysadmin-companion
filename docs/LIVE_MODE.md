# Live Mode

Live Mode is the hands-free path for voice, live screen capture, and desktop
control. Enable it from Settings, the Chat microphone button, the companion
dock, the right-click menu, or the system tray. On Tchiko RC, open the Live
tab for hold-to-talk, the screen stream, and the Host Live toggle.

The default path is the upgrade stack below. Ollama `lfm3-audio:2b` remains
selectable as **Legacy Ollama** in Settings.

1. **Voice** — vLLM `/v1/audio/transcriptions` or `/v1/realtime` with prefix
   caching; `ibm-granite/granite-speech-5.0-470m-turboctc` (English) or
   `nvidia/parakeet-tdt-0.6b-v3` (multilingual, vLLM or Speaches /
   sherpa-onnx when `voice.speaches_url` or `voice.sherpa_model_dir` is set); streaming alternatives
   `Qwen/Qwen3-ASR-1.7B` and `mistralai/Voxtral-Mini-4B-Realtime`; Silero VAD
   for turn detection and barge-in; CosyVoice3 clone TTS with OmniVoice,
   ZONOS3-Mini, and Qwen3-TTS alternatives; Kokoro / phonon for short acks;
   sentence-by-sentence playback; spoken acknowledgements while Antigravity
   tasks run.
2. **Visual OS control** — 2–5 FPS `mss` ring buffer with perceptual-hash /
   pixel-diff gating; mid-utterance partial STT so early-start can fire
   before Silero end-of-turn; early-start for matcher-hit reversible launches
   and instant desktop actions after two agreeing partials; GTK
   overlay reticle; `LiquidAI/LFM2.5-VL-3B` + `LFM2.5-VL-DSpark` grounding
   with Qwen2.5-VL fallback; SmolVLM2 / moondream verification; optional
   single-model `LFM3-Omni-2B` / WorldSeek-Omni path; xdotool / ydotool /
   pyautogui executor; strict JSON action schema with normalized coordinates;
   optional Playwright / AT-SPI shortcuts; kill-switch and verbal confirmation
   before destructive actions.
3. **Self-improvement** — SQLite telemetry, visual + barge-in verification,
   3-tier router, rolling window with Tier 1 demotion after two consecutive
   failures, local semantic memory, idle reflection, and JSONL export after
   500–1000 verified tuples.

## Chat window monitor

The Chat page includes a **Live Mode** monitor under the conversation
(`tchiko/live_monitor.py`). It lists each requirement Live Mode actually
uses and marks a row **Up**, **Down**, **Idle**, or **Fallback**:

- Microphone
- Playback
- VAD
- Speech-to-text
- Voice TTS
- Clone sample
- Screen stream
- Vision ring
- Vision model
- Verifier
- Desktop input

When the voice backend is legacy Ollama, an Ollama row is inserted as well.
A row stays **Down** when the matching server, recorder, or configured
input backend is not actually available. The log under the chips is the
real step stream from Live Mode (voice state, partial and final
transcripts, screen stream, desktop narration, and Live Mode logger
messages), updated as the steps happen.

## Start the local servers

On a machine with an NVIDIA GPU and vLLM, start each server in its own
terminal. The serve script stays in the foreground:

```bash
./scripts/serve_live_stack.sh stt      # granite-speech on :8002
./scripts/serve_live_stack.sh tts      # CosyVoice3 on :8003
./scripts/serve_live_stack.sh vlm      # LFM2.5-VL-3B on :8004
./scripts/serve_live_stack.sh verify   # SmolVLM2 on :8005
```

Default ports come from `tchiko/live_models.py`: STT `8002`, TTS `8003`,
VLM `8004`, verifier `8005`. `./run_tchiko.sh` starts those four servers
only when vLLM and an NVIDIA GPU are present and the matching Hugging Face
weights are already cached. The launcher does not download weights.
`./scripts/serve_live_stack.sh` calls `vllm serve` and can download an
uncached model. The serve script binds `LIVE_HOST` (default `127.0.0.1`).
Set `LIVE_HOST=0.0.0.0` only when you intend to expose the servers beyond
loopback. Missing servers are reported and Tchiko still starts.

Parakeet can also be served by Speaches (`voice.speaches_url` or
`TCHIKO_SPEACHES_URL`) or a local sherpa-onnx directory
(`voice.sherpa_model_dir` or `TCHIKO_SHERPA_MODEL_DIR`). Those paths never
download weights.

An optional MiniCPM-o path is available through
`./scripts/serve_vllm_minicpm.sh` (`4.5` on port 8099, `4.5-duplex`, or
`2.6` on port 8001). That script uses `vllm`, `vllm-omni`, and `python3`
from `PATH` unless `VLLM_BIN`, `VLLM_OMNI_BIN`, or `VLLM_PY` is set, and
it binds `LIVE_HOST` (default `127.0.0.1`).

Place a clean 10–30 s WAV of the target voice at `config/voice_sample.wav`
(or set `TCHIKO_VOICE_SAMPLE`). Use only a voice you own, or a recording whose
speaker has given consent to clone. CosyVoice3 weights are Apache-2.0; that
license does not grant rights to someone else's voice. Optional Silero ONNX
weights can live at `models/silero_vad.onnx` or `TCHIKO_SILERO_ONNX`.

`LiquidAI/LFM2.5-VL-3B-DSpark` is published under the LFM Open License v1.0.
Commercial use by an organization whose annual revenue is $10 million or more
needs a separate license from Liquid AI. Check the model card `LICENSE` before
serving the drafter.

Live-mode outcome telemetry is stored in `config/live_telemetry.sqlite`. Set
`live_mode.telemetry` to `false` to stop recording. Verification still sees the
original voice intent. Stored and later-read intents, action text, and semantic
memory go through secret redaction, including standalone JWTs. Screenshots are
used for verification in memory and are not written into the telemetry table.
The table has no automatic retention window.

## Optional NOCA experiment

Unmatched Live Mode tasks can be handed to NVIDIA NOCA when Settings →
Live Mode command path is **NVIDIA NOCA**, or when `TCHIKO_LIVE_NOCA=1`,
and a linked sandbox is configured. The default path is unchanged when
that choice is **Current matcher and agent**. Speech path **Gemini STT and
TTS** (or `TCHIKO_LIVE_GEMINI_SPEECH=1`) tries Gemini before the local
voice servers when a Gemini API key is in the environment or the Environment window. NOCA
itself does not provide STT or TTS. See [`NOCA_LIVE_MODE.md`](NOCA_LIVE_MODE.md).

## Fast path for matched voice commands

When Live Mode is on, a finished transcript that already matches
`try_instant_desktop_action` or `try_smart_app_or_url_launch` goes straight to
`DesktopVisionAgent.run_goal`. That path still honors the kill switch,
desktop-automation permission, and verbal confirmation. Unmatched tasks stay
on the Antigravity / engine path. Complete actionable transcripts skip the
650 ms coalescer grace; fragments that end with words such as `and`, `to`, or
`open` still wait. Early-start uses the same matchers, requires two agreeing
partials, and can stop a tracked launch if a later partial corrects it.

A speech-to-action timer records onset, end of speech, and the first process
launch or input event, with stage splits for silence, STT, coalescing,
classify, planner, and `run_goal`. The existing `run_goal` `latency_ms` field
is not speech-to-action time.

## Latency numbers

The specification lists target RTX latencies (time to first action, Firefox
example, click throughput, macro timing). Those figures are **targets**, not
measurements from this repository. Measure them on the local RTX GPU after
the servers above are running; do not treat them as verified results until
that benchmark has been run. Speech-to-first-action for phrases such as
`open Firefox`, `scroll down`, and a named on-screen click still needs that
local run, including cold and warm passes and whether early-start fired.

## Hardware

The default stack expects an NVIDIA GPU with enough VRAM to serve the STT,
TTS, VLM, and verifier models you actually start. This repository does not
publish measured VRAM numbers.

Non-GPU requirements: Ubuntu 22.04–25.10, `xdotool` (X11) or `ydotool` +
`/dev/uinput` (Wayland), storage for model load and SQLite, and a headset
mic with echo cancellation so speaker playback does not trip Silero barge-in.
