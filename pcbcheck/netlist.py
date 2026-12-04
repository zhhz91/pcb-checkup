"""从嘉立创EDA专业版读取网表（官方 CLI 通道）。

设计原则：
  1. 唯一数据来源是 `lceda-pro invoke` 调官方 API，不做文件逆向；
  2. 任何一步失败都要抛出可读的错误，不静默返回空数据；
  3. 本模块不依赖图形界面（headless 会话即可）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field

DEFAULT_EXE = r"C:\Users\27965\AppData\Local\Programs\lceda-pro\lceda-pro.exe"

# 常见电源网络名（用于"芯片是否上电"这类判断）
POWER_NET_PATTERN = (
    "3V3", "5V", "3V", "1V8", "2V5", "1V2", "12V", "VCC", "VDD", "VBUS", "VBAT", "AVDD", "DVDD",
)


class CliError(RuntimeError):
    """CLI 调用失败。"""


@dataclass
class Pin:
    number: str
    name: str
    net: str


@dataclass
class Component:
    designator: str
    value: str = ""
    part: str = ""
    footprint: str = ""
    lcsc: str = ""
    part_class: str = ""
    ctype: str = ""
    pins: dict[str, Pin] = field(default_factory=dict)

    @property
    def connected_pins(self) -> list[Pin]:
        return [p for p in self.pins.values() if p.net]


@dataclass
class Netlist:
    components: dict[str, Component] = field(default_factory=dict)
    nets: dict[str, list[str]] = field(default_factory=dict)  # 网络名 -> ["U1-1", ...]
    project: str = ""

    def chip_components(self) -> list[Component]:
        return [c for c in self.components.values() if c.designator[:1].upper() in ("U", "Q", "N")]

    def net_pins(self, net: str) -> list[str]:
        return self.nets.get(net, [])


def _exe() -> str:
    exe = os.environ.get("LCEDA_EXE", DEFAULT_EXE)
    if not os.path.exists(exe):
        raise CliError(
            f"找不到嘉立创EDA专业版：{exe}\n"
            "请安装 4.1.60 以上版本，或用环境变量 LCEDA_EXE 指定 lceda-pro.exe 的路径。"
        )
    return exe


def _run(args: list[str], timeout: int = 300) -> str:
    """跑一次 CLI，返回 stdout（CLI 会先输出一个空行）。"""
    env = os.environ.copy()
    # 关键：本机若带着 ELECTRON_RUN_AS_NODE，exe 会当 node 跑并报 MODULE_NOT_FOUND
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        proc = subprocess.run(
            [_exe(), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:  # pragma: no cover - 依赖真实环境
        raise CliError(f"CLI 超时（{timeout}s）：{' '.join(args)}") from exc
    out = (proc.stdout or "").strip()
    if not out:
        raise CliError(f"CLI 无输出（退出码 {proc.returncode}）：{' '.join(args)}\n{proc.stderr or ''}")
    return out


def _run_json(args: list[str], timeout: int = 300) -> dict:
    raw = _run(args, timeout=timeout)
    # 成功后 CLI 只输出一行 JSON
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    raise CliError(f"CLI 返回的不是 JSON：{raw[:300]}")


def open_project(project_path: str, headless: bool = True, wait_s: int = 120) -> str:
    """打开工程，返回 sessionId。工程已打开时直接复用。"""
    project_path = os.path.abspath(project_path)
    if not os.path.exists(project_path):
        raise CliError(f"工程路径不存在：{project_path}")

    # open 会直接回 sessionId，先用它；拿不到再去会话表里找（只认还活着的）
    opened = _run_json(["open", "--path", project_path] + (["--headless"] if headless else []))
    sid = (opened.get("value") or {}).get("sessionId")
    if sid:
        return sid
    deadline = time.time() + wait_s
    while time.time() < deadline:
        sessions = _run_json(["session", "list"]).get("value") or []
        for s in sessions:
            if s.get("status") != "alive":
                continue
            if s.get("path") and os.path.normcase(os.path.abspath(s["path"])) == os.path.normcase(project_path):
                return s["sessionId"]
        time.sleep(1)
    raise CliError(f"{wait_s}s 内没有等到工程会话：{project_path}")


def invoke(session_id: str, code: str, timeout: int = 300) -> dict:
    """在会话里执行一段代码（函数体，用 return 交出结果）。"""
    resp = _run_json(["invoke", "--session", session_id, "--ext-uuid", "eda", "--code", code], timeout=timeout)
    if not resp.get("ok"):
        raise CliError(f"invoke 失败：{json.dumps(resp.get('error'), ensure_ascii=False)}")
    return resp.get("value")


# 取网表：先激活原理图页（画布 API 的前置条件），再取两种格式
NETLIST_CODE = """
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
if (!pages || pages.length === 0) throw new Error('工程里没有原理图页');
const tabId = await eda.dmt_EditorControl.openDocument(pages[0].uuid);
if (tabId) { try { await eda.dmt_EditorControl.waitForDocumentReady(tabId); } catch (e) {} }
return { jlc: await eda.sch_Netlist.getNetlist(), protel2: await eda.sch_Netlist.getNetlist('Protel2') };
"""


def parse_jlc_netlist(payload: dict, project: str = "") -> Netlist:
    """把 JLCEDA 格式网表解析成 Netlist 模型。"""
    netlist = Netlist(project=project)
    for _cid, comp in (payload.get("components") or {}).items():
        props = comp.get("props") or {}
        designator = (props.get("Designator") or "").strip()
        if not designator:
            continue
        item = Component(
            designator=designator,
            value=props.get("Value") or "",
            part=props.get("Manufacturer Part") or "",
            footprint=props.get("Footprint") or "",
            lcsc=props.get("Supplier Part") or "",
            part_class=props.get("JLCPCB Part Class") or "",
            ctype=props.get("Type") or "",
        )
        for pnum, pin in (comp.get("pinInfoMap") or {}).items():
            net = (pin.get("net") or "").strip()
            item.pins[str(pnum)] = Pin(number=str(pnum), name=pin.get("name") or str(pnum), net=net)
            if net:
                netlist.nets.setdefault(net, []).append(f"{designator}-{pnum}")
        netlist.components[designator] = item
    return netlist


def _wait_pages(session_id: str, timeout_s: int = 90) -> None:
    """等原理图页挂上来。

    无头会话刚 open 时文档还没加载完，页面列表先是 undefined、再是空数组，
    要 10 秒左右才出现第一页。等待必须放在 Python 这边（渲染里的定时器不可靠）。
    """
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        count = invoke(session_id, "const p = await eda.dmt_Schematic.getAllSchematicPagesInfo(); return p ? p.length : 0;")
        if count:
            return
        time.sleep(2)
    raise CliError(f"{timeout_s}s 内没等到原理图页，工程可能没加载成功：请先在编辑器里打开一次该工程。")


def close_session(session_id: str) -> None:
    """关掉会话（无头模式跑完就关，不留后台进程）。"""
    try:
        _run_json(["session", "close", "--session", session_id, "--destroy"], timeout=60)
    except Exception:  # pragma: no cover - 关不掉不影响结果
        pass


def load_netlist(project_path: str, headless: bool = True) -> Netlist:
    """打开工程并取回网表模型。"""
    session_id = open_project(project_path, headless=headless)
    try:
        _wait_pages(session_id)
        value = invoke(session_id, NETLIST_CODE)
    finally:
        if headless:
            close_session(session_id)
    raw = (value or {}).get("jlc") or ""
    if not raw.strip():
        raise CliError(
            "网表为空。常见原因：原理图还没编译过，或工程里没有原理图页。\n"
            "请在编辑器里打开一次原理图再重试。"
        )
    return parse_jlc_netlist(json.loads(raw), project=project_path)


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 手工试跑用
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print("用法：python -m pcbcheck.netlist <工程.eprj3>")
        return 2
    nl = load_netlist(argv[0])
    print(f"器件 {len(nl.components)} 颗，网络 {len(nl.nets)} 个，引脚 {sum(len(c.pins) for c in nl.components.values())} 个")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
