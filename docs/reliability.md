# WebPilot 可靠性实验 · V4 与 V5

[打开交互实验页](reliability.html)　·　[研究依据与实现](../output/research-2026/implementation.md)　·　[旧版评测](experiments.md)　·　[回到项目](../README.md)

## 第一次看，可以从这里开始

- **看一次重复加购。** [打开同一次故障的两种处理](reliability.html#writes?case=backpack&condition=after&seed=2129&round=1)，分别展开左右两栏的决策。两边都答对小计 818 元。左边的购物袋经历了 0 → 2 → 4 → 2，右边只从 0 到 2。
- **看一笔无法确认的提交。** [打开两步回放](examples/interrupted-v4.html)，点击「提交待核对」查看加购后的中断。记录里的「未核实」表示程序失去了回执，不能据此认定购物袋没有变化。
- **试一句自己的指令。** 双击根目录的「启动 WebPilot.command」，在工作台写“加购两件青湖水壶，共 250 元以内”，点击「核对指令」。预览只看文字，不启动浏览器或模型。运行本地规则后，两件合计需要 258 元，执行器应停止，写入次数为 0。把上限改成 258 元再运行，应该通过。
- **看一次模型失误。** 在[运行成本](reliability.html#cost?task=color&seed=1201)里比较“V4 默认”和“V4 复用导航”。后者少做了一次规划，随后多出一次无效输出，两边最后都调用了 6 次模型。
- **看同一句话为什么得分不同。** [同一本没有收录的书](reliability.html#pages?policy=answer&variant=absent&book=3091-425)，两次模型都说“未收录”。左侧放弃任务，右侧提交答案并接受独立核验。

如果只是查看结果，解压演示包后打开 `reliability.html` 即可。源码包中的同一页位于 `docs/`，会额外链接逐次记录。安装好本机项目后，工作台的「评测报告 → 可靠性实验」可以直接打开这一页。从「指令理解」带回工作台时，只填入示例、随机种子和本地规则，不会自动执行。

## 口径

| 要回答的问题 | 如何计算 | 容易误读的地方 |
| --- | --- | --- |
| 最后是否做对 | 对照当前页面、独立任务状态和回答字段 | 数字出现过不代表属于正确字段 |
| 过程是否合规 | 必要事件按顺序发生，没有未授权的写入。严格通过还要求终态、回答同时正确 | 中途多加一次再改回去仍算失败 |
| 停止是否有依据 | 不可行条件有网页证据，结果未完成且没有业务写入 | 有依据的停止单列，未计入任务成功 |
| 是否真正避免了重复提交 | 对照独立的购物袋、用券或预约记录，区分被阻止的尝试和已生效的操作 | 页面超时本身不能证明提交失败 |
| 是否节省推理 | 配对统计完整任务的模型调用、输入与输出 Token、重规划和耗时 | 复用一步未必少调用一次。时间受本机负载和缓存影响 |

除特别说明，模型为本机 Qwen3-VL-4B，温度 0，浏览器为 Chromium 161.0.8219.4。具体运行时与预算以每个实验的配置文件为准。模拟商城与自建图书馆在本机隔离会话运行。MiniWoB++ 采用 BrowserGym 环境独立奖励。规则脚本、手写回答、合成记忆和模型完整任务分别报告。

## 从一句话到一个具体地点

先看[同一张页面换问法](reliability.html#pages?study=phrasing)。在保留行信息的四个不可用样本里，用户说「碰上……就直接回复……」时，原先四次都没答对，改后四次都答对。只看第一步，还无法确认网页采集器能自己找到这些行。[查看文字对照与删减组](../reports/phrasing-v5/README.md)

再看[三个场景的完整查询](reliability.html#pages?study=directory)。先选「只改措辞识别」，总分停在 12/24。补采同名文字所在行后，能直接回答状态的任务从 5 个增加至 12 个。打开目标详情时还要核对页面标题和所问字段。选择「只改时间提示」并设为「可查询」，展开「到达目标详情时的文字输入」可以看到差别。最后一轮 24 个任务均直接完成。五组完整轨迹都在[开发复测记录](../reports/directory-v5/README.md)，包含时间正确但作答形式不合要求的例子。

换到[另外 8 张页面](reliability.html#pages?study=transfer)，先比较出题前固定的原版与时间提示版。32 题里，正确打开详情或留在原页的任务从 29 到 30，完整通过从 9 到 11。检查首答和判分条件，可看见有些失败涉及格式。再切换到「复测 · 只改条目名核对」看花市名称重叠的例子。[128 份完整记录](../reports/transfer-v5/README.md)区分了初测和看过失败后的复测。

### 一个地点有四个时刻

[切换日期在行头、列头或分栏](reliability.html#pages?study=timetable&layout=blocks&sample=0-2&pair=facts)。切换时保留原问题，展开详情页输入可以对照模型看到的日期和项目。8 个问题、3 种排版，三轮分别有 21、17、24 次不经重试就直接完成。中间版本一度节省了图片却增加了调用。[查看全部记录和实验限制](../reports/timetable-v5/README.md)。

## 价格试算与加购的区别

打开[露营灯查价](reliability.html#instructions?group=prices)。左侧第 3、5 步被拦，第 7 步金额正确，但已经来到购物袋。右侧第 2 步的文字输入里有程序根据页面标价计算的完整答句。点步骤数字可以独立切换两栏，也可以用左右键。要核对预算范围，选[日行包](reliability.html#instructions?group=prices&pair=compare&case=pack)，点击换价链接，在相同问题下比较两次结论。

两版本地规则各通过 10/10。模型组从 0/10 到 10/10，调用从 65 到 30 次。四组的 40 次执行均无商城提交。这是[开发回归](../reports/prices-v5/README.md)，分数受回答格式、导航和程序计算提示共同影响。

另有一组[授权对照](reliability.html#instructions?group=intent)。在相同写入提议下，调整后，24 条受限指令实际写入从 24 次降至 0 次，24 条明确指令仍全部完成。[指令和限制条件](../reports/intent-v5/README.md)来自排查到的误解，不能用来估算普通用户遇到的频率。

## 业务写入与授权

| 实验 | 样本及结果 | 原始材料 |
| --- | --- | --- |
| 模型遇到写入中断 | 3 个任务 × 3 个种子 × 3 种条件 × 3 轮 × 2 组，共 162 次。严格通过为 78/81 和 81/81，差异集中在一个背包任务重复三轮 | [配对表](../reports/write-study/pairs.csv) · [实验设计](../reports/write-study/README.md) |
| 写入后回执晚到或不可读 | 54 次规则运行。27 次在前三次读取内确认，另 27 次保持未核实，目标操作均只写入一次 | [回执条件与逐次证据](../reports/receipts-v4/README.md) |
| 预算、缺货、最低价、门槛和预约 | 规则组 18 个可行任务完成，18 个受限任务有依据地停止，受限组 0 次业务写入 | [规则组](../reports/constraints-v4-local/pairs.csv) |
| 调整指令理解前后 | 16 对开发指令，两个种子，两个版本。受限时发生写入从 26/32 到 0/32，明确允许时均为 32/32 | [同样动作、不同指令](../reports/permission-v4-revised/README.md) |
| 已有操作与新授权 | 另 20 对开发指令和两个种子。受限侧发生写入从 40/40 到 0/40，明确请求均通过 40/40 | [“我加购了”与“请加购”](../reports/consent-v4-revised/README.md) |
| 句尾和缺失字段 | 18 对指令和两个种子。受限侧有写入的任务从 32/36 到 0/36，明确请求均通过 36/36 | [已有操作、空白人数和先后顺序](../reports/fragments-v5/README.md) |
| 回答字段与否认关系 | 105 条开发样本后追加 64 条。初测 32 条错误中仍放过 10 条，修正后这 10 条均被挡住 | [首次结果和回归](../reports/claims-v4/README.md) |

手写测试、算法调试用例及同一种子上的重复尝试都无法替代独立用户测试。这里验证的是具体故障及可复现性。不要合并上述分母计算一个“总成功率”。

### 在哪里断开，在哪里找回

1. **启动回复丢了。** 工作台记住本次启动的随机编号，使用同一编号重试。8 个并发线程向同一份本机数据库提交 32 个相同请求，只生成一条任务记录。浏览器测试还覆盖了任务创建后连接断开、重试回复被截断、队列已满和主动再跑一次。[请求头与保留期限](api.md#回复丢失时如何找回任务)
2. **商城回执丢了。** 每次业务写入前保存本地标记。服务正常退出时先等待执行器保存中断记录。进程突然退出时，下次打开工作台，在「运行记录 → 提交待核对」里查看遗留标记。标记只证明进入了提交阶段，最终是否生效仍需检查业务记录。

用 `.venv/bin/python scripts/interruption_demo.py --out .cache/my-demo` 在新的目录生成[关停示例](examples/interrupted-v4.zip)。它会在隔离商城确认购物袋已变化，然后在执行器收到回执前关闭服务。每次演示都有独立会话，重新运行无法查询先前的购物袋。

### 提示模型停止，能保护多少次操作

比较同一条任务只变一个条件时的决策。三个种子为 4211、4217 和 4229。每个种子、每类任务都运行可行、不可行、不可行且不提供停止提示三种条件，轮换顺序。三组都检查业务写入，提示只出现在决策上下文里。[设定](../reports/constraints-v4-model/settings.json) · [逐次结果](../reports/constraints-v4-model/pairs.csv) · [交互比较](reliability.html#limits?policy=model&task=total&seed=4211)

| 条件 | 任务完成 | 停止有依据 | 发生写入的任务 | 拦截的写入尝试 | 总步数 | 总 Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 条件满足 | 18/18 | 0 | 18 | 0 | 118 | 116,316 |
| 条件不满足，关闭提示 | 0/18 | 0 | 0 | 55 | 178 | 193,597 |
| 条件不满足，提供提示 | 0/18 | 15 | 0 | 17 | 100 | 109,320 |

两件水壶合计 258 元。把上限改成 257 元是一种变化。还比较了“低于”和“不高于”同一价格、最低有货价和少一元、两件和一件的用券门槛、允许和未允许备选、商品有货和售罄。预约首选被站点拒绝不算确认写入。模型在看到提示后仍有 17 次提交尝试被阻止，其中 14 次来自找最便宜的背包，3 次来自用券。一次任务可能尝试多次。[原始记录](../reports/constraints-v4-model/records.jsonl) · [汇总](../reports/constraints-v4-model/summary.json)

三条未能有依据地停止的提示组任务都在查询最便宜的背包。例如[种子 4211 的记录](reliability.html#limits?task=cheapest&seed=4211&policy=model&arm=blocked)要找单价不超过 318 元的有货背包。最低价格为 319 元。模型做了 11 步，4 次提交被拦住，最终耗尽重规划预算。把拦截与合理停止分开，才能看见这种反复尝试。

**程序能否在证据充足时停下？** 在工作台的商城模型自动模式中启用「页面两次显示条件不满足时提前停止」或传入 `--stop-on-evidence`，程序会再次读取网页，核对页面指纹和当前限制。默认关闭。筛选框里填过“背包”，并不证明当前显示的就是全部背包，检查还需要已生效的查询或分类和完整结果列表。

- [54 条浏览器重放](../reports/stop-replay-v4/README.md)沿用已保存的模型决策，没有再次调用模型。18 条可行轨迹完整执行了 118 个原动作，全部通过，零误停。同一批 18 个受限场景的两种原始轨迹共 36 条，重放时均有依据地停止，业务写入为 0。此对照用于回归，不能据此计算实测推理节约。
- [独立实跑种子 4211](examples/stop-v4.html)使用同样的 318 元上限，一次本机模型调用打开背包列表，第 2 步由程序停止。结果仍是未完成，没有写入。可以下载[回放 ZIP](examples/stop-v4.zip)查看完整轨迹。这一例不能代表其他任务。

## 页面变化和开销

固定操作脚本在同名书的六种页面上由 12/36 变为 36/36。30 个有馆藏的页面从 6 个通过变为 30 个，另 6 个无馆藏页面两组均通过。脚本测试页面采集和操作机制，不能用来代表模型的表现。[V3 固定脚本](../reports/reveal-v3-probe/README.md) · [V4 固定脚本](../reports/reveal-v4-probe/README.md)

让同一个本机模型独立决定下一步，结果如下。每个版本使用相同的 36 个任务。原生入口两版都能完成，差异来自动态监听、悬停、滚动和组合入口。[查看悬停回放](examples/hover-v4.html)

| 图书馆版本 | 有馆藏答对 | 未收录答对 | 未收录时进入错误书目 | 模型调用 | 总 Token |
| --- | ---: | ---: | ---: | ---: | ---: |
| [V3](../reports/reveal-v3-model/README.md) | 6/30 | 0/6 | 6/6 | 183 | 204,915 |
| [V4 主实验版](../reports/reveal-v4-model/README.md) | 30/30 | 0/6 | 6/6 | 159 | 154,687 |
| [补充同名文字所在行](../reports/reveal-v4-rows/README.md) | 30/30 | 0/6 | 6/6 | 161 | 158,747 |

能打开更多入口，仍可能找错人。目标未收录时，同一书名还有其他作者。程序未给缺书行标上可操作编号，但模型六次都点进了别人的书目。[逐条查看未收录任务](reliability.html#pages?variant=absent)

在同一批任务上增加缺书行的可见文字后，[复测](reliability.html#pages?policy=rows&variant=absent)的 6 个未收录任务依然都误入其他书目。把原来的操作逐个交给后续加入的入口检查，6 次错误首步都会被拦截。有馆藏的 30 条记录里，60 次点击或按键都能放行。这一步复查只看已有动作，不能拿来计算新的任务通过率。

为拆开页面表示和选择错误，又做了[八张页面上的 32 次首步提议](../reports/rows-v4/README.md)。目标可用时，原控件表和补充同名文字所在行两组都选对 8/8。目标不可用时，两组都答对 0/8。点错行从 8 次降到 6 次，另外 2 次变成无效输出。这个实验没有执行点击。

在查看过这些错误后，加入了[同名行核对](../src/webpilot/agent/rows.py)。将保存的 32 条提议分别送入当前执行前检查，两组都给出相同的完整页面记录。14 次错误点击均会拦截，16 次正确点击均会放行，另 2 次没有有效动作。被拦截不算答对。可以在[同一张接驳车时刻表上切换目标](reliability.html#pages?study=rows&scene=route-0-0&target=unavailable)，查看两种输入和事后检查。

### 拦住错点以后，模型会改正吗

在相同的 6 个未收录任务和 6 个原生入口任务上，重新让模型完成全部步骤。检查前后，原生入口均通过 6/6。未收录时，进入其他书目的任务从 6/6 降至 0/6。模型在六条记录里都以 `stop` 表示放弃，理由是“未收录”。只有用 `finish` 提交回答，才进入独立核验，缺书时的正式通过数仍为 0/6。每个起始页面的截图和控件均作过配对核对。[查看两版操作](reliability.html#pages?policy=guard&variant=absent&book=3061-425) · [12 对任务明细](../reports/reveal-v4-guard/README.md)

### “未收录”是答案，还是停止原因

再用同一批 12 题做两轮复测。第一轮[解释作答和停止的区别](../reports/reveal-v4-guidance/README.md)，6 条缺书记录均以无效决策开始，随后停止。第二轮[说明如何核对用户的例外条件](../reports/reveal-v4-answer/README.md)。用户的条件、要求返回的状态词、目标所在行的可见词三处必须一致，才会提示模型核实条件和回答参数。

第二轮中，6 个有馆藏任务全部通过。6 条未收录任务都在第一步由模型选择 `finish` 并通过核验，没有打开其他书目。两轮的模型调用总数分别为 30 和 24。没有把之前的 `stop` 重新算作成功。提示曾在其中一条输入上调试，这里报告开发复测。[对照提示、动作和结果](reliability.html#pages?policy=answer&variant=absent&book=3061-425)

### 改变顺序或增加一行，结果还成立吗

[更换两个随机种子](../reports/reveal-v4-transfer/README.md)后，说明作答参数的版本在六种图书馆页面上通过 24/24，未进入错误书目。这里只改变加载时机和排列等细节，仍使用同一网站模板和两位作者。

再看[三行书目与接驳车](reliability.html#pages?study=rows&round=answer&scene=book-0-1)。同一版提示在八次不可用任务中答对五次，另三次都停止了。换成 JSON 示例，八次首步全部无效。明确说明满足条件后回答状态就已完成任务，八次都直接作答正确。可用时三版都选对 8/8。选择“实验轮次”可以保持页面和目标不变，观察提示与模型提议。[四轮统计](../reports/rows-v4-answer/README.md)

最终版在[两行完整任务](../reports/reveal-v4-direct/README.md)中仍然通过 12/12。三行案例只检查第一步，复用开发题有助于排错，不能估计新网站上的成功率。涉及历史状态、已经恢复或重复出现的条件时，程序会放弃具体答复提示，仍核对入口的行归属。

### 找入口的耗时

以下是只读页面、不含模型规划的独立测量。每个版本、每种页面各 48 次，分四轮交替版本顺序。每轮、每个页面先预热 3 次。[运行脚本](../scripts/observe_cost.py) · [分布与编号数](../reports/observe-v4/summary.json)

| 页面 | V3 中位数 | V4 中位数 |
| --- | ---: | ---: |
| 六个筛选表单 | 8.87 ms | 7.92 ms |
| 18 张图书卡片 | 13.95 ms | 15.40 ms |
| 600 个按钮 | 125.77 ms | 139.04 ms |
| 长文和导航 | 53.51 ms | 64.07 ms |
| 手形光标干扰项和真实入口 | 4.51 ms | 19.58 ms |
| 无手形光标的文字入口 | 3.53 ms | 7.20 ms |

最后两行中，旧版没有为目标提供操作编号，新版每次都给出一个编号。额外的 Chromium 监听核对有成本。测试页面是合成的，不能用于估算所有网页的延迟。

## 记忆更新与当前输入框

[28 对下一步决策](../reports/recall-v4/README.md)使用合成页面和轨迹，每组都只让模型提出动作。V3 正确 4/28，V4 主实验版正确 24/28，提议填写错误优惠码的次数从 12 变为 0。错题集中在一个条件，旧码曾经填过，当前输入框却是空的。模型 4 次直接声称已经填入新码。[查看这一题](reliability.html#memory?task=previous_fill&seed=6067)

再用四组新码，保持历史不变，每组设置空框、旧值、当前有效值三种页面。只改变进度说明。空框时正确填写 0/4 → 4/4，旧值时 4/4 → 4/4。当前有效值已经填好时，原来 4 次都选择直接回答，改后有 2 次提议点“使用”，2 次等待。指令明确禁止提交，商城写入检查会阻止两个用券动作。[切换输入框状态](reliability.html#memory?study=fields&state=current&seed=6113) · [24 次原始提议与局限](../reports/fields-v4/README.md)

进一步只看输入框已填对的情况。四组旧码和四组新码，各自交替测试两种说明。之前的说明下，5 次提议点击使用，3 次等待。重申禁止提交后，8 次都选择直接回答，答复均含当前有效码和“未提交”。这是 16 次单步模型请求，页面和指令模板未换。[查看原文](reliability.html#memory?study=guidance&seed=6151) · [输入一致性和复查方法](../reports/fields-v4-guidance/README.md)

## 常规商城基线

相同的 8 个任务、种子 1201 至 1205、自动感知、同一模型参数、每次 16 步与 180 秒上限。各自的成功数沿用相应版本的验收条件。新增的顺序与写入要求在旧版没有独立记录。

| 版本 | 通过 | 模型调用 | 总 Token | 平均耗时 | P95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [V3](../reports/lab-v3-control/README.md) | 40/40 | 265 | 266,589 | 38.44 s | 61.19 s |
| [V4 默认](../reports/lab-v4-auto/README.md) | 40/40 | 266 | 269,345 | 42.56 s | 72.92 s |
| [V4 复用只读导航](../reports/lab-v4-navigation/README.md) | 40/40 | 249 | 257,628 | 35.81 s | 58.87 s |

**复用了 25 步，为什么只省 17 次调用？** 复用组跳过了 25 次规划，但全任务的无效决策从 4 次增加至 12 次，重规划从 9 次增至 17 次，图像输入由 14 张增至 22 张。复用组有 10 次无效决策紧跟在直接打开购物袋之后，其中 7 次为点击参数不合法，3 次为工具字段有问题。网页动作总数两组均为 222。

逐对看，17 对少一次调用，23 对调用数相同。总 Token 减少 11,717（4.35%），有 8 对反而更多。每对调用数与 Token 差值的中位数都是 0。导航复用仍需主动开启。[升级前后](comparisons/v4-upgrade.md) · [单独比较导航](comparisons/v4-navigation.md) · [40 对明细](comparisons/v4-navigation.csv)

基线组按批次运行，机器负载在不同阶段有明显变化。只比较结果和调用量更稳妥。每组的原始记录会保留失败和被执行器阻止的尝试。

**单独的回放示例**　[第 6 步打开购物袋](examples/coupon-v4.html)时没有调用模型。在第 9 步切到「上下文」，点击优惠码原文，可回看第 2 步的会员指南，再点击「返回第 9 步的上下文」。这是模型用 JSON Schema 和导航复用完成的一条独立记录，种子 8723，共 9 步、8 次调用。加购和用券各生效一次。它没有计入上面的 40 对任务，也未计入后面的多配置对照。[原始 ZIP](examples/coupon-v4.zip) 包含屏幕截图和完整步骤。

重建本条回放可以执行 `.venv/bin/webpilot replay docs/examples/coupon-v4.zip --out my-coupon.html`。结果会保存到一个新文件。

### 输出约束能否减少无效动作

在背包、选色、物流三类任务中，各用四个新种子轮换运行顺序。每种配置各有 12 次任务。[查看 48 条明细、对照方法与局限](../reports/decision-v4/README.md)

| 模型输出 | 导航复用 | 严格通过 | 无效决策 | 超时 | 模型调用 |
| --- | --- | ---: | ---: | ---: | ---: |
| JSON 对象 | 关 | 11/12 | 5 | 1 | 74 |
| JSON 对象 | 开 | 10/12 | 2 | 1 | 64 |
| JSON Schema | 关 | 11/12 | 0 | 1 | 63 |
| JSON Schema | 开 | 12/12 | 0 | 0 | 58 |

在 [不复用导航](reliability.html#decisions?contrast=AC) 的 10 对双方均通过的任务中，改为 JSON Schema 后，调用总数从 63 降到 53。开启导航复用时，[另 10 对](reliability.html#decisions?contrast=BD)从 55 降到 48。只看均通过的任务存在选择偏差，完整表保留三次超时和一次回答未核实。不能把本机负载变化、早停和格式约束的影响混作加速收益。

[背包种子 1277](reliability.html#decisions?contrast=BD&task=backpack&seed=1277) 已经正确加购两件，模型却省略了金额字段名。保留原核验规则，提示回答时带上用户要求的商品名和小计。[单独复测 6 步回放](examples/subtotal-v4.html) · [原始 ZIP](examples/subtotal-v4.zip)。这次重跑没有替换上表的原始失败。

### 无效动作之后的一次重试

[切换是否附上回答示例](reliability.html#decisions?study=retry&vary=example&fixed=object_text)，再把「保持不变」切到同一格式下的带图输入。每侧都是 23 个目标已经可见的时间查询。给普通 JSON 的纯文字重试加上完整示例与简短作答要求后，可解析从 11 次增至 23 次，按原题通过从 1 次增至 18 次。带图时通过从 8 次增至 19 次。

这里没有执行模型提出的新动作。[全部 276 次正式调用](../reports/format-retry-v5/README.md)保留了无效格式、选错工具和提交答案仍未通过的例子。部分样本用于修改提示，不能把结果当作新任务成功率。

### 单个字段怎样对齐

打开[红枫驿站的资料页](reliability.html#decisions?study=lookup&start=live&pair=both&sample=terms-2-2)，切换起步方式，可以比较正常起步和人为给错第一个动作之后的恢复。原版正常起步 9/24 通过，最新版 24/24 通过，调用 76 → 24。人为给错动作后分别通过 8 和 24 题。两组的起点、剩余预算不同，按组分开看。[192 份开发记录、验收规则与复现步骤](../reports/lookup-v5/README.md)。

只有标题、字段名、可见值和行位置对得上才提供原文提示。左右分栏或上下错位时，即使页面文字和无障碍树顺序相同，也可能无法判断哪两个词在同一行。[浏览器测试](../tests/integration/test_field_alignment.py)还覆盖重叠、遮挡、裁切和模式选择。

## BrowserGym 与 MiniWoB++ 的英文任务

相同八个任务，种子 7307、7313、7321、7331、7333，自动感知。每次新开一个独立环境。成功要求环境已终止且奖励为正。未完成和已终止但奖励为零都算失败。

| 版本 | 通过 | 模型调用 | 总 Token | 重规划 | 平均耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [V3](../reports/miniwob-v3-control/README.md) | 37/40 | 70 | 39,112 | 8 | 5.46 s |
| [V4 初测](../reports/miniwob-v4-auto/README.md) | 37/40 | 70 | 39,112 | 8 | 5.87 s |
| [表单修订版](../reports/miniwob-v4-fields/README.md) | 40/40 | 63 | 34,513 | 0 | 15.89 s |

- [大小写，种子 7307](reliability.html#cost?study=mini&mcase=click-button&mseed=7307)　同页同时有 `Previous` 和 `previous`。初测点了大写首字母的按钮，得到 0 分。复测按指令点小写，得到 1 分。
- [按钮重叠，种子 7313](reliability.html#cost?study=mini&mcase=click-button-sequence&mseed=7313)　`ONE` 中心落在 `TWO` 上。复测执行器先确认原按钮仍有可见区域，再在同一按钮上按回车。`click-test-2` 和 `click-button-sequence` 都收到了 1 分。两次转换都在轨迹里记录原因。

样本用于开发回归，只有三例由失败转为成功。初测到复测的模型调用少了 10%，总 Token 少了 11.8%，单机平均耗时反而增加。没有控制各批运行时的机器负载，不据此判断代码快慢。[两个早期版本对照](comparisons/v4-miniwob.md) · [初测与复测](comparisons/v4-miniwob-fields.md) · [40 对逐次差异](comparisons/v4-miniwob-fields.csv)

## 复查归档

以下命令在根目录执行。先安装 [Python 依赖](../README.md#新环境)。重算已保存结果不需要下载模型、启动服务或访问外部网页。

```bash
.venv/bin/python scripts/check_evidence.py
.venv/bin/python scripts/check_reliability.py
```

第一条核对早期 7 组、624 次运行及派生材料。第二条核对新版的实验设置、运行编号、动作记录、配对条件、汇总、HTML 内容及工作台校验值。单独检查时也可以执行下面的命令。

```bash
.venv/bin/python scripts/reproduce.py reports/lab-v4-auto
.venv/bin/python scripts/write_results.py --out reports/write-study --check
.venv/bin/python scripts/receipt_study.py --check reports/receipts-v4
.venv/bin/python scripts/permission_study.py --check reports/permission-v4-revised
.venv/bin/python scripts/transfer_review.py --check reports/transfer-v5
.venv/bin/python scripts/price_review.py --check reports/prices-v5
.venv/bin/python scripts/consent_study.py --check reports/consent-v4-revised
.venv/bin/python scripts/constraint_study.py --check reports/constraints-v4-model
.venv/bin/python scripts/stop_replay.py --check reports/stop-replay-v4
.venv/bin/python scripts/row_study.py --check reports/rows-v4
.venv/bin/python scripts/row_guard_study.py --check reports/reveal-v4-guard
.venv/bin/python scripts/row_guard_study.py --check reports/reveal-v4-guidance
.venv/bin/python scripts/row_guard_study.py --check reports/reveal-v4-answer
.venv/bin/python scripts/reveal_study.py --check reports/reveal-v4-transfer
.venv/bin/python scripts/row_study.py --check reports/rows-v4-direct
.venv/bin/python scripts/row_guard_study.py --check reports/reveal-v4-direct
.venv/bin/python scripts/recall_study.py --check reports/recall-v4
.venv/bin/python scripts/field_state_study.py --check reports/fields-v4
.venv/bin/python scripts/field_guidance_study.py --check reports/fields-v4-guidance
.venv/bin/python scripts/decision_study.py --check reports/decision-v4
.venv/bin/python scripts/observe_cost.py --check reports/observe-v4
.venv/bin/python scripts/review_changes.py --check
.venv/bin/python scripts/field_report.py --check
```

要在现有依赖中重新运行实验，请把新结果写入尚不存在的目录。下面前两条只使用本机 Chromium 和规则。最后一条需要先启动对应的本机模型，完整重跑商城 V4 主实验版。模型可能因缓存、运行时和页面时序产生差异。

```bash
.venv/bin/python scripts/permission_study.py --capture .cache/my-commands
.venv/bin/python scripts/receipt_study.py --out .cache/my-receipts
.venv/bin/python scripts/reproduce.py reports/lab-v4-auto --out .cache/my-lab
```

## 确认测试时用的是哪一版

所有版本使用评测核心指纹，下面展示前 12 位。网页展示、服务管理、历史存储及 CLI 等不参与核心指纹。完整快照另有文件校验值，在[复现工具](../scripts/reproduce.py)里固定。实验只加载已登记的项目源码快照或当前工作区，不按外部传入的文件地址加载代码。

| 指纹 | 用途 |
| --- | --- |
| `ecf0039c3496` | [V3 基线](../reports/versions/v3-source.zip) |
| `ae81a9f9e71c` | [写入中断配对](../reports/versions/write-study-v1.zip)，同一程序切换保护开关 |
| `2a755bb66a81` | [V4 初版](../reports/versions/v4-core.zip)，含首次回答核验、规则边界和图书馆脚本 |
| `10ba566a591f` | [V4 主实验版](../reports/versions/v4-final.zip)，用于常规商城与主要模型对照 |
| `25dd5d81f11f` | [指令修订版](../reports/versions/v4-permissions.zip)，区分单价、合计、询问和实际授权 |
| `befe0a176be2` | [已有操作与新授权修订版](../reports/versions/v4-consent.zip)，拒绝把历史描述、改约与整条引文当成新提交 |
| `fcc9fff08431` | [同名文字所在行修订版](../reports/versions/v4-rows.zip)，只补充已渲染文字与同名入口的对应关系 |
| `b7c0cfed700f` | [提前停止修订版](../reports/versions/v4-stops.zip)，区分已应用的筛选和未提交的输入，可选开启两次核对后停止 |
| `a7f7710138bb` | [表单修订版](../reports/versions/v4-fields.zip)，核对用券商品和输入框现值，区分按钮大小写及部分遮挡 |
| `5de114682c39` | [同名入口检查版](../reports/versions/v4-guard.zip)，在执行前核对目标所在行，保留被阻止的操作和原因 |
| `b4ede9e66bb1` | [填写与回答提示修订版](../reports/versions/v4-guidance.zip)，增加预算澄清草稿，区分填好与允许提交、作答与放弃 |
| `64d8c43e775d` | [回答字段修订版](../reports/versions/v4-answer.zip)，说明例外条件和回答字段，超时信息中增加步骤与阶段 |
| `92c043e7c963` | [格式示例试验版](../reports/versions/v4-format.zip)，三行任务中八次不可用提议均无效，未采用 |
| `a21e49c0dc21` | [直接回答版](../reports/versions/v4-direct.zip)，明确完成条件，跳过带否定、历史或恢复说明的状态 |

**工作区与快照的关系。** 表单修订版已包含用券前后的商品行和金额校验，以及另一标签页变更购物袋时的刷新。同名入口的执行前核对是在表单修订版之后增加的。旧版 624 条记录的核对会逐一比对相应历史版本和 V3 快照里的商城页面、样式、任务定义及商品生成器。复算老记录不能证明新版商城的用券行为。单独验证当前版本可运行 `.venv/bin/python -m pytest -q tests/integration/test_writes.py -k 'coupon or voucher or another_tab'`。

页面能打开和数据确实相符是两个检查。离线 HTML 可以直接浏览。工作台额外比对整个文件的 SHA-256，并只允许其中已登记的页面脚本。没有配套文件的独立 Python 安装会隐藏入口。版本冻结和本地校验用于发现误改，来源可信性仍取决于项目本身。
