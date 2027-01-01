# 读表时，为什么先点了一个不存在的按钮？

[研究目录](README.md) · [在线换行实验](https://ddkk0759-ops.github.io/WebPilot/field.html) · [模型对照的题目与规则](../../reports/grid-v6/protocol.md)

在第一页寄存柜分配表上，用户只想知道陶瓷馆的雨伞柜编号。浏览器已经取得整张表，控件数量为零。原版模型先尝试点击 8，重新观察后又两次尝试点击 2。执行器拦住了三次无效请求。这一题没有改变页面状态，但用掉 3 次决策、1 张截图和 3,205 个 Token。

8 恰好出现在通用提示的点击示例里。这条轨迹只能用来提出假设。提示改动还会改变工具说明、回答格式与输入长度，做整套提示的对照后仍不能把变化全部归因于那个数字。

## 把问题拆到可观察的步骤

| 现场现象 | 相关研究或工程经验 | WebPilot 的做法 |
| --- | --- | --- |
| 明明没有按钮，模型仍尝试点击 | ACL 2026 的 [ToolScope](https://aclanthology.org/2026.acl-long.1573/) 对工具做合并和按需筛选。[SABEval](https://aclanthology.org/2026.acl-long.1473/) 的作者研究了参数形式可匹配、工具功能却不相关时的误调用。 | 仅在控件列表为空、表头与正文相符、页面没有滚动或弹窗等条件下，切换成固定的读表提示。保留工具校验。分别统计首步点击和所有点击提议。 |
| 找到正确数字，却串了行或列 | ACL 2026 的 [Piece of Table](https://aclanthology.org/2026.acl-long.1460/) 研究把二维表格转为一维输入时的干扰，并用分块选择相关子表。 | 给同一页出两题，只替换目标实体。两题互为干扰项。分别计单题通过数、两题都通过的页面数。 |
| 别人的错误很容易纠正，自己却频繁重犯 | ICML 2026 的 [GUI-RobustEval](https://proceedings.mlr.press/v306/bu26b.html) 用 1,216 个可执行样例考察从错误中恢复。[VeriGUI](https://aclanthology.org/2026.acl-long.1335/) 在安卓操作中研究如何验证动作结果并纠错。 | 保留从空历史自然启动的完整数据。另起一轮先提供配对行的错值。注入不向模型发请求，在两组中给模型同样的决策预算。 |
| 最终状态看起来正确，却有误判或多余尝试 | [ICML 2026 的可靠性研究](https://proceedings.mlr.press/v306/rabanser26a.html) 把一致性、鲁棒性、可预测性和安全性分开。[Anthropic 的评测文章](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) 区分记录与环境中的实际结果。[Browserbase](https://www.browserbase.com/blog/building-verifiers-for-computer-use-agents) 也强调单独评估核验器。 | 运行时按页面行列复核，归档另由题目原始坐标计算答案。即使运行状态显示成功，若与标准值不同也单列为误接受。 |

## 从点击错误到行列错误

在同样的 24 道开发题中，切换提示消除了 70 次无效点击提议，最终通过 19 题，首步直接答对 6 题。继续检查具体轨迹，同一行的水杯柜编号被误作雨伞柜编号，另有两次诊断发现模型把名称写进只接受数字或空值的目标栏。

据此在[上下文构造](../../src/webpilot/agent/context.py)中加入一个可跳过的步骤。先从布局得到行列数，再对照无障碍树中的单元格和每一行可见文字。只有用户问题明确匹配一行和一列，且原文与附加行都能完整保留时才补充整行键值，并说明回答时目标栏应留空。每行仍有多个相近的候选值。两种改动一起进入下一版，无法从这次对照中拆分各自收益。

最终选版记录在[留出推理前的提交](https://github.com/ddkk0759-ops/WebPilot/commit/8bdab65)。[模型实验档案](../../reports/grid-v6/README.md)保留开发题成绩、换题后的结果和复算方法。[逐题演示](https://ddkk0759-ops.github.io/WebPilot/grid.html)可切换两种起点，并对照首轮输入中的实际差异。

## 该在多大范围内改提示

[Cursor 的工程总结](https://cursor.com/blog/continually-improving-agent-harness) 把工具错误分类，结合任务质量、消耗和调用次数来评估改动。[Browser Use 的实践](https://browser-use.com/posts/bitter-lesson-browser-agents) 则指出，预先规定的页面表示不一定覆盖后来遇到的网站。两者对这里的启发是给策略设计清楚的退出条件。

在 WebPilot 中，只要重新观察时出现真正的按钮、第二个标签页、滚动区域或不完整的页面，就应恢复完整工具说明。系统消息只在程序内的固定文本之间选择。网页中的表头、用户输入和历史回答都不能写进系统指令。核验所用的字段条件也不进入模型提示。可检查[消息构造](../../src/webpilot/agent/model.py)、[条件边界测试](../../tests/unit/test_table_prompt.py)和[模型接口测试](../../tests/integration/test_grid_study.py)。

这里借鉴的是问题拆解与评测方法。没有训练或发布新的模型，也没有复现以上论文的整套算法或使用其成绩作为项目结果。实验中的实体、数据和 HTML 均为项目内生成，模型只访问断网浏览器所见的页面。真实页面可能有合并表头、虚拟滚动、遮挡或动态加载，需另做验证。
