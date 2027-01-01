# BrowserGym · 点击目标能否进入候选列表

[观察同一页的三种候选](../../docs/targets.html)　·　[原始观测](snapshots.json)　·　[采集与核对脚本](../../scripts/target_study.py)

对每个任务和种子只初始化一次浏览器环境，保存一份 DOM、可访问性树节点、控件边界和原始视口截图。将同一状态交给 WebPilot 的 AX、DOM 和自动三种控件提取逻辑。采集时对比原始输入和存档重建出的完整观察对象，要求三种模式均一致。

目标名称来自环境生成的英文指令。若至少一个可用控件的角色与目标类型一致、名称与指令完全相同，记为找到。只有自动组中匹配项唯一时，脚本才按对应的 BrowserGym 编号实际点击一次，记录环境终止状态与奖励。这里测量的是指定两类页面上候选列表对目标的覆盖情况，没有调用模型，也不估计点击精度或一般网页成功率。

| 任务 | 种子 | 目标 | 标签 | AX 角色 | AX | DOM | 自动 | 自动组奖励 |
| --- | ---: | --- | --- | --- | ---: | ---: | ---: | ---: |
| `click-link` | 13 | `sed` | `span` | `generic` | 缺失 | 找到 | 找到 | 1 |
| `click-link` | 27 | `Est` | `span` | `generic` | 缺失 | 找到 | 找到 | 1 |
| `click-link` | 95 | `suspendisse.` | `span` | `generic` | 缺失 | 找到 | 找到 | 1 |
| `click-link` | 19 | `adipiscing` | `span` | `generic` | 缺失 | 找到 | 找到 | 1 |
| `click-link` | 53 | `Turpis` | `span` | `generic` | 缺失 | 找到 | 找到 | 1 |
| `click-link` | 81 | `Ut` | `span` | `generic` | 缺失 | 找到 | 找到 | 1 |
| `click-button` | 13 | `previous` | `button` | `button` | 找到 | 找到 | 找到 | 1 |
| `click-button` | 27 | `cancel` | `button` | `button` | 找到 | 找到 | 找到 | 1 |
| `click-button` | 95 | `submit` | `button` | `button` | 找到 | 找到 | 找到 | 1 |
| `click-button` | 19 | `Cancel` | `button` | `button` | 找到 | 找到 | 找到 | 1 |
| `click-button` | 53 | `ok` | `button` | `button` | 找到 | 找到 | 找到 | 1 |
| `click-button` | 81 | `Previous` | `button` | `button` | 找到 | 找到 | 找到 | 1 |

- `click-link` 找到目标的次数分别为 AX 0/6、DOM 6/6、自动 6/6。实际点击后，环境终止且返回正奖励 6/6。
- `click-button` 找到目标的次数分别为 AX 6/6、DOM 6/6、自动 6/6。实际点击后，环境终止且返回正奖励 6/6。

AX 组仍可用 DOM 和 BrowserGym 的定位信息执行动作，但只有具备受支持可访问角色的节点才能进入候选。可访问性树中的静态文字不会被自动当成链接。DOM 与自动组对带手型指针的叶子元素使用启发式判断，其他站点也可能出现可点击但没有手型指针的元素，或者只有鼠标样式而不可点击的元素。

前 3 个种子对应正式 MiniWoB++ 评测，后 3 个为补充检查。本实验单独初始化环境，未读取页面的正确答案变量。截图来自本机 MiniWoB++，见[许可与署名](../../src/webpilot/web/static/previews/MiniWoB-LICENSE.txt)。

评测核心 `ecf0039c349634529934e29ac53a2ac24ce4bdeb735d84fa1ea1b8345e00222d`，网页资源 `bcaae054aace49a97d57caaafaa2c57d0fd1d3f5a1d9ab87c0912b483e5cd74b`。

在项目根目录运行 `.venv/bin/python scripts/target_study.py --check reports/targets` 可离线重建。安装配套 BrowserGym 和 MiniWoB++ 后，用 `.venv/bin/python scripts/target_study.py --capture my-targets --html my-targets.html` 重新采集。
