"""Formula `#N/A` & empty read-back verifier and header self-healing utilities."""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List

from src.feishu.client import BaseSheetClient


def verify_all_formulas(
    client: BaseSheetClient, cfg: Dict[str, Any], max_rows: int = 7000
) -> List[Dict[str, Any]]:
    """Read back all target sheets and audit formula columns for `#N/A` or empty values."""
    audits: List[Dict[str, Any]] = []
    for key, target in cfg["targets"].items():
        rows = client.read_csv_range(
            target["spreadsheet_token"],
            target["sheet_id"],
            f"A1:{target['last_col']}{max_rows}",
        )
        body = [r for r in rows[1:] if any(r)]
        col_reports = []
        total_na = 0
        total_empty = 0

        for col, fkey in target["formula_cols"].items():
            idx = [j for j, (cc, _) in enumerate(target["columns"]) if cc == col][0]
            vals = [r[idx] if idx < len(r) else "" for r in body]
            na_cnt = sum(1 for v in vals if v.startswith("#"))
            empty_cnt = sum(1 for v in vals if v == "")
            total_na += na_cnt
            total_empty += empty_cnt
            col_reports.append(
                {
                    "col": col,
                    "name": fkey.split("@")[0],
                    "na_count": na_cnt,
                    "empty_count": empty_cnt,
                    "distinct": len(set(v for v in vals if v)),
                    "top_values": Counter(v for v in vals if v).most_common(5),
                }
            )

        dates = sorted(
            {r[1] for r in body if len(r) > 1 and r[1][:4].isdigit()},
            key=lambda s: [int(x) for x in s.split("/")],
        )
        audits.append(
            {
                "key": key,
                "label": target["label"],
                "rows": len(body),
                "date_min": dates[0] if dates else "-",
                "date_max": dates[-1] if dates else "-",
                "days": len(dates),
                "na_total": total_na,
                "empty_total": total_empty,
                "columns": col_reports,
                "ok": total_na == 0,
            }
        )
    return audits


def restore_missing_headers(
    client: BaseSheetClient, cfg: Dict[str, Any], dry_run: bool = False
) -> List[Dict[str, str]]:
    """Restore any accidentally blanked header cells using config `header_overrides`."""
    restored: List[Dict[str, str]] = []
    for key, target in cfg["targets"].items():
        token = target["spreadsheet_token"]
        sid = target["sheet_id"]
        header_row = client.read_csv_range(token, sid, f"A1:{target['last_col']}1")
        current = header_row[0] if header_row else []
        col_index = {c: i for i, (c, _) in enumerate(target["columns"])}
        for col, expected in target.get("header_overrides", {}).items():
            idx = col_index[col]
            got = current[idx] if idx < len(current) else ""
            if got != expected:
                if not dry_run:
                    client.set_cell_value(token, sid, f"{col}1", expected)
                restored.append(
                    {
                        "target": target["label"],
                        "cell": f"{col}1",
                        "before": got,
                        "after": expected,
                        "applied": "dry-run" if dry_run else "restored",
                    }
                )
    return restored
