import {$, api, escape as h, icon, modes, number, tokens} from "./ui.js";

export const passed = trial => trial.result.status === "succeeded" &&
  trial.result.check?.passed && trial.result.check?.independent;

function compatible(a, b) {
  const same = (left, right) => left.length === right.length && left.every(item => right.includes(item));
  return a.suite === b.suite && same(a.cases, b.cases) && same(a.seeds, b.seeds) &&
    Object.keys(a.budget).every(key => a.budget[key] === b.budget[key]);
}
function pairRows(first, second) {
  const key = t => t.case + "/" + t.seed;
  const lookup = new Map(second.map(t => [key(t), t]));
  if (!first.length || lookup.size !== first.length) throw new Error("两组的样本数量不一致。");
  return first.map(a => {
    const b = lookup.get(key(a));
    if (!b || a.result.goal !== b.result.goal) throw new Error("任务目标不一致，无法进行配对比较。");
    return {a, b, before: Boolean(passed(a)), after: Boolean(passed(b))};
  });
}
function metrics(rows) {
  const mean = fn => rows.reduce((total, t) => total + fn(t.result.metrics), 0) / rows.length;
  return {
    steps: mean(m => m.steps), elapsed: mean(m => m.elapsed_ms / 1000),
    tokens: mean(m => tokens(m.usage)),
    calls: rows.reduce((total, t) => total + t.result.metrics.usage.calls, 0),
    receipts: rows.reduce((total, t) => total + (t.result.metrics.receipt_answers || 0), 0),
    images: rows.reduce((total, t) => total + t.result.metrics.usage.images, 0),
  };
}
function shifts(pairs, indexes) {
  // Preserve the full pair index even when the view is filtered to joint successes.
  const fields = [
    ["steps", "步数", m => m.steps],
    ["elapsed", "耗时（毫秒）", m => m.elapsed_ms],
    ["tokens", "Token", m => tokens(m.usage)],
    ["calls", "模型调用", m => m.usage.calls],
    ["images", "图片数", m => m.usage.images],
  ];
  const lines = fields.map(([key, label, read]) => {
    const sorted = pairs.map(pair => ({
      value: read(pair.b.result.metrics) - read(pair.a.result.metrics),
      index: indexes.get(pair),
    })).sort((a, b) => a.value - b.value);
    const low = sorted.filter(row => row.value < 0);
    const high = sorted.filter(row => row.value > 0);
    const middle = (sorted[Math.floor((sorted.length - 1) / 2)].value +
      sorted[Math.floor(sorted.length / 2)].value) / 2;
    const endpoint = (items, row, direction) => {
      if (!row) return "0";
      const tooltip = label + direction + "最多的一对，差值 " + number(row.value);
      return `<button class="text-button" type="button" data-shift-index="${row.index}"
        title="${tooltip}" aria-label="${items.length} 对${direction}，查看${tooltip}">${items.length} ${icon("next",12)}</button>`;
    };
    return `<tr data-stat="${key}"><th scope="row">${label}</th>
      <td>${endpoint(low, low[0], "减少")}</td><td>${sorted.length - low.length - high.length}</td>
      <td>${endpoint(high, high.at(-1), "增加")}</td><td>${middle > 0 ? "+" : ""}${number(middle)}</td></tr>`;
  });
  return `<p class="pair-verdict">逐对变化 · ${pairs.length} 对</p>
    <p class="footnote">先用比较组减去基准组，再取中位数。点击数量可打开该方向上变化最大的一对。</p>
    <div class="scroll-table" tabindex="0" role="region" aria-label="逐对资源变化">
      <table><thead><tr><th>指标</th><th>减少</th><th>持平</th><th>增加</th><th>差值中位数</th></tr></thead>
      <tbody>${lines.join("")}</tbody></table>
    </div>`;
}
function receiptSources(pairs, indexes) {
  if (!pairs.some(({a, b}) => a.result.metrics.receipt_answers || b.result.metrics.receipt_answers)) return "";
  const actions = trial => JSON.stringify(trial.trace.slice(0,-1).map(s => [
    s.title, s.tool, s.element, s.value, s.outcome, s.channels,
    s.effect?.operation, s.effect?.status, s.effect?.before, s.effect?.after,
  ]));
  const changed = [], same = [], other = [];
  for (const row of pairs) {
    const left = row.a.trace.at(-1), right = row.b.trace.at(-1);
    const model = left?.receipt_answer ? right : left;
    if (row.before && row.after && left?.tool === "finish" && right?.tool === "finish" &&
        Boolean(left.receipt_answer) !== Boolean(right.receipt_answer) && model?.usage?.calls === 1) {
      (actions(row.a) === actions(row.b) ? same : changed).push(row);
    } else other.push(row);
  }
  const button = (group, label) => group.length ?
    `<button type="button" class="text-button" data-pair-index="${indexes.get(group[0])}">${label} ${group.length} 对 ${icon("next",12)}</button>`
    : `<span>${label} 0 对</span>`;
  return `<div id="receipt-diff"><p class="pair-verdict">哪些任务只换了最后一步？</p>
    <div class="row">${button(same, "前序操作相同")}${button(changed, "前序操作也有变化")}${button(other, "其余样本")}</div>
    <p class="footnote">前两类均为两组都通过，末步分别由模型和本机作答。对比此前的页面标题、操作、目标控件、输入值、感知方式和操作结果。点击数量查看首个样本。</p></div>`;
}
function table(pairs, indexes) {
  if (!pairs.length) return '<p class="muted">没有共同通过的样本。</p>';
  const a = metrics(pairs.map(t => t.a)), b = metrics(pairs.map(t => t.b));
  const rows = [
    ["steps", "平均步数", n => n.toFixed(2)],
    ["elapsed", "平均耗时", n => n.toFixed(2) + " s"],
    ["tokens", "平均 Token", n => number(Math.round(n))],
    ["calls", "模型调用总数", number],
    ...(a.receipts || b.receipts ? [["receipts", "本机整理次数", number]] : []),
    ["images", "图片总数", number],
  ];
  return `<div class="scroll-table" tabindex="0" role="region" aria-label="配对资源比较">
    <table><thead><tr><th>指标</th><th>基准组</th><th>比较组</th><th>相对变化</th></tr></thead>
    <tbody>${rows.map(([key, label, format]) => {
      const delta = a[key] ? (b[key] / a[key] - 1) * 100 : null;
      const change = delta === null ? "—" : (delta > 0 ? "+" : "") + delta.toFixed(1) + "%";
      return `<tr><th>${label}</th><td>${format(a[key])}</td><td>${format(b[key])}</td><td>${change}</td></tr>`;
    }).join("")}</tbody></table>
  </div>${receiptSources(pairs, indexes)}${shifts(pairs, indexes)}`;
}
function display(target, pairs, warnings, title, inspect) {
  const identical = pairs.filter(row => row.before && row.after);
  const gained = pairs.filter(row => !row.before && row.after);
  const lost = pairs.filter(row => row.before && !row.after);
  const neither = pairs.filter(row => !row.before && !row.after);
  const change = (gained.length - lost.length) / pairs.length * 100;
  const summary = change === 0 ? "成功率持平" : `成功率${change > 0 ? "上升" : "下降"} ${Math.abs(change).toFixed(1)} 个百分点`;
  const indexes = new Map(pairs.map((row, i) => [row, i]));
  const details = (rows, label) => !rows.length ? "" :
    `<div class="pair-diff"><strong>${label}</strong>${rows.slice(0,6).map(row =>
      `<button class="button" data-pair-index="${indexes.get(row)}" type="button">${h(title(row.a.case))} · ${row.a.seed}</button>`
    ).join("")}</div>`;
  const choices = (rows, label) => !rows.length ? "" :
    `<optgroup label="${label}">${rows.map(row =>
      `<option value="${indexes.get(row)}">${h(title(row.a.case))} · ${row.a.seed} · ${label}</option>`
    ).join("")}</optgroup>`;
  target.innerHTML = `<p class="pair-verdict">${pairs.length} 对样本 · ${summary}</p>
    <p class="muted">基准组通过 ${identical.length + lost.length} 项，比较组通过 ${identical.length + gained.length} 项。
      共同通过 ${identical.length} 对，新增通过 ${gained.length} 对，新增失败 ${lost.length} 对，均未通过 ${neither.length} 对。</p>
    ${details(gained, "新增通过")}${details(lost, "新增失败")}
    <div class="pair-browser">
      <label for="pair-choice">全部配对</label>
      <select id="pair-choice">
        ${choices(gained,"新增通过")}${choices(lost,"新增失败")}${choices(neither,"均未通过")}${choices(identical,"共同通过")}
      </select>
      <button class="button" type="button" id="open-pair">对照轨迹</button>
    </div>
    <label class="subset"><input id="common" type="checkbox" ${identical.length ? "" : "disabled"}>仅比较两组都通过的样本（${identical.length} 对）</label>
    <div id="paired-table">${table(pairs, indexes)}</div>
    <p class="footnote">按任务和种子配对。相对变化以基准组为分母，分母为 0 时显示横线。提前失败也可能减少用量。${h(warnings)}</p>`;
  $("#common", target).onchange = event => {
    $("#paired-table", target).innerHTML = table(event.target.checked ? identical : pairs, indexes);
  };
  const choice = $("#pair-choice", target);
  const selectPair = row => {
    choice.value = String(indexes.get(row));
    inspect(row);
  };
  $("#open-pair", target).onclick = () => selectPair(pairs[Number(choice.value)]);
  target.onclick = event => {
    const button = event.target.closest("[data-pair-index]");
    if (button) selectPair(pairs[Number(button.dataset.pairIndex)]);
    const shift = event.target.closest("[data-shift-index]");
    if (shift) selectPair(pairs[Number(shift.dataset.shiftIndex)]);
  };
  return selectPair;
}

