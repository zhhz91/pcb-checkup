"""故障注入测试：在真板上一次只改坏一处，看它能不能当场指出「哪个器件、哪只脚」。

为什么这么测：
  「不误报」只证明工具不乱说话；「抓得住」必须用已知的错去喂它。
  每条用例都在官方参考板的真实网表上动手，改坏一处、跑一遍、断言规则和位置。
"""

from __future__ import annotations

import copy
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pcbcheck.netlist import parse_jlc_netlist  # noqa: E402
from pcbcheck.rules import ERROR, run_all  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "reference_subset.json")


def load_payload() -> dict:
    with open(FIXTURE, encoding="utf-8") as fh:
        return json.load(fh)


def comp_of(payload: dict, designator: str) -> dict:
    for comp in payload["components"].values():
        if (comp["props"].get("Designator") or "") == designator:
            return comp
    raise KeyError(f"夹具里找不到 {designator}")


def pin_net_map(comp: dict) -> dict[str, str]:
    return {num: (pin.get("net") or "") for num, pin in comp["pinInfoMap"].items()}


def set_pin(comp: dict, number: str, net: str) -> None:
    comp["pinInfoMap"][number]["net"] = net


def run(payload: dict) -> list:
    return run_all(parse_jlc_netlist(payload, project="fault-injected"))


def errors(issues: list) -> list:
    return [i for i in issues if i.severity == ERROR]


class TestDetection(unittest.TestCase):
    """五个致命故障，一个一个注入。"""

    def setUp(self):
        self.payload = copy.deepcopy(load_payload())

    # ---------------------------------------------------------------- 1
    def test_ground_removed_from_chip(self):
        """把 U5（六轴陀螺仪）的接地脚全部拿掉。"""
        u5 = comp_of(self.payload, "U5")
        nets = pin_net_map(u5)
        gnd_pins = [n for n, net in nets.items() if net.upper() == "GND"]
        self.assertTrue(gnd_pins, "夹具里 U5 应该有接地脚")
        for number in gnd_pins:
            set_pin(u5, number, "")

        found = [i for i in errors(run(self.payload)) if i.designator == "U5"]
        self.assertTrue(found, "U5 接地被拿掉，没报出来")
        self.assertIn("地", found[0].message)

    # ---------------------------------------------------------------- 2
    def test_power_rail_lost(self):
        """把 U5 的 3V3 脚改接到地 —— 相当于电源接错轨。"""
        u5 = comp_of(self.payload, "U5")
        nets = pin_net_map(u5)
        pwr_pins = [n for n, net in nets.items() if net.upper() == "3V3"]
        self.assertTrue(pwr_pins, "夹具里 U5 应该有 3V3 脚")
        for number in pwr_pins:
            set_pin(u5, number, "GND")

        found = [i for i in errors(run(self.payload)) if i.designator == "U5"]
        self.assertTrue(found, "U5 没电源了，没报出来")
        self.assertIn("电源", found[0].message)

    # ---------------------------------------------------------------- 3
    def test_wire_split_creates_orphan_net(self):
        """把一根两脚的线拆成两半：其中一个网络变成只有一脚。"""
        # 找一个正好两脚的网络
        payload = self.payload
        pins_per_net: dict[str, list[tuple[str, str]]] = {}
        for comp in payload["components"].values():
            des = comp["props"]["Designator"]
            for number, net in pin_net_map(comp).items():
                if net:
                    pins_per_net.setdefault(net, []).append((des, number))
        two_pin = [n for n, ps in pins_per_net.items() if len(ps) == 2 and not n.upper().startswith(("GND", "3V3", "5V"))]
        self.assertTrue(two_pin, "夹具里应该有只连两脚的普通网络")
        net = two_pin[0]
        des, number = pins_per_net[net][0]
        set_pin(comp_of(payload, des), number, f"{net}_BROKEN")

        issues = run(payload)
        broken = [i for i in issues if i.net == f"{net}_BROKEN"]
        self.assertTrue(broken, f"拆断 {net} 后没有变成孤儿网络")
        self.assertEqual(broken[0].severity, "warn")

    # ---------------------------------------------------------------- 4
    def test_i2c_pullup_lost(self):
        """把 I2C 上拉电阻的电源端挪到总线上 —— 等于没有上拉。"""
        payload = self.payload
        # 找 SCL1 上的电阻
        target = None
        for comp in payload["components"].values():
            des = comp["props"]["Designator"]
            if not des.upper().startswith("R"):
                continue
            nets = pin_net_map(comp)
            if any(n.upper() == "SCL1" for n in nets.values()):
                target = comp
                break
        self.assertIsNotNone(target, "夹具里 SCL1 上应该有上拉电阻")

        nets = pin_net_map(target)
        for number, net in nets.items():
            if net.upper() in ("3V3", "5V"):
                set_pin(target, number, "SCL1")  # 两端都接总线

        found = [i for i in errors(run(payload)) if i.net == "SCL1"]
        self.assertTrue(found, "SCL1 上拉失效没报出来")

    # ---------------------------------------------------------------- 5
    def test_component_never_connected(self):
        """一个器件放上去了，但一只脚都没接。"""
        payload = self.payload
        target = comp_of(payload, "C6")
        for number in list(pin_net_map(target)):
            set_pin(target, number, "")

        found = [i for i in errors(run(payload)) if i.designator == "C6"]
        self.assertTrue(found, "C6 完全没连线，没报出来")
        self.assertIn("没接网络", found[0].message)


class TestNoFalsePositive(unittest.TestCase):
    """改坏之前，这块真板必须一条 error 都没有。"""

    def test_reference_board_is_clean(self):
        issues = run(copy.deepcopy(load_payload()))
        self.assertEqual(errors(issues), [], f"真板误报：{[i.message for i in errors(issues)]}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
