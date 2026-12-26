# 03 — Live Mode, Voice Pipeline & Desktop Vision Control

## 1. Live Voice, Early-Start & TTS Pipeline

Covers [`tchiko/voice_engine.py`](../../tchiko/voice_engine.py), [`tchiko/silero_vad.py`](../../tchiko/silero_vad.py), [`tchiko/streaming_stt.py`](../../tchiko/streaming_stt.py), [`tchiko/early_start.py`](../../tchiko/early_start.py), [`tchiko/gemini_speech.py`](../../tchiko/gemini_speech.py), and [`tchiko/tts_runtime.py`](../../tchiko/tts_runtime.py).

```mermaid
flowchart LR
    Mic["Microphone<br/>16 kHz mono PCM<br/>pw-record / arecord"] --> VAD["SileroVAD + 400 ms pre-buffer<br/>(energy fallback if ONNX missing)<br/>+ BargeInDetector"]
    VAD -->|"speech onset"| Timer["SpeechToActionTimer<br/>(live_action_timer.py)"]
    VAD -->|"barge-in during TTS"| Interrupt["Stop _PersistentPCMPlayer<br/>+ send live_tts_stop"]

    VAD -->|"partial windows"| STT["STT Runtime Selection<br/>1. Gemini Speech (if flag+key)<br/>2. vLLM :8002 (granite-speech / parakeet /<br/>Qwen3-ASR / Voxtral)<br/>3. Speaches / sherpa-onnx<br/>4. Legacy Ollama (lfm3-audio:2b)"]

    STT -->|"mid-utterance partials"| Early{"EarlyStartController<br/>2 agreeing partials &<br/>non-destructive?"}
    Early -->|"instant / smart launch"| PreFire["Speculative launch<br/>(tracked PID, cancellable<br/>if later partial corrects)"]

    STT -->|"final transcript"| Coal["UtteranceTurnCoalescer<br/>(skips grace on complete<br/>actionable transcripts;<br/>waits on fragments)"]
    Coal --> Wake{"wake_word_only?"}
    Wake -->|"missing 'Hey Tchiko'"| Drop(["Ignore utterance"])
    Wake -->|"ok"| Match{"Instant desktop action or<br/>smart app/URL match?"}

    Match -->|"Yes"| FastPath["DesktopVisionAgent.run_goal()<br/>(honors KillSwitch &<br/>VerbalConfirmGate)"]
    Match -->|"No"| NocaGate{"NOCA enabled &<br/>ready & unmatched?"}
    NocaGate -->|"start ok"| NocaRun["noca task start<br/>(noca_live.py)"]
    NocaGate -->|"disabled / start fail"| EnginePath["TchikoAgentEngine<br/>or Antigravity path"]

    FastPath --> TTS
    NocaRun --> TTS
    EnginePath --> TTS

    TTS["TTS Selection<br/>1. Gemini TTS (if flag+key)<br/>2. CosyVoice3 :8003 (clone sample)<br/>3. Kokoro / phonon (short acks)<br/>4. Alternatives: OmniVoice / ZONOS3 / Qwen3-TTS"] --> Player["_PersistentPCMPlayer<br/>sentence-by-sentence playback<br/>or RC live_tts_chunk"]
```

## 2. Visual OS Control, Grounding & Verification Loop

Covers [`tchiko/live_upgrade.py`](../../tchiko/live_upgrade.py), [`tchiko/screen_stream.py`](../../tchiko/screen_stream.py), [`tchiko/vision_ring.py`](../../tchiko/vision_ring.py), [`tchiko/ui_grounding.py`](../../tchiko/ui_grounding.py), [`tchiko/vlm_runtime.py`](../../tchiko/vlm_runtime.py), [`tchiko/live_guardrails.py`](../../tchiko/live_guardrails.py), [`tchiko/desktop_agent.py`](../../tchiko/desktop_agent.py), and [`tchiko/live_verify.py`](../../tchiko/live_verify.py).

