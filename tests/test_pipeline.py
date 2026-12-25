"""Unit & end-to-end regression tests for the Xiaohongshu daily report pipeline."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config_loader import assert_live_tokens_configured, load_config
from src.feishu.client import MockSheetClient, eval_lookup_formula
from src.fetcher.juguang_exporter import validate_exported_csv
from src.pipeline.cleaner import (
    build_target_csv,
    clean_rows,
    enrich_records,
    load_execution_lookup,
    read_csv_auto,
)
from src.pipeline.syncer import sync_target_sheet
from src.pipeline.verifier import restore_missing_headers, verify_all_formulas
from src.report.generator import generate_daily_briefing, resolve_report_dates


class TestDailyReportPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cfg = load_config(ROOT / "config.example.json")
        cls.demo_dir = ROOT / "demo"

    def test_01_demo_csv_schema_validation(self) -> None:
        for key, fname in self.cfg["source_files"].items():
            hdr, nrow, problems = validate_exported_csv(self.demo_dir / fname, key)
            self.assertEqual(problems, [], f"{key} validation failed: {problems}")
            self.assertGreater(nrow, 0)

    def test_02_cleaning_rules_and_position_filter(self) -> None:
        raw_main = read_csv_auto(self.demo_dir / "投流日数据.csv")
        kept, stats = clean_rows(raw_main, "main", self.cfg, (2026, 12, 14), (2026, 12, 24))
        self.assertEqual(stats["合计行"], 1)
        self.assertEqual(stats["消费=0"], 1)
        self.assertEqual(stats["超出日期"], 1)
        self.assertEqual(stats["保留"], 12)

        raw_search = read_csv_auto(self.demo_dir / "搜索词源数据.csv")
        kept_s, stats_s = clean_rows(raw_search, "search", self.cfg, (2026, 12, 14), (2026, 12, 24))
        self.assertEqual(stats_s["投放位置不匹配"], 1)
        self.assertEqual(stats_s["合计行"], 1)
        self.assertEqual(stats_s["消费=0"], 1)
        self.assertEqual(len(kept_s), 4)
        self.assertTrue(all(r["投放位置"] == "搜索推广" for r in kept_s))

    def test_03_cross_period_lookup_with_fallback_columns(self) -> None:
        import json

        client = MockSheetClient()
        data = json.loads((self.demo_dir / "execution_lookup.json").read_text(encoding="utf-8"))
        lt = self.cfg["lookup_tables"]
        for sh in lt["sheets"]:
            client.seed_sheet(lt["spreadsheet_token"], sh["sheet_id"], data[sh["sheet_id"]])

        lookup, counts = load_execution_lookup(client, self.cfg)
        self.assertEqual(dict(counts)["10月执行表"], 1)
        self.assertEqual(lookup["DEMO_NOTE_007"], ("口碑复购", "云感蒸汽眼罩-经典装"))

        raw_main = read_csv_auto(self.demo_dir / "投流日数据.csv")
        kept, _ = clean_rows(raw_main, "main", self.cfg, (2026, 12, 14), (2026, 12, 24))
        hits = enrich_records(kept, lookup)
        self.assertEqual(hits, len(kept))

    def test_04_header_protection_in_csv_builder(self) -> None:
        raw_main = read_csv_auto(self.demo_dir / "投流日数据.csv")
        kept, _ = clean_rows(raw_main, "main", self.cfg, (2026, 12, 14), (2026, 12, 24))
        csv_text = build_target_csv(kept, self.cfg["targets"]["main"])
        header = csv_text.splitlines()[0].split(",")
        self.assertEqual(header[0], "品线")
        self.assertEqual(header[7], "投放TA")
        self.assertEqual(header[8], "内容类型")
        self.assertEqual(header[9], "产品")

    def test_05_lookup_formula_last_match_priority_and_na(self) -> None:
        # Short keyword earlier, longer/specific keyword later -> LOOKUP picks the LAST match
        formula = '=IF(B2="","",IFERROR(LOOKUP(,-FIND({"眼罩","云感蒸汽眼罩"},B2),{"通用眼罩","云感眼罩"}),""))'
        self.assertEqual(eval_lookup_formula(formula, ["", "云感蒸汽眼罩-推广"], 2), "云感眼罩")
        # Without IFERROR -> returns #N/A when unmatched
        strict_f = '=LOOKUP(,-FIND({"眼罩","眼霜"},B2),{"眼罩","眼霜"})'
        self.assertEqual(eval_lookup_formula(strict_f, ["", "未知新品计划"], 2), "#N/A")

    def test_06_sync_tail_clear_and_spend_reconciliation(self) -> None:
        client = MockSheetClient()
        main_t = self.cfg["targets"]["main"]
        # Seed 20 old rows so syncing 12 rows must clear 8 stale tail rows
        old_grid = [[""] * len(main_t["columns"]) for _ in range(20)]
        old_grid[-1][16] = "9999.00"
        client.seed_sheet(main_t["spreadsheet_token"], main_t["sheet_id"], old_grid)

        raw_main = read_csv_auto(self.demo_dir / "投流日数据.csv")
        kept, _ = clean_rows(raw_main, "main", self.cfg, (2026, 12, 14), (2026, 12, 24))
        res = sync_target_sheet(client, "main", kept, self.cfg, verify=True)

        self.assertEqual(res["cleared"], 7)  # 20 grid rows - (12 data + 1 header) = 7
        self.assertTrue(res["verify"]["ok"])
        self.assertEqual(res["verify"]["rows_got"], 12)
        self.assertAlmostEqual(res["verify"]["spend_want"], res["verify"]["spend_got"], places=2)

    def test_07_header_restore_self_healing(self) -> None:
        client = MockSheetClient()
        main_t = self.cfg["targets"]["main"]
        bad_header = [""] * len(main_t["columns"])
        client.seed_sheet(main_t["spreadsheet_token"], main_t["sheet_id"], [bad_header])

        changes = restore_missing_headers(client, self.cfg, dry_run=False)
        main_changes = [c for c in changes if c["target"] == "投流日数据"]
        self.assertEqual(len(main_changes), 4)
        # Re-run should find 0 missing headers for main
        after = [c for c in restore_missing_headers(client, self.cfg, dry_run=True) if c["target"] == "投流日数据"]
        self.assertEqual(after, [])

    def test_08_monday_three_day_rollup_dates(self) -> None:
        # 2026-12-28 is Monday -> should return Fri 12-25, Sat 12-26, Sun 12-27
        mon = date(2026, 12, 28)
        self.assertEqual(mon.weekday(), 0)
        self.assertEqual(
            resolve_report_dates(mon),
            [date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 27)],
        )
        # Friday -> Thursday only
        fri = date(2026, 12, 25)
        self.assertEqual(resolve_report_dates(fri), [date(2026, 12, 24)])

    def test_09_placeholder_token_safety_guard(self) -> None:
        with self.assertRaises(RuntimeError):
            assert_live_tokens_configured(self.cfg)

    def test_10_end_to_end_cli_demo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html_out = Path(tmp) / "report.html"
            txt_out = Path(tmp) / "briefing.txt"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "run_pipeline.py"),
                    "--demo",
                    "--out-html",
                    str(html_out),
                    "--out-txt",
                    str(txt_out),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(html_out.exists() and html_out.stat().st_size > 2000)
            self.assertTrue(txt_out.exists())
            txt = txt_out.read_text(encoding="utf-8")
            self.assertIn("云感眼罩", txt)
            self.assertIn("互动保护", txt)
            self.assertIn("PASS", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
