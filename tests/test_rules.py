"""规则测试：每条规则都要能证明它抓得住错，也要证明它不乱报。

用「故意改坏」的方式造夹具 —— 拿一块正确的板子，一次只改坏一处，
断言报出的是哪条规则、哪个器件、哪只脚。
"""

from __future__ import annotations

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pcbcheck.netlist import Component, Netlist, Pin  # noqa: E402
from pcbcheck.rules import (  # noqa: E402
    ERROR,
    INFO,
    WARN,
    r1_chip_power,
    r2_orphan_net,
    r3_unconnected_pin,
    r4_no_connection,
    r5_i2c_pullup,
    run_all,
    summarize,
)

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "reference_subset.json")


def make_netlist(spec: dict[str, dict[str, str]]) -> Netlist:
    """spec = {"U1": {"1": "3V3", "2": "GND", "3": "SCL1"}, ...}"""
    nl = Netlist()
    for designator, pins in spec.items():
        comp = Component(designator=designator, value="TEST", part="TEST-PART")
        for number, net in pins.items():
            comp.pins[number] = Pin(number=number, name=number, net=net)
            if net:
                nl.nets.setdefault(net, []).append(f"{designator}-{number}")
        nl.components[designator] = comp
    return nl


def good_board() -> dict[str, dict[str, str]]:
    """一块接得没错的最小板子：芯片上电、I2C 有上拉、电阻接地。"""
    return {
        "U1": {"1": "3V3", "2": "GND", "3": "SCL1", "4": "SDA1"},
        "R1": {"1": "3V3", "2": "SCL1"},
        "R2": {"1": "3V3", "2": "SDA1"},
        "C1": {"1": "3V3", "2": "GND"},
    }


class TestBaseline(unittest.TestCase):
    """先证明不误报：接对的板子必须一条错都不报。"""

    def test_good_board_has_no_errors(self):
        issues = run_all(make_netlist(good_board()))
        errors = [i for i in issues if i.severity == ERROR]
        self.assertEqual(errors, [], f"接对的板子误报了：{[i.message for i in errors]}")

    def test_good_board_summary(self):
        issues = run_all(make_netlist(good_board()))
        counts = summarize(issues)
        self.assertEqual(counts[ERROR], 0)
        self.assertEqual(counts[WARN], 0)


class TestR1ChipPower(unittest.TestCase):
    """接地被挪走 / 电源接错轨。"""

    def test_missing_ground_is_error(self):
        board = good_board()
        board["U1"]["2"] = ""  # 把 U1 的地拿掉
        board["C1"]["2"] = ""
        issues = r1_chip_power(make_netlist(board))
        self.assertTrue(any("U1" in i.message and "地" in i.message for i in issues), issues)

    def test_missing_power_is_error(self):
        board = good_board()
        board["U1"]["1"] = ""
        issues = r1_chip_power(make_netlist(board))
        self.assertTrue(any("U1" in i.message and "电源" in i.message for i in issues), issues)

    def test_wrong_rail_still_counts_as_power(self):
        # 接到 5V 而不是 3V3：规则只管「有没有上电」，接错轨由人看报告决定
        board = good_board()
        board["U1"]["1"] = "5V"
        issues = r1_chip_power(make_netlist(board))
        self.assertEqual(issues, [])


class TestR2OrphanNet(unittest.TestCase):
    def test_single_pin_net_warns(self):
        board = good_board()
        board["U1"]["5"] = "ONLY_ONE"  # 只连了一脚
        issues = r2_orphan_net(make_netlist(board))
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].net, "ONLY_ONE")

    def test_test_point_exempt(self):
        board = good_board()
        board["U1"]["5"] = "VDD_TP"
        self.assertEqual(r2_orphan_net(make_netlist(board)), [])


class TestR3UnconnectedPin(unittest.TestCase):
    def test_reports_empty_pins(self):
        board = good_board()
        board["U1"]["9"] = ""
        board["U1"]["10"] = ""
        issues = r3_unconnected_pin(make_netlist(board))
        self.assertEqual(len(issues), 1)
        self.assertIn("9", issues[0].message)
        self.assertIn("10", issues[0].message)


class TestR4NoConnection(unittest.TestCase):
    def test_dangling_component(self):
        board = good_board()
        board["R9"] = {"1": "", "2": ""}
        issues = r4_no_connection(make_netlist(board))
        self.assertTrue(any(i.designator == "R9" for i in issues))


class TestR5I2CPullup(unittest.TestCase):
    def test_missing_pullup_is_error(self):
        board = good_board()
        del board["R1"]  # SCL1 没上拉了
        issues = r5_i2c_pullup(make_netlist(board))
        self.assertTrue(any(i.net == "SCL1" for i in issues), [i.message for i in issues])

    def test_pullup_to_wrong_rail_is_error(self):
        board = good_board()
        board["R1"]["1"] = "SCL1"  # 两端都在总线上，等于没上拉
        issues = r5_i2c_pullup(make_netlist(board))
        self.assertTrue(any(i.net == "SCL1" for i in issues), [i.message for i in issues])

    def test_5v_pullup_ok(self):
        board = good_board()
        board["R1"]["1"] = "5V"
        self.assertEqual(r5_i2c_pullup(make_netlist(board)), [])


@unittest.skipUnless(os.path.exists(FIXTURE), "缺少真实工程切片夹具")
class TestRealBoardSubset(unittest.TestCase):
    """拿官方参考板切出来的一小块真数据跑一遍。"""

    def test_real_subset_clean(self):
        with open(FIXTURE, encoding="utf-8") as fh:
            payload = json.load(fh)
        from pcbcheck.netlist import parse_jlc_netlist

        nl = parse_jlc_netlist(payload, project="reference-subset")
        self.assertGreater(len(nl.components), 0)
        issues = run_all(nl)
        errors = [i for i in issues if i.severity == ERROR]
        self.assertEqual(errors, [], f"真数据上误报：{[i.message for i in errors]}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