```mermaid
flowchart TD
    Goal(["Desktop Goal / Voice Command"]) --> Router["LiveRouter.route(intent, app_context)<br/>(tchiko/live_router.py)"]
    Router --> Guard{"live_guardrails.py<br/>KillSwitch engaged?"}
    Guard -->|"Yes"| Abort(["Abort immediately"])
    Guard -->|"No"| Confirm{"is_destructive_intent()?"}
    Confirm -->|"Yes & unconfirmed"| AskVerbal["VerbalConfirmGate<br/>Wait for verbal yes/no"]
    AskVerbal -->|"Denied / timeout"| Abort
    AskVerbal -->|"Confirmed"| Capture
    Confirm -->|"No"| Capture

    Capture["Screen Capture<br/>LiveScreenStream (PipeWire ScreenCast)<br/>or mss / grim / portal PNG"] --> Ring["DiffGatedRingBuffer (2–5 FPS)<br/>perceptual_hash + pixel_diff_ratio"]

    Ring --> Tier{"Selected Tier"}
    Tier -->|"Tier 1: cached_macro"| FastExec["Cached hotkey / CLI /<br/>xdotool macro"]
    Tier -->|"Tier 2: guided_vlm"| Ground["AT-SPI2 DesktopUITree<br/>+ vlm_runtime.ground_action()<br/>(LFM2.5-VL-3B :8004 + DSpark;<br/>Qwen2.5-VL fallback)"]
    Tier -->|"Tier 3: full_exploration"| Explore["Multi-step VLM / MCP loop<br/>(max desktop_control.max_steps)"]

    Ground --> Schema["action_schema.parse_action()<br/>Validate JSON & map [0,1]/0..1000 -> px"]
    Explore --> Schema
    Schema --> Overlay["VirtualRedCursor reticle<br/>(optional overlay)"]
    Overlay --> Exec["DesktopInputController<br/>uinput -> ydotool -> wtype -> xdotool"]
    FastExec --> Verify

    Exec --> Verify["live_verify.verify_outcome()<br/>visual_diff_signal (pHash)<br/>+ optional SmolVLM2 :8005 / moondream2<br/>+ CorrectionWindow (barge-in)"]
    Verify --> Record["LiveTelemetryStore.record()<br/>(config/live_telemetry.sqlite)<br/>+ SemanticMemory (live_semantic.sqlite)"]
    Record --> Reflect["IdleReflectionScheduler<br/>(idle 45s / interval 300s)<br/>-> live_reflection_rules.json<br/>-> live_lora_export.jsonl (>=500 verified)"]
```

## 3. 3-Tier Adaptive Routing State Machine (`tchiko/live_router.py`)

Rolling window = `10` most recent outcomes (`ROLLING_WINDOW = 10`).

```mermaid
stateDiagram-v2
    [*] --> Tier3: New intent (runs == 0)

    Tier3 --> Tier2: rolling_success_rate >= 0.50
    Tier2 --> Tier3: rolling_success_rate < 0.50
    Tier2 --> Tier1: runs >= 5 AND rate >= 0.90 AND not ui_changed
    Tier1 --> Tier2: 2 consecutive fails OR ui_changed (rate >= 0.50)
    Tier1 --> Tier3: rate < 0.50

    note right of Tier1
      strategy: cached_macro
      Cached hotkey / CLI / macro
    end note
    note right of Tier2
      strategy: guided_vlm
      AT-SPI + LFM2.5-VL grounding
    end note
    note right of Tier3
      strategy: full_exploration
      Full VLM / agent exploration
    end note
```

## 4. Direct Host Desktop MCP Server (`tchiko/desktop_mcp.py`)

Exposes 13 host desktop control tools via FastMCP over `streamable-http` (default `127.0.0.1:8765`) or `stdio`.

