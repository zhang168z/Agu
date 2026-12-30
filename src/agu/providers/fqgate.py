"""Opt-in loopback adapter for the locally operated FQGate V2 HTTP gateway.

This module communicates with a user-operated FQGate (>= 2.0.0) instance over its
documented localhost HTTP API without bundling or copying FQGate-agent source code.
It is disabled by default, enforces loopback-only URLs, requests unadjusted raw
OHLCV bars (``adjustment="none"``), and never backdates ``source_asof``.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from agu.index_data import IndexBar
from agu.ingestion import DailyBar
from agu.providers.base import ProviderTerms
from agu.reference_data import Instrument, TradingSession

FQGATE_PROVIDER_ID = "fqgate"
DEFAULT_FQGATE_BASE_URL = "http://127.0.0.1:17281"
FQGATE_TERMS_URL = "https://github.com/fqgate/FQGate-agent/blob/main/docs/legal/TERMS.md"
FQGATE_ATTRIBUTION = '数据来自“[FQGate-免费本地同花顺数据源](https://github.com/fqgate/FQGate-agent)”'

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SUPPORTED_MARKETS = frozenset({"XSHG", "XSHE", "XBEI"})
_SUPPORTED_CALENDAR_EXCHANGES = frozenset({"SH", "SZ"})
_SUPPORTED_CATALOGS = frozenset({"mainland_stock", "beijing_stock"})
_MARKET_TO_EXCHANGE = {"XSHG": "SH", "XSHE": "SZ", "XBEI": "BJ"}
_EXCHANGE_TO_MARKET = {"SH": "XSHG", "SZ": "XSHE", "BJ": "XBEI"}
_SH_INDEX_TO_FQGATE = {
    "000001.SH": "1A0001",
    "000016.SH": "1B0016",
    "000300.SH": "1B0300",
    "000688.SH": "1B0688",
    "000852.SH": "1B0852",
    "000905.SH": "1B0905",
}
_FQGATE_TO_SH_INDEX = {code: agu_id for agu_id, code in _SH_INDEX_TO_FQGATE.items()}
_AGU_ID_RE = re.compile(r"^(\d{6})\.([A-Z]{2})$")
_STD_ID_RE = re.compile(r"^(XSHG|XSHE|XBEI):?(\d{6})$")
_THS_SH_INDEX_RE = re.compile(r"^(1[AB]\d{4})\.SH$")
_THS_SH_INDEX_STD_RE = re.compile(r"^XSHG:?(1[AB]\d{4})$")
_SZ_INDEX_RE = re.compile(r"^(399\d{3})\.SZ$")
_SZ_INDEX_STD_RE = re.compile(r"^XSHE:?(399\d{3})$")
_BARE_CODE_RE = re.compile(r"^\d{6}$")
_SHANGHAI_TZ = timezone(timedelta(hours=8))
_TRUTHY = frozenset({"1", "true", "yes", "on"})
_MAX_FETCH_INSTRUMENTS = 1_000
_MAX_CATALOG_PAGES = 50
_MAX_QUOTE_BATCH = 50
_QUOTE_FIELDS = (
    "security_name",
    "previous_close",
    "open",
    "high",
    "low",
    "latest",
    "volume",
    "transaction_amount",
)


class FqgateError(RuntimeError):
    """Base error for FQGate adapter failures."""


class FqgateDisabledError(FqgateError):
    """Raised when a data call is attempted while FQGate is not explicitly enabled."""


class FqgateUnavailableError(FqgateError):
    """Raised when the local FQGate loopback service cannot be reached or timed out."""


class FqgateApiError(FqgateError):
    """Raised when FQGate returns a non-zero envelope code or HTTP error response."""

    def __init__(self, message: str, *, code: int | str, http_status: int) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


@dataclass(frozen=True, slots=True)
class FqgateHttpRequest:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes | None
    timeout_seconds: float


@dataclass(frozen=True, slots=True)
class FqgateHttpResponse:
    status_code: int
    body: str
    received_at: datetime


FqgateTransport = Callable[[FqgateHttpRequest], FqgateHttpResponse]


@dataclass(frozen=True, slots=True)
class FqgateSecurity:
    market: str
    code: str

    def to_payload(self) -> dict[str, str]:
        return {"market": self.market, "code": self.code}


@dataclass(frozen=True, slots=True)
class FqgateHealthStatus:
    ready: bool
    status: str
    checked_at: datetime


@dataclass(frozen=True, slots=True)
class FqgateInstrumentMatch:
    instrument_id: str
    market: str
    code: str
    name: str


@dataclass(frozen=True, slots=True)
class FqgateRealtimeQuote:
    instrument_id: str
    security_name: str | None
    previous_close: Decimal | None
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    latest: Decimal | None
    volume: int | None
    turnover: Decimal | None
    source_asof: datetime


@dataclass(frozen=True, slots=True)
class FqgateFetchDiagnostics:
    requests_made: int
    rows_returned: int
    placeholder_rows_skipped: int


def normalize_fqgate_base_url(value: str) -> str:
    """Validate and normalize an FQGate loopback HTTP origin URL."""
    raw = value.strip()
    if not raw:
        raise ValueError("FQGate base_url cannot be empty")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() != "http":
        raise ValueError("FQGate base_url must use http:// on loopback only")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("FQGate base_url must not contain credentials")
    hostname = (parsed.hostname or "").lower()
    if hostname not in _LOOPBACK_HOSTS:
        raise ValueError(
            "FQGate base_url must target loopback (127.0.0.1, localhost, or ::1)"
        )
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("FQGate base_url has an invalid port") from exc
    if port is not None and not 1 <= port <= 65_535:
        raise ValueError("FQGate base_url port must be between 1 and 65535")

    host_part = f"[{hostname}]" if hostname == "::1" else hostname
    if port is None:
        return f"http://{host_part}"
    return f"http://{host_part}:{port}"


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in _TRUTHY


def _parse_float_env(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _parse_int_env(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


@dataclass(frozen=True, slots=True)
class FqgateSettings:
    enabled: bool = False
    base_url: str = DEFAULT_FQGATE_BASE_URL
    timeout_seconds: float = 32.0
    min_interval_ms: int = 50
    max_retries: int = 1
    quote_batch_size: int = 1
    instance_id: str | None = None
    reviewed_at: date = date(2026, 12, 26)

    def __post_init__(self) -> None:
        normalized_url = normalize_fqgate_base_url(self.base_url)
        object.__setattr__(self, "base_url", normalized_url)
        if not 1.0 <= self.timeout_seconds <= 120.0:
            raise ValueError("timeout_seconds must be between 1.0 and 120.0")
        if not 0 <= self.min_interval_ms <= 5_000:
            raise ValueError("min_interval_ms must be between 0 and 5000")
        if not 0 <= self.max_retries <= 3:
            raise ValueError("max_retries must be between 0 and 3")
        if not 1 <= self.quote_batch_size <= _MAX_QUOTE_BATCH:
            raise ValueError(
                f"quote_batch_size must be between 1 and {_MAX_QUOTE_BATCH}"
            )

    @classmethod
    def from_env(cls) -> FqgateSettings:
        return cls(
            enabled=_parse_bool_env("AGU_FQGATE_ENABLED", False),
            base_url=os.getenv("AGU_FQGATE_BASE_URL", DEFAULT_FQGATE_BASE_URL),
            timeout_seconds=_parse_float_env(
                "AGU_FQGATE_TIMEOUT_SECONDS", 32.0, minimum=1.0, maximum=120.0
            ),
            min_interval_ms=_parse_int_env(
                "AGU_FQGATE_MIN_INTERVAL_MS", 50, minimum=0, maximum=5_000
            ),
            max_retries=_parse_int_env(
                "AGU_FQGATE_MAX_RETRIES", 1, minimum=0, maximum=3
            ),
            quote_batch_size=_parse_int_env(
                "AGU_FQGATE_QUOTE_BATCH_SIZE", 1, minimum=1, maximum=_MAX_QUOTE_BATCH
            ),
            instance_id=os.getenv("AGU_FQGATE_INSTANCE_ID", "").strip() or None,
        )


def build_fqgate_terms(*, enabled: bool, reviewed_at: date = date(2026, 12, 26)) -> ProviderTerms:
    """Return governance metadata for the FQGate local loopback adapter."""
    return ProviderTerms(
        provider_id=FQGATE_PROVIDER_ID,
        display_name="FQGate Local V2 Gateway",
        license_name="FQGate binary terms / FQGate-agent AGPL-3.0-only (HTTP boundary)",
        terms_url=FQGATE_TERMS_URL,
        allowed_use=(
            "Personal local market research via user-operated loopback FQGate (>=2.0.0); "
            "raw unadjusted bars only"
        ),
        redistribution="Prohibited; raw and derived market data must remain local",
        reviewed_at=reviewed_at,
        enabled=enabled,
    )


def to_agu_instrument_id(market: str, code: str) -> str:
    """Convert an FQGate V2 market+code pair into an Agu instrument identifier."""
    normalized_market = market.strip().upper()
    normalized_code = code.strip()
    if normalized_market not in _MARKET_TO_EXCHANGE:
        raise ValueError(
            f"Unsupported FQGate market {market!r}; "
            "FQGate V2 supports XSHG, XSHE, and XBEI only"
        )
    if not _BARE_CODE_RE.fullmatch(normalized_code):
        raise ValueError(f"Security code must be 6 digits: {code!r}")
    return f"{normalized_code}.{_MARKET_TO_EXCHANGE[normalized_market]}"


def to_fqgate_security(identifier: str) -> tuple[str, FqgateSecurity]:
    """Convert an explicit Agu or standard-market identifier to ``(agu_id, FqgateSecurity)``.

    Bare 6-digit codes are deliberately rejected so Shanghai indices (e.g. ``000001.SH``)
    and Shenzhen equities (e.g. ``000001.SZ``) can never be conflated.
    """
    normalized = identifier.strip().upper()
    if not normalized:
        raise ValueError("instrument identifier cannot be empty")
    if _BARE_CODE_RE.fullmatch(normalized):
        raise ValueError(
            f"Bare 6-digit code {identifier!r} is ambiguous; "
            "specify .SH/.SZ/.BJ or XSHG/XSHE/XBEI"
        )

    agu_match = _AGU_ID_RE.fullmatch(normalized)
    if agu_match is not None:
        code, exchange = agu_match.group(1), agu_match.group(2)
        market = _EXCHANGE_TO_MARKET.get(exchange)
        if market is None:
            raise ValueError(
                f"Exchange .{exchange} is not supported by FQGate V2 "
                "(only XSHG/.SH, XSHE/.SZ, and XBEI/.BJ are supported)"
            )
        return f"{code}.{exchange}", FqgateSecurity(market=market, code=code)

    std_match = _STD_ID_RE.fullmatch(normalized)
    if std_match is not None:
        market, code = std_match.group(1), std_match.group(2)
        agu_id = to_agu_instrument_id(market, code)
        return agu_id, FqgateSecurity(market=market, code=code)

    raise ValueError(
        f"Invalid instrument identifier {identifier!r}; "
        "expected e.g. 600519.SH, 000001.SZ, 920566.BJ, or XSHG:600519"
    )


def to_fqgate_index_security(identifier: str) -> tuple[str, FqgateSecurity]:
    """Map an explicit Agu or FQGate index identifier to ``(agu_index_id, FqgateSecurity)``.

    FQGate V2 uses Tonghuashun index codes for Shanghai indices (e.g. ``1A0001`` for
    ``000001.SH`` and ``1B0300`` for ``000300.SH``). Unmapped index codes fail closed.
    """
    normalized = identifier.strip().upper()
    if not normalized:
        raise ValueError("index identifier cannot be empty")
    if _BARE_CODE_RE.fullmatch(normalized):
        raise ValueError(
            f"Bare 6-digit index code {identifier!r} is ambiguous; "
            "specify e.g. 000001.SH, 000300.SH, or 399001.SZ"
        )

    if normalized in _SH_INDEX_TO_FQGATE:
        return normalized, FqgateSecurity(market="XSHG", code=_SH_INDEX_TO_FQGATE[normalized])

    ths_sh = _THS_SH_INDEX_RE.fullmatch(normalized) or _THS_SH_INDEX_STD_RE.fullmatch(normalized)
    if ths_sh is not None:
        code = ths_sh.group(1)
        agu_id = _FQGATE_TO_SH_INDEX.get(code, f"{code}.SH")
        return agu_id, FqgateSecurity(market="XSHG", code=code)

    sz_match = _SZ_INDEX_RE.fullmatch(normalized) or _SZ_INDEX_STD_RE.fullmatch(normalized)
    if sz_match is not None:
        code = sz_match.group(1)
        return f"{code}.SZ", FqgateSecurity(market="XSHE", code=code)

    raise ValueError(
        f"Unmapped FQGate index identifier {identifier!r}; "
        "use a verified index ID (000001.SH, 000016.SH, 000300.SH, 000688.SH, "
        "000852.SH, 000905.SH), XSHG:1Axxxx/1Bxxxx, or 399xxx.SZ"
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            newurl, code, f"FQGate redirect refused ({code})", headers, fp
        )


def _default_urllib_transport(request: FqgateHttpRequest) -> FqgateHttpResponse:
    """Send an HTTP request directly to loopback, bypassing proxies and redirects."""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirectHandler()
    )
    http_req = urllib.request.Request(
        request.url,
        data=request.body,
        headers=request.headers,
        method=request.method,
    )
    try:
        with opener.open(http_req, timeout=request.timeout_seconds) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return FqgateHttpResponse(
                status_code=int(resp.getcode() or 200),
                body=body,
                received_at=_utc_now(),
            )
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp is not None else ""
        return FqgateHttpResponse(
            status_code=int(exc.code),
            body=body,
            received_at=_utc_now(),
        )
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        http.client.HTTPException,
    ) as exc:
        raise FqgateUnavailableError(
            f"Unable to reach local FQGate service at {request.url}: {exc}"
        ) from exc


class FqgateHttpClient:
    """Minimal throttled, retry-bounded HTTP client for loopback FQGate V2 API."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_FQGATE_BASE_URL,
        timeout_seconds: float = 32.0,
        min_interval_ms: int = 50,
        max_retries: int = 1,
        instance_id: str | None = None,
        transport: FqgateTransport | None = None,
        clock: Callable[[], datetime] | None = None,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        self.base_url = normalize_fqgate_base_url(base_url)
        self.timeout_seconds = timeout_seconds
        self.min_interval_ms = min_interval_ms
        self.max_retries = max_retries
        self.instance_id = instance_id.strip() if instance_id else None
        self._transport = transport or _default_urllib_transport
        self._clock = clock or _utc_now
        self._sleeper = sleeper or time.sleep
        self._last_request_at: datetime | None = None
        self.requests_made = 0

    def get_json(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
        raw_mode: bool = False,
    ) -> tuple[Any, datetime]:
        url = self._build_url(path, params=params)
        return self._request_json(
            method="GET",
            url=url,
            headers={"Accept": "application/json"},
            body=None,
            raw_mode=raw_mode,
        )

    def post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        server_timeout_ms: int | None = None,
        raw_mode: bool = False,
    ) -> tuple[Any, datetime]:
        url = self._build_url(path)
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if server_timeout_ms is not None:
            headers["X-Request-Timeout-Ms"] = str(int(server_timeout_ms))
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        return self._request_json(
            method="POST",
            url=url,
            headers=headers,
            body=body,
            raw_mode=raw_mode,
        )

    def _build_url(self, path: str, *, params: dict[str, str] | None = None) -> str:
        if not path.startswith("/"):
            raise ValueError(f"FQGate request path must start with '/': {path!r}")
        url = f"{self.base_url}{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        return url

    def _throttle(self) -> None:
        if self.min_interval_ms <= 0 or self._last_request_at is None:
            return
        now = self._clock()
        elapsed_ms = (now - self._last_request_at).total_seconds() * 1_000.0
        remaining_ms = self.min_interval_ms - elapsed_ms
        if remaining_ms > 0:
            self._sleeper(remaining_ms / 1_000.0)

    def _request_json(
        self,
        *,
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
        raw_mode: bool,
    ) -> tuple[Any, datetime]:
        req_headers = (
            {**headers, "X-FQGate-Instance-Id": self.instance_id}
            if self.instance_id
            else headers
        )
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle()
            self._last_request_at = self._clock()
            self.requests_made += 1
            request = FqgateHttpRequest(
                method=method,
                url=url,
                headers=req_headers,
                body=body,
                timeout_seconds=self.timeout_seconds,
            )
            try:
                response = self._transport(request)
            except FqgateUnavailableError as exc:
                last_error = exc
                if attempt < self.max_retries:
                    self._sleeper(0.2 * (attempt + 1))
                    continue
                raise

            if (
                (response.status_code >= 500 or response.status_code == 429)
                and attempt < self.max_retries
            ):
                last_error = FqgateUnavailableError(
                    f"FQGate returned HTTP {response.status_code} for {url}"
                )
                self._sleeper(0.2 * (attempt + 1))
                continue

            received_at = response.received_at
            if received_at.tzinfo is None:
                received_at = received_at.replace(tzinfo=UTC)
            else:
                received_at = received_at.astimezone(UTC)

            if not response.body.strip():
                if response.status_code >= 400:
                    raise FqgateUnavailableError(
                        f"FQGate returned empty error response (HTTP {response.status_code})"
                    )
                raise FqgateApiError(
                    "FQGate returned an empty response body",
                    code="EMPTY_RESPONSE",
                    http_status=response.status_code,
                )

            try:
                parsed = json.loads(response.body)
            except json.JSONDecodeError as exc:
                if response.status_code >= 500:
                    raise FqgateUnavailableError(
                        f"FQGate returned non-JSON HTTP {response.status_code} response"
                    ) from exc
                raise FqgateApiError(
                    f"FQGate returned malformed JSON (HTTP {response.status_code})",
                    code="INVALID_JSON",
                    http_status=response.status_code,
                ) from exc

            if raw_mode:
                if response.status_code >= 400:
                    code, message = _extract_raw_error(parsed, response.status_code)
                    raise FqgateApiError(
                        message, code=code, http_status=response.status_code
                    )
                return parsed, received_at

            if not isinstance(parsed, dict):
                raise FqgateApiError(
                    f"FQGate returned unexpected payload shape (HTTP {response.status_code})",
                    code="INVALID_ENVELOPE",
                    http_status=response.status_code,
                )
            code = parsed.get("code")
            if response.status_code >= 400 or code != 0:
                message = str(
                    parsed.get("message")
                    or parsed.get("error")
                    or f"FQGate request failed (HTTP {response.status_code})"
                )
                raise FqgateApiError(
                    message,
                    code=code if isinstance(code, int | str) else "REQUEST_FAILED",
                    http_status=response.status_code,
                )
            return parsed.get("data"), received_at

        assert last_error is not None
        raise last_error


