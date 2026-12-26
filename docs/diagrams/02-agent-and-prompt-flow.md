# 02 — Agent Dispatch, Resilient Loop & Thread Isolation

## 1. End-to-End Prompt Dispatch (`TchikoAgentEngine._handle_prompt`)

Reflects the exact execution priority inside [`tchiko/agent_engine.py`](../../tchiko/agent_engine.py) (`_handle_prompt`, lines 575–969).

```mermaid
flowchart TD
    In(["User Prompt"]) --> StateThink["on_state_change('thinking')"]
    StateThink --> T1{"Tier 1: Slash command?<br/>_try_handle_slash_commands()"}
    T1 -->|Yes| Done(["Return & stream result"])

    T1 -->|No| T1B["Tier 1B: ConversationAnalyzer.analyze()<br/>(tchiko/conversation.py)"]
    T1B -->|casual_chat| Casual["Live casual reply (if live enabled)<br/>or deterministic warm reply"] --> Done
    T1B -->|cancel_pending| Cancel["Clear pending_task in agent_memory.json"] --> Done
    T1B -->|needs_clarification| AskCard["Persist PendingTask,<br/>emit CLARIFICATION phase + card"] --> Done
    T1B -->|anaphora_command| RunSug["Execute last_suggested_command<br/>via _run_and_report()"] --> Done
    T1B -->|clarification_reply| Merge["Merge answer with PendingTask<br/>(check slash shortcut option)"] --> T2
    T1B -->|normal| T2

    T2{"Tier 2: Contextual follow-up?<br/>_try_contextual_followup()<br/>(copy it, retry, cd, remember)"} -->|Yes| Done
    T2 -->|No| T3{"Tier 3: Deterministic Linux Action?<br/>_try_autonomous_linux_action()<br/>(IDE/System Doctor, SSH, Ports, Files)"}
    T3 -->|Yes| Done

    T3 -->|No| T3B{"Tier 3B: Plain shell command?<br/>_looks_like_direct_shell_command()"}
    T3B -->|Yes| ExecPol["_execute_command_with_policy()"] --> Done

    T3B -->|No| T3C{"Tier 3C: Live Mode active AND<br/>detect_execution_mode == 'mouse'?"}
    T3C -->|Yes| DeskRun["DesktopVisionAgent.run_goal()<br/>(companion red cursor + vision)"] --> Done

    T3C -->|No| T4A{"Tier 4A: Google Antigravity SDK<br/>installed & enabled?"}
    T4A -->|Yes| SDK["Agent(LocalAgentConfig) streaming<br/>+ AskUserStreamFilter<br/>+ TchikoResponseStreamFilter<br/>+ execute inline screen/desktop tags"] --> Done

    T4A -->|No| T4AF{"Tier 4A-Fallback:<br/>non-mouse & smart app/URL match?"}
    T4AF -->|Yes| SmartLaunch["try_smart_app_or_url_launch()<br/>via DesktopVisionAgent.run_goal()"] --> Done

    T4AF -->|No| T4B{"Tier 4B: agy CLI present &<br/>use_agy_cli_fallback?"}
    T4B -->|Yes| AgyCLI["_run_agy_cli_stream_json()<br/>NDJSON init/step_update/result"]
    AgyCLI -->|handled| Done

    AgyCLI -->|unhandled| T5
    T4B -->|No| T5["Tier 5: External LLM with Tools<br/>_try_external_llm_with_tools()<br/>(Gemini REST / vLLM / Ollama)<br/>+ ResilientAgentLoop"]
    T5 -->|replied| Done

    T5 -->|unavailable| T6{"Tier 6: First token in<br/>DIRECT_SHELL_COMMANDS?"}
    T6 -->|Yes| ExecPol2["_execute_command_with_policy()"] --> Done
    T6 -->|No| T7["Tier 7: Offline context summary<br/>& backend diagnostics fallback"] --> Alert(["on_state_change('alert')"])
```

## 2. Built-in Slash Command Groups (Tier 1)

| Group | Commands (`tchiko/agent_engine.py`) |
| --- | --- |
| Diagnostics & Host | `/doctor`, `/sysinfo`, `/procs`, `/net`, `/ports`, `/disk`, `/df`, `/gpu`, `/vram`, `/tls`, `/firewall` |
| Services & Containers | `/systemd`, `/service`, `/containers`, `/docker`, `/k8s`, `/logs`, `/pkg`, `/git`, `/files` |
| Vision & Automation | `/screen`, `/jobs`, `/tasks` |
| Memory, Brain & Learning | `/memory`, `/brain`, `/skills`, `/experiences`, `/exp`, `/exps`, `/learn` |
| Safety & Rollback | `/permissions`, `/grant-all`, `/revoke-all`, `/audit-log`, `/undo`, `/rollback` |
| Session & Help | `/new`, `/reset`, `/help` |

## 3. `ResilientAgentLoop` State Machine (`tchiko/agent_loop.py`)

Wraps multi-step LLM tool execution inside a `PLAN -> ACT -> OBSERVE -> RECOVER -> VERIFY` loop.

