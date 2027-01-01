# WebPilot 运行与案例手册

[返回项目首页](../README.md)　·　[80 秒交互导览](https://ddkk0759-ops.github.io/WebPilot/)　·　[接口说明](api.md)　·　[实验方法](reliability.md)

| 我想做什么 | 从哪里开始 |
| --- | --- |
| 在自己的电脑上试一次 | [已配置的 Mac](#已配置的-mac) · [新环境](#新环境) · [运行一个任务](#运行一个任务) |
| 把 WebPilot 接到程序里 | [模型配置](#模型配置) · [Python 调用](#python-调用) · [外部站点](#外部站点) |
| 检查任务记录 | [运行记录与离线回放](#运行记录与离线回放) · [看演示和故障回放](#先看演示) |
| 逐题核对模型输入和回答 | [模型对照](https://ddkk0759-ops.github.io/WebPilot/grid.html) · [题单和规则](../reports/grid-v6/protocol.md) · [复算记录](../reports/grid-v6/README.md) |
| 复现实验 | [对照实验](#对照实验) · [单独运行 BrowserGym 任务](#单独运行-browsergym-任务) · [质量检查](#质量检查) |
| 查一项改动的依据 | [表格核验](#读到了时间读对站了吗--v6) · [提交确认](#提交前先核对--v5) · [可靠性实验](#可靠性实验--v4) |

所有终端命令都从仓库根目录执行。首次试用建议从本地规则开始，连接模型前先核对服务地址。

## 快速开始

**不需要 GitHub 账号。** 双击 `docs/index.html` 就能离线看演示。要自己运行和改代码，可以直接用本机项目文件夹。Git 可以在电脑上记录版本，推送到 GitHub 需要另外设置远程仓库并授权。启动工作台、执行实验和导出结果都不会自动发布代码。分享前请检查本机回放里的截图和指令，保留 `.env` 和模型文件在自己的电脑上。

### 已配置的 Mac

在项目根目录双击 **[启动 WebPilot.command](../启动%20WebPilot.command)**，或在终端运行以下命令。

```bash
./scripts/start.sh --open
```

打开 [本机工作台](http://127.0.0.1:8765/)，先用「本地规则」运行「预约观星活动」。在「执行轨迹」中点击标有「重规划」的步骤，检查首选场次的失败反馈。再切换到「多模态模型」，选择「按颜色选帐篷」。

点了启动却没看到结果时，可以刷新原标签页，选择「打开原任务」或在「运行记录」里查找。重新运行会另建一个任务。见[启动回复丢失时的处理](api.md#回复丢失时如何找回任务)。

遇到启动问题时，可按现象处理。

| 你看到的情况 | 可以怎么做 |
| --- | --- |
| 想先检查环境 | 运行 `./scripts/start.sh --check`。它检查现有依赖、浏览器、可选评测环境和本机模型，不安装软件或创建任务。 |
| 再次双击 | 启动器识别到同一项目已经就绪时会重新打开原工作台，继续使用原配置。要更改配置，先在原终端按 `Ctrl+C`。 |
| 工作台端口已占用 | 原服务可能仍在加载。确认是其他程序占用后，可运行 `./scripts/start.sh --port 8766 --open`。 |
| 已经启动，任务还在排队 | 执行页会区分等待模型、等待空位和加载浏览器。看到「等待我确认」可点开核对，返回原任务即可继续查看，无需重复提交。 |
| 依赖或 Chromium 未装好 | Mac 上双击启动会提示原因，并尝试打开 `docs/index.html`。离线演示可浏览已有记录，实际执行任务需先装好运行环境。 |
| 模型没有就绪 | 先用本地规则。自动模式在模型端口被占、缺少文件或载入超时时仍可进入工作台。 |

启动器会检查本机推理服务和模型名称。若本机已安装配套模型，也可以由启动器托管。按 `Ctrl+C` 退出时，只会关闭本次启动器创建的服务。要避免自动加载模型，可运行 `./scripts/start.sh --local-model off`。要在模型未就绪时直接退出，可使用 `--local-model require`。

### 新环境

需要 Python 3.11 至 3.14 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。项目固定的开发版本是 Python 3.11，依赖锁在 `uv.lock`。以下命令从仓库根目录运行。

```bash
uv sync --locked
.venv/bin/playwright install chromium --only-shell
.venv/bin/webpilot run --case booking
.venv/bin/webpilot serve --open
```

Linux 上首次安装浏览器可用 `.venv/bin/playwright install --with-deps chromium --only-shell`，并安装中文字体。需要可见浏览器窗口时，改用 `.venv/bin/playwright install chromium`，运行任务时加 `--headed`。Windows 的虚拟环境命令目录为 `.venv\Scripts`，仓库的 shell 脚本面向 macOS 和 Linux。

若要一次装好完整 Chromium、测试依赖和固定版本的 MiniWoB++ 本地页面，可执行 `./scripts/setup.sh`。Apple Silicon 上额外传入 `--model` 会安装配套推理程序并下载约 2.95 GB 模型权重。权重、浏览器二进制和第三方评测网页均不打包进源码。

### 查一班车

[在线查表实验](https://ddkk0759-ops.github.io/WebPilot/lookup.html#shuttle/2/0/full)包含 24 张合成表。选择一张表后，可在最下方下载 CSV 和复制当前命令。下文的内置小表另用于练习连续补条件。

从[示例文件](../examples/shuttle.csv)查末班车，试试逐步给足条件。

```bash
.venv/bin/webpilot table --csv examples/shuttle.csv --where 站点=西门口 --field 末班车 --ask
```

1. 有四行都在西门口。没有单独一列能区分这四行，输入 `日期=周六`。
2. 还剩两行。程序询问方向，输入 `返程`。
3. 终端显示 `18:20`，位置是第 1 张表第 3 行第 5 列，表头算第一行。试着把日期换成周五，应该看不到任何发车时间。

不加 `--ask` 时不会等待输入。可以一次写全条件并要求输出 JSON。

```bash
.venv/bin/webpilot table --sample --field 末班车 --where 站点=西门口 --where 日期=周六 --where 方向=返程 --json
```

只用本机 Chromium，无需启动工作台或模型。更多细节见[文件大小、公开网址与退出码](api.md#按明确条件直接查表)和[完整记录](../reports/table-v10/README.md)。

## 运行一个任务

```bash
.venv/bin/webpilot doctor
.venv/bin/webpilot list
.venv/bin/webpilot preview --goal '加购两件青湖水壶，共 250 元以内'
.venv/bin/webpilot run --goal '只查价：2 件青湖水壶，合计不超过 250 元' --seed 42
.venv/bin/webpilot run --case coupon --seed 42 --json
.venv/bin/webpilot run --case coupon --policy model --mode auto --reuse-navigation
.venv/bin/webpilot run --case booking --policy model --mode auto --finish-from-receipt
.venv/bin/webpilot run --goal '把三件青湖水壶加入购物袋，打开购物袋并回答商品名称和小计。'
.venv/bin/webpilot run --case color --policy model --mode auto --max-steps 16
.venv/bin/webpilot run --case booking --replay my-booking.html
```

| 任务编号 | 目标 | 主要难点 |
| --- | --- | --- |
| `backpack` | 在预算内选择最便宜的有货背包，加购 2 件并核对小计 | 动态筛选、售罄项、数量与计算 |
| `color` / `blue` | 按颜色选择帐篷，核对 1 件或 2 件的小计 | 相同外观结构、截图定位、读回实际选择 |
| `tracking` | 查订单状态、送达日期和取件码 | 异步反馈、订单号与数字精度 |
| `coupon` | 查看会员指南，再购物并使用优惠码 | 弹出标签页、保留关键信息、金额校验 |
| `booking` | 预约两人名额，首选满员时改期 | 拒绝反馈、重新规划、回执核验 |
| `compare` | 查看两个详情页，比较净重 | 返回导航、历史事实与差值 |
| `lantern` | 将露营灯加入购物袋并确认小计 | 基础冒烟测试 |

`preview` 只解析文字，不读取价格或库存，也不启动任务。可选的 `--reuse-navigation` 仅用于商城模型的自动模式，允许在能确认上一步写入结果并匹配当前控件时直接打开购物袋。默认关闭。加购、用券和预约不能复用。

在相同的模型自动模式中，可另选 `--stop-on-evidence`。当两次读取同一页面都显示任务条件不满足时，程序可提前停止。停止的这一步不调用模型，任务保留为未完成。这个选项默认也关闭。工作台启动时遇到连接中断会尝试找回同一次提交，详见[请求重试说明](api.md#回复丢失时如何找回任务)。

工作台里的「运行设置」可以调整随机种子、时间、步骤、Token、重规划上限和步骤间隔，也可额外指定验收条件。自定义目标超出内置核验器能力时，建议提供 `--expect-text`、`--expect-title`、`--expect-url` 或 `--expect-answer`。不能独立确认的回答标记为 `unverified`，不计入成功。

### 模型配置

默认服务地址为 `http://127.0.0.1:8181/v1`，模型别名为 `qwen3-vl-4b`。配套脚本使用 [Qwen3-VL-4B-Instruct GGUF](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF) 和 [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)。Apple Silicon 首次安装后可使用一条命令托管模型与工作台。

```bash
./scripts/setup.sh --model
.venv/bin/webpilot serve --local-model require --open
```

也可单独启动 `./scripts/serve-model.sh`，在另一终端执行模型任务。其他平台需安装兼容的 `llama-server`，再运行 `./scripts/fetch-model.sh`。脚本校验下载文件的 SHA-256。

![帐篷色样控件带有蓝底编号，多模态策略已选择并连接本机模型](screenshots/vision.png)

如需换用支持图像消息的 Chat Completions 兼容端点，参考 [`.env.example`](../.env.example) 在本机创建 `.env`。远端地址要求 HTTPS。远程模型默认只在命令行可用，开启网页模型调用需要另设 `WEBPILOT_WEB_MODEL=1`。模型会收到任务指令、网页摘录、历史摘要和按策略选择的截图。请只提交获准发送的内容。

### Python 调用

```python
import asyncio

from webpilot.models import Budget, RunRequest
from webpilot.runtime import run


async def main():
    result = await run(RunRequest(
        scenario="booking",
        policy="local",
        mode="auto",
        budget=Budget(steps=16, seconds=90),
    ))
    print(result.status, result.answer, result.metrics.replans)
    if result.check:
        print(result.check.evidence)


asyncio.run(main())
```

直接调用 `run` 默认不写入 SQLite。可以传入 `Events` 监听观察、步骤和暂停检查点，也可以复用调用者的 Chromium 进程。各次运行使用独立的浏览器上下文。

### 运行记录与离线回放

只想展示任务做了几步、用了多少次模型时，在任务结束后点击「统计摘要 → 预览摘要」，看过再下载。对比同一次预约的[统计摘要](https://ddkk0759-ops.github.io/WebPilot/summary.html)和[完整回放](https://ddkk0759-ops.github.io/WebPilot/examples/confirm-v5.html)。摘要保留操作类型、顺序、结果、耗时和用量，省去指令、答案、网页内容、图片、模型名与任务编号。操作顺序和数字仍可能透露工作习惯。

工作台和内置任务的 CLI 默认把记录写入本机 `.webpilot/runs.sqlite3`。`--no-record` 禁止保存回放截图，仍允许模型按需读图。`--no-history` 不在本机记录该次命令行任务。示例会新建一次预约任务，读取它的 32 位编号并分别导出摘要、回放和结构化轨迹。

```bash
RUN_ID=$(.venv/bin/webpilot run --case booking --json | \
  .venv/bin/python -c 'import sys, json; print(json.load(sys.stdin)["id"])')
.venv/bin/webpilot export "$RUN_ID" --format summary --out summary.html
.venv/bin/webpilot export "$RUN_ID" --out replay.html
.venv/bin/webpilot export "$RUN_ID" --format zip --out trace.zip
```

ZIP 包含 `run.json`、逐步的 `trace.jsonl` 和可选的 `frames/*.jpg`。离线 HTML 与 ZIP 均可能包含指令、页面内容和截图，分享前请检查。导出不会覆盖已有文件。

收到 ZIP 后，可在另一台已安装 WebPilot 的电脑上核对记录或重新生成网页。命令不读取历史数据库或模型配置，不解压到磁盘，也不实际执行动作。

```bash
.venv/bin/webpilot replay trace.zip
.venv/bin/webpilot replay trace.zip --summary stats.html
.venv/bin/webpilot replay trace.zip --out restored.html
```

检查项包括任务和结果的编号、步骤顺序、重规划与重定位次数、模型用量、独立验收记录和截图尺寸。校验只判断文件之间是否一致，无法认证来源。没有录制截图的任务只能还原文字、决策和指标。

仓库附带一份[真实工作台导出的 ZIP 样例](examples/click-link.zip)。不启动服务即可用 `.venv/bin/webpilot replay docs/examples/click-link.zip --out my-link.html` 重建[自动模式回放](https://ddkk0759-ops.github.io/WebPilot/examples/click-link.html)。与[AX 模式回放](https://ddkk0759-ops.github.io/WebPilot/demos/ax-link.html)并排打开，两次使用同一张链接页面，模型收到的候选不同。

### 在另一种页面上测试

[模拟图书馆](../scripts/library_site.py)有独立的书目、检索表单和分馆详情页面，包含作者不同的同名书。模型必须检索书目、选对作者和分馆，并抄录索书号。任务网站通过 Playwright 的路由在本机提供。网页和图书数据均为虚构，不会访问真实图书馆。

```bash
.venv/bin/python scripts/library_demo.py --seed 42 --out my-library.html
.venv/bin/python scripts/library_demo.py --seed 19 --book '林映南《潮汐的背面》' \
  --branch 北园馆 --out my-library-19.html
```

这两个命令都调用配置的模型。用 `--mode` 可切换感知方式。示例复用商城的 `ModelPlanner`、`AgentLoop` 和浏览器执行器，使用独立核验器，详见[扩展示例](architecture.md#在独立图书馆环境复用智能体)。演示不计入正式商城与 MiniWoB++ 评测。

**同一页换一个作者，模型会换一本书吗？** [自由检索](../reports/library/README.md)中有些查询只得到一本书，因此又做了[固定结果页的配对实验](../reports/library-choice/README.md)。每对初始画面和两本书顺序完全相同，只改变目标作者。三对中模型均选对书目与分馆，6 次都通过了索书号核验。可以并排打开种子 81 的[林映南版本](../reports/library-choice/81-425-east.html)与[沈清岚版本](../reports/library-choice/81-632-east.html)查看第一步。

### 外部站点

工作台只运行实验商城和本机配置的 MiniWoB++ 任务。命令行可读取显式允许的公开 HTTPS 站点，需指定模型策略和完整来源。以下示例只读取公开演示页的标题。

```bash
WEBPILOT_ALLOWED_ORIGINS=https://demo.playwright.dev \
  .venv/bin/webpilot run --policy model \
    --start-url https://demo.playwright.dev/todomvc/ \
    --goal '只读取网页正文最大标题，用原有英文直接回答。' \
    --expect-text todos --expect-answer todos --max-steps 4
```

仅在获准、可信的测试站点使用。外部页面不保存为本机任务历史。网络层限制来源、请求方法、重定向和附件，拒绝账号、付款等明显高影响操作。这些限制覆盖不了所有网站行为，也无法保证任意 GET 请求都无副作用。不要用于真实交易、登录或敏感数据处理。代理环境与安全边界见 [API 与配置](api.md)。

## 对照实验

[V1 至 V3 档案](../reports/README.md)包括 **7 份报告、624 次运行**。其中 432 次使用 Qwen3-VL-4B，192 次使用本地规则。正式模型运行共调用 1,952 次，合计 2,190,611 个输入与输出 Token。所有推理都在本机，API 费用为零，不含硬件与电力。[V4 可靠性实验](reliability.md)、回放和调试单独记录。

打开[离线交互报告](https://ddkk0759-ops.github.io/WebPilot/report.html)可以查看每一次任务的动作、核验、用量与耗时，或按任务和种子配对比较。首轮商城模型实测中，按需截图与每步截图各通过 **20/24** 项，共同通过 17 项。按需截图将模型图像输入从 156 张降至 10 张，平均 Token 减少 41.5%。同一轮 MiniWoB++ 中，按需截图少通过 1 项。

在 [MiniWoB++ 复测](https://ddkk0759-ops.github.io/WebPilot/report.html#reports/miniwob-optimized)中，自动、DOM 和每步截图三组均通过 24/24，AX 组通过 21/24。自动组比每步截图平均少用 20.7% Token，比 DOM 组略多。只有少量模板和种子，结果不宜外推。详见[实验方法与失败分析](experiments.md)和[逐对差值表](comparisons/paired.csv)。

修订核验器后，另用 19、53、81 三个种子[复测商城两种感知方式](https://ddkk0759-ops.github.io/WebPilot/report.html#reports/lab-holdout/pair/lab-holdout.fusion/lab-holdout.auto)。两组各通过 24/24，按需截图平均用量少 41.7%，平均耗时少 37.8%。展开「逐对变化」可查看每项指标减少或增加的次数，点击数字直接对照变化最大的两条轨迹。

**想知道 AX 为什么漏掉链接，可以打开[控件定位实验](https://ddkk0759-ops.github.io/WebPilot/targets.html)**。先看仅用可访问性树时的列表，再切换到自动融合，点击其他控件查看在原图中的位置。页面使用独立采集的 12 个真实浏览器状态，可在同一份截图、DOM 和 AX 数据上切换提取方式。详见[采集方法和逐次结果](../reports/targets/README.md)。

在[回答核验实验](https://ddkk0759-ops.github.io/WebPilot/verification.html#lantern/changes)中，可以查看为什么模型写对金额仍应被拒绝，以及同一句话在三个版本中的判定。53 条手写用例仅用于开发与回归检查，实际任务成绩保留当时判定。

### 单独运行 BrowserGym 任务

在工作台标题旁切换到「BrowserGym」，选择「勾选多项并提交」，保留种子 42。页面会显示固定的示例画面。点击「运行任务」后，BrowserGym 才按当前种子生成英文目标并初始化环境。可以暂停、单步执行，或在结束后展开「核验依据」查看奖励。在「页面控件」里点选其他控件，截图会标出对应位置。右上角可查看未经放大的完整视口。

![工作台中的 MiniWoB++ 任务，四项勾选后提交，环境返回奖励 1](screenshots/miniwob.png)

`gym` 命令会启动本机 BrowserGym 环境，获取环境生成的英文目标，并在每次动作后读取真实奖励。下面的命令会按种子生成多个选项，逐个勾选后再提交。

```bash
uv sync --locked --extra gym
./scripts/setup-miniwob.sh
.venv/bin/webpilot gym --case click-checkboxes --seed 42 --replay my-gym.html
.venv/bin/webpilot gym --case enter-text --seed 42 --json
.venv/bin/webpilot gym --case read-table-2 --seed 42 --replay my-form.html
.venv/bin/webpilot gym --case click-collapsible-2-nodelay --seed 42 --replay my-panels.html
```

默认使用规则策略。在模型服务就绪后，加 `--policy model` 即可让模型规划。命令行单次 `gym` 不写入工作台历史，仅在传入 `--replay` 时保存本次离线页面。在网页中发起的任务与商城共用记录、导出和回放功能。BrowserGym 管理其内部动作限时，`--timeout` 限制整次运行。

#### 在折叠区里找链接

在工作台选择「BrowserGym → 展开区域找链接」，使用「本地规则」「智能切换」和种子 42。此例不需要模型。任务是点击名为 `dignissim` 的链接。运行后，在「决策详情」依次选择三个步骤。

| 操作前看到什么 | 接下来做什么 |
| --- | --- |
| 三个标题全部收起 | 点第一个标题 |
| 第一区域已展开，链接里没有目标词 | 点第二个标题 |
| 第二区域中出现目标词 | 点击编号 6 的链接，在核验依据中查看奖励 |

「页面控件」可以查看各标题的状态和位置。换成「跨选项卡找链接」，同一个种子下第一栏默认展开，规则只需两步。还能选择「数字选项卡找链接」和「有动画的折叠区」。单独使用可访问性树或纯视觉模式时，没有这一项基于网页结构的进度提示。完整安装可选择 14 个任务。如果只有原来的 10 项可用，工作台会说明扩展资源的检查结果。请使用与当前项目配套的网页文件。

[阅读模型实验设计与开发记录](../reports/panels-v11/selection.md) · [为什么已点击和已查看不同](../output/research-2026/panel-navigation.md)

#### 读表后填写两个输入框

**免安装体验。** [回到一次填错的记录](https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/202/2/labels/4)，先退到第 2 步，确认姓名和颜色都对。回到第 4 步，观察姓名的变化。点「逐项核对」看同一题的另一条记录。点[我来试填](https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/202/2/practice)可以直接输入，也可以先选框再点表格里的值。练习只在当前页核对。切到「留出组」可查看 18 个新种子上两种任务的完整统计。

在工作台选择「BrowserGym → 读表填写两项」，保持「本地规则」「智能切换」和种子 42。实际运行只需要本机的配套网页、浏览器和 BrowserGym。先看表格里的 Language 和 Gender，再看下面的输入框。页面把这两项的顺序调换了。填写时应先把 Female 填到 Gender，接着把 English 填到 Language，最后提交。点开「核验依据」可以看到 MiniWoB++ 给出的奖励。

把种子换为 101，运行后会见到另一组数据。开始前的示例图仍是种子 42。单框任务叫「读表填写一项」，字段名写在英文指令里。[运行记录和任务边界](../reports/forms-v7/README.md)列出了两种任务的测试方法。

建议用智能切换或 DOM 模式。布局推断需要网页结构，纯可访问性树模式下，这两个未关联标签的输入框可能没有名称。本地规则缺少明确对应关系时会停止。纯视觉模式需要模型，无法使用这项结构检查。

### 批量对照

```bash
uv sync --locked --extra gym
./scripts/setup-miniwob.sh
.venv/bin/webpilot bench --suite lab --policy local \
  --modes auto dom ax fusion --seeds 13 27 95 --out reports/my-lab
.venv/bin/webpilot bench --suite miniwob --policy local \
  --modes auto dom ax fusion --seeds 13 27 95 --out reports/my-gym
.venv/bin/python scripts/compare.py reports/my-lab --from-mode fusion --to-mode auto
.venv/bin/webpilot report reports/my-lab reports/my-gym --out my-report.html
```

模型启动后将 `--policy local` 改为 `--policy model`，并指定新的输出目录。中断后，在原命令后加 `--resume` 可从已完成的试验继续。策略、种子、预算、代码和环境必须与检查点一致。

把输出目录放在 `reports` 下，工作台的「评测报告」就能显示最近完成的任务和写入进度。只有生成完整报告后才会展示正式成绩。展开「查看耗时分解与异常记录」，可按终止原因或重规划后通过筛选，再按耗时、Token、重规划次数或步数排序。

「运行指标」旁有两种快捷比较。**融合 → 自动**展示同一版的感知策略差异。若还有可配对的另一版报告，**自动跨版本**会选取完成时间最接近、评测核心不同的一组。可以在[预算筛选器](https://ddkk0759-ops.github.io/WebPilot/report.html#reports/lab-model/limit/tokens/7000)拖动滑块，查看哪些任务在给定步数、重规划次数、耗时或用量内成功。筛选直接读取历史记录，不会调用模型。

- `auto` 默认联合结构和可访问语义，遇到视觉歧义或部分失败才补充截图。
- `dom` 与 `ax` 适合对照网页结构和可访问语义。定位和保护逻辑仍使用浏览器提供的必要属性。
- `fusion` 在每一步都传入结构、可访问语义和截图。
- `vision` 只向模型提供带编号的截图和必要的任务上下文，执行器仍以控件引用完成动作。仅模型策略可用。

查看[实验报告](experiments.md)了解逐任务成绩、失败案例、费用口径与复现方法。历史报告使用 8 项 MiniWoB++ 任务。命令行默认对照增加两项读表填表任务，共 10 项。另有四项区域导航任务，可用 `--cases` 指定。它们只覆盖 MiniWoB++ 的一个子集。

另有一组[跨页记忆实验](../reports/memory/README.md)，用 12 条真实浏览器轨迹比较五种历史保留方式。运行 `.venv/bin/python scripts/memory_study.py --check reports/memory`，可以逐步重建当时的决策输入，并检查优惠码或净重是否仍在文本中。加 `--tokenize` 会用配套的本机 Qwen3-VL 词表重新计数。

## 质量检查

准备发布前，先用 `scripts/check_showcase.py` 比对各离线页和生成它们的当前代码、记录。需要查看差异时，可加 `--out .cache/my-pages` 生成一份新文件，指定目录须尚不存在。打包和静态站点导出也会执行一致性检查。

[页面变了，还能提交吗？](https://ddkk0759-ops.github.io/WebPilot/changes.html)先看左右两张表，选一次处理方式。点「看三版记录」对照浏览器收到的值，再点「本地规则」对比模型与程序。选择只保存在当前页面，刷新即可清空。

[表单变化实验](../reports/changes-v8/README.md)使用自建的本机网页。要核对 76 种动作条件和 16 种后续任务，运行下面的 `check_form_changes.py` 即可，无需连接模型。

```bash
.venv/bin/python scripts/check_evidence.py
.venv/bin/python scripts/rebuild_replays.py
.venv/bin/python scripts/check_showcase.py
.venv/bin/python scripts/check_form_changes.py
.venv/bin/python scripts/form_results.py
.venv/bin/python scripts/check_reliability.py
.venv/bin/python scripts/field_study.py
.venv/bin/python scripts/matching_study.py
.venv/bin/python scripts/grid_results.py
.venv/bin/pytest -q tests/unit/test_grid_results.py tests/integration/test_grid_demo.py
.venv/bin/python scripts/target_study.py --check reports/targets
.venv/bin/python scripts/library_study.py --check reports/library
.venv/bin/python scripts/library_study.py --from-results --check reports/library-choice
.venv/bin/ruff check src scripts tests
.venv/bin/ruff format --check src scripts tests
.venv/bin/mypy src scripts
WEBPILOT_REQUIRE_GYM=1 .venv/bin/pytest -q -m 'not model'
```

同一测试文件默认共用浏览器夹具的进程，每条用例清理浏览器上下文，工作台操作员和智能体使用不同进程。排查进程复用问题时，可用 `.venv/bin/pytest -q --fresh-browser tests/integration/test_browser.py` 为每条用例重新启动浏览器。

模型集成测试需显式执行 `WEBPILOT_TEST_MODEL=1 .venv/bin/pytest -q -m model`。这会调用当前配置的模型。CI 不发送模型请求。

如果想重新生成导览，可运行 `.venv/bin/python scripts/build_tour.py --out docs/my-tour.html`。脚本先核对原始记录、截图和评测指标。使用 `.venv/bin/python scripts/record_tour.py --out my-tour.mp4` 可导出相同章节的无声视频。只有视频生成需要安装支持 libx264 的 FFmpeg。

运行 `.venv/bin/python scripts/build_brief.py --html docs/my-brief.html --pdf my-brief.pdf`，可从真实回放和已归档报告生成一页简介。PDF 由本机 Chromium 打印，需要可用的中文字体。HTML 通过相对路径打开离线演示，PDF 将同一批链接转到 GitHub Pages，右上二维码指向公开导览。生成和打包时都会核对 PDF 的页数和链接。二维码为预先生成的本机矢量图，生成简介无需联网。

运行 `.venv/bin/python scripts/build_gallery.py --out docs/my-gallery.html --zip WebPilot-demo.zip` 可重新生成任务列表和便携演示包。打包脚本只读取明确列出的演示文件，跳过本机历史、权重和其他用户回放。

修改回放界面后，运行 `.venv/bin/python scripts/rebuild_replays.py --refresh`，统一更新 [8 份已发布的示例](examples/)。脚本只读取清单中的 ZIP，先逐字节核对 HTML 内的任务、步骤和截图，再更新显示脚本和样式。若数据不同，会停止并指出文件名。省略 `--refresh` 只检查。

用 `.venv/bin/python scripts/build_gallery.py --pages dist/pages` 可以生成静态站点。请选择一个尚不存在的输出目录。发布时只需将该目录内的内容（包括 `.nojekyll`）放在 `gh-pages` 分支根目录。仓库首页使用 `main` 分支，在线导览使用独立的静态快照。更新源码后，重新构建并发布快照才会更新在线导览。

执行 `.venv/bin/python scripts/build_field_demo.py --out my-field.html` 可从题目、归档记录和当前浏览器采集脚本重新生成字段核验演示。把输出放在导览同一目录即可使用返回链接。

执行 `.venv/bin/python scripts/build_grid_demo.py --out my-grid.html` 可以从两版留出记录重建模型对照页。构建器会检查题组、浏览器、执行代码、上下文和图像摘要。两种演示均可在断网时单独查看。两个页面互相跳转时需要保持文件名为 `field.html` 和 `grid.html`。

网页版的可靠性实验和任务回放只加载当前画面用到的截图。同一张图在多组实验里出现时，浏览器可以复用 `frames/` 下的同一份文件。回放和评测报告用浏览器的 import map 复用脚本。点左上角 WebPilot 可返回导览。旧浏览器或断网环境可以使用[离线演示包](https://ddkk0759-ops.github.io/WebPilot/WebPilot-demo.zip)。

[实验页测试](../tests/unit/test_hosted_report.py)和[回放测试](../tests/unit/test_hosted_replay.py)把截图和脚本逐项还原，与离线原件比较。[浏览器测试](../tests/integration/test_showcase.py)还会逐步点击，检查实际显示的截图。按本地 gzip 级别 6 估算，分别打开 17 份回放，压缩后的 HTML 与各自第一步原图合计从 6.02 MB 降至 1.82 MB。这里未计请求头、缓存和后续翻页，实际耗时取决于网络。

## 读到了时间，读对站了吗？ · V6

在[模型对照](https://ddkk0759-ops.github.io/WebPilot/grid.html)选择一张表，点右侧的另一个名称。问题和答案应一起改变。展开「原表」检查两个值对应的行列，再看「模型第一次决策时看到了什么」，比较两版的上下文。改为「先给一次错答」，可以看到第一次模型请求之前，核验器已经拒绝了脚本给出的另一个值。

原版把点击作为通用动作示例。新版在纯表格页改用读表提示，并在信息足够时按表头整理整行。原始页面仍在，评分用的字段条件不传给模型。[开发记录和留出记录](../reports/grid-v6/README.md)分开计算，前者用于选择版本，后者用于观察换题后的结果。

**[亲手交换两站的末班车时间](https://ddkk0759-ops.github.io/WebPilot/field.html)**。先选 21:40，再点「交换时间」。两次都能在表里找到这个时间，只有第二次属于西门。试试「同名站点」，看看程序何时不该确认。整个演示在浏览器内运行，不调用模型。

外部只读任务可以指定 `--verify-field 末班车 --where '站点=西门'`，让浏览器在观察和回答时各核对一次表头、行名和单元格。核对成功会给出行列位置。遇到重名、遮挡或改值，保留回答并标成未核验。

打开[同名站点](https://ddkk0759-ops.github.io/WebPilot/field.html#repeat)。先保留“不指定”，程序会要求补充方向。选择返程，21:40 通过。保留这个时间改成去程，21:40 在表中仍然存在，核验却会拒绝。展开下方「程序如何核对」，可看到对应的命令行选项。更多限制见[如何按多个条件核对同一行](api.md#按多个条件核对同一行)。

碰到相近站名和相同方向时，尽量把筛选条件写清楚。比如「查一下末班车。条件是站点=西门口，日期=周六，方向=返程。只回答单元格内容。」在[多条件查表对照](../reports/multikey-v9/README.md)中，可以检查模型第一轮究竟看到了什么，哪些题增加了开销，哪些题减少了重试。运行 `.venv/bin/python scripts/multikey_review.py` 可直接离线复算。

在 [72 个预设回答](../reports/field-v6/README.md)中，16 个错误答案有 12 个能在正文中找到。字段核验拒绝了这 16 个错误答案，通过了 20 个正确答案，另有 36 个证据不足的案例保留为未核验。这组开发测试不调用模型。运行 `.venv/bin/python scripts/field_study.py` 即可复查。[查看对应参数和支持的页面](api.md#按字段核对外部回答)。

## 提交前先核对 · V5

[看两次确认、一次预约](https://ddkk0759-ops.github.io/WebPilot/examples/confirm-v5.html)。这是本机模拟商城的真实浏览器轨迹，确认由测试脚本代按。点结果里的「第 5 步预约」看周六刚好满员，再点「第 7 步预约」看周日成功的回执。

自己试时，在工作台选择「预约观星活动」，点「核对指令」，勾选「提交前让我确认」，返回编辑，再点「运行并逐次确认」。也可在「运行设置」开启。任务会在加购、用券或预约前显示准备提交的内容。确认只对这一次有效。离开页面后，在「运行记录 → 等待我确认」找回任务。等待会计入总时限，超时或终止不撤回此前已完成的操作。

试着输入“我加购两件青湖水壶了，确认小计”。工作台会请你核对原意，不会再加两件。在[句尾与缺失字段对照](https://ddkk0759-ops.github.io/WebPilot/reliability.html#instructions?group=fragments&case=trailing_bag&seed=7619)中，36 次受限尝试里发生写入的任务从 32 个降到 0 个，明确授权的 36 个任务仍全部通过。[这批用例](../reports/fragments-v5/README.md)来自开发排查，使用固定脚本和模拟商城。

## 什么时候可以省掉最后一次模型调用？

打开[配对报告](https://ddkk0759-ops.github.io/WebPilot/receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto)，或者点[一笔只查状态的真实回放](https://ddkk0759-ops.github.io/WebPilot/examples/status-v5.html)。前三步由本地 Qwen3-VL-4B 操作浏览器，末步重读回执后由程序整理，仍要通过独立核验。首页「新版实验」也可以打开这些文件。

在 24 对模拟商城任务里，开关两组均通过 24 项，浏览器各操作 129 次、业务写入 21 次。启用后，模型从 153 次调用降至 132 次，总 Token 从 153,459 降到 132,534，减少 **13.6%**。其中 21 对的前序操作记录一致，三次跨页比较仍由模型作答。[查看逐项明细和实验边界](comparisons/receipts.md)。

在「多模态模型 → 智能切换」里勾选「回执核对一致时由本机整理答案」，或使用 `--finish-from-receipt`。默认关闭。遇到额外验收条件、字段不一致或不支持的任务，继续由模型规划。

## 查询订单时，哪些信息会进回放？

点「全部示例 → 试一试 → 只查物流状态」。先点「核对指令」，可以看到本次只读取 QY-1042 的状态。运行后应看到“派送中”。再试“看看 QY-2208 什么时候到”，只会返回预计送达日期。

普通物流查询只读状态和预计送达日期。预置的「查询物流」还明确要求取件码，所以该模拟号码会进入回放。商城里的编号和号码均为虚构，请勿填写真实订单信息。单独贴一个编号、明确说不查或同时提交多笔编号，都不会启动订单查询。

## 只查价，能否避免加购？

在工作台点「全部示例 → 试一试 → 只查价」，或者输入“只查价：2 件青湖水壶，合计不超过 250 元”。点「核对指令」，确认操作范围为只读查价。用本地规则运行，单价 129 元，两件共 258 元，超过预算 8 元，购物袋保持为空。也可以在明确的单品加购指令预览里点「改成只查价」，只改草稿。

[逐步看查价过程](https://ddkk0759-ops.github.io/WebPilot/reliability.html#instructions?group=prices) · [切换日行包标价](https://ddkk0759-ops.github.io/WebPilot/reliability.html#instructions?group=prices&case=pack&pair=compare) · [查看容易误解的 12 对指令](https://ddkk0759-ops.github.io/WebPilot/reliability.html#instructions?group=intent)

## 地点查询 · V5

[换种说法](https://ddkk0759-ops.github.io/WebPilot/reliability.html#pages?study=phrasing)和[完整地点查询](https://ddkk0759-ops.github.io/WebPilot/reliability.html#pages?study=directory)展示两件不同的事。用户说「遇到布展中就直接说布展中」，模型能否理解条件？同一页上的四个地点都有「开放安排」，它会不会误入别家？在 24 个自建开发任务里，原版通过 12 个、误入 2 个，新版通过 24 个、误入 0 个。展开两边的动作和文字输入，可以逐项复查。[查看五个版本与评分限制](../reports/directory-v5/README.md)

换到[另外 8 张页面](https://ddkk0759-ops.github.io/WebPilot/reliability.html#pages?study=transfer)，初测只从 9/32 提升到 11/32。分析首末班、禁用按钮与名称重叠后，两次开发复测分别通过 28 和 32 题。[评分标准与全部轨迹](../reports/transfer-v5/README.md)保留了初测失败和后续调整。

[多日期时刻表](https://ddkk0759-ops.github.io/WebPilot/reliability.html#pages?study=timetable&pair=facts&layout=blocks&sample=0-2)把同一批问题换成三种排版。只改入口识别后，模型收图从 29 张降到 11 张，通过数却从 24 降到 22。再核对日期和表头，24 次均在两步内完成，模型调用从初测的 55 次降到 48 次，Token 从 54,885 降到 30,291。[三轮 72 份记录](../reports/timetable-v5/README.md)保留全部失败。后两轮是同题复测。

## 查一个字段时，能原样回答吗？

[自助机在哪儿？](https://ddkk0759-ops.github.io/WebPilot/reliability.html#decisions?study=lookup&start=live&pair=both&sample=terms-2-2) 红枫驿站写的是“B 区”。在本机模型的 24 道模拟资料页问题里，原版通过 9 题，加入格式纠错后通过 14 题，再核对标题、字段和值后通过 24 题。加上屏幕位置检查后仍全部一次通过。总调用从 76 次降到 24 次。适用范围是明确要求只读一个字段原文的简单页面。

在导览点「新版实验」第 9 项看[格式出错后的单步对照](../reports/format-retry-v5/README.md)，第 10 项看[四版完整记录](../reports/lookup-v5/README.md)。这些都是本机开发回归，不能直接推算真实网站上的成功率。

## 可靠性实验 · V4

**回答正确，过程中也可能多加了一次商品。** [对照同一次超时的两条轨迹](https://ddkk0759-ops.github.io/WebPilot/reliability.html#writes?case=backpack&condition=after&seed=2129&round=1)。两边都回答了 818 元，左边购物袋数量从 0 到 2、4，再改回 2。右边先读回执，只加了一次。对已生效却超时的 27 对模型任务，严格通过从 24 次增至 27 次。三个差异都来自同一背包任务和种子的重复试验。

- **直接看**　解压演示包后打开 `index.html` 或 `reliability.html`。在源码目录中，这两页都放在 `docs/` 下。无需安装依赖或登录 GitHub。
- **追一次中断**　[查看加购时服务退出的回放](https://ddkk0759-ops.github.io/WebPilot/examples/interrupted-v4.html)。实际使用时，在「运行记录」选择「提交待核对」，就能找到回执不完整的任务。重新运行会另开一个模拟商城。
- **看一次模型纠错**　[同一本未收录的书](https://ddkk0759-ops.github.io/WebPilot/reliability.html#pages?policy=answer&variant=absent&book=3091-425)，对比“停止”与“回答”。再看[输入框已填对时会不会误点提交](https://ddkk0759-ops.github.io/WebPilot/reliability.html#memory?study=guidance&seed=6151)。
- **查一笔金额**　[查看 6 步背包回放](https://ddkk0759-ops.github.io/WebPilot/examples/subtotal-v4.html)，第 5 步复用购物袋导航，第 6 步写明商品和小计。对应的[四配置实验](../reports/decision-v4/README.md)保留了最初未能核实的回答。
- **看一次正确停止**　[上限 318 元，最低价 319 元](https://ddkk0759-ops.github.io/WebPilot/examples/stop-v4.html)。第 1 步由本机模型选择背包分类，第 2 步由程序再次核对列表后停止。没有加购，任务保留为未完成。
- **查一次错点**　[固定接驳车页面，切换要找的线路](https://ddkk0759-ops.github.io/WebPilot/reliability.html#pages?study=rows&scene=route-0-0&target=unavailable)。可以分别看模型原提议和程序的事后核对。
- **动手试**　在[本机工作台](#已配置的-mac)中输入“加购两件青湖水壶，共 250 元以内”，先核对指令，再用本地规则运行。合计 258 元超出上限，应该停止且没有写入。改成 258 元即可对照。
- **试一个含糊的预算**　输入“加购两件青湖水壶，250 元以内”，点「核对指令」。按合计最多 250 元，按单价两件最多 500 元。选择后只修改草稿，仍由你决定是否运行。
- **看一次按钮复测**　[比较英文按钮的操作和奖励](https://ddkk0759-ops.github.io/WebPilot/reliability.html#cost?study=mini&mcase=click-button&mseed=7307)。大小写和部分遮挡的修正使同一批 40 个 MiniWoB++ 任务从 37 个通过变为 40 个通过。复测使用已看过的题，不能当作陌生网站的成功率。
- **看证据**　[实验设计与复现命令](reliability.md)区分模型、规则和人工构造样本。[2026 年调研](../output/research-2026/README.md)与[研究落地说明](../output/research-2026/implementation.md)列出论文、工程博客、改动和局限。

**早期实测结果**　在 8 个商城任务、3 个相同种子上，Qwen3-VL-4B 的自动组从初版 20/24 提升到改进版 24/24。[查看同一任务的版本变化](https://ddkk0759-ops.github.io/WebPilot/report.html#reports/lab-optimized/pair/lab-model.auto/lab-optimized.auto)。在改进版内部，按需截图与每步截图均通过 24/24，前者平均 Token 少 43.9%，平均用时少 38.8%。这是小规模模拟网站对照，不能推广到任意真实网站。

## 先看演示

**想快速了解项目，可以先看 [80 秒交互导览](https://ddkk0759-ops.github.io/WebPilot/) 或 [无声视频](https://ddkk0759-ops.github.io/WebPilot/demos/WebPilot.mp4)**。从一条自然语言指令开始，看模型如何定位橙色帐篷、记住另一页的优惠码，以及如何在预约满员后改期。后两章展示故障恢复和一组回答相同、判定不同的真实实验。为便于观看，导览只取实际运行的关键画面，并压缩了等待时间。

准备面试时，可用[一页项目简介](https://ddkk0759-ops.github.io/WebPilot/brief.html)快速复习技术方案和实测结果，也可下载 [A4 版 PDF](../output/pdf/WebPilot.pdf)。[项目讲解](interview.md)提供可核对数据的简历写法、三分钟演示顺序和技术追问。

下载或解压整个目录后，用浏览器打开 `docs/index.html`。每章都能跳到完整轨迹。也可在[回放列表](https://ddkk0759-ops.github.io/WebPilot/gallery.html)中按图像输入、重规划和决策策略筛选。以下回放可以独立打开，文件内含任务、动作前截图、控件定位、耗时、模型用量和核验结果。支持播放、拖动进度条、左右方向键和放大截图。无需启动服务或访问网络。

| 录制的任务 | 建议观察 |
| --- | --- |
| [看图选色](https://ddkk0759-ops.github.io/WebPilot/demos/color.html) | 商品页只有色样编号，查看截图输入和颜色回读 |
| [预约失败后改期](https://ddkk0759-ops.github.io/WebPilot/demos/booking.html) | 先提交周六场次，遇到满员后改选周日，并核对人数 |
| [跨标签页使用优惠](https://ddkk0759-ops.github.io/WebPilot/demos/coupon.html) | 在会员指南取得优惠码，回到商店后完成加购、用券和金额核验 |
| [用券时复用一次导航 · V4](https://ddkk0759-ops.github.io/WebPilot/examples/coupon-v4.html) | 第 6 步自动打开购物袋。在第 9 步的「上下文」中点击优惠码原文，回看第 2 步，再返回作答处 |
| [订单查询故障演练](https://ddkk0759-ops.github.io/WebPilot/demos/recovery.html) | 第 1 步超时、第 2 步重定位、第 4 步拦截循环、第 6 步拒绝过早作答 |
| [BrowserGym 多选提交](https://ddkk0759-ops.github.io/WebPilot/demos/miniwob.html) | 模型根据英文目标逐项勾选、提交，读取 MiniWoB++ 的终止奖励 |
| [图书馆同名书检索](https://ddkk0759-ops.github.io/WebPilot/demos/library.html) | 在商城之外的独立站点上，核对作者和分馆，逐字读取索书号 |
| [悬停展开菜单 · V4](https://ddkk0759-ops.github.io/WebPilot/examples/hover-v4.html) | 第 1 步悬停，第 2 步点击。同样是编号 1，菜单展开后指向的目标已经变了 |
| [自然语言加购](https://ddkk0759-ops.github.io/WebPilot/demos/custom.html) | 未指定任务编号，模型将 3 件青湖水壶加入购物袋，核对小计 387 元 |
| [纯视觉选色失败](https://ddkk0759-ops.github.io/WebPilot/demos/vision.html) | 与第一条选色回放使用相同目标和种子，模型反复选择「全部」，循环检测中止执行 |
| [AX 链接定位失败](https://ddkk0759-ops.github.io/WebPilot/demos/ax-link.html) | 能读到链接文字，候选表里却没有目标，结合[控件定位实验](https://ddkk0759-ops.github.io/WebPilot/targets.html#click-link/13/ax)检查原因 |

商城任务使用本机虚构的「栖野」实验站点。网页会随种子改变商品排列、价格、重量、色样位置、取件码、优惠码、加载延迟和欢迎弹窗。BrowserGym 任务运行在本机 MiniWoB++ 环境中。录制展示选定样本，完整成绩及失败记录见[实验报告](experiments.md)。

故障演练在真实浏览器内主动制造遮挡和节点替换，用规则规划器模拟重复动作与过早作答。它单独校验 8 步轨迹，不计入评测成绩。用 `.venv/bin/python scripts/recovery_demo.py --out my-recovery.html` 可复现。

[42 次故障对照](../reports/recovery/README.md)单独检查了重规划的影响。四种暂时故障中，重规划上限从 0 改为 2 后，通过数从 0/12 变为 12/12。重复入口持续存在时两组都停下了。浏览器在 15 次双候选干扰期间记录到 0 次入口点击。

## 参考与边界

项目参考了 [Browser Use](https://github.com/browser-use/browser-use) 的浏览器智能体方向、[BrowserGym](https://github.com/ServiceNow/BrowserGym) 的环境接口和 [WebArena](https://github.com/web-arena-x/webarena) 的多步任务评测思路。商城、工作台和执行闭环由本仓库实现。MiniWoB++ 经 BrowserGym 的实际环境获取奖励。本仓库未部署 WebArena，未复用用户的浏览器档案或登录态。

MiniWoB++ 示例画面和英文任务来自[固定版本的本地环境](https://github.com/Farama-Foundation/miniwob-plusplus/tree/7fd85d71a4b60325c6585396ec4f48377d049838)。随附[上游许可与署名](../src/webpilot/web/static/previews/MiniWoB-LICENSE.txt)。
