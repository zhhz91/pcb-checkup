"""命令行入口：python -m pcbcheck <工程.eprj3> [--out 报告.html] [--json 结果.json]

退出码：0 = 没有必须改的问题；1 = 有必须改的问题；2 = 用法或环境错误。
"""

from __future__ import annotations

import argparse
import sys

from .explain import PROVIDERS, explain
from .netlist import CliError, load_netlist
from .report import render, render_json
from .rules import ERROR, summarize, run_all


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pcbcheck",
        description="网表审图：在打样下单前把原理图的网表读一遍。",
    )
    p.add_argument("project", help="工程路径，例如 xxx.eprj3")
    p.add_argument("--out", default="report.html", help="HTML 报告输出路径（默认 report.html）")
    p.add_argument("--json", dest="json_out", default="", help="同时导出一份 JSON 结果")
    p.add_argument("--visible", action="store_true", help="用可见窗口打开工程（默认无头）")
    p.add_argument("--quiet", action="store_true", help="只打印结论，不打印明细")
    p.add_argument(
        "--explain",
        default="",
        metavar="厂商[:模型]",
        help=f"让大模型把结论翻译成人话，可写 {', '.join(PROVIDERS)}（默认不调用模型）",
    )
    p.add_argument("--timeout", type=float, default=60.0, help="单次模型调用超时秒数（默认 60）")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        netlist = load_netlist(args.project, headless=not args.visible)
    except CliError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 2

    issues = run_all(netlist)
    counts = summarize(issues)
    pin_count = sum(len(c.pins) for c in netlist.components.values())
    explain_note = ""
    explanations: dict[int, str] = {}
    if args.explain:
        try:
            explanations, explain_note = explain(issues, args.explain, timeout=args.timeout)
        except ValueError as exc:
            print(f"[失败] {exc}", file=sys.stderr)
            return 2
        if explain_note:
            print(f"模型解释：{explain_note}")

    htm = render(netlist, issues, explanations=explanations)
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(htm)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_json(netlist, issues, explanations=explanations))

    print(f"器件 {len(netlist.components)} 颗 / 网络 {len(netlist.nets)} 个 / 引脚 {pin_count} 个")
    print(f"必须改 {counts[ERROR]} · 需要确认 {counts.get('warn', 0)} · 提示 {counts.get('info', 0)}")
    if not args.quiet:
        for issue in issues:
            if issue.severity == ERROR:
                where = f"{issue.designator}-{issue.pin}" if issue.pin else issue.designator
                print(f"  [必须改] {issue.rule} {where}: {issue.message}")
    print(f"报告已写出：{args.out}")
    return 0 if counts[ERROR] == 0 else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
