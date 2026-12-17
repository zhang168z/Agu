"""Provider contract for explicitly approved market-data sources."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from collections.abc import Iterable, Sequence
from typing import Protocol

from agu.ingestion import DailyBar


@dataclass(frozen=True, slots=True)
class ProviderTerms:
    provider_id: str
    display_name: str
    license_name: str
    terms_url: str
    allowed_use: str
    redistribution: str
    reviewed_at: date
    enabled: bool = False


class MarketDataProvider(Protocol):
    """A provider must expose provenance and return normalized, point-in-time records."""

    terms: ProviderTerms

    def fetch_daily_bars(
        self,
        start_date: date,
        end_date: date,
        instrument_ids: Sequence[str],
    ) -> Iterable[DailyBar]:
        """Yield daily bars; implementations must not silently rewrite source timestamps."""
        ...
