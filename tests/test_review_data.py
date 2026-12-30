"""Tests for Tencent quote parsing and Eastmoney rate-limit handling."""

from __future__ import annotations

from agu.free_data_importers import _is_rate_limit_error
from agu.review_data import fetch_tencent_quotes, parse_tencent_payload


def _sample_line(code: str, name: str, sym: str, price: str, prev: str, open_p: str) -> str:
    fields = [""] * 48
    fields[1] = name
    fields[2] = sym
    fields[3] = price
    fields[4] = prev
    fields[5] = open_p
    fields[30] = "20261229150000"
    fields[32] = "2.50"
    fields[33] = "10.50"
    fields[34] = "9.80"
    fields[37] = "12345"  # 万元
    fields[38] = "3.21"
    fields[44] = "250.5"
    fields[45] = "300.0"
    return f'v_{code}="' + "~".join(fields) + '";'


def test_parse_tencent_payload() -> None:
    payload = "\n".join(
        [
            _sample_line("sh600519", "贵州茅台", "600519", "1532.00", "1528.00", "1528.00"),
            _sample_line("sz000001", "平安银行", "000001", "12.14", "12.08", "12.07"),
            'v_invalid="bad";',
        ]
    )
    quotes = parse_tencent_payload(payload)
    assert len(quotes) == 2
    assert quotes[0].instrument_id == "600519.SH"
    assert quotes[0].price == 1532.0
    assert quotes[0].turnover == 12345 * 10000.0
    assert quotes[0].float_mv == 250.5
    assert quotes[1].instrument_id == "000001.SZ"


def test_fetch_tencent_quotes_returns_partial_on_error() -> None:
    calls = 0

    def fake_get(url: str) -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("network down")
        return _sample_line("sh600519", "贵州茅台", "600519", "1532.00", "1528.00", "1528.00")

    quotes = fetch_tencent_quotes(["600519.SH", "000001.SZ"], fetcher=fake_get, batch_size=1)
    assert len(quotes) == 1
    assert quotes[0].instrument_id == "600519.SH"


def test_rate_limit_detection() -> None:
    class Push2RateLimitError(RuntimeError):
        pass

    assert _is_rate_limit_error(Push2RateLimitError("blocked")) is True
    assert _is_rate_limit_error(RuntimeError("当前 IP 被临时限流")) is True
    assert _is_rate_limit_error(RuntimeError("timeout")) is False


def test_parse_tencent_klines() -> None:
    import json

    from agu.review_data import parse_tencent_klines

    payload = json.dumps(
        {
            "data": {
                "sh600519": {
                    "day": [
                        ["2026-12-29", "1528.00", "1532.00", "1542.00", "1523.00", "23102.00"],
                    ]
                }
            }
        }
    )
    rows = parse_tencent_klines(payload, "sh600519", is_index=False)
    assert len(rows) == 1
    d, op, hi, lo, cl, vol, to = rows[0]
    assert d.isoformat() == "2026-12-29"
    assert vol == 2310200
    assert to == cl * vol


def test_parse_tencent_minute_payload() -> None:
    import json

    from agu.review_data import parse_tencent_minute_payload

    payload = json.dumps(
        {
            "data": {
                "sz002212": {
                    "data": {
                        "date": "20261230",
                        "data": [
                            "0930 10.00 100 100000.00",
                            "0931 10.20 300 304000.00",
                        ],
                    },
                    "qt": {"sz002212": ["51", "天融信", "002212", "10.20", "10.00"]},
                }
            }
        }
    )
    res = parse_tencent_minute_payload(payload, "sz002212")
    assert res["name"] == "天融信"
    assert res["prev_close"] == 10.0
    assert len(res["points"]) == 2
    assert res["points"][1]["time"] == "09:31"
    assert res["points"][1]["volume_lots"] == 200
    assert res["points"][1]["pct_change"] == 2.0


def test_fetch_sina_live_concepts() -> None:
    import json

    from agu.review_data import fetch_sina_live_concepts

    raw = "var S_Finance_bankuai_class = " + json.dumps(
        {
            "gn_a": "gn_a,题材A,10,10.0,0.5,3.50,1000,500000000,sh600001,10.00,11.0,1.0,龙头A",
            "gn_b": "gn_b,题材B,10,10.0,0.1,1.20,1000,200000000,sz000001,5.00,10.5,0.5,龙头B",
        }
    )
    boards = fetch_sina_live_concepts(fetcher=lambda _u: raw)
    assert [b["sector_name"] for b in boards] == ["题材A", "题材B"]
    assert boards[0]["live_rank"] == 1
    assert boards[0]["leader_id"] == "600001.SH"
    assert boards[0]["turnover_yi"] == 5.0


def test_intraday_checkpoint_and_fast_snapshot_sync(tmp_path) -> None:
    from datetime import UTC, date, datetime

    from agu.config import Settings
    from agu.review_data import (
        _is_post_close_sync,
        backfill_missing_list_dates,
        sync_sina_trade_calendar,
        sync_tencent_daily_snapshot_bars,
    )
    from agu.storage import initialize_database

    # 10:45 CST (02:45 UTC) is NOT post-close; 15:10 CST (07:10 UTC) IS post-close
    assert (
        _is_post_close_sync(datetime(2026, 12, 30, 2, 45, tzinfo=UTC), date(2026, 12, 30)) is False
    )
    assert (
        _is_post_close_sync(datetime(2026, 12, 30, 7, 10, tzinfo=UTC), date(2026, 12, 30)) is True
    )

    settings = Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)
    conn = initialize_database(settings)
    try:
        conn.execute(
            """
            INSERT INTO instrument_master (
                instrument_id, symbol, exchange, name, instrument_type, list_date, status, source
            ) VALUES ('600519.SH', '600519', 'SH', '贵州茅台', 'stock', NULL, 'active', 'test')
            """
        )
        sample = _sample_line(
            "sh600519", "贵州茅台", "600519", "1568.00", "1532.00", "1531.88"
        ).replace("20261229150000", "20261230150000")
        res = sync_tencent_daily_snapshot_bars(
            conn,
            trade_date=None,
            instrument_ids=["600519.SH"],
            index_ids=(),
            fetcher=lambda _u: sample,
        )
        assert res["trade_date"] == "2026-12-30"
        assert res["bars_saved"] == 1
        assert res["stock_versions_added"] == 1

        filled = backfill_missing_list_dates(conn)
        assert filled == 1

        cal_res = sync_sina_trade_calendar(
            conn,
            start_year=2026,
            end_year=2026,
            exchanges=("SH",),
            open_dates={date(2026, 12, 29), date(2026, 12, 30)},
        )
        assert cal_res["rows_upserted"] == 365
    finally:
        conn.close()