def _extract_raw_error(payload: Any, http_status: int) -> tuple[int | str, str]:
    if isinstance(payload, dict):
        raw_code = payload.get("code")
        code = raw_code if isinstance(raw_code, int | str) else "REQUEST_FAILED"
        raw_msg = payload.get("message") or payload.get("error")
        message = str(raw_msg) if raw_msg else f"FQGate request failed (HTTP {http_status})"
        return code, message
    return "REQUEST_FAILED", f"FQGate request failed (HTTP {http_status})"


def _opt_decimal(value: Any, field: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} cannot be a boolean")
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        if not cleaned:
            return None
        value = cleaned
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field} must be a valid finite decimal") from exc
    if not number.is_finite():
        raise ValueError(f"{field} must be a valid finite decimal")
    return number


def _opt_volume(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("volume cannot be a boolean")
    if isinstance(value, int):
        if value < 0:
            raise ValueError("volume must be a non-negative integer")
        return value
    if isinstance(value, float):
        if not value.is_integer() or value < 0:
            raise ValueError("volume must be a non-negative integer")
        return int(value)
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        if not cleaned:
            return None
        dec = _opt_decimal(cleaned, "volume")
        assert dec is not None
        if dec < 0 or dec != dec.to_integral_value():
            raise ValueError("volume must be a non-negative integer")
        return int(dec)
    raise ValueError("volume must be a non-negative integer")


def _extract_trade_date(record: dict[str, Any]) -> date | None:
    trading_date = record.get("trading_date")
    if isinstance(trading_date, str) and trading_date.strip():
        return date.fromisoformat(trading_date.strip())
    for key in ("event_time", "start_time"):
        raw = record.get(key)
        if isinstance(raw, str) and raw.strip():
            parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=_SHANGHAI_TZ)
            return parsed.astimezone(_SHANGHAI_TZ).date()
    return None


