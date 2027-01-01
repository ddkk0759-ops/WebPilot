# 明确哪些回答本身就能完成任务

[逐条切换目标和轮次](../../docs/reliability.html#pages?study=rows&round=direct&scene=book-0-1&target=unavailable) · [输入与动作](decisions.jsonl) · [评分](summary.json) · [设置](protocol.json) · [四轮对照](../rows-v4-answer/README.md)

当用户指定的条件、应返回的词语和目标行的状态一致时，提醒模型核对该条件，若满足则回答状态即可完成任务。提示对重复、被否定或标明已经解除的状态作保守处理。程序不会直接替模型填入回答。

在八张页面上，不可用时的回答正确数从上一版中文说明的 5/8 提升到 8/8，可用时的入口选择仍是 8/8。原有控件表在这两类任务上分别为 0/8 和 8/8。实验只评估模型首步建议，同一批页面曾用于调试。完整任务请看[两行书目复测](../reveal-v4-direct/README.md)。
