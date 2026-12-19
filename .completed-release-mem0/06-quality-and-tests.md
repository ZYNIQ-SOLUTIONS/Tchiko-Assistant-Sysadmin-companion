# Quality, Lint & Tests

- **Last Updated**: 2026-12-18 15:12:00 +04

## Tooling

| Tool | Config | Command |
| :--- | :----- | :------ |
| Syntax | — | `python3 -m compileall -q main.py tchiko tests benchmarks` |
| Ruff | `pyproject.toml` `[tool.ruff]` | `ruff check main.py tchiko tests benchmarks` / `make lint` |
| Mypy | `pyproject.toml` `[tool.mypy]` | `make typecheck` (**not** in CI) |
| Unit/integration | stdlib `unittest` | `python3 -m unittest discover -s tests -v` |
| Benchmarks | `benchmarks/` | Manual scripts (e.g. `benchmarks/bench_voice_latency.py`) |

## CI State (`.github/workflows/ci.yml`)

**Job `test-and-lint`** (ubuntu-24.04):

- apt: GTK3, xvfb, xclip
- compileall, `xvfb-run unittest discover`
- `xvfb-run main.py --self-test`
- headless import smoke without `gi`/`cairo`
- ruff `0.17.6` on `main.py tchiko tests benchmarks`

**Job `container`**:

- `docker build`, run on `:8765`, curl `/health` and HTML root, assert non-root user and supervised default in container config

**Not in CI**: `mypy`, Playwright/full RC tab navigation, landing page browser pass, voice/Ollama integration.

## Test Inventory (high-signal)

| Area | Files |
| :--- | :---- |
| Engine / tools | `test_engine_and_tools.py`, `test_agent_loop.py`, `test_stabilization_hardening.py` |
| Experiences | `test_experiences.py`, `test_remote_experiences.py` |
| RC crypto / tunnel | `test_remote_crypto.py`, `test_remote_tunnel.py`, `test_remote_sigil.py` |
| RC E2E | `test_remote_e2e.py` (spawns real server; runs `node tests/rc/e2e_channel.test.mjs`) |
| Sigil CV | `tests/rc/sigil_decode.test.mjs` via `test_remote_sigil.py` |
| Voice / vLLM | `test_voice_engine.py`, `test_vllm_backend.py` |
| Desktop widgets | `test_ghost_edge_peek.py`, `test_live_mode.py` |
| Security | `test_security_and_enhancements.py` |

## E2E Flows (manual / release PO)

Documented in `.staible-version-mem0/06-e2e-test-plan.md` — four flows: CLI suite, headless RC + real browser, GTK four-window smoke, landing static site.

## Coverage Hotspots

- Permission classification & path guards (`config_manager.py`, `test_stabilization_hardening.py`)
- RC pairing + config patch over encrypted channel (`test_remote_e2e.py`)
- Experience AST validator (`test_experiences.py`)

## Current Pass/Fail

S01 verified locally: `compileall` (incl. `benchmarks/`) OK; `unittest discover` 151 tests OK (1 skip when `node` absent); parallel concurrency test uses barrier + mocked shell (peak ≥3, wall &lt;0.55s). `scripts/e2e_verify.sh` exits non-zero when `ruff` is missing unless `ALLOW_SKIP_LINT=1`. CI `test-and-lint` installs `ruff==0.17.6` via pip.

**Desktop smoke (S04):** `xvfb-run -a python3 main.py --smoke-desktop` or `scripts/e2e_verify.sh` desktop stage (`timeout 45`; requires `xvfb-run`, or `ALLOW_SKIP_DESKTOP_SMOKE=1` locally).

**RC health (S05):** `e2e_verify.sh` spawns `main.py --remote --rc-no-tls` on `TCHIKO_E2E_RC_PORT` (default `38765`) and asserts `/health` JSON + CSP/XFO/nosniff headers.

**Playwright (S11):** `pip install playwright && playwright install chromium` then `python3 -m unittest tests.test_rc_playwright_smoke`. CI sets `ALLOW_SKIP_PLAYWRIGHT=1` until browsers are installed in the workflow.

**Full gate (S13):** `make e2e-verify` or `bash scripts/e2e_verify.sh` runs **two consecutive** full passes; `E2E_SINGLE_PASS=1` for debugging.

## Flaky / Skip Conditions

- `test_remote_e2e.test_full_stack_js_channel_*` skips if `node` absent (`tests/test_remote_e2e.py:L118-120`).
- Voice/Ollama tests may skip without local models (`test_voice_engine.py`, `test_vllm_backend.py` patterns).