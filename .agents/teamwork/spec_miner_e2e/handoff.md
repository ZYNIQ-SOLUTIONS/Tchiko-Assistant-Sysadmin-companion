# Hard Handoff — Spec Miner E2E

## 1. Observation
- Read `.agents/teamwork/ORIGINAL_REQUEST.md` (lines 1–68) and `PROJECT.md` (lines 1–80), identifying Requirements **R1–R4**, Acceptance Criteria, Features **F1–F16**, and **Interface Contracts** for M1, M2, and M3.
- Inspected public entry points, classes, signatures, and configuration schemas across:
  - `main.py` (`TchikoApplication`, `run_self_test`, `run_desktop_smoke`, `run_remote_headless`, `_on_voice_transcript`, `_route_voice_transcript`, `_on_agent_response_done`, `_on_tchiko_response_ready`, `main`)
  - `config.py` (`PROJECT_ROOT`, `TCHIKO_LIVE_GEMINI_SPEECH`, `set_defaults`, `get_env`, `set_env`, `copy_env`)
  - `antigravity.yaml` (lines 1–17: `mode: autonomous`, `tool_execution_policy: always-proceed`, SHA-256 `5887b8b822cbf38a7808909bcc7df298ee4ca58d51b1284f5531901cfe8a881e`)
  - `tchiko/config_manager.py` (`ConfigManager`, `DEFAULT_SETTINGS` with `live_mode.command_path` currently `"noca"` at line 252 vs `"current"` target in `PROJECT.md` F9, `CONFIG_PATH`, `ANTIGRAVITY_YAML_PATH`, `_sync_antigravity_yaml`, `validate_config`, `is_command_allowed`, `is_path_allowed`, `can_execute_capability`)
  - `tchiko/live_config.py` (`want_live_runtime`, `apply_voice_enabled`, `silent_actions_enabled`, `should_speak_live_action`, `should_speak_casual_talk`, `should_use_virtual_red_cursor`, plus M2 contracts `should_use_direct_live_fast_path`, `wants_live_brief_or_followup`)
  - `tchiko/live_mode.py` (`LiveModeController`, `detect_execution_mode`, `strip_execution_mode_hint`)
  - `tchiko/voice_engine.py` (`TchikoVoiceEngine`, `VoiceStreamSession`, `UtteranceTurnCoalescer`, `detect_instant_voice_control`, `matched_live_desktop_command`, `is_complete_actionable_live_transcript`, `classify_voice_turn`, plus M1 `set_direct_execute_mode`)
  - `tchiko/streaming_stt.py` (`probe_models`, `has_live_stt_candidate`, `should_probe_partial`, `pick_stt_target`, `transcribe_wav_vllm`, `transcribe_realtime`, `transcribe_live`, `transcribe_sherpa_onnx`)
  - `tchiko/silero_vad.py` (`SileroVAD`, `BargeInDetector`, `energy_speech_prob`, `detect_barge_in_sequence`)
  - `tchiko/gemini_speech.py` (`gemini_speech_enabled`, `is_gemini_speech_in_backoff`, `reset_gemini_speech_backoff`, `transcribe_wav`, `synthesize_wav`)
  - `tchiko/model_probe_cache.py` (`get_cached_models`, `store_cached_models`, `is_probe_in_backoff`, `store_probe_failure`, `clear_probe_failure`, `invalidate_model_probe_cache`)
  - `tchiko/tts_runtime.py` (`tts_base_urls`, `configured_vllm_tts_url`, `probe_tts_models`, `pick_tts_target`, `synthesize_clone_wav`, `stream_sentence_wavs`)
  - `tchiko/early_start.py` (`EarlyStartController`, `classify_early_start`, `early_start_pair`)
  - `tchiko/live_upgrade.py` (`LiveUpgradeRuntime`)
  - `tchiko/live_guardrails.py` (`KillSwitch`, `VerbalConfirmGate`, `guard_action`, `is_destructive_intent`, `is_verbal_confirmation`, `is_verbal_denial`, `is_barge_in_correction`)
  - `tchiko/live_verify.py` (`CorrectionWindow`, `verify_outcome`, `visual_diff_signal`)
  - `tchiko/antigravity_runtime.py` (`AgyLaunchSpec`, `WarmAgySession`, `WarmSdkAgent`, `build_sdk_config`, `resolve_thinking_level`, `resolve_cli_effort`, `resolve_agy_model`)
  - `tchiko/agent_engine.py` (`TchikoAgentEngine`, `process_prompt_async` + M2 `live_direct: bool = False`, `warm_antigravity_session`, `shutdown`, `new_session`, `switch_session`, `MEMORY_FILE`)
  - `tchiko/noca_live.py` (`noca_experiment_enabled`, `probe_noca_runtime`, `invalidate_noca_probe_cache`, `try_noca_live_command`, `NocaTaskOutcome`)
  - `tchiko/desktop_agent.py` (`DesktopVisionAgent`, `DesktopInputController`, `DesktopActionRecorder`, `try_smart_app_or_url_launch`, `try_instant_desktop_action`, `unpack_gdk_pointer_xy`, `MACROS_PATH`)
  - `tchiko/virtual_cursor.py` (`VirtualRedCursor`, `handle_cursor_event`)
  - `tchiko/assistant_window.py` (`TchikoAssistantWindow`, `submit_inline_prompt`, `_tick_avatars`)
  - `tchiko/remote/service.py` (`RemoteControlService`, `_public_config`, `_apply_config_patch`, `_process_live_voice_utterance`, `_handle_remote_prompt`)
