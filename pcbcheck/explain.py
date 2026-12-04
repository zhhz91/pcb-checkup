"""把规则命中的结论翻译成人话——多模型兼容层。

设计要点（也是这个项目对「换模型就玩不转」的回答）：

1. **判断和翻译分开**。R1–R5 是确定性代码，同一块板谁来跑都是同一份结论；
   模型只负责把「R1 U5 没接地」翻成「上电后 I2C 会随机丢包，把它的 GND 脚拉到地平面」。
   所以换模型只改变措辞，不改变结论。
2. **一家一个配置，不写死**。所有厂商都走 OpenAI 兼容的 /chat/completions，
   差别只有 base_url、model 名和 API Key 的环境变量名。
3. **永远能降级**。没 Key、超时、返回不是 JSON——一律退回内置模板，
   审查照常出结果，不会因为模型挂了就检查不了。

只用标准库（urllib），不引入任何依赖。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

from .rules import Issue


@dataclass(frozen=True)
class Provider:
    base_url: str
    model: str
    key_env: str  # 空字符串表示本地服务，不需要 Key
    label: str


# 加一家新厂商 = 在这张表里加一行（都是 OpenAI 兼容协议）
PROVIDERS: dict[str, Provider] = {
    "deepseek": Provider("https://api.deepseek.com/v1", "deepseek-flash", "DEEPSEEK_API_KEY", "深度求索"),
    "zhipu": Provider("https://open.bigmodel.cn/api/paas/v4", "glm-4-flash", "ZHIPU_API_KEY", "智谱"),
    "qwen": Provider("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", "DASHSCOPE_API_KEY", "通义千问"),
    "openai": Provider("https://api.openai.com/v1", "gpt-4o-mini", "OPENAI_API_KEY", "OpenAI"),
    "ollama": Provider("http://127.0.0.1:11434/v1", "qwen2.5:7b", "", "本地 Ollama"),
}

SYSTEM_PROMPT = (
    "你是硬件工程师，正在帮人在打样下单前审原理图。"
    "我会给你一组自动检查出来的网表问题，每条有编号、规则、器件、引脚和网络。"
    "对每一条，用中文写两句话：第一句说后果（板子做回来会怎样坏，具体到现象），"
    "第二句说改法（改哪只脚、接到哪、要不要加什么）。"
    "不要客套、不要复述题目、不要编号以外的解释。"
    '只输出一个 JSON 数组，格式：[{"id":1,"why":"...","fix":"..."}]'
)


def resolve(spec: str) -> tuple[str, Provider, str]:
    """把命令行传进来的 'deepseek' 或 'deepseek:deepseek-reasoner' 解析成配置。"""
    name, _, model = spec.partition(":")
    name = name.strip().lower()
    if name not in PROVIDERS:
        raise ValueError(f"不认识的模型厂商：{name}（可选：{', '.join(PROVIDERS)}）")
    prov = PROVIDERS[name]
    return name, prov, (model.strip() or prov.model)


def _payload(issues: list[Issue]) -> str:
    rows = []
    for idx, i in enumerate(issues, start=1):
        rows.append(
            {
                "id": idx,
                "rule": i.rule,
                "severity": i.severity,
                "designator": i.designator,
                "pin": i.pin,
                "net": i.net,
                "message": i.message,
            }
        )
    return json.dumps(rows, ensure_ascii=False, indent=1)


def _post(base_url: str, key: str, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 只连配置里的地址
        return json.loads(resp.read().decode("utf-8"))


def _extract_array(text: str) -> list[dict]:
    """模型有时会包一层 ```json 或者在前面加一句话，这里只取第一个 JSON 数组。"""
    start = text.find("[")
    end = text.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("返回内容里没有 JSON 数组")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, list):
        raise ValueError("返回的不是数组")
    return [d for d in data if isinstance(d, dict)]


def template(i: Issue) -> str:
    """没有模型时的兜底文案：只说结论和通用改法，不编造后果。"""
    where = f"{i.designator}" + (f" 第 {i.pin} 脚" if i.pin else "")
    return f"{i.message}\n改法：{i.hint}（位置：{where}）"


def explain(
    issues: list[Issue],
    spec: str,
    timeout: float = 60.0,
    batch: int = 20,
) -> tuple[dict[int, str], str]:
    """返回 ({issues 下标: 解释}, 说明信息)。失败时全部退回模板，不抛异常。"""
    if not issues:
        return {}, "没有需要解释的问题"
    name, prov, model = resolve(spec)
    key = os.environ.get(prov.key_env, "").strip() if prov.key_env else ""
    if prov.key_env and not key:
        return {}, f"{prov.label} 缺少环境变量 {prov.key_env}，已退回内置模板"

    out: dict[int, str] = {}
    for offset in range(0, len(issues), batch):
        chunk = issues[offset : offset + batch]
        body = {
            "model": model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": _payload(chunk)},
            ],
        }
        try:
            resp = _post(prov.base_url, key, body, timeout)
            text = resp["choices"][0]["message"]["content"]
            for item in _extract_array(text):
                idx = int(item.get("id", 0)) - 1
                if 0 <= idx < len(chunk):
                    why = str(item.get("why", "")).strip()
                    fix = str(item.get("fix", "")).strip()
                    if why or fix:
                        out[offset + idx] = " ".join(x for x in (why, fix) if x)
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError, json.JSONDecodeError) as exc:
            return out, f"{prov.label}/{model} 调用失败（{type(exc).__name__}: {exc}），未覆盖的部分用内置模板"

    covered = len(out)
    return out, f"{prov.label}/{model} 已解释 {covered}/{len(issues)} 条"