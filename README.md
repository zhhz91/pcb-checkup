# pcbcheck · 网表审图

**给 AI 生成的原理图做网表审查——在打样下单之前，把「接错了」这件事查出来。**

原理图能画出来，不等于接对了。这个工具从嘉立创EDA专业版读出网表，用一组可解释的规则逐条检查，输出一份能点开看的报告：哪颗器件、哪只脚、哪个网络、会导致什么、怎么改。

> 参赛作品 · 嘉立创EDA「AI 驱动硬件开发工具生态热身赛」· AI Agent 赛道
>
> 参赛话题：#嘉立创EDA AI生态热身赛

---

## 它解决什么问题

现在的 AI 已经能把一块板"画完"：放器件、连线、布线、导出制造文件。但画完之后，**没有人检查连接关系本身对不对**。

官方教程的验收清单里，七项检查有六项可以命令化判定，只有一行留给了人：

| 检查项 | 能不能自动判定 |
| --- | --- |
| PCB 设计 DRC 检查 | 能（命令） |
| 叠层配置 | 能（命令） |
| 外形尺寸 | 能（命令） |
| BOM 导出 | 能（命令） |
| 制造文件导出 | 能（命令） |
| 原理图 | 能（命令） |
| **网表** | **只能人工核对** —— 就是这一行 |

pcbcheck 补的就是这一行：把「人工核对网表」变成「跑一条命令」。

## 和「网表对比」有什么不同

专业版首页「更多」里自带一个**网表对比**功能。它比的是**两份网表一不一样**（改版前后有没有变），回答的是「变了没有」。

pcbcheck 查的是**一份网表本身接得对不对**，回答的是「这样接对不对」。前者是 diff，后者是 review。两者不冲突，也不能互相替代。

## 规则

| 规则 | 查什么 | 为什么致命 |
| --- | --- | --- |
| R1 | 芯片必须接地、必须上电 | 没地没回路，上电必挂 |
| R2 | 孤儿网络（只连一只脚） | 漏连，或者多余残留 |
| R3 | 芯片空脚（提示级） | 提示人确认，不算错 |
| R4 | 器件一只脚都没接 | 放上去了没连线 |
| R5 | I2C 总线必须上拉，且上拉到电源 | 缺上拉/接错轨，通信必然失败 |

每条规则都是纯函数：输入网表模型，输出问题列表。不读文件、不连网、不改数据，所以好测。

## 快速开始

```bash
# 需要：嘉立创EDA专业版 4.1.60 以上（实测 4.1.123）、Python 3.10+

# 1) 只跑规则，不联网、不需要任何 Key
python -m pcbcheck "路径/工程.eprj3" --out report.html

# 2) 顺手让大模型把结论翻成人话（任选一家，Key 放环境变量）
set DEEPSEEK_API_KEY=sk-xxxx            # PowerShell: $env:DEEPSEEK_API_KEY="sk-xxxx"
python -m pcbcheck "路径/工程.eprj3" --out report.html --explain deepseek

# 3) 换一家模型跑同一块板，结论必须一样
python -m pcbcheck "路径/工程.eprj3" --out report-zhipu.html --explain zhipu
```

输出：

```
器件 294 颗 / 网络 74 个 / 引脚 717 个
必须改 0 · 需要确认 0 · 提示 3
报告已写出：report.html
```

退出码：`0` 没有必须改的问题，`1` 有必须改的问题，`2` 用法或环境错误。可以直接当 CI 门禁用。

> Windows 上若报 `MODULE_NOT_FOUND`，是本机设了 `ELECTRON_RUN_AS_NODE` 环境变量，工具内部已经处理；命令行手动试的时候记得先 `Remove-Item Env:ELECTRON_RUN_AS_NODE`。

## 一批测试

```bash
python -m unittest discover -s tests -v
```

30 个测试，分三类：

