"""Point-in-time free data importers for price-limit rules, BaoStock, and AkShare.

Design invariants:
- Never fabricate announcement dates: BaoStock financial rows missing valid
  ``pubDate`` are dropped and counted rather than approximated from ``statDate``.
- Never backdate current snapshots: AkShare sector constituents use
  ``effective_from = capture_date`` (Asia/Shanghai) so historical queries do not
  leak future membership.
- Archive normalized CSV snapshots under ``<AGU_DATA_DIR>/archives/`` before
  committing into DuckDB.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import duckdb

from agu.config import Settings
from agu.financial_reports import FinancialReport, ingest_financial_reports
from agu.price_limits import PriceLimitRule, import_price_limit_rules
from agu.providers.eastmoney_basic import fetch_bj_listing_dates
from agu.reference_data import (
    Instrument,
    InstrumentClassification,
    import_instrument_classifications,
    import_instruments,
)
from agu.sector_data import (
    Sector,
    SectorBar,
    SectorMembership,
    import_sector_bars,
    import_sector_memberships,
    import_sectors,
)

_SHANGHAI_TZ = timezone(timedelta(hours=8))


def _archive_csv(
    archive_dir: Path,
    filename: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[object]],
) -> str:
    archive_dir.mkdir(parents=True, exist_ok=True)
    path = archive_dir / filename
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for row in rows:
            writer.writerow(["" if v is None else str(v) for v in row])
    return str(path)


def _safe_decimal(raw: object, *, scale: Decimal = Decimal("1")) -> Decimal | None:
    if raw is None:
        return None
    text = str(raw).strip().replace(",", "")
    if not text or text.lower() in {"nan", "none", "null", "--", "-"}:
        return None
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite():
        return None
    return value * scale


def _safe_date(raw: object) -> date | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def classify_board_and_status(instrument_id: str, exchange: str, name: str) -> tuple[str, str]:
    """Classify A-share board and current risk-warning status from code and name."""
    code = instrument_id.split(".", 1)[0].strip()
    ex = exchange.strip().upper()
    if ex == "BJ":
        board = "BSE"
    elif ex == "SH" and code.startswith(("688", "689")):
        board = "STAR"
    elif ex == "SZ" and code.startswith(("300", "301")):
        board = "CHINEXT"
    else:
        board = "MAIN"

    upper_name = name.strip().upper()
    if upper_name.startswith(("*ST", "S*ST")):
        status = "*ST"
    elif upper_name.startswith(("ST", "SST")):
        status = "ST"
    else:
        status = "NORMAL"
    return board, status


def build_standard_a_share_price_limit_rules(source_asof: datetime) -> list[PriceLimitRule]:
    """Build standard SSE/SZSE/BSE daily price-limit rules with documented dates."""
    if source_asof.tzinfo is None:
        raise ValueError("source_asof must be timezone-aware")
    src = "exchange_rules_standard"
    tick = Decimal("0.01")
    rules: list[PriceLimitRule] = [
        # SSE Main Board (pre-registration: no 5-day no-limit rule; post 2023-04-10: 5 days)
        PriceLimitRule("SH", "MAIN", "NORMAL", date(1996, 12, 16), date(2023, 4, 9),
                       Decimal("0.10"), 0, tick, src, source_asof),
        PriceLimitRule("SH", "MAIN", "NORMAL", date(2023, 4, 10), None,
                       Decimal("0.10"), 5, tick, src, source_asof),
        PriceLimitRule("SH", "MAIN", "ST", date(1998, 4, 22), None,
                       Decimal("0.05"), 0, tick, src, source_asof),
        PriceLimitRule("SH", "MAIN", "*ST", date(2003, 5, 8), None,
                       Decimal("0.05"), 0, tick, src, source_asof),
        # SSE STAR Market
        PriceLimitRule("SH", "STAR", "NORMAL", date(2019, 7, 22), None,
                       Decimal("0.20"), 5, tick, src, source_asof),
        PriceLimitRule("SH", "STAR", "ST", date(2019, 7, 22), None,
                       Decimal("0.20"), 0, tick, src, source_asof),
        PriceLimitRule("SH", "STAR", "*ST", date(2019, 7, 22), None,
                       Decimal("0.20"), 0, tick, src, source_asof),
        # SZSE Main Board (pre-registration vs post 2023-04-10)
        PriceLimitRule("SZ", "MAIN", "NORMAL", date(1996, 12, 16), date(2023, 4, 9),
                       Decimal("0.10"), 0, tick, src, source_asof),
        PriceLimitRule("SZ", "MAIN", "NORMAL", date(2023, 4, 10), None,
                       Decimal("0.10"), 5, tick, src, source_asof),
        PriceLimitRule("SZ", "MAIN", "ST", date(1998, 4, 22), None,
                       Decimal("0.05"), 0, tick, src, source_asof),
        PriceLimitRule("SZ", "MAIN", "*ST", date(2003, 5, 8), None,
                       Decimal("0.05"), 0, tick, src, source_asof),
        # SZSE ChiNext (pre-reform 10%/5%, post-registration reform 2020-08-24: 20%)
        PriceLimitRule("SZ", "CHINEXT", "NORMAL", date(2009, 10, 30), date(2020, 8, 23),
                       Decimal("0.10"), 0, tick, src, source_asof),
        PriceLimitRule("SZ", "CHINEXT", "ST", date(2009, 10, 30), date(2020, 8, 23),
                       Decimal("0.05"), 0, tick, src, source_asof),
        PriceLimitRule("SZ", "CHINEXT", "*ST", date(2009, 10, 30), date(2020, 8, 23),
                       Decimal("0.05"), 0, tick, src, source_asof),
        PriceLimitRule("SZ", "CHINEXT", "NORMAL", date(2020, 8, 24), None,
                       Decimal("0.20"), 5, tick, src, source_asof),
        PriceLimitRule("SZ", "CHINEXT", "ST", date(2020, 8, 24), None,
                       Decimal("0.20"), 0, tick, src, source_asof),
        PriceLimitRule("SZ", "CHINEXT", "*ST", date(2020, 8, 24), None,
                       Decimal("0.20"), 0, tick, src, source_asof),
        # BSE (30%)
        PriceLimitRule("BJ", "BSE", "NORMAL", date(2021, 11, 15), None,
                       Decimal("0.30"), 1, tick, src, source_asof),
        PriceLimitRule("BJ", "BSE", "ST", date(2021, 11, 15), None,
                       Decimal("0.30"), 0, tick, src, source_asof),
        PriceLimitRule("BJ", "BSE", "*ST", date(2021, 11, 15), None,
                       Decimal("0.30"), 0, tick, src, source_asof),
    ]
    return rules


def board_effective_start_date(
    exchange: str,
    board: str,
    listing_date: date | None = None,
) -> date:
    """Return the earliest structurally valid effective date for a static code-rule board.

    Uses the exchange board's modern price-limit regime start date, clamped forward to
    ``listing_date`` when known. Only board affiliation is inferred here; dynamic ST/*ST
    risk-warning status is kept strictly in the current-date snapshot row.
    """
    ex = exchange.strip().upper()
    bd = board.strip().upper()
    if ex == "SH" and bd == "STAR":
        base = date(2019, 7, 22)
    elif ex == "SZ" and bd == "CHINEXT":
        base = date(2020, 8, 24)
    elif ex == "BJ" and bd == "BSE":
        base = date(2021, 11, 15)
    else:
        base = date(1996, 12, 16)
    if listing_date is not None and listing_date > base:
        return listing_date
    return base


def seed_price_limit_rules_and_classifications(
    connection: duckdb.DuckDBPyConnection,
    settings: Settings,
    *,
    effective_from: date | None = None,
    backfill_historical_boards: bool = True,
    batch_id_prefix: str | None = None,
) -> dict[str, object]:
    """Archive and import standard price-limit rules plus current master classifications.

    When ``backfill_historical_boards`` is True (default), static code-rule board
    memberships (MAIN/STAR/CHINEXT/BSE) are also recorded for
    ``[board_effective_start_date, capture_date - 1]`` with ``security_status='NORMAL'``
    and source ``inferred_code_rule``. Dynamic ST/*ST status is stored only starting at
    ``capture_date`` under source ``agu_master_rules``.
    """
    now_utc = datetime.now(UTC)
    capture_date = effective_from or now_utc.astimezone(_SHANGHAI_TZ).date()
    prefix = batch_id_prefix or now_utc.strftime("rules-%Y%m%dT%H%M%SZ")
    archive_dir = settings.data_dir / "archives" / "reference"

    rules = build_standard_a_share_price_limit_rules(now_utc)
    rules_csv = _archive_csv(
        archive_dir,
        f"price_limit_rules_{capture_date.isoformat()}.csv",
        (
            "exchange",
            "board",
            "security_status",
            "effective_from",
            "effective_to",
            "limit_pct",
            "no_limit_first_sessions",
            "tick_size",
            "source",
            "source_asof",
        ),
        [
            (
                r.exchange,
                r.board,
                r.security_status,
                r.effective_from.isoformat(),
                "" if r.effective_to is None else r.effective_to.isoformat(),
                "" if r.limit_pct is None else str(r.limit_pct),
                r.no_limit_first_sessions,
                str(r.tick_size),
                r.source,
                r.source_asof.isoformat(),
            )
            for r in rules
        ],
    )
    rules_count = import_price_limit_rules(
        connection,
        rules,
        source="exchange_rules_standard",
        batch_id=f"{prefix}-price-limits",
    )

    master_rows = connection.execute(
        """
        SELECT instrument_id, exchange, name, list_date
        FROM instrument_master
        WHERE instrument_type = 'stock'
        ORDER BY instrument_id
        """
    ).fetchall()
    classifications: list[InstrumentClassification] = []
    historical_board_classifications: list[InstrumentClassification] = []
    for inst_id, exchange, name, list_date in master_rows:
        ex_str = str(exchange).upper()
        board, sec_status = classify_board_and_status(str(inst_id), ex_str, str(name))
        classifications.append(
            InstrumentClassification(
                instrument_id=str(inst_id),
                exchange=ex_str,
                board=board,
                security_status=sec_status,
                effective_from=capture_date,
                source_asof=now_utc,
                listing_date=list_date,
                effective_to=None,
            )
        )
        if backfill_historical_boards:
            hist_start = board_effective_start_date(ex_str, board, list_date)
            hist_end = capture_date - timedelta(days=1)
            if hist_start <= hist_end:
                historical_board_classifications.append(
                    InstrumentClassification(
                        instrument_id=str(inst_id),
                        exchange=ex_str,
                        board=board,
                        security_status="NORMAL",
                        effective_from=hist_start,
                        source_asof=now_utc,
                        listing_date=list_date,
                        effective_to=hist_end,
                    )
                )

    cls_csv = _archive_csv(
        archive_dir,
        f"instrument_classifications_{capture_date.isoformat()}.csv",
        (
            "instrument_id",
            "exchange",
            "board",
            "security_status",
            "effective_from",
            "effective_to",
            "listing_date",
            "source_asof",
            "source",
        ),
        [
            (
                c.instrument_id,
                c.exchange,
                c.board,
                c.security_status,
                c.effective_from.isoformat(),
                "" if c.effective_to is None else c.effective_to.isoformat(),
                "" if c.listing_date is None else c.listing_date.isoformat(),
                c.source_asof.isoformat(),
                "agu_master_rules",
            )
            for c in classifications
        ]
        + [
            (
                c.instrument_id,
                c.exchange,
                c.board,
                c.security_status,
                c.effective_from.isoformat(),
                "" if c.effective_to is None else c.effective_to.isoformat(),
                "" if c.listing_date is None else c.listing_date.isoformat(),
                c.source_asof.isoformat(),
                "inferred_code_rule",
            )
            for c in historical_board_classifications
        ],
    )
    cls_count = 0
    if classifications:
        cls_res = import_instrument_classifications(
            connection,
            classifications,
            source="agu_master_rules",
            batch_id=f"{prefix}-classifications",
        )
        cls_count = cls_res.rows_processed

    hist_cls_count = 0
    if historical_board_classifications:
        hist_cls_res = import_instrument_classifications(
            connection,
            historical_board_classifications,
            source="inferred_code_rule",
            batch_id=f"{prefix}-classifications-inferred-board",
        )
        hist_cls_count = hist_cls_res.rows_processed

    return {
        "rules_imported": rules_count,
        "rules_archive": rules_csv,
        "classifications_imported": cls_count,
        "historical_board_classifications_imported": hist_cls_count,
        "historical_board_source": "inferred_code_rule",
        "classifications_effective_from": capture_date.isoformat(),
        "classifications_archive": cls_csv,
    }


def _from_baostock_code(bs_code: str) -> str | None:
    """Convert ``sh.600519`` -> ``600519.SH``; return None for unrecognized prefixes."""
    parts = bs_code.strip().lower().split(".")
    if len(parts) != 2:
        return None
    prefix, symbol = parts
    if prefix == "sh":
        return f"{symbol}.SH"
    if prefix == "sz":
        return f"{symbol}.SZ"
    return None


def _default_baostock_basic_fetcher() -> list[dict[str, Any]]:
    import baostock as bs  # type: ignore[import-untyped]

    lg = bs.login()
    if lg.error_code != "0":
        raise RuntimeError(f"baostock login failed: {lg.error_msg}")
    try:
        rs = bs.query_stock_basic()
        if rs.error_code != "0":
            raise RuntimeError(f"baostock query_stock_basic failed: {rs.error_msg}")
        rows: list[dict[str, Any]] = []
        fields = list(rs.fields)
        while rs.next():
            vals = rs.get_row_data()
            rows.append(dict(zip(fields, vals, strict=False)))
        return rows
    finally:
        bs.logout()


def sync_instrument_lifespans(
    connection: duckdb.DuckDBPyConnection,
    settings: Settings,
    *,
    fetcher: Callable[[], list[dict[str, Any]]] | None = None,
    bj_fetcher: Callable[[Sequence[str]], dict[str, date | None]] | None = None,
    batch_id_prefix: str | None = None,
) -> dict[str, object]:
    """Backfill ``list_date`` and ``delist_date`` into ``instrument_master`` versions.

    Uses BaoStock ``query_stock_basic`` for SH/SZ stocks and Eastmoney ``f189``
    (via ``providers.eastmoney_basic``) for ``.BJ`` stocks missing ``list_date``.
    Missing dates remain ``None`` and are counted rather than fabricated.
    """
    now_utc = datetime.now(UTC)
    capture_date = now_utc.astimezone(_SHANGHAI_TZ).date()
    prefix = batch_id_prefix or now_utc.strftime("lifespans-%Y%m%dT%H%M%SZ")
    archive_dir = settings.data_dir / "archives" / "reference"

    master_rows = connection.execute(
        """
        SELECT instrument_id, symbol, exchange, name, instrument_type,
               status, list_date, delist_date
        FROM instrument_master
        WHERE instrument_type = 'stock'
        ORDER BY instrument_id
        """
    ).fetchall()

    basic_rows = (fetcher or _default_baostock_basic_fetcher)()
    bs_by_id: dict[str, tuple[date | None, date | None]] = {}
    for raw in basic_rows:
        row_type = str(raw.get("type", "")).strip()
        if row_type and row_type != "1":
            continue
        inst_id = _from_baostock_code(str(raw.get("code", "")))
        if not inst_id:
            continue
        ipo_date = _safe_date(raw.get("ipoDate"))
        out_date = _safe_date(raw.get("outDate"))
        bs_by_id[inst_id] = (ipo_date, out_date)

    bj_missing = [
        str(row[0])
        for row in master_rows
        if str(row[2]).upper() == "BJ" and row[6] is None and str(row[0]) not in bs_by_id
    ]
    bj_dates: dict[str, date | None] = {}
    if bj_missing:
        bj_dates = (bj_fetcher or fetch_bj_listing_dates)(bj_missing)

    updated_rows: list[Instrument] = []
    archive_rows: list[tuple[object, ...]] = []
    with_list_date_count = 0
    with_delist_date_count = 0
    missing_list_date_count = 0

    for inst_id, symbol, exchange, name, inst_type, status, cur_list, cur_delist in master_rows:
        key = str(inst_id)
        bs_list, bs_delist = bs_by_id.get(key, (None, None))
        new_list = bs_list if bs_list is not None else cur_list
        if new_list is None and key in bj_dates:
            new_list = bj_dates[key]
        new_delist = bs_delist if bs_delist is not None else cur_delist

        if new_list is not None:
            with_list_date_count += 1
        else:
            missing_list_date_count += 1
        if new_delist is not None:
            with_delist_date_count += 1

        if new_list != cur_list or new_delist != cur_delist:
            updated_rows.append(
                Instrument(
                    instrument_id=key,
                    symbol=str(symbol),
                    exchange=str(exchange),
                    name=str(name),
                    instrument_type=str(inst_type),
                    status=str(status),
                    source_asof=now_utc,
                    list_date=new_list,
                    delist_date=new_delist,
                )
            )
            archive_rows.append(
                (
                    key,
                    str(exchange),
                    str(name),
                    str(status),
                    "" if new_list is None else new_list.isoformat(),
                    "" if new_delist is None else new_delist.isoformat(),
                    now_utc.isoformat(),
                )
            )

    archive_path = _archive_csv(
        archive_dir,
        f"instrument_lifespans_{capture_date.isoformat()}.csv",
        ("instrument_id", "exchange", "name", "status", "list_date", "delist_date", "source_asof"),
        archive_rows,
    )

    if updated_rows:
        import_instruments(
            connection,
            updated_rows,
            source="baostock_stock_basic",
            batch_id=f"{prefix}-lifespans",
        )

    return {
        "total_stocks": len(master_rows),
        "updated_count": len(updated_rows),
        "with_list_date_count": with_list_date_count,
        "with_delist_date_count": with_delist_date_count,
        "missing_list_date_count": missing_list_date_count,
        "archive_path": archive_path,
    }


def to_baostock_code(instrument_id: str) -> str | None:
    """Convert ``600519.SH`` -> ``sh.600519``; return None for unsupported exchanges (.BJ)."""
    parts = instrument_id.strip().upper().split(".")
    if len(parts) != 2:
        return None
    symbol, exchange = parts
    if exchange == "SH":
        return f"sh.{symbol}"
    if exchange == "SZ":
        return f"sz.{symbol}"
    return None


def _period_basis_for_stat_date(stat_date: date) -> str:
    return "annual" if (stat_date.month == 12 and stat_date.day == 31) else "ytd"


def normalize_baostock_quarter_records(
    instrument_id: str,
    profit_rows: Sequence[dict[str, Any]],
    balance_rows: Sequence[dict[str, Any]],
    cashflow_rows: Sequence[dict[str, Any]],
    *,
    source_asof: datetime,
) -> tuple[list[FinancialReport], int]:
    """Normalize BaoStock quarterly rows into Agu ``FinancialReport`` objects.

    Strictly drops any row lacking a valid ISO ``pubDate`` so publication-time
    filtering never relies on approximated period-end dates.
    """
    reports: list[FinancialReport] = []
    dropped_missing_pubdate = 0

    net_profit_by_period: dict[date, Decimal] = {}
    for row in profit_rows:
        pub_date = _safe_date(row.get("pubDate"))
        stat_date = _safe_date(row.get("statDate"))
        if pub_date is None or stat_date is None:
            dropped_missing_pubdate += 1
            continue
        metrics: dict[str, Decimal | None] = {}
        revenue = _safe_decimal(row.get("MBRevenue"))
        net_profit = _safe_decimal(row.get("netProfit"))
        eps = _safe_decimal(row.get("epsTTM"))
        roe = _safe_decimal(row.get("roeAvg"), scale=Decimal("100"))
        gp_margin = _safe_decimal(row.get("gpMargin"), scale=Decimal("100"))
        np_margin = _safe_decimal(row.get("npMargin"), scale=Decimal("100"))
        if revenue is not None:
            metrics["revenue"] = revenue
        if net_profit is not None:
            metrics["net_profit"] = net_profit
            metrics["parent_net_profit"] = net_profit
            net_profit_by_period[stat_date] = net_profit
        if eps is not None:
            metrics["basic_eps"] = eps
        if roe is not None:
            metrics["roe_pct"] = roe
        if gp_margin is not None:
            metrics["gross_margin_pct"] = gp_margin
        if np_margin is not None:
            metrics["net_margin_pct"] = np_margin
        if not metrics:
            continue
        ann_at = datetime(pub_date.year, pub_date.month, pub_date.day, 20, 0, tzinfo=_SHANGHAI_TZ)
        reports.append(
            FinancialReport(
                instrument_id=instrument_id,
                statement_type="income",
                period_end=stat_date,
                period_basis=_period_basis_for_stat_date(stat_date),
                announcement_at=ann_at,
                source_asof=source_asof,
                metrics=metrics,
            )
        )

    for row in balance_rows:
        pub_date = _safe_date(row.get("pubDate"))
        stat_date = _safe_date(row.get("statDate"))
        if pub_date is None or stat_date is None:
            dropped_missing_pubdate += 1
            continue
        debt_ratio = _safe_decimal(row.get("liabilityToAsset"), scale=Decimal("100"))
        if debt_ratio is None:
            continue
        ann_at = datetime(pub_date.year, pub_date.month, pub_date.day, 20, 0, tzinfo=_SHANGHAI_TZ)
        reports.append(
            FinancialReport(
                instrument_id=instrument_id,
                statement_type="balance",
                period_end=stat_date,
                period_basis=_period_basis_for_stat_date(stat_date),
                announcement_at=ann_at,
                source_asof=source_asof,
                metrics={"debt_to_asset_pct": debt_ratio},
            )
        )

    for row in cashflow_rows:
        pub_date = _safe_date(row.get("pubDate"))
        stat_date = _safe_date(row.get("statDate"))
        if pub_date is None or stat_date is None:
            dropped_missing_pubdate += 1
            continue
        cfo_to_np = _safe_decimal(row.get("CFOToNP"))
        net_profit = net_profit_by_period.get(stat_date)
        if cfo_to_np is None or net_profit is None:
            continue
        ocf = (net_profit * cfo_to_np).quantize(Decimal("0.01"))
        ann_at = datetime(pub_date.year, pub_date.month, pub_date.day, 20, 0, tzinfo=_SHANGHAI_TZ)
        reports.append(
            FinancialReport(
                instrument_id=instrument_id,
                statement_type="cashflow",
                period_end=stat_date,
                period_basis=_period_basis_for_stat_date(stat_date),
                announcement_at=ann_at,
                source_asof=source_asof,
                metrics={"operating_cash_flow": ocf},
            )
        )

    return reports, dropped_missing_pubdate


def _default_baostock_fetcher(
    instrument_ids: Sequence[str],
    years: Sequence[int],
    quarters: Sequence[int],
) -> tuple[dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]],
           list[dict[str, Any]]]], list[str]]:
    import baostock as bs  # type: ignore[import-untyped]

    def _to_dicts(rs: Any) -> list[dict[str, Any]]:
        if rs.error_code != "0":
            raise RuntimeError(f"BaoStock query failed ({rs.error_code}): {rs.error_msg}")
        rows: list[dict[str, Any]] = []
        while rs.next():
            rows.append(dict(zip(rs.fields, rs.get_row_data(), strict=False)))
        return rows

    results: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]] = {}
    errors: list[str] = []
    lg = bs.login()
    if lg.error_code != "0":
        raise RuntimeError(f"BaoStock login failed: {lg.error_msg}")
    try:
        for inst_id in instrument_ids:
            bs_code = to_baostock_code(inst_id)
            if bs_code is None:
                continue
            profit_all: list[dict[str, Any]] = []
            balance_all: list[dict[str, Any]] = []
            cashflow_all: list[dict[str, Any]] = []
            try:
                for year in years:
                    for quarter in quarters:
                        profit_all.extend(_to_dicts(bs.query_profit_data(bs_code, year, quarter)))
                        balance_all.extend(_to_dicts(bs.query_balance_data(bs_code, year, quarter)))
                        cashflow_all.extend(
                            _to_dicts(bs.query_cash_flow_data(bs_code, year, quarter))
                        )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{inst_id}: {exc}")
                continue
            results[inst_id] = (profit_all, balance_all, cashflow_all)
    finally:
        bs.logout()
    return results, errors


def sync_baostock_financials(
    connection: duckdb.DuckDBPyConnection,
    settings: Settings,
    instrument_ids: Sequence[str],
    *,
    years: Sequence[int] = (2024, 2025, 2026),
    quarters: Sequence[int] = (1, 2, 3, 4),
    batch_id_prefix: str | None = None,
    fetcher: Callable[..., tuple[dict[str, Any], list[str]]] | None = None,
) -> dict[str, object]:
    """Fetch, archive, and import BaoStock quarterly financials with real ``pubDate``."""
    normalized_ids = list(dict.fromkeys(i.strip().upper() for i in instrument_ids if i.strip()))
    if not normalized_ids:
        raise ValueError("instrument_ids cannot be empty")
    now_utc = datetime.now(UTC)
    prefix = batch_id_prefix or now_utc.strftime("baostock-%Y%m%dT%H%M%SZ")
    fn = fetcher or _default_baostock_fetcher
    raw_by_inst, errors = fn(normalized_ids, list(years), list(quarters))

    skipped_bj = [i for i in normalized_ids if to_baostock_code(i) is None]
    all_reports: list[FinancialReport] = []
    dropped_total = 0
    for inst_id, (profit_rows, balance_rows, cashflow_rows) in raw_by_inst.items():
        recs, dropped = normalize_baostock_quarter_records(
            inst_id,
            profit_rows,
            balance_rows,
            cashflow_rows,
            source_asof=now_utc,
        )
        all_reports.extend(recs)
        dropped_total += dropped

    archive_dir = settings.data_dir / "archives" / "financials"
    archive_path = _archive_csv(
        archive_dir,
        f"baostock_financials_{now_utc.strftime('%Y%m%d')}.csv",
        (
            "instrument_id",
            "statement_type",
            "period_end",
            "period_basis",
            "announcement_at",
            "source_asof",
            "metrics_json",
        ),
        [
            (
                r.instrument_id,
                r.statement_type,
                r.period_end.isoformat() if isinstance(r.period_end, date) else r.period_end,
                r.period_basis,
                r.announcement_at.isoformat()
                if isinstance(r.announcement_at, datetime)
                else r.announcement_at,
                r.source_asof.isoformat()
                if isinstance(r.source_asof, datetime)
                else r.source_asof,
                json.dumps(
                    {k: None if v is None else str(v) for k, v in r.metrics.items()},
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            )
            for r in all_reports
        ],
    )

    rows_imported = 0
    if all_reports:
        res = ingest_financial_reports(
            connection,
            all_reports,
            source="baostock",
            batch_id=f"{prefix}-reports",
        )
        rows_imported = res.rows_processed

    return {
        "source": "baostock",
        "requested_instruments": len(normalized_ids),
        "fetched_instruments": len(raw_by_inst),
        "skipped_unsupported": skipped_bj,
        "dropped_missing_pubdate": dropped_total,
        "reports_imported": rows_imported,
        "archive_path": archive_path,
        "errors": errors,
    }


def _sector_id_for_name(
    sector_name: str,
    board_code: str | None,
    *,
    board_kind: str = "industry",
) -> str:
    prefix = "EMC" if board_kind == "concept" else "EM"
    if board_code and board_code.strip():
        return f"{prefix}_{board_code.strip().upper()}"
    digest = hashlib.sha1(sector_name.encode("utf-8")).hexdigest()[:8].upper()
    return f"{prefix}_{digest}"


def _exchange_for_symbol(symbol: str) -> str:
    code = symbol.strip()
    if code.startswith(("4", "8", "92")):
        return "BJ"
    if code.startswith(("6", "5", "900")):
        return "SH"
    if code.startswith(("0", "2", "3")):
        return "SZ"
    return "SH"


def _is_rate_limit_error(exc: BaseException) -> bool:
    return type(exc).__name__ == "Push2RateLimitError" or "限流" in str(exc)


def _default_akshare_sector_fetcher(
    *,
    start_date: date,
    end_date: date,
    max_sectors: int,
    include_members: bool,
    board_kind: str = "industry",
    request_interval_seconds: float = 1.5,
    skip_hist_names: set[str] | None = None,
    skip_member_names: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, list[str]], list[str]]:
    import time

    import akshare as ak  # type: ignore[import-untyped]

    if board_kind == "concept":
        board_df = ak.stock_board_concept_name_em()
        hist_fn = ak.stock_board_concept_hist_em
        cons_fn = ak.stock_board_concept_cons_em
    else:
        board_df = ak.stock_board_industry_name_em()
        hist_fn = ak.stock_board_industry_hist_em
        cons_fn = ak.stock_board_industry_cons_em

    rows_iter = board_df.head(max_sectors) if max_sectors > 0 else board_df
    boards: list[dict[str, Any]] = []
    for _, row in rows_iter.iterrows():
        name = str(row.get("板块名称", "")).strip()
        code = str(row.get("板块代码", "")).strip() or None
        if name:
            boards.append({"sector_name": name, "board_code": code})

    bars_by_sector: dict[str, list[dict[str, Any]]] = {}
    members_by_sector: dict[str, list[str]] = {}
    errors: list[str] = []
    s_str = start_date.strftime("%Y%m%d")
    e_str = end_date.strftime("%Y%m%d")
    skip_hist = skip_hist_names or set()
    skip_mem = skip_member_names or set()

    for b in boards:
        name = b["sector_name"]
        if name not in skip_hist:
            if request_interval_seconds > 0:
                time.sleep(request_interval_seconds)
            try:
                hist_df = hist_fn(
                    symbol=name,
                    start_date=s_str,
                    end_date=e_str,
                    period="daily" if board_kind == "concept" else "日k",
                    adjust="",
                )
                bars_by_sector[name] = hist_df.to_dict(orient="records")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"hist[{name}]: {exc}")
                if _is_rate_limit_error(exc):
                    errors.append("stopped_early: eastmoney rate limit triggered")
                    break

        if include_members and name not in skip_mem:
            if request_interval_seconds > 0:
                time.sleep(request_interval_seconds)
            try:
                cons_df = cons_fn(symbol=name)
                codes: list[str] = []
                for _, crow in cons_df.iterrows():
                    sym = str(crow.get("代码", "")).strip().zfill(6)
                    if sym.isdigit() and len(sym) == 6:
                        codes.append(f"{sym}.{_exchange_for_symbol(sym)}")
                members_by_sector[name] = codes
            except Exception as exc:  # noqa: BLE001
                errors.append(f"cons[{name}]: {exc}")
                if _is_rate_limit_error(exc):
                    errors.append("stopped_early: eastmoney rate limit triggered")
                    break

    return boards, bars_by_sector, members_by_sector, errors


def _load_recent_checkpoints(
    connection: duckdb.DuckDBPyConnection,
    *,
    provider_id: str,
    dataset: str,
    min_date: date,
) -> set[str]:
    rows = connection.execute(
        """
        SELECT scope_key, cursor_value
        FROM provider_checkpoints
        WHERE provider_id = ? AND dataset = ?
        """,
        [provider_id, dataset],
    ).fetchall()
    fresh: set[str] = set()
    for scope_key, cursor_value in rows:
        parsed = _safe_date(cursor_value)
        if parsed is not None and parsed >= min_date:
            fresh.add(str(scope_key))
    return fresh


def _save_sector_checkpoints(
    connection: duckdb.DuckDBPyConnection,
    *,
    provider_id: str,
    dataset: str,
    scope_keys: list[str],
    cursor_date: date,
    now_utc: datetime,
) -> None:
    if not scope_keys:
        return
    cursor = cursor_date.isoformat()
    connection.executemany(
        """
        INSERT INTO provider_checkpoints (
            provider_id, dataset, scope_key, cursor_value, last_success_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (provider_id, dataset, scope_key) DO UPDATE SET
            cursor_value = excluded.cursor_value,
            last_success_at = excluded.last_success_at,
            updated_at = excluded.updated_at
        """,
        [(provider_id, dataset, k, cursor, now_utc, now_utc) for k in scope_keys],
    )


def sync_akshare_sectors(
    connection: duckdb.DuckDBPyConnection,
    settings: Settings,
    *,
    start_date: date,
    end_date: date,
    max_sectors: int = 30,
    include_members: bool = True,
    board_kind: str = "industry",
    request_interval_seconds: float = 1.5,
    member_refresh_days: int = 7,
    batch_id_prefix: str | None = None,
    fetcher: Callable[..., tuple[Any, Any, Any, list[str]]] | None = None,
) -> dict[str, object]:
    """Fetch, archive, and import AkShare industry/concept sectors, bars, and constituents."""
    if board_kind not in {"industry", "concept"}:
        raise ValueError("board_kind must be 'industry' or 'concept'")
    now_utc = datetime.now(UTC)
    capture_date = now_utc.astimezone(_SHANGHAI_TZ).date()
    prefix = batch_id_prefix or now_utc.strftime(f"akshare-{board_kind}-%Y%m%dT%H%M%SZ")
    fn = fetcher or _default_akshare_sector_fetcher
    hist_dataset = f"sector_hist_{board_kind}"
    mem_dataset = f"sector_members_{board_kind}"
    if fetcher is None:
        from datetime import timedelta

        skip_hist = _load_recent_checkpoints(
            connection, provider_id="akshare_em", dataset=hist_dataset, min_date=end_date
        )
        skip_mem = _load_recent_checkpoints(
            connection,
            provider_id="akshare_em",
            dataset=mem_dataset,
            min_date=capture_date - timedelta(days=member_refresh_days),
        )
        boards, bars_by_sector, members_by_sector, errors = fn(
            start_date=start_date,
            end_date=end_date,
            max_sectors=max_sectors,
            include_members=include_members,
            board_kind=board_kind,
            request_interval_seconds=request_interval_seconds,
            skip_hist_names=skip_hist,
            skip_member_names=skip_mem,
        )
    else:
        boards, bars_by_sector, members_by_sector, errors = fn(
            start_date=start_date,
            end_date=end_date,
            max_sectors=max_sectors,
            include_members=include_members,
        )

    sectors: list[Sector] = []
    sector_id_by_name: dict[str, str] = {}
    for b in boards:
        name = str(b["sector_name"]).strip()
        sec_id = _sector_id_for_name(name, b.get("board_code"), board_kind=board_kind)
        sector_id_by_name[name] = sec_id
        sectors.append(Sector(sec_id, name, board_kind, now_utc))

    sector_bars: list[SectorBar] = []
    for name, raw_bars in bars_by_sector.items():
        sec_id = sector_id_by_name.get(name)
        if not sec_id:
            continue
        for row in raw_bars:
            t_date = _safe_date(row.get("日期"))
            op = _safe_decimal(row.get("开盘"))
            hi = _safe_decimal(row.get("最高"))
            lo = _safe_decimal(row.get("最低"))
            cl = _safe_decimal(row.get("收盘"))
            vol_dec = _safe_decimal(row.get("成交量"))
            to = _safe_decimal(row.get("成交额"))
            if None in (t_date, op, hi, lo, cl, vol_dec):
                continue
            hi = max(hi, op, cl, lo)
            lo = min(lo, op, cl, hi)
            sector_bars.append(
                SectorBar(
                    sector_id=sec_id,
                    trade_date=t_date,
                    open=op,
                    high=hi,
                    low=lo,
                    close=cl,
                    volume=max(0, int(vol_dec)),
                    turnover=to,
                    source_asof=now_utc,
                )
            )

    memberships: list[SectorMembership] = []
    for name, inst_list in members_by_sector.items():
        sec_id = sector_id_by_name.get(name)
        if not sec_id:
            continue
        for inst_id in dict.fromkeys(inst_list):
            memberships.append(
                SectorMembership(
                    sector_id=sec_id,
                    instrument_id=inst_id,
                    effective_from=capture_date,
                    effective_to=None,
                    source_asof=now_utc,
                )
            )

    archive_dir = settings.data_dir / "archives" / "sectors"
    sectors_csv = _archive_csv(
        archive_dir,
        f"sector_master_{capture_date.isoformat()}.csv",
        ("sector_id", "sector_name", "sector_type", "source_asof"),
        [(s.sector_id, s.sector_name, s.sector_type, now_utc.isoformat()) for s in sectors],
    )
    bars_csv = _archive_csv(
        archive_dir,
        f"sector_daily_bars_{capture_date.isoformat()}.csv",
        ("sector_id", "trade_date", "open", "high", "low", "close", "volume", "turnover",
         "source_asof"),
        [
            (b.sector_id, b.trade_date, b.open, b.high, b.low, b.close, b.volume, b.turnover,
             now_utc.isoformat())
            for b in sector_bars
        ],
    )
    members_csv = _archive_csv(
        archive_dir,
        f"sector_membership_{capture_date.isoformat()}.csv",
        ("sector_id", "instrument_id", "effective_from", "source_asof"),
        [
            (m.sector_id, m.instrument_id, m.effective_from.isoformat(), now_utc.isoformat())
            for m in memberships
        ],
    )

    sec_count = (
        import_sectors(connection, sectors, source="akshare_em", batch_id=f"{prefix}-master")
        if sectors
        else 0
    )
    bar_count = (
        import_sector_bars(connection, sector_bars, source="akshare_em", batch_id=f"{prefix}-bars")
        if sector_bars
        else 0
    )
    mem_count = (
        import_sector_memberships(
            connection, memberships, source="akshare_em", batch_id=f"{prefix}-members"
        )
        if memberships
        else 0
    )
    non_empty_bar_scopes = [k for k, v in bars_by_sector.items() if v]
    if non_empty_bar_scopes:
        _save_sector_checkpoints(
            connection,
            provider_id="akshare_em",
            dataset=hist_dataset,
            scope_keys=non_empty_bar_scopes,
            cursor_date=end_date,
            now_utc=now_utc,
        )
    non_empty_member_scopes = [k for k, v in members_by_sector.items() if v]
    if non_empty_member_scopes:
        _save_sector_checkpoints(
            connection,
            provider_id="akshare_em",
            dataset=mem_dataset,
            scope_keys=non_empty_member_scopes,
            cursor_date=capture_date,
            now_utc=now_utc,
        )

    return {
        "source": "akshare_em",
        "board_kind": board_kind,
        "capture_date": capture_date.isoformat(),
        "sectors_imported": sec_count,
        "sector_bars_imported": bar_count,
        "memberships_imported": mem_count,
        "archives": {"master": sectors_csv, "bars": bars_csv, "members": members_csv},
        "errors": errors,
    }


def _default_baostock_adjust_factor_fetcher(
    instrument_ids: Sequence[str],
    start_date: date,
    end_date: date,
) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    import baostock as bs  # type: ignore[import-untyped]

    results: dict[str, list[dict[str, Any]]] = {}
    errors: list[str] = []
    lg = bs.login()
    if lg.error_code != "0":
        raise RuntimeError(f"BaoStock login failed: {lg.error_msg}")
    try:
        for inst_id in instrument_ids:
            bs_code = to_baostock_code(inst_id)
            if bs_code is None:
                continue
            try:
                rs = bs.query_adjust_factor(
                    code=bs_code,
                    start_date=start_date.isoformat(),
                    end_date=end_date.isoformat(),
                )
                if rs.error_code != "0":
                    errors.append(f"{inst_id}: ({rs.error_code}) {rs.error_msg}")
                    continue
                rows: list[dict[str, Any]] = []
                while rs.next():
                    rows.append(dict(zip(rs.fields, rs.get_row_data(), strict=False)))
                results[inst_id] = rows
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{inst_id}: {exc}")
    finally:
        bs.logout()
    return results, errors


def sync_baostock_adjustment_factors(
    connection: duckdb.DuckDBPyConnection,
    settings: Settings,
    instrument_ids: Sequence[str],
    *,
    start_date: date,
    end_date: date,
    batch_id_prefix: str | None = None,
    fetcher: Callable[..., tuple[dict[str, list[dict[str, Any]]], list[str]]] | None = None,
) -> dict[str, object]:
    """Fetch, archive, and import BaoStock adjustment factors (fore/back) into DuckDB."""
    from agu.reference_data import AdjustmentFactor, import_adjustment_factors

    normalized_ids = list(dict.fromkeys(i.strip().upper() for i in instrument_ids if i.strip()))
    if not normalized_ids:
        raise ValueError("instrument_ids cannot be empty")
    now_utc = datetime.now(UTC)
    prefix = batch_id_prefix or now_utc.strftime("baostock-adj-%Y%m%dT%H%M%SZ")
    fn = fetcher or _default_baostock_adjust_factor_fetcher
    raw_by_inst, errors = fn(normalized_ids, start_date, end_date)

    factors: list[AdjustmentFactor] = []
    archive_rows: list[tuple[object, ...]] = []
    for inst_id, rows in raw_by_inst.items():
        for row in rows:
            t_date = _safe_date(row.get("dividOperateDate"))
            # Use cumulative back-adjust factor (monotone, never drifts when future splits occur).
            adj = _safe_decimal(row.get("backAdjustFactor"))
            if adj is None:
                adj = _safe_decimal(row.get("adjustFactor"))
            if t_date is None or adj is None or adj <= 0:
                continue
            factors.append(
                AdjustmentFactor(
                    instrument_id=inst_id,
                    trade_date=t_date,
                    adj_factor=adj,
                    source_asof=now_utc,
                )
            )
            archive_rows.append((inst_id, t_date.isoformat(), str(adj), now_utc.isoformat()))

    archive_csv = _archive_csv(
        settings.data_dir / "archives" / "baostock",
        f"adjust_factors_{end_date.isoformat()}.csv",
        ("instrument_id", "trade_date", "adj_factor", "source_asof"),
        archive_rows,
    )
    imported = (
        import_adjustment_factors(
            connection,
            factors,
            source="baostock",
            batch_id=f"{prefix}-adjust-factors",
        ).rows_processed
        if factors
        else 0
    )
    return {
        "source": "baostock",
        "requested": len(normalized_ids),
        "factors_imported": imported,
        "archive": archive_csv,
        "errors": errors,
    }
