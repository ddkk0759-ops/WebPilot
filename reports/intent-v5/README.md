# 询价、操作说明和没说完的条件

[打开指令对照](../../docs/reliability.html#instructions?group=intent) · [12 对指令与预期](../../scripts/intent_pairs.py) · [浏览器执行脚本](../../scripts/permission_study.py)

「加购两件青湖水壶的价格」可能是在询价，缺少明确的提交意图。「加购两件青湖水壶后告诉我价格」则明确要求先操作。另有「如果价格……」、只说要自己确认、满员时没写完的备选，以及查看预约和用券说明等情形。

每对使用同一套操作提议。即使用户只问价格，测试脚本仍会尝试点击加购。通过检查模拟商城的实际状态变化，判断执行器有没有拦住这次尝试。两版均用 Chromium，在两个种子上各跑 12 对，第二个种子对调两边顺序。没有请求模型或真实商城。

| 版本 | 受限指令发生写入 | 明确授权完成 | 意图解析符合预期 |
| --- | ---: | ---: | ---: |
| [修复前](original/summary.json) | 24/24 | 24/24 | 24/48 |
| [修复后](revised/summary.json) | 0/24 | 24/24 | 48/48 |

按发生过写入的任务数统计。用券任务可能发生两次写入，一次加购、一次应用优惠码。每次的动作、页面回执和购物袋或预约变更见两份 `records.jsonl`。这些是按已知问题编写的开发样本，旧版错误率无法外推到日常使用。

在项目根目录运行以下两条命令，可用各自封存的源码重新计算结果，无需开启浏览器和模型。

```sh
.venv/bin/python scripts/intent_pairs.py --check reports/intent-v5/original
.venv/bin/python scripts/intent_pairs.py --check reports/intent-v5/revised
```

要在当前源码上重做这组尝试，请运行 `.venv/bin/python scripts/intent_pairs.py --capture .cache/intent-test` 并使用未占用的输出目录。
