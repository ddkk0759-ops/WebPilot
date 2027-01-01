import {
  $, $$, api, blank, dateLabel, duration, escape as h, icon, modal, modes, number, percent,
  assessment, policies, receipt, statusBadge, tokens, tools, usd,
} from "./ui.js";
import {mountPairs, passed} from "./pairing.js";
import {mountDiagnostics} from "./diagnostics.js";
import {mountThresholds} from "./thresholds.js";

const suites = {lab: "栖野动态商城", miniwob: "BrowserGym · MiniWoB"};
const shortModes = {auto: "自动", dom: "DOM", ax: "AX", fusion: "融合", vision: "视觉"};
const metricOptions = {
  success_rate: ["任务成功率", percent], mean_steps: ["平均步数", n => n.toFixed(2)],
  mean_ms: ["平均耗时", duration], mean_tokens: ["平均 Token", n => number(Math.round(n))],
  p95_ms: ["P95 耗时", duration], images: ["模型图片数", number],
};

function reportLabel(info) {
  const exp = info.manifest.experiment;
  return `${suites[exp.suite]} / ${policies[exp.policy]} / ${info.id}`;
}
function graph(summaries, metric) {
  const formatter = metricOptions[metric][1];
  const max = metric === "success_rate" ? 1 : Math.max(1, ...summaries.map(item => item[metric]));
  return summaries.map(item => `<div class="chart-row">
    <span>${h(modes[item.mode])}</span>
    <span class="track" aria-hidden="true"><i class="bar ${item.mode}" style="width:${100*item[metric]/max}%"></i></span>
    <strong>${h(formatter(item[metric]))}</strong>
    <small>${metric === "success_rate" ? `${item.passed} / ${item.total}` : ""}</small>
  </div>`).join("");
}
function comparisons(summaries) {
  return `<div class="swipe-note">左右滑动查看全部指标</div>
  <div class="scroll-table" tabindex="0" role="region" aria-label="运行指标表"><table>
    <thead><tr><th>感知方式</th><th>成功率</th><th>平均步数</th><th>平均耗时</th><th>P95</th>
    <th>平均 Token</th><th>模型调用</th><th>图片数</th><th>平均 API 费用</th></tr></thead>
    <tbody>${summaries.map(item =>
      `<tr><th>${h(modes[item.mode])}</th><td>${percent(item.success_rate)}</td>
        <td>${item.mean_steps.toFixed(2)}</td><td>${duration(item.mean_ms)}</td><td>${duration(item.p95_ms)}</td>
        <td>${item.estimated ? "≈" : ""}${number(Math.round(item.mean_tokens))}</td>
        <td>${number(item.model_calls)}</td><td>${number(item.images)}</td><td>${usd(item.mean_cost_usd)}</td></tr>`
    ).join("")}</tbody>
  </table></div>`;
}
function pricing() {
  return `<details class="pricing"><summary>按其他 API 单价估算费用</summary>
    <div class="rates">
      <label>输入单价<input class="input" id="rate-input" type="number" min="0" max="1000000" step="any" placeholder="美元 / 百万 Token"></label>
      <label>输出单价<input class="input" id="rate-output" type="number" min="0" max="1000000" step="any" placeholder="美元 / 百万 Token"></label>
      <p>沿用本次实验的 Token 计数，仅作为价格情景估算。未计请求最低价、缓存折扣或额外图片费。</p>
    </div>
    <div id="estimate" aria-live="polite"></div>
  </details>`;
}
function estimate(summaries) {
  const input = $("#rate-input").valueAsNumber, output = $("#rate-output").valueAsNumber;
  const target = $("#estimate");
  if (![input, output].every(price => Number.isFinite(price) && price >= 0 && price <= 1000000)) {
    target.textContent = "请同时填写两项非负单价，最高 1,000,000 美元。";
    return;
  }
  target.innerHTML = `<div class="scroll-table" tabindex="0" role="region" aria-label="费用估算表"><table>
    <thead><tr><th>感知方式</th><th>输入 Token</th><th>输出 Token</th><th>每次运行</th><th>每次成功的摊销费用</th><th>预估总费用</th></tr></thead>
    <tbody>${summaries.map(item => {
      const cost = (input * item.input_tokens + output * item.output_tokens) / 1000000;
      return `<tr><th>${h(modes[item.mode])}</th><td>${number(item.input_tokens)}</td><td>${number(item.output_tokens)}</td>
        <td>${usd(cost / item.total)}</td><td>${item.passed ? usd(cost / item.passed) : "—"}</td><td>${usd(cost)}</td></tr>`;
    }).join("")}</tbody></table></div>`;
}
function matrix(exp, trials, title) {
  return `<div class="scroll-table"><table class="matrix">
    <thead><tr><th scope="col">任务</th>${exp.modes.map(mode => `<th scope="col" aria-label="${h(modes[mode])}">
      <span class="full-name">${h(modes[mode])}</span><span class="short-name">${h(shortModes[mode])}</span></th>`).join("")}</tr></thead>
    <tbody>${exp.cases.map(key => `<tr><th scope="row">${h(title(key))}</th>${exp.modes.map(mode => {
      const group = trials.filter(trial => trial.case === key && trial.mode === mode);
      const n = group.filter(passed).length;
      return `<td><button class="cell ${n === group.length ? "green" : n ? "amber" : "red"}"
        type="button" data-case="${h(key)}" data-mode="${mode}"
        aria-label="${h(title(key))}，${h(modes[mode])}，通过 ${n} / ${group.length}，查看轨迹">
        ${n} / ${group.length}${icon("next", 13)}</button></td>`;
    }).join("")}</tr>`).join("")}</tbody>
  </table></div>`;
}
function trialDetails(trial) {
  const {result, trace} = trial;
  const m = result.metrics;
  return `<div class="trial">
    <div class="run-tags">${statusBadge(result.status, result)}
      <span>${m.steps} 步</span><span>${m.actions} 次操作</span><span>${duration(m.elapsed_ms)}</span>
      <span>${number(tokens(m.usage))} Token</span><span>重规划 ${m.replans} 次</span>
      ${m.receipt_answers ? `<span>本机整理 ${number(m.receipt_answers)} 次</span>` : ""}
      ${m.navigation_reuses ? `<span>只读导航 ${number(m.navigation_reuses)} 次</span>` : ""}</div>
    <p>${h(result.goal)}</p><div class="notice ${passed(trial) ? "pass" : ""}">
      ${result.error_code === "stopped" ?
        '<p class="stop-info">策略调用 stop 放弃任务，下面的文字没有作为最终答案接受核验。</p>' : ""}
      <strong>${h(result.answer || result.reason || result.error_code)}</strong>
      ${result.error_code && result.error_code !== "stopped" ? `<p>结束原因 · ${h(result.error_code)}</p>` : ""}
      ${assessment(result.check)}
      ${result.check?.evidence.length ? `<p>${h(result.check.evidence.join(" · "))}</p>` : ""}
    </div>
    <ol class="short-trace">${trace.map(step => {
      const intercepted = ["loop", "blocked", "token_limit", "precondition", "not_sent"].includes(step.outcome);
      const label = [intercepted ? "已拦截" : step.receipt_answer ? "本机整理" : step.reused ? "只读导航" : "", tools[step.tool] || step.tool || "决策异常",
        step.element, step.value].filter(Boolean).join(" ");
      return `<li><details><summary><strong>${h(label)}</strong><span>${h(step.outcome)} · ${duration(step.elapsed_ms)}</span></summary>
        <div><p>${h(step.intent)}　${h(step.detail)}</p>
        ${receipt(step.effect)}
        ${step.usage ? `<p>本步调用 ${number(step.usage.calls)} 次 · 输入 ${number(step.usage.input_tokens)} · 输出 ${number(step.usage.output_tokens)} Token</p>` : ""}
        <p>${h(step.title)} · ${h(step.channels.join(" + "))} · ${h(step.routing)}</p>
        <p>感知 ${duration(step.observe_ms)}　决策 ${duration(step.plan_ms)}　执行 ${duration(step.execute_ms)}　${step.tokens} Token</p>
        ${step.adapted ? `<p>${step.reused ? "复用依据" : "参数修正"}　${h(step.adapted)}</p>` : ""}</div>
      </details></li>`;
    }).join("")}</ol>
  </div>`;
}
function openTrials({name, mode, trials, labels, reportId, signal, path, returnPath, initial = 0}) {
  const dialog = modal(mode ? `${name} · ${modes[mode]}` : name,`<div class="trial-select">${trials.map((trial, index) =>
    `<button class="button" data-trial="${index}"><i class="dot ${passed(trial) ? "success" : "failure"}"></i>${h(labels?.[index] || "种子 " + trial.seed)}</button>`
  ).join("")}${labels ? '<button class="button compare-both" data-trial="2">双栏对照</button>' : ""}
  </div><div id="trial-details"></div>`, "evidence");
  // Only validated IDs reach the URL. The prompt and answer stay in the archive.
  const base = "#reports/" + reportId;
  let anchor;
  const locate = fragment => {
    if (location.hash === fragment) return;
    try { history.replaceState(null, "", fragment); } catch { /* Restricted file:// browser. */ }
  };
  // A native close event can arrive one frame late. Reopening the same link
  // before then would navigate to an unchanged fragment and lose the sample.
  const release = () => {
    observer.disconnect();
    signal.removeEventListener("abort", release);
  };
  const observer = new MutationObserver(() => {
    if (dialog.open) return;
    release();
    if (anchor === location.hash) locate(returnPath || base);
  });
  observer.observe(dialog, {attributes: true, attributeFilter: ["open"]});
  signal.addEventListener("abort", release, {once: true});
  const choose = index => {
    for (const button of $$("[data-trial]", dialog))
      button.setAttribute("aria-pressed", String(Number(button.dataset.trial) === index));
    const both = Boolean(labels && index === 2);
    dialog.classList.toggle("side-by-side", both);
    anchor = base + "/" + (path || `trial/${mode}/${trials[index].case}/${trials[index].seed}`);
    locate(anchor);
    $("#trial-details").innerHTML = both ? trials.map((trial, i) =>
      `<div><h3>${i ? "比较组" : "基准组"} · ${h(labels[i])}</h3>${trialDetails(trial)}</div>`
    ).join("") : trialDetails(trials[index]);
  };
  for (const button of $$("[data-trial]", dialog))
    button.onclick = () => choose(Number(button.dataset.trial));
  choose(labels && matchMedia("(min-width: 900px)").matches ? 2 : initial);
}
function metadata(report) {
  const info = report.manifest, run = info.runtime, plan = info.experiment;
  const entries = [
    ["任务数量", `${plan.cases.length} 个任务 × ${plan.seeds.length} 个种子 × ${plan.modes.length} 种感知方式`],
    ["随机种子", plan.seeds.join("、")],
    ["决策策略", run.model || policies[plan.policy]],
    ...(plan.reuse_navigation ? [["只读导航", "加购确认后可直接打开购物袋"]] : []),
    ...(plan.finish_from_receipt ? [["回执整理", "重读回执一致时由本机整理答案，仍需独立核验"]] : []),
    ["步数与时限", `${plan.budget.steps} 步 · ${plan.budget.seconds} 秒`],
    ["运行环境", `Python ${run.python} · Playwright ${run.playwright}${run.browsergym ? " · BrowserGym " + run.browsergym : ""}`],
    ["完成时间", dateLabel(report.finished_at)],
    ["代码指纹", info.fingerprint.slice(0, 12)],
  ];
  return `<div class="facts">${entries.map(([key, value]) =>
    `<div class="fact"><span>${h(key)}</span><div>${h(value)}</div></div>`).join("")}</div>`;
}
export async function reportsView(app, signal, id) {
  const reports = app.archive ? app.archive.map(item => ({
    id: item.id, manifest: item.report.manifest, finished_at: item.report.finished_at,
  }))
    : await api("reports");
  if (signal.aborted) return;
  const main = $("#main");
  if (!reports.length) {
    main.innerHTML = `<div class="page-head"><h1>评测报告</h1></div><section class="panel">
      ${blank("chart", "还没有完整报告", "在项目根目录执行以下命令生成一份本地对照报告，完成后刷新此页。",
        '<pre>.venv/bin/webpilot bench --suite lab --policy local --out reports/lab-local</pre><button class="button" id="reload">刷新</button>')}</section>`;
    $("#reload").onclick = () => location.reload();
    return;
  }
  const chosen = reports.find(item => item.id === id) || (app.archive && reports[0]) || reports.find(item => {
    const experiment = item.manifest.experiment;
    return experiment.suite === "lab" && experiment.policy === "model" && experiment.modes.length >= 4;
  }) || reports[0];
  const name = chosen.id;
  const saved = app.archive?.find(item => item.id === name);
  const report = saved?.report || await api("reports/" + name);
  if (signal.aborted) return;
  const {summaries, trials} = report;
  const exp = report.manifest.experiment;
  const title = key => exp.suite === "lab" ?
    app.scenarios.find(item => item.id === key)?.title || key : key;
  function fileLink(format, label) {
    let href = "/api/reports/" + name + "/download/" + format;
    const filename = "webpilot-" + name + "." + format;
    if (saved) {
      const file = format === "csv" ? new Blob(["\ufeff", saved.csv], {type: "text/csv;charset=utf-8"})
        : new Blob([JSON.stringify(report, null, 2) + "\n"], {type: "application/json"});
      href = URL.createObjectURL(file);
      signal.addEventListener("abort", () => URL.revokeObjectURL(href), {once: true});
    }
    return `<a class="button" href="${h(href)}" download="${h(filename)}">${icon(format === "html" ? "file" : "download", 16)}${h(label)}</a>`;
  }
  main.innerHTML = `<div class="page-head"><h1>评测报告</h1>
    <div class="row head-actions">${saved ? "" : fileLink("html", "离线报告")}
      ${fileLink("csv", "CSV")}${fileLink("json", "JSON")}</div></div>
    <div class="report-filters">
      <div class="select-field">${icon("layers", 17)}<select id="report" aria-label="选择评测报告">
        ${reports.map(item => `<option value="${h(item.id)}" ${item.id === name ? "selected" : ""}>${h(reportLabel(item))}</option>`).join("")}
      </select>${icon("down", 15)}</div>
      <span>${trials.length} 次运行　·　${dateLabel(report.finished_at)} 完成</span>
    </div>
    <div class="report-grid">
      <section class="panel chart">
        <div class="line"><h2>感知方式对照</h2><div class="select-field compact">
          <select id="metric" aria-label="图表指标">${Object.entries(metricOptions).map(([key, [text]]) =>
            `<option value="${key}">${text}</option>`).join("")}</select>${icon("down", 14)}</div></div>
        <div id="graph" aria-live="polite">${graph(summaries, "success_rate")}</div>
      </section>
      <section class="panel meta"><h2>实验配置</h2>${metadata(report)}</section>
    </div>
    <section class="panel table-panel">
      <div class="line measure-head"><h2>运行指标</h2><div id="quick-pairs"></div></div>
      ${comparisons(summaries)}
      <p class="footnote">平均步数与延迟包含失败样本。调用次数和图片数为总计。API 费用不包含本地硬件及电力成本。</p>
      <details class="pricing" id="paired"></details>
      <details class="pricing" id="thresholds"></details>
      <details class="pricing" id="diagnostics"></details>
      ${exp.policy === "model" ? pricing() : ""}
    </section>
    <section class="panel table-panel"><div class="line"><h2>逐任务结果</h2>
      <span class="muted">通过数 / 样本数 · 点击查看各个种子的执行轨迹</span></div>${matrix(exp, trials, title)}
    </section>`;
  const parts = location.hash.slice(1).split("/");
  const route = parts[0] === "reports" && parts[1] === name ? parts.slice(2) : [];
  function unavailable() {
    if (signal.aborted || $("#report-warning")) return;
    const warning = document.createElement("div");
    warning.className = "notice report-warning";
    warning.id = "report-warning";
    warning.setAttribute("role", "status");
    warning.textContent = "未找到链接中的报告或轨迹。请确认此文件包含所需的实验，再从下方选择记录。";
    $(".report-filters").after(warning);
  }
  const open = options => openTrials({reportId: name, signal, ...options});
  mountPairs({
    app, reports, name, report, signal, title, route, unavailable, inspect: (row, labels, path, returnPath) => {
      open({name: `${title(row.a.case)} · 种子 ${row.a.seed}`, trials: [row.a, row.b], labels, path, returnPath});
    },
  });
  mountThresholds({
    report, name, title, route, signal, unavailable,
    inspect: (row, returnPath) => open({name: title(row.case), mode: row.mode, trials: [row], returnPath}),
  });
  mountDiagnostics(report, title, row => {
    open({name: title(row.case), mode: row.mode, trials: [row]});
    const terminal = row.trace.findLastIndex(step => step.outcome === row.result.error_code);
    const issue = terminal >= 0 ? terminal : row.trace.findIndex(step =>
      !["ok","verified","reward"].includes(step.outcome));
    if (issue >= 0) {
      const entry = $$(".short-trace details")[issue];
      entry.open = true;
      entry.scrollIntoView({block: "center"});
    }
  });
  $("#report").onchange = event => { location.hash = "reports/" + event.target.value; };
  $("#metric").onchange = event => { $("#graph").innerHTML = graph(summaries, event.target.value); };
  for (const input of $$(".rates input")) input.oninput = () => estimate(summaries);
  function openGroup(task, mode, seed) {
    if (!exp.cases.includes(task) || !exp.modes.includes(mode)) return unavailable();
    const group = exp.seeds.map(seed => trials.find(trial =>
      trial.case === task && trial.mode === mode && trial.seed === seed));
    const initial = seed === undefined ? 0 : group.findIndex(t => String(t.seed) === seed);
    if (initial < 0) return unavailable();
    open({name: title(task), mode, trials: group, initial});
  }
  $(".matrix").onclick = event => {
    const button = event.target.closest("[data-case]");
    if (button) openGroup(button.dataset.case, button.dataset.mode);
  };
  if (route[0] === "trial" && route.length === 4) openGroup(route[2], route[1], route[3]);
  else if ((id && id !== name) || (route.length && !["pair", "limit"].includes(route[0]))) unavailable();
}
