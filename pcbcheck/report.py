"""生成 HTML 审查报告（单文件，双击就能看，不依赖网络）。"""

from __future__ import annotations

import html
import json
from datetime import datetime

from .rules import ERROR, INFO, WARN, Issue, summarize

SEV_LABEL = {ERROR: "必须改", WARN: "需要确认", INFO: "提示"}
SEV_COLOR = {ERROR: "#a8342a", WARN: "#a1740e", INFO: "#4a6b8a"}


def _rows(issues: list[Issue], explanations: dict[int, str] | None = None) -> str:
    if not issues:
        return '<tr><td colspan="5" class="empty">没有发现任何问题。</td></tr>'
    explanations = explanations or {}
    out = []
    for idx, i in enumerate(issues):
        color = SEV_COLOR.get(i.severity, "#333")
        where = f"{i.designator}-{i.pin}" if i.designator and i.pin else (i.designator or i.net or "—")
        said = explanations.get(idx, "")
        said_html = f'<div class="explain">{html.escape(said)}</div>' if said else ""
        out.append(
            f'<tr><td><span class="sev" style="color:{color};border-color:{color}">{SEV_LABEL.get(i.severity, i.severity)}</span></td>'
            f'<td class="rule">{i.rule}</td>'
            f'<td class="where">{html.escape(where)}</td>'
            f'<td class="msg">{html.escape(i.message)}<div class="hint">{html.escape(i.hint)}</div>{said_html}</td>'
            f'<td class="net">{html.escape(i.net or "—")}</td></tr>'
        )
    return "\n".join(out)


def render(
    netlist,
    issues: list[Issue],
    title: str = "网表审查报告",
    explanations: dict[int, str] | None = None,
) -> str:
    s = summarize(issues)
    project = netlist.project or "（未命名工程）"
    pin_count = sum(len(c.pins) for c in netlist.components.values())
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    verdict = "通过" if s[ERROR] == 0 else f"{s[ERROR]} 条必须改"
    verdict_color = "#2f6b4f" if s[ERROR] == 0 else SEV_COLOR[ERROR]
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
  :root {{ color-scheme: light; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; padding:32px 20px 64px; background:#f7f5ef; color:#1b1a17;
         font-family: -apple-system, "Microsoft YaHei", "PingFang SC", sans-serif; line-height:1.7; }}
  .wrap {{ max-width: 980px; margin: 0 auto; }}
  header {{ border-bottom: 2px solid #1b1a17; padding-bottom: 14px; }}
  .kick {{ font-size: 11px; letter-spacing: .26em; color:#9b7a3f; font-weight:700; }}
  h1 {{ font-size: 25px; margin: 8px 0 6px; }}
  .meta {{ font-size: 12.5px; color:#7a7464; word-break: break-all; }}
  .cards {{ display:flex; gap:12px; margin:20px 0 6px; flex-wrap: wrap; }}
  .card {{ flex:1 1 140px; background:#fbfaf6; border:1px solid #ddd8c8; border-radius:6px; padding:14px 16px; }}
  .card b {{ display:block; font-size:26px; line-height:1.2; }}
  .card span {{ font-size:12px; color:#7a7464; }}
  .verdict {{ margin:18px 0 26px; padding:14px 18px; border-left:4px solid {verdict_color};
              background:#fbfaf6; border-radius:4px; }}
  .verdict b {{ color:{verdict_color}; font-size:17px; }}
  table {{ width:100%; border-collapse:collapse; background:#fbfaf6; border:1px solid #ddd8c8; border-radius:6px; }}
  th {{ text-align:left; font-size:11.5px; letter-spacing:.1em; color:#7a7464; font-weight:700;
        padding:10px 12px; border-bottom:1px solid #ddd8c8; background:#f4f1e8; }}
  td {{ padding:11px 12px; vertical-align:top; font-size:13.5px; border-bottom:1px solid #eee9db; }}
  tr:last-child td {{ border-bottom:none; }}
  .sev {{ display:inline-block; font-size:11px; font-weight:700; border:1px solid; border-radius:3px;
          padding:1px 6px; white-space:nowrap; }}
  .rule {{ font-family: Consolas, monospace; color:#7a7464; font-size:12px; }}
  .where {{ font-family: Consolas, monospace; white-space:nowrap; }}
  .hint {{ font-size:12px; color:#7a7464; margin-top:3px; }}
  .explain {{ font-size:13px; color:#2b2822; margin-top:7px; padding:8px 11px; background:#f4f1e8;
              border-left:3px solid #2f6b4f; border-radius:3px; line-height:1.8; }}
  .net {{ font-family: Consolas, monospace; font-size:12px; color:#4a6b8a; }}
  .empty {{ text-align:center; color:#7a7464; padding:28px; }}
  footer {{ margin-top:26px; font-size:12px; color:#8a8474; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="kick">网表审图 · NETLIST REVIEW</div>
    <h1>{html.escape(title)}</h1>
    <div class="meta">工程：{html.escape(project)}<br>生成时间：{now}</div>
  </header>

  <div class="cards">
    <div class="card"><b>{len(netlist.components)}</b><span>器件</span></div>
    <div class="card"><b>{len(netlist.nets)}</b><span>网络</span></div>
    <div class="card"><b>{pin_count}</b><span>引脚</span></div>
    <div class="card"><b style="color:{SEV_COLOR[ERROR]}">{s[ERROR]}</b><span>必须改</span></div>
    <div class="card"><b style="color:{SEV_COLOR[WARN]}">{s[WARN]}</b><span>需要确认</span></div>
    <div class="card"><b style="color:{SEV_COLOR[INFO]}">{s[INFO]}</b><span>提示</span></div>
  </div>

  <div class="verdict"><b>{html.escape(verdict)}</b></div>

  <table>
    <thead><tr><th style="width:78px">级别</th><th style="width:52px">规则</th><th style="width:110px">位置</th><th>说明</th><th style="width:110px">网络</th></tr></thead>
    <tbody>
{_rows(issues, explanations)}
    </tbody>
  </table>

  <footer>
    本报告由 pcbcheck 生成，数据取自嘉立创EDA专业版官方网表接口。<br>
    规则分三档：必须改（板子会坏）、需要确认（可能是设计意图）、提示（知道就好）。
  </footer>
</div>
</body>
</html>
"""


def render_json(netlist, issues: list[Issue], explanations: dict | None = None) -> str:
    rows = []
    for index, issue in enumerate(issues):
        row = issue.as_dict()
        if explanations and index in explanations:
            row["explain"] = explanations[index]
        rows.append(row)
    return json.dumps(
        {
            "project": netlist.project,
            "components": len(netlist.components),
            "nets": len(netlist.nets),
            "issues": rows,
        },
        ensure_ascii=False,
        indent=2,
    )
