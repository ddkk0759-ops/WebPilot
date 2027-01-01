# 作答和停止 · 12 次本机模型复测

[查看两次运行](../../docs/reliability.html#pages?policy=guidance&variant=absent&book=3061-425) · [逐题评分](scores.json) · [配对设置](protocol.json) · [原始记录索引](samples.jsonl)

在[执行前检查](../reveal-v4-guard/README.md)的基础上补充说明，`finish` 用于回答，`stop` 表示放弃。使用相同的初始页面、截图、任务和评测器复测。

6 次有馆藏任务全部通过。6 次缺书任务都先给出无效决策，然后选择 `stop`，理由为“未收录”。它们都没有进入错误书目，也都没有通过。仅解释两种工具的区别没有解决问题。

[下一组实验](../reveal-v4-answer/README.md)改为在满足文字匹配条件时提醒具体作答字段。

离线复核可执行 `.venv/bin/python scripts/row_guard_study.py --check reports/reveal-v4-guidance`。
