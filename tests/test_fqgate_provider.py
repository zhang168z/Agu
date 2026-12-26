from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from agu.providers import (
    FQGATE_PROVIDER_ID,
    FqgateApiError,
    FqgateDisabledError,
    FqgateHttpClient,
    FqgateMarketDataProvider,
    FqgateSettings,
    FqgateUnavailableError,
    normalize_fqgate_base_url,
    to_agu_instrument_id,
    to_fqgate_index_security,
    to_fqgate_security,
)
from agu.providers.fqgate import FqgateHttpRequest, FqgateHttpResponse


def _make_response(
    payload: object,
    *,
    status_code: int = 200,
    received_at: datetime | None = None,
) -> FqgateHttpResponse:
    ts = received_at or datetime(2026, 12, 26, 8, 30, 0, tzinfo=UTC)
    return FqgateHttpResponse(
        status_code=status_code,
        body=json.dumps(payload),
        received_at=ts,
    )


def test_normalize_base_url_enforces_loopback_http_only() -> None:
    assert normalize_fqgate_base_url("http://127.0.0.1:17281/") == "http://127.0.0.1:17281"
    assert (
        normalize_fqgate_base_url("http://localhost:18000/docs?x=1")
        == "http://localhost:18000"
    )
    assert normalize_fqgate_base_url("http://[::1]:17281/v2") == "http://[::1]:17281"

    for invalid in (
        "",
        "https://127.0.0.1:17281",
        "http://192.168.1.10:17281",
        "http://example.com:17281",
        "http://user:pass@127.0.0.1:17281",
    ):
        with pytest.raises(ValueError):
            normalize_fqgate_base_url(invalid)


def test_security_mapping_distinguishes_sh_and_sz_and_rejects_ambiguous_codes() -> None:
    agu_id, sec = to_fqgate_security("600519.SH")
    assert agu_id == "600519.SH"
    assert (sec.market, sec.code) == ("XSHG", "600519")

    idx_id, idx_sec = to_fqgate_security("000001.SH")
    assert idx_id == "000001.SH"
    assert (idx_sec.market, idx_sec.code) == ("XSHG", "000001")

    stk_id, stk_sec = to_fqgate_security("000001.SZ")
    assert stk_id == "000001.SZ"
    assert (stk_sec.market, stk_sec.code) == ("XSHE", "000001")

    assert to_fqgate_security("XSHG:000300")[0] == "000300.SH"
    assert to_fqgate_security("XSHE000001")[0] == "000001.SZ"
    bj_id, bj_sec = to_fqgate_security("920566.BJ")
    assert bj_id == "920566.BJ"
    assert (bj_sec.market, bj_sec.code) == ("XBEI", "920566")
    assert to_fqgate_security("XBEI:920566")[0] == "920566.BJ"
    assert to_agu_instrument_id("XSHG", "600000") == "600000.SH"
    assert to_agu_instrument_id("XSHE", "300750") == "300750.SZ"
    assert to_agu_instrument_id("XBEI", "920566") == "920566.BJ"

    with pytest.raises(ValueError, match="ambiguous"):
        to_fqgate_security("000001")
    with pytest.raises(ValueError, match="not supported"):
        to_fqgate_security("123456.HK")


def test_index_mapping_uses_verified_tonghuashun_codes_and_fails_closed() -> None:
    assert to_fqgate_index_security("000001.SH")[1].code == "1A0001"
    assert to_fqgate_index_security("000300.SH")[1].code == "1B0300"
    assert to_fqgate_index_security("000016.SH")[1].code == "1B0016"
    assert to_fqgate_index_security("000688.SH")[1].code == "1B0688"
    assert to_fqgate_index_security("000852.SH")[1].code == "1B0852"
    assert to_fqgate_index_security("000905.SH")[1].code == "1B0905"
    assert to_fqgate_index_security("XSHG:1B0300")[0] == "000300.SH"
    sz_id, sz_sec = to_fqgate_index_security("399001.SZ")
    assert sz_id == "399001.SZ"
    assert (sz_sec.market, sz_sec.code) == ("XSHE", "399001")

    with pytest.raises(ValueError, match="ambiguous"):
        to_fqgate_index_security("000300")
    with pytest.raises(ValueError, match="Unmapped"):
        to_fqgate_index_security("000999.SH")


