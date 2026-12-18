import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agu.config import Settings
from agu.main import create_app
from agu.storage import initialize_database
from agu.strategy_governance import (
    approve_strategy_version,
    create_strategy_version,
    list_strategy_events,
    list_strategy_versions,
    record_strategy_validation,
)


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def _create(connection, *, parent_version: int | None = None):
    return create_strategy_version(
        connection,
        strategy_id="trend_following",
        strategy_name="Trend Following",
        hypothesis="Positive trend persistence with bounded volatility.",
        config={"sma_fast": 20, "sma_slow": 60, "risk_limit_pct": 8},
        code_hash=hashlib.sha256(b"strategy-code").hexdigest(),
        created_by="local-operator",
        parent_version=parent_version,
    )


def _evidence(**overrides: object) -> dict[str, object]:
    evidence: dict[str, object] = {
        "out_of_sample_trade_count": 48,
        "walk_forward_folds": 4,
        "walk_forward_positive_folds": 3,
        "data_quality_coverage_pct": 98.5,
        "lookahead_checks_passed": True,
        "survivorship_bias_controls_passed": True,
        "cost_model_included": True,
        "price_limit_model_included": True,
        "validation_summary": "Out-of-sample and walk-forward evidence reviewed.",
        "backtest_run_id": "bt-run-2026-12-18",
    }
    evidence.update(overrides)
    return evidence


def test_strategy_lifecycle_requires_validation_and_manual_approval(tmp_path: Path):
    connection = initialize_database(_settings(tmp_path))
    try:
        first = _create(connection)
        assert first.version == 1
        assert first.status == "experimental"

        failed = record_strategy_validation(
            connection,
            strategy_id="trend_following",
            version=1,
            actor="validation-runner",
            evidence=_evidence(lookahead_checks_passed=False),
        )
        assert failed.status == "experimental"
        assert failed.latest_event_type == "validation_failed"

        validated = record_strategy_validation(
            connection,
            strategy_id="trend_following",
            version=1,
            actor="reviewer",
            evidence=_evidence(),
        )
        assert validated.status == "validated"
        assert validated.latest_event_type == "validation_passed"

        with pytest.raises(ValueError, match="manual promotion"):
            approve_strategy_version(
                connection,
                strategy_id="trend_following",
                version=1,
                approved_by="",
                approval_note="",
            )
        formal = approve_strategy_version(
            connection,
            strategy_id="trend_following",
            version=1,
            approved_by="human-operator",
            approval_note="Reviewed evidence and approved for controlled paper tracking.",
        )
        assert formal.status == "formal"
        assert formal.latest_event_type == "approved"
    finally:
        connection.close()


def test_new_formal_version_retires_previous_formal_version(tmp_path: Path):
    connection = initialize_database(_settings(tmp_path))
    try:
        first = _create(connection)
        record_strategy_validation(
            connection,
            strategy_id="trend_following",
            version=first.version,
            actor="reviewer",
            evidence=_evidence(),
        )
        approve_strategy_version(
            connection,
            strategy_id="trend_following",
            version=first.version,
            approved_by="operator-a",
            approval_note="Initial formal approval.",
        )

        second = _create(connection, parent_version=first.version)
        record_strategy_validation(
            connection,
            strategy_id="trend_following",
            version=second.version,
            actor="reviewer",
            evidence=_evidence(),
        )
        approved = approve_strategy_version(
            connection,
            strategy_id="trend_following",
            version=second.version,
            approved_by="operator-a",
            approval_note="New version supersedes prior formal version.",
        )
        versions = list_strategy_versions(
            connection,
            strategy_id="trend_following",
        )
        status = {item.version: item.status for item in versions}
        assert approved.status == "formal"
        assert status == {2: "formal", 1: "retired"}

        events = list_strategy_events(
            connection,
            strategy_id="trend_following",
            version=1,
        )
        assert [event.event_type for event in events] == [
            "created",
            "validation_passed",
            "approved",
            "retired",
        ]
    finally:
        connection.close()


def test_strategy_validation_rejects_incomplete_or_weak_evidence(tmp_path: Path):
    connection = initialize_database(_settings(tmp_path))
    try:
        version = _create(connection)
        result = record_strategy_validation(
            connection,
            strategy_id="trend_following",
            version=version.version,
            actor="reviewer",
            evidence=_evidence(
                out_of_sample_trade_count=12,
                walk_forward_folds=2,
                walk_forward_positive_folds=1,
                data_quality_coverage_pct=90,
            ),
        )
        assert result.status == "experimental"
        event = list_strategy_events(
            connection,
            strategy_id="trend_following",
            version=version.version,
        )[-1]
        assert event.event_type == "validation_failed"
        assert "out_of_sample_trade_count_below_30" in event.details["failed_criteria"]
        assert "data_quality_coverage_below_95_pct" in event.details["failed_criteria"]
    finally:
        connection.close()


def test_strategy_governance_api_keeps_promotion_as_a_separate_manual_action(tmp_path: Path):
    settings = _settings(tmp_path)
    initialize_database(settings).close()
    client = TestClient(create_app(settings))
    created = client.post(
        "/api/v1/strategies/versions",
        json={
            "strategy_id": "trend_following",
            "strategy_name": "Trend Following",
            "hypothesis": "Trend persistence.",
            "config": {"sma_fast": 20, "sma_slow": 60},
            "code_hash": hashlib.sha256(b"strategy-code").hexdigest(),
            "created_by": "local-operator",
        },
    )
    assert created.status_code == 200
    assert created.json()["version"]["status"] == "experimental"
    assert created.json()["manual_action_required"] is True

    validation = client.post(
        "/api/v1/strategies/versions/trend_following/1/validate",
        json={"actor": "reviewer", "evidence": _evidence()},
    )
    assert validation.status_code == 200
    assert validation.json()["version"]["status"] == "validated"
    assert validation.json()["manual_action_required"] is True

    approved = client.post(
        "/api/v1/strategies/versions/trend_following/1/approve",
        json={
            "approved_by": "local-operator",
            "approval_note": "Explicit human approval after reviewing the evidence.",
        },
    )
    assert approved.status_code == 200
    assert approved.json()["version"]["status"] == "formal"
    assert approved.json()["manual_action_required"] is False

    listing = client.get(
        "/api/v1/strategies/versions",
        params={"strategy_id": "trend_following", "status": "formal"},
    )
    assert listing.status_code == 200
    assert listing.json()["count"] == 1
