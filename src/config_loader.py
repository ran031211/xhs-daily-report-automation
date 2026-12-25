"""Configuration loader with placeholder safety checks."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict


def load_config(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"Config not found: {path}. Copy config.example.json to config.json and fill your tokens."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def assert_live_tokens_configured(cfg: Dict[str, Any]) -> None:
    """Prevent accidental live Feishu API calls with example placeholder tokens."""
    bad = []
    for key, t in cfg.get("targets", {}).items():
        tok = str(t.get("spreadsheet_token", ""))
        if not tok or tok.startswith("REPLACE_WITH_"):
            bad.append(f"targets.{key}.spreadsheet_token")
    lt = cfg.get("lookup_tables") or {}
    lt_tok = str(lt.get("spreadsheet_token", ""))
    if lt and (not lt_tok or lt_tok.startswith("REPLACE_WITH_")):
        bad.append("lookup_tables.spreadsheet_token")
    if bad:
        raise RuntimeError(
            "Placeholder tokens detected in config.json: "
            + ", ".join(bad)
            + ". Fill real Feishu tokens or run with --demo / --dry-run."
        )
