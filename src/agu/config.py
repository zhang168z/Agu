"""Runtime configuration with conservative local resource defaults."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(override=False)

_MEMORY_LIMIT_RE = re.compile(r"([1-9][0-9]*)(MB|GB)", re.IGNORECASE)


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


def _memory_limit() -> str:
    value = os.getenv("AGU_DUCKDB_MEMORY_LIMIT", "3GB").strip().upper()
    match = _MEMORY_LIMIT_RE.fullmatch(value)
    if match is None:
        raise ValueError("AGU_DUCKDB_MEMORY_LIMIT must be a positive integer followed by MB or GB")
    amount, unit = int(match.group(1)), match.group(2)
    limit_mb = amount if unit == "MB" else amount * 1024
    if limit_mb > 6 * 1024:
        raise ValueError("AGU_DUCKDB_MEMORY_LIMIT cannot exceed 6GB on the supported local profile")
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
        return cls(
            data_dir=data_dir,
            log_level=log_level,
            max_workers=_positive_int("AGU_MAX_WORKERS", 1, maximum=4),
            duckdb_memory_limit=_memory_limit(),
            duckdb_threads=_positive_int("AGU_DUCKDB_THREADS", 2, maximum=4),
            min_free_disk_gb=_positive_int("AGU_MIN_FREE_DISK_GB", 10, maximum=1024),
        )
