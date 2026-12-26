# 04 — Data Models, SQLite ER Diagrams & Configuration Schemas

## 1. SQLite Databases Entity-Relationship Diagram

Derived verbatim from `CREATE TABLE` DDL statements in [`tchiko/chat_sessions.py`](../../tchiko/chat_sessions.py), [`tchiko/env_store.py`](../../tchiko/env_store.py), [`tchiko/live_telemetry.py`](../../tchiko/live_telemetry.py), and [`tchiko/semantic_memory.py`](../../tchiko/semantic_memory.py).

```mermaid
erDiagram
    SESSIONS ||--o{ MESSAGES : "has (ON DELETE CASCADE)"
    SESSIONS ||--o{ SESSION_MEMORIES : "has (ON DELETE CASCADE)"

    SESSIONS {
        TEXT id PK
        TEXT title "NOT NULL"
        REAL created_at "NOT NULL"
        REAL updated_at "NOT NULL"
        TEXT cwd "NOT NULL DEFAULT ''"
    }

    MESSAGES {
        INTEGER id PK "AUTOINCREMENT"
        TEXT session_id FK "NOT NULL"
        TEXT role "NOT NULL"
        TEXT content "NOT NULL"
        REAL ts "NOT NULL"
        INTEGER tools_count "NOT NULL DEFAULT 0"
        REAL elapsed_sec "NOT NULL DEFAULT 0.0"
    }

    SESSION_MEMORIES {
        INTEGER id PK "AUTOINCREMENT"
        TEXT session_id FK "NOT NULL"
        TEXT fact "NOT NULL"
        TEXT embedding_json "NOT NULL DEFAULT ''"
        REAL created_at "NOT NULL"
    }

    ENV_ENTRIES {
        TEXT name PK "15 typed EnvField keys"
        TEXT kind "NOT NULL (api_key | token | url)"
        INTEGER secret "NOT NULL (0 or 1)"
        TEXT payload "NOT NULL (AES-256-GCM if secret)"
        REAL updated_at "NOT NULL"
    }

    LIVE_OUTCOMES {
        TEXT id PK
        TEXT timestamp "NOT NULL (UTC ISO)"
        TEXT voice_intent "redacted"
        TEXT normalized_intent "redacted"
        TEXT app_context
        TEXT strategy
        TEXT action_sequence
        INTEGER success "0 or 1"
        TEXT verification_signal
        INTEGER latency_ms
        TEXT failure_reason
        INTEGER user_correction "0 or 1"
    }

    SEMANTIC_MEMORIES {
        TEXT id PK
        TEXT app_context
        TEXT intent "redacted"
        INTEGER success "0 or 1"
        TEXT document "redacted"
        TEXT embedding "hashed vector JSON"
    }
```

| Table (Diagram Label) | Actual SQLite Table Name | Database File |
| --- | --- | --- |
| `SESSIONS` | `sessions` | `config/chat_sessions.db` |
| `MESSAGES` | `messages` | `config/chat_sessions.db` |
| `SESSION_MEMORIES` | `memories` | `config/chat_sessions.db` |
| `ENV_ENTRIES` | `entries` | `config/environment.sqlite` (encrypted via `config/environment.key`, `0600`) |
| `LIVE_OUTCOMES` | `live_outcomes` | `config/live_telemetry.sqlite` |
| `SEMANTIC_MEMORIES` | `memories` | `config/live_semantic.sqlite` (optional `chroma_live/` collection `tchiko_live`) |

## 2. Filesystem Persistence Map