def test_provider_is_disabled_by_default_and_fails_closed() -> None:
    calls: list[FqgateHttpRequest] = []

    def transport(req: FqgateHttpRequest) -> FqgateHttpResponse:
        calls.append(req)
        return _make_response({"status": "ready"})

    client = FqgateHttpClient(transport=transport, min_interval_ms=0)
    provider = FqgateMarketDataProvider(FqgateSettings(), client=client)
    assert provider.terms.provider_id == FQGATE_PROVIDER_ID
    assert provider.terms.enabled is False

    # Health probe is allowed before opt-in for diagnostics.
    health = provider.check_health()
    assert health.ready is True
    assert health.status == "ready"
    assert len(calls) == 1

    with pytest.raises(FqgateDisabledError):
        list(
            provider.fetch_daily_bars(
                date(2026, 12, 1),
                date(2026, 12, 26),
                ["600519.SH"],
            )
        )
    with pytest.raises(FqgateDisabledError):
        list(
            provider.fetch_index_bars(
                date(2026, 12, 1),
                date(2026, 12, 26),
                ["000300.SH"],
            )
        )
    with pytest.raises(FqgateDisabledError):
        provider.fetch_realtime_quotes(["600519.SH"])
    with pytest.raises(FqgateDisabledError):
        provider.search_instruments("茅台")
    assert len(calls) == 1


def test_health_check_supports_enveloped_and_non_ready_responses() -> None:
    responses = [
        _make_response({"code": 0, "message": "ok", "data": {"status": "ready"}}),
        _make_response({"status": "starting"}),
    ]
    client = FqgateHttpClient(transport=lambda _req: responses.pop(0), min_interval_ms=0)
    provider = FqgateMarketDataProvider(FqgateSettings(enabled=False), client=client)

    assert provider.check_health().ready is True
    degraded = provider.check_health()
    assert degraded.ready is False
    assert degraded.status == "starting"


def test_fetch_daily_and_index_bars_send_unadjusted_and_preserve_utc_asof() -> None:
    captured: list[tuple[FqgateHttpRequest, dict[str, object]]] = []
    fetched_at = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)

    def transport(req: FqgateHttpRequest) -> FqgateHttpResponse:
        body = json.loads(req.body.decode("utf-8")) if req.body else {}
        captured.append((req, body))
        return _make_response(
            {
                "code": 0,
                "message": "ok",
                "data": {
                    "items": [
                        {
                            "trading_date": "2026-12-23",
                            "open": 10.0,
                            "high": 10.5,
                            "low": 9.8,
                            "close": 10.2,
                            "volume": 1000.0,
                            "transaction_amount": 10200.5,
                        },
                        {
                            # Zero-price placeholder row should be skipped safely.
                            "trading_date": "2026-12-24",
                            "open": 0,
                            "high": 0,
                            "low": 0,
                            "close": 0,
                            "volume": 0,
                        },
                        {
                            # Outside requested end_date should be filtered out.
                            "trading_date": "2026-12-26",
                            "open": 11,
                            "high": 11.2,
                            "low": 10.9,
                            "close": 11.0,
                            "volume": 500,
                        },
                    ]
                },
            },
            received_at=fetched_at,
        )

    client = FqgateHttpClient(transport=transport, min_interval_ms=0)
    provider = FqgateMarketDataProvider(FqgateSettings(enabled=True), client=client)

    bars = list(
        provider.fetch_daily_bars(
            date(2026, 12, 20),
            date(2026, 12, 25),
            ["600519.SH"],
        )
    )
    assert len(bars) == 1
    assert bars[0].instrument_id == "600519.SH"
    assert bars[0].trade_date == date(2026, 12, 23)
    assert bars[0].open == Decimal("10.0")
    assert bars[0].close == Decimal("10.2")
    assert bars[0].volume == 1000
    assert bars[0].turnover == Decimal("10200.5")
    assert bars[0].source_asof == fetched_at
    assert provider.last_fetch_diagnostics is not None
    assert provider.last_fetch_diagnostics.placeholder_rows_skipped == 1

    req, body = captured[0]
    assert req.url == "http://127.0.0.1:17281/v2/market/bars"
    assert body["adjustment"] == "none"
    assert body["interval"] == "day"
    assert body["security"] == {"market": "XSHG", "code": "600519"}
    assert body["range"] == {
        "type": "date_range",
        "start_date": "2026-12-20",
        "end_date": "2026-12-25",
    }

    idx_bars = list(
        provider.fetch_index_bars(
            date(2026, 12, 20),
            date(2026, 12, 25),
            ["000300.SH"],
        )
    )
    assert len(idx_bars) == 1
    assert idx_bars[0].index_id == "000300.SH"
    assert idx_bars[0].source_asof == fetched_at
    assert captured[1][1]["security"] == {"market": "XSHG", "code": "1B0300"}
    assert captured[1][1]["adjustment"] == "none"


