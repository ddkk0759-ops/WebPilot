"use strict";
// This page is assembled from local evidence. Treat every string in that evidence as text.
const data = JSON.parse(document.getElementById("evidence").textContent);
const main = document.querySelector("main");
const nav = document.querySelector("nav");
const inWorkbench = location.protocol !== "file:" && location.pathname === "/reliability";
const hosted = document.body.hasAttribute("data-hosted");
const sourceLinks = !inWorkbench && !document.body.hasAttribute("data-demo");
if (inWorkbench) {
  const [home, reports] = document.querySelectorAll(".links a");
  home.href = "/#studio";
  home.textContent = "回到工作台";
  reports.href = "/#reports";
  reports.textContent = "评测报告";
  document.querySelector('footer a[href="reliability.md"]').replaceWith("复现说明见项目中的 docs/reliability.md");
} else if (hosted) {
  document.querySelector('footer a[href="reliability.md"]').href =
    "https://github.com/ddkk0759-ops/WebPilot/blob/main/docs/reliability.md";
} else if (!sourceLinks) {
  document.querySelector('footer a[href="reliability.md"]').replaceWith("演示包含对照结果，完整记录随源码提供。");
}
const routes = {
  writes: ["重复提交", writeView],
  limits: ["任务边界", limitsView],
  instructions: ["指令理解", permissionView],
  pages: ["页面变化", pageView],
  memory: ["记忆更新", memoryView],
  answers: ["回答核验", answerView],
  decisions: ["输出格式", decisionView],
  cost: ["运行成本", costView]
};
const names = {
  lantern:"露营灯", backpack:"最低价背包", color:"橙色帐篷", blue:"蓝色帐篷", coupon:"跨页用券",
  booking:"观星预约", compare:"比较净重", tracking:"订单物流"
};
const escapeMap = {"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"};
const h = value => String(value ?? "").replace(/[&<>"']/g, s => escapeMap[s]);
// Only the website export replaces verified frame bytes with local, content-addressed files.
function frameURL(value, type = "jpeg") {
  if (hosted && /^frames\/[0-9a-f]{64}\.(?:jpg|png)$/.test(value)) return value;
  return "data:image/" + type + ";base64," + h(value);
}
const uniq = (rows, key) => [...new Set(rows.map(row => row[key]))];
const total = (rows, key) => rows.reduce((n, row) => n + Number(row[key]), 0);
const sumIf = (rows, predicate) => rows.filter(predicate).length;
const n = value => Number(value).toLocaleString("zh-CN", {maximumFractionDigits:2});
const seconds = value => (value / 1000).toFixed(1) + " 秒";
const fraction = (found, size) => `${n(found)}<i>/${n(size)}</i>`;
const pill = (message, tone = "") => `<span class="pill ${tone}">${h(message)}</span>`;
const tag = (ok, yes, no) => pill(ok ? yes : no, ok ? "good" : "bad");
const kv = (name, content) => `<div class="kv"><b>${h(name)}</b><div>${content}</div></div>`;
const pages = (key, target, text) => `<a class="link" href="${route(key, target)}">${h(text)}</a>`;
const subtitle = text => `<p class="explain">${text}</p>`;
const label = (map, key) => Object.hasOwn(map, key) ? map[key] : key;

function hero(kind, title, body, metrics) {
  return `<div class="hero">
    <div><div class="eyebrow">${h(kind)}</div><h1>${h(title)}</h1><p class="subtitle">${body}</p></div>
    <div class="metrics">${metrics.map(([key, value, note, tone]) =>
      `<div class="metric"><span>${h(key)}</span><b class="${tone || ""}">${value}</b><small>${h(note)}</small></div>`
    ).join("")}</div></div>`;
}

function sheet(title, description, content, link, titleLink = "原始记录 ↗") {
  const anchor = link && sourceLinks ? `<a href="../reports/${h(link)}">${h(titleLink)}</a>` : "";
  return `<section class="sheet"><div class="section-top"><div><h2>${h(title)}</h2>${description ? `<p>${description}</p>` : ""}</div>${anchor}</div>${content}</section>`;
}

function table(headers, rows, active = -1) {
  return `<div class="scroller" tabindex="0" role="region" aria-label="${h(headers.join("，"))}">
    <table><thead><tr>${headers.map(key => `<th scope="col">${h(key)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((row, pos) => `<tr${pos === active ? ' class="active"' : ""}>${row.map(cell => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody>
  </table></div>`;
}

function bars(rows) {
  return `<div class="bars">${rows.map(([name, value, count, tone]) =>
    `<div class="bar-row"><span>${h(name)}</span>
    <div class="rail" aria-hidden="true"><span class="${tone || ""}" style="width:${count ? 100*value/count : 0}%"></span></div>
    <span>${value} / ${count}</span></div>`).join("")}</div>`;
}

function pick(items, query, fallback = items[0]) {
  return items.find(item => String(item) === query) ?? fallback;
}

function choose(key, title, items, current, display, wide = false, reset = []) {
  const text = item => typeof display === "function" ? display(item) : display ? label(display, item) : item;
  return `<label${wide ? ' class="wide"' : ""}><span>${h(title)}</span><span class="ctrl">
    <select data-key="${key}"${reset.length ? ` data-reset="${h(reset.join(" "))}"` : ""}>${items.map(item =>
      `<option value="${h(item)}"${item === current ? " selected" : ""}>${h(text(item))}</option>`
    ).join("")}</select></span></label>`;
}

function route(view, values) {
  return "#" + view + (values ? "?" + new URLSearchParams(values).toString() : "");
}

let active = "";
function redraw() {
  if (viewer.open) viewer.close();
  const [given, query] = location.hash.slice(1).split("?", 2);
  const next = Object.hasOwn(routes, given) ? given : "writes";
  const focus = document.activeElement?.dataset.key;
  const pairFocus = document.activeElement?.hasAttribute("data-pair");
  const priceSide = document.activeElement?.dataset.priceSide;
  const changed = next !== active;
  const expanded = changed ? [] : [...main.querySelectorAll("details[open]")].map(item => item.dataset.role);
  if (changed) {
    active = next;
    nav.innerHTML = Object.entries(routes).map(([key, [title]]) =>
      `<a href="#${key}"${key === active ? ' aria-current="page"' : ""}>${title}</a>`).join("");
  }
  const [name, render] = routes[active];
  document.title = name + " · WebPilot 可靠性实验";
  main.innerHTML = render(Object.fromEntries(new URLSearchParams(query)));
  enableFrameViewer();
  for (const detail of main.querySelectorAll("details")) {
    if (detail.dataset.role && expanded.includes(detail.dataset.role)) detail.open = true;
  }
  if (changed) {
    window.scrollTo(0, 0);
  } else if (focus) {
    [...main.querySelectorAll("select")].find(s => s.dataset.key === focus)?.focus({preventScroll:true});
  } else if (pairFocus) {
    main.querySelector("[data-pair][aria-current]")?.focus({preventScroll:true});
  } else if (priceSide) {
    [...main.querySelectorAll("[data-price-side][aria-current]")].find(step=>step.dataset.priceSide===priceSide)?.focus({preventScroll:true});
  }
  const selections = [...main.querySelectorAll("select")].map(s => s.selectedOptions[0]?.textContent);
  document.getElementById("update").textContent = name + "，已显示 " + selections.join("，");
}
main.addEventListener("change", event => {
  if (!event.target.matches("select[data-key]")) return;
  const params = {};
  for (const select of main.querySelectorAll("select[data-key]")) params[select.dataset.key] = select.value;
  for (const key of event.target.dataset.reset?.split(" ") ?? []) delete params[key];
  location.hash = route(active, params);
});
document.getElementById("up").addEventListener("click", event => {
  event.preventDefault(); window.scrollTo(0, 0); nav.querySelector("[aria-current]")?.focus({preventScroll:true});
});
document.querySelector(".skip").addEventListener("click", event => {
  event.preventDefault(); main.focus();
});
addEventListener("hashchange", redraw);
addEventListener("DOMContentLoaded", redraw);
