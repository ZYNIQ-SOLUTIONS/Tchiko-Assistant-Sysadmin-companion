# 03 — Live Mode, Voice Pipeline & Desktop Vision Control

## 1. Live Voice, Direct-Execute Fast Path & TTS Pipeline

Covers [`tchiko/voice_engine.py`](../../tchiko/voice_engine.py), [`tchiko/silero_vad.py`](../../tchiko/silero_vad.py), [`tchiko/streaming_stt.py`](../../tchiko/streaming_stt.py), [`tchiko/model_probe_cache.py`](../../tchiko/model_probe_cache.py), [`tchiko/early_start.py`](../../tchiko/early_start.py), [`tchiko/gemini_speech.py`](../../tchiko/gemini_speech.py), [`tchiko/live_config.py`](../../tchiko/live_config.py), [`tchiko/live_mode.py`](../../tchiko/live_mode.py), [`tchiko/antigravity_runtime.py`](../../tchiko/antigravity_runtime.py), [`main.py`](../../main.py), [`tchiko/remote/service.py`](../../tchiko/remote/service.py), and [`tchiko/tts_runtime.py`](../../tchiko/tts_runtime.py).

> **Default fast path (`direct_execute=True`, `silent_actions=True`, `command_path="current"`):** Completed Live Mode transcripts bypass `classify_voice_turn`, NOCA CLI probes, `ConversationAnalyzer`, spoken acknowledgements, and follow-up narration by default so the pre-warmed Antigravity agent immediately executes the command. Briefs/follow-ups and NOCA remain opt-in (via `wants_live_brief_or_followup()` or explicit settings).

```mermaid
flowchart LR
    Mic["Microphone<br/>16 kHz mono PCM<br/>pw-record 20ms / arecord 40ms"] --> VAD["SileroVAD (ONNX 1-thread,<br/>non-spinning, preallocated buffers;<br/>energy fallback) + BargeInDetector"]
    VAD -->|"speech onset"| Timer["SpeechToActionTimer<br/>(live_action_timer.py)<br/>+ WarmAgySession prewarm"]
    VAD -->|"barge-in during TTS"| Interrupt["Stop _PersistentPCMPlayer<br/>+ send live_tts_stop"]

    VAD -->|"partial / final windows<br/>(queue up to 4)"| STT["STT Runtime Selection<br/>(pooled_urlopen / WS pool /<br/>per-endpoint probe cache 10s backoff)<br/>1. Gemini Speech (opt-in flag+key)<br/>2. vLLM :8002 (/v1/realtime WS pool<br/>or HTTP keep-alive)<br/>3. Speaches / cached sherpa-onnx<br/>4. Legacy Ollama (lfm3-audio:2b)"]

    STT -->|"480ms mid-utterance partials"| Early{"EarlyStartController<br/>2 agreeing partials &<br/>non-destructive?"}
    Early -->|"instant / smart launch"| PreFire["Speculative launch<br/>(tracked PID, cancellable<br/>if later partial corrects)"]

    STT -->|"final transcript"| Coal["UtteranceTurnCoalescer<br/>(immediate flush_now() in<br/>direct_execute mode)"]
    Coal --> Wake{"wake_word_only?"}
    Wake -->|"missing 'Hey Tchiko'"| Drop(["Ignore utterance"])
    Wake -->|"ok"| Ctrl{"Instant voice control?<br/>(mute_speech / stop_desktop /<br/>repeat_last)"}
    Ctrl -->|"Yes (<1ms)"| CtrlRun["Execute immediately<br/>(no LLM / no agent)"]
    Ctrl -->|"No"| Guard{"Guardrails<br/>(CorrectionWindow /<br/>VerbalConfirmGate / KillSwitch)"}
    Guard -->|"confirm / abort"| GuardAct["Speak confirmation or stop<br/>(always audible even in silent mode)"]
    Guard -->|"ok"| Match{"matched_live_desktop_command()<br/>(instant action / smart launch)?"}

    Match -->|"Yes"| FastPath["DesktopVisionAgent.run_goal()<br/>(VirtualRedCursor enabled)"]
    Match -->|"No"| Direct{"should_use_direct_live_fast_path()<br/>(default: direct_execute=True,<br/>command_path='current')"}

    Direct -->|"Yes (default fast path;<br/>0 classifier, 0 NOCA)"| Pool["_StandbyDispatchPool (4 threads)<br/>-> submit_live_prompt_off_gtk()<br/>-> TchikoAgentEngine(live_direct=True)"]
    Pool --> WarmAgy["WarmAgySession<br/>(agy stream-json --effort low<br/>--disable-slash-commands;<br/>slim Turn-1 brief, conv_id reused)"]
    Direct -->|"No (brief/follow-up asked or<br/>NOCA / non-direct configured)"| Optional["Optional Path:<br/>classify_voice_turn() /<br/>noca task start (noca_live.py)<br/>or full agent brief"]

    WarmAgy --> ReplyGate{"silent_actions=False OR<br/>wants_live_brief_or_followup()?"}
    Optional --> ReplyGate
    FastPath --> ReplyGate
    ReplyGate -->|"No (default)"| SilentDone(["UI bubble / RC event only<br/>(0 TTS calls)"])
    ReplyGate -->|"Yes"| TTS["TTS Selection (pooled HTTP)<br/>1. Gemini TTS (opt-in flag+key)<br/>2. CosyVoice3 :8003 (clone sample)<br/>3. Kokoro / phonon (short acks)<br/>4. Alternatives: OmniVoice / ZONOS3 / Qwen3-TTS"]
    TTS --> Player["_PersistentPCMPlayer<br/>sentence-by-sentence playback<br/>or RC live_tts_chunk"]
```

