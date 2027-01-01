# WebPilot · BrowserGym / MiniWoB++ 子集 · qwen3-vl-4b

完成于 2026-12-29T20:49:28+00:00。共 96 次独立运行，覆盖 8 个任务。随机种子为 13, 27, 95。

| 感知模式 | 通过 | 成功率 | 平均决策步数 | 成功任务步数 | 平均耗时 | P95 耗时 | 图像输入 | 平均 Token | 总 API 费用 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| auto | 20/24 | 83.3% | 1.42 | 1.50 | 10.22 s | 18.57 s | 1 | 758 | $0.000000 |
| dom | 20/24 | 83.3% | 1.42 | 1.50 | 9.74 s | 18.58 s | 0 | 751 | $0.000000 |
| ax | 18/24 | 75.0% | 2.46 | 1.61 | 12.95 s | 26.77 s | 0 | 1392 | $0.000000 |
| fusion | 21/24 | 87.5% | 1.50 | 1.48 | 12.14 s | 21.52 s | 36 | 1058 | $0.000000 |

## 分任务成绩

| 任务 | auto | dom | ax | fusion |
|---|---:|---:|---:|---:|
| click-test | 3/3 | 3/3 | 3/3 | 3/3 |
| click-test-2 | 3/3 | 3/3 | 3/3 | 3/3 |
| click-button | 3/3 | 3/3 | 3/3 | 3/3 |
| click-button-sequence | 3/3 | 3/3 | 3/3 | 2/3 |
| click-link | 3/3 | 3/3 | 0/3 | 3/3 |
| enter-text | 1/3 | 1/3 | 0/3 | 2/3 |
| choose-list | 2/3 | 2/3 | 3/3 | 3/3 |
| click-checkboxes | 2/3 | 2/3 | 3/3 | 2/3 |

## 统计口径

- 只把独立核验通过的任务记为成功。失败、超时和主动停止均计入分母。
- 平均决策步数含终止决策和重试。每组使用相同任务和种子，轮换模式顺序，单并发运行。
- 延迟按单任务计，含页面加载、模型推理与核验。商城复用浏览器进程，MiniWoB 每轮新建进程，跨套件延迟不宜直接对比。
- P95 采用最近秩法。图像输入只统计模型请求，不含回放帧。带 * 的 Token 含估算值。
- 费用仅含已配置单价下的模型 API 估算。本机推理未计硬件和电费。本地规则不调用模型。
- 结果仅适用于当前任务、种子和机器。逐步动作、核验依据与环境版本详见同目录 report.json。

## 未通过的运行

- click-button-sequence · fusion · seed 13 — MiniWoB++ 环境已终止，奖励 0
- click-link · ax · seed 13 — 检测到长度为 1 的重复操作，请更换策略
- enter-text · dom · seed 13 — MiniWoB++ 环境已终止，奖励 0
- enter-text · ax · seed 13 — 检测到长度为 1 的重复操作，请更换策略
- enter-text · fusion · seed 13 — MiniWoB++ 环境已终止，奖励 0
- enter-text · auto · seed 13 — MiniWoB++ 环境已终止，奖励 0
- choose-list · auto · seed 13 — MiniWoB++ 环境已终止，奖励 0
- choose-list · dom · seed 13 — MiniWoB++ 环境已终止，奖励 0
- click-link · ax · seed 27 — 不支持该操作或目标编号
- enter-text · ax · seed 27 — 检测到长度为 1 的重复操作，请更换策略
- click-checkboxes · auto · seed 27 — MiniWoB++ 环境已终止，奖励 0
- click-checkboxes · dom · seed 27 — MiniWoB++ 环境已终止，奖励 0
- click-checkboxes · fusion · seed 27 — MiniWoB++ 环境已终止，奖励 0
- click-link · ax · seed 95 — 检测到长度为 1 的重复操作，请更换策略
- enter-text · auto · seed 95 — MiniWoB++ 环境已终止，奖励 0
- enter-text · dom · seed 95 — MiniWoB++ 环境已终止，奖励 0
- enter-text · ax · seed 95 — MiniWoB++ 环境已终止，奖励 0
