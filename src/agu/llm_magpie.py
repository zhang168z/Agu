"""OpenAI-compatible Magpie LLM gateway adapter and evidence-grounded review runner."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb

from agu.config import Settings
from agu.market_scanner import MarketScanRequest, run_market_scan
from agu.market_sentiment import calculate_indices_overview, calculate_sentiment_trend
from agu.research_agents import generate_multi_agent_research_report
from agu.technical_analysis import calculate_technical_analysis

DEFAULT_MAGPIE_BASE_URL = "http://127.0.0.1:3425/v1"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_TRUTHY = frozenset({"1", "true", "yes", "on"})
_REVIEW_PROMPT_FILES = {
    "daily_market": "daily_market_review.md",
    "stock_deep": "stock_research_review.md",
}
_REPO_PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"


class MagpieError(RuntimeError):
    """Base error for Magpie LLM gateway failures."""


class MagpieUnavailableError(MagpieError):
    """Raised when the Magpie gateway cannot be reached or timed out."""


class MagpieApiError(MagpieError):
    """Raised when Magpie returns an HTTP error or invalid JSON envelope."""

    def __init__(self, message: str, *, http_status: int) -> None:
        super().__init__(message)
        self.http_status = http_status


@dataclass(frozen=True, slots=True)
class MagpieHttpRequest:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes | None
    timeout_seconds: float


@dataclass(frozen=True, slots=True)
class MagpieHttpResponse:
    status_code: int
    body: str


MagpieTransport = Callable[[MagpieHttpRequest], MagpieHttpResponse]


def normalize_magpie_base_url(value: str, *, allow_remote: bool = False) -> str:
    raw = value.strip()
    if not raw:
        raise ValueError("Magpie base_url cannot be empty")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("Magpie base_url must use http:// or https://")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Magpie base_url must not contain embedded credentials")
    if not parsed.hostname:
        raise ValueError("Magpie base_url must include a host")
    if not allow_remote and parsed.hostname.lower() not in _LOOPBACK_HOSTS:
        raise ValueError(
            "Magpie base_url override must target loopback (127.0.0.1, localhost, or ::1)"
        )
    return raw.rstrip("/")


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in _TRUTHY


@dataclass(frozen=True, slots=True)
class MagpieSettings:
    enabled: bool = False
    base_url: str = DEFAULT_MAGPIE_BASE_URL
    api_key: str | None = None
    default_model: str | None = None
    timeout_seconds: float = 90.0

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "base_url", normalize_magpie_base_url(self.base_url, allow_remote=True)
        )
        if not 5.0 <= self.timeout_seconds <= 300.0:
            raise ValueError("timeout_seconds must be between 5.0 and 300.0")

    @classmethod
    def from_env(cls) -> MagpieSettings:
        api_key = os.getenv("AGU_MAGPIE_API_KEY")
        model = os.getenv("AGU_MAGPIE_MODEL")
        raw_timeout = os.getenv("AGU_MAGPIE_TIMEOUT_SECONDS")
        timeout = 90.0
        if raw_timeout and raw_timeout.strip():
            timeout = float(raw_timeout.strip())
        return cls(
            enabled=_parse_bool_env("AGU_MAGPIE_ENABLED", False),
            base_url=os.getenv("AGU_MAGPIE_BASE_URL", DEFAULT_MAGPIE_BASE_URL),
            api_key=api_key.strip() if api_key and api_key.strip() else None,
            default_model=model.strip() if model and model.strip() else None,
            timeout_seconds=timeout,
        )


def _default_transport(request: MagpieHttpRequest) -> MagpieHttpResponse:
    parsed = urllib.parse.urlsplit(request.url)
    host = (parsed.hostname or "").lower()
    opener = (
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if host in _LOOPBACK_HOSTS
        else urllib.request.build_opener()
    )
    req = urllib.request.Request(
        request.url,
        data=request.body,
        headers=request.headers,
        method=request.method,
    )
    try:
        with opener.open(req, timeout=request.timeout_seconds) as resp:
            return MagpieHttpResponse(
                status_code=int(resp.status),
                body=resp.read().decode("utf-8", errors="replace"),
            )
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return MagpieHttpResponse(status_code=int(exc.code), body=body)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MagpieUnavailableError(
            f"Unable to reach Magpie gateway ({type(exc).__name__})"
        ) from exc


def _headers(settings: MagpieSettings, *, json_body: bool = False) -> dict[str, str]:
    hdrs: dict[str, str] = {"Accept": "application/json"}
    if json_body:
        hdrs["Content-Type"] = "application/json"
    if settings.api_key:
        hdrs["Authorization"] = f"Bearer {settings.api_key}"
    return hdrs


def list_magpie_models(
    settings: MagpieSettings,
    *,
    transport: MagpieTransport | None = None,
) -> tuple[str, ...]:
    """Query ``GET {base_url}/models`` on the Magpie OpenAI-compatible gateway."""
    tx = transport or _default_transport
    url = f"{settings.base_url}/models"
    resp = tx(
        MagpieHttpRequest(
            method="GET",
            url=url,
            headers=_headers(settings),
            body=None,
            timeout_seconds=min(settings.timeout_seconds, 15.0),
        )
    )
    if resp.status_code >= 400:
        raise MagpieApiError(
            f"Magpie /models returned HTTP {resp.status_code}",
            http_status=resp.status_code,
        )
    try:
        payload = json.loads(resp.body)
    except json.JSONDecodeError as exc:
        raise MagpieApiError("Magpie /models returned invalid JSON", http_status=502) from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise MagpieApiError(
            "Magpie /models returned unexpected response format", http_status=502
        )
    models: list[str] = []
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
            models.append(item["id"].strip())
    return tuple(dict.fromkeys(models))


def load_prompt_template(settings: Settings, template_name: str) -> tuple[str, str]:
    """Load prompt from ``<data_dir>/prompts/`` override if present, else repo ``prompts/``."""
    clean = template_name.strip()
    if "/" in clean or "\\" in clean or ".." in clean or not clean.endswith(".md"):
        raise ValueError(f"invalid prompt template name: {template_name}")
    override_path = settings.data_dir / "prompts" / clean
    if override_path.is_file():
        return override_path.read_text(encoding="utf-8"), "data_dir_override"
    repo_path = _REPO_PROMPTS_DIR / clean
    if repo_path.is_file():
        return repo_path.read_text(encoding="utf-8"), "repo_default"
    raise FileNotFoundError(f"prompt template not found: {clean}")


def list_prompt_templates(settings: Settings) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for review_type, filename in _REVIEW_PROMPT_FILES.items():
        try:
            content, source = load_prompt_template(settings, filename)
        except FileNotFoundError:
            continue
        items.append(
            {
                "review_type": review_type,
                "name": filename,
                "source": source,
                "content": content,
            }
        )
    return items


@dataclass(frozen=True, slots=True)
class MagpieReviewResult:
    review_type: str
    trade_date: date
    asof: datetime
    model: str
    prompt_name: str
    prompt_source: str
    saved_filename: str
    saved_path: str
    markdown_content: str
    usage: dict[str, Any]
    context_summary: dict[str, Any]


def build_review_context(
    connection: duckdb.DuckDBPyConnection,
    *,
    trade_date: date,
    asof: datetime,
    review_type: str,
    instrument_id: str | None = None,
    benchmark_index_id: str | None = "000300.SH",
    top_n: int = 10,
) -> tuple[dict[str, Any], dict[str, Any]]:
    asof_utc = asof.astimezone(UTC)
    if review_type == "daily_market":
        overview = calculate_indices_overview(connection, trade_date, asof=asof_utc)
        sentiment = calculate_sentiment_trend(
            connection, trade_date, asof=asof_utc, lookback_sessions=20
        )
        scan = run_market_scan(
            connection,
            MarketScanRequest(
                trade_date=trade_date,
                asof=asof_utc,
                benchmark_index_id=benchmark_index_id,
                sort_by="score",
                limit=top_n,
                min_bars=1,
            ),
        )
        top_reports = [
            generate_multi_agent_research_report(
                connection,
                instrument_id=item.instrument_id,
                trade_date=trade_date,
                asof=asof_utc,
                benchmark_index_id=benchmark_index_id,
            )
            for item in scan.items[:3]
        ]
        context = {
            "review_type": "daily_market",
            "trade_date": trade_date.isoformat(),
            "asof": asof_utc.isoformat(),
            "benchmark_index_id": benchmark_index_id,
            "indices_overview": {
                "bullish_count": overview.bullish_count,
                "mixed_count": overview.mixed_count,
                "bearish_count": overview.bearish_count,
                "unavailable_count": overview.unavailable_count,
                "style_divergence": {
                    "style_bias": overview.style_divergence.style_bias,
                    "growth_vs_large_5d_pct": overview.style_divergence.growth_vs_large_5d_pct,
                    "growth_vs_large_20d_pct": overview.style_divergence.growth_vs_large_20d_pct,
                },
                "items": [
                    {
                        "index_id": i.index_id,
                        "latest_close": i.latest_close,
                        "return_5d_pct": i.return_5d_pct,
                        "return_20d_pct": i.return_20d_pct,
                        "trend_signal": i.trend_signal,
                    }
                    for i in overview.items
                ],
            },
            "sentiment_trend": {
                "sessions_count": sentiment.sessions_count,
                "strong_breadth_sessions": sentiment.strong_breadth_sessions,
                "weak_breadth_sessions": sentiment.weak_breadth_sessions,
                "latest_advance_ratio_pct": sentiment.latest_advance_ratio_pct,
                "latest_net_strong_count": sentiment.latest_net_strong_count,
                "latest_day": (
                    {
                        "trade_date": sentiment.items[-1].trade_date.isoformat(),
                        "observed_count": sentiment.items[-1].observed_count,
                        "advancers": sentiment.items[-1].advancers,
                        "decliners": sentiment.items[-1].decliners,
                        "median_return_pct": sentiment.items[-1].median_return_pct,
                        "total_turnover": (
                            None
                            if sentiment.items[-1].total_turnover is None
                            else str(sentiment.items[-1].total_turnover)
                        ),
                    }
                    if sentiment.items
                    else None
                ),
            },
            "market_scan": {
                "total_scanned": scan.total_scanned,
                "eligible_count": scan.eligible_count,
                "top_items": [
                    {
                        "instrument_id": item.instrument_id,
                        "name": item.name,
                        "score": item.score,
                        "close": item.close,
                        "change_pct": item.change_pct,
                        "return_5d_pct": item.return_5d_pct,
                        "return_20d_pct": item.return_20d_pct,
                        "rs_20d_pct": item.rs_20d_pct,
                        "rsi14": item.rsi14,
                        "volume_ratio_20": item.volume_ratio_20,
                        "signals": list(item.signals),
                    }
                    for item in scan.items
                ],
            },
            "top_agent_summaries": [
                {
                    "instrument_id": r.instrument_id,
                    "name": r.instrument_name,
                    "overall_stance": r.overall_stance,
                    "conviction_score": r.conviction_score,
                    "risk_level": r.risk_review.risk_level,
                    "executive_summary": r.executive_summary,
                }
                for r in top_reports
            ],
            "missing_datasets_note": (
                "行业板块、财报、涨跌停规则与新闻公告若未导入本地库，须在复盘中注明“数据不足”。"
            ),
        }
        summary = {
            "scanned_count": scan.total_scanned,
            "top_count": len(scan.items),
            "bullish_indices": overview.bullish_count,
            "bearish_indices": overview.bearish_count,
        }
        return context, summary

    clean_inst = (instrument_id or "").strip().upper()
    if not clean_inst:
        raise ValueError("instrument_id is required for stock_deep review")
    ta = calculate_technical_analysis(
        connection,
        clean_inst,
        trade_date,
        asof=asof_utc,
        benchmark_index_id=benchmark_index_id,
    )
    rep = generate_multi_agent_research_report(
        connection,
        instrument_id=clean_inst,
        trade_date=trade_date,
        asof=asof_utc,
        benchmark_index_id=benchmark_index_id,
    )
    latest = ta.latest
    context = {
        "review_type": "stock_deep",
        "instrument_id": clean_inst,
        "instrument_name": ta.instrument_name,
        "trade_date": trade_date.isoformat(),
        "asof": asof_utc.isoformat(),
        "data_quality": ta.data_quality,
        "observed_bars": ta.observed_bars,
        "latest_indicators": (
            None
            if latest is None
            else {
                "close": latest.close,
                "change_pct": latest.change_pct,
                "ma5": latest.ma5,
                "ma10": latest.ma10,
                "ma20": latest.ma20,
                "ma60": latest.ma60,
                "macd_dif": latest.macd_dif,
                "macd_dea": latest.macd_dea,
                "macd_hist": latest.macd_hist,
                "rsi14": latest.rsi14,
                "kdj_k": latest.kdj_k,
                "kdj_d": latest.kdj_d,
                "kdj_j": latest.kdj_j,
                "atr14_pct": latest.atr14_pct,
                "volume_ratio_20": latest.volume_ratio_20,
            }
        ),
        "returns": {
            "return_5d_pct": ta.return_5d_pct,
            "return_20d_pct": ta.return_20d_pct,
            "return_60d_pct": ta.return_60d_pct,
        },
        "relative_strength": {
            "benchmark_index_id": ta.relative_strength.benchmark_index_id,
            "available": ta.relative_strength.available,
            "rs_5d_pct": ta.relative_strength.rs_5d_pct,
            "rs_20d_pct": ta.relative_strength.rs_20d_pct,
        },
        "signals": [{"name": s.name, "direction": s.direction} for s in ta.signals],
        "support_levels": [
            {"price": lv.price, "distance_pct": lv.distance_pct, "basis": lv.basis}
            for lv in ta.support_levels
        ],
        "resistance_levels": [
            {"price": lv.price, "distance_pct": lv.distance_pct, "basis": lv.basis}
            for lv in ta.resistance_levels
        ],
        "multi_agent_report": {
            "overall_stance": rep.overall_stance,
            "conviction_score": rep.conviction_score,
            "risk_level": rep.risk_review.risk_level,
            "risk_flags": list(rep.risk_review.risk_flags),
            "audit_passed": rep.audit.passed,
            "analysts": [
                {
                    "role_name": op.role_name,
                    "stance": op.stance,
                    "summary": op.summary,
                    "evidence_ids": list(op.evidence_ids),
                }
                for op in rep.analyst_opinions
            ],
            "bull_thesis": list(rep.debate.bull_thesis),
            "bear_thesis": list(rep.debate.bear_thesis),
            "evidence": [
                {"id": ev.evidence_id, "metric": ev.metric, "value": ev.value}
                for ev in rep.evidence
            ],
        },
        "warnings": list(ta.warnings),
    }
    summary = {
        "instrument_id": clean_inst,
        "observed_bars": ta.observed_bars,
        "overall_stance": rep.overall_stance,
    }
    return context, summary


def run_magpie_review(
    connection: duckdb.DuckDBPyConnection,
    app_settings: Settings,
    magpie_settings: MagpieSettings,
    *,
    trade_date: date,
    asof: datetime,
    review_type: str = "daily_market",
    model: str | None = None,
    instrument_id: str | None = None,
    custom_instructions: str | None = None,
    benchmark_index_id: str | None = "000300.SH",
    transport: MagpieTransport | None = None,
) -> MagpieReviewResult:
    if asof.tzinfo is None:
        raise ValueError("asof must include a timezone offset")
    if review_type not in _REVIEW_PROMPT_FILES:
        raise ValueError("review_type must be 'daily_market' or 'stock_deep'")

    tx = transport or _default_transport
    selected_model = (model or magpie_settings.default_model or "").strip()
    if not selected_model:
        available = list_magpie_models(magpie_settings, transport=tx)
        if not available:
            raise MagpieApiError(
                "No models returned by Magpie /models; specify model explicitly.",
                http_status=502,
            )
        selected_model = available[0]

    prompt_name = _REVIEW_PROMPT_FILES[review_type]
    system_prompt, prompt_source = load_prompt_template(app_settings, prompt_name)
    context, context_summary = build_review_context(
        connection,
        trade_date=trade_date,
        asof=asof,
        review_type=review_type,
        instrument_id=instrument_id,
        benchmark_index_id=benchmark_index_id,
    )

    user_parts = [
        "以下是来自本地 Agu 数据库的确定性时点 JSON 证据，请严格据此完成复盘：",
        "```json",
        json.dumps(context, ensure_ascii=False, indent=2),
        "```",
    ]
    if custom_instructions and custom_instructions.strip():
        user_parts.extend(["", f"补充复盘要求：{custom_instructions.strip()}"])

    payload = {
        "model": selected_model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "\n".join(user_parts)},
        ],
    }
    resp = tx(
        MagpieHttpRequest(
            method="POST",
            url=f"{magpie_settings.base_url}/chat/completions",
            headers=_headers(magpie_settings, json_body=True),
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            timeout_seconds=magpie_settings.timeout_seconds,
        )
    )
    if resp.status_code >= 400:
        raise MagpieApiError(
            f"Magpie /chat/completions returned HTTP {resp.status_code}",
            http_status=resp.status_code,
        )
    try:
        parsed = json.loads(resp.body)
        raw_content = parsed["choices"][0]["message"]["content"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise MagpieApiError(
            "Magpie /chat/completions returned unexpected response format",
            http_status=502,
        ) from exc
    if not isinstance(raw_content, str) or not raw_content.strip():
        raise MagpieApiError(
            "Magpie /chat/completions returned empty content",
            http_status=502,
        )
    content = raw_content.strip()

    usage = parsed.get("usage", {}) if isinstance(parsed.get("usage"), dict) else {}
    out_dir = (app_settings.data_dir / "reports").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if review_type == "stock_deep" and instrument_id:
        safe_inst = re.sub(r"[^A-Z0-9_]", "_", instrument_id.strip().upper().replace(".", "_"))
        suffix = f"_{safe_inst}" if safe_inst else ""
    else:
        suffix = ""
    saved_filename = f"llm_review_{review_type}_{trade_date.isoformat()}{suffix}.md"
    saved_path = (out_dir / saved_filename).resolve()
    if not saved_path.is_relative_to(out_dir):
        raise ValueError("invalid output filename")
    saved_path.write_text(content, encoding="utf-8")

    return MagpieReviewResult(
        review_type=review_type,
        trade_date=trade_date,
        asof=asof.astimezone(UTC),
        model=selected_model,
        prompt_name=prompt_name,
        prompt_source=prompt_source,
        saved_filename=saved_filename,
        saved_path=str(saved_path),
        markdown_content=content,
        usage=usage,
        context_summary=context_summary,
    )