function caveats(a, b) {
  const messages = [];
  if (a.experiment.policy !== b.experiment.policy)
    messages.push("两组决策策略不同，规则策略没有模型开销。");
  if (Boolean(a.experiment.reuse_navigation) !== Boolean(b.experiment.reuse_navigation))
    messages.push("两组只读导航设置不同，复用导航的步骤无需调用模型。");
  if (Boolean(a.experiment.finish_from_receipt) !== Boolean(b.experiment.finish_from_receipt))
    messages.push("两组回执整理设置不同。本机整理的答案不消耗模型调用，仍需独立核验。");
  if (a.runtime.model && b.runtime.model && a.runtime.model !== b.runtime.model)
    messages.push("两组模型不同，Token 计数口径可能不同。");
  if (a.fingerprint !== b.fingerprint)
    messages.push("两组源码版本不同，结果可能受多项改动影响。");
  if (a.runtime.context_window !== b.runtime.context_window)
    messages.push("两组记录的上下文窗口大小不同或有一组缺少该记录。");
  return messages.join("");
}

function matchingRuntime(a, b) {
  const fields = ["model", "backend", "temperature", "response_format", "model_timeout",
    "max_output", "miniwob_sha256"];
  return fields.every(key => a[key] === b[key]) &&
    (!a.context_window || !b.context_window || a.context_window === b.context_window);
}

