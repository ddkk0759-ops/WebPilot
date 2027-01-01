# V11 · 标题已经点过，为什么还要看展开结果？

[实验方案](../../reports/panels-v11/protocol.md) · [开发组选择](../../reports/panels-v11/selection.md) · [代码](../../src/webpilot/agent/panels.py) · [回到总调研](README.md)

在同一页找一个链接。点击普通选项卡两次，第二次可能什么都没变。点击折叠区两次，第二次可能把刚找到的内容藏起来。模型只记得自己点过哪个名字，很难分清实际看过什么。打开页面时默认展开的第一栏，甚至没有对应的点击记录。

这个差异在本机 Qwen3-VL-4B 的轨迹里看得见。开发种子 42 的选项卡任务中，模型三次提出点击第二个标题，两次有执行回执，一次被循环保护拦下。相同种子的折叠任务里，模型在第 2 至 6 步五次点击第二个标题，均有执行回执。两题最终都得到正奖励。只看通过率会漏掉这些动作。[原始记录](../../reports/panels-v11/original-dev.json)

## 2026 年的相关工作

| 原始来源 | 与 WebPilot 相关的问题 | 本次采用的部分 |
| --- | --- | --- |
| [Branch-and-Browse，ACL 2026 主会](https://aclanthology.org/2026.acl-long.838/) | 线性轨迹难以回退和管理不同探索分支。论文用树形探索、状态回放和页面动作记忆。 | 在单次任务里记录各分支是否展开过。页面或标题序列改变后清空，避免跨任务沿用旧信息。 |
| [WebTraveler，EMNLP 2026 主会](https://aclanthology.org/2026.emnlp-main.903/) | 规划与网页操作混在不断增长的文字轨迹里，容易重复浏览或过早放弃。论文把规划和局部探索交给不同层级的智能体。 | 用程序整理当前页面的局部进度，模型仍然决定下一步。只有一个模型。 |
| [WebClipper，ACL 2026 主会](https://aclanthology.org/2026.acl-long.988/) | 搜索容易绕圈。作者把轨迹表示为状态图，剪掉冗余部分，再用于训练。 | 单独统计重复的已执行点击和被拦截的提议。原始失败轨迹全部保留，未训练模型。 |
| [Web Agents Should Use Typed Actions Instead of Click-Based Browsing，ICML 2026 立场论文](https://proceedings.mlr.press/v306/jiang26bj.html) | 低层级操作缺少清楚的输入、前置条件和结果约束。作者主张由具有明确语义的网页操作来承载这些约束。 | 页面内标题用 `click`，浏览器多标签切换才用 `tab`。操作前复查状态，环境发回奖励后才记成功。没有实现论文提出的网页接口。 |

这些是本项目的工程取舍。论文研究的任务、模型与本实验各不相同，不能互相换算分数。

## 开发工具给出的另一个角度

Chrome 团队介绍如何用真实浏览器、可访问性信息、运行记录和录屏来检验智能体的工作。[Chrome DevTools 年度技术回顾](https://developer.chrome.com/blog/chrome-devtools-agentic-era-2026) Browserbase 把会话回放、模型与工具调用轨迹、单次成本放到一次运行中查看。[Browserbase Agents 工程介绍](https://www.browserbase.com/blog/introducing-browserbase-agents)

对个人项目，最值得先做的是让一次决策经得起追问。模型提出了什么，浏览器收到什么，还需要多少次调用才能完成？例如一次 `loop` 表示控制器拦下提议。`ok` 只表明动作执行过程没有报告错误。只有观察到相应区域已展开并且链接已显示，才有依据更新浏览进度。任务成败由 MiniWoB++ 环境单独给分。

## 浏览器里能看见什么

标准选项卡用 `aria-controls` 指向对应区域，`aria-selected` 标明当前选择。[W3C 选项卡模式](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/) 现代折叠区的标题通常包含一个用 `aria-expanded` 表达状态的按钮。[W3C 折叠区模式](https://www.w3.org/WAI/ARIA/apg/patterns/accordion/)

本实验的旧版 jQuery UI 在两种控件上都使用 `role=tab`。因此这里只支持这组已验证的浏览器布局。当前实现没有覆盖任意现代折叠区、同时展开多个区域、无限列表或嵌套标签组。

1. [页面读取](../../src/webpilot/eval/gym.js)检查标题和区域的对应关系、可见性、选中状态和重复入口。隐藏区只检查关联与显示状态，不拿其中的词来选答案。
2. [浏览器工作进程](../../src/webpilot/eval/gym_worker.py)核对可访问名称、控件位置和可点击性。点击或按键前再次检查区域快照，发现变化就返回 `not_sent` 并刷新观察。检查与浏览器实际执行之间仍有极短的时间间隔。
3. [进度记忆](../../src/webpilot/agent/panels.py)只在本次任务的同一组标题下保留记录。指令的引号内文字、标点和大小写都要匹配。应用建议需要完整的正文和控件列表，以及能读取 DOM 的感知方式。
4. [模型输入](../../src/webpilot/agent/model.py)只选用固定的系统说明。来自页面或用户的文字不会被拼入系统指令。程序可提示下一个控件编号，模型可以另选动作，规则策略的结果单列。

仍有一个限制。区域里的内容如果在收起后异步变化，程序无法凭旧记录知道它有没有更新。若要用于动态目录，应先证明内容版本没有变化，或者允许明确的刷新和重新访问。单独统计重复次数也无法判断一次返回是否有必要。
