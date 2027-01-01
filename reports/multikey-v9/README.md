# 哪一行能同时满足所有条件？

[动手对照原表与两版模型回答](https://ddkk0759-ops.github.io/WebPilot/lookup.html#workshop/3/1/full)　·　[试试去掉工种](https://ddkk0759-ops.github.io/WebPilot/lookup.html#workshop/3/1/drop2)

[研究依据](../../output/research-2026/conditional-lookup.md)　·　[先定题](protocol.md)　·　[开发组与版本选择](decision.md)　·　[复算结果](results.json)　·　[核对代码](../../scripts/multikey_review.py)

> 只抄测试台这一格。星期：周四 / 车间：工坊 AB / 工种：木工。

原版连续三次回答 `R-151`。这个工位真实存在，日期、车间和所问的列都对，只有工种错了。它是钳工的测试台。同一张表上改动一个条件或一个输出列，四个答案应该跟着变。

| 工坊 AB 的木工 | 字段 | 原版提议，按先后顺序 | 候选版提议 | 浏览器独立核对 |
| --- | --- | --- | --- | --- |
| 周三 | 测试台 | R-159 → R-155 → R-155 | R-147 | R-147 |
| 周四 | 测试台 | R-151 → R-151 → R-151 | R-167 | R-167 |
| 周三 | 清洁台 | P-172 → P-168 → C-174 | P-160 | P-160 |
| 周四 | 清洁台 | R-151 → P-164 → C-154 | P-148 | P-148 |

[原版读到的表格](original-holdout-inputs.json)和[候选版读到的表格](paired-holdout-inputs.json)都可以搜索 `multikey-holdout-0-1-1`。原版已有完整页面。候选版另外把满足条件的一行按表头重新列出，并指出问题里要读哪一列。同一行里还包含其他工位。**这项实验衡量程序辅助下的模型读表。** 行筛选由程序完成，不能用结果说明模型单独学会了多条件检索。

## 留出组

[固定候选实现](decision.md)后才开始本组推理。留出组换成工位、图书、排练和市集四个主题，改变提问措辞、列序和行序。

| 统计口径 | 原版 | 候选版 |
| --- | ---: | ---: |
| **四题全部通过的页面** | **1/12** | **12/12** |
| 首轮直接答对 | 14/48 | 48/48 |
| 最终通过 | 18/48 | 48/48 |
| 2 个条件，最终通过 | 10/16 | 16/16 |
| 3 个条件，最终通过 | 5/16 | 16/16 |
| 4 个条件，最终通过 | 3/16 | 16/16 |
| 模型调用 | 112 | 48 |
| 送入模型的截图 | 34 | 0 |
| 首轮输入与输出 Token 合计 | 31,388 | 37,698 |
| 全程输入与输出 Token 合计 | 106,882 | 37,698 |

**原版错在什么地方？** 首轮有 20 次给出另一行同一列的值，3 次读对行但串列，3 次行列都错。另有 6 次回答与表中任一结果格都不完全相同，2 次没有直接回答。最终有 30 道原先失败的题通过，没有原先通过的题退步。

**为什么总 Token 减少了 64.7%，却有些题更贵？** 原版首轮就通过的 14 题，每题都多花了 Token，合计从 8,966 增至 10,808。余下 34 题每题都更省，合计从 97,916 降至 26,890。两版的首轮系统消息和页面正文相同，候选版追加了行提示。整体节省主要来自减少重试和读图。这个事后分组不能用来预知哪些查询会受益。

## 怎样核对

每一题都在 Chromium 中重新打开一页合成 HTML。用户的自然语言问题进入规划器，浏览器在另一条路径使用预设的结构化问题核对答案。成功要同时满足回答原文正确、行列位置正确、浏览器两次读取一致。首轮答错后最多再尝试两次。反馈不显示正确值。检查脚本还会重算每次调用消耗，核对配对顺序和新增提示里的整行内容。

| 分组 | 原版轨迹 | 候选轨迹 | 重建的首轮文字输入 |
| --- | --- | --- | --- |
| 开发 | [48 条](original-development.jsonl) | [48 条](paired-development.jsonl) | [原版](original-development-inputs.json) · [候选](paired-development-inputs.json) |
| 留出 | [48 条](original-holdout.jsonl) | [48 条](paired-holdout.jsonl) | [原版](original-holdout-inputs.json) · [候选](paired-holdout-inputs.json) |

在项目根目录执行以下命令。第一条从已保存的记录复算，不启动浏览器或模型。第二条用隔离的 Chromium 测试每题的正确值、同列错行、同行错列和行列都错的值，共 384 次检查。

```bash
.venv/bin/python scripts/multikey_review.py
.venv/bin/python scripts/multikey_study.py --preflight
```

要核对首轮请求，可以用同一版 Chromium 和原始代码重建。下面使用两个新目录，只取对应版本的程序包。`multikey_inputs.py` 在本机截取发往模拟传输层的消息，不调用模型。请求中的目标见[题目生成器](../../scripts/multikey_cases.py)，记录中的上下文不重复包含目标。

```bash
mkdir -p .cache/lookup-original .cache/lookup-paired
git archive 8abecdb src/webpilot | tar -xf - -C .cache/lookup-original
git archive de29698 src/webpilot | tar -xf - -C .cache/lookup-paired
for version in original paired; do
  for split in development holdout; do
    stem="reports/multikey-v9/$version-$split"
    PYTHONPATH=".cache/lookup-$version/src" .venv/bin/python scripts/multikey_inputs.py \
      "$stem.jsonl" --out ".cache/lookup-$version/$split.json"
    cmp "$stem-inputs.json" ".cache/lookup-$version/$split.json"
  done
done
```

已有本机 Qwen3-VL-4B 服务时可以重跑模型。端口改成服务实际监听的本机端口。输出文件必须是新路径。恢复已中断的任务时把 `--out` 换为 `--resume`，脚本先检查已有记录的前缀。

```bash
PYTHONPATH=.cache/lookup-paired/src .venv/bin/python scripts/multikey_study.py \
  --split holdout --port 8181 --out .cache/lookup-paired/new-run.jsonl
.venv/bin/python scripts/multikey_study.py --check .cache/lookup-paired/new-run.jsonl
```

## 结论适用于什么范围

模型为本机 Qwen3-VL-4B。两组换了主题、措辞和页面顺序，仍然共用题目生成器。每组只有 12 个页面，均在单屏完整可见。问题明确指定 2 到 4 个等值条件和一个列名。不同条件数还伴随布局和措辞变化，不能从分组结果单独推断增加一个条件的影响。未覆盖真实网站登录、滚动加载、不规则合并表格、跨表运算或需要推测意图的开放问题。
