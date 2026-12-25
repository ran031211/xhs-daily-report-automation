#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Unified CLI for the Xiaohongshu Daily Ad Reporting Automation Pipeline.

Examples:
  python run_pipeline.py --demo                         # Zero-credential offline demo + HTML report
  python run_pipeline.py --demo --out-html output/demo.html
  python run_pipeline.py --fetch-only                   # Export 3 CSVs from Juguang via Playwright
  python run_pipeline.py --sync-only --dir data/raw     # Clean + sync to Feishu + push LOOKUP formulas
  python run_pipeline.py --sync-only --dir data/raw --dry-run
  python run_pipeline.py                                # Full live daily pipeline (fetch -> sync -> verify -> report)
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config_loader import assert_live_tokens_configured, load_config
from src.feishu.client import LarkSheetClient, MockSheetClient
from src.fetcher.juguang_exporter import NeedHuman, export_juguang_tables
from src.pipeline.cleaner import (
    build_target_csv,
    clean_rows,
    enrich_records,
    fmt_date,
    load_execution_lookup,
    read_csv_auto,
    to_float,
)
from src.pipeline.syncer import sync_target_sheet
from src.pipeline.verifier import verify_all_formulas
from src.report.generator import generate_daily_briefing
from src.report.html_preview import render_execution_html


def _parse_ymd(s: str) -> tuple[int, int, int]:
    parts = [int(x) for x in s.split("-")]
    return (parts[0], parts[1], parts[2])


def _seed_demo_client(cfg: Dict[str, Any], demo_dir: Path) -> MockSheetClient:
    client = MockSheetClient()
    lookup_data = json.loads((demo_dir / "execution_lookup.json").read_text(encoding="utf-8"))
    lt = cfg["lookup_tables"]
    for sh in lt["sheets"]:
        rows = lookup_data.get(sh["sheet_id"], [])
        if rows:
            client.seed_sheet(lt["spreadsheet_token"], sh["sheet_id"], rows)
    # Seed stale extra rows in `main` to demonstrate automatic tail-row clearing
    main_t = cfg["targets"]["main"]
    stale = [[""] * len(main_t["columns"]) for _ in range(18)]
    stale[0] = [c if not c.startswith("@") else main_t["header_overrides"].get(col, "") for col, c in main_t["columns"]]
    stale[-1][1] = "2026/12/13"
    stale[-1][16] = "999.00"
    client.seed_sheet(main_t["spreadsheet_token"], main_t["sheet_id"], stale)
    return client


def run_demo(args: argparse.Namespace) -> int:
    cfg = load_config(ROOT / "config.example.json")
    demo_dir = ROOT / "demo"
    client = _seed_demo_client(cfg, demo_dir)

    start = _parse_ymd(cfg["date_start"])
    end = _parse_ymd(args.end or "2026-12-24")
    report_day = date.fromisoformat(args.date or "2026-12-25")

    print("=" * 68)
    print("  Xiaohongshu Daily Ad Reporting Pipeline · Offline Demo Mode")
    print("=" * 68)

    lookup, lookup_stats = load_execution_lookup(client, cfg)
    print("[1/4] Cross-period execution table lookup loaded:")
    for name, cnt in lookup_stats:
        print(f"      - {name}: {cnt} notes mapped")

    print("\n[2/4] Cleaning 3 Juguang CSV exports & syncing to simulated Feishu workbook:")
    clean_reports: List[Dict[str, Any]] = []
    sync_reports: List[Dict[str, Any]] = []

    for key in ("main", "search", "crowd"):
        target = cfg["targets"][key]
        src = demo_dir / cfg["source_files"][key]
        raw_rows = read_csv_auto(src)
        recs, stats = clean_rows(raw_rows, key, cfg, start, end)
        hit = enrich_records(recs, lookup)
        spend_sum = round(sum(to_float(r["消费"]) or 0.0 for r in recs), 2)
        clean_reports.append(
            {
                "key": key,
                "label": target["label"],
                "file": src.name,
                "raw_rows": len(raw_rows) - 1,
                "stats": stats,
                "lookup_hit": hit,
                "spend_sum": spend_sum,
            }
        )
        print(
            f"  [{target['label']}] {src.name}: raw {len(raw_rows) - 1} -> kept {stats['保留']} "
            f"(dropped total={stats['合计行']}, zero_spend={stats['消费=0']}, "
            f"pos_mismatch={stats['投放位置不匹配']}, out_of_window={stats['超出日期']}) "
            f"| {fmt_date(recs[0]['_date'])}~{fmt_date(recs[-1]['_date'])} | lookup {hit}/{len(recs)}"
        )
        res = sync_target_sheet(client, key, recs, cfg, backup_dir=None, verify=True)
        sync_reports.append(res)
        v = res["verify"]
        cleared_note = f" | cleared {res['cleared']} stale tail rows" if res["cleared"] else ""
        print(
            f"      -> synced {res['rows']} rows | spend check ¥{v['spend_want']:,.2f} == ¥{v['spend_got']:,.2f} "
            f"({'OK' if v['ok'] else 'MISMATCH'}) | formulas {', '.join(res['filled'])}{cleared_note}"
        )

    print("\n[3/4] Formula column read-back verification (#N/A & empty audit):")
    audits = verify_all_formulas(client, cfg)
    for au in audits:
        col_summary = "; ".join(
            f"{c['col']}({c['name']}): #N/A={c['na_count']}, empty={c['empty_count']}"
            for c in au["columns"]
        )
        print(
            f"  [{'PASS' if au['ok'] else 'WARN'}] {au['label']}: {au['rows']} rows "
            f"({au['date_min']}~{au['date_max']}, {au['days']}d) | {col_summary}"
        )

    print("\n[4/4] Generating daily operations briefing:")
    briefing = generate_daily_briefing(client, cfg, report_day=report_day)
    print("-" * 68)
    print(briefing["text"])
    print("-" * 68)

    out_html = Path(args.out_html) if args.out_html else (ROOT / "output" / "demo_pipeline_report.html")
    out_html.parent.mkdir(parents=True, exist_ok=True)
    html_doc = render_execution_html(clean_reports, sync_reports, audits, briefing, lookup_stats)
    out_html.write_text(html_doc, encoding="utf-8")
    print(f"\nHTML audit & briefing preview saved to: {out_html}")

    if args.out_txt:
        p_txt = Path(args.out_txt)
        p_txt.parent.mkdir(parents=True, exist_ok=True)
        p_txt.write_text(briefing["text"], encoding="utf-8")
        print(f"Briefing text saved to: {p_txt}")

    return 0 if all(r["verify"]["ok"] for r in sync_reports) and all(a["ok"] for a in audits) else 1


