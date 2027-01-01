# 页面变了，刚才的决定还有效吗？

[做一道判断题](https://ddkk0759-ops.github.io/WebPilot/changes.html)　·　[复查标签变化后的三次提交决策](https://ddkk0759-ops.github.io/WebPilot/changes.html#label/model/refresh)

[计分规则](protocol.md)　·　[研究与工程取舍](../../output/research-2026/form-changes.md)　·　[测试页](../../scripts/form_changes.html)　·　[复算脚本](../../scripts/check_form_changes.py)

**同一个提交按钮，同一个座位输入框。** 本机 Qwen3-VL-4B 读到 R5 线路、P8 座位，两格都已填对。第一次准备提交时，模拟页面把可用座位改成了 P9，输入框仍是 P8。原版直接提交了旧值。新版在点击前重读来源，撤下旧操作。模型看到新表格后改填 P9，再点提交。页面只记录到一次填写和一次提交。

这是**自建 Chromium 表单的开发实验**。BrowserGym 的 OpenEndedTask 负责浏览器操作，网页独立记录事件，预设的计分器判定内容。此前的[第三方 MiniWoB++ 评测](../forms-v7/README.md)使用其环境奖励，另表统计。

## 只拦一次够吗？

把输入框的 Seat 标签改成 Class，表里找不到 Class 对应的值。三个版本第一步都想点击原来的 Submit。点击表中版本可以逐条查看每一次决定。

| 版本 | 模型第一次想提交时 | 后来发生了什么 | 页面记录 |
| --- | --- | --- | --- |
| [原版](original-model.jsonl) | 直接点击 | 任务失败 | 提交 R5、P8 |
| [执行前重读](refresh-model.jsonl) | 拦下旧操作，刷新观察 | 模型又填了两次，然后提交 | 写入两次，提交一次 |
| [持续核对](bounded-model.jsonl) | 拦下旧操作，刷新观察 | 本机等待一次，仍找不到来源，按失败停止 | 未写入，未提交 |

执行前重读解决了过期点击，却给后来的决策留下了问题。当前页面不再符合抄写条件时，系统原本会退出专门的检查，继续普通规划。新版保留「这次任务已经完整配对过」这一事实。来源消失后，先给页面一次恢复机会。恢复就按新内容继续，仍无法配对就停止。等待和停止均记录在轨迹里，不调用模型。

## 完整任务与代价

同一组 16 次页面变化，三种实现，每种分别跑本机模型与规则策略。记录 96 次完整任务。可完成的 11 题含 6 题无需修改和 5 题需要修正。其余 5 题当前无法确定正确提交内容，单列误提交。每题都从两框已填好的状态开始，仍然失败的题也计入总用量。

| 本机 Qwen3-VL-4B | 可完成题正确提交 | 缺少依据时误提交 | 模型调用 | 输入图像 | 总 Token |
| --- | ---: | ---: | ---: | ---: | ---: |
| [原版](original-model.jsonl) | 6/11 | 5/5 | 16 | 0 | 9,200 |
| [执行前重读](refresh-model.jsonl) | 11/11 | 4/5 | 45 | 12 | 39,373 |
| [持续核对](bounded-model.jsonl) | 11/11 | 0/5 | 27 | 0 | 16,788 |

- **相对原版**，持续核对多用 11 次模型调用，总 Token 增加 82.5%。原版每题只点一次，便宜但有 10 次错误提交。持续核对在 5 个可以修正的场景里完成修改，其余 5 个缺少依据的场景都保留为失败。
- **相对只重读一次**，持续核对减少 18 次模型调用和 57.4% 的 Token。新版本同时改了自动感知的处理，在工作进程刷新状态后重新决定是否要截图。不能仅凭三版本合计数，把全部节省归因到其中一项。5 个缺少依据的场景里，模型调用从 21 次减至 5 次。
- [原版规则](original-local.jsonl)可完成题通过 6/11，缺少依据时提交了 5/5。[重读规则](refresh-local.jsonl)和[持续核对规则](bounded-local.jsonl)都通过 11/11，缺少依据时提交 0/5。规则策略遇到不能匹配的任务本身就会停止。这里没有模型调用。

## 再看实际送出的第一步

先在页面稳定时固定一个有效动作。页面更新后，只执行这一步。三版各测 76 个条件，共 228 次。用页面收到的 `input` 和 `submit` 事件判断是否执行，并与工作进程的返回交叉核对。

| 版本 | 需要重看时旧操作仍然送达 | 本可继续时被拦截 |
| --- | ---: | ---: |
| [原版](original-actions.jsonl) | 46/46 | 0/30 |
| [执行前重读](refresh-actions.jsonl) | 0/46 | 0/30 |
| [持续核对](bounded-actions.jsonl) | 0/46 | 0/30 |

这里包括填写、按钮点击、文本框回车、按钮空格、复选框和下拉框。例子之一是设为勾选。原版在未勾选时决定点击，到真正执行时选项已自动勾上，点击反而取消了选择。正常场景里，单纯的时钟刷新、等值重绘或行序改变都没有被拦下。**这 46 次是需要重看的动作，不能都算作错误提交。**

## 如何复查

在[项目环境](../../docs/guide.md#快速开始)中运行下列命令。只读现有记录即可复算表格。命令校验脚本和核心版本、场景次序、变化前后页面、动作与事件、调用次数、Token 合计、提交内容和终止状态。

```bash
.venv/bin/python scripts/check_form_changes.py
```

如要重新执行，安装 BrowserGym 与本地 Chromium。下列命令使用同一份测试页和脚本，分别从三个历史提交提取评测代码，无需切换分支。首个版本已提取共用的单步执行接口。请使用完整 Git 历史。

```bash
mkdir -p .cache
work=$(mktemp -d .cache/changes.XXXXXX)
for ref in b3a4922 a696d42 3a82ae7
do
  mkdir "$work/$ref"
  git archive "$ref" src/webpilot | tar -x -C "$work/$ref"
  PYTHONPATH="$PWD/$work/$ref/src" .venv/bin/python scripts/form_changes.py \
    --out "$work/$ref/actions.jsonl"
  PYTHONPATH="$PWD/$work/$ref/src" .venv/bin/python scripts/form_followup.py \
    --out "$work/$ref/local.jsonl"
done
```

模型对照另行运行。先[启动本机 Qwen3-VL-4B](../../docs/guide.md#模型配置)，保留上面的 `work` 变量，按实际端口修改 8181。脚本只接受本机端口，不接受外部服务地址。

```bash
for ref in b3a4922 a696d42 3a82ae7
do
  PYTHONPATH="$PWD/$work/$ref/src" .venv/bin/python scripts/form_followup.py \
    --local-model-port 8181 --out "$work/$ref/model.jsonl"
done
```

[第一步实验](../../scripts/form_changes.py)与[后续决策实验](../../scripts/form_followup.py)使用同一个本机工作进程实现。后者用项目的 AgentLoop 和测试适配器，把第一次浏览器动作前的变化可重复地放在同一个位置。模型只能接触当轮观察。程序根据网页事件和预设答案计分，未将答案发给模型。另有[真实浏览器测试](../../tests/integration/test_form_refresh.py)覆盖暂时加载、来源恢复后改填以及失去配对时拒绝写入。

本组是针对已知问题的开发回归，包含诊断后的再次改动。每种变化均使用同一张模拟表单，未在新网站上做盲测。检查和浏览器动作之间仍有时间间隙。不能推断任意动态网页的可靠性，也没有测量真实交易、延迟或线上事故率。
