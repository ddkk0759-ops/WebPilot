# 从表格读到值，能填对框吗？

[在第 4 步停下](https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/202/2/labels/4)　·　[自己试填](https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/202/2/practice)　·　[测试前登记的方案](protocol.md)　·　[研究与取舍](../../output/research-2026/form-filling.md)

第 202 题的前两步都对。模型已经把 `Shanon` 和 `red` 写进了姓名和颜色两格。第 3 步它尝试向提交按钮输入文字，环境拒绝。**第 4 步，它把姓名改成了性别栏的 `Male`。** 第 5 步又指向不存在的控件，最后提交，环境给了 0 分。[切到逐项核对](https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/202/2/paired/3)后，模型在第 3 步提交并获得正奖励。

这是开发组中「只认标签」与「逐项核对」的一次对照。下面单独看换用新种子后的结果。

## 留出组

在[登记测法](https://github.com/ddkk0759-ops/WebPilot/commit/1699a12)和[固定实现](https://github.com/ddkk0759-ops/WebPilot/commit/e088736)之后，用 18 个新种子在本机分别运行 MiniWoB++ 的 `read-table` 和 `read-table-2`。两版使用同一个 Qwen3-VL-4B 量化模型，温度 0，每题至多 6 步。评判依据是 BrowserGym 转交的环境终止奖励。下面每一列均保留失败题的开销。

| 任务 | 正奖励 | 以最少步数通过 | 模型调用 | 输入图像 | 输入与输出 Token |
| --- | ---: | ---: | ---: | ---: | ---: |
| 单框，指令点名要取的字段 | 18/18 → 18/18 | 11 → 18 | 46 → 36 | 3 → 0 | 26,279 → 21,299 |
| 双框，按标签分别取值 | 9/18 → 18/18 | 3 → 18 | 86 → 54 | 86 → 0 | 70,026 → 35,222 |
| 两项合计 | **27/36 → 36/36** | **14 → 36** | **132 → 90** | **89 → 0** | **96,305 → 56,521** |

- [原版 36 次完整报告](original-holdout.json)与[改进版 36 次完整报告](paired-holdout.json)按种子、任务、英文目标逐一配对。双框的 `607 613 619 631 643 653 691 701 709` 从失败转为通过，未观察到反向变化。原版失败中有 5 次触发重复动作保护，2 次用满步数，2 次提交后零奖励。
- 单框的最短路径是填一次、提交一次。双框需要再填另一项。两版的总调用相差 42 次，Token 减少 **41.3%**。这里统计发给模型的图像，不包含浏览器为观察或回放采集的所有截图。
- 这些题共用两种任务模板，每个种子各做两题。新种子检查同一模板里换值和标签后的结果。样本量有限，不能推断在未知模板、任意网站或整个 MiniWoB++ 上的通过率。没有测量耗时收益。

## 改了什么

![种子 42 的表格里 Language 在第一行，表单里 Gender 在第一个框，Language 在第二个框](../../src/webpilot/web/static/previews/miniwob-read-table-2.jpg)

[种子 42](https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/42/2/paired/1)里，按行号抄写会把 English 填到 Gender。这里需要两次配对。

1. [控件与标签](../../src/webpilot/eval/gym.js)。优先使用页面已经提供的名称。双框例子里，标签就在框旁，却没有原生关联。只有满足同一父元素、同排相邻、标签无其他归属等条件时才借用它，并标明推断来源。
2. [标签与原文](../../src/webpilot/agent/transcription.py)。指令须明确要求抄写并提交。浏览器核对可见的两列表格，程序按唯一行名找出对应值，回读每个框，把第一处差异和原文字段提示给模型。所有值一致时提醒停止填写，并指明提交按钮。[执行前检查](../../src/webpilot/agent/forms.py)会拦截仍有差异时的提交。

这是**带结构化提示和执行检查的智能体**。程序在可见页面中查表并提供值与控件编号，模型逐步生成动作。没有给模型读取出题器内部状态的通道。规则策略可独立完成这两类任务，其结果未并入模型统计。

## 开发组

六个种子用来定位问题。中间版本保留同排标签、感知路由和记录改进，关闭新增的行值提示与提交检查。点击第一列查看逐次报告。

| 实现 | 单框正奖励 | 双框正奖励 | 合计 | 调用 | 输入图像 | 输入与输出 Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [原版，仅注册任务名](original-dev.json) | 4/6 | 4/6 | 8/12 | 43 | 29 | 31,093 |
| [只认标签](labels-dev.json) | 4/6 | 5/6 | 9/12 | 39 | 0 | 23,349 |
| [逐项核对](paired-dev.json) | 6/6 | 6/6 | 12/12 | 30 | 0 | 18,797 |

仅增加同排标签后，双框无需再发图，仍有开头那次误改。单框也没有改善。完整版同时改动了提示和提交检查，这组实验不足以区分二者各自的贡献。开发组的运行顺序为原版、完整版、只认标签。

## 如何核查

安装[项目与评测依赖](../../docs/guide.md#单独运行-browsergym-任务)后，在仓库根目录执行。下面的命令只读归档，无需启动模型和浏览器。

```bash
.venv/bin/python scripts/form_results.py
.venv/bin/python scripts/form_replay.py --dev --labels
.venv/bin/python scripts/form_replay.py --dev
.venv/bin/python scripts/form_replay.py
```

[统计脚本](../../scripts/form_results.py)校验版本、预算、配对顺序、环境奖励、逐步用量和总数。[重放脚本](../../scripts/form_replay.py)检查每次动作前的输入与上一步是否一致，拒绝把无效操作改指向有效文本框。公开了 108 次模型运行，以及下列 60 次独立浏览器复现，共核对 159 个动作前状态。

| 重放哪份动作记录 | 新浏览器复现的任务数 | 动作前状态 |
| --- | ---: | ---: |
| [只认标签，开发组](labels-dev.jsonl) | 12 | 39 |
| [逐项核对，开发组](paired-dev.jsonl) | 12 | 30 |
| [逐项核对，留出组](paired-holdout.jsonl) | 36 | 90 |

复现时用相同任务与种子重置本机网页，取出公开表格、输入框和按钮，按记录执行原动作，复核终止位置及奖励。原版遇到无名输入框时没记下框号，无法可靠重建位置，演示只列出它实际记录的动作与用量。独立重放不调用模型，不计作新增推理样本。

若已备好固定版的本地网页，可重新启动 Chromium 比对留出组，输出写进新建目录。

```bash
mkdir -p .cache
work=$(mktemp -d .cache/forms-replay.XXXXXX)
.venv/bin/python scripts/form_replay.py --capture "$work/paired.jsonl"
cmp "$work/paired.jsonl" reports/forms-v7/paired-holdout.jsonl
.venv/bin/python scripts/build_form_demo.py --out "$work/forms.html"
cmp "$work/forms.html" docs/forms.html
```

## 用自己的本机模型再跑一次

按[工作台指引](../../docs/guide.md#读表后填写两个输入框)先试规则策略。再[启动本机模型](../../docs/guide.md#模型配置)，按下面命令从两个快照解出源代码，不切换当前工作分支。原版应用[两行注册补丁](registry.patch)，保留原来的规划与执行逻辑。使用完整的 Git 历史并安装 `patch` 和 `tar`。

```bash
mkdir -p .cache
work=$(mktemp -d .cache/forms-run.XXXXXX)
mkdir "$work/original" "$work/paired"
git archive 880c7dd src/webpilot | tar -x -C "$work/original"
patch -d "$work/original" -p1 < reports/forms-v7/registry.patch
git archive e088736 src/webpilot | tar -x -C "$work/paired"

for version in original paired
do
  PYTHONPATH="$PWD/$work/$version/src" WEBPILOT_MODEL_TIMEOUT=90 \
    WEBPILOT_CONTEXT_WINDOW=5120 WEBPILOT_MAX_OUTPUT=380 WEBPILOT_RESPONSE_FORMAT=json_object \
    .venv/bin/python -m webpilot bench --suite miniwob --cases read-table read-table-2 \
    --policy model --modes auto --max-steps 6 --replans 3 --timeout 180 \
    --seeds 601 607 613 617 619 631 641 643 647 653 659 661 673 677 683 691 701 709 \
    --out "$work/run-$version"
done
```

用 `--seeds 42 101 202 303 404 505` 可以复测开发组，请另起新目录。在完整版目录中只把 `src/webpilot/agent/forms.py` 换回 880c7dd 的文件，可构造开发组的中间版本。旧版运行清单中的 `custom` 来自任务数由 8 项增为 10 项，两版页面摘要相同。模型量化、推理引擎、字体与负载可能改变决策或耗时。示例图和复现页面适用 [MiniWoB++ 许可](../../src/webpilot/web/static/previews/MiniWoB-LICENSE.txt)。
