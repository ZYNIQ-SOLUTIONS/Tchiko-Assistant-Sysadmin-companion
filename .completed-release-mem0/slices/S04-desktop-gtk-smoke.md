id: S04
depends_on: [S01]
# S04: Desktop GTK smoke window (vertical)

**Acceptance criteria:** AC-004
**Journeys:** J-02
**Layers:** main.py GTK bootstrap · ghost/assistant windows · Xvfb e2e script · tests

## Context (read only these)
- 01-overview-and-wiring.md, 05-frontend-and-ui.md
- `main.py`, `tchiko/ghost_widget.py`, `tchiko/assistant_window.py`, `run_tchiko.sh`

## Tasks
- [x] Add or extend `scripts/e2e_verify.sh` desktop stage: start `main.py` (or documented smoke entry) under `xvfb-run` for bounded smoke window; fail on unhandled exception or Gtk fatal
- [x] Reuse patterns from `.staible-version-mem0/06-e2e-test-plan.md` Flow 3 if present; document timeout in script
- [x] Harden `GDK_BACKEND` / display detection paths in `main.py` / `run_tchiko.sh` for CI Xvfb (`AC-004`)
- [x] Add or tighten `tests/test_ghost_edge_peek.py` / `tests/test_live_mode.py` if needed for regressions without full GUI
- [x] Document desktop smoke prerequisites in `06-quality-and-tests.md` snippet or script header

## Verification
- `xvfb-run -a bash scripts/e2e_verify.sh` (desktop stage when implemented)
- `python3 -m unittest tests.test_ghost_edge_peek tests.test_live_mode -v` (if applicable)

## Definition of Done
All tasks ticked, AC-004 smoke stable on CI hardware profile, review APPROVE.