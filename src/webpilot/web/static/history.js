import {
  $, api, blank, dateLabel, done, duration, escape as h, icon, modal, modes,
  number, policies, reviewLabel, states, statusBadge, toast, tokens,
} from "./ui.js";

function row(view) {
  const {id, request, metrics} = view;
  const complete = done(view.status);
  const review = view.result?.write_review;
  return `<div class="history-row">
    <div class="task-name"><a href="#run/${id}" title="${h(request.goal)}">${h(request.goal)}</a>
      <small>${view.result?.engine === "browsergym" || request.scenario?.startsWith("miniwob-") ? 'BrowserGym<span class="sep">·</span>' : ""}
        ${dateLabel(view.created_at)}<span class="sep">·</span><code>#${id.slice(0, 8)}</code></small>
    </div>
    <div class="history-status">${view.awaiting_approval
      ? '<span class="badge paused"><i class="dot"></i>待确认</span>' : statusBadge(view.status, view.result)}
      ${review ? `<a class="review-link" href="#run/${id}" title="${h(reviewLabel(review))}">提交待核对</a>` : ""}</div>
    <div class="history-method"><strong>${h(policies[request.policy])}</strong>
      <small>${h(modes[request.mode])} · 种子 ${request.seed}</small></div>
    <div class="history-metrics"><strong>${metrics.steps} 步 · ${duration(metrics.elapsed_ms)}</strong>
      <small>${number(tokens(metrics.usage))} Token${metrics.receipt_answers ? " · 本机整理" : ""}</small></div>
    <div class="row row-links">
      <a class="text-button" href="#run/${id}">${complete ? "回放" : view.awaiting_approval ? "去核对" : "查看"}${icon("next", 14)}</a>
      ${complete ?
        `<a class="icon-button" aria-label="导出轨迹" title="完整 ZIP，含指令、页面内容和已保存的截图" href="/api/runs/${id}/export">${icon("download", 16)}</a>
        <button type="button" data-delete="${id}" aria-label="删除记录" title="删除记录" class="icon-button destructive">${icon("trash", 16)}</button>` :
        '<span class="spacer"></span>'}
    </div>
  </div>`;
}
export async function historyView(app, signal, initial) {
  const limit = 12;
  const main = $("#main");
  main.innerHTML = `<div class="page-head"><h1>运行记录</h1><a href="#studio" id="new" class="button primary">${icon("plus")}新建任务</a></div>
    <section class="panel records">
      <div class="filters">
        <label class="search">${icon("search", 18)}
          <input id="search" type="search" maxlength="1200" placeholder="搜索任务指令或编号" aria-label="搜索任务指令或编号"></label>
        <div class="select-field">
          <select id="filter" aria-label="按状态筛选"><option value="">全部状态</option>
            ${app.config.confirm_writes ? '<option value="approval">等待我确认</option>' : ""}
            <option value="review">提交待核对</option>
            ${Object.entries(states).map(([key, value]) =>
              `<option value="${key}">${key === "failed" ? "失败（含停止）" : h(value)}</option>`).join("")}</select>${icon("down", 15)}
        </div>
        <button type="button" id="refresh" class="button" aria-label="刷新记录">${icon("refresh", 16)}<span>刷新</span></button>
      </div>
      <div id="rows" aria-live="polite"></div>
      <footer id="pagination" hidden><button class="button" type="button" id="older">${icon("down", 15)}加载更多</button></footer>
    </section>
    <p class="footnote">${icon("lock", 13)}记录保存在本机。删除一条记录时会一并删除对应的截图与步骤。</p>`;
  $("#new").onclick = () => { app.draft = null; };
  const rows = $("#rows"), search = $("#search"), filter = $("#filter"), older = $("#older");
  if (initial && [...filter.options].some(option => option.value === initial)) filter.value = initial;
  let timer, poll, generation = 0, entries = [], pageSize = limit;
  function render(extra) {
    if (!entries.length) {
      const filtered = search.value.trim() || filter.value;
      rows.innerHTML = filtered ? blank("search", "没有匹配的记录", "试试其他关键词或状态。") :
        blank("history", "还没有运行记录", "在工作台完成第一个任务，即可在这里回看轨迹。",
          '<a class="button primary" href="#studio">打开工作台</a>');
    } else {
      const html = `<div class="history-row history-header"><span>任务与时间</span><span>状态</span>
        <span>策略与感知</span><span>执行统计</span><span>操作</span></div>` + entries.map(row).join("");
      if (rows.dataset.signature !== html && !$("#modal").open) {
        const focus = document.activeElement?.dataset.delete;
        rows.innerHTML = html;
        rows.dataset.signature = html;
        if (focus) $(`[data-delete="${focus}"]`)?.focus({preventScroll: true});
      }
    }
    if (!entries.length) delete rows.dataset.signature;
    $("#pagination").hidden = !extra;
  }
  async function refresh(append = false, quiet = false) {
    const id = ++generation;
    clearTimeout(poll);
    older.disabled = true;
    if (!quiet) rows.setAttribute("aria-busy", "true");
    const next = [];
    const target = append ? pageSize + limit : pageSize;
    try {
      while (next.length <= target) {
        const size = Math.min(100, target - next.length + 1);
        const params = new URLSearchParams({limit: size, offset: next.length, q: search.value.trim()});
        if (filter.value === "review") params.set("needs_review", "true");
        else if (filter.value === "approval") params.set("awaiting_approval", "true");
        else if (filter.value) params.set("status", filter.value);
        const batch = await api("runs?" + params);
        if (signal.aborted || generation !== id) return;
        next.push(...batch);
        if (batch.length < size) break;
      }
      entries = next.slice(0, target);
      pageSize = target;
      render(next.length > target);
      if (filter.value === "approval" || entries.some(view => !done(view.status)))
        poll = setTimeout(() => refresh(false, true), 2200);
    } catch (error) {
      if (!signal.aborted && generation === id) toast(error.message, true);
    } finally {
      if (!signal.aborted && generation === id) {
        rows.setAttribute("aria-busy", "false");
        older.disabled = false;
      }
    }
  }
  search.oninput = () => {
    generation++;
    clearTimeout(timer);
    clearTimeout(poll);
    pageSize = limit;
    timer = setTimeout(() => refresh(), 180);
  };
  filter.onchange = () => {
    clearTimeout(timer);
    // Only the known filter goes into the URL. Search strings may contain a goal or order ID.
    history.replaceState(null, "", filter.value ? "#history/" + filter.value : "#history");
    pageSize = limit;
    refresh();
  };
  $("#refresh").onclick = () => refresh();
  older.onclick = () => refresh(true);
  rows.onclick = event => {
    const id = event.target.closest("[data-delete]")?.dataset.delete;
    if (!id) return;
    const entry = entries.find(item => item.id === id);
    if (!entry) return;
    const dialog = modal("删除运行记录？", `<div class="dialog-copy"><p>${h(entry.request.goal)}</p>
      <p class="muted">记录 #${id.slice(0, 8)} 的步骤和截图会一并清除。此操作无法撤销。</p></div>
      <footer><button class="button" id="leave">取消</button><button class="button danger" id="remove">删除记录</button></footer>`);
    $("#leave").onclick = () => dialog.close();
    $("#remove").onclick = async event => {
      const remove = event.currentTarget;
      remove.disabled = true;
      try {
        await api("runs/" + id, "DELETE");
        if (signal.aborted) return;
        dialog.close();
        toast("记录和截图已删除");
        await refresh();
      } catch (error) {
        if (!signal.aborted) toast(error.message, true);
        remove.disabled = false;
      }
    };
  };
  signal.addEventListener("abort", () => {
    clearTimeout(timer);
    clearTimeout(poll);
  }, {once: true});
  await refresh();
}
