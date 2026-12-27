from __future__ import annotations

import json
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from agu.config import Settings
from agu.index_data import IndexBar, import_index_bars
from agu.ingestion import DailyBar, ingest_daily_bars
from agu.llm_magpie import (
    MagpieHttpRequest,
    MagpieHttpResponse,
    MagpieSettings,
    list_magpie_models,
    list_prompt_templates,
    load_prompt_template,
    run_magpie_review,
)
from agu.main import create_app
from agu.reference_data import Instrument, import_instruments
from agu.storage import initialize_database


def _settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1)


def test_prompt_templates_and_override(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    templates = list_prompt_templates(settings)
    names = {item["name"] for item in templates}
    assert "daily_market_review.md" in names
    assert "stock_research_review.md" in names

    content, source = load_prompt_template(settings, "daily_market_review.md")
    assert source == "repo_default"
    assert "零编造" in content

    override_dir = settings.data_dir / "prompts"
    override_dir.mkdir(parents=True, exist_ok=True)
    (override_dir / "daily_market_review.md").write_text("CUSTOM PROMPT", encoding="utf-8")
    ov_content, ov_source = load_prompt_template(settings, "daily_market_review.md")
    assert ov_source == "data_dir_override"
    assert ov_content == "CUSTOM PROMPT"


def test_magpie_models_and_review_runner(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    db = initialize_database(settings)
    asof = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    query_asof = datetime.now(UTC) + timedelta(minutes=1)
    start = date(2026, 11, 1)
    try:
        import_instruments(
            db,
            [Instrument("600519.SH", "600519", "SH", "贵州茅台", "stock", "active", asof)],
            source="fqgate",
            batch_id="inst1",
        )
        bars = [
            DailyBar(
                "600519.SH",
                start + timedelta(days=i),
                Decimal(f"{100 + i:.2f}"),
                Decimal(f"{101 + i:.2f}"),
                Decimal(f"{99 + i:.2f}"),
                Decimal(f"{100 + i:.2f}"),
                1000,
                Decimal("100000"),
                asof,
            )
            for i in range(25)
        ]
        ingest_daily_bars(db, bars, source="fqgate", batch_id="bars1")
        idx_bars = [
            IndexBar(
                "000300.SH",
                b.trade_date,
                Decimal("4000"),
                Decimal("4020"),
                Decimal("3990"),
                Decimal("4000"),
                10000,
                Decimal("1000000"),
                asof,
            )
            for b in bars
        ]
        import_index_bars(db, idx_bars, source="fqgate", batch_id="idx1")

        captured: list[MagpieHttpRequest] = []

        def fake_transport(req: MagpieHttpRequest) -> MagpieHttpResponse:
            captured.append(req)
            if req.url.endswith("/models"):
                return MagpieHttpResponse(
                    status_code=200,
                    body=json.dumps({"data": [{"id": "auto/deepseek-v4.1-flash"}]}),
                )
            return MagpieHttpResponse(
                status_code=200,
                body=json.dumps(
                    {
                        "choices": [
                            {"message": {"content": "# 模拟复盘结论\n\n基于本地 JSON 证据。"}}
                        ],
                        "usage": {"total_tokens": 123},
                    }
                ),
            )

        cfg = MagpieSettings(enabled=True, base_url="http://127.0.0.1:3425/v1")
        models = list_magpie_models(cfg, transport=fake_transport)
        assert models == ("auto/deepseek-v4.1-flash",)

        daily_res = run_magpie_review(
            db,
            settings,
            cfg,
            trade_date=bars[-1].trade_date,
            asof=query_asof,
            review_type="daily_market",
            transport=fake_transport,
        )
        assert daily_res.model == "auto/deepseek-v4.1-flash"
        assert Path(daily_res.saved_path).is_file()
        assert daily_res.usage["total_tokens"] == 123

        stock_res = run_magpie_review(
            db,
            settings,
            cfg,
            trade_date=bars[-1].trade_date,
            asof=query_asof,
            review_type="stock_deep",
            model="auto/deepseek-v4.1-flash",
            instrument_id="600519.SH",
            custom_instructions="关注风险",
            transport=fake_transport,
        )
        assert "600519_SH" in stock_res.saved_filename
        sent_body = json.loads(captured[-1].body.decode("utf-8"))
        assert "关注风险" in sent_body["messages"][1]["content"]
    finally:
        db.close()

    client = TestClient(create_app(settings))
    st = client.get("/api/v1/research/magpie/status")
    assert st.status_code == 200
    assert "daily_market_review.md" in st.json()["prompt_templates"]
    assert client.get("/api/v1/research/magpie/prompts").status_code == 200
    bad = client.post(
        "/api/v1/research/magpie/review",
        json={"trade_date": "2026-12-25", "asof": "2026-12-25T15:00:00"},
    )
    assert bad.status_code == 422


def test_sync_fqgate_instruments_file_loader(tmp_path: Path) -> None:
    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import sync_fqgate

    wl = tmp_path / "wl.txt"
    wl.write_text("# comment\n600519.SH\n\n000001.SZ # inline\n600519.SH\n", encoding="utf-8")
    loaded = sync_fqgate._load_instruments_file(str(wl))
    assert loaded == ["600519.SH", "000001.SZ"]
