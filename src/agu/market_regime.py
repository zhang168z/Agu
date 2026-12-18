"""Transparent heuristic for a first-pass point-in-time market regime."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MarketRegimeInput:
    index_trend_signal: str
    advance_ratio_pct: float | None
    observed_limit_count: int
    limit_up_count: int
    limit_down_count: int
    limit_coverage_pct: float | None


@dataclass(frozen=True, slots=True)
class MarketRegime:
    phase: str
    score: int | None
    available_components: int
    coverage_pct: float
    component_scores: dict[str, int | None]
    explanation: str


def calculate_market_regime(data: MarketRegimeInput) -> MarketRegime:
    """Combine index trend, breadth and limit pressure without imputing missing data."""
    if data.observed_limit_count < 0 or data.limit_up_count < 0 or data.limit_down_count < 0:
        raise ValueError("market limit counts cannot be negative")
    if data.limit_up_count + data.limit_down_count > data.observed_limit_count:
        raise ValueError("limit counts cannot exceed observed limit classifications")
    if data.advance_ratio_pct is not None and not 0 <= data.advance_ratio_pct <= 100:
        raise ValueError("advance_ratio_pct must be between 0 and 100")
    if data.limit_coverage_pct is not None and not 0 <= data.limit_coverage_pct <= 100:
        raise ValueError("limit_coverage_pct must be between 0 and 100")

    index_score = {
        "above_moving_averages": 1,
        "below_moving_averages": -1,
        "mixed": 0,
    }.get(data.index_trend_signal)
    breadth_score = None
    if data.advance_ratio_pct is not None:
        breadth_score = (
            1 if data.advance_ratio_pct >= 60
            else -1 if data.advance_ratio_pct <= 40
            else 0
        )

    limit_score = None
    if (
        data.limit_coverage_pct is not None
        and data.limit_coverage_pct >= 50
        and data.observed_limit_count > 0
    ):
        if data.limit_up_count >= 2 and data.limit_up_count >= 2 * data.limit_down_count:
            limit_score = 1
        elif (
            data.limit_down_count >= 2
            and data.limit_down_count >= 2 * data.limit_up_count
        ):
            limit_score = -1
        else:
            limit_score = 0

    scores = {
        "index_trend": index_score,
        "market_breadth": breadth_score,
        "price_limit_pressure": limit_score,
    }
    available = [value for value in scores.values() if value is not None]
    coverage = len(available) / 3 * 100
    if len(available) < 2:
        return MarketRegime(
            phase="insufficient_data",
            score=None,
            available_components=len(available),
            coverage_pct=coverage,
            component_scores=scores,
            explanation="Fewer than two independent market components are available.",
        )

    score = sum(available)
    phase = (
        "risk_off" if score <= -2
        else "weak" if score == -1
        else "neutral" if score == 0
        else "strong" if score == 1
        else "hot"
    )
    return MarketRegime(
        phase=phase,
        score=score,
        available_components=len(available),
        coverage_pct=coverage,
        component_scores=scores,
        explanation=(
            "Experimental rule-based regime, not a trade signal. "
            "Missing components are excluded rather than imputed."
        ),
    )
