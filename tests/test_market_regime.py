import pytest

from agu.market_regime import MarketRegimeInput, calculate_market_regime


def test_market_regime_combines_three_independent_components():
    result = calculate_market_regime(
        MarketRegimeInput(
            "above_moving_averages",
            68.0,
            100,
            18,
            3,
            82.0,
        )
    )
    assert result.phase == "hot"
    assert result.score == 3
    assert result.available_components == 3
    assert result.coverage_pct == 100.0


def test_market_regime_excludes_low_coverage_limit_component():
    result = calculate_market_regime(
        MarketRegimeInput("below_moving_averages", 32.0, 100, 0, 20, 12.0)
    )
    assert result.phase == "risk_off"
    assert result.score == -2
    assert result.component_scores["price_limit_pressure"] is None
    assert result.coverage_pct == pytest.approx(200 / 3)


def test_market_regime_requires_two_components_and_does_not_impute():
    result = calculate_market_regime(
        MarketRegimeInput("no_data", None, 0, 0, 0, None)
    )
    assert result.phase == "insufficient_data"
    assert result.score is None
    assert result.available_components == 0
    assert result.coverage_pct == 0


@pytest.mark.parametrize(
    "data",
    [
        MarketRegimeInput("mixed", 101, 0, 0, 0, None),
        MarketRegimeInput("mixed", 50, 1, 2, 0, 100),
        MarketRegimeInput("mixed", 50, 0, -1, 0, 100),
    ],
)
def test_market_regime_rejects_invalid_component_values(data):
    with pytest.raises(ValueError):
        calculate_market_regime(data)
