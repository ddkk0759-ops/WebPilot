<p align="center">
  <img src="src/webpilot/web/static/mark.svg" width="62" alt="WebPilot">
</p>
<h1 align="center">WebPilot · 多模态浏览器智能体</h1>
<p align="center">用中文给出目标，观察智能体如何操作 Chromium、处理意外、核对结果。</p>
<p align="center">
  <a href="https://ddkk0759-ops.github.io/WebPilot/"><b>80 秒在线导览</b></a>　·　
  <a href="https://ddkk0759-ops.github.io/WebPilot/changes.html"><b>页面变了，还能提交吗？</b></a>　·　
  <a href="https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/202/2/labels/4"><b>模型在哪一步填错了？</b></a>　·　
  <a href="https://ddkk0759-ops.github.io/WebPilot/WebPilot.pdf">一页简介</a>　·　
  <a href="https://ddkk0759-ops.github.io/WebPilot/WebPilot-demo.zip">离线演示包</a>
</p>

> “预约 2 个山野观星名额，首选周六 19:00，满员就改周日同一时间。确认成功后，告诉我场次和人数。”

[打开这次预约的回放](https://ddkk0759-ops.github.io/WebPilot/examples/confirm-v5.html)。第 5 步，页面提示周六已满。第 7 步，智能体在改约周日前再次请求确认。点开最后的回执，可以看到实际预约了哪一场。这里用的是模拟商城，确认由测试脚本代按。

WebPilot 用 **Python、Playwright 和 FastAPI** 实现异步执行与回放。智能体从页面正文、无障碍树和截图中获取信息，逐步规划操作。执行器在点击前重新定位目标，在提交后检查页面回执。无法独立确认的回答会标为 `unverified`，单独保留供复查。

[快速开始](#快速开始)　·　[运行与案例手册](docs/guide.md)　·　[架构](docs/architecture.md)　·　[API](docs/api.md)　·　[项目讲解](docs/interview.md)　·　[2026 年调研](output/research-2026/README.md)

![工作台左侧展示浏览器，右侧选择任务、策略和感知方式](docs/screenshots/workbench.png)

## 可以复查的问题

| 问题 | 现场看什么 | 证据和范围 |
| --- | --- | --- |
| 点过标题，为什么还是找不到链接？ | [在工作台展开区域](docs/guide.md#在折叠区里找链接)，查看每次点击之前显示的链接。另有[模型选择与失败记录](reports/panels-v11/selection.md)。 | 固定代码后，在两个 MiniWoB++ 导航变体的 [24 对新案例](reports/panels-v11/README.md)上，给本机 Qwen3-VL-4B 提供区域状态和下一步建议，正奖励从 9 增至 24，调用从 124 降至 67。相同题单上，纯规则也通过了 23 题。 |
| 日期和车间都对，为什么会抄错工位？ | [点掉“工种”试试](https://ddkk0759-ops.github.io/WebPilot/lookup.html)，看模型为何连续三次把钳工的编号给了木工。可下载当前表复查。 | [12 张留出合成表](reports/multikey-v9/README.md)上，程序按多个条件匹配整行，本机 Qwen3-VL-4B 选列，浏览器独立核验。四题都通过的表从 1 张增至 12 张，总 Token 减少 64.7%。原版首轮就答对的 14 题开销均有上升。 |
| 页面在点击前变了怎么办？ | [判断是否继续提交](https://ddkk0759-ops.github.io/WebPilot/changes.html)，再看[同一个座位有两个值时的三版记录](https://ddkk0759-ops.github.io/WebPilot/changes.html#duplicate/model/refresh)。 | [自建动态表单开发实验](reports/changes-v8/README.md)中，本机 Qwen3-VL-4B 在有明确答案时正确提交从 6/11 增至 11/11，在依据不足时误提交从 5/5 降至 0/5。停止的 5 题仍记失败。三版调用次数依次为 16、45、27。 |
| 两格都填对了，为什么还会失败？ | [停在第 4 步](https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/202/2/labels/4)，看看姓名被改成了什么。切到「逐项核对」看模型何时提交，或[亲手试填](https://ddkk0759-ops.github.io/WebPilot/forms.html#dev/202/2/practice)。 | 在 [MiniWoB++ 两项读表填表任务](reports/forms-v7/README.md)上固定实现后用 18 个新种子对照。加入标签推断、原文提示和提交前检查后，本机 Qwen3-VL-4B 的正奖励次数从 27/36 提升至 36/36，总 Token 减少 41.3%。 |
| 没有按钮，模型为什么还想点？ | [在同一张表上换个问题](https://ddkk0759-ops.github.io/WebPilot/grid.html)，对照原始页面、整理后的行列和每步回答。也可以[看一次错答与重试](https://ddkk0759-ops.github.io/WebPilot/grid.html#neighbor/holdout-3-0-0)。 | [24 道留出题](reports/grid-v6/README.md)直接提问时，本机 Qwen3-VL-4B 通过数从 0 增至 24，调用从 72 次降至 24 次，总 Token 减少 76.5%。题目来自 12 张自制静态表，原版的 72 次决策中有 71 次尝试点击。 |
| 表里有这个时间，就答对了吗？ | [交换西门和南门的末班时间](https://ddkk0759-ops.github.io/WebPilot/field.html)。找得到“21:40”，还要核对站名和列名。 | [72 个预设回答](reports/field-v6/README.md)中，16 个错误值有 12 个出现在正文里。按行列核验时，20 个正确值通过，16 个错误值被拒，36 个证据不足的案例保留为未核验。这里没有调用模型。 |
| 点击超时后，能再点一次吗？ | [对照两条都回答 818 元的轨迹](https://ddkk0759-ops.github.io/WebPilot/reliability.html#writes?case=backpack&condition=after&seed=2129&round=1)。一侧数量经历 0 → 2 → 4 → 2，另一侧只加了一次。 | [27 对模拟提交已生效却超时的模型实验](docs/reliability.md)中，严格通过从 24 次增至 27 次。三处差异来自同一任务和种子的重复实验。 |
| 已经有了回执，还要再问模型吗？ | [看第 4 步怎样核对物流状态](https://ddkk0759-ops.github.io/WebPilot/examples/status-v5.html)。最后一步由程序从重复读到的一致回执整理答案。 | [本地 Qwen3-VL-4B 的 24 对模拟商城任务](docs/comparisons/receipts.md)中，两组都通过 24 项。开启回执整理后总调用数从 153 降到 132，总 Token 减少 13.6%。此选项默认关闭。 |

数据来自不同版本的受控实验。每项都保留自己的题单、判定规则和失败记录。更多结果见[实验手册](docs/experiments.md)、[BrowserGym 对照](docs/guide.md#单独运行-browsergym-任务)和[原始报告索引](reports/README.md)。

## 快速开始

只看演示可直接打开[在线导览](https://ddkk0759-ops.github.io/WebPilot/)，或解压[离线包](https://ddkk0759-ops.github.io/WebPilot/WebPilot-demo.zip)后打开 `index.html`。在线页面展示已录制的运行过程，读表实验在浏览器内完成。两者都无需登录、下载权重或连接模型。

### 新环境

[下载源码 ZIP](https://github.com/ddkk0759-ops/WebPilot/archive/refs/heads/main.zip) 并解压，在项目根目录打开终端。需要 Python 3.11 至 3.14 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。以下命令使用 macOS 或 Linux 的路径。

```bash
uv sync --locked
.venv/bin/playwright install chromium --only-shell
.venv/bin/webpilot run --case booking --no-history
.venv/bin/webpilot serve --open
```

第三行用本地规则启动真实 Chromium，在模拟商城中完成上面的预约，不调用模型，也不写入任务历史。最后一行打开[本机工作台](http://127.0.0.1:8765/)。选择「预约观星活动」运行一次，就能展开每一步查看依据。Linux 系统依赖、Windows 路径和中文字体见[安装说明](docs/guide.md#新环境)。

还可以[安装本机 BrowserGym 环境](docs/guide.md#单独运行-browsergym-任务)，试一次「读表填写两项」。表格和表单的顺序不同。智能体须按标签填对两个值，提交后由第三方 MiniWoB++ 环境给分。[看两项任务的记录](reports/forms-v7/README.md)。

### 自己查一张表

装好 Chromium 后，试试[班车表](examples/shuttle.csv)。周六有两趟车经过西门口，方向不同，发车时间也不同。

```bash
.venv/bin/webpilot table --sample --field 末班车 --where 站点=西门口 --where 日期=周六 --ask
```

提示「方向」时输入 `返程`，得到 **18:20** 和所在的第 3 行第 5 列。输入 `去程` 则是 **18:45**。换成 `--csv examples/shuttle.csv` 可以读取文件。此命令使用明确的列名和条件，在本机查表，无需模型。[查看 432 个查询的验证结果](reports/table-v10/README.md)。

### 已配置的 Mac

双击 [启动 WebPilot.command](启动%20WebPilot.command)，或运行 `./scripts/start.sh --open`。用 `./scripts/start.sh --check` 查看依赖和服务状态。要使用本机 Qwen3-VL-4B，按[模型配置](docs/guide.md#模型配置)准备推理服务和权重。

## 运行一个任务

```bash
.venv/bin/webpilot preview --goal '加购两件青湖水壶，共 250 元以内'
.venv/bin/webpilot run --goal '只查价：2 件青湖水壶，合计不超过 258 元' --seed 42 --no-history
.venv/bin/webpilot run --case booking --replay my-booking.html
```

第一条只解析指令。第二条在商城里查价，不加购。第三条把预约过程保存成可离线打开的回放。更多示例见[任务列表](docs/guide.md#运行一个任务)、[Python 调用](docs/guide.md#python-调用)和[回放导出](docs/guide.md#运行记录与离线回放)。

## 对照实验

- **看实现**　从[执行循环](src/webpilot/agent/loop.py)进入[浏览器会话](src/webpilot/browser/session.py)和[结果核验](src/webpilot/lab/verify.py)，或看[从研究到实现](output/research-2026/implementation.md)。
- **看同一模型的变化**　运行 `.venv/bin/python scripts/grid_results.py`，从 240 条记录重新计算开发组和留出组的成绩。用[首轮输入校验](reports/grid-v6/README.md#对照记录里的输入)检查回放文字与原始摘要是否相符，无需下载模型。
- **看读表核验**　[两个西门都有末班车](https://ddkk0759-ops.github.io/WebPilot/field.html#repeat)，试着补充方向。查阅[多条件核验的 112 个案例](reports/matching-v6/README.md)和[命令行写法](docs/api.md#按多个条件核对同一行)。运行 `.venv/bin/python scripts/matching_study.py` 可用离线 Chromium 重放预设回答。
- **看模型开销**　[比较开关两组的 24 对记录](https://ddkk0759-ops.github.io/WebPilot/receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto)，或按[批量对照指南](docs/guide.md#批量对照)重跑。

## 质量检查

[GitHub 检查记录](https://github.com/ddkk0759-ops/WebPilot/actions/workflows/ci.yml)覆盖静态检查、浏览器集成、归档核验和打包。模型测试需要显式开启。见[本地测试与导览构建命令](docs/guide.md#质量检查)。

## 参考与边界

本地规则覆盖内置任务和部分中文变体。工作台面向模拟商城和配置好的 MiniWoB++。命令行读取外部站点需明确指定允许的 HTTPS 来源和模型策略，限获准的公开测试页面。请勿输入真实订单、账号或支付信息。默认不会把本机运行记录推送到 GitHub。

[外部访问限制](docs/guide.md#外部站点)　·　[第三方项目与许可](docs/guide.md#参考与边界)　·　[MiniWoB++ 上游许可](src/webpilot/web/static/previews/MiniWoB-LICENSE.txt)