```mermaid
stateDiagram-v2
    [*] --> PLAN
    PLAN --> StripThink: Raw LLM output
    StripThink --> NormalizeTags: Repair malformed tags (sudo/pkexec/cmd to bash)
    NormalizeTags --> CheckAskUser: Parse tool and ask_user tags
    CheckAskUser --> PAUSED_ASK_USER: ask_user tag present
    PAUSED_ASK_USER --> [*]: Yield ClarificationRequest

    CheckAskUser --> FinalizeCheck: No tool tags emitted
    FinalizeCheck --> VERIFY: Prior mutations unverified
    FinalizeCheck --> COMPLETE: Read-only or verified

    CheckAskUser --> AntiLoopGuard: Tool action(s) extracted
    AntiLoopGuard --> ABORT_LOOP: Identical failing call repeated or step budget hit
    AntiLoopGuard --> ACT: Action permitted

    ACT --> PolicyGate: Read-only vs Mutating tool
    PolicyGate --> OBSERVE: ToolResult captured (StepRecord)

    OBSERVE --> PLAN: Tool succeeded
    OBSERVE --> ClassifyFailure: Tool failed

    ClassifyFailure --> RECOVER: FailureClassifier assigns FailureClass
    note right of ClassifyFailure
      Classes: PERMISSION_DENIED,
      COMMAND_NOT_FOUND, NOT_FOUND_OR_404,
      LOCK_OR_BUSY, NETWORK_TRANSIENT,
      TIMEOUT, SYNTAX_OR_USAGE,
      MALFORMED_TOOL_TAG, USER_DENIED,
      UNKNOWN_ERROR
    end note

    RECOVER --> PLAN: Inject recovery hint & retry (within max_loop_steps)
    RECOVER --> AutoRollback: Consecutive failures exceeded
    AutoRollback --> ABORT_LOOP: Restore snapshots if auto_rollback_on_failure=true

    VERIFY --> PLAN: Nudge agent to confirm host state
    VERIFY --> COMPLETE: Verification passes
    COMPLETE --> [*]: Emit LoopTrace (eligible for Experience distillation)
    ABORT_LOOP --> [*]: Emit LoopTrace with failure summary
```

## 4. Thread Isolation & GTK Main-Loop Safety

```mermaid
sequenceDiagram
    autonumber
    participant UI as GTK3 Main Thread<br/>(assistant_window.py / ghost_widget.py)
    participant RC as RemoteControlService<br/>(asyncio loop)
    participant Eng as TchikoAgentEngine<br/>(daemon worker thread)
    participant AsyncLoop as Worker asyncio Event Loop
    participant Host as Toolkit / LLM / agy CLI

    alt Prompt from Desktop Chat
        UI->>Eng: process_prompt_async(prompt, callbacks)
    else Prompt from Tchiko RC Browser
        RC->>Eng: process_prompt_async(prompt, RC callbacks)
    end
    Eng->>AsyncLoop: Spawn daemon thread + new asyncio loop
    AsyncLoop->>Host: Stream thoughts / tool calls / tokens

    loop Streaming events
        Host-->>AsyncLoop: thought / tool_call / token / phase
        alt Desktop listener
            AsyncLoop-->>UI: GLib.idle_add(callback, payload)
        end
        alt Remote Control listener
            AsyncLoop-->>RC: loop.call_soon_threadsafe(ws_send_encrypted)
        end
    end

    opt Mutating command in request-review mode
        AsyncLoop-->>UI: GLib.idle_add(on_approval_needed)
        AsyncLoop-->>RC: [AES-256-GCM] approval_needed(id, cmd)
        Note over AsyncLoop: Worker blocks on threading.Event until approved/denied
        UI-->>AsyncLoop: Approve / Deny callback sets Event
    end

    Host-->>AsyncLoop: Final output / error
    AsyncLoop-->>UI: GLib.idle_add(on_complete, reply)
    AsyncLoop-->>RC: [AES-256-GCM] reply_complete
    AsyncLoop-->>Eng: Persist turn to chat_sessions.db & AdaptiveBrain
```

## 5. Mid-Execution `<ask_user>` & `<tchiko_response>` Stream Filtering

```mermaid
sequenceDiagram
    participant LLM as LLM / Antigravity Stream
    participant AskF as AskUserStreamFilter<br/>(conversation.py)
    participant RespF as TchikoResponseStreamFilter<br/>(conversation.py)
    participant UI as Chat UI (Desktop & RC)
    participant TTS as Voice Engine (Optional)

    LLM->>AskF: Raw token chunks
    AskF->>AskF: Buffer potential ask_user XML tags
    AskF-->>RespF: Visible chunks (tags stripped)
    RespF->>RespF: Capture tchiko_response JSON/text summary
    RespF-->>UI: Stream clean Markdown tokens
    RespF-->>TTS: Expose concise spoken summary (last_tchiko_response)
    Note over AskF,UI: After stream ends, parse_ask_user_tag() triggers<br/>Clarification Card + PendingTask persistence
```
