#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Standalone Feishu formula read-back auditor (`#N/A` & empty check)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config_loader import assert_live_tokens_configured, load_config
from src.feishu.client import LarkSheetClient
from src.pipeline.verifier import verify_all_formulas


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit Feishu formula columns for #N/A errors")
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    args = ap.parse_args()

    cfg = load_config(Path(args.config))
    assert_live_tokens_configured(cfg)
    client = LarkSheetClient(work_dir=ROOT / "data")
    audits = verify_all_formulas(client, cfg)

    has_issue = False
    for au in audits:
        print(f"== {au['label']}: {au['rows']} rows ({au['date_min']}~{au['date_max']}, {au['days']}d) ==")
        for col in au["columns"]:
            print(
                f"   {col['col']} {col['name']}: #N/A={col['na_count']} / "
                f"empty={col['empty_count']} / distinct={col['distinct']}"
            )
            if col["top_values"]:
                print(f"      top: {col['top_values']}")
        if not au["ok"]:
            has_issue = True
    return 1 if has_issue else 0


if __name__ == "__main__":
    sys.exit(main())
