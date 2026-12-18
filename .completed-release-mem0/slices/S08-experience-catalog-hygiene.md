id: S08
depends_on: [S03]
# S08: Experience catalog hygiene (vertical)

**Acceptance criteria:** AC-012
**Journeys:** J-07
**Layers:** experiences index · git tracking · registry load rules · tool self-test · Docker COPY

## Context (read only these)
- 07-completeness-gaps.md (Experiences), 03-backend-and-pipelines.md
- `experiences/index.json`, `experiences/open-chrome-chrome-browser/`, `tchiko/experiences.py`, `tests/test_experiences.py`

## Tasks
- [ ] Commit `experiences/open-chrome-chrome-browser/` (manifest + `tool.py`) to git; align `experiences/index.json` entry
- [ ] Disable catalog entries not marked **VERIFIED** (e.g. DRAFT `install-openrgb`, `try-open-mozilla-using`) per interview Q5 (`AC-012`)
- [ ] Ensure `ExperienceRegistry` load path respects disabled flag / maturity at runtime (`tchiko/experiences.py`)
- [ ] Verify `python3 experiences/open-chrome-chrome-browser/tool.py --self-test` (or documented path) returns ok; wire into `main.py --self-test` if applicable
- [ ] Update `tests/test_experiences.py` for VERIFIED-only enablement defaults

## Verification
- `python3 main.py --self-test` (experience stages)
- `python3 -m unittest tests.test_experiences tests.test_remote_experiences -v`
- `git ls-files experiences/open-chrome-chrome-browser/`

## Definition of Done
All tasks ticked, AC-012 satisfied, only VERIFIED tools enabled by default, review APPROVE.