> **Startup overlap (`tchiko/live_mode.py`):** `LiveModeController._start_locked()` triggers `on_warm_agent()` right after `invalidate_model_probe_cache()`, overlapping `WarmAgySession` startup with VAD, microphone, and PipeWire `ScreenCast` initialization. Remote Control (`tchiko/remote/service.py`) mirrors the same direct fast path (`live_direct=True`, `wants_live_brief_or_followup()`, guardrails, stale `utterance_gen` / `live_tts_epoch` suppression).

## 2. Visual OS Control, Grounding & Verification Loop

Covers [`tchiko/live_upgrade.py`](../../tchiko/live_upgrade.py), [`tchiko/screen_stream.py`](../../tchiko/screen_stream.py), [`tchiko/vision_ring.py`](../../tchiko/vision_ring.py), [`tchiko/ui_grounding.py`](../../tchiko/ui_grounding.py), [`tchiko/vlm_runtime.py`](../../tchiko/vlm_runtime.py), [`tchiko/live_guardrails.py`](../../tchiko/live_guardrails.py), [`tchiko/desktop_agent.py`](../../tchiko/desktop_agent.py), [`tchiko/virtual_cursor.py`](../../tchiko/virtual_cursor.py), and [`tchiko/live_verify.py`](../../tchiko/live_verify.py).

```mermaid
flowchart TD
    Goal(["Desktop Goal / Voice Command"]) --> Router["LiveRouter.route(intent, app_context)<br/>(tchiko/live_router.py)"]
    Router --> Guard{"live_guardrails.py<br/>KillSwitch engaged?"}
    Guard -->|"Yes"| Abort(["Abort immediately"])
    Guard -->|"No"| Confirm{"is_destructive_intent()?"}
    Confirm -->|"Yes & unconfirmed"| AskVerbal["VerbalConfirmGate<br/>Wait for verbal yes/no"]
    AskVerbal -->|"Denied / timeout"| Abort
    AskVerbal -->|"Confirmed (confirmed=True)"| Capture
    Confirm -->|"No"| Capture

    Capture["Screen Capture<br/>LiveScreenStream (PipeWire ScreenCast)<br/>or mss / grim / portal PNG"] --> Ring["DiffGatedRingBuffer (2–5 FPS)<br/>perceptual_hash + pixel_diff_ratio"]

    Ring --> Tier{"Selected Tier"}
    Tier -->|"Tier 1: cached_macro"| FastExec["Cached hotkey / CLI /<br/>xdotool macro"]
    Tier -->|"Tier 2: guided_vlm"| Ground["AT-SPI2 DesktopUITree<br/>+ vlm_runtime.ground_action()<br/>(LFM2.5-VL-3B :8004 + DSpark;<br/>Qwen2.5-VL fallback)"]
    Tier -->|"Tier 3: full_exploration"| Explore["Multi-step VLM / MCP loop<br/>(max desktop_control.max_steps)"]

    Ground --> Schema["action_schema.parse_action()<br/>Validate JSON & map [0,1]/0..1000 -> px<br/>(_normalize_coord_pair for x/y & x2/y2)"]
    Explore --> Schema
    Schema --> Overlay["VirtualRedCursor overlay<br/>(active whenever Live Mode is on<br/>via should_use_virtual_red_cursor())"]
    Overlay --> Exec["DesktopInputController<br/>(preserve_system_pointer synced every call)<br/>uinput (0.0s drag hop & silent restore)<br/>-> ydotool -> wtype -> xdotool -> pyautogui"]
    FastExec --> Verify

    Exec --> Verify["live_verify.verify_outcome()<br/>visual_diff_signal (pHash)<br/>+ optional SmolVLM2 :8005 / moondream2<br/>+ CorrectionWindow (barge-in)"]
    Verify --> Record["LiveTelemetryStore.record()<br/>(config/live_telemetry.sqlite)<br/>+ SemanticMemory (live_semantic.sqlite)"]
    Record --> Reflect["IdleReflectionScheduler<br/>(idle 45s / interval 300s)<br/>-> live_reflection_rules.json<br/>-> live_lora_export.jsonl (>=500 verified)"]
```

