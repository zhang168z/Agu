"""Read-only market-data query router facade.

Routes are split by domain into:
- ``agu.api.market_overview``
- ``agu.api.screening``
- ``agu.api.stock_analysis``
Shared Pydantic schemas live in ``agu.api.schemas_market``.
"""

from __future__ import annotations

from fastapi import APIRouter

from agu.api.market_overview import build_market_overview_router
from agu.api.schemas_market import *  # noqa: F403
from agu.api.screening import build_screening_router
from agu.api.stock_analysis import build_stock_analysis_router
from agu.config import Settings


def build_market_data_router(settings: Settings) -> APIRouter:
    router = APIRouter()
    router.include_router(build_market_overview_router(settings))
    router.include_router(build_screening_router(settings))
    router.include_router(build_stock_analysis_router(settings))
    return router
