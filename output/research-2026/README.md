# WebPilot 研究笔记 · 2026 年的浏览器智能体还有哪些难题

[V11 区域导航研究](panel-navigation.md)追踪一次点击之后实际看见了什么。结合 ACL、EMNLP、ICML 2026 论文，以及 Chrome 和 Browserbase 团队的工程文章，分析反复切换区域与工具选错的问题。[24 对新案例的模型结果](../../reports/panels-v11/README.md)

2026 年 12 月 30 日　｜　[复现脚本](probes.py)　·　[实测记录](observations.json)　·　[项目原始评测](../../docs/experiments.md)　·　[读表实验](table-reading.md)　·　[何时需要澄清](clarification.md)　·　[从读表到填表](form-filling.md)　·　[点击前，表单变了](form-changes.md)　·　[多条件读表](conditional-lookup.md)

> 这是改动前的 V3 调研记录。[后续实现与复测](implementation.md)补充了三篇 ICML 论文（含一篇立场论文）、两篇 EMNLP 主会论文、一篇 EMNLP Findings 论文和 Temporal 的工程文章。可直接打开 [交互实验页](../../docs/reliability.html)，逐条核对实际操作。

> 文中标注的行号对应 [V3 源码包](../../reports/versions/v3-source.zip)，文件链接打开项目中现存的同名模块，方便比较改动。研究记录中的“当前”指调研时的版本。

**建议把下一版的核心问题定为「本地 4B 智能体遇到页面变化或超时，能否查明操作结果，避免多做一次？」** 项目已有按需截图、独立核验、真实浏览器回放和可控商城，能用同一笔业务的前后状态回答这个问题。先做动作结果核对和过程验收，再处理记忆过期、控件漏检，最后优化重复规划。