def test_http_client_retries_transient_errors_and_surfaces_api_errors() -> None:
    attempts = 0

    def flaky_transport(_req: FqgateHttpRequest) -> FqgateHttpResponse:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise FqgateUnavailableError("connection reset")
        return _make_response({"code": 0, "message": "ok", "data": {"items": []}})

    sleeps: list[float] = []
    client = FqgateHttpClient(
        transport=flaky_transport,
        min_interval_ms=0,
        max_retries=1,
        sleeper=sleeps.append,
    )
    provider = FqgateMarketDataProvider(FqgateSettings(enabled=True), client=client)
    assert provider.fetch_realtime_quotes(["600519.SH"]) == ()
    assert attempts == 2
    assert len(sleeps) == 1

    err_client = FqgateHttpClient(
        transport=lambda _req: _make_response(
            {"code": 4031, "message": "permission denied", "data": None}
        ),
        min_interval_ms=0,
        max_retries=0,
    )
    err_provider = FqgateMarketDataProvider(FqgateSettings(enabled=True), client=err_client)
    with pytest.raises(FqgateApiError, match="permission denied"):
        err_provider.search_instruments("贵州茅台")


def test_search_and_realtime_quotes_parse_standard_envelopes() -> None:
    def transport(req: FqgateHttpRequest) -> FqgateHttpResponse:
        if req.url.startswith("http://127.0.0.1:17281/v2/instruments/search"):
            if "market=" not in req.url or "market=XSHG" in req.url:
                return _make_response(
                    {
                        "code": 0,
                        "message": "ok",
                        "data": {
                            "items": [
                                {
                                    "security": {"market": "XSHG", "code": "600519"},
                                    "name": "贵州茅台",
                                }
                            ]
                        },
                    }
                )
            return _make_response({"code": 0, "message": "ok", "data": {"items": []}})
        return _make_response(
            {
                "code": 0,
                "message": "ok",
                "data": {
                    "items": [
                        {
                            "security": {"market": "XSHG", "code": "600519"},
                            "security_name": "贵州茅台",
                            "previous_close": 1500,
                            "open": 1505,
                            "high": 1520,
                            "low": 1498,
                            "latest": 1512.5,
                            "volume": 25000,
                            "transaction_amount": 37812500,
                        }
                    ]
                },
            }
        )

    client = FqgateHttpClient(transport=transport, min_interval_ms=0)
    provider = FqgateMarketDataProvider(FqgateSettings(enabled=True), client=client)

    matches = provider.search_instruments("茅台")
    assert len(matches) == 1
    assert matches[0].instrument_id == "600519.SH"
    assert matches[0].name == "贵州茅台"

    quotes = provider.fetch_realtime_quotes(["600519.SH"])
    assert len(quotes) == 1
    assert quotes[0].instrument_id == "600519.SH"
    assert quotes[0].latest == Decimal("1512.5")
    assert quotes[0].volume == 25000