// Offer one within-report comparison and the nearest compatible code revision.
// This shortcut never joins cases on position. The full goal check runs in pairRows.
function quickPairs(reports, report, name, groups, choose) {
  const area = $("#quick-pairs");
  function shortcut(id, label, note, left, right) {
    const button = document.createElement("button");
    button.type = "button";
    button.id = id;
    button.className = "quick-pair";
    button.setAttribute("aria-controls", "paired");
    button.innerHTML = `<span>${h(label)}</span><strong>${h(note)}</strong>${icon("next",14)}`;
    button.title = left.label + " → " + right.label;
    button.onclick = () => choose(left, right);
    area.append(button);
  }
  const group = (id, mode) => groups.find(g => g.name === id && g.mode === mode);
  const auto = group(name, "auto"), fusion = group(name, "fusion");
  if (!auto) return;
  if (fusion) {
    const a = report.summaries.find(item => item.mode === "fusion");
    const b = report.summaries.find(item => item.mode === "auto");
    const key = a.mean_tokens > 0 ? "mean_tokens" : "mean_steps";
    const delta = a[key] ? (b[key] / a[key] - 1) * 100 : 0;
    const note = key === "mean_tokens" ? "平均 Token" : "平均步数";
    const change = a[key] ? `${delta > 0 ? "+" : ""}${delta.toFixed(1)}%` : "—";
    shortcut("switch-pair", "融合 → 自动", note + " " + change, fusion, auto);
  }
  const current = report.manifest;
  const distance = item => Date.parse(item.finished_at) - Date.parse(report.finished_at);
  const reuse = reports.find(other => {
    const m = other.manifest;
    return m.fingerprint === current.fingerprint && group(other.id, "auto") &&
      Boolean(m.experiment.finish_from_receipt) === Boolean(current.experiment.finish_from_receipt) &&
      Boolean(m.experiment.reuse_navigation) !== Boolean(current.experiment.reuse_navigation) &&
      matchingRuntime(m.runtime, current.runtime);
  });
  if (reuse) {
    const enabled = current.experiment.reuse_navigation;
    const other = group(reuse.id, "auto");
    shortcut("reuse-pair", "只读导航", "关闭 → 开启", enabled ? other : auto, enabled ? auto : other);
  }
  const receipt = reports.find(other => {
    const m = other.manifest;
    return m.fingerprint === current.fingerprint && group(other.id, "auto") &&
      m.experiment.policy === current.experiment.policy &&
      Boolean(m.experiment.reuse_navigation) === Boolean(current.experiment.reuse_navigation) &&
      Boolean(m.experiment.finish_from_receipt) !== Boolean(current.experiment.finish_from_receipt) &&
      matchingRuntime(m.runtime, current.runtime);
  });
  if (receipt) {
    const enabled = current.experiment.finish_from_receipt;
    const other = group(receipt.id, "auto");
    shortcut("receipt-pair", "回执整理", "关闭 → 开启", enabled ? other : auto, enabled ? auto : other);
  }
  const adjacent = reports.filter(other => {
    const m = other.manifest;
    return other.id !== name && current.fingerprint !== m.fingerprint &&
      group(other.id, "auto") && Number.isFinite(distance(other)) &&
      m.experiment.policy === current.experiment.policy &&
      Boolean(m.experiment.finish_from_receipt) === Boolean(current.experiment.finish_from_receipt) &&
      Boolean(m.experiment.reuse_navigation) === Boolean(current.experiment.reuse_navigation) &&
      matchingRuntime(m.runtime, current.runtime);
  }).sort((a, b) => Math.abs(distance(a)) - Math.abs(distance(b)))[0];
  if (adjacent) {
    const old = distance(adjacent) < 0;
    const other = group(adjacent.id, "auto");
    const ids = [current.fingerprint.slice(0, 6), adjacent.manifest.fingerprint.slice(0, 6)];
    if (old) ids.reverse();
    shortcut("version-pair", "自动跨版本", ids.join(" → "), old ? other : auto, old ? auto : other);
  }
}