def run_live(args: argparse.Namespace) -> int:
    cfg = load_config(Path(args.config))
    raw_dir = Path(args.dir) if args.dir else (ROOT / "data" / "raw")
    start = _parse_ymd(args.start or cfg["date_start"])
    end_s = args.end or (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    end = _parse_ymd(end_s)

    if not args.sync_only and not args.report_only:
        try:
            exported = export_juguang_tables(
                cfg, out_dir=raw_dir, start_date=args.start or cfg["date_start"], end_date=end_s
            )
            for key, path, ncol, nrow in exported:
                print(f"[fetch] OK {key}: {path.name} ({ncol} cols / {nrow} rows)")
        except NeedHuman as exc:
            print(f"[NEED_HUMAN] {exc}")
            return 2
        if args.fetch_only:
            return 0

    if args.dry_run:
        out_dir = ROOT / "data" / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        for key in ("main", "search", "crowd"):
            target = cfg["targets"][key]
            src = raw_dir / cfg["source_files"][key]
            recs, stats = clean_rows(read_csv_auto(src), key, cfg, start, end)
            p = out_dir / f"{key}_{datetime.now():%Y%m%d_%H%M}.csv"
            p.write_text(build_target_csv(recs, target), encoding="utf-8-sig", newline="")
            print(f"[dry-run] {target['label']}: {stats['保留']} rows -> {p}")
        return 0

    assert_live_tokens_configured(cfg)
    client = LarkSheetClient(work_dir=ROOT / "data")

    if not args.report_only:
        lookup, _ = load_execution_lookup(client, cfg)
        for key in ("main", "search", "crowd"):
            src = raw_dir / cfg["source_files"][key]
            recs, _ = clean_rows(read_csv_auto(src), key, cfg, start, end)
            enrich_records(recs, lookup)
            res = sync_target_sheet(
                client, key, recs, cfg, backup_dir=ROOT / "data" / "backup", verify=True
            )
            v = res["verify"]
            print(f"[sync] {res['label']}: {res['rows']} rows | verify={'OK' if v['ok'] else 'FAIL'}")
            if not v["ok"]:
                return 1
        audits = verify_all_formulas(client, cfg)
        if not all(a["ok"] for a in audits):
            print("[verify] Warning: #N/A detected in formula columns.")
            return 1

    if not args.sync_only:
        rep_day = date.fromisoformat(args.date) if args.date else date.today()
        briefing = generate_daily_briefing(client, cfg, report_day=rep_day)
        print(briefing["text"])
        if args.out_txt:
            Path(args.out_txt).write_text(briefing["text"], encoding="utf-8")

    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Xiaohongshu Daily Ad Reporting Automation Pipeline")
    ap.add_argument("--demo", action="store_true", help="Run zero-credential offline demo")
    ap.add_argument("--config", default=str(ROOT / "config.json"), help="Path to config.json")
    ap.add_argument("--dir", default=None, help="Directory holding the 3 exported CSVs")
    ap.add_argument("--start", default=None, help="Start date YYYY-MM-DD")
    ap.add_argument("--end", default=None, help="End date YYYY-MM-DD (default: yesterday)")
    ap.add_argument("--date", default=None, help="Report date YYYY-MM-DD (default: today)")
    ap.add_argument("--fetch-only", action="store_true", help="Only export CSVs from Juguang")
    ap.add_argument("--sync-only", action="store_true", help="Only clean & sync CSVs to Feishu")
    ap.add_argument("--report-only", action="store_true", help="Only generate daily briefing text")
    ap.add_argument("--dry-run", action="store_true", help="Clean CSVs locally without Feishu write")
    ap.add_argument("--out-html", default=None, help="Output path for HTML execution report")
    ap.add_argument("--out-txt", default=None, help="Optional output path for briefing text")
    args = ap.parse_args()

    if args.demo:
        return run_demo(args)
    return run_live(args)


if __name__ == "__main__":
    sys.exit(main())
