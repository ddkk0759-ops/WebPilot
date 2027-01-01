# 格式示例的完整任务复测

[逐题评分](scores.json) · [轨迹索引](samples.jsonl) · [实验设置](protocol.json) · [源码快照](../versions/v4-format.zip)

在 6 个原生入口和 6 个缺书任务中，12 个都完成，调用 29 次，消耗 26,827 Token。相同任务的[前一版](../reveal-v4-answer/README.md)使用了 24 次调用和 19,332 Token。缺书时没有进入错误书目。

这些任务只有两行，允许重规划。模型在[三行的单次提议实验](../rows-v4-format/README.md)中出现了 8 次无效输出，因此未采用这版提示。该实验改变的是提示内容，输出方式仍为 JSON 对象，和[单独比较 JSON Schema 的实验](../decision-v4/README.md)不同。
