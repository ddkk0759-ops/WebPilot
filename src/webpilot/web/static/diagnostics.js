/* Local report analysis. Use the same records and pass condition as the matrix. */
import {$, duration, escape as h, icon, modes, number, percent, statusBadge, tokens} from "./ui.js";
import {passed} from "./pairing.js";

const stageNames = ["感知", "决策", "执行与核验", "其他"];
const reasons = {
  stopped: "主动停止", invalid_decision: "动作格式错误", loop: "重复动作", stale: "定位失效",
  timeout: "任务超时", action_timeout: "单步超时", model_timeout: "模型超时",
  step_limit: "步数用尽", token_limit: "Token 用尽", no_reward: "环境未给正奖励",
  gym_action: "环境动作失败", verification_failed: "核验未通过", precondition: "未满足提交条件",
  unverified: "缺少独立验收", blocked: "访问被拦截", rejected: "站点拒绝操作",
  not_sent: "写入未发送", write_unknown: "写入结果未核实", page_changed: "页面已变化",
};
const code = row => row.result.error_code || row.result.status;
const retried = row => row.result.metrics.replans > 0 && passed(row);
const evidenceFilters = new Map([
  ["constraint", ["有页面依据的停止", row => Boolean(row.result.check?.assessment?.stop_reason)]],
  ["confirmed", ["取得写入回执", row => row.trace.some(s => s.effect?.status === "confirmed")]],
  ["recovered", ["中断后确认写入", row => row.trace.some(s => s.effect?.interruption && s.effect.status === "confirmed")]],
  ["prevented", ["拦截过写入", row => row.trace.some(s => ["prevented", "not_sent"].includes(s.effect?.status))]],
  ["unknown", ["写入结果未核实", row => row.trace.some(s => s.effect?.status === "unknown")]],
  ["reused", ["复用只读导航", row => row.result.metrics.navigation_reuses > 0]],
  ["receipt", ["本机整理答案", row => row.result.metrics.receipt_answers > 0]],
]);
const orders = {
  time: row => row.result.metrics.elapsed_ms,
  usage: row => tokens(row.result.metrics.usage),
  retry: row => row.result.metrics.replans,
  steps: row => row.result.metrics.steps,
};

function timing(rows) {
  if (!rows.length) return "";
  const total = rows.reduce((acc, row) => acc + row.result.metrics.elapsed_ms, 0);
  const sums = [0,0,0,0];
  for (const row of rows) for (const s of row.trace) {
    sums[0] += s.observe_ms;
    sums[1] += s.plan_ms;
    sums[2] += s.execute_ms;
  }
  sums[3] = Math.max(0, total - sums[0] - sums[1] - sums[2]);
  const scale = sums.reduce((a,b) => a + b, 0) || 1;
  return `<div class="latency-heading"><strong>平均耗时 ${duration(total / rows.length)}</strong>
    <span>${rows.length} 次运行 · 按当前筛选统计</span></div>
    <div class="latency-bar" aria-hidden="true">${sums.map((ms, i) =>
      `<i class="stage-${i}" style="width:${100*ms/scale}%"></i>`).join("")}</div>
    <div class="latency-parts">${sums.map((ms, i) =>
      `<span><i class="stage-${i}"></i>${stageNames[i]} <strong>${duration(ms / rows.length)}</strong>
      <small>${percent(ms / scale)}</small></span>`).join("")}</div>
    <p class="footnote">其他耗时包括初始化、等待和中断前尚未写入轨迹的时间。各项有取整误差。</p>`;
}