def _extract_source_asof(record: dict[str, Any], fetched_at: datetime) -> datetime:
    for key in ("source_asof", "published_at"):
        raw = record.get(key)
        if isinstance(raw, str) and raw.strip():
            parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed.astimezone(UTC)
    return fetched_at


def _normalize_instrument_ids(instrument_ids: Sequence[str]) -> list[tuple[str, FqgateSecurity]]:
    if not instrument_ids:
        raise ValueError("instrument_ids cannot be empty")
    seen: set[str] = set()
    resolved: list[tuple[str, FqgateSecurity]] = []
    for raw in instrument_ids:
        agu_id, security = to_fqgate_security(raw)
        if agu_id not in seen:
            seen.add(agu_id)
            resolved.append((agu_id, security))
    if len(resolved) > _MAX_FETCH_INSTRUMENTS:
        raise ValueError(
            f"FQGate bar fetches are bounded to {_MAX_FETCH_INSTRUMENTS} instruments per call"
        )
    return resolved


def _normalize_index_ids(index_ids: Sequence[str]) -> list[tuple[str, FqgateSecurity]]:
    if not index_ids:
        raise ValueError("index_ids cannot be empty")
    seen: set[str] = set()
    resolved: list[tuple[str, FqgateSecurity]] = []
    for raw in index_ids:
        agu_id, security = to_fqgate_index_security(raw)
        if agu_id not in seen:
            seen.add(agu_id)
            resolved.append((agu_id, security))
    if len(resolved) > _MAX_FETCH_INSTRUMENTS:
        raise ValueError(
            f"FQGate index fetches are bounded to {_MAX_FETCH_INSTRUMENTS} indices per call"
        )
    return resolved


