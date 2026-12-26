# BRIEFING — 2026-12-26T12:20:30Z

## Mission
Investigate (read-only) two issues: (1) flaky test `test_probe_6c_late_tool_update_and_bounded_tid_tracking_preserve_non_live_and_new` + unpatched `agent_engine.MEMORY_FILE` and leaked background threads across `tests/test_live_direct_action.py`, and (2) `active_turn is None` stream hijack guard in `main.py:2208-2217`.

## 🔒 My Identity
- Archetype: teamwork_preview_explorer
- Roles: explorer, synthesizer
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m3_r10_3
- Original parent: e640e6f4-2ec3-45f0-a7d1-74ec91397fcc
- Milestone: m3_r10

## 🔒 Key Constraints
- Read-only investigation — do NOT implement or modify any repository files or tests
- Write `progress.md` and `handoff.md` inside `.agents/teamwork/explorer_m3_r10_3/`
- Report completion via `send_message` to `e640e6f4-2ec3-45f0-a7d1-74ec91397fcc`

## Current Parent
- Conversation ID: e640e6f4-2ec3-45f0-a7d1-74ec91397fcc
- Updated: 2026-12-26T12:20:30Z

## Investigation State
- **Explored paths**:
  - `.agents/teamwork/ORIGINAL_REQUEST.md`, `PROJECT.md`, `reviewer_m3_r9_1/handoff.md`, `challenger_m3_r9_1/handoff.md`
  - `tests/test_live_direct_action.py` (lines `105-170`, `450-485`, `1000-3051`)
  - `tests/conftest.py`, `tests/e2e_live/conftest.py`
  - `tchiko/agent_engine.py` (`100-370`, `530-740`), `tchiko/brain.py` (`1-170`, `230-620`, `655-745`, `1415-1525`), `tchiko/assistant_window.py` (`630-675`, `1350-1510`, `1870-1930`)
  - `main.py` (`840-920`, `1120-1220`, `1350-1490`, `1960-2600`)
  - `/tmp/challenge_m3_r9_edge.py` (`1-335`)
  - `git status --short`, `config/` listing, `sha256sum antigravity.yaml`
- **Key findings**:
  - `test_probe_6c` leaves `engine.process_prompt_async` real for 554 calls (`after_complete`: 2 + `bounded_eviction`: 552), spawning 554 daemon `_worker` threads writing `root / "chat.db"` while `TemporaryDirectory` exits.
  - `_build_real_app` patches `agent_engine.MEMORY_FILE` only during construction; 9 `_build_real_app` tests in `tests/test_live_direct_action.py` (including `test_2a` and `test_probe_6c`) write to live `config/agent_memory.json` and have left 10 untracked `config/.agent_memory.json.*.tmp` files.
  - `TchikoAgentEngine.__init__` also starts unisolated `AdaptiveBrain` (`config/brain_knowledge.json.tmp` fixed temp path + `start_scheduler(1.5)` + `tchiko-brain-turn-sync` every 5 turns, e.g. 12 turns in `test_real_engine_interleaved_brief_and_silent_both_orders`), causing `FileNotFoundError` in `test_2a` when two tests' brain threads collide.
  - `main.py:2209-2212` unguardedly pops/cancels `_active_voice_stream` when `active_turn is None`; guarding with `cur_live_turn == (entry_live_turn or 0)` and `stream_tid in (None, entry_live_turn)` prevents T1 from cancelling T2's stream before T1 rejects at `2262`.
- **Unexplored areas**: None within assigned scope.

## Key Decisions Made
- Completed full read-only root-cause verification for both objectives and documented self-contained patches/recommendations in `handoff.md`.

## Artifact Index
- `.agents/teamwork/explorer_m3_r10_3/DISPATCH.md` — Dispatch log
- `.agents/teamwork/explorer_m3_r10_3/BRIEFING.md` — Situational awareness
- `.agents/teamwork/explorer_m3_r10_3/progress.md` — Liveness heartbeat
- `.agents/teamwork/explorer_m3_r10_3/handoff.md` — Final 5-component investigation report