export function mountDiagnostics(report, title, inspect) {
  const root = $("#diagnostics");
  const options = report.manifest.experiment.modes;
  const initial = options.includes("auto") ? "auto" : options[0];
  root.innerHTML = `<summary>查看耗时分解与异常记录</summary><div class="pair-body">
    <div class="pair-fields">
      <label>感知方式<select id="diag-mode">${options.map(key =>
        `<option value="${key}" ${key === initial ? "selected" : ""}>${h(modes[key])}</option>`).join("")}</select></label>
      <label>运行结果<select id="diag-type"></select></label>
      <label>排列顺序<select id="diag-order">
        <option value="time">用时从长到短</option><option value="usage">Token 从多到少</option>
        <option value="retry">重规划次数从多到少</option><option value="steps">步数从多到少</option>
      </select></label>
    </div>
    <div id="diag-aggregate" aria-live="polite"></div>
    <div id="diag-list"></div>
    <div class="diag-nav"><span id="diag-position" aria-live="polite"></span>
      <button class="button" id="diag-prev" type="button">上一页</button>
      <button class="button" id="diag-next" type="button">下一页</button>
    </div>
  </div>`;
  const mode = $("#diag-mode"), filter = $("#diag-type"), order = $("#diag-order");
  const previous = $("#diag-prev"), next = $("#diag-next");
  const limit = 6;
  let group = [], rows = [], offset = 0;
  function page() {
    $("#diag-list").innerHTML = rows.slice(offset,offset+limit).map((row, i) => {
      const m = row.result.metrics;
      const tag = passed(row) ? (retried(row) ? "重规划后通过" : "直接通过") : reasons[code(row)] || code(row);
      return `<button type="button" class="diag-row" data-diagnostic="${offset+i}">
        ${statusBadge(row.result.status, row.result)}
        <strong>${h(title(row.case))}<small>种子 ${row.seed}</small></strong>
        <span>${h(tag)}</span><span>${m.steps} 步 · 重规划 ${m.replans} 次</span>
        <span>${m.usage.estimated ? "≈" : ""}${number(tokens(m.usage))} Token</span>
        <b>${duration(m.elapsed_ms)}</b>${icon("next", 15)}</button>`;
    }).join("") || '<p class="muted">这个条件下没有运行记录。</p>';
    $("#diag-position").textContent = rows.length ? `${offset+1}–${Math.min(rows.length, offset+limit)} / ${rows.length}` : "0 次运行";
    previous.disabled = !offset;
    next.disabled = offset+limit >= rows.length;
    $(".diag-nav",root).hidden = rows.length <= limit;
  }
  function refresh() {
    const kind = filter.value, score = orders[order.value];
    const condition = evidenceFilters.get(kind)?.[1];
    rows = group.filter(row => kind === "all" || (kind === "retry" && retried(row)) || condition?.(row) ||
      (!passed(row) && (kind === "failed" || kind === "error/" + code(row))));
    rows.sort((a,b) => score(b) - score(a));
    offset = 0;
    $("#diag-aggregate").innerHTML = timing(rows);
    page();
  }
  function changeMode() {
    const counts = new Map();
    group = report.trials.filter(row => row.mode === mode.value);
    const failures = group.filter(row => !passed(row));
    for (const row of failures) counts.set(code(row), (counts.get(code(row)) || 0) + 1);
    const entries = [
      ["all", "全部运行", group.length], ["failed", "全部未通过", failures.length],
      ["retry", "重规划后通过", group.filter(retried).length],
      ...Array.from(evidenceFilters, ([key,[label,test]]) => [key, label, group.filter(test).length]).filter(entry => entry[2]),
      ...Array.from(counts, ([reason,n]) => ["error/" + reason, reasons[reason] || reason, n]),
    ];
    const current = filter.value;
    filter.innerHTML = entries.map(([value,label,n]) =>
      `<option value="${h(value)}" ${n ? "" : "disabled"}>${h(label)}（${n}）</option>`).join("");
    if (entries.some(([v,,n]) => v === current && n)) filter.value = current;
    refresh();
  }
  $("#diag-list").onclick = event => {
    const row = event.target.closest("[data-diagnostic]");
    if (row) inspect(rows[Number(row.dataset.diagnostic)]);
  };
  mode.onchange = changeMode;
  filter.onchange = order.onchange = refresh;
  previous.onclick = () => { offset = Math.max(0,offset-limit); page(); };
  next.onclick = () => { if (offset+limit < rows.length) offset += limit; page(); };
  changeMode();
}
