from pathlib import Path

import pytest

from agu.config import Settings


def test_settings_are_built_from_current_environment(\n    monkeypatch: pytest.MonkeyPatch, tmp_path: Path\n) -> None:
    data_dir = tmp_path / "market-data"
    monkeypatch.setenv("AGU_DATA_DIR", str(data_dir))
    monkeypatch.setenv("AGU_DUCKDB_MEMORY_LIMIT", "2gb")
    monkeypatch.setenv("AGU_DUCKDB_THREADS", "1")
    settings = Settings.from_env()

    assert settings.data_dir == data_dir.resolve()
    assert settings.duckdb_memory_limit == "2GB"
    assert settings.duckdb_threads == 1


@pytest.mark.parametrize("value", ["", "0GB", "3", "3TB", "7GB", "1.5GB"])
def test_invalid_memory_limit_is_rejected(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("AGU_DUCKDB_MEMORY_LIMIT", value)
    with pytest.raises(ValueError, match="AGU_DUCKDB_MEMORY_LIMIT"):
        Settings.from_env()


def test_invalid_worker_count_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGU_MAX_WORKERS", "5")
    with pytest.raises(ValueError, match="AGU_MAX_WORKERS"):
        Settings.from_env()
