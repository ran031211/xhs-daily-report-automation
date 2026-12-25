"""Automated daily ad performance briefing text generator.

Reads the 3 synced Feishu tables (main / search / crowd) and produces a concise,
operations-ready Chinese daily briefing following standard KFS/FEED/SEM rules:
  - Monday auto-rollups Friday~Sunday (3-day weekend window); Tue~Sun reads T-1.
  - Cumulative budget pacing from `date_start` to data_date.
  - Per-product-line FEED & SEM CTR/CPC/CPE summary.
  - Automated TA audience & creative grading (优 / 主力 / 弱 / 差) with CPE <= 3 protection.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from src.feishu.client import BaseSheetClient

NUM_CIRCLE = "①②③④⑤⑥⑦⑧"


def _num(x: Any) -> float:
    try:
        return float(str(x).replace(",", "").replace("¥", "").strip() or 0)
    except ValueError:
        return 0.0


def _parse_date(s: Any) -> Optional[date]:
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", str(s or "").strip())
    if not m:
        return None
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


class MetricBucket:
    __slots__ = ("spend", "imp", "clk", "inter")

    def __init__(self) -> None:
        self.spend = self.imp = self.clk = self.inter = 0.0

    def add(self, row: Dict[str, str]) -> None:
        self.spend += _num(row.get("消费"))
        self.imp += _num(row.get("展现量"))
        self.clk += _num(row.get("点击量"))
        self.inter += _num(row.get("互动量"))

    @property
    def ctr(self) -> float:
        return self.clk / self.imp * 100.0 if self.imp else 0.0

    @property
    def cpc(self) -> float:
        return self.spend / self.clk if self.clk else 0.0

    @property
    def cpe(self) -> float:
        return self.spend / self.inter if self.inter else 0.0


def resolve_report_dates(report_day: date) -> List[date]:
    """Monday -> Fri~Sun 3-day rollup; other weekdays -> T-1."""
    if report_day.weekday() == 0:
        return [
            report_day - timedelta(days=3),
            report_day - timedelta(days=2),
            report_day - timedelta(days=1),
        ]
    return [report_day - timedelta(days=1)]


def read_sheet_as_dicts(
    client: BaseSheetClient, target: Dict[str, Any], max_rows: int = 7000
) -> List[Dict[str, str]]:
    rows = client.read_csv_range(
        target["spreadsheet_token"],
        target["sheet_id"],
        f"A1:{target['last_col']}{max_rows}",
    )
    if not rows:
        return []
    header = rows[0]
    out: List[Dict[str, str]] = []
    for r in rows[1:]:
        if not any(r):
            continue
        out.append({header[i]: (r[i] if i < len(r) else "") for i in range(len(header))})
    return out


def _agg(records: List[Dict[str, str]], key_fn) -> Dict[str, MetricBucket]:
    buckets: Dict[str, MetricBucket] = {}
    for r in records:
        k = key_fn(r)
        if not k:
            continue
        buckets.setdefault(k, MetricBucket()).add(r)
    return buckets


def generate_daily_briefing(
    client: BaseSheetClient,
    cfg: Dict[str, Any],
    report_day: date,
    explicit_data_dates: Optional[List[date]] = None,
) -> Dict[str, Any]:
    """Generate structured summary + ready-to-send daily briefing text."""
    rep_cfg = cfg["report"]
    th = rep_cfg["thresholds"]
    data_dates = explicit_data_dates or resolve_report_dates(report_day)
    date_set = set(data_dates)
    start_d = _parse_date(cfg["date_start"]) or min(data_dates)
    max_d = max(data_dates)

    main_rows = read_sheet_as_dicts(client, cfg["targets"]["main"])
    search_rows = read_sheet_as_dicts(client, cfg["targets"]["search"])

    # Cumulative pacing (date_start ~ max data date)
    exclude = set(rep_cfg.get("exclude_lines", []))
    cum_by_line: Dict[str, float] = {}
    day_total_spend = 0.0
    for r in main_rows:
        d = _parse_date(r.get("时间"))
        line = r.get("品线", "").strip()
        if not d or not line or line in exclude:
            continue
        if start_d <= d <= max_d:
            cum_by_line[line] = cum_by_line.get(line, 0.0) + _num(r.get("消费"))
        if d in date_set:
            day_total_spend += _num(r.get("消费"))

    total_budget = sum(item["budget"] for item in rep_cfg["lines"])
    total_cum = sum(cum_by_line.get(item["raw"], 0.0) for item in rep_cfg["lines"])

    date_span = (
        f"{data_dates[0]:%Y/%m/%d}-{data_dates[-1]:%m/%d}"
        if len(data_dates) > 1
        else f"{data_dates[0]:%Y/%m/%d}"
    )

    lines_out: List[str] = [
        f"【{rep_cfg['brand_display']} 小红书投流日报 · {report_day:%m.%d}】",
        f"统计区间：{date_span} | 区间总消耗：¥{day_total_spend:,.2f}",
        f"周期累计消耗：¥{total_cum:,.2f} / 预算 ¥{total_budget:,.0f}（进度 {total_cum / total_budget * 100 if total_budget else 0:.1f}%）",
        "",
    ]

    line_summaries: List[Dict[str, Any]] = []

    for idx, item in enumerate(rep_cfg["lines"]):
        raw = item["raw"]
        disp = item["display"]
        badge = NUM_CIRCLE[idx] if idx < len(NUM_CIRCLE) else f"{idx + 1}."

        m_rows = [
            r for r in main_rows
            if r.get("品线") == raw and _parse_date(r.get("时间")) in date_set
        ]
        f_rows = [r for r in m_rows if r.get("投放位置") == "信息流推广"]
        s_rows = [
            r for r in search_rows
            if r.get("品线") == raw and _parse_date(r.get("时间")) in date_set
        ]

        feed_b = MetricBucket()
        for r in f_rows:
            feed_b.add(r)
        sem_b = MetricBucket()
        for r in s_rows:
            sem_b.add(r)

        # Audience (TA) grading
        ta_map = _agg(f_rows, lambda r: (r.get("投放TA") or "").strip())
        good_ta, weak_ta = [], []
        for ta, b in sorted(ta_map.items(), key=lambda kv: -kv[1].spend):
            if (
                b.spend >= th["ta_good_min_spend"]
                and b.ctr >= th["ta_good_min_ctr"]
                and b.ctr >= feed_b.ctr * th["ta_good_rel_ratio"]
            ):
                good_ta.append(f"{ta}(CTR {b.ctr:.2f}%/CPC {b.cpc:.2f})")
            elif b.ctr < th["ta_weak_max_ctr"] and b.ctr < feed_b.ctr * th["ta_good_rel_ratio"]:
                weak_ta.append(ta)

        # Creative grading (with CPE <= 3 protection)
        cre_map = _agg(f_rows, lambda r: (r.get("创意名称") or r.get("创作者") or "").strip())
        good_cre, bad_cre, inter_guard = [], [], []
        for cre, b in sorted(cre_map.items(), key=lambda kv: -kv[1].spend):
            if b.spend >= th["creative_good_min_spend"] and b.ctr >= feed_b.ctr * th["creative_good_rel_ratio"]:
                good_cre.append(f"{cre}(CTR {b.ctr:.2f}%)")
            elif b.ctr < feed_b.ctr * th["creative_bad_rel_ratio"]:
                if b.inter > 0 and b.cpe <= th["cpe_good_max"]:
                    inter_guard.append(f"{cre}(互动优/CPE {b.cpe:.2f})")
                else:
                    bad_cre.append(cre)

        # Search brand vs category summary
        brand_kw = _agg(
            [r for r in s_rows if "品牌词" in (r.get("投放TA") or "")],
            lambda r: (r.get("关键词") or "").strip(),
        )
        top_brand = sorted(brand_kw.items(), key=lambda kv: -kv[1].spend)[:2]

        cum_val = cum_by_line.get(raw, 0.0)
        pace = cum_val / item["budget"] * 100 if item["budget"] else 0.0
        lines_out.append(
            f"{badge} {disp}（累计 ¥{cum_val:,.2f} / 进度 {pace:.1f}% | 今日预算规划 ¥{item['today_plan']:,}）"
        )

        if feed_b.spend > 0:
            cpe_note = f"、CPE {feed_b.cpe:.2f}" if (feed_b.inter > 0 and feed_b.cpe <= th["cpe_good_max"]) else ""
            lines_out.append(
                f"  - 信息流：整体 CTR {feed_b.ctr:.2f}%、CPC {feed_b.cpc:.2f}{cpe_note}。"
            )
            if good_ta:
                lines_out.append(f"    · 优势人群：{'、'.join(good_ta)} → 保持优先放量。")
            if weak_ta:
                lines_out.append(f"    · 偏弱人群：【{' / '.join(weak_ta)}】→ 控量并替换新素材测新。")
            if good_cre:
                lines_out.append(f"    · 优势素材：{'、'.join(good_cre)}。")
            if inter_guard:
                lines_out.append(f"    · 互动保护：{'、'.join(inter_guard)}（CTR 偏低但 CPE 优，保留做互动蓄水）。")
            if bad_cre:
                lines_out.append(f"    · 控量素材：【{' / '.join(bad_cre)}】→ 降价或关停止损。")
        if sem_b.spend > 0:
            kw_desc = (
                "；主力词：" + "、".join(f"{k}(CTR {b.ctr:.2f}%/CPC {b.cpc:.2f})" for k, b in top_brand)
                if top_brand
                else ""
            )
            action = (
                "维持出价稳量"
                if sem_b.ctr >= th["search_brand_good_ctr"] and sem_b.cpc <= th["search_high_cpc"]
                else ("压低 CPC 出价" if sem_b.cpc > th["search_high_cpc"] else "优先优化主图/标题提 CTR")
            )
            lines_out.append(
                f"  - 搜索流：整体 CTR {sem_b.ctr:.2f}%、CPC {sem_b.cpc:.2f}{kw_desc} → {action}。"
            )
        lines_out.append("")

        line_summaries.append(
            {
                "line": disp,
                "cum_spend": round(cum_val, 2),
                "budget": item["budget"],
                "pace_pct": round(pace, 1),
                "feed_ctr": round(feed_b.ctr, 2),
                "feed_cpc": round(feed_b.cpc, 2),
                "feed_cpe": round(feed_b.cpe, 2),
                "sem_ctr": round(sem_b.ctr, 2),
                "sem_cpc": round(sem_b.cpc, 2),
            }
        )

    return {
        "report_day": report_day.isoformat(),
        "date_span": date_span,
        "day_total_spend": round(day_total_spend, 2),
        "total_cum_spend": round(total_cum, 2),
        "total_budget": total_budget,
        "line_summaries": line_summaries,
        "text": "\n".join(lines_out).strip(),
    }
