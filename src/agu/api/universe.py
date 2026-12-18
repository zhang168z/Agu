"""Read-only event-date point-in-time universe API."""

from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agu.config import Settings
from agu.storage import open_database
from agu.universe import resolve_point_in_time_universe


class UniverseMemberResponse(BaseModel):
    instrument_id: str
    symbol: str
    exchange: str
    name: str
    status: str
    listing_date: date
    delist_date: date | None
    board: str
    security_status: str
    classification_effective_from: date


class PointInTimeUniverseResponse(BaseModel):
    trade_date: date
    asof: datetime
    master_snapshot_count: int
    eligible_count: int
    ambiguous_master_count: int
    delisted_count: int
    not_yet_listed_count: int
    unknown_listing_date_count: int
    listing_date_conflict_count: int
    unclassified_count: int
    ambiguous_classification_count: int
    classification_coverage_pct: float | None
    universe_basis: str
    items: list[UniverseMemberResponse]


def build_universe_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/universe", tags=["research"])

    @router.get("/point-in-time", response_model=PointInTimeUniverseResponse)
    def point_in_time_universe(
        trade_date: date,
        asof: datetime,
    ) -> PointInTimeUniverseResponse:
        if asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        try:
            connection = open_database(settings, read_only=True)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        try:
            required_tables = {
                "instrument_master_versions",
                "instrument_classifications",
                "trade_calendar_versions",
            }
            available = {
                row[0]
                for row in connection.execute(
                    """
                    SELECT table_name FROM information_schema.tables
                    WHERE table_schema='main'
                    """
                ).fetchall()
            }
            missing = required_tables - available
            if missing:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Point-in-time universe storage is incomplete; missing tables: "
                        + ", ".join(sorted(missing))
                    ),
                )
            try:
                result = resolve_point_in_time_universe(
                    connection,
                    trade_date=trade_date,
                    asof=asof,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            except LookupError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

            return PointInTimeUniverseResponse(
                trade_date=result.trade_date,
                asof=result.asof,
                master_snapshot_count=result.master_snapshot_count,
                eligible_count=result.eligible_count,
                ambiguous_master_count=result.ambiguous_master_count,
                delisted_count=result.delisted_count,
                not_yet_listed_count=result.not_yet_listed_count,
                unknown_listing_date_count=result.unknown_listing_date_count,
                listing_date_conflict_count=result.listing_date_conflict_count,
                unclassified_count=result.unclassified_count,
                ambiguous_classification_count=result.ambiguous_classification_count,
                classification_coverage_pct=result.classification_coverage_pct,
                universe_basis=(
                    "event-date effective listing/delisting and classification; "
                    "source_asof and ingested_at both constrained by decision cutoff; "
                    "ambiguous and unknown records excluded"
                ),
                items=[
                    UniverseMemberResponse(
                        instrument_id=item.instrument_id,
                        symbol=item.symbol,
                        exchange=item.exchange,
                        name=item.name,
                        status=item.status,
                        listing_date=item.listing_date,
                        delist_date=item.delist_date,
                        board=item.board,
                        security_status=item.security_status,
                        classification_effective_from=item.classification_effective_from,
                    )
                    for item in result.members
                ],
            )
        finally:
            connection.close()

    return router
