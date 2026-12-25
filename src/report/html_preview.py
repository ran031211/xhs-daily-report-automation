"""Generate a clean HTML execution audit & daily briefing preview report."""
from __future__ import annotations

import html
from typing import Any, Dict, List


def render_execution_html(
    clean_reports: List[Dict[str, Any]],
    sync_reports: List[Dict[str, Any]],
    formula_audits: List[Dict[str, Any]],
    briefing: Dict[str, Any],
    lookup_stats: List[tuple],
) -> str:
    sync_by_key = {r["key"]: r for r in sync_reports}
    audit_by_key = {a["key"]: a for a in formula_audits}

    table_rows = []
    for cr in clean_reports:
        k = cr["key"]
        sr = sync_by_key.get(k, {})
        au = audit_by_key.get(k, {})
        v = sr.get("verify", {})
        ok = v.get("ok", True) and au.get("ok", True)
        badge = (
            '<span class="badge ok">PASS · 0 #N/A</span>'
            if ok
            else '<span class="badge warn">CHECK NEEDED</span>'
        )
        st = cr["stats"]
        table_rows.append(
            f"""
            <tr>
              <td><strong>{html.escape(cr['label'])}</strong><div class="sub">{html.escape(cr['file'])}</div></td>
              <td>{cr['raw_rows']} → <strong>{st['保留']}</strong></td>
              <td>删合计 {st['合计行']} · 零消费 {st['消费=0']} · 位置过滤 {st['投放位置不匹配']}</td>
              <td>{cr['lookup_hit']}/{st['保留']}</td>
              <td class="num">¥{v.get('spend_want', cr['spend_sum']):,.2f}</td>
              <td>{html.escape(', '.join(sr.get('filled', [])))}</td>
              <td>{badge}</td>
            </tr>"""
        )

    line_cards = []
    for ls in briefing["line_summaries"]:
        pct = min(100.0, ls["pace_pct"])
        line_cards.append(
            f"""
            <div class="line-card">
              <div class="line-head">
                <span class="line-name">{html.escape(ls['line'])}</span>
                <span class="pace">{ls['pace_pct']:.1f}% 预算进度</span>
              </div>
              <div class="bar"><div class="bar-fill" style="width:{pct:.1f}%"></div></div>
              <div class="metrics">
                <div><span>FEED CTR</span><strong>{ls['feed_ctr']:.2f}%</strong></div>
                <div><span>FEED CPC</span><strong>¥{ls['feed_cpc']:.2f}</strong></div>
                <div><span>SEM CTR</span><strong>{ls['sem_ctr']:.2f}%</strong></div>
                <div><span>SEM CPC</span><strong>¥{ls['sem_cpc']:.2f}</strong></div>
              </div>
            </div>"""
        )

    total_rows_written = sum(sr.get("rows", 0) for sr in sync_reports)
    total_na = sum(au.get("na_total", 0) for au in formula_audits)
    lookup_total = sum(cnt for _, cnt in lookup_stats)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>小红书投流日报自动化流水线 · 执行审计与日报预览</title>
