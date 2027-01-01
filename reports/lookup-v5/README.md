# 自助机在哪儿？让模型原样读出字段值

[查红枫驿站的自助机](../../docs/reliability.html#decisions?study=lookup&start=live&pair=both&sample=terms-2-2) · [看一题重试后才通过的例子](../../docs/reliability.html#decisions?study=lookup&start=inject&pair=both&sample=table-11-0) · [192 次逐项明细](runs.csv) · [汇总](summary.json)

原版有两次回答“自助机；B区”，多写了标签、丢了空格。最新版第一次就给出“B 区”。查看两边的模型输入，可以看到程序标出的字段名和原文。回答仍由模型提交，验收时会重读网页。

## 正常起步

先让模型自己决定第一步。四个版本重复相同的 24 题。每行的用量覆盖整组，包括未通过的任务。

| 版本 | 通过 | 首次通过 | 无效动作 | 发图 | 调用 | 总 Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [原版](live-original/runs.jsonl) | 9 | 5 | 25 | 32 | 76 | 70,290 |
| [格式出错后给示例](live-revised/runs.jsonl) | 14 | 5 | 19 | 15 | 63 | 49,237 |
| [先核对字段](live-evidence/runs.jsonl) | 24 | 24 | 0 | 0 | 24 | 13,595 |
| [再核对行位置](live-position/runs.jsonl) | 24 | 24 | 0 | 0 | 24 | 13,595 |

从原版到最新版，总 Token 减少约 80.7%。每个通过的回答都要求条目和字段在页面中唯一，值与可见原文一致。省略单位、写错内部空格、抄邻近值或加上解释都可能未通过。这个标准适用于明确要求只抄原文的问题。

## 先注入一次格式错误

第一步固定提出一个不存在的 `read` 工具。原解析器拒绝后才调用模型。注入步骤消耗一步决策和一次重规划机会，本身不调用模型。表格只统计模型接手后的动作与用量，“首次通过”指模型接手后第一次就答对。不能据此估计模型自然出错的频率。

| 版本 | 通过 | 首次通过 | 额外无效动作 | 发图 | 调用 | 总 Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [原版](original/runs.jsonl) | 8 | 6 | 18 | 40 | 58 | 67,760 |
| [格式出错后给示例](revised/runs.jsonl) | 16 | 16 | 6 | 8 | 40 | 32,448 |
| [先核对字段](evidence/runs.jsonl) | 24 | 23 | 0 | 1 | 26 | 19,578 |
| [再核对行位置](position/runs.jsonl) | 24 | 23 | 0 | 1 | 26 | 19,578 |

其中纸雕体验课的成人材料包是 46 元。最新版仍两次把字段名写进答案，第三次才按要求答“46 元”。[原始记录](position/table-11-0.zip)保留了额外调用和截图。

## 实验边界

- 本机 Chromium 打开拦截的模拟站点。12 张资料卡分别使用列表、表格和术语定义三种结构。每张卡有 3 个字段，问其中 2 个。每题从详情页开始，无须搜索或翻页。问题不会传给网页生成器。
- 使用 Qwen3-VL-4B、普通 JSON、温度 0。每题最多 5 步、80 秒、3 次重规划。核对所有组的浏览器版本、原始文字、控件和首屏图像，行位置版另存通过位置检查的行数。
- 第一项改动来自[时间问题的单步重试实验](../format-retry-v5/README.md)。这批不同领域的问题后来也参与过调试，属于开发回归。每种条件下每题只运行一次，分组先后采集，未控制系统负载。实验不支持对真实网页、任意问法或耗时作同样保证。
- 只给**明确要求某一项原文**、标题匹配、单值可见的简单资料页提供提示。分别核对 DOM 文字、无障碍树和同一行内的位置。分栏、遮挡、错位、缺值或多义时不代填原文。自动模式下可能补图。位置检查的额外价值见[浏览器反例](../../tests/integration/test_field_alignment.py)。本表的 12 张卡都排版正常，因此最后两行表现一致。
- [验收器](../../scripts/lookup_site.py)重新读取标题、字段和内容。[采集脚本](../../scripts/lookup_study.py)保留每一步完整 ZIP。[复核脚本](../../scripts/lookup_review.py)检查各版本、调用账目和汇总。

## 离线复算与另行采集

在源码目录执行第一条即可核对 192 份档案，不连接模型和站点。第二条打印版本指纹。

```bash
.venv/bin/python scripts/lookup_review.py --check reports/lookup-v5
.venv/bin/python -c 'import sys; sys.path.insert(0,"scripts"); from lookup_review import VERSIONS; print(VERSIONS)'
```

重新采集时，在本机启动名为 `qwen3-vl-4b` 的兼容服务。将下面的指纹和端口替换为实际值，输出使用新目录。第一条正常起步，第二条注入错误，各跑 24 题，会实际调用模型。

```bash
.venv/bin/python scripts/lookup_study.py --run .cache/fresh-lookups --source 版本指纹 --port 8181
.venv/bin/python scripts/lookup_study.py --run .cache/rejected-lookups --source 版本指纹 --port 8181 --inject
```
