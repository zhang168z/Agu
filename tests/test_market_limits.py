from decimal import Decimal

import pytest

from agu.market_limits import InstrumentLimitState, summarize_market_limits
from agu.price_limits import LimitState


def test_market_limit_summary_keeps_unknown_out_of_known_denominator():
    rows = [
        InstrumentLimitState("A", LimitState.ONE_WORD_LIMIT_UP, 1),
        InstrumentLimitState("B", LimitState.LIMIT_UP, 1),
        InstrumentLimitState("C", LimitState.TOUCHED_UP_UNSEALED, 1),
        InstrumentLimitState("D", LimitState.UNKNOWN, 1),
        InstrumentLimitState("E", LimitState.LIMIT_DOWN),
    ]
    result = summarize_market_limits(rows)
    assert result.observed_count == 5
    assert result.known_count == 4
    assert result.unknown_count == 1
    assert result.limit_up_count == 2
    assert result.one_word_limit_up_count == 1
    assert result.touched_up_unsealed_count == 1
    assert result.limit_down_count == 1
    assert result.promotion_sample_count == 3
    assert result.promoted_count == 2
    assert result.promotion_rate_pct == Decimal("66.66666666666666666666666667")
    assert result.coverage_pct == Decimal("80.0")


def test_empty_and_duplicate_universe_are_not_misrepresented():
    assert summarize_market_limits([]).coverage_pct is None
    with pytest.raises(ValueError):
        summarize_market_limits(
            [
                InstrumentLimitState("A", LimitState.NORMAL),
                InstrumentLimitState("A", LimitState.NORMAL),
            ]
        )
