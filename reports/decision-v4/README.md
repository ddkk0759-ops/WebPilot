# 输出格式与只读导航 · 48 次模型运行

[逐步比较](../../docs/reliability.html#decisions?contrast=AC&task=tracking&seed=1249)　·　[逐次用量与结果](runs.csv)　·　[原始轨迹](records.jsonl)　·　[汇总](summary.json)　·　[实验设置](protocol.json)

**JSON Schema 组没有出现无效决策，仍有一次任务超时。** 普通 JSON 组有 7 次无效决策，涉及 7 个任务。程序最终能纠正这些错误。另有 2 次任务超时和 1 次金额未核实。观察到的严格通过数相差 2 次，不足以说明增益由输出格式造成。

## 运行方式

用 [befe0a176be2](../versions/v4-consent.zip) 版 WebPilot 和本机 Qwen3-VL-4B 在 Chromium 内跑最低价背包、橙色帐篷和订单物流。每个任务配 1237、1249、1259、1277 四个种子。每个任务和种子都跑四种配置。模型温度为 0，使用自动感知，最多 16 步、180 秒。保留相同的系统提示和本地动作检查，改变服务端输出约束或导航开关。物流任务不加购，也没有适用的购物袋导航捷径。

运行按 ABDC、BCAD、CDBA、DACB 四个次序轮换。对每种任务，同一配置在第一至第四位各出现一次。每一对不同配置按前后顺序相邻一次。位置平衡不能消除机器负载和模型缓存影响。

| 配置 | 严格通过 | 超时 | 无效决策 | 模型调用 | 复用导航 | 总 Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A · JSON 对象 | 11/12 | 1 | 5 | 74 | 0 | 77,461 |
| B · JSON 对象和导航复用 | 10/12 | 1 | 2 | 64 | 8 | 64,797 |
| C · JSON Schema | 11/12 | 1 | 0 | 63 | 0 | 59,638 |
| D · JSON Schema 和导航复用 | 12/12 | 0 | 0 | 58 | 8 | 54,416 |

七次无效决策中，三次有重复字段，三次未给出能通过动作检查的参数，一次未通过工具字段检查。它们不能和页面拦截、超时、回答未通过核验混为同一类。三次超时都缺少最终写入核验，保留当时已发生的调用，不推断实际副作用。

## 同一件事做完要多少调用

只取比较的两边都严格通过的配对，排除少执行几步带来的表面节省。不同对照涉及的任务并不完全相同，下面是补充分析。

| 只改一个设置 | 两边都通过 | 调用总数 | Token 总数 |
| --- | ---: | ---: | ---: |
| [A → C，改变格式](../../docs/reliability.html#decisions?contrast=AC) | 10 对 | 63 → 53 | 65,870 → 49,659 |
| [B → D，改变格式](../../docs/reliability.html#decisions?contrast=BD) | 10 对 | 55 → 48 | 56,422 → 45,844 |
| [A → B，复用导航](../../docs/reliability.html#decisions?contrast=AB) | 9 对 | 57 → 50 | 59,412 → 50,971 |
| [C → D，复用导航](../../docs/reliability.html#decisions?contrast=CD) | 11 对 | 59 → 52 | 56,013 → 48,848 |

## 四个未通过的任务

- A 组橙色帐篷，种子 1237。发起 3 次模型调用，记录 2 个完整步骤，180 秒超时。[展开步骤](../../docs/reliability.html#decisions?contrast=AC&task=color&seed=1237)
- B 组订单物流，种子 1237。任务超时。[与 D 组对照](../../docs/reliability.html#decisions?contrast=BD&task=tracking&seed=1237)
- C 组背包，种子 1249。任务超时。[与 A 组对照](../../docs/reliability.html#decisions?contrast=AC&task=backpack&seed=1249)
- B 组背包，种子 1277。购物袋、动作顺序和写入均正确，模型答“砾石徒步包；¥738”。没有写明金额对应的小计，评分器按未核实处理。[同一条指令的对照](../../docs/reliability.html#decisions?contrast=BD&task=backpack&seed=1277)

后续没有放宽验收。先试了只提醒写小计，模型漏答商品名，重规划一次后通过。再提醒保留用户要求的商品名称，复测 6 步、5 次调用、1 次加购、0 次重规划，第 5 步复用导航，第 6 步同时回答商品名和小计。[打开第二次复测](../../docs/examples/subtotal-v4.html) · [原始 ZIP](../../docs/examples/subtotal-v4.zip)。这两次开发复测都不在 48 次计数内。

## 离线复核

在项目根目录执行 `.venv/bin/python scripts/decision_study.py --check reports/decision-v4`。检查配置、代码、系统提示、动作、调用和顺序，重新生成配对差值并逐字节核对表格。`.venv/bin/python scripts/check_reliability.py` 会另外检查独立回放与实验页。重新采集时应使用单独的新目录。

中断时可在原环境用 `--resume` 补做后续任务。若只想检查未完成的进度，另复制 `protocol.json` 和 `records.jsonl` 到空目录，再用 [decision_checkpoint.py](../../scripts/decision_checkpoint.py) 的 `--create` 和 `--check` 查看。至少要跑完一整个种子。只计算已配齐的四种配置，未配齐的记录仍参与文件完整性检查。正式发布使用了完整的 48 条记录。
