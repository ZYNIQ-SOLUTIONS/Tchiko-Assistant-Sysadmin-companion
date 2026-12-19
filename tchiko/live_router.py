"""3-tier live-mode speed and routing controller.

Tier 1: success rate ≥ 90% over ≥ 5 runs → cached hotkey / CLI / xdotool macro.
Tier 2: success rate 50–89% or slight UI change → guided VLM.
Tier 3: new intent or success rate < 50% → full exploration.

Success is scored over a rolling window (last 10). Two consecutive Tier 1
failures demote the intent back to Tier 2.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Sequence

TIER1_MIN_RUNS = 5
TIER1_SUCCESS = 0.90
TIER2_SUCCESS = 0.50
ROLLING_WINDOW = 10
TIER1_DEMOTE_FAILURES = 2


@dataclass
class RouteDecision:
    tier: int
    strategy: str
    reason: str
    success_rate: float
    runs: int
    consecutive_failures: int


def rolling_success_rate(outcomes: Sequence[Dict[str, Any]], window: int = ROLLING_WINDOW) -> float:
    sample = list(outcomes)[: max(1, int(window))]
    if not sample:
        return 0.0
    wins = sum(1 for row in sample if row.get("success"))
    return wins / float(len(sample))


def consecutive_failures(outcomes: Sequence[Dict[str, Any]]) -> int:
    n = 0
    for row in outcomes:
        if row.get("success"):
            break
        n += 1
    return n


def choose_tier(
    outcomes: Sequence[Dict[str, Any]],
    *,
    ui_changed: bool = False,
    window: int = ROLLING_WINDOW,
) -> RouteDecision:
    """Pick Tier 1/2/3 from recent outcomes (newest first)."""
    sample = list(outcomes)[: max(1, int(window))]
    runs = len(sample)
    rate = rolling_success_rate(sample, window=window)
    fails = consecutive_failures(sample)

    if runs == 0:
        return RouteDecision(3, "full_exploration", "new_intent", 0.0, 0, 0)

    prior = sample[fails:] if fails else sample
    prior_runs = len(prior)
    prior_rate = rolling_success_rate(prior, window=window) if prior else 0.0
    was_tier1 = prior_runs >= TIER1_MIN_RUNS and prior_rate >= TIER1_SUCCESS
    if fails >= TIER1_DEMOTE_FAILURES and was_tier1:
        return RouteDecision(2, "guided_vlm", "tier1_demoted_after_consecutive_failures", rate, runs, fails)

    if runs >= TIER1_MIN_RUNS and rate >= TIER1_SUCCESS and not ui_changed:
        return RouteDecision(1, "cached_macro", "success_rate_ge_90", rate, runs, fails)

    if rate >= TIER2_SUCCESS or (ui_changed and rate >= TIER2_SUCCESS):
        reason = "slight_ui_change" if ui_changed else "success_rate_50_89"
        if rate >= TIER1_SUCCESS and runs < TIER1_MIN_RUNS:
            reason = "not_enough_runs_for_tier1"
        return RouteDecision(2, "guided_vlm", reason, rate, runs, fails)

    return RouteDecision(3, "full_exploration", "success_rate_lt_50", rate, runs, fails)


class LiveRouter:
    """Looks up telemetry and returns the execution tier for an intent."""

    def __init__(self, store: Any, window: int = ROLLING_WINDOW) -> None:
        self.store = store
        self.window = int(window)

    def route(
        self,
        normalized_intent: str,
        app_context: str = "ubuntu_desktop",
        *,
        ui_changed: bool = False,
    ) -> RouteDecision:
        rows: List[Dict[str, Any]] = []
        if self.store is not None:
            rows = self.store.recent(
                normalized_intent=normalized_intent,
                app_context=app_context,
                limit=self.window,
            )
        return choose_tier(rows, ui_changed=ui_changed, window=self.window)
