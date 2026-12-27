# Free Data Importers (Rules, BaoStock Financials & AkShare Sectors)

`src/agu/free_data_importers.py` provides look-ahead-safe importers that archive
normalized CSV files under `<AGU_DATA_DIR>/archives/` before writing to DuckDB.

## Install Optional Dependencies

```powershell
uv pip install --python .\.venv\Scripts\python.exe "baostock>=0.8" "akshare>=1.16"
```

## Usage

Stop Agu on port `8000` before writing to DuckDB:

```powershell
# 1. Seed standard A-share price-limit rules & current board/ST classifications
.\scripts\Sync-FreeData.ps1 -SeedRules

# 2. Import BaoStock quarterly financials (drops rows missing real pubDate)
.\scripts\Sync-FreeData.ps1 -SyncFinancials -InstrumentsFile "scripts\watchlists\core_a_shares.txt" -Years "2024,2025,2026"

# 3. Archive & import AkShare Eastmoney industry sectors (effective_from = today)
.\scripts\Sync-FreeData.ps1 -SyncSectors -MaxSectors 20 -StartDate "2026-10-01" -EndDate "2026-12-25"
```

## Point-in-Time Invariants

- **BaoStock**: `announcement_at` uses real `pubDate` at `20:00+08:00`. Rows
  missing `pubDate` or `statDate` are dropped and counted.
- **AkShare Sectors**: Current sector constituents are archived with
  `effective_from = capture_date` (never backdated) to avoid survivorship /
  constituent look-ahead bias.
- **Classifications**: Current board/ST classification derived from code prefix
  and current name uses `effective_from = capture_date`.
