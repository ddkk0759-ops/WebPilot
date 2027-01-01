# WebPilot 实验档案

| 想复核的问题 | 记录与评测方法 |
| --- | --- |
| V11 · 标题已点过，真的看到了链接吗？ | [24 对新案例的模型结果](panels-v11/README.md) · [预登记方案](panels-v11/protocol.md) · [研究笔记](../output/research-2026/panel-navigation.md) |
| V10 · 已知筛选条件时，还要调用模型吗？ | [432 次本机查询与 96 次补问](table-v10/README.md) · [可下载的班车表](../examples/shuttle.csv) |
| V9 · 工种不同，为什么会抄到相邻行？ | [24 张表的模型对照](multikey-v9/README.md) · [研究笔记](../output/research-2026/conditional-lookup.md) |
| V8 · 提交前表单变了怎么办？ | [三版对照和原始事件](changes-v8/README.md) · [单步与后续计分](changes-v8/protocol.md) · [研究笔记](../output/research-2026/form-changes.md) |
| V7 · 填对两个框后为什么还会失败？ | [两项 MiniWoB++ 任务](forms-v7/README.md) · [预登记方案](forms-v7/protocol.md) · [复查第 4 步](https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/202/2/labels/4) |
| V6 · 没有控件时，模型能找对行列吗？ | [同页换行的真实模型对照](grid-v6/README.md) · [预先固定的计分规则](grid-v6/protocol.md) · [逐题演示](https://ddkk0759-ops.github.io/WebPilot/grid.html) |
| V6 · 页面上出现了答案，为什么仍会答错？ | [按行列核验的 72 个固定回答](field-v6/README.md) · [亲手交换两行](https://ddkk0759-ops.github.io/WebPilot/field.html) |
| V6 · 两个条件同时满足了吗？ | [多条件核验的 112 个案例](matching-v6/README.md) · [补充乘车方向](https://ddkk0759-ops.github.io/WebPilot/field.html#repeat) |
| V5 · 计划、用量和新页面 | [回执整理](../docs/comparisons/receipts.md) · [句尾和缺失条件](fragments-v5/README.md) · [地点迁移](transfer-v5/README.md) · [单项原文](lookup-v5/README.md) |
| V4 · 任务中途出了意外 | [写入、权限、记忆与成本](../docs/reliability.md) · [交互实验](https://ddkk0759-ops.github.io/WebPilot/reliability.html) |

同一题在不同版本或不同条件下会运行多次。各报告分别列出真实模型调用、规则执行或预设回答的范围，请按每项实验的分母理解结果。

## V1 至 V3

[交互报告](../docs/report.html)　·　[实验方法与结论](../docs/experiments.md)　·　[逐对差值](../docs/comparisons/paired.csv)　·　[跨页记忆](memory/README.md)　·　[故障恢复](recovery/README.md)

下列 7 份历史报告共有 624 个互不重复的运行编号。其中模型策略 432 次，规则策略 192 次。记录了 1,952 次模型调用和 2,190,611 个输入与输出 Token。额外的演示、试运行、参考回执、故障注入和记忆实验均不在这些数字内。不同任务集的成功率分开报告。

## 全部运行

每个目录的报告保留了所有感知方式。下表的通过数和均值仅取自动切换组，包含失败任务。点击报告名查看其他模式，点击轨迹文件查看逐步反馈。

| 报告 | 版本 | 种子 | 运行总数 | 自动通过 | 平均步数 | 平均秒数 | 平均 Token | 明细 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| [lab-model](lab-model/README.md) | V1 | 13、27、95 | 96 | 20/24 | 6.46 | 37.41 | 6,590.0 | [CSV](lab-model/runs.csv) · [轨迹](lab-model/trials.jsonl) |
| [lab-optimized](lab-optimized/README.md) | V2 | 13、27、95 | 96 | 24/24 | 6.42 | 37.92 | 6,410.1 | [CSV](lab-optimized/runs.csv) · [轨迹](lab-optimized/trials.jsonl) |
| [miniwob-model](miniwob-model/README.md) | V1 | 13、27、95 | 96 | 20/24 | 1.42 | 10.22 | 757.8 | [CSV](miniwob-model/runs.csv) · [轨迹](miniwob-model/trials.jsonl) |
| [miniwob-optimized](miniwob-optimized/README.md) | V2 | 13、27、95 | 96 | 24/24 | 1.58 | 9.62 | 881.0 | [CSV](miniwob-optimized/runs.csv) · [轨迹](miniwob-optimized/trials.jsonl) |
| [lab-local](lab-local/README.md) | V1 | 13、27、95 | 96 | 24/24 | 6.08 | 1.49 | 0.0 | [CSV](lab-local/runs.csv) · [轨迹](lab-local/trials.jsonl) |
| [miniwob-local](miniwob-local/README.md) | V1 | 13、27、95 | 96 | 24/24 | 1.54 | 3.29 | 0.0 | [CSV](miniwob-local/runs.csv) · [轨迹](miniwob-local/trials.jsonl) |
| [lab-holdout](lab-holdout/README.md) | V3 | 19、53、81 | 48 | 24/24 | 6.50 | 35.49 | 6,523.4 | [CSV](lab-holdout/runs.csv) · [轨迹](lab-holdout/trials.jsonl) |

## 商城回答复查

[交互对照](../docs/verification.html)可以逐条查看回答的文字变化、预期判定和各版结果。

用规则策略在全新 Chromium 会话中重新完成相同种子的任务，记录最终可见文本、路径、访问记录和商城状态。固定这些已成功的参考状态，只替换回答。每个版本的核验器都收到相同的回答和回执。MiniWoB++ 用环境奖励验收，没有加入这项复查。

正例和反例由开发者编写，用于回归测试。每个模板只在第一个种子上计一次。反例涉及金额、否定、矛盾表述、场次、人数、颜色、净重、订单号等。这组题用于修订规则，不能估计真实误判率。

| 核验器与明细 | 评测核心指纹 | 正例接受 | 反例误放行 | 已通过的历史回答仍被接受 |
| --- | --- | ---: | ---: | ---: |
| [V1](verification/v1.json) | `fa762e650cdb` | 11/14 | 30/39 | 295/295 |
| [V2](verification/v2.json) | `78251ad74b5b` | 11/14 | 28/39 | 295/295 |
| [V3](verification/v3.json) | `ecf0039c3496` | 14/14 | 0/39 | 295/295 |

历史回答来自上表全部商城报告中当时独立验收通过的记录。复查只能说明回答与参考状态是否相符。当时有没有实际操作、为何终止，仍以原始轨迹和当时的验收为准。这里不更改任何正式成绩。核验器支持有限的中文表达，可能拒绝正确的改写或遗漏未覆盖的矛盾。

参考回执见 [reference.jsonl](verification/reference.jsonl)、[fresh.jsonl](verification/fresh.jsonl)。

## 离线校验

在项目根目录运行 `.venv/bin/python scripts/check_evidence.py`。脚本会对照报告、CSV、JSONL 和离线 HTML，核对每版评测核心的源码指纹，再重做表中的回答复查。需要 Python 项目依赖和 Git，不调用模型或启动浏览器。校验检查的是本地文件的一致性，无法独立证明文件的来源。
