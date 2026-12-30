"""Lightweight market data helpers for the beginner A-share review workbench.

Sources:
- Tencent ``qt.gtimg.cn`` batch quotes (market-cap snapshot + intraday monitor).
- AKShare Eastmoney limit-up / broken-limit / limit-down pools.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.request
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

import duckdb

from agu.bulk_sql import execute_bulk_values

logger = logging.getLogger(__name__)
_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

_TENCENT_URL = "http://qt.gtimg.cn/q={codes}"
_TENCENT_KLINE_URL = (
    "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
    "?param={code},day,{start},{end},{limit},{adjust}"
)
_TENCENT_BATCH_SIZE = 80


@dataclass(frozen=True, slots=True)
class TencentQuote:
    instrument_id: str
    name: str
    price: float
    prev_close: float
    open_price: float
    high: float
    low: float
    pct_change: float
    turnover: float | None  # yuan
    turnover_rate: float | None  # pct
    float_mv: float | None  # 100M yuan (亿)
    total_mv: float | None  # 100M yuan (亿)
    quote_time: str
    volume_lots: int | None = None


def _to_tencent_code(instrument_id: str) -> str | None:
    raw = instrument_id.strip().upper()
    if "." not in raw:
        return None
    sym, ex = raw.split(".", 1)
    prefix = {"SH": "sh", "SZ": "sz", "BJ": "bj"}.get(ex)
    if not prefix or not sym.isdigit() or len(sym) != 6:
        return None
    return f"{prefix}{sym}"


def _from_tencent_code(tc_code: str) -> str | None:
    code = tc_code.strip().lower()
    if len(code) != 8:
        return None
    prefix, sym = code[:2], code[2:]
    ex = {"sh": "SH", "sz": "SZ", "bj": "BJ"}.get(prefix)
    if not ex or not sym.isdigit():
        return None
    return f"{sym}.{ex}"


def _opt_float(raw: str) -> float | None:
    s = raw.strip()
    if not s or s in {"-", "--", "nan"}:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _opt_decimal(raw: Any) -> Decimal | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s.lower() in {"-", "--", "nan", "none"}:
        return None
    try:
        val = Decimal(s)
        return val if val.is_finite() else None
    except InvalidOperation:
        return None


def parse_tencent_payload(text: str) -> list[TencentQuote]:
    """Parse GBK-decoded ``qt.gtimg.cn`` response text into structured quotes."""
    quotes: list[TencentQuote] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("v_") or '="' not in line:
            continue
        lhs, rhs = line.split('="', 1)
        tc_code = lhs[2:]
        inst_id = _from_tencent_code(tc_code)
        if not inst_id:
            continue
        body = rhs.rstrip('";')
        parts = body.split("~")
        if len(parts) < 46:
            continue
        price = _opt_float(parts[3])
        prev_close = _opt_float(parts[4])
        if price is None or prev_close is None or prev_close <= 0:
            continue
        open_p = _opt_float(parts[5]) or 0.0
        high = _opt_float(parts[33]) or price
        low = _opt_float(parts[34]) or price
        pct = _opt_float(parts[32])
        if pct is None:
            pct = (price / prev_close - 1.0) * 100.0
        turnover_wan = _opt_float(parts[37])
        vol_lots_f = _opt_float(parts[6])
        quotes.append(
            TencentQuote(
                instrument_id=inst_id,
                name=parts[1].strip(),
                price=price,
                prev_close=prev_close,
                open_price=open_p,
                high=high,
                low=low,
                pct_change=round(pct, 2),
                turnover=round(turnover_wan * 10000.0, 2) if turnover_wan is not None else None,
                turnover_rate=_opt_float(parts[38]),
                float_mv=_opt_float(parts[44]),
                total_mv=_opt_float(parts[45]),
                quote_time=parts[30].strip(),
                volume_lots=max(0, int(round(vol_lots_f))) if vol_lots_f is not None else None,
            )
        )
    return quotes


def _default_tencent_get(url: str, timeout: float = 10.0, *, encoding: str = "gbk") -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(2):
        try:
            with opener.open(req, timeout=timeout) as resp:  # noqa: S310
                return resp.read().decode(encoding, errors="replace")
        except Exception:
            if attempt == 1:
                raise
            time.sleep(0.5 * (attempt + 1))
    raise RuntimeError("unreachable")


def fetch_tencent_quotes(
    instrument_ids: Sequence[str],
    *,
    fetcher: Callable[[str], str] | None = None,
    batch_size: int = _TENCENT_BATCH_SIZE,
) -> list[TencentQuote]:
    """Fetch quotes from Tencent in batches; returns partial results on batch error."""
    codes = [c for i in dict.fromkeys(instrument_ids) if (c := _to_tencent_code(i))]
    if not codes:
        return []
    get_fn = fetcher or _default_tencent_get
    results: list[TencentQuote] = []
    for idx in range(0, len(codes), max(1, batch_size)):
        chunk = codes[idx : idx + max(1, batch_size)]
        url = _TENCENT_URL.format(codes=",".join(chunk))
        try:
            payload = get_fn(url)
            results.extend(parse_tencent_payload(payload))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Tencent quote batch failed (%d codes): %s", len(chunk), exc)
    return results


def sync_market_cap_snapshot(
    connection: duckdb.DuckDBPyConnection,
    trade_date: date,
    instrument_ids: Sequence[str] | None = None,
    *,
    fetcher: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Fetch Tencent quotes and upsert into ``review_stock_snapshots``."""
    if instrument_ids is None:
        rows = connection.execute(
            "SELECT instrument_id FROM instrument_master WHERE LOWER(status) = 'active' ORDER BY 1"
        ).fetchall()
        ids = [r[0] for r in rows]
    else:
        ids = list(instrument_ids)
    quotes = fetch_tencent_quotes(ids, fetcher=fetcher)
    now_utc = datetime.now(UTC)
    if quotes:
        connection.executemany(
            """
            INSERT INTO review_stock_snapshots (
                trade_date, instrument_id, float_mv, total_mv, turnover_rate, source, source_asof
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (trade_date, instrument_id) DO UPDATE SET
                float_mv = excluded.float_mv,
                total_mv = excluded.total_mv,
                turnover_rate = excluded.turnover_rate,
                source = excluded.source,
                source_asof = excluded.source_asof
            """,
            [
                (
                    trade_date,
                    q.instrument_id,
                    _opt_decimal(q.float_mv),
                    _opt_decimal(q.total_mv),
                    _opt_decimal(q.turnover_rate),
                    "tencent_gtimg",
                    now_utc,
                )
                for q in quotes
            ],
        )
    return {"trade_date": trade_date.isoformat(), "requested": len(ids), "saved": len(quotes)}


