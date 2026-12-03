"""检查规则。

每条规则只做一件事，返回 Issue 列表。规则不读文件、不连网、不改数据 —— 纯函数，好测。

严重级别：
  error   板子会做坏 / 上电冒烟 / 功能不通
  warn    可能有问题，需要人确认
  info    提示，让人知道（不算错）
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .netlist import Component, Netlist, POWER_NET_PATTERN

ERROR, WARN, INFO = "error", "warn", "info"

POWER_NETS = set(POWER_NET_PATTERN)


@dataclass
class Issue:
    rule: str
    severity: str
    message: str
    designator: str = ""
    pin: str = ""
    net: str = ""
    hint: str = ""

    def as_dict(self) -> dict:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "message": self.message,
            "designator": self.designator,
            "pin": self.pin,
            "net": self.net,
            "hint": self.hint,
        }


def _is_power_net(net: str) -> bool:
    if not net:
        return False
    up = net.upper()
    if up in POWER_NETS:
        return True
    # 3V3 / 5V0 / 1V8 这类
    return bool(re.fullmatch(r"\d+V\d*", up))


def _is_ground_net(net: str) -> bool:
    return net.upper() in {"GND", "GNDA", "AGND", "DGND", "PGND", "GNDD"}


# ---------------------------------------------------------------- R1
def r1_chip_power(netlist: Netlist) -> list[Issue]:
    """芯片必须接地、必须上电。

    判据：位号以 U/Q 开头的器件，引脚网络里必须出现接地网络和电源网络。
    这条能抓住「接地被挪走」「电源接错轨」这类最致命也最常见的错。
    """
    issues: list[Issue] = []
    for comp in netlist.components.values():
        if comp.designator[:1].upper() not in ("U", "Q"):
            continue
        nets = {p.net.upper() for p in comp.pins.values() if p.net}
        if not nets:
            continue  # 完全没连线由 R4 负责
        if not any(_is_ground_net(n) for n in nets):
            issues.append(
                Issue(
                    "R1",
                    ERROR,
                    f"{comp.designator}（{comp.value or comp.part}）没有任何引脚接到地",
                    designator=comp.designator,
                    hint="芯片没接地等于没回路，上电必挂。检查 GND 符号是否漏放。",
                )
            )
        if not any(_is_power_net(n) for n in nets):
            issues.append(
                Issue(
                    "R1",
                    ERROR,
                    f"{comp.designator}（{comp.value or comp.part}）没有任何引脚接到电源",
                    designator=comp.designator,
                    hint="检查 VCC/VDD/3V3/5V 是否接到了正确的电源网络。",
                )
            )
    return issues


# ---------------------------------------------------------------- R2
def r2_orphan_net(netlist: Netlist) -> list[Issue]:
    """孤儿网络：只有一只脚的网络。

    除测试点（以 TP 结尾）和天线外，单脚网络一定是没连上。
    """
    issues: list[Issue] = []
    for net, pins in sorted(netlist.nets.items()):
        if len(pins) != 1:
            continue
        if net.upper().endswith(("_TP", "TP")) or "ANT" in net.upper():
            continue
        ref = pins[0]
        issues.append(
            Issue(
                "R2",
                WARN,
                f"网络 {net} 只连了 {ref} 一脚",
                designator=ref.split("-")[0],
                pin=ref.split("-")[-1],
                net=net,
                hint="要么漏连，要么这根线是多余残留。确认后再导出。",
            )
        )
    return issues


# ---------------------------------------------------------------- R3
def r3_unconnected_pin(netlist: Netlist) -> list[Issue]:
    """芯片上有空脚（提示级，不算错）。"""
    issues: list[Issue] = []
    for comp in netlist.components.values():
        if comp.designator[:1].upper() != "U":
            continue
        empty = [p.number for p in comp.pins.values() if not p.net]
        if empty:
            issues.append(
                Issue(
                    "R3",
                    INFO,
                    f"{comp.designator} 有 {len(empty)} 只脚没接：{', '.join(empty[:8])}"
                    + (" …" if len(empty) > 8 else ""),
                    designator=comp.designator,
                    hint="芯片本来就有一堆脚不用，确认这些脚确实不需要接即可。",
                )
            )
    return issues


# ---------------------------------------------------------------- R4
def r4_no_connection(netlist: Netlist) -> list[Issue]:
    """器件一只脚都没接（放上去了但没连线）。"""
    issues: list[Issue] = []
    for comp in netlist.components.values():
        if not comp.pins:
            continue
        if comp.connected_pins:
            continue
        issues.append(
            Issue(
                "R4",
                ERROR,
                f"{comp.designator}（{comp.value or comp.part}）所有引脚都没接网络",
                designator=comp.designator,
                hint="这个器件是摆设吗？删掉，或者把它连上。",
            )
        )
    return issues


# ---------------------------------------------------------------- R5
def r5_i2c_pullup(netlist: Netlist) -> list[Issue]:
    """I2C 总线（SCLx / SDAx）必须有上拉电阻。

    判据：这些网络上必须挂着一个电阻（R 开头），且该电阻另一端接电源。
    I2C 缺上拉是最常见的「画了但不通」。
    """
    issues: list[Issue] = []
    for net, pins in sorted(netlist.nets.items()):
        if not re.fullmatch(r"(SCL|SDA)\d*", net.upper()):
            continue
        resistors = [p for p in pins if p.split("-")[0].upper().startswith("R")]
        if not resistors:
            issues.append(
                Issue(
                    "R5",
                    ERROR,
                    f"I2C 网络 {net} 上没有上拉电阻",
                    net=net,
                    hint="I2C 是开漏总线，没有上拉电阻拉不高，通信必然失败。加 4.7k~10k 到电源。",
                )
            )
            continue
        pulled = False
        for ref in resistors:
            comp = netlist.components.get(ref.split("-")[0])
            if not comp:
                continue
            for pin in comp.pins.values():
                if pin.net and pin.net.upper() != net.upper() and _is_power_net(pin.net):
                    pulled = True
                    break
            if pulled:
                break
        if not pulled:
            issues.append(
                Issue(
                    "R5",
                    ERROR,
                    f"I2C 网络 {net} 上的电阻 {', '.join(r.split('-')[0] for r in resistors)} 另一端没接到电源",
                    net=net,
                    hint="上拉电阻一端接总线、另一端必须接 3V3/5V，接错轨等于没上拉。",
                )
            )
    return issues


ALL_RULES = (r1_chip_power, r2_orphan_net, r3_unconnected_pin, r4_no_connection, r5_i2c_pullup)


def run_all(netlist: Netlist) -> list[Issue]:
    """跑全部规则，按严重级别排序。"""
    order = {ERROR: 0, WARN: 1, INFO: 2}
    issues: list[Issue] = []
    for rule in ALL_RULES:
        issues.extend(rule(netlist))
    issues.sort(key=lambda i: (order.get(i.severity, 9), i.rule, i.designator))
    return issues


def summarize(issues: list[Issue]) -> dict[str, int]:
    out = {ERROR: 0, WARN: 0, INFO: 0}
    for issue in issues:
        out[issue.severity] = out.get(issue.severity, 0) + 1
    return out
