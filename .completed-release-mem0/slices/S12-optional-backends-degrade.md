id: S12
depends_on: [S03]
# S12: Optional Antigravity & mem0 graceful degrade (vertical)

**Acceptance criteria:** AC-015
**Journeys:** J-01, J-02
**Layers:** agent_engine · chat_sessions · settings UI · status messaging · tests

## Context (read only these)
- 03-backend-and-pipelines.md, 07-completeness-gaps.md (SDK / mem0)
- `tchiko/agent_engine.py`, `tchiko/chat_sessions.py`, `tchiko/assistant_window.py` or settings panel, `pyproject.toml` extras

## Tasks
- [x] Verify desktop and RC start without `google-antigravity` and without `mem0ai`; no crash loop (`AC-015`)
- [x] Surface clear Settings/status messaging when Tier 4 or semantic memory unavailable (`HAS_ANTIGRAVITY_SDK`, mem0 import guards)
- [x] Ensure `requirements.txt` / `run_tchiko.sh` do not require SDK; document `pip install .[sdk]` / `.[memory]` in `DEPLOYMENT.md` or README
- [x] Add unittest(s) mocking absent SDK/memory imports (`tests/test_engine_and_tools.py` or new)
- [x] Confirm headless RC path unaffected (`main.py --remote`)

## Verification
- `python3 main.py --validate-config` and `--self-test` in venv without `[sdk]`/`[memory]` extras
- `python3 -m unittest tests.test_engine_and_tools -v` (new degrade cases)

## Definition of Done
All tasks ticked, AC-015 pass, optional extras documented, review APPROVE.