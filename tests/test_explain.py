"""模型解释层的测试：不需要联网、不需要 Key。

用一个本地假服务器冒充 OpenAI 兼容接口，验证三件事：
1. 有 Key、返回正常 → 能把 JSON 数组对回到具体问题上；
2. 模型返回带 ```json 围栏或者前面加了话 → 仍然能解析；
3. 没 Key、超时、返回乱码 → 一律降级，不抛异常、不影响审查结论。
"""

from __future__ import annotations

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pcbcheck.explain import PROVIDERS, Provider, explain, resolve, template
from pcbcheck.rules import ERROR, INFO, Issue


def make_issues() -> list[Issue]:
    return [
        Issue("R1", ERROR, "U5 没有接地", designator="U5", pin="2", net="GND", hint="把 GND 脚接到地网络"),
        Issue("R5", ERROR, "I2C 缺少上拉", designator="R7", net="SCL1", hint="SCL1/SDA1 各加一只 4.7k 上拉到 3V3"),
        Issue("R3", INFO, "U1 有 19 只脚没接", designator="U1", hint="确认是否真的不用"),
    ]


class StubServer:
    """一个只说一种话的假模型服务。"""

    def __init__(self, reply: str, status: int = 200):
        body = json.dumps({"choices": [{"message": {"content": reply}}]}).encode("utf-8")
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                outer.last_body = json.loads(self.rfile.read(length).decode("utf-8"))
                outer.last_auth = self.headers.get("Authorization", "")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):  # 安静点
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.last_body: dict = {}
        self.last_auth = ""

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"


def register_stub(base_url: str, key_env: str = "STUB_API_KEY") -> None:
    PROVIDERS["stub"] = Provider(base_url, "stub-model", key_env, "假模型")


class TestResolve(unittest.TestCase):
    def test_default_model(self):
        name, prov, model = resolve("deepseek")
        self.assertEqual(name, "deepseek")
        self.assertEqual(model, prov.model)

    def test_model_override(self):
        _, _, model = resolve("deepseek:deepseek-reasoner")
        self.assertEqual(model, "deepseek-reasoner")

    def test_unknown_provider(self):
        with self.assertRaises(ValueError):
            resolve("不存在的厂商")


class TestExplainWithStub(unittest.TestCase):
    def test_maps_json_back_to_issues(self):
        reply = json.dumps(
            [
                {"id": 1, "why": "没接地，上电后 I2C 会随机丢包", "fix": "把 U5 的 GND 脚接到地网络"},
                {"id": 2, "why": "总线悬空，读数全是 0xFF", "fix": "SCL1 和 SDA1 各挂一只 4.7k 到 3V3"},
            ],
            ensure_ascii=False,
        )
        os.environ["STUB_API_KEY"] = "test-key"
        with StubServer(reply) as srv:
            register_stub(srv.base_url)
            out, note = explain(make_issues(), "stub")
            self.assertIn("2/3", note)
            self.assertEqual(len(out), 2)
            self.assertIn("I2C 会随机丢包", out[0])
            self.assertIn("4.7k", out[1])
            self.assertEqual(srv.last_auth, "Bearer test-key")
            sent = srv.last_body
            self.assertEqual(sent["model"], "stub-model")
            self.assertEqual(sent["messages"][0]["role"], "system")

    def test_tolerates_code_fence_and_chatter(self):
        reply = '好的，逐条如下：\n```json\n[{"id":1,"why":"会坏","fix":"这样改"}]\n```\n以上。'
        os.environ["STUB_API_KEY"] = "k"
        with StubServer(reply) as srv:
            register_stub(srv.base_url)
            out, note = explain(make_issues(), "stub")
            self.assertEqual(out[0], "会坏 这样改")
            self.assertIn("1/3", note)

    def test_bad_json_degrades(self):
        os.environ["STUB_API_KEY"] = "k"
        with StubServer("对不起我不会") as srv:
            register_stub(srv.base_url)
            out, note = explain(make_issues(), "stub")
            self.assertEqual(out, {})
            self.assertIn("失败", note)

    def test_http_error_degrades(self):
        os.environ["STUB_API_KEY"] = "k"
        with StubServer("{}", status=500) as srv:
            register_stub(srv.base_url)
            out, note = explain(make_issues(), "stub")
            self.assertEqual(out, {})
            self.assertIn("失败", note)


class TestExplainWithoutKey(unittest.TestCase):
    def test_missing_key_falls_back(self):
        os.environ.pop("STUB_API_KEY", None)
        register_stub("http://127.0.0.1:9/v1")
        out, note = explain(make_issues(), "stub")
        self.assertEqual(out, {})
        self.assertIn("STUB_API_KEY", note)

    def test_no_issues_is_cheap(self):
        out, note = explain([], "stub")
        self.assertEqual(out, {})
        self.assertIn("没有需要解释", note)

    def test_template_mentions_location_and_fix(self):
        text = template(make_issues()[0])
        self.assertIn("U5", text)
        self.assertIn("地网络", text)


class TestReportWithExplanation(unittest.TestCase):
    def test_explanation_shows_up_in_html(self):
        from pcbcheck.netlist import Component, Netlist, Pin
        from pcbcheck.report import render

        netlist = Netlist(
            components={"u5": Component(designator="U5", pins={"1": Pin("1", "VCC", "3V3")})},
            nets={"3V3": ["U5-1"]},
            project="测试工程",
        )
        issues = make_issues()
        htm = render(netlist, issues, explanations={0: "没接地，上电后 I2C 会随机丢包"})
        self.assertIn("class=\"explain\"", htm)
        self.assertIn("上电后 I2C 会随机丢包", htm)
        self.assertIn("U5 没有接地", htm)


if __name__ == "__main__":
    unittest.main()