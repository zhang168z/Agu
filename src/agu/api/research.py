"""Read-only API router for deterministic multi-agent research reports."""

from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agu.config import Settings
from agu.daily_ops import (
    generate_daily_ops_report,
    list_daily_ops_reports,
    read_daily_ops_report,
)
from agu.research_agents import generate_multi_agent_research_report
from agu.storage import open_database


class ResearchReportRequest(BaseModel):
    instrument_id: str
    trade_date: date
    asof: datetime
    benchmark_index_id: str | None = "000300.SH"
    lookback_sessions: int = 120
    source: str | None = None
    fundamental_source: str | None = None


class ResearchEvidenceResponse(BaseModel):
    evidence_id: str
    source_module: str
    metric: str
    value: str
    asof: str
    note: str


class AgentOpinionResponse(BaseModel):
    role_id: str
    role_name: str
    stance: str
    confidence: str
    summary: str
    key_points: list[str]
    evidence_ids: list[str]


class DebateRoundResponse(BaseModel):
    bull_thesis: list[str]
    bear_thesis: list[str]
    bull_evidence_ids: list[str]
    bear_evidence_ids: list[str]
    balance_assessment: str


class RiskReviewResponse(BaseModel):
    risk_level: str
    risk_flags: list[str]
    position_guidance: str
    blocking_issues: list[str]
    evidence_ids: list[str]


class EvidenceAuditResponse(BaseModel):
    passed: bool
    total_evidence_items: int
    cited_evidence_ids: int
    dangling_citations: list[str]
    numeric_integrity: str


class DailyReportGenerateRequest(BaseModel):
    trade_date: date
    asof: datetime
    top_n: int = 3
    benchmark_index_id: str | None = "000300.SH"


class DailyReportFileResponse(BaseModel):
    filename: str
    trade_date: str
    size_bytes: int
    modified_at: datetime


class DailyReportContentResponse(BaseModel):
    filename: str
    markdown_content: str


class ResearchReportResponse(BaseModel):
    report_id: str
    instrument_id: str
    instrument_name: str | None
    trade_date: date
    asof: datetime
    benchmark_index_id: str | None
    mode: str
    overall_stance: str
    conviction_score: int
    executive_summary: str
    analyst_opinions: list[AgentOpinionResponse]
    debate: DebateRoundResponse
    risk_review: RiskReviewResponse
    evidence: list[ResearchEvidenceResponse]
    audit: EvidenceAuditResponse
    markdown_report: str
    warnings: list[str]
    disclaimer: str


def build_research_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/v1/research", tags=["research"])

    @router.post("/reports/generate", response_model=ResearchReportResponse)
    def generate_report(request: ResearchReportRequest) -> ResearchReportResponse:
        if request.asof.tzinfo is None:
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
            try:
                report = generate_multi_agent_research_report(
                    connection,
                    instrument_id=request.instrument_id,
                    trade_date=request.trade_date,
                    asof=request.asof,
                    benchmark_index_id=request.benchmark_index_id,
                    lookback_sessions=request.lookback_sessions,
                    source=request.source,
                    fundamental_source=request.fundamental_source,
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return ResearchReportResponse(
                report_id=report.report_id,
                instrument_id=report.instrument_id,
                instrument_name=report.instrument_name,
                trade_date=report.trade_date,
                asof=report.asof,
                benchmark_index_id=report.benchmark_index_id,
                mode=report.mode,
                overall_stance=report.overall_stance,
                conviction_score=report.conviction_score,
                executive_summary=report.executive_summary,
                analyst_opinions=[
                    AgentOpinionResponse(
                        role_id=op.role_id,
                        role_name=op.role_name,
                        stance=op.stance,
                        confidence=op.confidence,
                        summary=op.summary,
                        key_points=list(op.key_points),
                        evidence_ids=list(op.evidence_ids),
                    )
                    for op in report.analyst_opinions
                ],
                debate=DebateRoundResponse(
                    bull_thesis=list(report.debate.bull_thesis),
                    bear_thesis=list(report.debate.bear_thesis),
                    bull_evidence_ids=list(report.debate.bull_evidence_ids),
                    bear_evidence_ids=list(report.debate.bear_evidence_ids),
                    balance_assessment=report.debate.balance_assessment,
                ),
                risk_review=RiskReviewResponse(
                    risk_level=report.risk_review.risk_level,
                    risk_flags=list(report.risk_review.risk_flags),
                    position_guidance=report.risk_review.position_guidance,
                    blocking_issues=list(report.risk_review.blocking_issues),
                    evidence_ids=list(report.risk_review.evidence_ids),
                ),
                evidence=[
                    ResearchEvidenceResponse(
                        evidence_id=ev.evidence_id,
                        source_module=ev.source_module,
                        metric=ev.metric,
                        value=ev.value,
                        asof=ev.asof,
                        note=ev.note,
                    )
                    for ev in report.evidence
                ],
                audit=EvidenceAuditResponse(
                    passed=report.audit.passed,
                    total_evidence_items=report.audit.total_evidence_items,
                    cited_evidence_ids=report.audit.cited_evidence_ids,
                    dangling_citations=list(report.audit.dangling_citations),
                    numeric_integrity=report.audit.numeric_integrity,
                ),
                markdown_report=report.markdown_report,
                warnings=list(report.warnings),
                disclaimer=report.disclaimer,
            )
        finally:
            connection.close()

    @router.post("/daily-reports/generate", response_model=DailyReportContentResponse)
    def generate_daily_report(
        request: DailyReportGenerateRequest,
    ) -> DailyReportContentResponse:
        if request.asof.tzinfo is None:
            raise HTTPException(
                status_code=422,
                detail="asof must include a timezone offset",
            )
        try:
            summary = generate_daily_ops_report(
                settings,
                trade_date=request.trade_date,
                asof=request.asof,
                top_n=request.top_n,
                benchmark_index_id=request.benchmark_index_id,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="Storage is not initialized.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return DailyReportContentResponse(
            filename=summary.markdown_filename,
            markdown_content=summary.markdown_content,
        )

    @router.get("/daily-reports", response_model=list[DailyReportFileResponse])
    def list_daily_reports() -> list[DailyReportFileResponse]:
        return [
            DailyReportFileResponse(
                filename=item.filename,
                trade_date=item.trade_date,
                size_bytes=item.size_bytes,
                modified_at=item.modified_at,
            )
            for item in list_daily_ops_reports(settings)
        ]

    @router.get("/daily-reports/{filename}", response_model=DailyReportContentResponse)
    def get_daily_report(filename: str) -> DailyReportContentResponse:
        try:
            content = read_daily_ops_report(settings, filename)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return DailyReportContentResponse(filename=filename, markdown_content=content)

    return router
