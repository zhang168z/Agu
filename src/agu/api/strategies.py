"""Operator-facing strategy version governance API."""

from __future__ import annotations  # noqa: I001

from datetime import datetime

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from agu.config import Settings
from agu.storage import API_WRITE_LOCK, open_api_database
from agu.strategy_governance import (
    StrategyVersionEvent,
    StrategyVersionState,
    approve_strategy_version,
    create_strategy_version,
    list_strategy_events,
    list_strategy_versions,
    record_strategy_validation,
    reject_strategy_version,
)


class CreateStrategyVersionRequest(BaseModel):
    strategy_id: str
    strategy_name: str
    hypothesis: str
    config: dict[str, object]
    code_hash: str
    created_by: str
    parent_version: int | None = None


class ValidationRequest(BaseModel):
    actor: str
    evidence: dict[str, object]


class ApprovalRequest(BaseModel):
    approved_by: str
    approval_note: str


class RejectionRequest(BaseModel):
    rejected_by: str
    reason: str


class StrategyVersionResponse(BaseModel):
    strategy_id: str
    version: int
    strategy_name: str
    hypothesis: str
    config: dict[str, object]
    code_hash: str
    parent_version: int | None
    created_by: str
    created_at: datetime
    status: str
    latest_event_at: datetime
    latest_event_type: str


class StrategyVersionListResponse(BaseModel):
    count: int
    items: list[StrategyVersionResponse]


class StrategyEventResponse(BaseModel):
    event_id: str
    strategy_id: str
    version: int
    event_type: str
    from_status: str | None
    to_status: str
    actor: str
    event_at: datetime
    details: dict[str, object]


class StrategyEventListResponse(BaseModel):
    count: int
    items: list[StrategyEventResponse]


class StrategyTransitionResponse(BaseModel):
    version: StrategyVersionResponse
    manual_action_required: bool


def _version_response(value: StrategyVersionState) -> StrategyVersionResponse:
    return StrategyVersionResponse(
        strategy_id=value.strategy_id,
        version=value.version,
        strategy_name=value.strategy_name,
        hypothesis=value.hypothesis,
        config=value.config,
        code_hash=value.code_hash,
        parent_version=value.parent_version,
        created_by=value.created_by,
        created_at=value.created_at,
        status=value.status,
        latest_event_at=value.latest_event_at,
        latest_event_type=value.latest_event_type,
    )


def _event_response(value: StrategyVersionEvent) -> StrategyEventResponse:
    return StrategyEventResponse(
        event_id=value.event_id,
        strategy_id=value.strategy_id,
        version=value.version,
        event_type=value.event_type,
        from_status=value.from_status,
        to_status=value.to_status,
        actor=value.actor,
        event_at=value.event_at,
        details=value.details,
    )


def create_strategy_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/strategies", tags=["strategies"])

    def open_strategy_database(*, read_only: bool):
        del read_only
        if not (settings.data_dir / "agu.duckdb").is_file():
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            )
        try:
            connection = open_api_database(settings)
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=409,
                detail="Storage is not initialized.",
            ) from exc
        has_table = connection.execute(
            """
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema='main' AND table_name='strategy_versions'
            """
        ).fetchone()[0]
        if not has_table:
            connection.close()
            raise HTTPException(
                status_code=409,
                detail="Strategy governance is unavailable. Initialize schema version 11.",
            )
        return connection

    @router.post("/versions", response_model=StrategyTransitionResponse)
    def create_version(
        request: CreateStrategyVersionRequest,
    ) -> StrategyTransitionResponse:
        with API_WRITE_LOCK:
            connection = open_strategy_database(read_only=False)
            try:
                try:
                    result = create_strategy_version(
                        connection,
                        strategy_id=request.strategy_id,
                        strategy_name=request.strategy_name,
                        hypothesis=request.hypothesis,
                        config=request.config,
                        code_hash=request.code_hash,
                        created_by=request.created_by,
                        parent_version=request.parent_version,
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                return StrategyTransitionResponse(
                    version=_version_response(result),
                    manual_action_required=True,
                )
            finally:
                connection.close()

    @router.get("/versions", response_model=StrategyVersionListResponse)
    def list_versions(
        strategy_id: str | None = None,
        status: str | None = None,
        limit: int = Query(default=200, ge=1, le=1_000),
    ) -> StrategyVersionListResponse:
        connection = open_strategy_database(read_only=True)
        try:
            try:
                items = list_strategy_versions(
                    connection,
                    strategy_id=strategy_id,
                    status=status,
                    limit=limit,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return StrategyVersionListResponse(
                count=len(items),
                items=[_version_response(item) for item in items],
            )
        finally:
            connection.close()

    @router.get(
        "/versions/{strategy_id}/{version}/events",
        response_model=StrategyEventListResponse,
    )
    def list_events(strategy_id: str, version: int) -> StrategyEventListResponse:
        connection = open_strategy_database(read_only=True)
        try:
            items = list_strategy_events(
                connection,
                strategy_id=strategy_id,
                version=version,
            )
            return StrategyEventListResponse(
                count=len(items),
                items=[_event_response(item) for item in items],
            )
        finally:
            connection.close()

    @router.post(
        "/versions/{strategy_id}/{version}/validate",
        response_model=StrategyTransitionResponse,
    )
    def validate_version(
        strategy_id: str,
        version: int,
        request: ValidationRequest,
    ) -> StrategyTransitionResponse:
        with API_WRITE_LOCK:
            connection = open_strategy_database(read_only=False)
            try:
                try:
                    result = record_strategy_validation(
                        connection,
                        strategy_id=strategy_id,
                        version=version,
                        actor=request.actor,
                        evidence=request.evidence,
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                return StrategyTransitionResponse(
                    version=_version_response(result),
                    manual_action_required=result.status == "validated",
                )
            finally:
                connection.close()

    @router.post(
        "/versions/{strategy_id}/{version}/approve",
        response_model=StrategyTransitionResponse,
    )
    def approve_version(
        strategy_id: str,
        version: int,
        request: ApprovalRequest,
    ) -> StrategyTransitionResponse:
        with API_WRITE_LOCK:
            connection = open_strategy_database(read_only=False)
            try:
                try:
                    result = approve_strategy_version(
                        connection,
                        strategy_id=strategy_id,
                        version=version,
                        approved_by=request.approved_by,
                        approval_note=request.approval_note,
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                return StrategyTransitionResponse(
                    version=_version_response(result),
                    manual_action_required=False,
                )
            finally:
                connection.close()

    @router.post(
        "/versions/{strategy_id}/{version}/reject",
        response_model=StrategyTransitionResponse,
    )
    def reject_version(
        strategy_id: str,
        version: int,
        request: RejectionRequest,
    ) -> StrategyTransitionResponse:
        with API_WRITE_LOCK:
            connection = open_strategy_database(read_only=False)
            try:
                try:
                    result = reject_strategy_version(
                        connection,
                        strategy_id=strategy_id,
                        version=version,
                        rejected_by=request.rejected_by,
                        reason=request.reason,
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                return StrategyTransitionResponse(
                    version=_version_response(result),
                    manual_action_required=False,
                )
            finally:
                connection.close()

    return router