export function mountPairs({app, reports, name, report, signal, title, inspect, route, unavailable}) {
  const root = $("#paired");
  const plan = report.manifest.experiment;
  const groups = reports.filter(item => compatible(plan, item.manifest.experiment)).flatMap(item =>
    item.manifest.experiment.modes.map(mode => ({
      name: item.id, mode, key: item.id + "." + mode, label: modes[mode] + " · " + item.id,
    }))
  );
  const isLink = route[0] === "pair";
  if (groups.length < 2) {
    if (isLink) unavailable();
    return root.remove();
  }
  const active = mode => groups.find(g => g.name === name && g.mode === mode);
  const to = active("auto") || active(plan.modes[0]);
  const from = active("fusion") !== to && active("fusion") ||
    groups.find(g => g.name === name && g !== to) || groups.find(g => g !== to && g.mode === to.mode) ||
    groups.find(g => g !== to);
  function options(selected) {
    return groups.map((group, index) =>
      `<option value="${index}" ${group === selected ? "selected" : ""}>${h(group.label)}</option>`
    ).join("");
  }
  root.innerHTML = `<summary>按任务和种子配对比较</summary>
    <div class="pair-body">
      <div class="pair-fields">
        <label>基准组<select id="base-group">${options(from)}</select></label>
        <label>比较组<select id="new-group">${options(to)}</select></label>
      </div>
      <div id="pair-summary" aria-live="polite"></div>
    </div>`;
  const cache = new Map([[name, report]]);
  const target = $("#pair-summary");
  let serial = 0;
  async function resolve(group) {
    const saved = app.archive?.find(item => item.id === group.name);
    const data = cache.get(group.name) || saved?.report || await api("reports/" + group.name);
    cache.set(group.name, data);
    if (!compatible(plan, data.manifest.experiment)) throw new Error("实验条件已改变，请刷新后重试。");
    return {manifest: data.manifest, trials: data.trials.filter(t => t.mode === group.mode)};
  }
  async function refresh(focus) {
    const request = ++serial;
    const a = groups[Number($("#base-group").value)], b = groups[Number($("#new-group").value)];
    if (a === b) {
      target.textContent = "请选择两个不同的组。";
      return;
    }
    target.textContent = "正在匹配两组实验…";
    try {
      const [left, right] = await Promise.all([resolve(a), resolve(b)]);
      if (request !== serial || signal.aborted) return;
      const pairs = pairRows(left.trials, right.trials);
      const path = `pair/${a.key}/${b.key}`;
      // Keep cross-report or non-default comparisons reproducible on reload.
      const parent = a.name !== b.name || a !== from || b !== to ? `#reports/${name}/${path}` : undefined;
      const open = display(target, pairs, caveats(left.manifest, right.manifest), title,
        row => inspect(row, [a.label, b.label], `${path}/${row.a.case}/${row.a.seed}`, parent));
      if (focus) {
        const found = pairs.find(row => row.a.case === focus.task && String(row.a.seed) === focus.seed);
        if (found) open(found);
        else unavailable();
      }
    } catch (error) {
      if (request === serial && !signal.aborted) target.textContent = error.message;
    }
  }
  root.ontoggle = () => { if (root.open && !serial) refresh(); };
  $("#base-group").onchange = $("#new-group").onchange = () => refresh();
  function choose(a, b, focus) {
    $("#base-group").value = String(groups.indexOf(a));
    $("#new-group").value = String(groups.indexOf(b));
    root.open = true;
    refresh(focus);
    if (!focus) requestAnimationFrame(() => {
      if (signal.aborted || !root.open) return;
      $("summary", root).focus({preventScroll: true});
      root.scrollIntoView({block: "start"});
    });
  }
  quickPairs(reports, report, name, groups, choose);
  if (!route.length && app.archive?.length === 2 && groups.length === 2 && $("#receipt-pair")) {
    const enabled = groups.find(g => reports.find(item => item.id === g.name)?.manifest.experiment.finish_from_receipt);
    const base = groups.find(g => g !== enabled);
    if (base && enabled) {
      $("#base-group").value = String(groups.indexOf(base));
      $("#new-group").value = String(groups.indexOf(enabled));
      root.open = true;
    }
  }
  if (isLink) {
    const [, base, comparison, task, seed] = route;
    const i = groups.findIndex(group => group.key === base);
    const j = groups.findIndex(group => group.key === comparison);
    if (![3, 5].includes(route.length) || i < 0 || j < 0 || i === j) return unavailable();
    choose(groups[i], groups[j], route.length === 5 ? {task, seed} : undefined);
  }
}