<style>
  :root {{
    --bg: #f6f8fc; --card: #ffffff; --text: #1e293b; --muted: #64748b;
    --border: #e2e8f0; --accent: #2563eb; --ok-bg: #dcfce7; --ok-fg: #15803d;
    --warn-bg: #fef3c7; --warn-fg: #b45309; --code-bg: #0f172a; --code-fg: #e2e8f0;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 28px; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1120px; margin: 0 auto; }}
  .header {{
    display: flex; justify-content: space-between; align-items: flex-end;
    margin-bottom: 20px; padding-bottom: 14px; border-bottom: 2px solid var(--border);
  }}
  h1 {{ margin: 0; font-size: 22px; letter-spacing: -0.02em; }}
  .subtitle {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
  .pill {{
    background: #eff6ff; color: var(--accent); border: 1px solid #bfdbfe;
    padding: 4px 12px; border-radius: 999px; font-size: 12px; font-weight: 600;
  }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 20px; }}
  .kpi {{
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 14px 16px; box-shadow: 0 1px 2px rgba(15,23,42,0.04);
  }}
  .kpi .label {{ font-size: 12px; color: var(--muted); }}
  .kpi .val {{ font-size: 22px; font-weight: 700; margin-top: 4px; color: var(--text); }}
  .kpi .val.ok {{ color: var(--ok-fg); }}
  .section {{
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 18px 20px; margin-bottom: 18px; box-shadow: 0 1px 2px rgba(15,23,42,0.04);
  }}
  h2 {{ margin: 0 0 12px; font-size: 15px; color: #0f172a; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 10px 10px; border-bottom: 1px solid var(--border); }}
  th {{ color: var(--muted); font-weight: 600; font-size: 12px; background: #f8fafc; }}
  td.num {{ font-variant-numeric: tabular-nums; font-weight: 600; }}
  .sub {{ font-size: 11px; color: var(--muted); }}
  .badge {{ display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 600; }}
  .badge.ok {{ background: var(--ok-bg); color: var(--ok-fg); }}
  .badge.warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
  .grid-2 {{ display: grid; grid-template-columns: 1.05fr 1.25fr; gap: 18px; }}
  .line-card {{
    border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin-bottom: 10px;
    background: #fcfdff;
  }}
  .line-card:last-child {{ margin-bottom: 0; }}
  .line-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }}
  .line-name {{ font-weight: 700; font-size: 14px; }}
  .pace {{ font-size: 12px; color: var(--accent); font-weight: 600; }}
  .bar {{ height: 6px; background: #e2e8f0; border-radius: 999px; overflow: hidden; margin-bottom: 10px; }}
  .bar-fill {{ height: 100%; background: linear-gradient(90deg, #3b82f6, #10b981); }}
  .metrics {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }}
  .metrics span {{ display: block; font-size: 11px; color: var(--muted); }}
  .metrics strong {{ font-size: 13px; color: var(--text); }}
  pre {{
    margin: 0; background: var(--code-bg); color: var(--code-fg); padding: 16px;
    border-radius: 10px; font-size: 12.5px; line-height: 1.65; white-space: pre-wrap;
    font-family: Consolas, "SFMono-Regular", "PingFang SC", monospace;
  }}
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <div>
      <h1>小红书投流日报自动化流水线 · 执行审计看板（Demo）</h1>
      <div class="subtitle">Playwright 三表取数 → Python 清洗关联 → 飞书表格写入与 LOOKUP 公式下推 → 回读核验 & 日报生成</div>
    </div>
    <span class="pill">统计区间 {html.escape(briefing['date_span'])} · 离线 Demo 模式</span>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="label">三表净写入行数</div><div class="val">{total_rows_written} 行</div></div>
    <div class="kpi"><div class="label">区间主表总消耗（核对一致）</div><div class="val">¥{briefing['day_total_spend']:,.2f}</div></div>
    <div class="kpi"><div class="label">跨期执行表映射库</div><div class="val">{lookup_total} 条笔记</div></div>
    <div class="kpi"><div class="label">公式列回读 #N/A 异常</div><div class="val ok">{total_na} 处</div></div>
  </div>

  <div class="section">
    <h2>1. 三源表 ETL 清洗、写入与回读核验明细</h2>
    <table>
      <thead>
        <tr>
          <th>目标工作表</th>
          <th>原始 → 净保留</th>
          <th>自动过滤明细</th>
          <th>执行表关联命中</th>
          <th>消费核对</th>
          <th>动态公式下推区间</th>
          <th>回读核验</th>
        </tr>
      </thead>
      <tbody>
        {''.join(table_rows)}
      </tbody>
    </table>
  </div>

  <div class="grid-2">
    <div class="section">
      <h2>2. 分品线预算进度与核心效率（FEED / SEM）</h2>
      {''.join(line_cards)}
    </div>
    <div class="section">
      <h2>3. 自动生成的每日投流汇报文本（可直接发送飞书群）</h2>
      <pre>{html.escape(briefing['text'])}</pre>
    </div>
  </div>
</div>
</body>
</html>"""
