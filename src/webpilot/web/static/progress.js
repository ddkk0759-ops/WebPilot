/* The workbench can observe checkpoints written by the CLI. No model or browser jobs are started here. */
import {$, api, dateLabel, escape as h, icon, modes, number, policies} from "./ui.js";

export function trackBenchmarks(app, signal) {
  const header = $("#main .page-head");
  if (signal.aborted || !header) return;
  const box = document.createElement("section");
  box.className = "panel checkpoints";
  box.hidden = true;
  box.innerHTML = `<div class="line"><h2>评测进度</h2>
    <button class="button" id="refresh-checkpoints" type="button">${icon("refresh",14)}刷新进度</button></div>
    <div id="checkpoint-list" aria-live="polite"></div>
    <p class="footnote" id="checkpoint-note"></p>`;
  header.after(box);
  const refreshButton = $("#refresh-checkpoints", box);
  const list = $("#checkpoint-list", box), note = $("#checkpoint-note", box);
  const observed = new Set(), ready = new Set();
  let timer, pending = false, previous = "";
  const active = () => !signal.aborted && box.isConnected;
  const label = key => app.scenarios.find(item => item.id === key)?.title || key;
  function checkpoint(item) {
    const detail = item.completed ?
      `最近完成 ${h(label(item.last_case))} · ${h(modes[item.last_mode])} · 种子 ${item.last_seed}` :
      "尚未写入完整记录";
    return `<article class="checkpoint">
      <div><strong>${h(item.id)}</strong>
        <span>${item.suite === "lab" ? "栖野动态商城" : "BrowserGym"} · ${h(policies[item.policy])}</span></div>
      <div class="checkpoint-bar"><progress max="${item.total}" value="${item.completed}" aria-label="${h(item.id)} 已完成的运行"></progress>
        <b>${number(item.completed)} / ${number(item.total)}</b></div>
      <div class="checkpoint-info"><span>${detail}${item.pending_line ? " · 尾行未完成" : ""}</span>
        <span>最近写入 ${dateLabel(item.updated_at)}</span></div>
    </article>`;
  }
  function render(items) {
    const content = items.map(checkpoint).join("") + [...ready].map(id =>
      `<div class="checkpoint-finished">${icon("verified",16)}<strong>${h(id)} 已生成完整报告</strong>
        <a href="#reports/${h(id)}">查看报告 ${icon("next",14)}</a></div>`).join("");
    if (content !== previous) {
      previous = content;
      list.innerHTML = content;
    }
    box.hidden = !content;
    note.hidden = !items.length;
    note.textContent = "进度按已写入的完整记录计算，可能包含中断的实验。完成前不计入正式报告。";
  }
  async function refresh(manual = false) {
    if (!active() || pending) return;
    clearTimeout(timer);
    pending = true;
    refreshButton.disabled = true;
    try {
      if (!manual && document.hidden) return;
      const items = await api("reports/progress/checkpoints");
      if (!active()) return;
      const ids = new Set(items.map(row => row.id));
      for (const id of ids) {
        ready.delete(id);
        observed.add(id);
      }
      const missing = [...observed].filter(id => !ids.has(id));
      if (missing.length) {
        const completed = await api("reports");
        if (!active()) return;
        for (const id of missing) {
          if (completed.some(item => item.id === id)) {
            observed.delete(id);
            ready.add(id);
          }
        }
      }
      render(items);
    } catch {
      if (!box.hidden && active()) {
        note.hidden = false;
        note.textContent = "暂时无法刷新，仍显示上次读取的记录。";
      }
    } finally {
      pending = false;
      refreshButton.disabled = false;
      if (active()) timer = setTimeout(refresh, box.hidden ? 30000 : 10000);
    }
  }
  signal.addEventListener("abort", () => clearTimeout(timer), {once: true});
  refreshButton.onclick = () => refresh(true);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  }, {signal});
  refresh();
}