- **不误报**：在官方参考板（四层、294 颗器件、717 只脚）上跑，必须 0 条 error；
- **抓得住**：在真板上一次只改坏一处（拿掉接地、电源接错轨、拆断一根线、上拉失效、器件没连线），断言报出的是哪条规则、哪颗器件、哪只脚；
- **模型层不靠网络**：用一个本地假服务器冒充模型接口，验证三种降级情形——返回带 ```json 围栏能解析、返回乱码退回模板、没 Key 直接跳过。跑测试不需要任何 API Key，也不发真实请求。

## 数据从哪来

只走官方通道，不做文件逆向：

```
lceda-pro open --path 工程.eprj3 --headless     # 打开工程，拿 sessionId
lceda-pro invoke --session <id> --ext-uuid eda --code "..."   # 调官方 API
```

关键坑（都写在 `pcbcheck/netlist.py` 里）：

1. 网表、DRC、图元遍历这些画布接口，**必须先把文档打开并等待就绪**（`openDocument` + `waitForDocumentReady`），否则静默返回空字符串；
2. `sch_Netlist.getNetlist()` 默认返回 JLCEDA JSON，连接关系在 `components[].pinInfoMap[].net` 里，**没有顶层 `nets` 字段**；
3. 传 `'Protel2'` 会得到按网络分组的文本网表，两种格式字段集合不同，不能当同一种数据解析；
4. `session list` 里**已关闭的会话仍然列着**，只按工程路径匹配会挑到死会话（报 `SESSION_CLOSED`）——要判 `status === "alive"`，最好直接用 `open` 返回的 `sessionId`；
5. 无头会话刚 `open` 时**原理图页还没挂上**（先 `undefined` 再空数组，约 10 秒后才出现第一页），所以「等页面」要放在调用方（Python 侧轮询），不要靠渲染里的 `setTimeout` 循环。

## 目录

```
pcbcheck/
  netlist.py    读网表（CLI 调用 + 解析成模型）
  rules.py      检查规则 R1–R5
  explain.py    模型翻译层（多厂商 + 降级模板）
  report.py     HTML / JSON 报告
  __main__.py   命令行入口
tests/
  test_rules.py      每条规则的单元测试
  test_detection.py  真板故障注入
  test_explain.py    模型层降级（假服务器，不联网）
  fixtures/          官方参考板的真实网表（精简）
tools/
  make_fixture.py    从网表生成测试夹具
```

## 模型接入与兼容性

规则引擎本身是确定性的（同样输入永远同样输出），模型只负责最后一段翻译：把「R1 · U5 没有接地」变成一段人话解释——为什么会坏、下单前怎么改。

这也意味着**换模型只改变措辞，不改变结论**。工具的核心能力在代码里，不在提示词里——不是「支持 OpenAI 协议所以理论上兼容」，而是同一组测试在便宜的模型上跑出同一份判断。

已内置的厂商（都是 OpenAI 兼容协议，加一家 = 在 `PROVIDERS` 里加一行）：

| 厂商 | 环境变量 | 默认模型 |
| --- | --- | --- |
| deepseek | `DEEPSEEK_API_KEY` | deepseek-flash |
| zhipu | `ZHIPU_API_KEY` | glm-4-flash |
| qwen | `DASHSCOPE_API_KEY` | qwen-plus |
| openai | `OPENAI_API_KEY` | gpt-4o-mini |
| ollama（本地） | 不需要 Key | qwen2.5:7b |

按赛事要求，每家厂商用**同一作品版本、同一组测试样例**验证，只统计实测通过的厂商：

| 厂商 | 模型名称与版本 | 运行命令 | 测试样例 | 预期结果 | 状态 |
| --- | --- | --- | --- | --- | --- |
| 深度求索 | deepseek-flash（2026-12-04，官方 `https://api.deepseek.com` OpenAI 兼容接口） | `python -m pcbcheck 工程.eprj3 --explain deepseek:deepseek-flash --out report.html --json report.json` | 官方四层板参考工程 `prompt-badge-4layer.eprj3`（294 器件 / 74 网络 / 717 引脚） | 结论与不接模型时逐条一致（必须改 0 / 需确认 0 / 提示 3），3 条提示各给出一段「后果 + 改法」的中文解释 | ✅ 已通过（2026-12-04） |

当前登记：**1 家**（深度求索）。上表只填实测通过的记录，不预先填写未跑通的厂商。

## 状态

- [x] CLI 通道打通（4.1.123 实测）
- [x] 网表读取与模型化
- [x] 规则 R1–R5
- [x] HTML / JSON 报告
- [x] 30 个测试（含 5 个真板故障注入、10 个模型层降级）
- [x] 模型翻译层（5 家厂商已接通，未跑通不登记）
- [x] 第一家模型实测通过并登记（深度求索 deepseek-flash，2026-12-04）
- [ ] 一键定位：报告里点一下就跳到编辑器里那颗器件
- [ ] 批量扫描：一次跑一整个目录的工程