class FqgateMarketDataProvider:
    """Loopback FQGate V2 provider implementing Agu's ``MarketDataProvider`` protocol."""

    def __init__(
        self,
        settings: FqgateSettings | None = None,
        *,
        client: FqgateHttpClient | None = None,
    ) -> None:
        self.settings = settings or FqgateSettings.from_env()
        self.terms = build_fqgate_terms(
            enabled=self.settings.enabled,
            reviewed_at=self.settings.reviewed_at,
        )
        self.client = client or FqgateHttpClient(
            base_url=self.settings.base_url,
            timeout_seconds=self.settings.timeout_seconds,
            min_interval_ms=self.settings.min_interval_ms,
            max_retries=self.settings.max_retries,
            instance_id=self.settings.instance_id,
        )
        self.last_fetch_diagnostics: FqgateFetchDiagnostics | None = None

    def _require_enabled(self) -> None:
        if not self.terms.enabled:
            raise FqgateDisabledError(
                "FQGate provider is disabled by default. Set AGU_FQGATE_ENABLED=true "
                "or pass explicit opt-in after verifying local FQGate terms."
            )

    def check_health(self) -> FqgateHealthStatus:
        """Probe ``GET /v2/system/health`` regardless of ingestion opt-in state."""
        payload, checked_at = self.client.get_json("/v2/system/health", raw_mode=True)
        if not isinstance(payload, dict):
            return FqgateHealthStatus(ready=False, status="invalid_response", checked_at=checked_at)
        if "data" in payload and isinstance(payload.get("data"), dict) and "code" in payload:
            if payload.get("code") != 0:
                status = str(payload.get("message") or "error")
                return FqgateHealthStatus(ready=False, status=status, checked_at=checked_at)
            status = str(payload["data"].get("status") or "unknown")
        else:
            status = str(payload.get("status") or "unknown")
        return FqgateHealthStatus(ready=status == "ready", status=status, checked_at=checked_at)

    def search_instruments(
        self,
        query: str,
        *,
        markets: Sequence[str] = ("XSHG", "XSHE", "XBEI"),
    ) -> tuple[FqgateInstrumentMatch, ...]:
        self._require_enabled()
        pattern = query.strip()
        if not pattern:
            raise ValueError("search query cannot be empty")
        normalized_markets = tuple(dict.fromkeys(m.strip().upper() for m in markets))
        if not normalized_markets or any(m not in _SUPPORTED_MARKETS for m in normalized_markets):
            raise ValueError("markets must contain only XSHG, XSHE, and/or XBEI")

        request_markets: tuple[str | None, ...] = (
            (None,) if set(normalized_markets) == _SUPPORTED_MARKETS else normalized_markets
        )
        results: dict[str, FqgateInstrumentMatch] = {}
        for market in request_markets:
            params = {"query": pattern} if market is None else {"query": pattern, "market": market}
            data, _ = self.client.get_json("/v2/instruments/search", params=params)
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                sec = item.get("security")
                if not isinstance(sec, dict):
                    continue
                sec_market = str(sec.get("market") or market or "").strip().upper()
                sec_code = str(sec.get("code") or "").strip()
                if not sec_code or sec_market not in _SUPPORTED_MARKETS:
                    continue
                agu_id = to_agu_instrument_id(sec_market, sec_code)
                results[agu_id] = FqgateInstrumentMatch(
                    instrument_id=agu_id,
                    market=sec_market,
                    code=sec_code,
                    name=str(item.get("name") or sec_code).strip(),
                )
        return tuple(results.values())

    def fetch_instrument_catalog(
        self,
        *,
        catalogs: Sequence[str] = ("mainland_stock", "beijing_stock"),
        page_size: int = 10_000,
    ) -> Iterator[Instrument]:
        """Yield stock master records from FQGate V2 ``GET /v2/instruments``.

        Listing and delisting dates are not supplied by this endpoint and remain ``None``.
        """
        self._require_enabled()
        normalized_catalogs = tuple(dict.fromkeys(c.strip().lower() for c in catalogs if c.strip()))
        if not normalized_catalogs or any(
            c not in _SUPPORTED_CATALOGS for c in normalized_catalogs
        ):
            raise ValueError("catalogs must contain only mainland_stock and/or beijing_stock")
        if not 1 <= page_size <= 10_000:
            raise ValueError("page_size must be between 1 and 10000")

        seen: set[str] = set()
        for catalog in normalized_catalogs:
            offset = 0
            for _page in range(_MAX_CATALOG_PAGES):
                try:
                    data, fetched_at = self.client.get_json(
                        "/v2/instruments",
                        params={
                            "catalog": catalog,
                            "offset": str(offset),
                            "limit": str(page_size),
                        },
                    )
                except FqgateApiError as exc:
                    if offset > 0 and exc.http_status == 502:
                        break
                    raise
                items = data.get("items") if isinstance(data, dict) else None
                if not isinstance(items, list) or not items:
                    break
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    sec = item.get("security")
                    if not isinstance(sec, dict):
                        continue
                    sec_market = str(sec.get("market") or "").strip().upper()
                    sec_code = str(sec.get("code") or "").strip()
                    if sec_market not in _SUPPORTED_MARKETS or not _BARE_CODE_RE.fullmatch(
                        sec_code
                    ):
                        continue
                    agu_id = to_agu_instrument_id(sec_market, sec_code)
                    if agu_id in seen:
                        continue
                    seen.add(agu_id)
                    yield Instrument(
                        instrument_id=agu_id,
                        symbol=sec_code,
                        exchange=_MARKET_TO_EXCHANGE[sec_market],
                        name=str(item.get("name") or sec_code).strip(),
                        instrument_type="stock",
                        status="active",
                        source_asof=fetched_at,
                        list_date=None,
                        delist_date=None,
                    )
                if len(items) < page_size:
                    break
                offset += len(items)

    def fetch_trading_calendar(
        self,
        start_date: date,
        end_date: date,
        *,
        exchanges: Sequence[str] = ("SH", "SZ"),
    ) -> Iterator[TradingSession]:
        """Yield exchange trading sessions from ``GET /v2/market/calendars/trading-days``.

        FQGate V2 currently supports ``XSHG`` (``SH``) and ``XSHE`` (``SZ``) only.
        """
        self._require_enabled()
        if start_date > end_date:
            raise ValueError("start_date must not be after end_date")
        normalized_exchanges = tuple(
            dict.fromkeys(ex.strip().upper() for ex in exchanges if ex.strip())
        )
        if not normalized_exchanges or any(
            ex not in _SUPPORTED_CALENDAR_EXCHANGES for ex in normalized_exchanges
        ):
            raise ValueError(
                "FQGate V2 trading-day calendar supports SH and SZ exchanges only"
            )

        lookback_start = start_date - timedelta(days=20)
        for exchange in normalized_exchanges:
            data, fetched_at = self.client.get_json(
                "/v2/market/calendars/trading-days",
                params={
                    "market": _EXCHANGE_TO_MARKET[exchange],
                    "start_date": lookback_start.isoformat(),
                    "end_date": end_date.isoformat(),
                },
            )
            items = data.get("items") if isinstance(data, dict) else None
            open_dates_set: set[date] = set()
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    raw_date = item.get("trading_date")
                    if isinstance(raw_date, str) and raw_date.strip():
                        open_dates_set.add(date.fromisoformat(raw_date.strip()))

            open_dates_sorted = sorted(open_dates_set)
            prev_open: date | None = None
            open_idx = 0
            while open_idx < len(open_dates_sorted) and open_dates_sorted[open_idx] < start_date:
                prev_open = open_dates_sorted[open_idx]
                open_idx += 1

            current = start_date
            while current <= end_date:
                is_open = current in open_dates_set
                yield TradingSession(
                    exchange=exchange,
                    trade_date=current,
                    is_open=is_open,
                    previous_trade_date=prev_open,
                    source_asof=fetched_at,
                )
                if is_open:
                    prev_open = current
                current += timedelta(days=1)

    def _fetch_bar_records(
        self,
        security: FqgateSecurity,
        start_date: date,
        end_date: date,
    ) -> tuple[list[dict[str, Any]], datetime]:
        data, fetched_at = self.client.post_json(
            "/v2/market/bars",
            {
                "security": security.to_payload(),
                "range": {
                    "type": "date_range",
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                },
                "adjustment": "none",
                "interval": "day",
            },
            server_timeout_ms=30_000,
        )
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return [], fetched_at
        return [item for item in items if isinstance(item, dict)], fetched_at

    def _parse_bar_fields(
        self,
        record: dict[str, Any],
        *,
        start_date: date,
        end_date: date,
        fetched_at: datetime,
    ) -> tuple[date, Decimal, Decimal, Decimal, Decimal, int, Decimal | None, datetime] | None:
        trade_date = _extract_trade_date(record)
        if trade_date is None or trade_date < start_date or trade_date > end_date:
            return None

        open_price = _opt_decimal(record.get("open"), "open")
        high_price = _opt_decimal(record.get("high"), "high")
        low_price = _opt_decimal(record.get("low"), "low")
        close_price = _opt_decimal(record.get("close"), "close")
        if close_price is None:
            close_price = _opt_decimal(record.get("latest"), "latest")
        volume = _opt_volume(record.get("volume"))
        turnover = _opt_decimal(record.get("transaction_amount"), "transaction_amount")

        prices = (open_price, high_price, low_price, close_price)
        if all(p is None or p <= 0 for p in prices) and (volume is None or volume == 0):
            return None

        if any(p is None for p in prices):
            raise ValueError(f"Incomplete OHLC bar returned for {trade_date.isoformat()}")
        assert (
            open_price is not None
            and high_price is not None
            and low_price is not None
            and close_price is not None
        )
        if min(open_price, high_price, low_price, close_price) <= 0:
            raise ValueError(f"Non-positive OHLC price returned for {trade_date.isoformat()}")
        if high_price < max(open_price, close_price, low_price):
            raise ValueError(f"OHLC invariant violated (high) for {trade_date.isoformat()}")
        if low_price > min(open_price, close_price, high_price):
            raise ValueError(f"OHLC invariant violated (low) for {trade_date.isoformat()}")

        final_volume = 0 if volume is None else volume
        if turnover is not None and turnover < 0:
            raise ValueError(f"Negative turnover returned for {trade_date.isoformat()}")
        source_asof = _extract_source_asof(record, fetched_at)
        return (
            trade_date,
            open_price,
            high_price,
            low_price,
            close_price,
            final_volume,
            turnover,
            source_asof,
        )

    def fetch_daily_bars(
        self,
        start_date: date,
        end_date: date,
        instrument_ids: Sequence[str],
    ) -> Iterator[DailyBar]:
        """Yield unadjusted daily bars for explicit securities with UTC response timestamps."""
        self._require_enabled()
        if start_date > end_date:
            raise ValueError("start_date must not be after end_date")
        resolved = _normalize_instrument_ids(instrument_ids)
        requests_before = self.client.requests_made
        rows_returned = 0
        placeholders_skipped = 0

        for agu_id, security in resolved:
            records, fetched_at = self._fetch_bar_records(security, start_date, end_date)
            for record in records:
                parsed = self._parse_bar_fields(
                    record,
                    start_date=start_date,
                    end_date=end_date,
                    fetched_at=fetched_at,
                )
                if parsed is None:
                    trade_date = _extract_trade_date(record)
                    if trade_date is not None and start_date <= trade_date <= end_date:
                        placeholders_skipped += 1
                    continue
                (
                    trade_date,
                    open_price,
                    high_price,
                    low_price,
                    close_price,
                    volume,
                    turnover,
                    source_asof,
                ) = parsed
                rows_returned += 1
                yield DailyBar(
                    instrument_id=agu_id,
                    trade_date=trade_date,
                    open=open_price,
                    high=high_price,
                    low=low_price,
                    close=close_price,
                    volume=volume,
                    turnover=turnover,
                    source_asof=source_asof,
                )

        self.last_fetch_diagnostics = FqgateFetchDiagnostics(
            requests_made=self.client.requests_made - requests_before,
            rows_returned=rows_returned,
            placeholder_rows_skipped=placeholders_skipped,
        )

    def fetch_index_bars(
        self,
        start_date: date,
        end_date: date,
        index_ids: Sequence[str],
    ) -> Iterator[IndexBar]:
        """Yield unadjusted daily index bars for explicit index IDs (e.g. ``000300.SH``)."""
        self._require_enabled()
        if start_date > end_date:
            raise ValueError("start_date must not be after end_date")
        resolved = _normalize_index_ids(index_ids)
        requests_before = self.client.requests_made
        rows_returned = 0
        placeholders_skipped = 0

        for agu_id, security in resolved:
            records, fetched_at = self._fetch_bar_records(security, start_date, end_date)
            for record in records:
                parsed = self._parse_bar_fields(
                    record,
                    start_date=start_date,
                    end_date=end_date,
                    fetched_at=fetched_at,
                )
                if parsed is None:
                    trade_date = _extract_trade_date(record)
                    if trade_date is not None and start_date <= trade_date <= end_date:
                        placeholders_skipped += 1
                    continue
                (
                    trade_date,
                    open_price,
                    high_price,
                    low_price,
                    close_price,
                    volume,
                    turnover,
                    source_asof,
                ) = parsed
                rows_returned += 1
                yield IndexBar(
                    index_id=agu_id,
                    trade_date=trade_date,
                    open=open_price,
                    high=high_price,
                    low=low_price,
                    close=close_price,
                    volume=volume,
                    turnover=turnover,
                    source_asof=source_asof,
                )

        self.last_fetch_diagnostics = FqgateFetchDiagnostics(
            requests_made=self.client.requests_made - requests_before,
            rows_returned=rows_returned,
            placeholder_rows_skipped=placeholders_skipped,
        )

    def fetch_realtime_quotes(
        self,
        instrument_ids: Sequence[str],
    ) -> tuple[FqgateRealtimeQuote, ...]:
        """Fetch mainland quote snapshots grouped by market and bounded by ``quote_batch_size``.

        Free-tier Tonghuashun direct connections accept only one security per request, so
        ``quote_batch_size`` defaults to ``1``.
        """
        self._require_enabled()
        resolved = _normalize_instrument_ids(instrument_ids)
        by_market: dict[str, list[tuple[str, FqgateSecurity]]] = {}
        for item in resolved:
            by_market.setdefault(item[1].market, []).append(item)

        batch_size = self.settings.quote_batch_size
        quotes: list[FqgateRealtimeQuote] = []
        for market_items in by_market.values():
            for offset in range(0, len(market_items), batch_size):
                chunk = market_items[offset : offset + batch_size]
                data, fetched_at = self.client.post_json(
                    "/v2/market/quotes/mainland",
                    {
                        "securities": [security.to_payload() for _, security in chunk],
                        "fields": list(_QUOTE_FIELDS),
                    },
                    server_timeout_ms=3_000,
                )
                items = data.get("items") if isinstance(data, dict) else None
                if not isinstance(items, list):
                    continue
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    sec = item.get("security")
                    if not isinstance(sec, dict):
                        continue
                    market = str(sec.get("market") or "").strip().upper()
                    code = str(sec.get("code") or "").strip()
                    if market not in _SUPPORTED_MARKETS or not code:
                        continue
                    raw_name = item.get("security_name")
                    security_name = (
                        raw_name.strip()
                        if isinstance(raw_name, str) and raw_name.strip()
                        else None
                    )
                    quotes.append(
                        FqgateRealtimeQuote(
                            instrument_id=to_agu_instrument_id(market, code),
                            security_name=security_name,
                            previous_close=_opt_decimal(
                                item.get("previous_close"), "previous_close"
                            ),
                            open=_opt_decimal(item.get("open"), "open"),
                            high=_opt_decimal(item.get("high"), "high"),
                            low=_opt_decimal(item.get("low"), "low"),
                            latest=_opt_decimal(item.get("latest"), "latest"),
                            volume=_opt_volume(item.get("volume")),
                            turnover=_opt_decimal(
                                item.get("transaction_amount"), "transaction_amount"
                            ),
                            source_asof=_extract_source_asof(item, fetched_at),
                        )
                    )
        return tuple(quotes)