def _exchange_for_symbol(symbol: str) -> str:
    code = symbol.strip()
    if code.startswith(("4", "8", "92")):
        return "BJ"
    if code.startswith(("6", "5", "900")):
        return "SH"
    if code.startswith(("0", "2", "3")):
        return "SZ"
    return "SH"


def _opt_int(raw: Any) -> int | None:
    if raw is None:
        return None
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return None


def _opt_str(raw: Any) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip()
    return s if s and s.lower() not in {"nan", "none", "-"} else None


def _default_limit_pool_fetcher(trade_date: date) -> dict[str, list[dict[str, Any]]]:
    import akshare as ak  # type: ignore[import-untyped]

    d = trade_date.strftime("%Y%m%d")
    out: dict[str, list[dict[str, Any]]] = {}
    for pool, fn_name in (
        ("zt", "stock_zt_pool_em"),
        ("zb", "stock_zt_pool_zbgc_em"),
        ("dt", "stock_zt_pool_dtgc_em"),
    ):
        try:
            df = getattr(ak, fn_name)(date=d)
            out[pool] = df.to_dict(orient="records") if df is not None else []
        except Exception as exc:  # noqa: BLE001
            logger.warning("AKShare %s(%s) failed: %s", fn_name, d, exc)
            out[pool] = []
    return out


