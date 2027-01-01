/* Shared view primitives. Only static templates and escaped text enter the DOM. */
export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
export const escape = (value = "") => String(value ?? "").replace(/[&<>"']/g,
  char => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[char]);
export const number = value => Number(value || 0).toLocaleString("zh-CN");
export const tokens = usage => (usage?.input_tokens || 0) + (usage?.output_tokens || 0);
export const usd = cost => cost == null ? "未定价" : cost === 0 ? "$0.00" : "$" + Number(cost.toPrecision(4));
export const duration = ms => ms < 1000 ? Math.round(ms) + " ms" : (ms / 1000).toFixed(1) + " s";
export const percent = rate => Number((100 * rate).toFixed(1)) + "%";
const formatter = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
export const dateLabel = timestamp => formatter.format(new Date(timestamp));
export const modes = {auto: "智能切换", dom: "仅 DOM", ax: "仅可访问性树", vision: "仅视觉", fusion: "全量融合"};
export const modeDetails = {
  auto: "结合 DOM 和可访问性树，按需读取截图。",
  dom: "只读取网页结构与文本，不分析截图。",
  ax: "只读取可访问性树中的角色和名称。",
  vision: "模型通过带编号的截图定位页面控件。",
  fusion: "每步均读取 DOM、可访问性树和截图。",
};
export const policies = {local: "本地规则", model: "多模态模型"};
export const states = {
  queued: "排队中", running: "执行中", paused: "已暂停", succeeded: "验证通过",
  failed: "失败", unverified: "未验证", cancelled: "已取消", timeout: "超时",
};
export const done = status => !["queued", "running", "paused"].includes(status);
export const tools = {
  click: "点击", hover: "悬停", fill: "输入", check: "勾选", select: "选择", scroll: "滚动", tab: "切换标签",
  press: "按键", back: "返回", wait: "等待", inspect: "查看", finish: "回答", stop: "停止",
};
export const exampleIcons = {
  backpack: "bag", color: "palette", tracking: "box", coupon: "ticket", booking: "date",
  compare: "split", lantern: "lamp", blue: "tent",
};
const glyphs = {
  workspace: "M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM3 9h18M14 9v11",
  history: "M3 4v6h6M3.5 10a9 9 0 1 1 1.6 8M12 7v5l3.5 2.2",
  chart: "M4 4v16h17M8 16v-5m5 5V5m5 11V9",
  help: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM9 9a3 3 0 1 1 4.6 2.5c-1.3.8-1.6 1.6-1.6 2.5m0 3.1h.01",
  check: "m4.5 12.5 5 5 10-11",
  verified: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM7.5 12l3 3 6.5-6.5",
  alert: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM12 7v6m0 3h.01",
  close: "M6 6l12 12M18 6 6 18",
  plus: "M12 5v14M5 12h14",
  next: "m9 5 7 7-7 7",
  prev: "m15 5-7 7 7 7",
  down: "m5 9 7 7 7-7",
  right: "M4 12h16m-6-6 6 6-6 6",
  external: "M13 4h7v7m0-7L10 14m0-9H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-5",
  download: "M12 3v12m-5-5 5 5 5-5M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4",
  trash: "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15m-8 4v7m4-7v7",
  search: "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0Zm-2 4.7 5.6 5.6",
  refresh: "M20 4v6h-6m6 0A8.5 8.5 0 1 0 19 17",
  edit: "m4 16 12-12a2 2 0 0 1 3 0l1 1a2 2 0 0 1 0 3L8 20l-5 1Zm10-10 4 4",
  copy: "M9 9h12v12H9zM15 6V3H3v12h3",
  lock: "M6 10h12a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1Zm2 0V7a4 4 0 0 1 8 0v3m-4 4v3",
  expand: "M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5",
  cursor: "M4 3l16 7-7 2.5-2.5 7L4 3Zm9 10 7 7",
  prompt: "M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-9l-5 3v-3a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm2 5h10m-10 4h6",
  settings: "M3 7h4m4 0h10M3 17h10m4 0h4M11 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm6 10a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z",
  play: "m6 4 13 8-13 8Z",
  pause: "M8 5v14M16 5v14",
  stop: "M6 6h12v12H6z",
  step: "M5 5v14l10-7ZM19 5v14",
  layers: "m3 7 9-4 9 4-9 4Zm0 5 9 4 9-4M3 17l9 4 9-4",
  tree: "M9 3h6v5H9zM3 16h6v5H3zm12 0h6v5h-6zM12 8v4m-6 4v-4h12v4",
  code: "m7 7-5 5 5 5m10-10 5 5-5 5m-3-13-4 16",
  image: "M3 4h18v16H3zM3 17l6-6 4 4 3-3 5 5m-5-9h.1",
  bag: "M9 6V5a3 3 0 0 1 6 0v1M5 11a7 6 0 0 1 14 0v8a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2zm3 10v-7h8v7m-6-11h4",
  palette: "M12 21a9 9 0 1 1 9-9c0 2.4-1.2 3-3 3h-3a2 2 0 0 0-1.4 3.4C15.1 20 14 21 12 21Zm-5-9h.1M9 8h.1M13 7h.1M17 10h.1",
  box: "m3 7 9-5 9 5v10l-9 5-9-5ZM3 7l9 5 9-5m-9 5v10m-5-17 10 5",
  ticket: "M3 5h18v4a3 3 0 0 0 0 6v4H3v-4a3 3 0 0 0 0-6Zm12 0v2m0 4v2m0 4v2",
  date: "M4 5h16v16H4ZM8 3v4m8-4v4M4 10h16m-11 5 2 2 4-4",
  split: "M4 7h16l-4-4M20 17H4l4 4",
  lamp: "M8 14a6 6 0 1 1 8 0l-1 2H9Zm1 5h6m-5 3h4",
  tent: "M3 20 14 3M10 3l11 17H3Zm6 0 3-5 3 5",
  chip: "M5 5h14v14H5ZM9 9h6v6H9ZM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3M2 15h3m14-6h3m-3 6h3",
  bolt: "M14 2 4 14h7l-1 8 10-12h-7Z",
  shield: "M12 2 4 5v6q0 7 8 11 8-4 8-11V5Zm-4 9 3 3 5-5",
  time: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l4 2",
  list: "M9 6h12M9 12h12M9 18h12M3 6h1m-1 6h1m-1 6h1",
  file: "M6 3h8l5 5v13H5V3Zm8 0v6h5M9 13h6m-6 4h4",
};
export function icon(name, size = 18) {
  const solid = ["play", "stop"].includes(name);
  return `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24"
    fill="${solid ? "currentColor" : "none"}" stroke="currentColor" stroke-width="1.8"
    stroke-linecap="round" stroke-linejoin="round"><path d="${glyphs[name] || glyphs.help}"/></svg>`;
}
export function statusBadge(status, result) {
  if (status === "failed" && result?.error_code === "stopped" && result?.check?.assessment?.stop_reason)
    return '<span class="badge unverified" title="执行条件不满足，任务未完成。筛选记录时归入失败。"><i class="dot"></i>已停止</span>';
  return `<span class="badge ${escape(status)}"><i class="dot"></i>${escape(states[status] || status)}</span>`;
}
export function reviewLabel(review) {
  const names = {bag_add: "加购", bag_quantity: "修改数量", bag_remove: "移除商品", redeem: "用券", reserve: "预约"};
  return `第 ${review.index} 步${names[review.operation] || "提交"}${review.recorded ? "" : "（未保存完整步骤）"}`;
}
export function iconButton(id, glyph, title, size = 17) {
  return `<button class="icon-button" id="${id}" type="button" title="${title}" aria-label="${title}">${icon(glyph, size)}</button>`;
}
export function toast(message, error = false) {
  const element = document.createElement("div");
  element.className = error ? "toast error" : "toast";
  element.innerHTML = icon(error ? "alert" : "verified") + `<span>${escape(message)}</span>`;
  $("#toasts").append(element);
  setTimeout(() => element.remove(), error ? 6000 : 3400);
}
export function modal(title, body, extraClass = "") {
  const el = $("#modal");
  el.className = extraClass;
  el.innerHTML = `<header><h2 id="modal-title">${escape(title)}</h2>
    ${iconButton("close", "close", "关闭", 19)}</header>${body}`;
  $("#close", el).onclick = () => el.close();
  if (!el.open) el.showModal();
  el.onclick = event => {
    if (event.target !== el) return;
    const rect = el.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right ||
        event.clientY < rect.top || event.clientY > rect.bottom) el.close();
  };
  return el;
}
export class LostResponse extends Error {}
export class GoalReview extends Error {
  constructor(message, review) {
    super(message);
    this.review = review;
  }
}
export async function api(path, method = "GET", data, submissionKey) {
  const options = {method};
  if (data !== undefined) {
    options.headers = {"Content-Type": "application/json"};
    options.body = JSON.stringify(data);
  }
  if (submissionKey) {
    options.headers ??= {};
    options.headers["Idempotency-Key"] = submissionKey;
    // This timeout covers the local acknowledgement or lookup, not the job.
    if (globalThis.AbortSignal?.timeout) options.signal = AbortSignal.timeout(15000);
  }
  let response;
  try {
    response = await fetch("/api/" + path, options);
  } catch {
    throw new LostResponse("无法连接本地服务，请检查 WebPilot 是否正在运行");
  }
  if (!response.ok) {
    if (submissionKey && method === "POST" && path === "runs" &&
        (response.status === 408 || response.status >= 500)) {
      throw new LostResponse("服务暂时无法确认启动结果");
    }
    const error = await response.json().catch(() => null);
    const detail = error?.detail;
    if (response.status === 422 && path === "runs" && method === "POST" &&
        error?.review?.intent === null && error.review.operations?.length === 0) {
      throw new GoalReview(detail, error.review);
    }
    throw new Error(Array.isArray(detail)
      ? detail.map(item => item.msg).join(" · ") : detail || `请求失败（${response.status}）`);
  }
  if (response.status === 204) return;
  try {
    return await response.json();
  } catch {
    throw new LostResponse("未收到本地服务的完整回复");
  }
}
export function failure(message) {
  $("#main").innerHTML = `<section class="panel center-state">${icon("alert", 26)}
    <h2>暂时无法打开</h2><p>${escape(message)}</p>
    <button id="retry" class="button">${icon("refresh")}重新加载</button><a href="#studio">回到工作台</a></section>`;
  $("#retry").onclick = () => location.reload();
}
export function blank(glyph, headline, note, footer = "") {
  return `<div class="center-state"><span class="empty-icon">${icon(glyph, 27)}</span>
    <h2>${escape(headline)}</h2><p>${escape(note)}</p>${footer}</div>`;
}
export async function copyText(value) {
  try {
    await navigator.clipboard.writeText(value);
    toast("已复制到剪贴板");
  } catch {
    toast("浏览器未授予剪贴板权限，请手动复制", true);
  }
}

