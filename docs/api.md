# 程序接口与配置

从仓库根目录运行 `.venv/bin/webpilot serve`。工作台和 API 共用 `http://127.0.0.1:8765`。所有时间戳采用含时区的 ISO 8601 格式，时延以毫秒记录。接口精确类型可以查看服务返回的 [OpenAPI JSON](http://127.0.0.1:8765/openapi.json)。

服务面向本机单用户。启动器仅监听 IPv4 回环地址，不带登录和多租户隔离，不要公开映射端口。网页工作台仅能访问实验商城和配套的 MiniWoB++ 本机环境。命令行单独控制外部来源。

### 重复启动

使用 `serve --open` 时，如果端口已占用，启动器只在当前项目与历史目录中存在本次运行标记时查询回环地址的 `/api/health`。请求不带模型密钥、项目路径或标记，不使用环境代理，不跟随重定向。只有状态码为 200 且响应头 `X-WebPilot-Instance` 匹配本地标记时，才请求浏览器打开原服务。它沿用原配置，不会再次加载模型。省略 `--open` 或指定 `--local-model require` 时，端口占用仍会报错。

这个标记只帮助区分误开的项目，不提供身份认证。默认位于 `.webpilot/`，正常停止时删除。意外退出后残留的文件本身不足以让启动器复用端口。详见[实例识别逻辑](../src/webpilot/web/instance.py)和[双进程测试](../tests/integration/test_launcher.py)。

## 从创建到回放

在工作台运行期间，以下命令会在本机提交一次预约任务。默认策略无需模型。

```bash
BASE=http://127.0.0.1:8765
RUN_ID=$(curl -fsS "$BASE/api/runs" \
  -H 'Content-Type: application/json' \
  -d '{"scenario":"booking","seed":42,"policy":"local","mode":"auto","pace_ms":400}' \
  | .venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -fsSN "$BASE/api/runs/$RUN_ID/events"
curl -fsS "$BASE/api/runs/$RUN_ID/steps?after=0"
curl -fsS "$BASE/api/runs/$RUN_ID/replay" -o "replay-$RUN_ID.html"
```

创建请求成功时 HTTP 状态为 `202`，返回的 `id` 为 32 位小写十六进制字符串。订阅会在终态后主动关闭，最后两条命令随后取得完整轨迹与单文件回放。要在运行中控制任务，可以在另一终端或工作台点击「暂停」「单步」「继续」「终止」。

### 回复丢失时如何找回任务

`POST /api/runs` 支持可选的 `Idempotency-Key` 请求头。为一次新任务生成一个随机 UUID，同一任务的重试沿用这个值和原请求内容。服务接受标准 UUID 或 32 位十六进制值。请求头只能出现一次。省略时，每次调用都会创建新任务。

- 相同编号和相同参数会返回最初任务的最新快照，HTTP 状态仍为 `202`。排队中、已结束、已取消的任务均适用。相同编号但不同参数返回 `409`。显式新建另一轮任务时换一个编号。
- 编号和任务保存在同一份本地数据库中。工作台重开后仍可查到。删除任务时同时删除对应编号，再次使用它可能新建任务。编号不会随回放包导出。
- `GET /api/config` 的 `idempotent_submissions` 表示服务是否支持此功能。支持时，工作台通过浏览器生成编号。连接中断、响应不完整、HTTP 408 或 5xx 时，用相同编号重试一次。支持 `AbortSignal.timeout` 的浏览器为每次带编号的启动和查找请求设置 15 秒等待上限。这个上限不改变任务本身的执行预算。第一次就明确返回 409、422 或 429 时不会自动重试。
- 如果已经有一次回复丢失，随后收到拒绝也不能证明第一次没有成功。工作台保留原编号。在同一标签页、相同入口和相同参数下可重试同一次启动。支持查找的工作台会在更改指令后保留提示，避免把上一次待确认的编号覆盖掉。要另外创建任务，可以先核对「运行记录」，再选「忽略提示」。
- 如果配置还有 `submission_lookup`，可以向 `GET /api/submissions` 传同一个 `Idempotency-Key` 请求头，只查询对应的任务 ID。返回 `{"id":null}` 表示查询时没有对应记录。请求仍在途中或记录已经被删除时也可能得到空值，不能单凭空值断定原任务未执行。
- 当前标签页把尚未确认的随机启动编号临时放在 `sessionStorage`，这条记录不含用户指令。刷新页面只会查询一次，不会重发启动请求。点击「打开原任务」跳回记录，「重新查找」只再查一次。「忽略提示」清除该编号，不会取消或删除任务。收到正常回复后也会清除编号。关闭标签页或禁用浏览器存储后，可到「运行记录」手动核对。

下面的两次请求故意使用同一个值。它们返回相同的任务 ID。每次完整运行这个代码块都会生成新编号。

```bash
key=$(.venv/bin/python -c 'import uuid; print(uuid.uuid4())')
for attempt in 1 2; do
  curl -sS http://127.0.0.1:8765/api/runs \
    -H 'Content-Type: application/json' -H "Idempotency-Key: $key" \
    -d '{"scenario":"tracking","policy":"local","seed":42}'
  printf '\n'
done
curl -fsS http://127.0.0.1:8765/api/submissions -H "Idempotency-Key: $key"
```

这项功能处理创建本机任务时的重复请求。商城一次写入是否成功，需要核对该次操作的页面与回执。

### 可用接口

| 方法 | 相对路径 | 返回内容或用途 |
| --- | --- | --- |
| GET | `/api/health` | 版本、存活状态、在管任务数、并发上限 |
| GET | `/api/config` | 允许的感知方式、模型名称、是否开放模型及本地实验页是否可用（`reliability`），不含密钥和端点 |
| GET | `/reliability` | 随项目分发的可靠性实验页。缺少配套文件、校验不符或使用自定义报告目录时返回 404 |
| GET | `/api/model` | 推理服务状态，远端只返回配置状态，详见下文 |
| GET | `/api/scenarios` | 商城预置任务编号、目标、难点与难度 |
| POST | `/api/lab/preview` | 解析一条商城目标并列出可识别的约束与操作，不启动任务 |
| GET | `/api/gym` | 可选的 MiniWoB++ 任务名列表 `tasks`、安装状态 `available`、未就绪原因 `reason`、是否提示配套安装命令 `bundled_setup` 和可选的扩展资源提示 `panel_notice` |
| POST | `/api/runs` | 接收下文的 `RunRequest`，加入队列 |
| GET | `/api/submissions` | 通过 `Idempotency-Key` 请求头查找同一次启动，仅返回 `id` |
| GET | `/api/runs` | 近期任务，支持 `q`、`status`、`needs_review`、`awaiting_approval`、`offset`、`limit`。单页默认 40 条，最多 100 条 |
| GET | `/api/runs/{id}` | `run` 持久化快照与 `pending` 当前页面预览，可选 `waiting` 等待原因和 `sequence` 实时序号 |
| GET | `/api/runs/{id}/events` | Server-Sent Events 快照流 |
| GET | `/api/runs/{id}/steps?after=3` | 仅取得编号大于 3 的步骤。步骤从 1 开始编号 |
| GET | `/api/runs/{id}/frames/{index}` | 操作前 JPEG，未录制则返回 404 |
| POST | `/api/runs/{id}/{command}` | `pause`、`step`、`resume` 或 `cancel`，无需请求体 |
| POST | `/api/runs/{id}/approve` | 使用当前待确认步骤的 `index` 和 `ticket` 放行一次，其他操作仍需单独核对 |
| GET | `/api/runs/{id}/replay` | 下载自包含 HTML，仅限终态 |
| GET | `/api/runs/{id}/summary` | 预览只含操作类别、结果和用量的[离线统计摘要](summary.html)，加 `?download=true` 下载，仅限终态 |
| GET | `/api/runs/{id}/export` | 下载 JSON、JSONL 及可选 JPEG 的 ZIP，仅限终态 |
| DELETE | `/api/runs/{id}` | 删除已结束的任务与所有关联步骤，成功为 204 |
| GET | `/api/reports` | 扫描工作目录中 `reports/*/report.json`，仅列出完整且通过校验的报告 |
| GET | `/api/reports/progress/checkpoints` | 读取未生成报告的评测进度，只返回已写入的完整条数、总数、最近样本和更新时间 |
| GET | `/api/reports/{name}` | 参数、汇总与全部试验及简化轨迹 |
| GET | `/api/reports/{name}/download/{format}` | `csv`、`md`、`json` 或自包含交互式 `html` 附件 |

进度接口只读，不会启动或恢复任务。`pending_line` 表示文件尾部有尚未写完的内容，不计入已完成数。最近写入时间不证明评测进程仍在运行。缺失或损坏的元数据、异常顺序、符号链接和超出预览范围的文件不会在进度区展示。预览上限为 10 万个计划项、256 KiB 的配置和 32 MiB 的轨迹文件。CLI 评测本身没有这些预览限制。

`GET /api/config` 中的 `summary_export` 表示支持统计摘要。任务未结束或记录不一致时返回 409，已删除的任务返回 404。下载文件默认名为 `webpilot-summary.html`。本机预览地址本身带有任务 ID，请分享检查过的文件。完整回放和 ZIP 保留原始内容。

从 `/api/runs/{id}/export` 获得 ZIP 后，用 `webpilot replay trace.zip --out replay.html` 离线检查和重建回放。只需摘要可改用 `--summary stats.html`。两者互斥，都省略时只做检查。命令接受打包前后均不超过 96 MiB 的 WebPilot 单任务 ZIP，最多 100 步。`run.json`、`trace.jsonl` 和单幅截图的大小上限分别是 1、64 和 8 MiB。只读取预定的条目，既不把 ZIP 内容解压到工作目录，也不将任务写回数据库。超时记录可能有一次已计量但没有完整步骤的调用。详情见[轨迹读取代码](../src/webpilot/web/trace.py)。

`GET /api/model` 返回一个 `status` 字段。状态检查只尝试读取本机服务的 `/models` 列表，不发送密钥、跟随重定向或执行推理。`online` 表示找到了模型名，未测试视觉能力与推理质量。`mismatch` 表示列表中缺少该模型，`invalid` 表示列表格式异常，`unauthorized` 表示需要凭证且当前未配置。`loading` 和 `offline` 分别表示服务暂不可用或无法连接。工作台未启用模型时返回 `disabled`。远程端点、本机不提供该接口或需要已配置的密钥时返回 `configured`，用户仍可主动运行模型任务。

### 只核对指令

```bash
curl -sS http://127.0.0.1:8765/api/lab/preview \
  -H 'Content-Type: application/json' \
  -d '{"goal":"加购两件青湖水壶，共 250 元以内"}'
```

仅接受 `goal`，长 1 至 1200 字符。上例的 `intent.quantity` 是 2，`intent.total_limit` 为 250，`intent.limit`（单价上限）为空。`operations` 包含 `bag_add`。客户端可直接展示 `title`、`fields` 和 `note`。无法确认完整意图时仍返回 200，此时 `intent` 为 `null`，`operations` 为空。查询和比较等只读意图也会返回空操作列表。

多件商品只有一条含糊的整元上限时，响应可能额外包含 `clarification.question` 和两个 `clarification.options`。例如“加购两件青湖水壶，250 元以内”的两个选项分别插入“合计”和“单价”。每项都有解释金额的 `label` 和可编辑的 `goal`。只在两种读法都可独立解析、除价格范围外完全一致时提供选项。原指令仍然没有写入授权。工作台选择后只更新草稿，未选中时不改动，程序不会选择价格较高的解释来满足库存或价格条件。

“我加购两件青湖水壶了，确认小计”和“预约周日山野观星，人数”都不会获得写入操作。前者描述已经发生的动作，后者有一个留空的字段。调用方不能将空字段默认为一件或一人。参见[句尾与缺失字段对照](../reports/fragments-v5/README.md)。

此接口只做本机文字解析。没有检查实际库存、价格或名额，也不会授予绕过检查的权限。创建任务时仍需提交原始目标。运行时每次准备写入都会再次核对页面和目标。命令行等价用法为 `webpilot preview --goal '…' --json`，不能识别时退出码为 2。

单品试算可提交 `{"goal":"只查价：2 件青湖水壶，合计不超过 250 元"}`。预览返回 `intent.kind=quote`、件数、商品和整元上限，`operations` 为空。运行时才从对应的商品详情读取单价，计算优惠前合计。支持 1 至 8 件和一个明确的单价或合计上限。不能自动判断色款、运费、折扣或能否买到指定件数。

部分单品指令的预览另带 `estimate`，其中 `goal` 是可编辑的只读改写。工作台点击「改成只查价」后会重新核对草稿。该字段不会更改原请求，也不表示已运行或允许写入。

### 请求参数

只需给出 `scenario` 或 `goal`。以下展示可选参数和默认预算，例子使用可由规则解析的中文指令。

```json
{
  "goal": "把三件青湖水壶加入购物袋，打开购物袋并回答商品名称和小计。",
  "expect_text": "青湖水壶",
  "policy": "local",
  "mode": "auto",
  "seed": 42,
  "record": true,
  "pace_ms": 0,
  "budget": {
    "steps": 16,
    "seconds": 180,
    "tokens": 80000,
    "replans": 4,
    "action_ms": 2500,
    "context_chars": 6200
  }
}
```

- 商城 `scenario` 见 `GET /api/scenarios`。若同时传 `goal`，两者要求完全一致。自定义目标最多 1200 字符。
- `policy` 取 `local` 或 `model`。规则策略只支持内置任务及有限词法变体，网页接口会提前拒绝无法解析的规则目标。
- `mode` 取 `auto`、`dom`、`ax`、`fusion` 或 `vision`。纯视觉仅适用于模型。
- `reuse_navigation` 默认为 `false`。开启时要求内置商城、`policy=model` 和 `mode=auto`。允许在确认加购后按指令复用一次只读的“打开购物袋”。不满足触发条件时仍由模型规划。
- `finish_from_receipt` 默认为 `false`，仅支持内置商城、`policy=model` 和 `mode=auto`。订单、预约、购物袋和用券的末步可由程序重读回执后整理答案。正在等待确认、页面有遮挡、字段不一致、需要跨页比较或设置了 `expect_*` 时，不用这条捷径。`GET /api/config` 的同名字段表示服务具备此能力。执行后检查 `decision.receipt_answer` 和 `metrics.receipt_answers`，核验结果仍以 `check.passed` 与 `check.independent` 为准。
- `stop_on_evidence` 默认为 `false`，也只适用于内置商城模型自动模式。开启后，若页面显示明确的预算、售罄、场次或用券限制，程序会在同一页重读控件和文字。两次一致且未确认过写入时才允许提前停止。该步 `decision.evidence_stop=true`，模型调用为 0。结果仍为未完成，是否有依据看独立验收的 `assessment.stop_reason`。
- `seed` 为 0 到 2147483647 的整数。它控制实验网页状态，不保证模型逐字重复。
- `record` 控制是否为回放保留截图。模型看图由 `mode` 和观测结果单独决定。`pace_ms` 为步间等待，可设为 0 到 3000。
- `budget.steps` 为 1 到 100，`seconds` 为 1 到 1800，`tokens` 为 1 到 2000000，`replans` 为 0 到 12，`action_ms` 为 200 到 30000，`context_chars` 为 1000 到 40000。
- 可叠加 `expect_text` 正文包含、`expect_title` 完整标题、`expect_url` 完整网址和 `expect_answer` 最终答案。答案匹配时折叠多余空白，保留大小写和标点。断言不交给规划器。识别出内置任务时还需通过其独立检查，所有指定条件同时生效。
- `start_url` 仅可用于 CLI 或直接调用 Python。模型端点、访问令牌、允许来源均不能通过 HTTP 任务参数传入。

### 逐次确认模拟商城的提交

`GET /api/config` 中的 `confirm_writes` 表示服务支持这项功能。创建商城任务时显式设置 `"confirm_writes":true` 才会启用，默认为关闭。外部 URL 和 BrowserGym 不支持。以 `{"scenario":"booking","seed":42,"confirm_writes":true}` 为例，周六被拒后，改约周日需要第二次确认。

1. 读取 `GET /api/runs/{id}` 或订阅事件流。`run.status=paused` 和 `pending.write.phase=approval` 同时出现时，展示 `pending.write.summary`。核对时可查看该步骤的截图。`pending.write.deadline` 用于显示本次任务的预计截止时间，服务按单调时钟执行总时限。
2. 操作员同意后，把**刚刚核对的那一份** `pending.index` 与 `pending.write.ticket` 作为 JSON 中的 `index`、`ticket` 发送给 `POST /api/runs/{id}/approve`。拒绝则发送 `POST /api/runs/{id}/cancel`。普通 `resume` 或 `step` 不能代替确认。确认过期、任务不匹配或已处理时返回 409。未收到回复时先读取当前状态，请勿自动同意下一项。
3. 返回 200 表示操作员的决定被接受，后续会重新读取页面。关键字段改变会得到 `not_sent`，如果仍需提交，必须核对新步骤。是否真正生效看 `step.outcome.effect.status` 以及任务的独立验收。`approval` 是实际发出操作前的确认摘要，`approval_ms` 是包含在该步执行时间里的等待毫秒数，零值可省略。临时编号只出现在待处理的实时预览中，不写入轨迹或导出文件。

若 `effect.status=not_sent` 且 `effect.interruption=timeout`，提交前检查超时，该步未发出。不能据此断定页面变了。原确认已失效，下一次提议需要新的 `index` 和 `ticket`。实际发出后的超时可能对应不同业务结果，请先看回执和 `effect.status`。

`awaiting_approval=true` 筛选还没发出、正在等操作员确认的任务。`needs_review=true` 用于已终止且存在提交结果不明的任务。暂停时 `held` 表示还未发出，`started` 表示已经进入提交和回执核对阶段，暂停不会撤回操作。等待期间仍占用运行名额并消耗时间预算。

工作台只在本机运行。确认编号用于区分不同步骤，不提供操作员身份认证。直接使用 Python 执行启用该选项的任务时，需要向 `run` 传入支持 `async confirm_write(operation, summary)` 的事件处理器，只有明确返回布尔值 `True` 才会继续提交。不要给自定义处理器配置无条件同意。

### 用网页 API 启动 BrowserGym

环境就绪后，将 `miniwob-` 加在 `GET /api/gym` 返回的任意任务名前作为 `scenario`。网页接口校验本机的配套页面及脚本。使用自定义本机网页目录时可改用 `webpilot gym`。模型策略的配置和并发约束与商城任务一致。

完整安装提供 14 个任务。若仅有四项区域导航的资源校验失败，`tasks` 保留原有 10 项，`panel_notice` 说明原因。直接提交当时不可用的任务返回 422。排队结束时会再次校验，届时环境已不满足条件的任务以 `gym_unavailable` 结束。

区域导航可试 `{"scenario":"miniwob-click-collapsible-2-nodelay","seed":42,"mode":"auto","policy":"local"}`。对已确认关联的区域标题，`observation.elements[].panel_active` 表示观察时是否展开。字段缺失时状态未知。标题和链接都使用 `click`，按本步控件编号操作。区域或链接在执行前变化时，可在记录中看到 `not_sent`。

读表填表使用 `miniwob-read-table` 和 `miniwob-read-table-2`。两者都要实际填写并提交，由环境返回终止奖励。可用 `{"scenario":"miniwob-read-table-2","seed":42,"mode":"auto","policy":"local"}` 试跑。部分页面上的 `observation.form_rows` 表示这次观察中确认的可见双列表格行数，未确认时省略。若输入框的名称是由同排标签推断的，`observation.elements[].context` 会注明。请按当步编号区分控件。

```bash
BASE=http://127.0.0.1:8765
curl -fsS "$BASE/api/gym"
RUN_ID=$(curl -fsS "$BASE/api/runs" -H 'Content-Type: application/json' \
  -d '{"scenario":"miniwob-click-checkboxes","seed":42,"mode":"auto","pace_ms":450}' \
  | .venv/bin/python -c 'import json,sys;print(json.load(sys.stdin)["id"])')
curl -fsSN "$BASE/api/runs/$RUN_ID/events"
```

- 留空 `goal` 和额外的 `expect_*`。排队时目标字段为环境编号，环境重置后会在第一步执行前替换成此次生成的英文指令，服务会推送新的快照。重跑请传原任务名、种子和参数，仍要留空 `goal`。
- 终态的 `result.engine` 为 `browsergym`。正终止奖励才算通过。查看 `result.check.evidence` 可见任务编号、种子与实际奖励。取消、故障或预算用尽可能没有奖励。
- 记录、导出、暂停、单步与取消接口共用 `/api/runs/{id}`。页面地址会显示 `miniwob://任务名`。网页会放大任务区，JPEG 与导出文件保留完整视口。`budget.action_ms` 只控制商城的 Playwright 动作，BrowserGym 内部动作限时由其环境管理。

### 状态与并发

`queued → running ⇄ paused` 为活跃状态。单步命令从 `paused` 发出，在完成下一条决策后回到暂停，若任务已结束则直接进入终态。暂停在采集前、决策后两个检查点生效，不能撤回正在执行的网页动作。等待暂停期间占用执行名额，并计入任务时限。队列等待不计入智能体运行时间。

| 终态 | 含义 |
| --- | --- |
| `succeeded` | 终局核验通过，或 BrowserGym 给出正终止奖励 |
| `unverified` | 缺少独立验收依据，或无法确认写入是否生效（`write_unknown`） |
| `failed` | 明确失败、拒绝、预算耗尽或模型主动放弃，见 `result.error_code` |
| `cancelled` | 用户终止、服务停止或写入进程异常退出后被恢复流程标记 |
| `timeout` | 超出整轮时限或无法在页面等待期内完成 |

新运行的 `result.reason` 会说明超时阶段，例如“第 3 步执行页面操作时超时”。这个步号指当时正在做的事，`metrics.steps` 指已有结果的步骤数。一次模型调用已产生用量、该步却尚未完成时，两者可能相差一步。启动和结束任务时的超时没有步号。该说明只定位等待阶段，不能证明网页有没有收到操作。程序应继续按 `status`、`error_code` 和写入记录处理，避免依赖提示文字。

#### 如何读取写入和停止记录

- `GET /api/runs?needs_review=true` 只筛选带 `result.write_review` 的运行，可叠加关键词和终态筛选。字段包含操作 `operation`、从 1 开始的步号 `index`、是否有完整步骤 `recorded`。当 `recorded=false` 时，该编号只表示可能发出过操作，不能据此请求一张不存在的截图。早期记录未必有这个字段。
- 如果任务在加购、预约或用券期间被取消，先看 `result.reason`。正常退出时会尽量把在途步骤保存为 `write_unknown`。若进程突然退出，重启后可能只有“第几步、哪项操作可能已生效”的提醒，轨迹仍只列已保存的完整步骤。请先核对结果，避免重复操作。没有这个提醒也不能证明操作一定未发送。
- `step.outcome.effect` 按加购、用券或预约记下操作、前后证据、检查次数和中断原因。`prevented` 表示被阻止，`not_sent` 表示能确定未发出，`confirmed` 表示已确认生效，`rejected` 表示页面明确拒绝，`unknown` 表示证据不足。收到 `unknown` 时不自动重发。若任务同时被取消或超时，也要读最后一步再决定如何处理。
- `result.check.assessment` 分别给出终态 `state`、回答 `answer`、顺序 `order` 和副作用 `effects`。未得出结论的可空项保留 `null`。`commits` 和 `repeated` 统计实际写入与重复次数，`events` 和 `violations` 给出事件与违规原因。有页面证据支持的主动停止可读取 `stop_reason`，任务仍为 `failed`。
- `step.context.sources` 中的 `step` 与 `quote` 指向曾观察到的原文，`superseded` 记录旧事实被替代的数量。`step.decision.reused` 标记直接执行的只读导航，`result.metrics.navigation_reuses` 给出次数。旧轨迹可能省略这些字段。缺失评估不能解释为通过。

单进程默认最多管理 10 个活跃任务，最多 2 个并行浏览器任务，共享同一个 Chromium 进程，每次使用独立 BrowserContext。模型任务获取专用名额，逐个运行。不要用多个 Uvicorn worker 操作同一组控制句柄。

在排队或准备阶段，`waiting.reason` 说明当前进度。`model` 等待唯一的模型名额，`capacity` 等待执行空位，`browser` 准备 Chromium，`environment` 加载评测环境。`capacity` 是并发上限。排队时 `paused` 表示工作台已暂停的数量，其中 `awaiting_approval` 项等待提交确认。它们不表示队列名次或预计时长。浏览器和评测环境的准备阶段不显示其他任务的暂停信息。切换到运行阶段后省略 `waiting`。这些字段不包含其他任务的标识、内容或确认编号。

SSE 每次连接时先发当前快照。`data` 与单任务查询一致，心跳以冒号开头。一次通知可以合并多次变化，客户端应记录最后已收到的步骤编号，按 `after` 增量拉取。`run.revision` 表示数据库更新版本。`pending` 和 `waiting` 可以在版本不变时更新，此时看这次运行的 `sequence`，缺省按 0 处理。合并 GET 与 SSE 时，先比较版本，再比较实时序号。即使还在加载步骤，也要保留已收到的最新状态。实时序号不写入历史。任务删除时可能收到 `removed` 事件。结束后客户端应关闭 EventSource 以阻止自动重连。

```javascript
function followRun(id, onSnapshot) {
  const stream = new EventSource(`/api/runs/${id}/events`)
  stream.onmessage = event => {
    const snapshot = JSON.parse(event.data)
    onSnapshot(snapshot)
    if (snapshot.run.result) stream.close()
  }
  stream.addEventListener("removed", () => stream.close())
  return () => stream.close()
}
```

常见错误包括来源不匹配 403、资源不存在 404、状态冲突 409、缺少固定请求长度 411、请求体超过 32 KiB 413、参数校验失败 422、队列已满 429。创建任务使用 UTF-8 JSON 和固定 Content-Length。

### 限定一笔订单的读取范围

`POST /api/lab/preview` 的 `fields["只查询"]` 显示将要查询的字段。只有完整的单笔查询才会发起请求。`查订单 QY-1042 的物流` 默认返回状态和预计送达日期。`只查订单 QY-1042 的物流状态，别显示取件码` 仅返回状态。`QY-3715 取件码是多少？` 仅返回取件码。预置任务 `tracking` 仍然要求全部三项。明示的取件码会出现在页面、模型输入、证据和导出文件中。

出现商店编号但查询意图不明确、否定查询或指定多笔时，预览返回 `intent: null`，创建任务返回 422，模型与本地规则一致。范围检查只用于本地模拟商城。用户原始指令会被保存，请勿粘贴真实号码或凭据。

## 模型与环境变量

优先读取启动进程已有的环境变量，其次读取工作目录的 [`.env` 示例](../.env.example)。修改后重启服务。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `WEBPILOT_BASE_URL` | `http://127.0.0.1:8181/v1` | 模型 API 根地址，程序追加 `/chat/completions`。仅回环地址允许 HTTP |
| `WEBPILOT_LLM_PORT` | `8181` | 配套 llama.cpp 的监听端口。修改时一并更新 `WEBPILOT_BASE_URL`，让两处指向同一端口 |
| `WEBPILOT_MODEL` | `qwen3-vl-4b` | 传给服务的模型别名 |
| `WEBPILOT_API_KEY` | 空 | 可选 Bearer 密钥，只在服务端使用 |
| `WEBPILOT_WEB_MODEL` | 本地 1，远端 0 | 允许网页工作台触发推理。设为 0 仍可从 CLI 调用模型 |
| `WEBPILOT_RESPONSE_FORMAT` | `json_object` | 还可选 `json_schema` 或 `none`，前者要求服务支持 JSON Schema |
| `WEBPILOT_MODEL_TIMEOUT` | 45 | 模型请求的 HTTP 超时秒数，1 至 600 |
| `WEBPILOT_MAX_OUTPUT` | 380 | 单次最大生成 Token，64 至 8192 |
| `WEBPILOT_CONTEXT_WINDOW` | 配套本机模型 5120，其余留空 | 单次上下文窗口大小，含指令、文本、图片和生成空间。可手动声明 1024 至 10000000 |
| `WEBPILOT_INPUT_PRICE`、`WEBPILOT_OUTPUT_PRICE` | 均为空 | 每百万 Token 美元单价，应同时配置 |
| `WEBPILOT_CONCURRENCY` | 2 | 工作台浏览器任务并发上限，1 至 8 |
| `WEBPILOT_DATA_DIR` | `.webpilot` | 本地历史目录 |
| `WEBPILOT_ALLOWED_ORIGINS` | 空 | 逗号分隔的公开 HTTPS 来源，不含路径，外部 CLI 模式使用 |
| `MINIWOB_URL` | 仓库内 `.local/miniwob/miniwob/html/miniwob` | 覆盖时请使用绝对 `file:///…/miniwob/` 目录 |

模型收到的是当前用户目标、压缩后的轨迹和本轮页面输入。带图时使用 JPEG Data URL。服务应返回 `choices[0].message.content` 的字符串。若 `usage.prompt_tokens` 与 `usage.completion_tokens` 缺失，应用保守估算并标记 `estimated`。未配置费率时，本机 API 费用为 0，远端为未知值 `null`。请求超时等情况下，服务可能已经计算但没有返回计量值，不能将本地统计当成供应商账单。

## 按明确条件直接查表

`webpilot table` 用于已知列名、只需原文的请求。用 `--field` 指定一列，用 1 到 4 个 `--where '列名=值'` 筛选同一行。列名不能重复，不能用答案列作条件。仅折叠空白，保留大小写、标点和前导零。[本地练习](guide.md#查一班车)演示了先补日期、再补方向。

| 来源，三选一 | 输入范围 |
| --- | --- |
| `--sample` | 内置[班车表](../examples/shuttle.csv)，断网浏览器，无需模型配置。 |
| `--csv 文件` | 本机 UTF-8，可带 BOM。扩展名 `.tsv` 时按制表符拆分，其他按逗号。最多 64 KiB、2 到 12 列、含表头 16 行、合计 128 格。跳过空白行，每格折叠空白后 1 到 60 个可见字符。仅按文本渲染。 |
| `--url 网址` | 需要事先用 `WEBPILOT_ALLOWED_ORIGINS` 明确允许的 HTTPS 来源。仅限获准的非敏感公开页面。禁用页面脚本、下载和 Service Worker，沿用外部读取的网络限制，不支持 `--trust-fake-ip`。 |

这三种输入都要求单张规则表、无交互控件、表头唯一、整表在 1100 × 720 视口可见。文件大小合格仍可能因超出屏幕、遮挡、占位符或不支持的符号而无法返回结果。程序分别读取可见文字、无障碍树和表格位置，连续两次核对，只有唯一匹配且证据一致才返回单元格原文。不能处理公式计算、合并格、分页、聚合或近似匹配。

- 默认一次查询即退出。传 `--ask` 后，确认有多行匹配且条件不足四项时允许继续补充。只有一个可提示的分类列能区分各行时才会问该列的值。其他情况需要自己输入 `列名=值`。不会列出候选值。直接回车或关闭输入结束查询。每轮重新打开浏览器并核对，本地文件沿用首次读取的数据，网址会重新加载。
- `--json` 和 `--ask` 只能选一项。退出码 0 对应 `succeeded`，返回 `answer` 和从 1 开始、包含表头的 `check.field_evidence`。退出码 2 的 `unverified` 结果中 `answer` 为 `null`，多行匹配时可查看 `ambiguous_rows`，有条件提示时见 `check.field_clarification`。参数、环境或文件错误可能直接向终端报错，调用脚本还应检查退出码。每轮查询限时 25 秒，不含等待用户输入。
- 该命令不调用模型，不写任务历史。终端命令、输出的 JSON 及手动保存的文件可能包含筛选值、答案与地址路径。请勿输入敏感信息。

[实现](../src/webpilot/browser/lookup.py)和[复现报告](../reports/table-v10/README.md)分别说明如何获取证据和怎样核对它。下节的 `run` 使用模型处理目标，那里提供的评分条件不会进入模型输入。

## 按字段核对外部回答

只在命令行或 Python 的外部只读任务中使用。工作台继续只接收本机实验任务。参数只指定要核对的位置，填写时要和自然语言目标保持一致。模型只接收原目标和常规页面观察，看不到核验器的额外读取结果。

| 页面内容 | 加到 `webpilot run --policy model --start-url … --goal …` 后的参数 |
| --- | --- |
| 表格里的西门末班车 | `--verify-field '末班车' --where '站点=西门'` |
| 西门返程的末班车 | `--verify-field '末班车' --where '站点=西门' --where '方向=返程'` |
| 详情页中唯一的还书处 | `--verify-field '还书处'` |

Python 请求中的对应写法为 `verify_field={"name": "末班车", "where": {"column": "站点", "value": "西门"}}`。单个定义省略 `where`。行条件在第一个等号处分开，接受 `=` 或 `＝`，值内可以有等号。字段名、列名、定位值和答案都只折叠多余空白，保留大小写和标点。其他 `--expect-*` 条件继续生效。若希望模型只返回时间，请在目标里写明“只返回时间原文”。

- 指定行条件时，支持第一行由 `th` 组成的普通 HTML 表格，数据列位置可以调整，定位列无需是第一列。省略行条件时，支持相邻且一一对应的 `dt` 和 `dd`，以及一行由 `th` 和 `td` 构成的键值表。
- 核验器扫描主文档内的候选，包含视口外的重复项。目标行名、列名和答案要同时完整显示。它核对文字边界、行列位置、遮挡采样点和部分样式。合并表头、嵌套表格、画布、内嵌框架和跨页聚合不在支持范围内。它无法证明网站内容真实，也不能识别所有视觉覆盖和恶意脚本。
- 每次最多检查 24 个表格或定义列表、256 个行或术语、1,024 个单元格或定义。达到无法完整检查的规模时会保留为未核验。核验不自动滚动、不点击、不额外调用模型。
- 两次读取都唯一且位置、内容一致时，才会核对回答。若回答不符，智能体在剩余步数和重规划预算内可以再答，反馈不附正确值。证据不足时返回 `unverified`，不计为成功。
- 成功时，`--json` 输出的 `check.field_evidence` 含字段名、行条件、结构类型及从 1 开始的 `block`、`row`、`column`。表格按文档顺序编号，行号含表头。定义列表的行号指术语序号，第二列表示定义值。答案在 `answer` 中，去掉查询和片段的来源地址在 `check.evidence` 中。

### 按多个条件核对同一行

只允许一次 `--verify-field`。可重复使用 `--where` 指定 1 到 4 个不同的列，不能把待核验的列用作定位条件。顺序可以变化，每个值都需要在同一行精确匹配。空条件、重复列和过多的条件在启动浏览器前就会被拒绝。

Python 保留单个对象的写法。多列使用数组，例如查询「只返回西门返程的末班车时间」时传入以下字段。

```python
verify_field = {
    "name": "末班车",
    "where": [
        {"column": "站点", "value": "西门"},
        {"column": "方向", "value": "返程"},
    ],
}
```

如果只指定西门，仍有多行满足条件，程序会保留候选回答并返回 `unverified`，命令行退出码为 2。若同一张表内有 2 到 8 个可见候选，表宽不超过 12 列，且只有一个受支持的分类列能区分所有候选，会附加 `check.field_clarification`。它包含列名 `name`、从 1 开始的表序号 `block` 和列号 `column`、匹配数量 `matches`，不附候选值。出现多个可选列、跨表重名、页面变化或已用满 4 个条件时不提供建议。

根据实际需求在目标里补上方向，同时保留已有的 `--where '站点=西门'` 并增加 `--where '方向=返程'`，重新发起只读查询。建议不会自动改写请求。支持提示的常见列名见 [CLARIFY_COLUMNS](../src/webpilot/models.py)。用户明确传入的列名不受这个名单限制。

[单字段核验的 72 个案例](../reports/field-v6/README.md)和[多条件查找的 112 个案例](../reports/matching-v6/README.md)均可断网复查，无需设置外站白名单或运行模型。

### 读表提示和独立核验如何分开

静态页面没有编号控件、弹窗或其他标签页，且正文与无障碍树里的表头一致时，模型可以收到固定的读表说明。对于内容和布局都能对齐的小表，`Observation.grid_shapes` 只记录各表的行列数。最多 4 张表、每张最多 16 行和 12 列，合计最多 128 格。没有可用的行列信息时省略此字段。

如果自然语言目标能匹配到一行和所问的列，程序在原页面文字后追加按表头配对的整行数据。匹配冲突或上下文放不下时跳过。此过程不读取 `verify_field`，也不产生 `field_evidence`。要把候选回答核验为通过，仍需满足独立的成功条件。可查看[首轮输入对照](https://ddkk0759-ops.github.io/WebPilot/grid.html)和[查询隔离测试](../tests/integration/test_table_rows.py)。

对于有重名的表，可以在目标中同时写出列名与原值，例如「查末班车。方向=返程，站点=西门口，日期=周六。」程序尝试从每个完整表头后读取一个等值条件，最多四个。支持中文引号、等号和常见的中文表达。多个条件必须落在同一行，一个条件中的「西门」不能匹配「西门口」。如果剩下的文字还包含不明条件、比较要求或多个输出列，就跳过整行提示，保留普通页面观察。

这是帮助模型阅读页面的有限语法。用户目标与结构化核验条件仍需分别指定。只有核验时才使用 `--where`。可对照[问题和首轮输入](../reports/multikey-v9/README.md)、[重名与前缀测试](../tests/unit/test_table_conditions.py)和[切换评分条件的浏览器测试](../tests/integration/test_multikey_study.py)。

## 外部阅读模式的边界

1. 为可信测试站点显式配置精确的 HTTPS 来源，不支持通配符、自定义端口和带凭证的地址。站点的 CDN、子域名或重定向目标也需要单独允许。浏览器使用空白用户上下文，禁止 Service Worker 和下载。
2. 只接受所列来源的 GET 和 HEAD。HTTPX 为每个主机使用独立连接池，连接预先解析并固定的地址，保留原主机的 TLS 校验。禁用环境代理、WebSocket 和自动跳转。禁止附件、压缩响应和超过 6 MiB 的单个资源，不转发浏览器的 Cookie 和认证信息。部分依赖登录、压缩、推送和跨站点请求的网站无法使用。
3. 默认拒绝解析至内网或特殊地址。如果自己管理的本机透明代理明确采用 `198.18.0.0/16` 合成 DNS，可在本次 CLI 读取时指定 `--trust-fake-ip`。这把该范围的实际路由交给本机代理，仅适用于允许列表中的域名，不能用于 IP 字面量。先检查[代理的 DNS 配置](https://wiki.metacubex.one/en/config/dns/)，无法确认时请保留默认值。
4. 识别到密码、支付、私密字段等标记时停止采集。外部站点还会检查危险动作标签和可用按键。页面可能将副作用隐藏在普通链接或脚本里，文本规则和应用内拦截无法覆盖所有浏览器行为。只在获准的非敏感站点上使用，避免真实账号、隐私信息与业务操作。
5. 外部任务不进入 SQLite，显示地址会隐藏查询和片段。网页本身仍可能渲染敏感文字，终端和外部模型也可能保留信息。内置任务记录、离线回放和用户手动另存的结果都属于本地明文数据。

实现入口见 [HTTP 接口](../src/webpilot/web/api.py)、[任务调度](../src/webpilot/service.py)、[模型配置](../src/webpilot/config.py)、[网络边界](../src/webpilot/browser/network.py) 与 [HTTPX 的 SNI 扩展说明](https://www.python-httpx.org/advanced/extensions/)。
