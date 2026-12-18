# Completeness Gaps & Open Work

- **Last Updated**: 2026-12-18 14:52:00 +04

## Release Process Gaps

| Gap | Evidence | Impact | Open question |
| :-- | :------- | :----- | :------------ |
| No locked master goal | `.completed-release-mem0/` lacks `00-master-goal.md` | Cannot slice or gate ACs until product goal is confirmed | What release type (MVP vs v2.1 hardening) and which journeys are in scope? |
| Prior discovery in different dir | `.staible-version-mem0/*.md` tracked in git | Risk of agents reading stale mem path | Should `.staible-version-mem0/` be retired in favor of `.completed-release-mem0/`? |

## Security & Configuration

| Gap | Evidence | Impact | Open question |
| :-- | :------- | :----- | :------------ |
| Permissive tracked `settings.json` | `config/settings.json`: `approve_all_system_permissions: true`, `command_allowlist: ["*"]`, `workspace_dir` points at a developer home path | Fresh clones inherit unsafe RBAC; contradicts Docker supervised seeding (`docker/entrypoint.sh`) | Ship supervised template in git and document migration for existing users? |
| Modified local config not reconciled | Git dirty: `config/settings.json`, `experiences/index.json` | Release verify may not match contributor machines | Reset tracked config to safe defaults before tag? |
| Optional SDK not in default install | `pyproject.toml` `dependencies = []`; `google-antigravity` only in `[sdk]`; absent from `requirements.txt` | Tier 4 Antigravity silently disabled when `HAS_ANTIGRAVITY_SDK` false (`agent_engine.py:L73-78`) | Make SDK optional with clear UI status only, or bundle in requirements? |

## Experiences & Data Integrity

| Gap | Evidence | Impact | Open question |
| :-- | :------- | :----- | :------------ |
| Untracked experience vs index | `experiences/index.json` lists `open-chrome-chrome-browser`; directory exists locally but **not** in `git ls-files` | CI/container misses tool; index drift | Commit experience or remove from index? |
| Low-maturity experiences enabled | `experiences/index.json`: `install-openrgb` DRAFT `success_rate` 0.67; `try-open-mozilla-using` DRAFT 0.0 | User/agent may invoke risky automation | Disable DRAFT by default or gate behind confirmation? |
| Brain/knowledge files local-only | `.gitignore` excludes `config/brain_*.json`; features depend on them at runtime | Fresh install lacks learned knowledge | Seed empty brain or document export/import? |

## Backend / Agent Engine

| Gap | Evidence | Impact | Open question |
| :-- | :------- | :----- | :------------ |
| Roadmap features not implemented | `IMPROVEMENTS.md` (transaction ledger, native JSON tools, global hotkey, DnD analyzer) | Document describes future state vs code | Which IMPROVEMENTS items are release blockers vs nice-to-have? |
| Tier 5 still XML-tag oriented | `agent_engine.py` tool extraction via tags; `IMPROVEMENTS.md` calls out streaming/blocking HTTP | Latency/UX vs native tool APIs | Prioritize SSE + JSON schema in release or defer? |
| Mem0 optional dependency | `pyproject.toml` `[memory]` extra; chat memory degrades without install | Session semantic memory inconsistent | Require `mem0ai` in desktop requirements or graceful degrade only? |

## Frontend / RC / Ops

| Gap | Evidence | Impact | Open question |
| :-- | :------- | :----- | :------------ |
| No automated full RC UI E2E in CI | `.github/workflows/ci.yml` has no Playwright; plan in `.staible-version-mem0/06-e2e-test-plan.md` Flow 2 manual | Regressions in 5-tab RC UI undetected | Add headless Chromium smoke to CI for release? |
| Duplicate landing HTML | `landing/index.html` and root `index.html` (both tracked) | Drift risk on marketing/demo | Single source of truth for landing? |
| Headless image omits experiences volume content for new slugs | `Dockerfile` `COPY experiences/` at build time; untracked slug missing in builds | Container users lack newest tools | Policy: only git-tracked experiences in image? |

## Testing & Quality

| Gap | Evidence | Impact | Open question |
| :-- | :------- | :----- | :------------ |
| Mypy not gated | `make typecheck` optional; CI skips | Type regressions ship | Enforce mypy in CI for `tchiko/`? |
| Voice/Ollama tests environment-dependent | `tests/test_voice_engine.py`, `test_vllm_backend.py` | CI may skip heavy paths | Mock audio backends in CI or keep manual only? |

## Secrets & Hygiene

| Gap | Evidence | Impact | Open question |
| :-- | :------- | :----- | :------------ |
| Runtime secret paths gitignored but may exist locally | `.gitignore` lists `config/screencast_token.txt`; glob shows local `config/*.jsonl` | Accidental commit risk if ignore bypassed | Pre-commit secret scan for `config/`? |
| No `DEPLOYMENT.md` in repo root | `docs/DEPLOYMENT.md` exists; release template expects root `DEPLOYMENT.md` post-release | Deploy docs split | Generate root `DEPLOYMENT.md` during release only? |

---

## Candidate Questions for the User

| # | Question | Options (default **bold**) | Source gap |
| :- | :------- | :--------------------------- | :--------- |
| Q1 | What is the target release for `/release`? | **v2.0.x hardening** \| v2.1 feature drop \| new MVP scope | No master goal |
| Q2 | Primary deployment surface to optimize? | **Ubuntu desktop + LAN RC** \| Docker headless RC only \| both equally | 01-overview |
| Q3 | Default RBAC for git-tracked `config/settings.json`? | **Supervised** (approve mutations) \| match current permissive dev file | Permissive settings |
| Q4 | Commit `open-chrome-chrome-browser` experience? | **Yes, add to git** \| remove from `experiences/index.json` | Untracked experience |
| Q5 | Handle DRAFT/PRIVILEGED experiences in catalog? | **Disable until VERIFIED** \| keep enabled with UI warning | Low maturity tools |
| Q6 | Google Antigravity SDK in default desktop install? | **Optional** (status in Settings) \| required in `requirements.txt` | SDK optional extra |
| Q7 | Which `IMPROVEMENTS.md` themes are in-scope for this release? | **Security/RBAC only** \| ReAct upgrade \| watchdog UX \| all deferred | Roadmap |
| Q8 | Add Playwright/Chromium RC tab smoke to CI? | **Yes, minimal pair+chat** \| no, keep Node crypto test only | RC E2E gap |
| Q9 | Consolidate landing pages? | **landing/ only** \| keep root `index.html` duplicate | Duplicate HTML |
| Q10 | Enforce `mypy` in CI? | **No** \| yes on `tchiko/` strict optional | Mypy gap |
| Q11 | Semantic memory (`mem0ai`) required for desktop? | **Optional degrade** \| pip install by default in `run_tchiko.sh` | Mem0 extra |
| Q12 | Retire `.staible-version-mem0/` from repo after this discovery? | **Yes** \| keep both | Dual memory dirs |