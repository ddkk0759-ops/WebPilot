/* Descriptive cutoffs on completed trials. Never simulate an unobserved decision. */
import {$, escape as h, modes, number, percent, tokens} from "./ui.js";
import {passed} from "./pairing.js";

const fields = {
  steps: {label: "决策步数", unit: "步", get: m => m.steps},
  replans: {label: "重规划次数", unit: "次", get: m => m.replans},
  tokens: {label: "总 Token", unit: "Token", get: m => tokens(m.usage)},
  seconds: {label: "任务耗时", unit: "秒", get: m => m.elapsed_ms / 1000},
};
function distribution(label, rows, inside) {
  const valid = rows.filter(passed);
  const kept = valid.filter(inside).length;
  const late = valid.length - kept;
  const ratio = n => n / rows.length;
  const width = n => `width:${100 * ratio(n)}%`;
  return `<div class="cut-row" data-cut-mode="${label}">
    <span>${h(modes[label])}</span>
    <div class="cut-bar" aria-hidden="true"><i style="${width(kept)}"></i><b style="${width(late)}"></b></div>
    <strong>${percent(ratio(kept))}</strong>
    <span>${kept} / ${rows.length}</span><small>超出 ${late} 项</small>
  </div>`;
}
export function mountThresholds({report, name, title, inspect, route, signal, unavailable}) {
  const root = $("#thresholds");
  const plan = report.manifest.experiment;
  const groups = plan.modes.map(mode => [mode, report.trials.filter(t => t.mode === mode)]);
  const completed = report.trials.filter(passed);
  const keys = Object.keys(fields).filter(k => k !== "tokens" || plan.policy === "model");
  root.innerHTML = `<summary>按步数、重规划次数、耗时${plan.policy === "model" ? "或 Token" : ""}筛选成功任务</summary>
    <div class="pair-body">
      <div class="cut-controls">
        <label for="cut-field">单次任务上限</label>
        <select id="cut-field">${keys.map(k => `<option value="${k}">${fields[k].label}</option>`).join("")}</select>
        <input id="cut-range" type="range" min="0" aria-label="调整完成条件">
        <div class="cut-entry">
          <input id="cut-value" type="number" min="0" aria-label="输入完成条件"><span id="cut-unit"></span>
        </div>
      </div>
      <div class="cut-legend">
        <span><i class="solid"></i>条件内通过</span><span><i class="striped"></i>通过但超出条件</span>
        <span><i></i>未通过</span>
      </div>
      <div id="cut-chart" aria-live="polite"></div>
      <div class="pair-browser" id="cut-late">
        <label for="cut-choice">通过但超出条件</label>
        <select id="cut-choice"></select>
        <button type="button" class="button" id="cut-open">查看轨迹</button>
      </div>
      <p class="footnote">分母为该模式的全部运行。仅按原始记录筛选，不会重新运行。改变实际预算可能影响模型决策。</p>
    </div>`;
  const select = $("#cut-field"), range = $("#cut-range"), input = $("#cut-value");
  const choice = $("#cut-choice");
  const base = "#reports/" + name;
  const anchor = () => base + "/limit/" + select.value + "/" + range.value;
  function locate(url) {
    if (location.hash === url || signal.aborted) return;
    try { history.replaceState(null, "", url); } catch { /* Some file viewers disallow it. */ }
  }
  let late = [];
  function render() {
    const field = fields[select.value];
    const inside = row => field.get(row.result.metrics) <= Number(range.value);
    range.setAttribute("aria-valuetext", field.label + "不超过 " + range.value + " " + field.unit);
    $("#cut-chart").innerHTML = groups.map(([key, rows]) => distribution(key, rows, inside)).join("");
    late = completed.filter(t => !inside(t)).sort((a,b) =>
      field.get(a.result.metrics) - field.get(b.result.metrics));
    $("#cut-late").hidden = !late.length;
    choice.innerHTML = late.map((t,i) =>
      `<option value="${i}">${h(modes[t.mode])} · ${h(title(t.case))} · 种子 ${t.seed} · ${number(field.get(t.result.metrics))} ${field.unit}</option>`
    ).join("");
  }
  function setup() {
    const key = select.value, field = fields[key];
    const values = completed.map(row => field.get(row.result.metrics)).sort((a,b) => a-b);
    const scale = key === "seconds" ? 10 : 1;
    const ceiling = n => Math.ceil(n * scale) / scale;
    const max = ceiling(report.trials.reduce((m,t) => Math.max(m, field.get(t.result.metrics)), 0));
    const median = ceiling(values[Math.floor((values.length-1)/2)] || 0);
    range.step = input.step = String(1 / scale);
    range.max = input.max = String(max);
    range.disabled = input.disabled = max === 0;
    range.value = String(median);
    input.value = range.value;
    input.setAttribute("aria-label", field.label + "上限（" + field.unit + "）");
    $("#cut-unit").textContent = field.unit;
    render();
  }
  range.oninput = () => { input.value = range.value; render(); };
  range.onchange = () => locate(anchor());
  input.oninput = () => {
    if (input.value !== "" && input.validity.valid) {
      range.value = input.value;
      render();
    }
  };
  input.onchange = () => {
    if (input.value !== "") range.value = input.value;
    input.value = range.value;
    render();
    locate(anchor());
  };
  input.onblur = () => { if (input.value === "" || !input.validity.valid) input.onchange(); };
  $("#cut-open").onclick = () => {
    const trial = late[Number(choice.value)];
    if (trial) inspect(trial, anchor());
  };
  select.onchange = () => { setup(); locate(anchor()); };
  root.ontoggle = () => {
    if (!root.open && location.hash.startsWith(base + "/limit/")) locate(base);
  };
  setup();
  if (route[0] === "limit") {
    const [, key, value] = route;
    if (route.length !== 3 || !keys.includes(key) || !/^\d{1,10}(?:\.\d)?$/.test(value))
      return unavailable();
    select.value = key;
    setup();
    input.value = value;
    if (!input.validity.valid || Number(value) > Number(input.max)) {
      setup();
      return unavailable();
    }
    range.value = input.value;
    render();
    root.open = true;
    requestAnimationFrame(() => {
      if (signal.aborted || !root.open) return;
      $("summary", root).focus({preventScroll: true});
      root.scrollIntoView({block: "start"});
    });
  }
}