```mermaid
flowchart LR
    Client["MCPDesktopClient /<br/>External MCP Agent"] <-->|"stdio or<br/>streamable-http"| Server["FastMCP Server<br/>'tchiko-ubuntu-desktop'"]

    subgraph Inspect["Inspection & Accessibility"]
        T1["desktop_status()"]
        T2["screenshot(max_width, quality)"]
        T3["get_ui_tree(max_elements)"]
        T4["invoke_ui_element(element_id)"]
    end

    subgraph Pointer["Pointer Actions"]
        T5["move_cursor(x, y)"]
        T6["left_click(x, y)"]
        T7["double_click(x, y)"]
        T8["right_click(x, y)"]
        T9["drag_and_drop(start_x, start_y, end_x, end_y)"]
        T10["scroll(scroll_y, x?, y?)"]
    end

    subgraph Keyboard["Keyboard & Launch"]
        T11["type_text(text, press_enter)"]
        T12["press_hotkey(keys)"]
        T13["launch_app_or_url(command)"]
    end

    Server --> Inspect
    Server --> Pointer
    Server --> Keyboard

    Inspect --> AT["AT-SPI2 DesktopUITree +<br/>capture_silent_jpeg / portal"]
    Pointer --> Input["DesktopInputController<br/>(uinput/ydotool/wtype/xdotool)"]
    Keyboard --> Input
```

## 5. Optional NOCA & Gemini Speech Decision Flow (`noca_live.py`, `gemini_speech.py`)

```mermaid
flowchart TD
    Q(["Unmatched Live Mode Command"]) --> Flag{"command_path == 'noca'<br/>or TCHIKO_LIVE_NOCA=1?"}
    Flag -->|"No"| DefaultPath["Current Agent / Antigravity Path"]
    Flag -->|"Yes"| Probe["probe_noca_runtime()<br/>(binary, gateway, sandbox)"]
    Probe -->|"Not ready"| DefaultPath
    Probe -->|"Ready"| Start["noca task start SANDBOX<br/>--task-id ID --query TEXT"]
    Start -->|"Start failed"| Fallback["handled=False -> Fallback to Default Path"]
    Start -->|"Start succeeded"| Poll{"Poll status / result<br/>(timeout default 120s)"}

    Poll -->|"Superseded by new turn<br/>or stop-control"| Cancel["Stop NOCA task<br/>handled=True (no replay)"]
    Poll -->|"awaiting_feedback"| StopSlot["Stop task & release sandbox<br/>handled=True (no replay)"]
    Poll -->|"Completed / error / timeout"| KeepHandled["Return NocaTaskOutcome<br/>handled=True (do not re-run)"]
```

## 6. Live Mode Monitor Requirement Probes (`tchiko/live_monitor.py`)

```mermaid
flowchart LR
    Probe["probe_live_requirements()"] --> R1["Microphone (pw-record / arecord)"]
    Probe --> R2["Playback (pw-play / aplay)"]
    Probe --> R3["VAD (Silero ONNX / energy fallback)"]
    Probe --> R4["Speech-to-text (:8002 / Speaches / sherpa / Gemini)"]
    Probe --> R5["Voice TTS (:8003 / Kokoro / Gemini)"]
    Probe --> R6["Clone sample (config/voice_sample.wav)"]
    Probe --> R7["Screen stream (PipeWire ScreenCast)"]
    Probe --> R8["Vision ring (mss / DiffGatedRingBuffer)"]
    Probe --> R9["Vision model (:8004 LFM2.5-VL / Qwen2.5-VL)"]
    Probe --> R10["Verifier (:8005 SmolVLM2 / moondream2)"]
    Probe --> R11["Desktop input (uinput / ydotool / wtype / xdotool)"]
    Probe -.->|"legacy backend"| R12["Ollama (:11434)"]

    R1 & R2 & R3 & R4 & R5 & R6 & R7 & R8 & R9 & R10 & R11 & R12 --> States["Status Badge:<br/>Up | Down | Idle | Fallback"]
    States --> UI["Chat Window Live Monitor<br/>+ LiveModeLog step stream"]
```