> **Red companion cursor policy (`VirtualRedCursor`):** Whenever Live Mode is active (`should_use_virtual_red_cursor()` returns `True`, even if `desktop_control.show_virtual_cursor` defaults to `False`), Tchiko sets `preserve_system_pointer = True`, injects `[LIVE DESKTOP POINTER]` telling Antigravity to use `<desktop goal="..." />` instead of raw `xdotool`/`ydotool`/`wmctrl`/`pyautogui` CLI commands, performs `0.0s` `uinput` drag/move hops, and restores the saved pointer (zero-subprocess `uinput` restore; GDK main-thread query capped at `0.08s` with `2s` cooldown; `5s`/`10s` screen-size cache). On native Wayland, global pointer queries outside Tchiko windows may return `None`, so `VirtualRedCursor` remains the visible companion pointer.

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
    Pointer --> Input["DesktopInputController<br/>(_normalize_coord_pair,<br/>uinput/ydotool/wtype/xdotool)"]
    Keyboard --> Input
```

## 5. Optional Brief/Follow-Up, NOCA & Gemini Speech Decision Flow (`live_config.py`, `noca_live.py`, `gemini_speech.py`)

```mermaid
flowchart TD
    Q(["Unmatched Live Mode Command"]) --> Brief{"wants_live_brief_or_followup()<br/>or silent_actions == False?"}
    Brief -->|"Yes"| AllowBrief["Enable spoken brief /<br/>follow-up narration"]
    Brief -->|"No (default)"| SilentMode["Silent direct execution"]

    AllowBrief --> Flag
    SilentMode --> Flag{"command_path == 'noca'<br/>(2.0s TTL + mtime cached)<br/>or TCHIKO_LIVE_NOCA=1?"}
    Flag -->|"No (default: 'current')"| DefaultPath["WarmAgySession / Antigravity Fast Path<br/>(live_direct=True, 0 classifier, 0 NOCA probes)"]
    Flag -->|"Yes (opt-in)"| Probe["probe_noca_runtime()<br/>(60s ready / 15s missing TTL cache)"]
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

## 7. Verified Live Mode Latency Summary

Full stage-by-stage audit: [`docs/LIVE_MODE_LATENCY_AUDIT.md`](../LIVE_MODE_LATENCY_AUDIT.md) · Reproducible script: [`benchmarks/bench_live_mode_e2e.py`](../../benchmarks/bench_live_mode_e2e.py)

| Stage / Metric | Before | After | Provenance |
|---|---:|---:|---|
| Utterance coalescer flush (complete command) | `650.55 ms` | **`0.30 ms`** | Offline benchmark |
| Warm session `/v1/models` probes | `1` per turn | **`0`** (`ws_connection_reused=true`, `0` HTTP warm TCP accepts) | Offline benchmark |
| Transcript → Antigravity dispatch (`p95`) | `0.54 ms` loopback / up to `450 ms` LLM | **`0.036 ms`** (`0` classifier, `0` NOCA probes) | Offline benchmark |
| Off-GTK `_StandbyDispatchPool` return (`p95`) | Blocked GTK idle (`15–60+ ms`) | **`0.26 ms`** | Offline benchmark |
| Remote Control `live_voice_utterance` (`p95`) | Classifier + full brief | **`4.44 ms`** (`0` classifier, `0` NOCA) | Offline benchmark |
| Turn-1 context brief (`live_direct=True`) | `3,086` chars | **`861` chars** (`-72.1%`) | Offline benchmark |
| `VirtualRedCursor` action + restore (`p95`) | `15–300 ms` subprocess/GDK stalls | **`0.014 ms`** (`uinput`, `0.0s` drag hop) | Offline benchmark |
| Real host `agy 1.6.4` turn completion | `10,689.24 ms` cold | **`2,841.18 ms`** T1 / **`2,707.65 ms`** T2 (`3.95×`, `conv_id_reused=true`) | Real host `--real-agy` |
