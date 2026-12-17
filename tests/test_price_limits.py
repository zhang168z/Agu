from datetime import date,datetime
from decimal import Decimal
import pytest
from agu.price_limits import LimitState,PriceLimitRule,StreakObservation,calculate_limit_up_streaks,observe_daily_limit,select_rule

def make_rule(pct="0.10",asof="2026-12-17T08:00:00+00:00"):
    return PriceLimitRule("SZ","MAIN","NORMAL",date(2023,4,10),None,Decimal(pct),5,Decimal("0.01"),"official-fixture",datetime.fromisoformat(asof))

def test_rule_selection_respects_availability_cutoff():
    old=make_rule(asof="2026-12-16T08:00:00+00:00")
    new=make_rule("0.20")
    assert select_rule([old,new],exchange="SZ",board="MAIN",security_status="NORMAL",trade_date=date(2026,12,17),asof=datetime.fromisoformat("2026-12-16T23:59:00+00:00"))==old

def test_tick_rounding_and_limit_close():
    x=observe_daily_limit(make_rule(),trade_date=date(2026,12,17),listing_session=20,previous_close=Decimal("10.03"),open_price=Decimal("10.50"),high=Decimal("11.03"),low=Decimal("10.50"),close=Decimal("11.03"))
    assert x.upper_price==Decimal("11.03") and x.state==LimitState.LIMIT_UP

def test_one_word_and_intraday_touch_are_distinct():
    args=dict(trade_date=date(2026,12,17),listing_session=20,previous_close=Decimal("10"))
    one=observe_daily_limit(make_rule(),**args,open_price=Decimal("11"),high=Decimal("11"),low=Decimal("11"),close=Decimal("11"))
    touch=observe_daily_limit(make_rule(),**args,open_price=Decimal("10.5"),high=Decimal("11"),low=Decimal("10.4"),close=Decimal("10.8"))
    assert one.state==LimitState.ONE_WORD_LIMIT_UP
    assert touch.state==LimitState.TOUCHED_UP_UNSEALED

def test_listing_window_and_missing_age_fail_closed():
    args=dict(trade_date=date(2026,12,17),previous_close=Decimal("10"),open_price=Decimal("12"),high=Decimal("13"),low=Decimal("11"),close=Decimal("12.5"))
    assert observe_daily_limit(make_rule(),listing_session=3,**args).state==LimitState.NO_LIMIT
    assert observe_daily_limit(make_rule(),listing_session=None,**args).state==LimitState.UNKNOWN

def test_missing_rule_and_invalid_ohlc():
    args=dict(trade_date=date(2026,12,17),listing_session=20,previous_close=Decimal("10"),open_price=Decimal("10"),high=Decimal("10"),low=Decimal("10"),close=Decimal("10"))
    assert observe_daily_limit(None,**args).state==LimitState.UNKNOWN
    with pytest.raises(ValueError):
        observe_daily_limit(make_rule(),**{**args,"high":Decimal("9"),"low":Decimal("9")})

def test_streaks_are_session_ordered_and_unknown_breaks_certainty():
    d=lambda n:date(2026,12,n)
    rows=[StreakObservation(d(17),LimitState.LIMIT_UP),StreakObservation(d(15),LimitState.LIMIT_UP),StreakObservation(d(16),LimitState.ONE_WORD_LIMIT_UP),StreakObservation(d(18),LimitState.UNKNOWN),StreakObservation(date(2026,12,21),LimitState.LIMIT_UP)]
    result=calculate_limit_up_streaks(rows)
    assert [result[d(n)] for n in (15,16,17)]==[1,2,3]
    assert result[d(18)] is None and result[date(2026,12,21)] is None

def test_naive_source_timestamp_rejected():
    with pytest.raises(ValueError):
        PriceLimitRule("SZ","MAIN","NORMAL",date(2023,4,10),None,Decimal("0.1"),5,Decimal("0.01"),"fixture",datetime(2026,12,17))