def sync_limit_pools(
    connection: duckdb.DuckDBPyConnection,
    trade_date: date,
    *,
    fetcher: Callable[[date], dict[str, list[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """Fetch AKShare zt/zb/dt pools and upsert into ``review_limit_pool``."""
    pools = (fetcher or _default_limit_pool_fetcher)(trade_date)
    now_utc = datetime.now(UTC)
    rows_to_insert: list[tuple[Any, ...]] = []
    counts: dict[str, int] = {}
    for pool_name in ("zt", "zb", "dt"):
        records = pools.get(pool_name) or []
        counts[pool_name] = 0
        for rec in records:
            sym = str(rec.get("代码", "")).strip().zfill(6)
            if not sym.isdigit() or len(sym) != 6:
                continue
            inst_id = f"{sym}.{_exchange_for_symbol(sym)}"
            seal_amt = rec.get("封板资金")
            rows_to_insert.append(
                (
                    trade_date,
                    inst_id,
                    pool_name,
                    _opt_str(rec.get("首次封板时间")),
                    _opt_str(rec.get("最后封板时间")),
                    _opt_int(rec.get("炸板次数")),
                    _opt_decimal(seal_amt),
                    _opt_int(rec.get("连板数")) or _opt_int(rec.get("连续跌停")),
                    _opt_str(rec.get("所属行业")),
                    "akshare_em",
                    now_utc,
                )
            )
            counts[pool_name] += 1
    if rows_to_insert:
        connection.executemany(
            """
            INSERT INTO review_limit_pool (
                trade_date, instrument_id, pool, first_seal_time, last_seal_time,
                open_count, seal_amount, board_count, industry, source, source_asof
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (trade_date, instrument_id, pool) DO UPDATE SET
                first_seal_time = excluded.first_seal_time,
                last_seal_time = excluded.last_seal_time,
                open_count = excluded.open_count,
                seal_amount = excluded.seal_amount,
                board_count = excluded.board_count,
                industry = excluded.industry,
                source = excluded.source,
                source_asof = excluded.source_asof
            """,
            rows_to_insert,
        )
    return {"trade_date": trade_date.isoformat(), "counts": counts, "saved": len(rows_to_insert)}


def parse_tencent_klines(
    payload: str,
    tc_code: str,
    *,
    is_index: bool = False,
) -> list[tuple[date, Decimal, Decimal, Decimal, Decimal, int, Decimal | None]]:
    """Parse Tencent ``fqkline`` JSON into (date, open, high, low, close, vol_shares, turnover)."""
    parsed = json.loads(payload)
    data = parsed.get("data")
    if not isinstance(data, dict):
        return []
    entry = data.get(tc_code)
    if not isinstance(entry, dict):
        return []
    rows = entry.get("day") or entry.get("qfqday") or []
    result: list[tuple[date, Decimal, Decimal, Decimal, Decimal, int, Decimal | None]] = []
    for row in rows:
        if not isinstance(row, list) or len(row) < 6:
            continue
        try:
            d = date.fromisoformat(str(row[0])[:10])
            op = _opt_decimal(row[1])
            cl = _opt_decimal(row[2])
            hi = _opt_decimal(row[3])
            lo = _opt_decimal(row[4])
            vol_lots = _opt_float(str(row[5]))
        except ValueError:
            continue
        if None in (op, cl, hi, lo, vol_lots) or op <= 0 or cl <= 0 or hi <= 0 or lo <= 0:
            continue
        hi = max(hi, op, cl, lo)
        lo = min(lo, op, cl, hi)
        vol_shares = max(0, int(round(vol_lots * 100.0)))
        turnover_wan = _opt_decimal(row[8]) if len(row) > 8 else None
        if turnover_wan is not None and turnover_wan > 0:
            turnover = (turnover_wan * Decimal("10000")).quantize(Decimal("0.01"))
        else:
            turnover = None if is_index else (cl * Decimal(vol_shares)).quantize(Decimal("0.01"))
        result.append((d, op, hi, lo, cl, vol_shares, turnover))
    return result


def fetch_tencent_daily_bars(
    instrument_id: str,
    start_date: date,
    end_date: date,
    *,
    is_index: bool = False,
    limit: int = 320,
    fetcher: Callable[[str], str] | None = None,
) -> list[tuple[date, Decimal, Decimal, Decimal, Decimal, int, Decimal | None]]:
    tc_code = _to_tencent_code(instrument_id)
    if not tc_code:
        return []
    url = _TENCENT_KLINE_URL.format(
        code=tc_code,
        start=start_date.isoformat(),
        end=end_date.isoformat(),
        limit=limit,
        adjust="",
    )
    if fetcher is not None:
        text = fetcher(url)
    else:
        text = _default_tencent_get(url, encoding="utf-8")
    return parse_tencent_klines(text, tc_code, is_index=is_index)


def sync_tencent_daily_bars(
    connection: duckdb.DuckDBPyConnection,
    start_date: date,
    end_date: date,
    instrument_ids: Sequence[str] | None = None,
    *,
    max_workers: int = 4,
    commit_every: int = 200,
    force: bool = False,
    fetcher: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Fetch unadjusted daily bars from Tencent for active stocks with checkpoint resume."""
    if instrument_ids is None:
        rows = connection.execute(
            "SELECT instrument_id FROM instrument_master WHERE LOWER(status) = 'active' ORDER BY 1"
        ).fetchall()
        all_ids = [r[0] for r in rows]
    else:
        all_ids = list(dict.fromkeys(instrument_ids))

    # Resume: skip stocks already synced up to end_date AFTER market close (15:05 CST),
    # unless force=True. Intraday snapshots before 15:05 are re-fetched post-close.
    done_set: set[str] = set()
    if not force:
        done_rows = connection.execute(
            """
            SELECT scope_key, cursor_value, last_success_at FROM provider_checkpoints
            WHERE provider_id = 'tencent_gtimg' AND dataset = 'daily_bars'
            """
        ).fetchall()
        end_iso = end_date.isoformat()
        for k, cursor_val, last_ok in done_rows:
            if not cursor_val:
                continue
            c_str = str(cursor_val)
            if c_str > end_iso:
                done_set.add(str(k))
            elif c_str == end_iso and _is_post_close_sync(last_ok, end_date):
                done_set.add(str(k))
    pending = [i for i in all_ids if i not in done_set]
    if not pending:
        return {"requested": len(all_ids), "skipped": len(done_set), "saved_rows": 0, "errors": 0}

    now_utc = datetime.now(UTC)
    limit = max(20, int((end_date - start_date).days * 0.75) + 30)
    saved_rows = 0
    errors = 0
    pending_bar_rows: list[tuple[Any, ...]] = []
    pending_ckpt_rows: list[tuple[Any, ...]] = []

    def _flush() -> None:
        nonlocal saved_rows
        if not pending_bar_rows and not pending_ckpt_rows:
            return
        connection.execute("BEGIN TRANSACTION")
        try:
            if pending_bar_rows:
                # Never overwrite authoritative raw fqgate rows or forge source='fqgate'.
                execute_bulk_values(
                    connection,
                    """
                    INSERT INTO daily_bars (
                        instrument_id, trade_date, open, high, low, close, volume, turnover,
                        source, source_asof
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (instrument_id, trade_date) DO UPDATE SET
                        open = excluded.open,
                        high = excluded.high,
                        low = excluded.low,
                        close = excluded.close,
                        volume = excluded.volume,
                        turnover = COALESCE(daily_bars.turnover, excluded.turnover),
                        source = excluded.source,
                        source_asof = excluded.source_asof
                    WHERE daily_bars.source <> 'fqgate'
                    """,
                    [
                        "VARCHAR",
                        "DATE",
                        "DECIMAL(20, 6)",
                        "DECIMAL(20, 6)",
                        "DECIMAL(20, 6)",
                        "DECIMAL(20, 6)",
                        "BIGINT",
                        "DECIMAL(24, 4)",
                        "VARCHAR",
                        "TIMESTAMP",
                    ],
                    pending_bar_rows,
                )
                saved_rows += len(pending_bar_rows)
                pending_bar_rows.clear()
            if pending_ckpt_rows:
                execute_bulk_values(
                    connection,
                    """
                    INSERT INTO provider_checkpoints (
                        provider_id, dataset, scope_key, cursor_value, last_success_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (provider_id, dataset, scope_key) DO UPDATE SET
                        cursor_value = excluded.cursor_value,
                        last_success_at = excluded.last_success_at,
                        updated_at = excluded.updated_at
                    """,
                    ["VARCHAR", "VARCHAR", "VARCHAR", "VARCHAR", "TIMESTAMP", "TIMESTAMP"],
                    [
                        ("tencent_gtimg", "daily_bars", k, c, lsa, ua)
                        for k, c, lsa, ua in pending_ckpt_rows
                    ],
                )
                pending_ckpt_rows.clear()
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

    def _worker(iid: str):
        return iid, fetch_tencent_daily_bars(
            iid, start_date, end_date, is_index=False, limit=limit, fetcher=fetcher
        )

    processed = 0
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        futures = [pool.submit(_worker, iid) for iid in pending]
        for fut in as_completed(futures):
            processed += 1
            try:
                iid, bars = fut.result()
                if bars:
                    for d, op, hi, lo, cl, vol, to in bars:
                        pending_bar_rows.append(
                            (iid, d, op, hi, lo, cl, vol, to, "tencent_gtimg", now_utc)
                        )
                    max_d = max(d for d, *_rest in bars)
                    pending_ckpt_rows.append((iid, max_d.isoformat(), now_utc, now_utc))
            except Exception as exc:  # noqa: BLE001
                errors += 1
                logger.warning("Tencent bar fetch failed: %s", exc)
            if processed % commit_every == 0:
                _flush()
                print(
                    f"[TencentBars] {processed}/{len(pending)} done "
                    f"(saved_rows={saved_rows}, errors={errors})",
                    flush=True,
                )
    _flush()
    return {
        "requested": len(all_ids),
        "skipped": len(done_set),
        "processed": len(pending),
        "saved_rows": saved_rows,
        "errors": errors,
    }


def sync_tencent_index_bars(
    connection: duckdb.DuckDBPyConnection,
    start_date: date,
    end_date: date,
    index_ids: Sequence[str] = ("000001.SH", "000300.SH", "399001.SZ", "399006.SZ"),
    *,
    fetcher: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    now_utc = datetime.now(UTC)
    limit = max(20, int((end_date - start_date).days * 0.75) + 30)
    rows_to_insert: list[tuple[Any, ...]] = []
    for idx_id in index_ids:
        try:
            bars = fetch_tencent_daily_bars(
                idx_id, start_date, end_date, is_index=True, limit=limit, fetcher=fetcher
            )
            for d, op, hi, lo, cl, vol, to in bars:
                rows_to_insert.append(
                    (idx_id, d, op, hi, lo, cl, vol, to, "tencent_gtimg", now_utc)
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Tencent index fetch failed for %s: %s", idx_id, exc)
    if rows_to_insert:
        connection.executemany(
            """
            INSERT INTO index_daily_bars (
                index_id, trade_date, open, high, low, close, volume, turnover,
                source, source_asof
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (index_id, trade_date) DO UPDATE SET
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume,
                source_asof = excluded.source_asof
            """,
            rows_to_insert,
        )
    return {"indices": len(index_ids), "saved_rows": len(rows_to_insert)}


_SINA_CONCEPT_LIST_URL = "http://vip.stock.finance.sina.com.cn/q/view/newFLJK.php?param=class"
_SINA_CONCEPT_MEMBERS_URL = (
    "http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData?page={page}&num=100&sort=symbol&asc=1&node={node}"
)


def sync_sina_concepts(
    connection: duckdb.DuckDBPyConnection,
    *,
    request_interval_seconds: float = 0.25,
    fetcher: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Fetch Sina concept boards and constituents into sector_master / sector_membership."""
    import time

    from agu.sector_data import Sector, SectorMembership

    get_fn = fetcher or _default_tencent_get
    now_utc = datetime.now(UTC)
    capture_date = now_utc.date()

    raw_list = get_fn(_SINA_CONCEPT_LIST_URL)
    if "=" not in raw_list:
        return {
            "source": "sina",
            "sectors_imported": 0,
            "memberships_imported": 0,
            "errors": ["empty list"],
        }
    board_map = json.loads(raw_list.split("=", 1)[1].strip())

    sectors: list[Sector] = []
    memberships: list[SectorMembership] = []
    errors: list[str] = []

    for node, meta in board_map.items():
        parts = str(meta).split(",")
        if len(parts) < 2:
            continue
        sec_id = f"SINA_{node.upper()}"
        sec_name = parts[1].strip()
        if not sec_name:
            continue
        sectors.append(Sector(sec_id, sec_name, "concept", now_utc))
        for page in range(1, 10):
            if request_interval_seconds > 0:
                time.sleep(request_interval_seconds)
            try:
                body = get_fn(_SINA_CONCEPT_MEMBERS_URL.format(page=page, node=node))
                items = json.loads(body) if body and body.strip() not in {"null", "[]"} else []
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{node}[p{page}]: {exc}")
                break
            if not isinstance(items, list) or not items:
                break
            for item in items:
                tc_sym = str(item.get("symbol", "")).strip().lower()
                inst_id = _from_tencent_code(tc_sym)
                if inst_id:
                    memberships.append(
                        SectorMembership(
                            sector_id=sec_id,
                            instrument_id=inst_id,
                            effective_from=capture_date,
                            effective_to=None,
                            source_asof=now_utc,
                        )
                    )
            if len(items) < 100:
                break

    # Deduplicate memberships by (sector_id, instrument_id)
    dedup_mem = list({(m.sector_id, m.instrument_id): m for m in memberships}.values())
    if sectors:
        execute_bulk_values(
            connection,
            """
            INSERT INTO sector_master (sector_id, sector_name, sector_type, source, source_asof)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (sector_id) DO UPDATE SET
                sector_name = excluded.sector_name,
                sector_type = excluded.sector_type,
                source = excluded.source,
                source_asof = excluded.source_asof
            """,
            ["VARCHAR", "VARCHAR", "VARCHAR", "VARCHAR", "TIMESTAMP"],
            [(s.sector_id, s.sector_name, s.sector_type, "sina_concept", now_utc) for s in sectors],
        )
    if dedup_mem:
        execute_bulk_values(
            connection,
            """
            INSERT INTO sector_membership (
                sector_id, instrument_id, effective_from, effective_to, source, source_asof
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (sector_id, instrument_id, effective_from) DO UPDATE SET
                effective_to = excluded.effective_to,
                source = excluded.source,
                source_asof = excluded.source_asof
            """,
            ["VARCHAR", "VARCHAR", "DATE", "DATE", "VARCHAR", "TIMESTAMP"],
            [
                (
                    m.sector_id,
                    m.instrument_id,
                    m.effective_from,
                    m.effective_to,
                    "sina_concept",
                    now_utc,
                )
                for m in dedup_mem
            ],
        )
    return {
        "source": "sina_concept",
        "capture_date": capture_date.isoformat(),
        "sectors_imported": len(sectors),
        "memberships_imported": len(dedup_mem),
        "errors": errors[:20],
        "error_count": len(errors),
    }


_TENCENT_MINUTE_URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/minute/query?code={code}"


def parse_tencent_minute_payload(payload: str, tc_code: str) -> dict[str, Any]:
    """Parse Tencent intraday minute JSON into time, price, vwap, and bar volume."""
    parsed = json.loads(payload)
    entry = (parsed.get("data") or {}).get(tc_code) or {}
    qt = (entry.get("qt") or {}).get(tc_code) or []
    name = str(qt[1]).strip() if len(qt) > 1 else tc_code
    prev_close = _opt_float(str(qt[4])) if len(qt) > 4 else None
    mdata = entry.get("data") or {}
    trade_date = str(mdata.get("date") or "")
    raw_rows = mdata.get("data") or []

    points: list[dict[str, Any]] = []
    prev_cum_vol = 0
    for line in raw_rows:
        parts = str(line).split()
        if len(parts) < 4:
            continue
        hhmm = parts[0]
        price = _opt_float(parts[1])
        cum_vol_lots = _opt_float(parts[2])
        cum_to = _opt_float(parts[3])
        if price is None or cum_vol_lots is None:
            continue
        cum_vol_int = int(round(cum_vol_lots))
        bar_vol = max(0, cum_vol_int - prev_cum_vol)
        prev_cum_vol = cum_vol_int
        vwap = round(cum_to / (cum_vol_lots * 100.0), 3) if (cum_to and cum_vol_lots > 0) else price
        time_label = f"{hhmm[:2]}:{hhmm[2:]}" if len(hhmm) == 4 else hhmm
        pct = (
            round((price / prev_close - 1.0) * 100.0, 2)
            if (prev_close and prev_close > 0)
            else None
        )
        points.append(
            {
                "time": time_label,
                "price": price,
                "vwap": vwap,
                "volume_lots": bar_vol,
                "pct_change": pct,
            }
        )
    return {
        "trade_date": trade_date,
        "name": name,
        "prev_close": prev_close,
        "points": points,
    }


def fetch_tencent_intraday_minute(
    instrument_id: str,
    *,
    fetcher: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    tc_code = _to_tencent_code(instrument_id)
    if not tc_code:
        raise ValueError(f"Unsupported instrument_id: {instrument_id}")
    raw = (fetcher or _default_tencent_get)(_TENCENT_MINUTE_URL.format(code=tc_code))
    data = parse_tencent_minute_payload(raw, tc_code)
    data["instrument_id"] = instrument_id.strip().upper()
    return data


def fetch_sina_live_concepts(
    *,
    fetcher: Callable[[str], str] | None = None,
) -> list[dict[str, Any]]:
    """Fetch live intraday concept rankings from Sina (single HTTP call)."""
    raw = (fetcher or _default_tencent_get)(_SINA_CONCEPT_LIST_URL)
    if "=" not in raw:
        return []
    board_map = json.loads(raw.split("=", 1)[1].strip())
    boards: list[dict[str, Any]] = []
    for node, meta in board_map.items():
        parts = str(meta).split(",")
        if len(parts) < 13:
            continue
        sec_name = parts[1].strip()
        pct = _opt_float(parts[5])
        turnover = _opt_float(parts[7])
        leader_id = _from_tencent_code(parts[8].strip())
        leader_pct = _opt_float(parts[9])
        leader_name = parts[12].strip()
        if not sec_name or pct is None:
            continue
        boards.append(
            {
                "sector_id": f"SINA_{node.upper()}",
                "sector_name": sec_name,
                "pct_change": round(pct, 2),
                "turnover_yi": round(turnover / 1e8, 2) if turnover is not None else None,
                "leader_id": leader_id,
                "leader_name": leader_name,
                "leader_pct": round(leader_pct, 2) if leader_pct is not None else None,
            }
        )
    boards.sort(key=lambda x: x["pct_change"], reverse=True)
    for idx, b in enumerate(boards, start=1):
        b["live_rank"] = idx
    return boards


def _is_post_close_sync(last_success_at: datetime | None, trade_date: date) -> bool:
    """Return True if ``last_success_at`` was recorded at/after 15:05 CST on ``trade_date``."""
    if last_success_at is None:
        return False
    dt = (
        last_success_at
        if last_success_at.tzinfo is not None
        else last_success_at.replace(tzinfo=UTC)
    )
    dt_sh = dt.astimezone(_SHANGHAI_TZ)
    if dt_sh.date() > trade_date:
        return True
    if dt_sh.date() < trade_date:
        return False
    return (dt_sh.hour * 100 + dt_sh.minute) >= 1505


def backfill_bar_versions(
    connection: duckdb.DuckDBPyConnection,
    *,
    since_date: date | None = None,
) -> dict[str, int]:
    """Sync canonical daily_bars & index_daily_bars into append-only version tables."""
    where_clause = "WHERE trade_date >= ?" if since_date is not None else ""
    params = [since_date] if since_date is not None else []
    before_s = connection.execute("SELECT COUNT(*) FROM daily_bar_versions").fetchone()[0]
    connection.execute(
        f"""
        INSERT INTO daily_bar_versions (
            instrument_id, trade_date, open, high, low, close, volume, turnover,
            source, source_asof, payload_hash, ingest_batch_id, ingested_at
        )
        SELECT
            instrument_id,
            trade_date,
            open,
            high,
            low,
            close,
            volume,
            turnover,
            source,
            COALESCE(source_asof, CURRENT_TIMESTAMP),
            sha256(concat_ws('|',
                instrument_id, CAST(trade_date AS VARCHAR),
                CAST(open AS VARCHAR), CAST(high AS VARCHAR),
                CAST(low AS VARCHAR), CAST(close AS VARCHAR),
                CAST(volume AS VARCHAR), COALESCE(CAST(turnover AS VARCHAR), '')
            )),
            COALESCE(ingest_batch_id, 'tencent-sync'),
            COALESCE(ingested_at, CURRENT_TIMESTAMP)
        FROM daily_bars
        {where_clause}
        ON CONFLICT DO NOTHING
        """,
        params,
    )
    after_s = connection.execute("SELECT COUNT(*) FROM daily_bar_versions").fetchone()[0]

    before_i = connection.execute("SELECT COUNT(*) FROM index_daily_bar_versions").fetchone()[0]
    connection.execute(
        f"""
        INSERT INTO index_daily_bar_versions (
            index_id, trade_date, open, high, low, close, volume, turnover,
            source, source_asof, payload_hash, ingest_batch_id, ingested_at
        )
        SELECT
            index_id,
            trade_date,
            open,
            high,
            low,
            close,
            volume,
            turnover,
            source,
            COALESCE(source_asof, CURRENT_TIMESTAMP),
            sha256(concat_ws('|',
                index_id, CAST(trade_date AS VARCHAR),
                CAST(open AS VARCHAR), CAST(high AS VARCHAR),
                CAST(low AS VARCHAR), CAST(close AS VARCHAR),
                CAST(volume AS VARCHAR), COALESCE(CAST(turnover AS VARCHAR), '')
            )),
            'tencent-sync',
            COALESCE(ingested_at, CURRENT_TIMESTAMP)
        FROM index_daily_bars
        {where_clause}
        ON CONFLICT DO NOTHING
        """,
        params,
    )
    after_i = connection.execute("SELECT COUNT(*) FROM index_daily_bar_versions").fetchone()[0]
    return {
        "stock_versions_added": int(after_s - before_s),
        "index_versions_added": int(after_i - before_i),
    }


def _quote_trade_date(quote_time: str) -> date | None:
    digits = "".join(ch for ch in quote_time if ch.isdigit())
    if len(digits) < 8:
        return None
    try:
        return date(int(digits[0:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None


def sync_tencent_daily_snapshot_bars(
    connection: duckdb.DuckDBPyConnection,
    trade_date: date | None = None,
    instrument_ids: Sequence[str] | None = None,
    *,
    index_ids: Sequence[str] = ("000001.SH", "000300.SH", "399001.SZ", "399006.SZ"),
    fetcher: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Fast (~15s) whole-market post-close sync via Tencent batch quotes."""
    if instrument_ids is None:
        rows = connection.execute(
            "SELECT instrument_id FROM instrument_master WHERE LOWER(status) = 'active' ORDER BY 1"
        ).fetchall()
        stock_ids = [r[0] for r in rows]
    else:
        stock_ids = list(dict.fromkeys(instrument_ids))

    stock_quotes = fetch_tencent_quotes(stock_ids, fetcher=fetcher)
    index_quotes = fetch_tencent_quotes(index_ids, fetcher=fetcher) if index_ids else []

    if trade_date is None:
        date_counts: dict[date, int] = {}
        for q in stock_quotes:
            d = _quote_trade_date(q.quote_time)
            if d is not None:
                date_counts[d] = date_counts.get(d, 0) + 1
        resolved_date = (
            max(date_counts.items(), key=lambda x: x[1])[0]
            if date_counts
            else datetime.now(_SHANGHAI_TZ).date()
        )
    else:
        resolved_date = trade_date

    now_utc = datetime.now(UTC)
    bar_rows: list[tuple[Any, ...]] = []
    snap_rows: list[tuple[Any, ...]] = []
    ckpt_rows: list[tuple[Any, ...]] = []

    for q in stock_quotes:
        qd = _quote_trade_date(q.quote_time)
        if qd is not None and qd != resolved_date:
            continue
        snap_rows.append(
            (
                resolved_date,
                q.instrument_id,
                _opt_decimal(q.float_mv),
                _opt_decimal(q.total_mv),
                _opt_decimal(q.turnover_rate),
                "tencent_gtimg",
                now_utc,
            )
        )
        if q.open_price <= 0 or q.price <= 0 or q.high <= 0 or q.low <= 0:
            continue
        hi = max(q.high, q.open_price, q.price, q.low)
        lo = min(q.low, q.open_price, q.price, q.high)
        vol_shares = max(0, (q.volume_lots or 0) * 100)
        bar_rows.append(
            (
                q.instrument_id,
                resolved_date,
                Decimal(str(round(q.open_price, 4))),
                Decimal(str(round(hi, 4))),
                Decimal(str(round(lo, 4))),
                Decimal(str(round(q.price, 4))),
                vol_shares,
                _opt_decimal(q.turnover),
                "tencent_gtimg",
                now_utc,
            )
        )
        ckpt_rows.append(
            (
                "tencent_gtimg",
                "daily_bars",
                q.instrument_id,
                resolved_date.isoformat(),
                now_utc,
                now_utc,
            )
        )

    idx_rows: list[tuple[Any, ...]] = []
    for q in index_quotes:
        qd = _quote_trade_date(q.quote_time)
        if qd is not None and qd != resolved_date:
            continue
        if q.open_price <= 0 or q.price <= 0 or q.high <= 0 or q.low <= 0:
            continue
        hi = max(q.high, q.open_price, q.price, q.low)
        lo = min(q.low, q.open_price, q.price, q.high)
        vol_shares = max(0, (q.volume_lots or 0) * 100)
        idx_rows.append(
            (
                q.instrument_id,
                resolved_date,
                Decimal(str(round(q.open_price, 4))),
                Decimal(str(round(hi, 4))),
                Decimal(str(round(lo, 4))),
                Decimal(str(round(q.price, 4))),
                vol_shares,
                _opt_decimal(q.turnover),
                "tencent_gtimg",
                now_utc,
            )
        )

    if bar_rows:
        execute_bulk_values(
            connection,
            """
            INSERT INTO daily_bars (
                instrument_id, trade_date, open, high, low, close, volume, turnover,
                source, source_asof
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (instrument_id, trade_date) DO UPDATE SET
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume,
                turnover = excluded.turnover,
                source = excluded.source,
                source_asof = excluded.source_asof
            WHERE daily_bars.source <> 'fqgate'
            """,
            [
                "VARCHAR",
                "DATE",
                "DECIMAL(20, 6)",
                "DECIMAL(20, 6)",
                "DECIMAL(20, 6)",
                "DECIMAL(20, 6)",
                "BIGINT",
                "DECIMAL(24, 4)",
                "VARCHAR",
                "TIMESTAMP",
            ],
            bar_rows,
        )
    if idx_rows:
        execute_bulk_values(
            connection,
            """
            INSERT INTO index_daily_bars (
                index_id, trade_date, open, high, low, close, volume, turnover,
                source, source_asof
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (index_id, trade_date) DO UPDATE SET
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume = excluded.volume,
                turnover = excluded.turnover,
                source = excluded.source,
                source_asof = excluded.source_asof
            """,
            [
                "VARCHAR",
                "DATE",
                "DECIMAL(20, 6)",
                "DECIMAL(20, 6)",
                "DECIMAL(20, 6)",
                "DECIMAL(20, 6)",
                "BIGINT",
                "DECIMAL(24, 4)",
                "VARCHAR",
                "TIMESTAMP",
            ],
            idx_rows,
        )
    if snap_rows:
        execute_bulk_values(
            connection,
            """
            INSERT INTO review_stock_snapshots (
                trade_date, instrument_id, float_mv, total_mv, turnover_rate, source, source_asof
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (trade_date, instrument_id) DO UPDATE SET
                float_mv = excluded.float_mv,
                total_mv = excluded.total_mv,
                turnover_rate = excluded.turnover_rate,
                source = excluded.source,
                source_asof = excluded.source_asof
            """,
            [
                "DATE",
                "VARCHAR",
                "DECIMAL(24, 4)",
                "DECIMAL(24, 4)",
                "DECIMAL(12, 4)",
                "VARCHAR",
                "TIMESTAMP",
            ],
            snap_rows,
        )
    if ckpt_rows:
        execute_bulk_values(
            connection,
            """
            INSERT INTO provider_checkpoints (
                provider_id, dataset, scope_key, cursor_value, last_success_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (provider_id, dataset, scope_key) DO UPDATE SET
                cursor_value = excluded.cursor_value,
                last_success_at = excluded.last_success_at,
                updated_at = excluded.updated_at
            """,
            ["VARCHAR", "VARCHAR", "VARCHAR", "VARCHAR", "TIMESTAMP", "TIMESTAMP"],
            ckpt_rows,
        )

    versions = backfill_bar_versions(connection, since_date=resolved_date)
    return {
        "trade_date": resolved_date.isoformat(),
        "bars_saved": len(bar_rows),
        "indices_saved": len(idx_rows),
        "snapshots_saved": len(snap_rows),
        "is_intraday_partial": not _is_post_close_sync(now_utc, resolved_date),
        **versions,
    }


def sync_sina_trade_calendar(
    connection: duckdb.DuckDBPyConnection,
    *,
    start_year: int = 2023,
    end_year: int = 2027,
    exchanges: Sequence[str] = ("SH", "SZ", "BJ"),
    open_dates: set[date] | None = None,
) -> dict[str, Any]:
    """Sync full A-share trading calendar (2023-2027) from AKShare Sina calendar."""
    if open_dates is None:
        import os

        import akshare as ak  # type: ignore[import-untyped]

        os.environ.setdefault("NO_PROXY", "*")
        df = ak.calendar_trade_date_hist_sina()
        open_set = {
            d if isinstance(d, date) and not isinstance(d, datetime) else d.date()
            for d in df["trade_date"].tolist()
            if d is not None
        }
    else:
        open_set = set(open_dates)

    start_d = date(start_year, 1, 1)
    end_d = date(end_year, 12, 31)
    now_utc = datetime.now(UTC)

    prior_open = max((d for d in open_set if d < start_d), default=None)
    cal_rows: list[tuple[Any, ...]] = []
    cur = start_d
    prev_open = prior_open
    while cur <= end_d:
        is_open = cur in open_set
        for ex in exchanges:
            cal_rows.append((ex, cur, is_open, prev_open, "sina_calendar", now_utc))
        if is_open:
            prev_open = cur
        cur += timedelta(days=1)

    execute_bulk_values(
        connection,
        """
        INSERT INTO trade_calendar (
            exchange, trade_date, is_open, previous_trade_date, source, source_asof
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (exchange, trade_date) DO UPDATE SET
            is_open = excluded.is_open,
            previous_trade_date = excluded.previous_trade_date,
            source = excluded.source,
            source_asof = excluded.source_asof
        """,
        ["VARCHAR", "DATE", "BOOLEAN", "DATE", "VARCHAR", "TIMESTAMP"],
        cal_rows,
    )
    connection.execute(
        """
        INSERT INTO trade_calendar_versions (
            exchange, trade_date, is_open, previous_trade_date, source, source_asof,
            payload_hash, ingested_at
        )
        SELECT
            exchange, trade_date, is_open, previous_trade_date, source,
            COALESCE(source_asof, CURRENT_TIMESTAMP),
            sha256(concat_ws('|',
                exchange, CAST(trade_date AS VARCHAR), CAST(is_open AS VARCHAR),
                COALESCE(CAST(previous_trade_date AS VARCHAR), '')
            )),
            COALESCE(ingested_at, CURRENT_TIMESTAMP)
        FROM trade_calendar
        WHERE source = 'sina_calendar'
        ON CONFLICT DO NOTHING
        """
    )
    return {
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "rows_upserted": len(cal_rows),
    }


def backfill_missing_list_dates(connection: duckdb.DuckDBPyConnection) -> int:
    """Fill NULL instrument_master.list_date using earliest daily bar date."""
    # shortcut: approximate missing list_date from earliest daily bar;
    # replace with official IPO dates if strict IPO-window filtering is needed.
    before = connection.execute(
        "SELECT COUNT(*) FROM instrument_master WHERE list_date IS NULL"
    ).fetchone()[0]
    connection.execute(
        """
        UPDATE instrument_master AS m
        SET list_date = b.first_date
        FROM (
            SELECT instrument_id, MIN(trade_date) AS first_date
            FROM daily_bars
            GROUP BY instrument_id
        ) AS b
        WHERE m.instrument_id = b.instrument_id AND m.list_date IS NULL
        """
    )
    after = connection.execute(
        "SELECT COUNT(*) FROM instrument_master WHERE list_date IS NULL"
    ).fetchone()[0]
    return int(before - after)