def test_realtime_quotes_default_single_security_and_group_by_market() -> None:
    sent_batches: list[list[dict[str, str]]] = []

    def transport(req: FqgateHttpRequest) -> FqgateHttpResponse:
        body = json.loads(req.body.decode("utf-8")) if req.body else {}
        secs = body["securities"]
        sent_batches.append(secs)
        return _make_response(
            {
                "code": 0,
                "message": "ok",
                "data": {
                    "items": [
                        {
                            "security": sec,
                            "security_name": sec["code"],
                            "latest": 10.0,
                            "volume": 100,
                        }
                        for sec in secs
                    ]
                },
            }
        )

    # Default quote_batch_size=1 splits mixed-market IDs into 3 single-security calls.
    default_client = FqgateHttpClient(transport=transport, min_interval_ms=0)
    default_provider = FqgateMarketDataProvider(FqgateSettings(enabled=True), client=default_client)
    res_single = default_provider.fetch_realtime_quotes(["600519.SH", "000001.SZ", "920566.BJ"])
    assert len(res_single) == 3
    assert len(sent_batches) == 3
    assert all(len(batch) == 1 for batch in sent_batches)

    # Larger quote_batch_size still groups strictly by market.
    sent_batches.clear()
    grouped_client = FqgateHttpClient(transport=transport, min_interval_ms=0)
    grouped_provider = FqgateMarketDataProvider(
        FqgateSettings(enabled=True, quote_batch_size=2), client=grouped_client
    )
    res_grouped = grouped_provider.fetch_realtime_quotes(
        ["600519.SH", "000001.SZ", "600000.SH", "601318.SH", "920566.BJ"]
    )
    assert len(res_grouped) == 5
    assert sent_batches == [
        [{"market": "XSHG", "code": "600519"}, {"market": "XSHG", "code": "600000"}],
        [{"market": "XSHG", "code": "601318"}],
        [{"market": "XSHE", "code": "000001"}],
        [{"market": "XBEI", "code": "920566"}],
    ]


def test_fetch_instrument_catalog_and_trading_calendar() -> None:
    def transport(req: FqgateHttpRequest) -> FqgateHttpResponse:
        if "catalog=mainland_stock" in req.url:
            return _make_response(
                {
                    "code": 0,
                    "message": "ok",
                    "data": {
                        "items": [
                            {
                                "security": {"market": "XSHG", "code": "600519"},
                                "name": "贵州茅台",
                                "asset_type": "equity",
                            },
                            {
                                "security": {"market": "XSHE", "code": "000001"},
                                "name": "平安银行",
                                "asset_type": "equity",
                            },
                        ]
                    },
                }
            )
        if "catalog=beijing_stock" in req.url:
            return _make_response(
                {
                    "code": 0,
                    "message": "ok",
                    "data": {
                        "items": [
                            {
                                "security": {"market": "XBEI", "code": "920566"},
                                "name": "梓橦宫",
                                "asset_type": "equity",
                            }
                        ]
                    },
                }
            )
        if "/v2/market/calendars/trading-days" in req.url:
            return _make_response(
                {
                    "code": 0,
                    "message": "ok",
                    "data": {
                        "items": [
                            {"market": "XSHG", "trading_date": "2026-12-18"},
                            {"market": "XSHG", "trading_date": "2026-12-21"},
                            {"market": "XSHG", "trading_date": "2026-12-22"},
                        ]
                    },
                }
            )
        raise AssertionError(f"Unexpected URL: {req.url}")

    client = FqgateHttpClient(transport=transport, min_interval_ms=0)
    provider = FqgateMarketDataProvider(FqgateSettings(enabled=True), client=client)

    instruments = list(provider.fetch_instrument_catalog())
    assert [i.instrument_id for i in instruments] == ["600519.SH", "000001.SZ", "920566.BJ"]
    assert instruments[2].exchange == "BJ"
    assert instruments[0].list_date is None

    sessions = list(
        provider.fetch_trading_calendar(
            date(2026, 12, 19), date(2026, 12, 22), exchanges=("SH",)
        )
    )
    assert [(s.trade_date, s.is_open, s.previous_trade_date) for s in sessions] == [
        (date(2026, 12, 19), False, date(2026, 12, 18)),
        (date(2026, 12, 20), False, date(2026, 12, 18)),
        (date(2026, 12, 21), True, date(2026, 12, 18)),
        (date(2026, 12, 22), True, date(2026, 12, 21)),
    ]

    with pytest.raises(ValueError, match="SH and SZ"):
        list(
            provider.fetch_trading_calendar(
                date(2026, 12, 19), date(2026, 12, 22), exchanges=("BJ",)
            )
        )
