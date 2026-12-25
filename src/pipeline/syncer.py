"""Feishu sheet syncer: backup -> CSV overwrite -> tail clear -> LOOKUP push-down -> reconcile."""
from __future__ import annotations

import csv
import io
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.feishu.client import BaseSheetClient
from src.pipeline.cleaner import build_target_csv, to_float


def sheet_range(target: Dict[str, Any], last_row: int, first: int = 1) -> str:
    return f"A{first}:{target['last_col']}{last_row}"


def sync_target_sheet(
    client: BaseSheetClient,
    target_key: str,
    records: List[Dict[str, Any]],
    cfg: Dict[str, Any],
    backup_dir: Optional[Path] = None,
    verify: bool = True,
) -> Dict[str, Any]:
    """Push cleaned records into Feishu sheet with safety backup, tail-row clearing,
    dynamic LOOKUP formula push-down, and row/spend read-back reconciliation."""
    target = cfg["targets"][target_key]
    token = target["spreadsheet_token"]
    sid = target["sheet_id"]
    payload = build_target_csv(records, target)
    n = len(records)
    last_row = n + 1

    # 1. Query current grid height
    info = client.workbook_info(token)
    grid_rows = 0
    for sh in info.get("sheets", []):
        if sh.get("sheet_id") == sid:
            grid_rows = sh.get("row_count", 0)
            break

    # 2. Pre-write backup (non-blocking)
    backup_path: Optional[str] = None
    if backup_dir is not None and grid_rows > 1:
        try:
            old_rows = client.read_csv_range(token, sid, sheet_range(target, grid_rows))
            backup_dir.mkdir(parents=True, exist_ok=True)
            bp = backup_dir / f"{sid}_{datetime.now():%Y%m%d_%H%M%S}.csv"
            buf = io.StringIO()
            csv.writer(buf, lineterminator="\n").writerows(old_rows)
            bp.write_text(buf.getvalue(), encoding="utf-8-sig", newline="")
            backup_path = str(bp)
        except Exception:
            backup_path = None

    # 3. Overwrite from A1 (preserving formula column headers via header_overrides)
    client.put_csv(token, sid, "A1", payload)

    # 4. Clear stale tail rows if previous table was longer than current write
    cleared = 0
    if grid_rows > last_row:
        tail_rng = f"A{last_row + 1}:{target['last_col']}{grid_rows}"
        tail = client.read_csv_range(token, sid, tail_rng)
        if any(any(c for c in r) for r in tail):
            client.clear_cells(token, sid, tail_rng)
            cleared = grid_rows - last_row

    # 5. Push down dynamic LOOKUP formula columns (row 2 -> row last_row)
    filled: List[str] = []
    if n >= 1:
        for col, fkey in target["formula_cols"].items():
            f_row2 = cfg["formulas"][fkey].replace("{r}", "2")
            client.set_formula_column(token, sid, col, f_row2, last_row)
            filled.append(f"{col}2:{col}{last_row}")

    result: Dict[str, Any] = {
        "key": target_key,
        "label": target["label"],
        "rows": n,
        "filled": filled,
        "cleared": cleared,
        "backup": backup_path,
    }

    # 6. Read-back row count & spend sum reconciliation
    if verify and n:
        got = client.read_csv_range(token, sid, sheet_range(target, last_row))
        body = [r for r in got[1:] if any(c for c in r)]
        spend_idx = [i for i, (_, c) in enumerate(target["columns"]) if c == "消费"][0]
        want_sum = round(sum(to_float(r["消费"]) or 0.0 for r in records), 2)
        got_sum = round(
            sum(to_float(r[spend_idx] if spend_idx < len(r) else "") or 0.0 for r in body), 2
        )
        result["verify"] = {
            "rows_want": n,
            "rows_got": len(body),
            "spend_want": want_sum,
            "spend_got": got_sum,
            "ok": len(body) == n and abs(want_sum - got_sum) < 0.02,
        }

    return result
