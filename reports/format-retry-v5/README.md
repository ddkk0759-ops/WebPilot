# 模型输出了无效动作，下一步能直接答对吗？

[对照同一题的两个回答](../../docs/reliability.html#decisions?study=retry&vary=example&fixed=object_text&sample=directory-v5%2Fgallery-0-open-explicit) · [看一个仍然没通过的例子](../../docs/reliability.html#decisions?study=retry&vary=example&fixed=object_text&sample=directory-v5%2Fservice-0-open-spoken)

木器展厅的页面已经显示 09:25。用原反馈和普通 JSON 重试，纯文字组把 `text` 当成了工具，工具列表里没有它。加上一个不含时间的回答示例后，模型用 `finish` 提交了 09:25。对明泉窗口，模型仍自行加上未停止受理的说法。严格判分没有接受它。

## 这组数能说明什么

同一批 23 题，每次只让本机 Qwen3-VL-4B 提议下一步。12 种配置共 **276 次真实模型调用**。没有执行任何新动作，不把后面再试几次可能答对的情况算进去。每组恰好 23 个问题，未按成功与否筛掉新输出。

| 追加内容 | 输出格式 | 发截图 | 格式有效 | 提交答案 | 按原题通过 | 总 Token |
| --- | --- | :---: | ---: | ---: | ---: | ---: |
| 原反馈 | JSON | 是 | 13 | 11 | 8 | 33,218 |
| 原反馈 | JSON | 否 | 11 | 3 | 1 | 15,701 |
| 原反馈 | Schema | 是 | 20 | 17 | 11 | 33,114 |
| 原反馈 | Schema | 否 | 17 | 5 | 1 | 15,529 |
| 文字提示 | JSON | 是 | 19 | 19 | 13 | 34,299 |
| 文字提示 | JSON | 否 | 11 | 6 | 4 | 17,069 |
| 文字提示 | Schema | 是 | 18 | 16 | 10 | 34,193 |
| 文字提示 | Schema | 否 | 12 | 5 | 2 | 16,845 |
| 附回答示例 | JSON | 是 | 23 | 23 | 19 | 34,668 |
| 附回答示例 | JSON | 否 | 23 | 23 | 18 | 17,177 |
| 附回答示例 | Schema | 是 | 23 | 23 | 18 | 34,608 |
| 附回答示例 | Schema | 否 | 23 | 23 | 18 | 17,108 |

- 格式有效表示模型输出能通过项目里的动作解析器。比如一个点击动作仍可能指向页面上不存在的编号。
- 提交答案表示解析得到 `finish`。按原题通过还需满足原先的时间、字段和回答格式要求。原有规则会拒绝含多余推断的句子，也可能拒绝某些合理的同义表达。
- 普通 JSON 纯文字下，给出示例比原反馈多通过 17 题，未丢失原本通过的 1 题。给出示例且保留 JSON 时，再比较截图，17 题都答对，2 题只有带图时通过，1 题只有纯文字时通过，另 3 题都未通过。这里不能断定图片总是多余。
- [文字提示](../format-feedback-v5/summary.json)和[回答示例](../format-example-v5/summary.json)整段各自不同。后者还要求只写所问的值，不能把差异全算到 JSON 样例上。模型服务按温度 0 请求，没有重复采样估算波动。

## 样本从哪里来

先扫描[地点](../directory-v5/README.md)、[多字段](../transfer-v5/README.md)、[星期表](../timetable-v5/README.md)的 320 份浏览器轨迹。取前一步为无效决策、未发图，下一步在同一详情页自动补图的记录。要求截图、上下文齐全，页内已有目标名称和预期值，页面未截断。只取每条轨迹首次遇到的这种重试机会。37 个候选按原实验和题目编号去重，依照[固定版本顺序](../../scripts/format_retry_study.py)取第一条。得到地点 8 题、多字段 7 题、星期表 8 题。不同题目可能使用同一网页。

每一轮内轮换四个配置，三轮依次运行。保留原任务、页面、历史、预算和固定版本的系统提示。无图组还会去掉截图编号图例。选样和判分需要原题参考值，发给模型的请求没有额外添加正确答案。每份记录都可追查到[原始 ZIP 路径、校验和与步骤](protocol.json)。

11 题参与了回答示例的预试。正式记录又完整运行了 23 题，表格不含预试请求。三轮均属开发阶段诊断，不能外推到新任务、其他模型或完整会话。正式程序仅在特定只读查询中尝试这一提示，没有把所有格式失败统一改成文字重试。

## 离线复算与另行采集

保留 [原反馈](replies.jsonl)、[文字提示](../format-feedback-v5/replies.jsonl)、[回答示例](../format-example-v5/replies.jsonl)的所有正式回复。每行包括采集顺序对应的题目、配置、请求摘要、原始模型输出、停止原因和用量。脚本重建请求，逐条核对请求摘要、回复文件摘要及统计，不能认证模型服务的身份或保证重跑得到相同回复。

在源码目录执行以下命令。第一条只复算本地文件，第二条只列出计划。

```bash
.venv/bin/python scripts/format_example_study.py --check-all reports
.venv/bin/python scripts/format_example_study.py --plan
```

要重新采集，请先在本机启动名为 `qwen3-vl-4b` 的兼容服务。以下三条各调用模型 92 次，输出目录须尚不存在。实际端口可替换。不要将真实工作记录放入这组公开演示样本。

```bash
.venv/bin/python scripts/format_retry_study.py --run .cache/retry-test --port 8181
.venv/bin/python scripts/format_feedback_study.py --run .cache/feedback-test --port 8181
.venv/bin/python scripts/format_example_study.py --run .cache/example-test --port 8181
```
