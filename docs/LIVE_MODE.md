# Live Mode upgrade stack

Live Mode no longer defaults to Ollama `lfm3-audio:2b`. The default path is the
Skydive-style stack described in the upgrade specification:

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

The Chat page includes a **Live Mode** monitor under the conversation. It
lists each requirement Live Mode actually uses — microphone recorder,
playback, VAD, speech-to-text, TTS, clone sample, screen stream, vision
ring, vision model, verifier, and desktop input — and marks a row **Down**
when that check fails. A row stays **Down** when the matching server,
recorder, or configured input backend is not actually available. The log
under the chips is the real step stream from Live Mode (voice state,
partial and final transcripts, screen stream, desktop narration, and Live
Mode logger messages), updated as the steps happen.

## Start the local servers

On a machine with an NVIDIA GPU and the model weights available:

```bash
./scripts/serve_live_stack.sh stt
./scripts/serve_live_stack.sh tts
./scripts/serve_live_stack.sh vlm
./scripts/serve_live_stack.sh verify
```

Parakeet can also be served by Speaches (`voice.speaches_url` or
`TCHIKO_SPEACHES_URL`) or a local sherpa-onnx directory
(`voice.sherpa_model_dir` or `TCHIKO_SHERPA_MODEL_DIR`). Those paths never
download weights.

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

Ollama `lfm3-audio:2b` remains selectable as **Legacy Ollama** in Settings.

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

See the upgrade specification for 8–12 GB / 24 GB / 32 GB+ VRAM tiers.
Non-GPU requirements: Ubuntu 22.04–25.10, `xdotool` (X11) or `ydotool` +
`/dev/uinput` (Wayland), NVMe for model load and SQLite, and a headset mic
with echo cancellation so speaker playback does not trip Silero barge-in.
