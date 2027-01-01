# 格式示例为何没有采用

[查看第一步](../../docs/reliability.html#pages?study=rows&round=format&scene=book-0-1) · [逐次输入和动作](decisions.jsonl) · [评分](summary.json) · [设置](protocol.json) · [四轮对照](../rows-v4-answer/README.md)

仅在用户指定的状态和页面对应行匹配时，提示模型核对用户条件，并附一段包含工具、目标和答案的 JSON 示例。三行任务的八次不可用情形都没有生成通过校验的首步。八个可用目标全部选对。没有改动输出解析器或放宽评分规则。

在[两行完整任务](../reveal-v4-format/README.md)中，模型有机会再规划。完整任务通过不代表第一次建议有效。
