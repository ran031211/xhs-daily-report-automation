#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Cross-machine Node.js & @larksuite/cli (lark-cli) binary resolver.

Discovery priority (never hardcodes local usernames):
  1. Environment variables LARK_NODE / LARK_RUNJS (both required)
  2. paths.json in repo root: {"node": "...", "runjs": "..."}
  3. System PATH `node` + `npm root -g` -> @larksuite/cli/scripts/run.js
  4. Portable desktop CLI bundle (if present)
  5. Common Windows Node.js install paths
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
HOME = Path.home()

INSTALL_HINT = """Unable to locate Node.js or @larksuite/cli (lark-cli).

Option A (recommended):
  1) Install Node.js 18+: https://nodejs.org/
  2) Run: npm i -g @larksuite/cli
  3) Copy paths.example.json to paths.json and fill both paths.

Option B:
  Set environment variables LARK_NODE and LARK_RUNJS.
"""


def _from_env() -> Optional[Tuple[str, str]]:
    n, r = os.environ.get("LARK_NODE"), os.environ.get("LARK_RUNJS")
    if n and r and Path(n).exists() and Path(r).exists():
        return n, r
    return None


def _from_paths_json(root: Path = ROOT) -> Optional[Tuple[str, str]]:
    for base in (root, root.parent):
        p = base / "paths.json"
        if not p.exists():
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        n, r = d.get("node"), d.get("runjs")
        if n and r and Path(n).exists() and Path(r).exists():
            return n, r
    return None


def _find_node() -> Optional[str]:
    found = shutil.which("node")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\nodejs\node.exe",
        r"C:\Program Files (x86)\nodejs\node.exe",
    ):
        if Path(candidate).exists():
            return candidate
    portable = sorted(glob.glob(str(HOME / ".workbuddy/binaries/node/versions/*/node.exe")))
    return portable[-1] if portable else None


def _npm_runjs(node_bin: str) -> Optional[str]:
    base = Path(node_bin)
    for name in ("npm.cmd", "npm"):
        npm = base.with_name(name)
        if not npm.exists():
            continue
        try:
            out = subprocess.run(
                [str(npm), "root", "-g"], capture_output=True, text=True, timeout=30
            )
        except Exception:
            continue
        if out.returncode == 0 and out.stdout.strip():
            rj = Path(out.stdout.strip()) / "@larksuite" / "cli" / "scripts" / "run.js"
            if rj.exists():
                return str(rj)
    return None


def _bundled_runjs() -> Optional[str]:
    pat = str(
        HOME
        / ".workbuddy/binaries/node/cli-connector-packages/node_modules/@larksuite/cli/scripts/run.js"
    )
    hits = glob.glob(pat)
    return hits[0] if hits else None


def resolve_lark_cli(root: Path = ROOT) -> Tuple[str, str]:
    got = _from_env() or _from_paths_json(root)
    if got:
        return got
    node = _find_node()
    if not node:
        raise RuntimeError(INSTALL_HINT)
    runjs = _npm_runjs(node) or _bundled_runjs()
    if not runjs:
        raise RuntimeError(INSTALL_HINT)
    return node, runjs


if __name__ == "__main__":
    n, r = resolve_lark_cli()
    print(f"NODE  = {n} (exists={Path(n).exists()})")
    print(f"RUNJS = {r} (exists={Path(r).exists()})")