- Wrote `.agents/teamwork/spec_miner_e2e/e2e_spec.md` and verified counts programmatically:
  - Tier 1 (`T1-F01-01`..`T1-F16-06`): **96** cases (6 per feature across all 16 features F1–F16).
  - Tier 2 (`T2-F01-01`..`T2-F16-06`): **96** cases (6 per feature across all 16 features F1–F16).
  - Tier 3 (`T3-01`..`T3-20`): **20** pairwise cross-feature cases.
  - Tier 4 (`T4-01`..`T4-10`): **10** real-world end-to-end scenarios.
  - **Total: 222 test cases** (exceeds the 184 minimum).
- No repository files were modified.

## 2. Logic Chain
1. Mapping every feature F1–F16 and requirement R1–R4 directly to verified public entry points and `PROJECT.md § Interface Contracts` ensures tests remain opaque-box and requirement-driven while referencing exact module, class, method, and config key names.
2. Designing local in-process mocks (`MockLocalSTTServer` HTTP+WS, `FakeAgySubprocess` NDJSON `Popen`, `FakeRecorderProcess` 20ms PCM frames, `FakeDesktopController`) eliminates external GPU/network dependencies while enabling deterministic `<5ms` p95 timing assertions and spy counts (`classify_voice_turn == 0`, `try_noca_live_command == 0`, warm `/v1/models == 0`).
3. Enforcing a session-scoped `antigravity.yaml` SHA-256 guard plus monkeypatching `CONFIG_PATH`, `ANTIGRAVITY_YAML_PATH`, `MEMORY_FILE`, `MACROS_PATH`, `CHAT_DB_PATH`, and `env_store` guarantees `PROJECT_ROOT/antigravity.yaml` and user configs are never mutated.
4. Providing 6 Tier-1 + 6 Tier-2 cases per feature (96 + 96), 20 Tier-3 pairwise tests, and 10 Tier-4 scenarios yields 222 test cases covering every normal path, boundary/error condition, cross-feature interaction, and acceptance criterion.

## 3. Caveats
- `e2e_spec.md` includes assertions targeting M1–M4 deliverables and interface contracts defined in `PROJECT.md` (e.g., `command_path == "current"` default, `should_use_direct_live_fast_path`, `wants_live_brief_or_followup`, `live_direct=True` on `process_prompt_async`, `WarmAgySession` prewarm/turn wait, `benchmarks/bench_live_mode_e2e.py`, and `docs/LIVE_MODE_LATENCY_AUDIT.md`) which are currently `IN_PROGRESS` or `PLANNED` on the implementation track. Per the Dual-Track E2E protocol, `teamwork_preview_test_writer` should implement the tests strictly against these requirements (verifying zero syntax/collection/harness bugs) so M5 validates 100% pass once M1–M4 land.
- Real `agy` and live GTK display tests are explicitly gated behind `@pytest.mark.real_agy` (`TCHIKO_E2E_REAL_AGY=1`) and `@pytest.mark.xvfb` so offline CI runs deterministically without external GPU servers or a display.

## 4. Conclusion
The 4-tier opaque-box E2E test specification is complete and ready for `teamwork_preview_test_writer` at `.agents/teamwork/spec_miner_e2e/e2e_spec.md`, with 222 test cases across F1–F16 and R1–R4, full local/mocked harness contracts, and strict `antigravity.yaml` isolation.

## 5. Verification Method
Run the following read-only verification command from `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion`:
```bash
.venv/bin/python -c '
import re, pathlib, hashlib
txt = pathlib.Path(".agents/teamwork/spec_miner_e2e/e2e_spec.md").read_text()
t1 = [len(set(re.findall(rf"`(T1-F{f:02d}-\d\d)`", txt))) for f in range(1, 17)]
t2 = [len(set(re.findall(rf"`(T2-F{f:02d}-\d\d)`", txt))) for f in range(1, 17)]
t3 = len(set(re.findall(r"`(T3-\d\d)`", txt)))
t4 = len(set(re.findall(r"`(T4-\d\d)`", txt)))
assert all(c == 6 for c in t1) and all(c == 6 for c in t2)
assert sum(t1) + sum(t2) + t3 + t4 == 222
print("OK:", sum(t1), sum(t2), t3, t4, "total=", sum(t1)+sum(t2)+t3+t4)
print("antigravity.yaml sha256:", hashlib.sha256(pathlib.Path("antigravity.yaml").read_bytes()).hexdigest())
'
```
Invalidation condition: any feature F1–F16 missing 6 Tier-1 or 6 Tier-2 cases, total `< 184`, or `antigravity.yaml` modified.
