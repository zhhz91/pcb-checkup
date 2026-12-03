"""从官方参考板的真实网表里抽出一份精简夹具（保留全部器件与连接，只去掉长文本属性）。

产物：tests/fixtures/reference_subset.json
"""

import io
import json
import os

SRC = r"C:\DSH\dsh\_ref\netlist_jlc.json"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "tests", "fixtures", "reference_subset.json")

d = json.loads(io.open(SRC, encoding="utf-8").read())
comps = {}
for cid, c in d["components"].items():
    props = c.get("props") or {}
    des = (props.get("Designator") or "").strip()
    if not des:
        continue
    pins = {}
    for pnum, pin in (c.get("pinInfoMap") or {}).items():
        pins[str(pnum)] = {"name": pin.get("name") or str(pnum), "number": str(pnum), "net": (pin.get("net") or "").strip()}
    comps[cid] = {
        "props": {
            "Designator": des,
            "Value": props.get("Value") or "",
            "Manufacturer Part": props.get("Manufacturer Part") or "",
            "Supplier Part": props.get("Supplier Part") or "",
            "Type": props.get("Type") or "",
            "JLCPCB Part Class": props.get("JLCPCB Part Class") or "",
        },
        "pinInfoMap": pins,
    }

os.makedirs(os.path.dirname(OUT), exist_ok=True)
io.open(OUT, "w", encoding="utf-8", newline="\n").write(
    json.dumps({"version": d.get("version"), "components": comps}, ensure_ascii=False, separators=(",", ":"))
)
print("器件", len(comps), "→", OUT, os.path.getsize(OUT), "bytes")
