#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Playwright persistent-session exporter for Xiaohongshu Juguang (聚光) Basic Reports.

Exports three creative-level breakdown CSVs from the same Juguang page by
launching an isolated browser session per breakdown (forcing the 「细分模式」
dropdown back to clean initial state every time):
  - main   : 营销诉求 + 投放位置             -> 27 cols (投流日数据.csv)
  - search : 营销诉求 + 投放位置 + 关键词     -> 28 cols (搜索词源数据.csv)
  - crowd  : 营销诉求 + 投放位置 + 精准定向   -> 28 cols (人群定向源数据.csv)

Engineering guardrails included:
  1. Local Windows proxy auto-probe (`--no-proxy-server` fallback if dead proxy).
  2. Login / face-verification `NeedHuman` guard (exit code 2 for scheduler alert).
  3. Announcement modal & `.tip-guide` bubble dismissal before clicks.
  4. Exact 24-column ordered checkbox toggle (Juguang exports in check order).
  5. Strict CSV header & column-count self-check immediately after download.
"""
from __future__ import annotations

import csv
import os
import re
import shutil
import socket
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class NeedHuman(Exception):
    """Raised when Juguang requires manual login or face/identity verification."""


# Exact checkbox values in Juguang "自定义指标" modal.
# Note: `noteId` splits into `笔记ID` + `笔记跳转链接` on CSV export.
WANT_COLUMNS: List[str] = [
    "creativityImage",   # Dimension tab anchor (keep checked)
    "creativityName",
    "creativityId",
    "noteId",
    "unitName",
    "unitId",
    "campaignName",
    "campaignId",
    "noteAuthor",
    "fee",
    "impression",
    "click",
    "interaction",
    "like",
    "collect",
    "comment",
    "follow",
    "share",
    "cpi",
    "videoPlayCnt",
    "videoPlay5sCnt",
    "searchCmtClick",
    "iUserNum",
    "tiUserNum",
]

EXPORT_CASES: Dict[str, Dict[str, Any]] = {
    "main": {
        "file": "投流日数据.csv",
        "want": [["营销诉求"], ["投放位置"]],
        "key_col": None,
        "expect": 27,
    },
    "search": {
        "file": "搜索词源数据.csv",
        "want": [["营销诉求"], ["投放位置"], ["关键词", "搜索主题", "搜索词"]],
        "key_col": "关键词",
        "expect": 28,
    },
    "crowd": {
        "file": "人群定向源数据.csv",
        "want": [["营销诉求"], ["投放位置"], ["精准定向", "定向类型", "定向"]],
        "key_col": "精准定向",
        "expect": 28,
    },
}

NEED_HEADERS = {
    "创意名称", "创意ID", "笔记/素材", "单元名称", "单元ID", "计划名称", "计划ID",
    "创作者名称", "消费", "展现量", "点击量", "互动量", "点赞", "收藏", "评论",
    "关注", "分享", "平均互动成本", "视频播放量", "5s播放量", "搜索组件点击量",
    "新增种草人群", "新增深度种草人群",
}
BAN_HEADERS = {
    "点击率", "平均点击成本", "平均千次展示费用", "5s完播率", "私信进线数",
    "店铺成交订单量(15日)",
}


def chrome_launch_args() -> List[str]:
    """Bypass unreachable Windows system proxies (e.g., stopped local Clash)."""
    args = ["--start-maximized"]
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled = winreg.QueryValueEx(key, "ProxyEnable")[0]
            server = (winreg.QueryValueEx(key, "ProxyServer")[0] or "").split("=")[-1]
        if enabled and server:
            host, _, port = server.rpartition(":")
            socket.create_connection((host, int(port)), timeout=1).close()
    except Exception:
        args.append("--no-proxy-server")
    return args


def validate_exported_csv(
    csv_path: Path, case_key: str, end_col: str = "新增深度种草人群"
) -> Tuple[List[str], int, List[str]]:
    """Validate column count, end column, and breakdown key column of exported CSV."""
    raw = csv_path.read_bytes()
    text = ""
    for enc in ("utf-8-sig", "gb18030", "utf-8"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    lines = text.splitlines()
    if not lines:
        return [], 0, ["导出文件为空"]
    hdr = next(csv.reader([lines[0]]))
    case = EXPORT_CASES[case_key]
    problems: List[str] = []
    if len(hdr) != case["expect"]:
        problems.append(f"列数 {len(hdr)} ≠ {case['expect']}")
    if hdr and hdr[-1] != end_col:
        problems.append(f"末列为『{hdr[-1]}』，应为『{end_col}』")
    if "笔记跳转链接" not in hdr:
        problems.append("缺『笔记跳转链接』列")
    if case["key_col"] and case["key_col"] not in hdr:
        problems.append(f"缺『{case['key_col']}』列")
    if case["key_col"] is None:
        extra = [h for h in hdr if h in ("关键词", "精准定向")]
        if extra:
            problems.append(f"main 表多出细分列 {extra}")
    return hdr, max(0, len(lines) - 1), problems


def _match_subdivide_name(names: List[str], candidates: List[str]) -> Optional[str]:
    for cand in candidates:
        if cand in names:
            return cand
    for cand in candidates:
        for name in names:
            if cand in name:
                return name
    return None


def _sub_count(label_text: str) -> int:
    if not label_text or "请选择" in label_text:
        return 0
    m = re.search(r"\+\s*(\d+)", label_text)
    return int(m.group(1)) + 1 if m else 1


def export_juguang_tables(
    cfg: Dict[str, Any],
    out_dir: Path,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    only: Optional[str] = None,
    keep_open: bool = False,
) -> List[Tuple[str, Path, int, int]]:
    """Run live Playwright export for main/search/crowd tables."""
    from playwright.sync_api import sync_playwright

    jg = cfg.get("juguang", {})
    seller_id = os.environ.get("XHS_SELLER_ID") or jg.get("seller_id", "")
    if not seller_id or seller_id.startswith("REPLACE_WITH_"):
        raise RuntimeError(
            "juguang.seller_id is not configured. Set XHS_SELLER_ID or update config.json."
        )
    report_url = (
        f"https://ad.xiaohongshu.com/aurora/ad/datareports-basic/campaign?vSellerId={seller_id}"
    )
    profile_dir = Path(jg.get("profile_dir", "browser_profile")).resolve()
    end_col = jg.get("end_col", "新增深度种草人群")

    start = start_date or cfg["date_start"]
    end = end_date or (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    if end < start:
        raise ValueError(f"end_date ({end}) < start_date ({start})")

    keys = [only] if only else list(EXPORT_CASES.keys())
    out_dir.mkdir(parents=True, exist_ok=True)
    results: List[Tuple[str, Path, int, int]] = []

    for key in keys:
        case = EXPORT_CASES[key]
        downloads: List[Any] = []
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                channel="chrome",
                headless=False,
                viewport={"width": 1560, "height": 1200},
                args=chrome_launch_args(),
                accept_downloads=True,
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.on("download", lambda d: downloads.append(d))
            try:
                page.goto(report_url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(8000)
                _check_human_gate(page)
                _dismiss_overlays(page)
                _set_date_range(page, start, end)
                _switch_to_creative_tab(page)
                _ensure_exact_columns(page)
                _dismiss_overlays(page)
                _select_subdivide(page, case["want"])
                downloads.clear()
                _click_export_button(page)
                for _ in range(40):
                    page.wait_for_timeout(1000)
                    if downloads:
                        break
                if not downloads:
                    raise RuntimeError(f"{key} export timed out after 40s")
                page.wait_for_timeout(1200)
                target = out_dir / case["file"]
                tmp = out_dir / f".tmp_{case['file']}"
                downloads[0].save_as(str(tmp))
                shutil.move(str(tmp), str(target))
            finally:
                if keep_open:
                    input("Press Enter to close browser...")
                ctx.close()

        hdr, nrow, problems = validate_exported_csv(target, key, end_col=end_col)
        if problems:
            raise RuntimeError(f"{key} CSV validation failed: {'; '.join(problems)}")
        results.append((key, target, len(hdr), nrow))
    return results


def _check_human_gate(page: Any) -> None:
    st = page.evaluate(
        """() => ({
          url: location.href,
          body: document.body ? document.body.innerText.slice(0, 1500) : '',
          has_login: !!document.querySelector('input[placeholder*="手机"], input[placeholder*="账号"]')
        })"""
    )
    url = (st.get("url") or "").lower()
    body = st.get("body") or ""
    if any(k in url for k in ("login", "passport", "verify", "face")):
        raise NeedHuman(f"Redirected to login/verify page: {st['url']}")
    if any(k in body for k in ("人脸", "扫脸", "实人认证", "身份验证", "扫码登录")):
        raise NeedHuman("Identity/face verification prompt detected.")
    if "短信登录" in body or "账号登录" in body or st.get("has_login"):
        raise NeedHuman("Login session expired; please re-login via Partner Portal.")


def _dismiss_overlays(page: Any, tries: int = 3) -> None:
    page.evaluate("() => document.querySelectorAll('.tip-guide').forEach(e => e.remove())")
    for _ in range(tries):
        closed = page.evaluate(
            """() => {
              const words = ['已读','暂时忽略','我知道了','知道了','确定','关闭','稍后再说'];
              for (const b of document.querySelectorAll('.d-modal button, [role=dialog] button')) {
                const t = (b.innerText || '').replace(/\\s+/g, '').trim();
                if (words.includes(t)) { b.click(); return true; }
              }
              return false;
            }"""
        )
        if not closed:
            break
        page.wait_for_timeout(500)


def _set_date_range(page: Any, start: str, end: str) -> None:
    ins = page.evaluate(
        """() => {
          const out = [];
          document.querySelectorAll('input').forEach(e => {
            if (!/^\\d{4}-\\d{2}-\\d{2}$/.test(e.value || '')) return;
            const r = e.getBoundingClientRect();
            if (r.width >= 40) out.push({x: Math.round(r.x), y: Math.round(r.y), v: e.value});
          });
          out.sort((a, b) => a.x - b.x);
          return out;
        }"""
    )
    if len(ins) < 2:
        return
    for idx, val in ((0, start), (1, end)):
        page.mouse.click(ins[idx]["x"] + 30, ins[idx]["y"] + 8)
        page.wait_for_timeout(350)
        page.keyboard.press("Control+a")
        page.keyboard.type(val, delay=35)
        page.wait_for_timeout(450)
        page.keyboard.press("Enter")
        page.wait_for_timeout(1200 if idx == 0 else 2200)


def _switch_to_creative_tab(page: Any) -> None:
    page.locator(".basic-reports-tabs h6.d-tabs-header-label", has_text="创意").first.click(
        timeout=10000
    )
    for _ in range(25):
        page.wait_for_timeout(1000)
        if "合计" in page.inner_text("body", timeout=3000):
            return


def _ensure_exact_columns(page: Any) -> None:
    head = set(
        page.evaluate(
            "() => [...document.querySelectorAll('table thead th')].map(e => (e.innerText||'').trim())"
        )
    )
    if NEED_HEADERS <= head and not (BAN_HEADERS & head):
        return
    btns = page.evaluate(
        """() => [...document.querySelectorAll('button')]
          .map(b => ({r: b.getBoundingClientRect()}))
          .filter(o => o.r.y > 600 && o.r.y < 1100 && o.r.width > 10 && o.r.width < 140)
          .sort((a, b) => a.r.x - b.r.x)
          .map(o => ({x: Math.round(o.r.x), y: Math.round(o.r.y)}))"""
    )
    if not btns:
        raise RuntimeError("Custom metric toolbar button not found")
    page.mouse.click(btns[0]["x"] + 8, btns[0]["y"] + 8)
    page.wait_for_timeout(4000)
    boxes = page.evaluate(
        """() => {
          const ds = [...document.querySelectorAll('[class*=dialog],[role=dialog],[class*=modal],[class*=drawer]')]
            .filter(e => { const r = e.getBoundingClientRect(); return r.width > 400 && r.height > 300; });
          if (!ds.length) return null;
          const el = ds.sort((a,b) => b.getBoundingClientRect().width - a.getBoundingClientRect().width)[0];
          el.setAttribute('data-probe-metric', '1');
          return [...el.querySelectorAll('input[type=checkbox]')]
            .filter(i => i.value && /^[a-zA-Z]/.test(i.value))
            .map(i => ({v: i.value, c: i.checked}));
        }"""
    )
    if not boxes:
        raise RuntimeError("Custom metric modal failed to open")
    for item in reversed([b["v"] for b in boxes if b["c"] and b["v"] != "creativityImage"]):
        page.evaluate(
            """(v) => {
              const inp = document.querySelector('[data-probe-metric="1"] input[value="' + v + '"]');
              if (inp && inp.checked) (inp.closest('label') || inp.parentElement).click();
            }""",
            item,
        )
        page.wait_for_timeout(100)
    for col_val in WANT_COLUMNS:
        if col_val == "creativityImage":
            continue
        page.evaluate(
            """(v) => {
              const inp = document.querySelector('[data-probe-metric="1"] input[value="' + v + '"]');
              if (inp && !inp.checked) (inp.closest('label') || inp.parentElement).click();
            }""",
            col_val,
        )
        page.wait_for_timeout(120)
    page.evaluate(
        """() => {
          const el = document.querySelector('[data-probe-metric="1"]');
          for (const b of el.querySelectorAll('button')) {
            if ((b.innerText || '').trim() === '确定') { b.click(); return; }
          }
        }"""
    )
    page.wait_for_timeout(6000)


def _select_subdivide(page: Any, wanted: List[List[str]]) -> None:
    found = page.evaluate(
        """() => {
          for (const s of document.querySelectorAll('.d-select')) {
            if ((s.innerText || '').includes('细分模式')) {
              s.setAttribute('data-probe-sub', '1');
              return true;
            }
          }
          return false;
        }"""
    )
    if not found:
        raise RuntimeError("Subdivide dropdown not found")
    page.locator('[data-probe-sub="1"]').first.click(timeout=8000)
    page.wait_for_timeout(2000)
    names = page.evaluate(
        """() => [...document.querySelectorAll('.d-option-content')]
          .map(e => (e.innerText || '').trim())
          .filter(t => t && t.length <= 16)"""
    )
    targets = []
    for cands in wanted:
        hit = _match_subdivide_name(names, cands)
        if not hit:
            raise RuntimeError(f"Subdivide option {cands} not found in {names}")
        targets.append(hit)
    page.evaluate(
        """(list) => {
          for (const n of list) {
            const e = [...document.querySelectorAll('.d-option-content')]
              .find(x => (x.innerText || '').trim() === n);
            if (e) e.click();
          }
        }""",
        targets,
    )
    page.wait_for_timeout(2000)
    page.keyboard.press("Escape")
    page.mouse.click(760, 320)
    page.wait_for_timeout(3000)


def _click_export_button(page: Any) -> None:
    ok = page.evaluate(
        """() => {
          const list = [...document.querySelectorAll('button')]
            .map(b => ({b, r: b.getBoundingClientRect()}))
            .filter(o => o.r.width > 10 && o.r.height > 10 && o.r.y > 700 && o.r.y < 1050);
          if (!list.length) return false;
          list.sort((a, b) => b.r.x - a.r.x);
          list[0].b.setAttribute('data-probe-export', '1');
          return true;
        }"""
    )
    if not ok:
        raise RuntimeError("Export button not found in toolbar")
    page.locator('[data-probe-export="1"]').click(timeout=10000)
