# 直接说明完成条件的完整任务复测

[逐题评分](scores.json) · [轨迹索引](samples.jsonl) · [实验设置](protocol.json) · [源码快照](../versions/v4-direct.zip) · [三行页面上的首步建议](../rows-v4-direct/README.md)

用户要求“若目标书未收录，只回答未收录”时，给出这一状态即可完成任务。程序在确认原文相符后提醒模型核实条件，自行选择动作。模型仍然需要通过独立的结果检查。以下各版使用同一组开发题。

| 说明方式 | 有书通过 | 缺书通过 | 误入其他书目 | 模型调用 | Token |
| --- | ---: | ---: | ---: | ---: | ---: |
| [核对条件和参数](../reveal-v4-answer/README.md) | 6/6 | 6/6 | 0 | 24 | 19,332 |
| [附带 JSON 示例](../reveal-v4-format/README.md) | 6/6 | 6/6 | 0 | 29 | 26,827 |
| 说明回答即可完成 | 6/6 | 6/6 | 0 | 24 | 19,400 |

[有书时三步查到结果](native-3091-425.zip)和[缺书时一步提交答案](absent-3091-425.zip)可以导入工作台回放。另有[较早版本的 24 条换种子结果](../reveal-v4-transfer/README.md)，沿用同一个网站模板，不能视为本轮跨站评测。

核对本轮请运行 `.venv/bin/python scripts/row_guard_study.py --check reports/reveal-v4-direct`。
