"""Data cleaning, cross-period execution lookup enrichment, and header-protected CSV builder."""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.feishu.client import BaseSheetClient

DATE_RE = re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}$")


def read_csv_auto(path: Path) -> List[List[str]]:
    """Read CSV exported from Juguang trying common Chinese/UTF-8 encodings."""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return list(csv.reader(io.StringIO(raw.decode(enc))))
        except UnicodeDecodeError:
            continue
    raise RuntimeError(f"Unable to decode CSV encoding: {path}")


def norm_date(val: Any) -> Optional[Tuple[int, int, int]]:
    s = str(val or "").strip()
    if not DATE_RE.match(s):
        return None
    y, m, d = (int(x) for x in re.split(r"[-/.]", s))
    if not (2000 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31):
        return None
    return (y, m, d)


def fmt_date(t: Tuple[int, int, int]) -> str:
    return f"{t[0]}/{t[1]}/{t[2]}"


def to_float(val: Any) -> Optional[float]:
    s = str(val or "").strip().replace(",", "").replace("¥", "")
    try:
        return float(s)
    except ValueError:
        return None


def norm_note_id(val: Any) -> str:
    return re.sub(r"\s+", "", str(val or ""))


def clean_rows(
    rows: List[List[str]],
    target_key: str,
    cfg: Dict[str, Any],
    start: Tuple[int, int, int],
    end: Tuple[int, int, int],
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Clean one exported table according to config rules.

    Steps:
      1. Validate all non-formula columns exist in source header.
      2. Drop summary / total rows (`合计`, invalid dates).
      3. Apply optional placement filter (e.g., `search` keeps only `搜索推广`).
      4. Drop zero-spend / invalid-spend rows.
      5. Keep rows within [start, end] and stable-sort by date.
    """
    target = cfg["targets"][target_key]
    header = [h.strip() for h in rows[0]]
    pos = {h: i for i, h in enumerate(header)}
    need = [c for _, c in target["columns"] if not c.startswith("@")]
    missing = [c for c in need if c not in pos]
    if missing:
        raise RuntimeError(f"{target['label']} missing columns: {missing}; got {header}")

    pos_filter = cfg["clean_rules"]["position_filter"].get(target_key)
    spend_i = pos["消费"]

    stats = {"合计行": 0, "消费=0": 0, "投放位置不匹配": 0, "超出日期": 0, "保留": 0}
    kept: List[Dict[str, Any]] = []

    for r in rows[1:]:
        d = norm_date(r[0] if r else "")
        if d is None:
            stats["合计行"] += 1
            continue
        if pos_filter and (r[pos["投放位置"]].strip() if pos["投放位置"] < len(r) else "") not in pos_filter:
            stats["投放位置不匹配"] += 1
            continue
        spend = to_float(r[spend_i] if spend_i < len(r) else "")
        if spend is None or spend == 0:
            stats["消费=0"] += 1
            continue
        if d < start or d > end:
            stats["超出日期"] += 1
            continue
        rec: Dict[str, Any] = {h: (r[pos[h]] if pos[h] < len(r) else "") for h in need}
        rec["_date"] = d
        kept.append(rec)

    kept.sort(key=lambda x: x["_date"])
    stats["保留"] = len(kept)
    return kept, stats


def load_execution_lookup(
    client: BaseSheetClient, cfg: Dict[str, Any]
) -> Tuple[Dict[str, Tuple[str, str]], List[Tuple[str, int]]]:
    """Read multi-month execution sheets (newest first) to map 笔记ID -> (内容类型, 产品).

    If an older monthly sheet lacks one of the expected headers, gracefully falls
    back to configured column indices (`default_cols`).
    """
    lt = cfg.get("lookup_tables")
    if not lt:
        return {}, []
    mapping: Dict[str, Tuple[str, str]] = {}
    sheet_counts: List[Tuple[str, int]] = []
    for sh in lt.get("sheets", []):
        rows = client.read_csv_range(
            lt["spreadsheet_token"], sh["sheet_id"], lt.get("range", "A1:BA400")
        )
        if not rows:
            sheet_counts.append((sh.get("name", sh["sheet_id"]), 0))
            continue
        hdr = [h.strip() for h in rows[0]]
        try:
            ni = hdr.index(lt["note_header"])
            ci = hdr.index(lt["content_header"])
            pi = hdr.index(lt["product_header"])
        except ValueError:
            d = lt.get("default_cols", {"note": 26, "content": 11, "product": 12})
            ni, ci, pi = d["note"], d["content"], d["product"]
        added = 0
        for r in rows[1:]:
            if len(r) <= max(ni, ci, pi):
                continue
            nid = norm_note_id(r[ni])
            if not nid or nid in mapping:
                continue
            mapping[nid] = (r[ci].strip(), r[pi].strip())
            added += 1
        sheet_counts.append((sh.get("name", sh["sheet_id"]), added))
    return mapping, sheet_counts


def enrich_records(
    records: List[Dict[str, Any]], lookup: Dict[str, Tuple[str, str]]
) -> int:
    """Attach `内容类型` and `产品` from cross-period execution lookup."""
    hits = 0
    for rec in records:
        ct, prod = lookup.get(norm_note_id(rec.get("笔记ID", "")), ("", ""))
        rec["内容类型"] = ct
        rec["产品"] = prod
        if ct or prod:
            hits += 1
    return hits


def build_target_csv(records: List[Dict[str, Any]], target: Dict[str, Any]) -> str:
    """Build Feishu-ready CSV while preserving formula column headers via `header_overrides`."""
    cols = target["columns"]
    ov = target.get("header_overrides", {})
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([ov.get(col, "" if c.startswith("@") else c) for col, c in cols])
    for rec in records:
        out = []
        for _, c in cols:
            if c.startswith("@"):
                field_name = c.split("@")[1]
                out.append(rec.get(field_name, ""))
            elif c == "时间":
                out.append(fmt_date(rec["_date"]))
            else:
                out.append(rec.get(c, ""))
        w.writerow(out)
    return buf.getvalue()