```mermaid
flowchart TB
    subgraph ConfigDir["config/ (runtime state & secrets)"]
        S["settings.json<br/>(ConfigManager v2.0.0)"]
        AM["agent_memory.json<br/>(cwd, notes, history, pending_task,<br/>last_artifact, agy_conversation_id)"]
        AL["audit_log.jsonl (0600)<br/>(append-only command/mutation log)"]
        ACT["action_ledger.json + snapshots/<br/>(SHA-256 pre-edit rollback store)"]
        BK["brain_knowledge.json<br/>+ brain_history.jsonl"]
        CS["chat_sessions.db"]
        ENV["environment.sqlite (0600)<br/>+ environment.key (0600)"]
        LT["live_telemetry.sqlite"]
        LS["live_semantic.sqlite"]
        LR["live_reflection_rules.json<br/>+ live_lora_export.jsonl"]
        DM["desktop_macros.json"]
        RP["rc_pair.json (0600)<br/>(paired device_id + resume_secret)"]
        VS["voice_sample.wav<br/>(optional CosyVoice3 clone sample)"]
        SC["screencast_token.txt (0600)"]
    end

    subgraph ExpDir["experiences/"]
        IDX["index.json"]
        EXP["&lt;slug&gt;/<br/>manifest.json | tool.py<br/>versions/ | history.jsonl"]
    end

    subgraph SkillsDir["skills/"]
        SK["14 *.md YAML-frontmatter<br/>runbooks"]
    end

    subgraph RootCfg["Repo Root & User Config"]
        AY["antigravity.yaml<br/>(synced by ConfigManager)"]
        TLS["~/.config/tchiko/<br/>rc-cert.pem + rc-key.pem (0600)"]
        VAD["models/silero_vad.onnx<br/>or /usr/share/tchiko/silero_vad.onnx"]
    end

    CFG["ConfigManager"] <--> S
    CFG --> AY
    ENG["TchikoAgentEngine"] <--> AM
    ENG <--> CS
    TOOLS["LinuxSystemToolkit"] --> AL
    TOOLS <--> ACT
    BRAIN["AdaptiveBrain"] <--> BK
    BRAIN -.->|reads| CS
    BRAIN -.->|reads| AL
    BRAIN -.->|reads| AM
    BRAIN -.->|reads| SK
    BRAIN -.->|reads| EXP
    ENVST["EnvStore"] <--> ENV
    LV["LiveUpgradeRuntime"] <--> LT
    LV <--> LS
    LV --> LR
    DA["DesktopVisionAgent"] <--> DM
    RC["RemoteControlService"] <--> RP
    SRV["RemoteHttpWsServer"] <--> TLS
    EXPREG["ExperienceRegistry"] <--> IDX
    EXPREG <--> EXP
    SKL["SkillsLoader"] --> SK
```

## 3. Configuration Schema (`config/settings.json`) & Secret Resolution

Exact top-level sections from `DEFAULT_SETTINGS` in [`tchiko/config_manager.py`](../../tchiko/config_manager.py).

```mermaid
classDiagram
    class SettingsJSON {
        +string app_name = "Tchiko Assistant"
        +string version = "2.0.0"
        +PermissionsConfig permissions
        +AgentConfig agent
        +GhostWidgetConfig ghost_widget
        +UIConfig ui
        +LearningConfig learning
        +LiveModeConfig live_mode
        +VoiceConfig voice
        +DesktopControlConfig desktop_control
        +RemoteConfig remote
    }
    class PermissionsConfig {
        +bool approve_all_system_permissions = false
        +string tool_execution_policy = "request-review"
        +bool terminal_sandbox = true
        +string non_workspace_file_access = "ask"
        +string internet_access_policy = "ask"
        +string artifact_review_mode = "request-review"
        +dict capabilities
    }
    class AgentConfig {
        +string model = "gemini-2.5-pro"
        +string workspace_dir
        +bool use_antigravity_sdk = true
        +bool use_agy_cli_fallback = true
        +string local_backend = "auto"
        +string vllm_base_url = "http://127.0.0.1:8001"
        +string vllm_api_key
        +string vllm_model
    }
    class LearningConfig {
        +bool auto_learn_experiences = true
        +bool auto_promote_verified = true
        +bool ask_before_ambiguous = true
        +int max_loop_steps = 14
        +bool auto_rollback_on_failure = false
        +bool brain_auto_consolidate = true
        +int brain_consolidate_interval_min = 15
        +bool brain_inject_adaptation = true
        +int brain_max_prompt_items = 6
    }
    class LiveModeConfig {
        +bool enabled = false
        +bool early_start = true
        +bool silent_actions = true
        +int vision_fps = 4
        +bool telemetry = true
        +string command_path = "noca"
    }
    class VoiceConfig {
        +bool enabled = false
        +string backend = "auto"
        +string stt_model = "granite-speech-5.0-470m-turboctc"
        +string stt_base_url = "http://127.0.0.1:8002"
        +string tts_model = "Fun-CosyVoice3-0.5B-2512"
        +string ack_tts_model = "hexgrad/Kokoro-82M"
        +string tts_base_url = "http://127.0.0.1:8003"
        +string vad = "silero"
        +bool barge_in = true
        +string speech_path = "local"
    }
    class DesktopControlConfig {
        +bool enabled = true
        +string vision_model = "LiquidAI/LFM2.5-VL-3B"
        +string vlm_drafter = "LFM2.5-VL-DSpark"
        +string vlm_fallback = "Qwen/Qwen2.5-VL-7B-Instruct"
        +string verifier_model = "SmolVLM2-256M-Video-Instruct"
        +string vlm_base_url = "http://127.0.0.1:8004"
        +int max_steps = 10
        +string backend = "auto"
        +string mcp_server_url
    }
    class RemoteConfig {
        +CloudflareTunnelConfig cloudflare_tunnel
    }
    class CloudflareTunnelConfig {
        +bool enabled = false
        +string mode = "quick"
        +string tunnel_token
        +string public_url
        +string protocol = "auto"
    }

    SettingsJSON *-- PermissionsConfig
    SettingsJSON *-- AgentConfig
    SettingsJSON *-- LearningConfig
    SettingsJSON *-- LiveModeConfig
    SettingsJSON *-- VoiceConfig
    SettingsJSON *-- DesktopControlConfig
    SettingsJSON *-- RemoteConfig
    RemoteConfig *-- CloudflareTunnelConfig
```

