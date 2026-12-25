"""Feishu Spreadsheet client interface: live lark-cli client & in-memory mock client.

The mock client faithfully simulates Feishu's spreadsheet behavior—including
`LOOKUP(,-FIND({keywords}, cell), {values})` last-match priority evaluation,
tail-row persistence, and formula copy-down—so the entire pipeline can be
tested and demonstrated completely offline.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.feishu.larkenv import resolve_lark_cli

CELL_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")
LOOKUP_FORMULA_RE = re.compile(
    r"LOOKUP\s*\(\s*,\s*-FIND\(\{([^}]+)\}\s*,\s*([A-Z]+)(\d+)\)\s*,\s*\{([^}]+)\}\s*\)"
)


def col_to_idx(col: str) -> int:
    idx = 0
    for ch in col.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def parse_range(rng: str) -> Tuple[int, int, int, int]:
    """Parse 'A1:AE100' or 'A1' -> (c1, r1, c2, r2) 0-based inclusive."""
    parts = rng.split(":")
    m1 = CELL_REF_RE.match(parts[0].strip().upper())
    if not m1:
        raise ValueError(f"Invalid cell range: {rng}")
    c1, r1 = col_to_idx(m1.group(1)), int(m1.group(2)) - 1
    if len(parts) == 1:
        return c1, r1, c1, r1
    m2 = CELL_REF_RE.match(parts[1].strip().upper())
    if not m2:
        raise ValueError(f"Invalid cell range: {rng}")
    c2, r2 = col_to_idx(m2.group(1)), int(m2.group(2)) - 1
    return c1, r1, c2, r2


def eval_lookup_formula(formula: str, row_cells: List[str], row_1based: int) -> str:
    """Evaluate Feishu/Excel `=IF(N2="","",IFERROR(LOOKUP(,-FIND({k...},N2),{v...}),""))`.

    Mirrors real spreadsheet semantics:
      - Returns the *last* matching keyword in the array (highest priority at tail).
      - Returns `#N/A` if not wrapped in `IFERROR` and no keyword matches;
        returns `""` if wrapped in `IFERROR(..., "")` and no keyword matches.
    """
    m = LOOKUP_FORMULA_RE.search(formula)
    if not m:
        return formula
    keys = [k.strip().strip('"') for k in m.group(1).split(",")]
    ref_col = col_to_idx(m.group(2))
    vals = [v.strip().strip('"') for v in m.group(4).split(",")]
    text = row_cells[ref_col] if ref_col < len(row_cells) else ""
    if not text:
        return ""
    matched = None
    for k, v in zip(keys, vals):
        if k and k in text:
            matched = v  # LOOKUP picks the LAST match in the array
    if matched is not None:
        return matched
    return "" if "IFERROR(" in formula.upper() else "#N/A"


class BaseSheetClient:
    def workbook_info(self, spreadsheet_token: str) -> Dict[str, Any]:
        raise NotImplementedError

    def read_csv_range(self, spreadsheet_token: str, sheet_id: str, rng: str) -> List[List[str]]:
        raise NotImplementedError

    def put_csv(self, spreadsheet_token: str, sheet_id: str, start_cell: str, csv_text: str) -> None:
        raise NotImplementedError

    def clear_cells(self, spreadsheet_token: str, sheet_id: str, rng: str) -> None:
        raise NotImplementedError

    def set_formula_column(
        self,
        spreadsheet_token: str,
        sheet_id: str,
        col: str,
        formula_row2: str,
        last_row: int,
    ) -> None:
        raise NotImplementedError

    def set_cell_value(self, spreadsheet_token: str, sheet_id: str, cell: str, value: str) -> None:
        raise NotImplementedError


class LarkSheetClient(BaseSheetClient):
    """Production client backed by `@larksuite/cli` with automatic rev-conflict retry."""

    def __init__(self, work_dir: Path, retries: int = 2, timeout: int = 900) -> None:
        self.work_dir = work_dir
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.node, self.runjs = resolve_lark_cli()
        self.retries = retries
        self.timeout = timeout

    def _call(self, args: List[str], stdin_text: Optional[str] = None) -> Dict[str, Any]:
        for attempt in range(self.retries + 1):
            try:
                cmd = [self.node, self.runjs] + args + ["--as", "user", "--format", "json"]
                res = subprocess.run(
                    cmd,
                    input=stdin_text.encode("utf-8") if stdin_text is not None else None,
                    capture_output=True,
                    timeout=self.timeout,
                )
                out = res.stdout.decode("utf-8", "replace").strip()
                if not out:
                    err = res.stderr.decode("utf-8", "replace")[:600]
                    raise RuntimeError(f"lark-cli empty output (exit={res.returncode}): {err}")
                data = json.loads(out[out.index("{") :])
                if not data.get("ok", False):
                    raise RuntimeError(
                        "lark-cli error: "
                        + json.dumps(data.get("error", data), ensure_ascii=False)[:600]
                    )
                return data.get("data", data)
            except RuntimeError as exc:
                msg = str(exc)
                if attempt < self.retries and (
                    "recommited" in msg or "server_error" in msg or "empty output" in msg
                ):
                    time.sleep(3)
                    continue
                raise
        raise RuntimeError("Unreachable retry loop")

    def _cells_file(self, obj: Any) -> str:
        p = self.work_dir / f".cells_{os.getpid()}.json"
        p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return "@" + str(p)

    def workbook_info(self, spreadsheet_token: str) -> Dict[str, Any]:
        return self._call(["sheets", "+workbook-info", "--spreadsheet-token", spreadsheet_token])

    def read_csv_range(self, spreadsheet_token: str, sheet_id: str, rng: str) -> List[List[str]]:
        tmp = self.work_dir / f".read_{sheet_id}_{os.getpid()}.json"
        self._call(
            [
                "sheets",
                "+csv-get",
                "--spreadsheet-token",
                spreadsheet_token,
                "--sheet-id",
                sheet_id,
                "--range",
                rng,
                "--include-row-prefix=false",
                "--max-chars",
                "20000000",
                "--output-path",
                str(tmp),
            ]
        )
        raw = json.loads(tmp.read_text(encoding="utf-8")).get("annotated_csv", "")
        tmp.unlink(missing_ok=True)
        return [[c.strip() for c in r] for r in csv.reader(io.StringIO(raw))]

    def put_csv(self, spreadsheet_token: str, sheet_id: str, start_cell: str, csv_text: str) -> None:
        self._call(
            [
                "sheets",
                "+csv-put",
                "--spreadsheet-token",
                spreadsheet_token,
                "--sheet-id",
                sheet_id,
                "--start-cell",
                start_cell,
                "--csv",
                "-",
            ],
            stdin_text=csv_text,
        )

    def clear_cells(self, spreadsheet_token: str, sheet_id: str, rng: str) -> None:
        self._call(
            [
                "sheets",
                "+cells-clear",
                "--spreadsheet-token",
                spreadsheet_token,
                "--sheet-id",
                sheet_id,
                "--range",
                rng,
                "--yes",
            ]
        )

    def set_formula_column(
        self,
        spreadsheet_token: str,
        sheet_id: str,
        col: str,
        formula_row2: str,
        last_row: int,
    ) -> None:
        args = [
            "sheets",
            "+cells-set",
            "--spreadsheet-token",
            spreadsheet_token,
            "--sheet-id",
            sheet_id,
            "--range",
            f"{col}2",
            "--cells",
            self._cells_file([[{"formula": formula_row2}]]),
        ]
        if last_row >= 3:
            args += ["--copy-to-range", f"{col}3:{col}{last_row}"]
        self._call(args)

    def set_cell_value(self, spreadsheet_token: str, sheet_id: str, cell: str, value: str) -> None:
        self._call(
            [
                "sheets",
                "+cells-set",
                "--spreadsheet-token",
                spreadsheet_token,
                "--sheet-id",
                sheet_id,
                "--range",
                cell,
                "--cells",
                json.dumps([[{"value": value}]], ensure_ascii=False),
            ]
        )


class MockSheetClient(BaseSheetClient):
    """In-memory Feishu sheet simulator for offline `--demo` and unit tests."""

    def __init__(self) -> None:
        # (spreadsheet_token, sheet_id) -> List[List[str]]
        self.sheets: Dict[Tuple[str, str], List[List[str]]] = {}
        self.audit_log: List[str] = []

    def seed_sheet(self, spreadsheet_token: str, sheet_id: str, rows: List[List[str]]) -> None:
        self.sheets[(spreadsheet_token, sheet_id)] = [list(r) for r in rows]

    def _ensure_grid(self, key: Tuple[str, str], min_rows: int, min_cols: int) -> List[List[str]]:
        grid = self.sheets.setdefault(key, [])
        while len(grid) < min_rows:
            grid.append([])
        for r in grid:
            if len(r) < min_cols:
                r.extend([""] * (min_cols - len(r)))
        return grid

    def workbook_info(self, spreadsheet_token: str) -> Dict[str, Any]:
        out = []
        for (tok, sid), grid in self.sheets.items():
            if tok == spreadsheet_token:
                out.append({"sheet_id": sid, "row_count": len(grid)})
        return {"sheets": out}

    def read_csv_range(self, spreadsheet_token: str, sheet_id: str, rng: str) -> List[List[str]]:
        grid = self.sheets.get((spreadsheet_token, sheet_id), [])
        c1, r1, c2, r2 = parse_range(rng)
        out = []
        for r_idx in range(r1, min(r2 + 1, len(grid))):
            row = grid[r_idx]
            sliced = [row[c] if c < len(row) else "" for c in range(c1, c2 + 1)]
            out.append([c.strip() for c in sliced])
        return out

    def put_csv(self, spreadsheet_token: str, sheet_id: str, start_cell: str, csv_text: str) -> None:
        c0, r0, _, _ = parse_range(start_cell)
        rows = list(csv.reader(io.StringIO(csv_text)))
        if not rows:
            return
        max_cols = max(len(r) for r in rows) + c0
        grid = self._ensure_grid((spreadsheet_token, sheet_id), r0 + len(rows), max_cols)
        for i, row in enumerate(rows):
            for j, val in enumerate(row):
                grid[r0 + i][c0 + j] = val
        self.audit_log.append(f"put_csv:{sheet_id}:{len(rows)}rows")

    def clear_cells(self, spreadsheet_token: str, sheet_id: str, rng: str) -> None:
        grid = self.sheets.get((spreadsheet_token, sheet_id), [])
        c1, r1, c2, r2 = parse_range(rng)
        for r_idx in range(r1, min(r2 + 1, len(grid))):
            row = grid[r_idx]
            for c_idx in range(c1, min(c2 + 1, len(row))):
                row[c_idx] = ""
        self.audit_log.append(f"clear_cells:{sheet_id}:{rng}")

    def set_formula_column(
        self,
        spreadsheet_token: str,
        sheet_id: str,
        col: str,
        formula_row2: str,
        last_row: int,
    ) -> None:
        c_idx = col_to_idx(col)
        grid = self._ensure_grid((spreadsheet_token, sheet_id), last_row, c_idx + 1)
        for r_1based in range(2, last_row + 1):
            row = grid[r_1based - 1]
            # Adjust row number in formula reference (e.g. N2 -> N{r})
            f_row = re.sub(r"([A-Z]+)2\b", rf"\g<1>{r_1based}", formula_row2)
            row[c_idx] = eval_lookup_formula(f_row, row, r_1based)
        self.audit_log.append(f"formula:{sheet_id}:{col}2:{col}{last_row}")

    def set_cell_value(self, spreadsheet_token: str, sheet_id: str, cell: str, value: str) -> None:
        c, r, _, _ = parse_range(cell)
        grid = self._ensure_grid((spreadsheet_token, sheet_id), r + 1, c + 1)
        grid[r][c] = value
        self.audit_log.append(f"set_cell:{sheet_id}:{cell}={value}")
