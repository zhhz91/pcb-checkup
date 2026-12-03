import io
import re

t = io.open("docs/立项文案.md", encoding="utf-8").read()
m = re.search(r"\*\*项目目标简述\*\*.*?```\n(.*?)\n```", t, re.S)
body = m.group(1)
print("字数（含换行）:", len(body))
print("字数（不含空白）:", len(re.sub(r"\s", "", body)))
print("---- 开头 ----")
print(body[:120])
