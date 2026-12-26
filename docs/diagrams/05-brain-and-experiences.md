# 05 — Adaptive Brain & Hardened Experiences Lifecycle

## 1. Adaptive Brain Consolidation Pipeline (`tchiko/brain.py`)

`AdaptiveBrain` periodically (default `15 min`, or manually via `/brain` / UI / RC `brain_consolidate`) ingests 6 data sources into atomic `KnowledgeItem` nodes, scores 6 weighted pillars, tracks XP/Levels, and injects relevant context into agent prompts.

```mermaid
flowchart LR
    subgraph Sources["6 Ingestion Sources"]
        S1["config/chat_sessions.db<br/>_ingest_chats()"]
        S2["config/audit_log.jsonl<br/>_ingest_audit_logs()"]
        S3["config/agent_memory.json<br/>_ingest_agent_memory()"]
        S4["skills/*.md<br/>_ingest_skills()"]
        S5["experiences/*/<br/>_ingest_experiences()"]
        S6["Host Toolchains & OS<br/>_ingest_system()"]
    end

    S1 & S2 & S3 & S4 & S5 & S6 --> Upsert["_upsert_item()<br/>8 valid categories:<br/>user_habit | preference | workflow |<br/>system_fact | memory | skill_insight |<br/>experience_insight | error_recovery"]
    Upsert --> Rules["_rebuild_adaptation_rules()"]
    Rules --> Score["_compute_pillars_and_score()<br/>6 weighted pillars (0–100)"]

    subgraph Pillars["Adaptation Score Weights"]
        P1["user_habits: 22%"]
        P2["command_fluency: 20%"]
        P3["memory_depth: 18%"]
        P4["system_mastery: 14%"]
        P5["experiences: 14%"]
        P6["skills_coverage: 12%"]
    end

    Score --> Pillars
    Pillars --> Level["XP -> ADAPTATION_LEVELS<br/>Lv.1 Spark (0) -> Lv.2 Observer (60)<br/>-> Lv.3 Apprentice (180) -> Lv.4 Companion (380)<br/>-> Lv.5 Specialist (700) -> Lv.6 Symbiotic (1200)"]

    Score --> Persist["Save State<br/>config/brain_knowledge.json<br/>+ config/brain_history.jsonl"]
    Persist --> Inject["build_prompt_context(prompt_hint)<br/>Top max_items (default 6) into prompts"]
    Persist --> Promote["promote_to_skill(item_id)<br/>Export mature insight to skills/*.md"]
    Persist --> UI["Desktop BrainView (brain_view.py)<br/>+ Tchiko RC #view-brain"]
```

## 2. Experience Maturity Lifecycle (`tchiko/experiences.py`)

```mermaid
stateDiagram-v2
    [*] --> DRAFT: Distilled from LoopTrace or /learn

    DRAFT --> VALIDATING: ExperienceValidator checks
    state VALIDATING {
        [*] --> ASTScan
        ASTScan --> SecretRedact: No banned calls or modules
        SecretRedact --> RiskClassify: Redact keys, tokens, JWT, PEM
        RiskClassify --> SubprocTest: Classify risk tier
        SubprocTest --> [*]: Run --self-test and --dry-run
    }

    VALIDATING --> DRAFT: Failed validation or privileged
    VALIDATING --> VERIFIED: Passed and auto-promoted or approved

    VERIFIED --> HARDENED: runs >= 3 and success_rate >= 0.80
    VERIFIED --> NEEDS_REPAIR: consecutive_failures >= 2
    HARDENED --> NEEDS_REPAIR: consecutive_failures >= 2
    NEEDS_REPAIR --> VERIFIED: Repaired, re-validated, or rolled back
    NEEDS_REPAIR --> DRAFT: Manual reset

    note right of VALIDATING
      Banned: eval, exec, compile, __import__,
      ctypes, cffi, importlib, pickle, marshal, shelve
      Tiers: SAFE_READONLY, MUTATING_LOCAL,
      PRIVILEGED_DESTRUCTIVE
    end note
    note right of HARDENED
      Eligible for automatic prompt
      injection and experience tag
      execution
    end note
```

## 3. Experience Package Structure & Distillation Sequence

```mermaid
sequenceDiagram
    autonumber
    participant Agent as TchikoAgentEngine /<br/>ResilientAgentLoop
    participant Reg as ExperienceRegistry<br/>(experiences.py)
    participant Val as ExperienceValidator
    participant FS as experiences/{slug}/
    participant UI as ExperiencesView / RC

    Agent->>Reg: Completed LoopTrace (or /learn)
    Reg->>Val: Validate generated Python 3 stdlib tool.py
    Val->>Val: AST scan + secret redaction + risk tier
    Val->>Val: Subprocess --self-test & --dry-run
    Val-->>Reg: ValidationReport(ok, risk_tier, errors, warnings)
    Reg->>FS: Write manifest.json, tool.py,<br/>archive old version in versions/vN.py,<br/>update index.json
    Reg-->>UI: experience_event (refresh KPIs & learning curve)

    Note over Agent,FS: Later matching user request
    Agent->>Reg: match_experiences(prompt) (VERIFIED / HARDENED)
    Reg-->>Agent: Inject tool metadata into system brief
    Agent->>Reg: experience tool tag or /exp run
    Reg->>FS: Execute tool.py --params-json ...<br/>& append result to history.jsonl
    Reg->>Reg: Update runs / successes / failures / maturity
```
