# 第三方网页读表与填写 · MiniWoB++

[在工作台自己试](../../docs/guide.md#读表后填写两个输入框)　·　[任务、种子和计分规则](protocol.md)　·　[页面采集](../../src/webpilot/eval/gym.js)　·　[填写与回读](../../src/webpilot/agent/transcription.py)

**在表格里找对了词，下一步能填对框吗？** 下图来自 MiniWoB++ 的双框任务，种子 42。Language 在表中排第一，在表单里却排第二。环境要求填好每一项，再提交。

![表格里 Language 在第一行，表单里 Gender 在第一个框，Language 在第二个框](../../src/webpilot/web/static/previews/miniwob-read-table-2.jpg)

## 开发组

六个种子，每个种子各运行一次单框和双框。三个版本用相同的本机 Qwen3-VL-4B 和自动感知。所有动作都由模型决策，提交后由第三方环境给分。点击第一列可查看真正的运行记录。

| 实现 | 单框正奖励 | 双框正奖励 | 合计 | 调用 | 图像输入 | 输入与输出 Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [原版，仅增加任务入口](original-dev.json) | 4/6 | 4/6 | 8/12 | 43 | 29 | 31,093 |
| [增加同排标签，保留原版表单检查](labels-dev.json) | 4/6 | 5/6 | 9/12 | 39 | 0 | 23,349 |
| [增加同排标签、行值提示和回读检查](paired-dev.json) | 6/6 | 6/6 | 12/12 | 30 | 0 | 18,797 |

- **标签能省下截图。** 双框页面的两个标签与文本框没有原生绑定。原版观察到两个无名称控件，每轮都向模型发送截图。在这六次双框运行里，同排位置足以区分它们。开启布局推断后，自动感知没有再请求图像。
- **少发截图也可能填错。** 仅增加标签时，种子 202 的双框题仍因重复动作停下。单框题只有一个框，单靠标签也没有改善取值。完整版每次都从可见正文的两列重建唯一键值关系，向模型提示下一处差异，按当前输入判断是否允许提交。这里同时调整了提示和提交检查，无法仅从这组结果归因到其中一项。
- **种子 42 的双框题**，原版 6 次调用后停止，消耗 4,979 Token。只加标签后 4 次调用完成。完整版先填入 Female，再填入 English，最后提交，3 次调用消耗 1,898 Token。请对照三份记录中 `case` 为 `read-table-2`、`seed` 为 42 的条目。

开发组用于定位错误。这些数字不代表整个 MiniWoB++、任意站点的成功率，或不借助行值提示的模型能力。单框页面明确点名要抄写的字段，双框页面明确要求逐项填写。本地规则可执行同样的任务，未并入上述统计。

## 如何运行

先按[安装说明](../../docs/guide.md#单独运行-browsergym-任务)准备好本机 BrowserGym 环境。第一条用本地规则跑一次。第二条需要[配置好本地模型](../../docs/guide.md#模型配置)，输出目录须为空或不存在。

```bash
.venv/bin/webpilot gym --case read-table-2 --seed 42 --replay my-form.html

WEBPILOT_MODEL_TIMEOUT=90 WEBPILOT_CONTEXT_WINDOW=5120 .venv/bin/webpilot bench \
  --suite miniwob --cases read-table read-table-2 --policy model --modes auto \
  --seeds 42 101 202 303 404 505 --max-steps 6 --replans 3 --timeout 180 \
  --out .cache/my-forms
```

所有报告保留 `webpilot bench` 生成的 `report.json`，按版本和分组另存。每份包含运行清单、全部任务、逐步决策、最终奖励和汇总。没有提交本机日志或服务密钥。示例图适用 [MiniWoB++ 的许可](../../src/webpilot/web/static/previews/MiniWoB-LICENSE.txt)。

## 版本与范围

原版在 [880c7dd](https://github.com/ddkk0759-ops/WebPilot/tree/880c7dd) 基础上应用[任务名注册补丁](registry.patch)。布局组是额外的开发诊断，在完整版本目录中仅把 `src/webpilot/agent/forms.py` 恢复为 880c7dd 中的文件。此操作同时关掉新增的行值提醒与提交检查，保留输入框标签、感知路由和改进后的轨迹记录。这里的模型策略不会调用本地规则规划器。

同一机器上推理的缓存、负荷与字体可能影响表现。运行顺序是原版、完整版、仅增加标签的诊断版。没有把耗时差异计作改进收益。