### `EnvStore` Resolution Precedence (`tchiko/env_store.py`)

```mermaid
flowchart LR
    Call["stored_or_env(name)"] --> DB{"config/environment.sqlite<br/>non-empty entry?"}
    DB -->|"Yes (decrypt AES-256-GCM if secret)"| Ret(["Return value"])
    DB -->|"No / empty"| Env["Matching process env var<br/>(e.g. GEMINI_API_KEY, OLLAMA_HOST,<br/>VLLM_BASE_URL, CLOUDFLARE_TUNNEL_TOKEN)"]
    Env -->|"Present"| Ret
    Env -->|"Missing"| Fallback["settings.json config_path<br/>or module default"] --> Ret
```

The 15 registered `EnvField` keys in `tchiko/env_store.py`:
- **API Keys (2):** `gemini_api_key`, `vllm_api_key`
- **Tokens (1):** `cloudflare_tunnel_token`
- **URLs (12):** `ollama_host`, `vllm_base_url`, `stt_base_url`, `speaches_url`, `tts_base_url`, `vllm_tts_base_url`, `cosyvoice_url`, `vlm_base_url`, `mcp_server_url`, `rc_public_url`, `gemini_base_url`, `docker_host`

## 4. Core Python Dataclasses Class Diagram

```mermaid
classDiagram
    class KnowledgeItem {
        +str id
        +str category
        +str title
        +str summary
        +str source
        +float confidence
        +int reinforcements
        +int applied_count
        +bool pinned
        +bool enabled
        +list~str~ tags
        +list~str~ evidence
    }
    class ConsolidationResult {
        +str reason
        +str timestamp
        +int elapsed_ms
        +int added_count
        +int reinforced_count
        +int total_knowledge
        +float score_before
        +float score_after
        +int level_before
        +int level_after
        +str rank_after
        +dict sources_scanned
    }
    class Experience {
        +str slug
        +str title
        +str description
        +str category
        +list~str~ triggers
        +dict parameters
        +str maturity
        +str risk_tier
        +int version
        +bool enabled
        +int runs
        +int successes
        +int failures
        +int consecutive_failures
        +int recoveries
        +success_rate() float
    }
    class ValidationReport {
        +bool ok
        +list~str~ errors
        +list~str~ warnings
        +str risk_tier
        +list~str~ detected_commands
    }
    class StepRecord {
        +int step
        +str tool
        +str failure_class
        +bool ok
    }
    class LoopTrace {
        +list~StepRecord~ steps
        +bool recovered
    }
    class PendingTask {
        +str id
        +str original_prompt
        +str question
        +list~str~ options
        +str context
    }
    class ClarificationRequest {
        +str id
        +str question
        +list~str~ options
        +str original_prompt
        +str context
    }
    class RouteDecision {
        +int tier
        +str strategy
        +str reason
        +float success_rate
        +int runs
        +int consecutive_failures
    }
    class UIElement {
        +int element_id
        +str role
        +str name
        +int px
        +int py
        +float x
        +float y
        +int width
        +int height
    }
    class FrameSlot {
        +float ts
        +str phash
        +bytes rgb
    }
    class ToolResult {
        +bool ok
        +str output
        +str error
    }

    ConsolidationResult ..> KnowledgeItem : summarizes
    Experience ..> ValidationReport : gated by
    LoopTrace *-- StepRecord
    PendingTask ..> ClarificationRequest : persisted from
```

## 5. Desktop Action Schema & Coordinate Normalization (`tchiko/action_schema.py`)

```mermaid
flowchart LR
    Raw["Raw JSON Action<br/>{action, coordinate|[x,y],<br/>text?, keys?, press_enter?,<br/>scroll_y?, target_id?}"] --> Alias["Normalize Action Alias<br/>left_click -> click<br/>key -> hotkey<br/>(11 accepted aliases)"]
    Alias --> Scale{"detect_coord_scale(x, y)"}
    Scale -->|"0 <= x,y <= 1"| Unit["unit scale<br/>nx=x, ny=y"]
    Scale -->|"> 1"| Milli["milli scale (0..1000)<br/>nx=x/1000, ny=y/1000"]
    Unit --> Validate["Strict Validation<br/>click/move require coord or target_id<br/>type requires text<br/>hotkey requires keys"]
    Milli --> Validate
    Validate --> Out["to_executor_dict() -> 0..1000 ints<br/>map_actions_to_pixels() -> [px, py]"]
```
