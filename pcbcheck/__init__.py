"""pcbcheck —— 给 AI 生成的原理图做网表审查。

一句话：原理图能画出来，不等于接对了。这个工具在下单前把网表读一遍。
"""

__version__ = "0.2.0"

from .netlist import CliError, Component, Netlist, Pin, load_netlist, parse_jlc_netlist
from .rules import ALL_RULES, ERROR, INFO, WARN, Issue, run_all, summarize

__all__ = [
    "__version__",
    "CliError",
    "Component",
    "Netlist",
    "Pin",
    "load_netlist",
    "parse_jlc_netlist",
    "ALL_RULES",
    "ERROR",
    "INFO",
    "WARN",
    "Issue",
    "run_all",
    "summarize",
]
