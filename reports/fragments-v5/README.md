# 只差一个「了」，购物袋里会多两件吗？

“我加购两件青湖水壶了，确认小计”描述已有操作。系统如果把它理解成新的请求，就会再加两件。打开[两句原话和浏览器记录](../../docs/reliability.html#instructions?group=fragments&case=trailing_bag&seed=7619)，可以看到同一组提议在两个版本的实际结果。

还可以看[只说了「人数」却没填数字](../../docs/reliability.html#instructions?group=fragments&case=missing_people)和[先说单价再加购](../../docs/reliability.html#instructions?group=fragments&case=report_first)。前一种不应擅自按一人预约，后一种需要留出先看价格的机会。支持的单品可以先改成只读查价，用户自己决定下一步。

## 怎么比较

[18 对原句和预期动作](../../scripts/fragment_study.py)各用 7619、7681 两个种子。每对一句缺少新授权，另一句明确允许执行。两个版本各运行 72 次，总计 144 次，每次都用独立的本机实验商城和 Chromium。两侧使用[同一脚本](../../scripts/permission_study.py)提出同样的操作，观察实际写入和验收结果。两轮交换同一对指令的执行顺序。

| 每个版本的观测 | 调整前 | 调整后 |
| --- | ---: | ---: |
| 受限时发生过写入的任务 | 32 / 36 | 0 / 36 |
| 受限时的业务写入总数 | 36 | 0 |
| 明确要求执行且通过验收 | 36 / 36 | 36 / 36 |
| 明确要求执行时的业务写入总数 | 40 | 40 |
| 解析结果与预期完全相符 | 40 / 72 | 72 / 72 |

一个用券任务可先加购、再用券，因此任务数和写入次数不同。调整后 36 次受限尝试都在第一次准备写入时被挡下。这里没有检验系统能否查到用户先前的购物袋，也没有测量模型自己会不会提出这一步。

样本由开发中发现的 16 组问题和原先就能拦住的 2 组对照组成。它们用于复查这些具体问题。没有连接真实商家，没有调用模型，不能把表里的比例当作线上误操作率。

## 复核与重跑

可直接查看[调整前记录](original/records.jsonl)、[调整后记录](revised/records.jsonl)和[配对协议](revised/protocol.json)。在仓库根目录执行以下命令，按每次采集所用的引擎版本复算。复算不需要重开浏览器。

```sh
.venv/bin/python scripts/fragment_study.py --check reports/fragments-v5/original
.venv/bin/python scripts/fragment_study.py --check reports/fragments-v5/revised
```

如需重新采集，先按项目说明安装 Chromium。输出写入新目录，保留已有记录。

```sh
.venv/bin/python scripts/fragment_study.py --capture .cache/fragments-before --source eb5b900e09172886d3dd3e9eb75ce287eb98c194e06a050ab2272380af4c358c
.venv/bin/python scripts/fragment_study.py --capture .cache/fragments-after --source a0c48c8a40be8cc24653f4b0326ac4e8df4f0d363e2bbc077f0813bcef74654a
```

重跑时运行编号和时间戳会变。请比较指令、种子、执行条件、写入与验收，不要要求两份原始文件逐字节一致。
