"""Runtime configuration with conservative local resource defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _positive_int(name: str, default: int, *, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value < 1 or value > maximum:
        raise ValueError(f"{name} must be between 1 and {maximum}")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    data_dir: Path
    log_level: str
    max_workers: int
    duckdb_memory_limit: str
    duckdb_threads: int
    min_free_disk_gb: int

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(os.getenv("AGU_DATA_DIR", "./data")).expanduser().resolve()
        log_level = os.getenv("AGU_LOG_LEVEL", "INFO").upper()
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("AGU_LOG_LEVEL is not a supported logging level")
        memory_limit = os.getenv("AGU_DUCKDB_MEMORY_LIMIT", "3GB").strip()
        if not memory_limit:
            raise ValueError("AGU_DUCKDB_MEMORY_LIMIT cannot be empty")
        return cls(
            data_dir=data_dir,
            log_level=log_level,
            max_workers=_positive_int("AGU_MAX_WORKERS", 1, maximum=4),
            duckdb_memory_limit=memory_limit,
            duckdb_threads=_positive_int("AGU_DUCKDB_THREADS", 2, maximum=4),
            min_free_disk_gb=_positive_int("AGU_MIN_FREE_DISK_GB", 10, maximum=1024),
        )


settings = Settings.from_env()
