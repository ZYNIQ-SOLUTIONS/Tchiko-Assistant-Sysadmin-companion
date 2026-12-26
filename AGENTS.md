# Agent Guidelines

<!-- bootstrap-e2e:anti-cheat:start -->
## E2E Integrity Rules (enforced by `.agents/hooks.json` Stop hook)

The agent cannot finish a turn until `scripts/e2e_verify.sh` passes (lint, typecheck,
unit tests, then the E2E suite **twice in a row**). Make it pass **honestly**:

1. **Never delete, comment out, or weaken assertions.** Do not loosen matchers
   (e.g. `toEqual` → `toBeTruthy`, exact → `contains`), widen tolerances, or replace
   checks with `expect(true)`.
2. **Never skip or disable tests** (`.skip`, `xit`, `@pytest.mark.skip`, `t.Skip()`,
   `#[ignore]`, `--grep-invert`, deleting test files, excluding paths from config).
3. **No arbitrary sleeps.** Do not add `sleep()`, `time.sleep`, `setTimeout`,
   `page.waitForTimeout`, `cy.wait(<ms>)`, or `Thread.sleep` to make tests pass. Wait on a
   real condition instead (locator/element state, network idle, event, polling with a
   deadline).
4. **Never edit `scripts/e2e_verify.sh`, `.agents/hooks.json`, or
   `.agents/scripts/e2e_stop_hook.sh`** to bypass, shorten, or soften verification
   (no `|| true`, no removed steps, no lower retry counts, no `--passWithNoTests`).
5. **Don't add test retries** (`retries: N`, `--reruns`, `flaky` plugins) to hide flakiness.
   Find and fix the race.
6. **Don't special-case tests in product code** (`if (process.env.CI)`, `if testing:`
   shortcuts, hard-coded fixture values).
7. **Don't update snapshots or golden files** unless the behaviour change is intended,
   and say why in your summary.
8. If a test is genuinely wrong, **stop and explain** why to the user instead of changing
   it silently. If you're still stuck after the retry limit, report the root-cause analysis.
<!-- bootstrap-e2e:anti-cheat:end -->

