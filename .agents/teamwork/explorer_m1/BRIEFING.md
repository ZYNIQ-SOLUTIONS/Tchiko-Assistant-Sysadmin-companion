# BRIEFING — 2026-12-26T08:08:30Z

## Mission
Design exact, verified read-only implementation plan (`m1_plan.md`) and capture before-baseline measurements for Milestone M1 (STT, VAD, Coalescing & Probe Cache Optimization).

## 🔒 My Identity
- Archetype: Explorer M1
- Roles: Read-only Design & Baseline Investigator
- Working directory: /home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m1
- Original parent: 410c015f-dcd1-43eb-9955-8a0c566e047b
- Milestone: M1

## 🔒 Key Constraints
- Read-only investigation — do NOT modify any repository files
- Do NOT touch `antigravity.yaml`
- Maintain `progress.md` (`Last visited: [UTC timestamp]`), write `m1_plan.md` and `handoff.md` in working directory
- Capture before baseline measurements using read-only `.venv/bin/python -c ...` snippets

## Current Parent
- Conversation ID: 410c015f-dcd1-43eb-9955-8a0c566e047b
- Updated: 2026-12-26T08:08:30Z

## Investigation State
- **Explored paths**: `ORIGINAL_REQUEST.md`, `PROJECT.md`, `explorer_m1/DISPATCH.md`, `survey_report.md`, `tchiko/model_probe_cache.py`, `tchiko/silero_vad.py`, `tchiko/gemini_speech.py`, `tchiko/tts_runtime.py`, `tchiko/streaming_stt.py`, `tchiko/voice_engine.py`, `tchiko/live_config.py`, `tchiko/live_models.py`, `tchiko/vlm_runtime.py`, `tests/test_voice_engine.py`, `tests/test_gemini_speech.py`, `tests/test_live_direct_action.py`, `tests/test_live_mode_speed.py`, `tests/test_live_upgrade.py`
- **Key findings**:
  - `UtteranceTurnCoalescer` holds unmatched commands `250.55 ms` and false-positive `"turn dark mode on"` / `"what port is nginx running on"` `850.67 ms` / `850.79 ms`.
  - `transcribe_realtime` discards `final` and returns `None` on idle timeout (`450.02 ms`), WS close frame `0x8` (`91.30 ms`), and TCP EOF (`41.73 ms`) because `TimeoutError`/`ConnectionError` hits `except Exception: return None`.
  - `transcribe_wav_vllm` makes `20` separate TCP connections for `20` requests (`1.11 ms`/call). Existing tests patch `urllib.request.urlopen` directly, so keep-alive pooling must detect monkeypatched `urlopen`.
  - `transcribe_live` calls `invalidate_model_probe_cache("stt")`, wiping healthy cached `p1` and backed-off `p2`; `_find_vllm_models()` and `tts_runtime.probe_tts_models()`/`pick_tts_target()` bypass `model_probe_cache`.
  - `SileroVAD.speech_prob` (note: not `score_pcm`) runs in `57.8 us` mean; `_infer_onnx` unpacks via Python list comp and queries `session.get_inputs()` per frame.
  - `pytest tests/test_voice_engine.py` failed `test_scheduled_partial_keeps_the_generation_of_its_audio` due to leaked `model_probe_cache` backoff AND triggered `ConfigManager._sync_antigravity_yaml()`, changing `antigravity.yaml` SHA-256 (`57f14a94...` -> `5887b8b8...`).
- **Unexplored areas**: None within M1 scope.

## Key Decisions Made
- Preserve `patch("...urllib.request.urlopen")` compatibility via `pooled_urlopen(..., urlopen_fn=urllib.request.urlopen, orig_urlopen=_ORIG_URLOPEN)` backed by `urllib3.PoolManager` (installed `2.8.1`).
- Keep `is_complete_actionable_live_transcript("how are you") == False` (tested by `test_live_mode_speed.py`) while flushing complete direct-execute turns in `_handle_captured_pcm`.
- Keep `_run_stt_worker` signature compatible with `test_stt_worker_keeps_the_generation_captured_with_the_audio` while queuing/coalescing concurrent utterances when `_stt_sem` is busy.

## Artifact Index
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m1/BRIEFING.md` — Working memory
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m1/progress.md` — Heartbeat progress log
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m1/m1_plan.md` — Detailed M1 implementation plan & baseline measurements
- `/home/level-78/Desktop/Tchiko-Assistant-Sysadmin-companion/.agents/teamwork/explorer_m1/handoff.md` — 5-component Hard Handoff report
