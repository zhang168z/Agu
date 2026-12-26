"""Market-data provider interfaces and opt-in adapters."""

from agu.providers.base import MarketDataProvider, ProviderTerms
from agu.providers.fqgate import (
    FQGATE_ATTRIBUTION,
    FQGATE_PROVIDER_ID,
    FqgateApiError,
    FqgateDisabledError,
    FqgateFetchDiagnostics,
    FqgateHealthStatus,
    FqgateHttpClient,
    FqgateInstrumentMatch,
    FqgateMarketDataProvider,
    FqgateRealtimeQuote,
    FqgateSettings,
    FqgateUnavailableError,
    normalize_fqgate_base_url,
    to_agu_instrument_id,
    to_fqgate_index_security,
    to_fqgate_security,
)

__all__ = [
    "FQGATE_ATTRIBUTION",
    "FQGATE_PROVIDER_ID",
    "FqgateApiError",
    "FqgateDisabledError",
    "FqgateFetchDiagnostics",
    "FqgateHealthStatus",
    "FqgateHttpClient",
    "FqgateInstrumentMatch",
    "FqgateMarketDataProvider",
    "FqgateRealtimeQuote",
    "FqgateSettings",
    "FqgateUnavailableError",
    "MarketDataProvider",
    "ProviderTerms",
    "normalize_fqgate_base_url",
    "to_agu_instrument_id",
    "to_fqgate_index_security",
    "to_fqgate_security",
]