// The same evidence is available in the workbench, a single HTML replay, and reports.
export function assessment(check) {
  const a = check?.assessment;
  if (!a) return "";
  const checks = [["最终状态", a.state], ["操作顺序", a.order], ["写入范围", a.effects], ["回答", a.answer]];
  return `<div class="verdicts" role="group" aria-label="分项验收">${checks.map(([label, value]) => {
    const state = value === true ? "通过" : value === false ? "未通过" : "未核实";
    return `<span class="${value == null ? "unset" : value ? "yes" : "no"}" aria-label="${label} · ${state}">
      ${icon(value ? "verified" : "alert", 14)}${label}${value === true ? "" : " · " + state}</span>`;
  }).join("")}</div>
  ${a.stop_reason ? `<div class="constraint-note">实验站复核 · ${escape(a.stop_reason)}。任务未完成，0 次业务写入。</div>` : ""}
  ${a.events.length || a.violations.length ? `<details class="event-log"><summary>独立记录 · ${a.effects == null ? "记录不完整" : number(a.commits) + " 次写入"}${a.repeated ? " · 同类重复 " + number(a.repeated) + " 次" : ""}</summary>
    <ol>${a.events.map(text => `<li>${escape(text)}</li>`).join("")}</ol>
    ${a.violations.length ? `<p>${escape(a.violations.join(" · "))}</p>` : ""}</details>` : ""}`;
}

export function receipt(effect) {
  if (!effect) return "";
  const action = {bag_add: "加入购物袋", bag_quantity: "更改数量", bag_remove: "移除商品",
    reserve: "预约", redeem: "使用优惠码"}[effect.operation];
  const state = {confirmed: "已确认", prevented: "已拦截", not_sent: "未发送",
    rejected: "页面拒绝", unknown: "结果未核实"}[effect.status];
  const interruption = {timeout: "操作超时", page_changed: "页面切换", task_ended: "任务中断"}[effect.interruption];
  const ok = effect.status === "confirmed";
  const summary = ok && effect.before && effect.before === effect.after
    ? "提交内容与回执一致　" + effect.after
    : [effect.before, effect.after].filter(Boolean).join(" → ");
  return `<div class="write-receipt ${ok ? "" : "attention"}">
    <strong>${icon(ok ? "verified" : "alert", 15)}${escape(action)} · ${escape(state)}</strong>
    ${interruption ? `<span>${escape(interruption)}${ok ? "后已读回回执" : ""}</span>` : ""}
    ${effect.checks > 1 ? `<span>只读核对 ${number(effect.checks)} 次，未重发</span>` : ""}
    ${summary ? `<div>${escape(summary)}</div>` : ""}
  </div>`;
}
