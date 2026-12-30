"""Eastmoney single-stock listing date helper (fallback for BJ stocks).

Adapted from ``eastmoney_stock_info`` (field ``f189``) in
https://github.com/simonlin1212/a-stock-data (Apache License 2.0).
Uses stdlib HTTP only with serial throttling to avoid hammering upstream.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from datetime import date

logger = logging.getLogger(__name__)
_EASTMONEY_STOCK_GET_URL = "https://push2.eastmoney.com/api/qt/stock/get"


def _parse_f189_date(raw: object) -> date | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if len(text) != 8 or not text.isdigit():
        return None
    try:
        return date(int(text[:4]), int(text[4:6]), int(text[6:8]))
    except ValueError:
        return None


def fetch_bj_listing_dates(
    instrument_ids: Sequence[str],
    *,
    min_interval_seconds: float = 1.0,
    timeout_seconds: float = 10.0,
) -> dict[str, date | None]:
    """Fetch listing dates (``f189``) serially for BSE (``.BJ``) stocks."""
    results: dict[str, date | None] = {}
    last_request_at = 0.0
    for inst_id in instrument_ids:
        clean = inst_id.strip().upper()
        if not clean.endswith(".BJ"):
            continue
        code = clean.split(".", 1)[0]
        if not code.isdigit():
            results[clean] = None
            continue
        elapsed = time.monotonic() - last_request_at
        if last_request_at > 0 and elapsed < min_interval_seconds:
            time.sleep(min_interval_seconds - elapsed)
        query = urllib.parse.urlencode(
            {"fltt": "2", "invt": "2", "fields": "f57,f58,f189", "secid": f"0.{code}"}
        )
        req = urllib.request.Request(
            f"{_EASTMONEY_STOCK_GET_URL}?{query}",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        last_request_at = time.monotonic()
        payload = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
                if attempt == 2:
                    logger.warning("EastMoney listing date failed for %s: %s", clean, exc)
                else:
                    time.sleep(0.5 * (2**attempt))
        if payload is None:
            results[clean] = None
            continue
        data = payload.get("data") if isinstance(payload, dict) else None
        raw_date = data.get("f189") if isinstance(data, dict) else None
        results[clean] = _parse_f189_date(raw_date)
    return results
