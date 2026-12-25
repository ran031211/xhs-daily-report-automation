#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Restore accidentally blanked formula column headers on Feishu sheets."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config_loader import assert_live_tokens_configured, load_config
from src.feishu.client import LarkSheetClient
from src.pipeline.verifier import restore_missing_headers


def main() -> int:
    ap = argparse.ArgumentParser(description="Restore missing headers based on config.json")
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg = load_config(Path(args.config))
    assert_live_tokens_configured(cfg)
    client = LarkSheetClient(work_dir=ROOT / "data")
    changes = restore_missing_headers(client, cfg, dry_run=args.dry_run)
    if not changes:
        print("All protected headers are intact.")
        return 0
    for item in changes:
        print(
            f"[{item['applied']}] {item['target']} {item['cell']}: "
            f"{item['before']!r} -> {item['after']!r}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
