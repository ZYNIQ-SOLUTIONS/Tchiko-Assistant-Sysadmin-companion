# Gap-Closing Interview — 2026-12-18

| # | Question | Options offered | Default | Answer | Source gap |
|---|---|---|---|---|---|
| Q1 | What is the target release for `/release`? | v2.0.x hardening \| v2.1 feature drop \| new MVP | **v2.0.x hardening** | **v2.0.x hardening** | No master goal |
| Q2 | Primary deployment surface to optimize? | Ubuntu desktop + LAN RC \| Docker RC only \| both equally | **Ubuntu desktop + LAN RC** | **Ubuntu desktop + LAN RC** | 01-overview |
| Q3 | Default RBAC for git-tracked `config/settings.json`? | Supervised \| permissive dev | **Supervised** | **Supervised** | Permissive settings |
| Q7 | Which `IMPROVEMENTS.md` themes are in-scope? | Security/RBAC only \| ReAct \| watchdog \| all deferred | **Security/RBAC only** | **Security/RBAC only** | Roadmap |

## Accepted Defaults (user said "use defaults")

| # | Question | Answer |
|---|---|---|
| Q4 | Commit `open-chrome-chrome-browser` experience? | **Yes, add to git** |
| Q5 | DRAFT/PRIVILEGED experiences in catalog? | **Disable until VERIFIED** |
| Q6 | Google Antigravity SDK in default desktop install? | **Optional** (Settings shows status) |
| Q8 | Playwright/Chromium RC tab smoke in CI? | **Yes, minimal pair+chat** |
| Q9 | Consolidate landing pages? | **`landing/` only** (remove/redirect root duplicate) |
| Q10 | Enforce `mypy` in CI? | **No** |
| Q11 | Semantic memory (`mem0ai`) for desktop? | **Optional degrade** (no hard dependency) |
| Q12 | Retire `.staible-version-mem0/` after discovery? | **Yes** |
| — | Commit `.completed-release-mem0/` to git? | **Yes** (release memory is tracked) |
| — | Release branch name | **`release/auto-20251218`** (local commits per slice) |
| — | Target users / roles | **Linux sysadmin / power user** on Ubuntu desktop; **mobile/LAN operator** via Tchiko RC |
| — | Auth model | **RC:** ECDH pairing + 6-digit Safety Code; **host:** supervised tool RBAC via `ConfigManager` (field-level defaults in `slices/S02-supervised-config-template.md#supervised-default-policy-release-notes`) |
| — | External services & credentials | **Optional:** Google Antigravity SDK, Ollama/vLLM, Let's Encrypt TLS for RC; no cloud tenancy required |
| — | Data / compliance | Local-only audit log + config on host; no PHI/PCI scope; secrets redaction in tool outputs |

## Notes / Constraints Mentioned by the User

- Production deploy only after explicit user go-ahead; pipeline ends at `CLEARED_FOR_UAT`.
- No git push from autonomous release orchestration.