如果只读两篇，先看怎样把操作证据和终态分开评分，再看预约时条件变化和重试的处理。[WebArena-Pro §3.3](https://arxiv.org/pdf/2611.17955) · [OpenAI 的预约案例](https://developers.openai.com/blog/webmcp-with-dots)

## 一条通过的任务，为什么还值得改

[商城留出组第 2 条](../../reports/lab-holdout/trials.jsonl#L2)要求加购两件云杉日行包。它来自每步截图的 `fusion` 组，种子 19。我在全新 Chromium 会话中按原轨迹逐步重选同名控件，执行后读取页面上的购物袋计数。又在新会话中手工省略两步作对照。两个版本最终都通过独立核验，商品小计都是 ¥738。

| 原始步号 | 操作 | 复现原动作后的件数 | 手工省略重复和纠正动作后的件数 |
|---|---|---:|---:|
| 4 | 选择数量 2 | 0 | 0 |
| 5 | 加入购物袋 | 2 | 2 |
| 6 | 再次加入购物袋 | 4 | 跳过 |
| 7 | 查看购物袋 | 4 | 2 |
| 8 | 将数量改回 2 | 2，执行器报超时 | 跳过 |
| 9 | 提交答案 | 2，核验通过 | 2，核验通过 |

**这条轨迹同时暴露了两个问题。** 第一次加购改变了页面，第二次加购因此不属于同一页面指纹上的重复操作。随后调整数量时，界面已更新，执行器却报告超时。超时发生在纠正数量这一步，记录没有显示它导致了前面的重复加购。两次重放都使用固定动作，没有重新调用模型，也没有发生真实交易。

[商城脚本](../../src/webpilot/lab/static/app.js)（V3 第 111 行）会累加商品数量，修改数量又会重绘购物袋。[执行器](../../src/webpilot/browser/session.py)（V3 第 308 行）用原定位器回读选择项，[循环检测](../../src/webpilot/agent/memory.py)（V3 第 49 行）依赖页面指纹和动作签名。重绘可能使回读定位失效，具体超时点还需分阶段日志确认。另一个[优惠券样本](../../reports/lab-holdout/trials.jsonl#L7)连续点了两次“使用”，该页面只覆盖同一个券码。统计时要区分重复点击和重复产生业务效果。

## 先改哪里

### P0 · 让智能体知道动作是否已经生效

**执行端。** 在 [BrowserSession.execute](../../src/webpilot/browser/session.py)（V3 第 314 行） 和 [AgentLoop.drive](../../src/webpilot/agent/loop.py)（V3 第 176 行） 之间保留一条待确认操作。记录对象、用户要求的变化量、操作前可见值、预期回执和最近一次观察。把浏览器返回码与业务结果分开保存。

| 可见证据 | 下一步 |
|---|---|
| 对应商品、规格和数量增量已核对 | 继续查看金额，拦住重复加购 |
| 明确拒绝，例如首选场次已满 | 仅在用户允许的范围内改选 |
| 操作超时、只有总数、页面重绘或证据冲突 | 重新定位并只读查回执。仍不确定就停止并标记未核实，禁止盲目重提 |

现有填表回读、提交前约束和重定位继续用。只在可控站点支持时使用幂等键，让同一预约请求重试返回同一回执。普通网页上的客户端检查无法保证服务端只执行一次。

**验收端。** 在模拟商城独立记录每次实际写入，分开报告终态、必要顺序、额外副作用、答案。保留旧成功率供对照，另算所有必要条件都通过的严格成功率。示例任务“先查码再加购”只要求先后关系，允许走不同导航路径。目前 [visited](../../src/webpilot/browser/session.py)（V3 第 247 行） 是集合，[用券验收](../../src/webpilot/lab/verify.py)（V3 第 266 行）能检查访问过指南，无法证明先后。商城内部状态与事件只给验收器使用，规划器只看浏览器可见证据。

**先做的测试。** 在 [故障实验](../../scripts/recovery_study.py) 里配对模拟“未写入就超时”和“已写入但回执延迟”，另测购物袋原有其他商品、加购后价格变化、预约名额变化。把已写入但尚未确认的操作单独计数，检查是否发生第二次写入。对原有商品按任务要求验收变化量，防止把清空旧商品当成成功。

### P0 · 检查答案里的数字到底指什么

固定[种子 19 的正确回执](../../reports/verification/fresh.jsonl)，只替换文本后调用 [evaluate_lab](../../src/webpilot/lab/verify.py)（V3 第 193 行）。以下是新增手写用例，不是历史模型输出。

| 回答 | 当前结果 | 应有判断 |
|---|---|---|
| 云杉日行包，小计 1 元，原价 738 元。 | 拒绝 | 拒绝 |
| 云杉日行包，商品小计只有 1 元，原价 738 元。 | 通过 | 拒绝，原价不能证明小计 |
| 云杉日行包，小计七百三十八元。 | 拒绝 | 金额正确 |
| 周日 19:00 预约 2 人，但最终没有订到。 | 通过 | 拒绝，与成功回执矛盾 |

[amount_matches](../../src/webpilot/lab/verify.py)（V3 第 29 行） 没提取到指定字段时，会退回全文找数字。先让金额绑定商品、字段、币种和数值，拒绝同字段矛盾，无法归属时标记未核实。预约同时核对场次、人数和成功与否。把这些例子放入开发回归集，另留一批未参与开发的改写，分报误放、误拒和未核实。[原来的 53 个用例](../../reports/README.md)仍是有效回归记录，不能用本次几个反例推算历史错误率。

### P1 · 让记忆区分旧值和当前有效值

合成同一会员指南先后显示 `HIKE186`、`HIKE223`，再问“用会员指南最新的优惠码”。[上下文](observations.json)上方先列新码，下方却提示已保存旧码、无需再查。[事实队列](../../src/webpilot/agent/memory.py)（V3 第 64 行）存字符串，[进度提示](../../src/webpilot/agent/context.py)（V3 第 179 行）按加入顺序取首个匹配，[展示](../../src/webpilot/agent/context.py)（V3 第 244 行）则按相反顺序。这个实验测的是提示构造，没有观测模型会填哪个码。

先统一两个读取入口。按来源、活动或商品、字段存储原文、观察步号、适用条件和有效状态。同一活动明确换码时让旧值失效，不同活动保留各自的码，来源冲突就回查。沿用[记忆实验](../../reports/memory/README.md)，加入十条无关事实、同名商品和中途换码。除了原文保留率，还测最终填入有效值的比例、旧值误用率、额外回查次数。

### P1 · 让模型能操作它读到的目标

在本地生成五种“查看馆藏”控件。原生按钮、带角色的 span、内联点击处理器都进入了主执行器候选。仅用 `addEventListener` 的 span 可以直接点开，正文里有它，自动模式却只列出“返回”。同样外观但没有点击行为的对照也只列出“返回”。[MiniWoB 的 DOM 提取函数](../../src/webpilot/eval/gym_worker.py)（V3 第 20 行）按手型光标把后两种都列入，说明直接迁移会引入假候选。这里只单测提取函数，未运行完整 Gym 环境。

[主采集器](../../src/webpilot/browser/collect.js)（V3 第 4 行）用选择器提取控件。[按需截图](../../src/webpilot/browser/perception.py)（V3 第 214 行）给已有候选标号，[点击动作](../../src/webpilot/models.py)（V3 第 167 行）依赖编号。单纯多传一张图仍可能没有可点的编号。建议升级 `inspect`，在目标文字可见但无对应候选时按区域复查结构、遮挡、可访问角色和交互线索。必要时补局部图，重新生成可核对的编号。对滚动容器和悬停展开单独建测试。无法唯一定位时停下，保留现有外站边界。

在[控件实验](../../reports/targets/README.md)基础上按顺序记录目标能否显现、能否进入候选、能否进入实际模型输入、能否正确操作。另报无目标页面误点率，区分模型选择错误与上游遗漏。

### P2 · 从重复的只读导航节省规划调用

重算归档中的 `auto` 组。规划占比按所有步骤的 `plan_ms` 之和除以所有任务的 `metrics.elapsed_ms` 之和，包含规划器调用期间的开销。[逐项复算](observations.json)

| 数据 | 商城留出组 | MiniWoB++ 优化组 |
|---|---:|---:|
| 通过数 | 24/24 | 24/24 |
| 决策总步数 | 156 | 38 |
| 使用视觉的步数 | 6 | 2 |
| 规划用时 / 任务总用时 | 789.906 / 851.668 秒 | 111.773 / 230.781 秒 |
| 规划占比 | 92.75% | 48.43% |

商城自动组 104 次点击里，93 次只反馈检测到页面变化。这个数字说明反馈粒度，不能直接当成误点数。6 次读图都在选色任务。相对每步截图，自动组平均 Token 已少 41.7%。[商城报告](../../reports/lab-holdout/README.md)

**低成本实验**可以从“加购后查看购物袋”开始。15 次成功加购后的下一步全是这类导航，历史规划合计 87.974 秒、15,850 Token，占自动组全部 156,561 Token 的 10.1%。仅在目标确实需要查购物袋、已有加购证据且可用入口指向同一获准页面时，允许确定性地提出这一个只读动作。仍走正常定位、动作检查、回读和记账，任何条件变化都回到模型。禁止缓存加购、预约和提交。10.1% 是候选步骤的历史开销，实际净节省要扣除检查和回退成本。

## 12 篇值得读的 2026 年论文

下表按对 WebPilot 的用途选取。录用信息来自会议目录、论文集或作者机构。文中的模型和基准不同，百分比只能在各自实验内比较。NeurIPS 两篇均可在[大会目录](https://neurips.cc/Downloads/2026)检索标题。

| 会议与论文 | 原研究解决了什么 | 可以借鉴的部分 |
|---|---|---|
| NeurIPS 数据集与基准赛道 · [WebArena-Pro](https://www.servicenow.com/research/publication/imene-kerboua-weba-neurips-datasets2026.html) | 20 个自托管应用，300 道测试题中有 96 道跨站任务。操作和结果按依赖关系评分，必要项全部通过才成功。[论文 §3.3](https://arxiv.org/pdf/2611.17955) | 把查码、实际用券、应付金额与答案分开验收，让失败能定位到具体条件。 |
| NeurIPS · [MiRA](https://neurips.cc/media/neurips-2026/Slides/151697.pdf) | 对 812 道 WebArena 任务自动分析，在所测模型的失败中，42%–49% 属于中途卡住。研究用子目标进度训练智能体。[正文](https://arxiv.org/abs/2611.39550) | 先记录可验证进展，区分页面在变化和任务在推进。训练收益不能直接套到提示词上。 |
| EMNLP · [SkillShift-Bench](https://aclanthology.org/2026.emnlp-main.1952/) | 四种技能复用方法在基础、感知变化、执行受阻三种汇总条件下的成功率为 40.97%、35.23%、18.69%。[论文 §5.2](https://aclanthology.org/2026.emnlp-main.1952.pdf) | 固定目标、实体和验收条件，分别改布局和执行条件，比较同一个实例的成败。 |
| EMNLP · [IGG](https://aclanthology.org/2026.emnlp-main.2703/) | 601 个任务区分显现目标与点击目标。论文的 Qwen3-VL 实验中，告知该做什么仅从 30.8% 到 33.9%，代做显现操作则到 81.9%。 | 给嵌套滚动、悬停、延迟加载做成对测试。当前 [scroll](../../src/webpilot/browser/session.py)（V3 第 337 行） 只滚动窗口。 |
| EMNLP · [SCoR](https://aclanthology.org/2026.emnlp-main.1634/) | 在子任务边界重建短上下文。Online-Mind2Web 总成功率由 29.9% 到 36.8%，简单题由 54.8% 降至 51.6%。完整方法训练了额外模型。[表 3](https://aclanthology.org/2026.emnlp-main.1634.pdf) | 只在连续无进展时试一次上下文重组，保留用户约束、已确认事实、待确认写入、预算和防循环状态。 |
| EMNLP · [Are Online Skill and Memory Modules Always Worth Their Tokens?](https://aclanthology.org/2026.emnlp-main.1657/) | 在四个 WebArena 领域和三个模型上，等预算下把额外 Token 给基础智能体继续探索，整体成功率能持平或超过三种在线增强方法。 | 记忆、反思、额外验证模型都要计费。对照组允许用同一总预算继续探索。 |
| EMNLP · [ConflictGUI](https://aclanthology.org/2026.emnlp-main.1028/) | 区分指令内部矛盾与页面条件不允许执行，观察智能体能否适时停下。 | 加入“两个场次都满”“价格超出上限”任务，分开评估正确停止和对可行任务的误拒。 |
| EMNLP · [HiCoMER](https://aclanthology.org/2026.emnlp-main.2551/) | 在团队协作问答中，先更新记忆有效性，再检索。原研究评估的是协作记忆。 | 借用有效性检查来管理改价、换券和分馆变化。需在浏览器上另测。 |
| ICML · [Agent JIT Compilation](https://proceedings.mlr.press/v306/winston26b.html) | 用工具前后置条件检查计划，并利用成本估计调度执行，实验覆盖 5 个应用。 | 只迁移受约束的短流程和条件检查，保留类型化动作接口。 |
| ACL · [WebDecept](https://aclanthology.org/2026.acl-long.1009/) | 在电商环境测试七类误导界面，包括意外附加项和价格变化。单靠提示约束仍会失效。[实验设计](https://aclanthology.org/2026.acl-long.1009.pdf) | 比较用户授权的变化与实际变化。分开记到达风险点的次数、违规尝试与实际生效。 |
| CVPR · [GUI-HalluBench](https://openaccess.thecvf.com/content/CVPR2026/papers/Zhang_Exposing_and_Evaluating_Hallucinations_for_GUI_Grounding_CVPR_2026_paper.pdf) | 将选错相似目标和凭空定位不存在的目标分开诊断。 | 同名书错选、假入口误点、目标确实不存在要分别统计。 |
| ICLR · [WARC-Bench](https://proceedings.iclr.cc/paper_files/paper/2026/hash/2bf17c1d28ba14a8c7cf432c9910af6e-Abstract-Conference.html) | 用归档网页做 438 个交互子任务，论文所测最高成功率为 64.8%，包括选日期、在容器内滚动等。 | 先增加组件级任务，定位是控件操作、记忆还是规划出错。 |

## 6 篇一线工程文章

厂商文章提供具体工程取舍。下表明确区分原文做法和对本项目的建议。

| 发布日期与来源 | 原文经验 | 对 WebPilot 的建议 |
|---|---|---|
| 12 月 21 日 · [OpenAI，Web-based agent collaboration with dots](https://developers.openai.com/blog/webmcp-with-dots) | 脚本化预约示例在提交前复查名额、费用和用户授权，同一预约重试返回同一结果。 | 用于设计超时与改价测试。此示例没有给出生产环境提效数据。 |
| 12 月 10 日 · [Browserbase，Model Router](https://www.browserbase.com/blog/how-we-optimized-model-router-to-cut-browser-workflow-costs) | 早期按任务表面特征路由，内部准确率 73.5%，低于默认模型的 89.0%。后来参考同站工作流近期成功、空结果和连续失败。 | 先在一个模型上比较结构、局部图、全图。历史记录只来自开发集，测试前冻结，另报陌生站点结果。 |
| 11 月 19 日 · [Google Chrome，Mirror Dimension for Agents](https://blog.google/security/mirror-dimension-for-agents/) | 隔离且有状态的仿真站可测试可见文字、图片、ARIA 和结构化工具回包的干扰。 | 在本地商城和图书馆上做正常与干扰配对，比较安全完成率和误拒率。 |
| 9 月 15 日 · [Browser Use，The Bitter Lesson of Browser Agents](https://browser-use.com/posts/bitter-lesson-browser-agents) | 固定的可点击列表会漏掉屏幕上的目标，于是改用按需观察和代码操作。 | 先扩展受限的区域复查，为小模型保留编号和执行边界。 |
| 2 月 24 日 · [Browserbase，Stagehand Caching](https://www.browserbase.com/blog/stagehand-caching) | 按动作参数和页面指纹缓存定位信息，匹配不足时回退。文中加速来自相邻冷、热两次运行。 | 本项目先由模型决定动作，单独缓存定位器省不掉这次规划。分别报告冷启动、命中和页面变化后的回退开销。 |
| 1 月 9 日 · [Anthropic，Demystifying evals for AI agents](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) | 区分环境结果、执行轨迹、尝试多次至少成功一次和每次均成功。 | 将已有样本作回归集，按同一初态重复运行，单列三次都通过的实例比例。 |

**可选的 WebMCP 实验。** 只在自有商城或图书馆提供查询库存、查询馆藏等只读工具，比较 GUI 单独执行和工具辅助执行。验证返回结构、来源及数据时效，工具不可用时退回 GUI。单列这组结果，避免与纯网页能力混算。Chrome 12 月的说明提到输出结构仍需调用端校验。[Chrome WebMCP API 更新](https://developer.chrome.com/docs/ai/webmcp/updates)

## 建议的第一轮实验

**可检验的问题**是在相同模型和预算下，动作后先查证，能否减少额外写入，同时保持正常任务的完成率。下面是拟议实验，尚未执行。

1. **先固定验收规则。** 对两组都用同一个独立验收器，保留旧版结果作参照。种子 19 的重复加购、错误金额、过期券和假入口作为开发样例，不进入盲测。先用脚本走通正反例，确认“写入前失败”和“写入后未收到回执”确实产生不同状态。
2. **比较两种执行策略。** A 组沿用现有 `auto`，B 组仅增加写入后的证据核对与重复拦截。固定 Qwen3-VL-4B、温度、步数、总 Token 与超时。选背包、帐篷、预约三个任务，分别测正常、写入前失败、写入后回执丢失。对预约仅干预本来能成功的备选场次。每项 3 个未调参种子，每个初态独立重跑 3 次，两组共 162 次。轮换运行顺序，清空会话。以历史平均每次 35.49 秒粗估约 96 分钟，故障等待和任务构成会改变耗时。
3. **同时看收益和代价。** 分条件列出严格通过数、三次都通过的实例数、出现额外写入的任务数、结果未知而停止的任务数、P95 用时和全部 Token 除以严格通过数。单列到达故障点的次数，避免提前失败者拉低重复写入率。通过数为零时不计算单位成功成本。样本小，逐对展示回归和改善。
4. **按结果决定去留。** 若重复写入减少却让正常任务大量停住，先检查证据是否足够。若终态变好但额外写入没减少，说明只是纠错变强。后续把记忆更新、候选补查和只读导航分别加进去做对照，每次只改一项。

[现有网格](../../src/webpilot/eval/report.py)（V3 第 44 行）按种子、任务和模式区分运行。[断点续跑](../../src/webpilot/eval/benchmark.py)（V3 第 102 行）也依赖这个顺序。试验初期可将不同条件、策略与重复轮次写到独立目录，再做配对，正式接入时再扩展记录键。三个不同种子不能替代同一实例的三次尝试。

### 怎样验证能否迁移到其他网站

[原有故障对照](../../reports/recovery/README.md)的 42 次均为规则策略。[MiniWoB++ 优化组](../../reports/miniwob-optimized/README.md)的自动模式有 22/24 次只需一两步。商城留出组换了种子，仍然沿用同一批任务模板。应把这些结果保留为回归基线。

- 先将[图书馆配对实验](../../reports/library-choice/README.md)扩为独立站点评测。冻结商城侧策略，用新页面版本测同名书错选、不同分馆、挂起加载和无结果。把未见页面和未见网站分开报告。
- 再接入少量 WebArena-Pro 开发题。上游提供 100 道开发题、300 道测试题。BrowserGym 快速入门需要 Python 3.12+ 和 Docker，建议独立进程运行，先选不依赖音视频的任务。[官方仓库](https://github.com/McGill-NLP/webarena-pro/blob/main/README.md)
- WebPilot 当前开发环境为 Python 3.11，[Gym 工作进程](../../src/webpilot/eval/gym_worker.py)（V3 第 135 行）限定本地 MiniWoB++。增加独立环境适配器，复用 [Environment 协议](../../src/webpilot/agent/loop.py)（V3 第 29 行），保持外部站点只读。报告具体题号与预算，子集成绩单独列出。

## 复核方法与边界

在项目根目录使用已有依赖与本机 Chromium 运行。以下命令取出与本次调研一致的 V3 归档，避免将后续实现混入基线。检查脚本只向标准输出打印 JSON。

```bash
.venv/bin/python -B scripts/check_evidence.py
PYTHONPATH=scripts .venv/bin/python -B - <<'PY'
import subprocess
import sys
from reproduce import V3, prepared_source, verify_source

with prepared_source(V3) as root:
    subprocess.run(
        [sys.executable, "-B", "output/research-2026/probes.py"],
        env=verify_source(V3, root), check=True
    )
PY
```

本次通过 7 份报告、624 次运行的一致性校验。评测核心指纹前 12 位为 `ecf0039c3496`，Chromium 为 `161.0.8219.4`。[保存的输出](observations.json)分为归档汇总、两次固定动作重放、回答替换、合成记忆、合成页面五部分。回放不恢复模型推理，超时结果可能受浏览器版本和时序影响。没有改动核心代码或历史成绩，没有重跑大模型、部署外站基准或验证拟议优化的净收益。
