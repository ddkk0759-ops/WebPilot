"use strict";
const pick = selector => document.querySelector(selector);
const {scenes,chapters,experiment} = JSON.parse(pick("#records").textContent);
pick("#records").remove();
const safe = value => String(value ?? "").replace(/[&<>"']/g, c =>
  ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"})[c]);
const fmt = value => Math.round(value).toLocaleString("zh-CN");
const clock = s => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2,"0");
const mode = {fusion:"每步截图", auto:"按需截图"};
const glyphs = {play:"M7 4v16l13-8Z", pause:"M5 4h5v16H5zM14 4h5v16h-5z"};
const kiosk = new URL(location.href).searchParams.get("view") === "recording";
document.documentElement.classList.toggle("recording",kiosk);
const slider = pick("#seek");
let elapsed = 0, active = -1, running = false, lastTick = 0, frame = 0;
let total = 0;
for (const s of scenes) { s.start = total; total += s.duration; }
slider.max = total;
pick("#length").textContent = clock(total);
pick("#edition").append(document.createTextNode(kiosk ? "Chromium 实际回放 · 时间已压缩" : "{{EDITION}} · " + total + " 秒"));
pick("#chapters").innerHTML = chapters.map((chapter,i) =>
  `<button type="button" data-chapter="${i}"><i>${String(i+1).padStart(2,"0")}</i>${safe(chapter.title)}</button>`).join("");
const buttons = Array.from(document.querySelectorAll("[data-chapter]"));
pick("#ticks").innerHTML = chapters.map((c,i) => {
  c.time = scenes[c.start].start;
  c.length = (i+1 < chapters.length ? scenes[chapters[i+1].start].start : total) - c.time;
  return `<i style="flex:${c.length}"></i>`;
}).join("");
const ticks = Array.from(pick("#ticks").children);
function renderAction(s) {
  pick("#address").textContent = s.url;
  pick("#stamp").textContent = "操作前截图";
  const focus = s.box;
  let target = "";
  if (focus) {
    const pos = `left:${focus.x * 100/s.width}%;top:${focus.y * 100/s.height}%;width:${focus.width * 100/s.width}%;height:${focus.height * 100/s.height}%`;
    const tag = s.channels.includes("vision") ? "" : `<em>#${s.target}</em>`;
    target = `<div class="target ${focus.y < 35 ? "above" : ""}" aria-hidden="true" style="${pos}">${tag}</div>`;
  }
  const view = pick("#view");
  view.innerHTML = `<img alt="${safe(s.page + " · " + (s.button || s.headline))}">${target}`;
  pick("#view img").src = s.frame;
  const model = s.id !== "recovery";
  const chips = s.channels.map(c =>
    `<b class="${c === "vision" ? "visual" : ""}">${c === "vision" ? "截图" : safe(c.toUpperCase())}</b>`).join("");
  const usage = model ? (s.image ? "已传图给模型" : "结构化输入") : "规则策略";
  const action = [s.target ? "#" + s.target : "",s.button,s.value].filter(Boolean).join("  ");
  pick("#details").innerHTML = `<div class="prompt">
    <div class="prompt-line"><span class="sensors">${chips}</span><strong>${usage}</strong></div>
    <div class="event"><p><b>${safe(s.tool)}</b>${safe(action)}</p>
    <span class="note ${s.ok ? "" : "notice"}">${safe(s.detail)}</span></div></div>`;
  const origin = model ? "Qwen3-VL-4B · 实验商城" : "故障注入 · 不计入评测";
  pick("#byline").textContent = origin + " · 种子 42";
  pick("#full").textContent = "完整回放 ↗";
  pick("#full").href = "demos/" + s.id + ".html";
}
function renderReport(scene) {
  const [a,b] = experiment.modes;
  const delta = field => ((1 - b[field]/a[field])*100).toFixed(1) + "%";
  pick("#address").textContent = "WebPilot / 栖野动态商城 / lab-model";
  pick("#stamp").textContent = "首轮模型对照";
  const pair = scene.layout === "pair";
  const main = pair ?
    `<div><p class="context">比较背包净重 · 种子 13</p><h2>两组用什么工具结束任务？</h2></div>
    <div class="report-lines">${experiment.modes.map(m =>
      `<div class="verdict ${m.success ? "" : "stop"}"><small>${mode[m.key]}</small>
      <span class="tool">${safe(m.tool)}</span><strong>${safe(m.answer)}</strong>
      <p class="valid">${m.success ? "独立核验通过" : "主动停止 · 失败"}</p></div>`).join("")}</div>
    <p class="pair-note">同一目标、相同随机种子。任务成功要求提交答案，并通过独立核验。</p>` :
    `<div><p class="context">8 个任务 × 3 个种子 · 包括失败与超时</p><h2>每次任务的平均 Token</h2></div>
    <div class="meter-list">${experiment.modes.map(m =>
      `<div class="meter ${m.key}"><span>${mode[m.key]}</span>
      <div class="rail"><i style="width:${m.tokens/a.tokens*100}%"></i></div><b>${fmt(m.tokens)}</b></div>`).join("")}</div>
    <div class="metric-grid">
      <div><span>通过任务</span><strong>两组均 ${a.passed}/${a.total}</strong></div>
      <div><span>传图总数</span><strong>${a.images} → ${b.images} 张</strong></div>
      <div><span>平均耗时</span><strong>${a.seconds.toFixed(1)} → ${b.seconds.toFixed(1)} s</strong></div>
    </div>
    <p class="context">仅代表这组模拟任务。MiniWoB++ 同期对照中，按需截图少通过 1 项。</p>`;
  pick("#view").innerHTML = `<div class="report-layout">${main}</div>`;
  pick("#details").innerHTML = pair ?
    `<div class="prompt"><div class="event"><p>配对比较能揭示平均数掩盖的失败。</p><span class="note">可以在报告中逐步复查这两次操作。</span></div></div>` :
    `<div class="prompt metrics"><div class="prompt-line"><span>平均 Token 减少</span><strong>${delta("tokens")}</strong></div>
    <div class="prompt-line"><span>平均耗时减少</span><strong>${delta("seconds")}</strong></div></div>`;
  pick("#byline").textContent = "初始版本 · " + experiment.fingerprint;
  pick("#full").textContent = pair ? "并排查看轨迹 ↗" : "打开对照实验 ↗";
  pick("#full").href = "report.html#reports/lab-model" +
    (pair ? "/pair/lab-model.fusion/lab-model.auto/compare/13" : "");
}

function render(index) {
  active = index;
  const s = scenes[active];
  const chapter = chapters.find(c => c.id === s.id);
  for (const button of buttons) {
    if (chapters[Number(button.dataset.chapter)] === chapter) button.setAttribute("aria-current","step");
    else button.removeAttribute("aria-current");
  }
  pick("#chapter").textContent = chapter.focus;
  pick("#step").textContent = s.id === "results" ? (s.layout === "pair" ? "任务对照" : "总体结果") : `第 ${s.step} / ${s.steps} 步`;
  pick("#headline").textContent = s.headline;
  pick("#copy").textContent = s.text;
  pick("#back").disabled = active === 0;
  pick("#next").disabled = active === scenes.length-1;
  if (s.id === "results") renderReport(s);
  else renderAction(s);
  document.querySelector(".stage").dataset.scene = String(index);
}
function seek(value) {
  elapsed = Math.min(total,Math.max(0,value));
  const index = scenes.findLastIndex(s => s.start <= elapsed);
  if (index !== active) render(index);
  slider.value = String(elapsed);
  const time = clock(elapsed);
  if (pick("#current").textContent !== time || !slider.hasAttribute("aria-valuetext")) {
    pick("#current").textContent = time;
    slider.setAttribute("aria-valuetext", time + "，" + scenes[index].headline);
  }
  for (const [i,chapter] of chapters.entries()) {
    const progress = Math.min(1,Math.max(0,(elapsed - chapter.time)/chapter.length));
    ticks[i].style.setProperty("--played",progress*100 + "%");
  }
  pick("#fill").style.width = (kiosk ? (index+1)/scenes.length : elapsed/total) * 100 + "%";
}
function tick(timestamp) {
  if (!running) return;
  const offset = Math.max(0,timestamp-lastTick)/1000;
  lastTick = timestamp;
  seek(elapsed + offset*Number(pick("#speed").value));
  if (elapsed >= total) play(false);
  else frame = requestAnimationFrame(tick);
}
function play(yes) {
  running = yes;
  cancelAnimationFrame(frame);
  if (running && elapsed >= total) seek(0);
  const label = running ? "暂停" : elapsed >= total ? "重新播放" : "播放";
  const button = pick("#toggle");
  button.title = label;
  button.setAttribute("aria-label",label);
  button.innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24"><path d="${running ? glyphs.pause : glyphs.play}"/></svg>`;
  pick("#story").setAttribute("aria-live",running ? "off" : "polite");
  lastTick = performance.now();
  if (running) frame = requestAnimationFrame(tick);
}
function skip(index) {
  const selected = scenes[index];
  if (!selected) return;
  seek(selected.start);
  lastTick = performance.now();
  if (!running) play(false);
}
function onHash() {
  const key = location.hash.slice(1);
  const chapter = chapters.find(c => c.id === key);
  if (chapter) skip(chapter.start);
  else if (/^scene-\d+$/.test(key)) skip(Number(key.slice(6))-1);
}
buttons.forEach((button,i) => {
  button.onclick = () => {
    skip(chapters[i].start);
    try { history.replaceState(null,"","#" + chapters[i].id); } catch { /* Local files may disallow history edits. */ }
  };
});
pick("#toggle").onclick = () => play(!running);
pick("#back").onclick = () => skip(active-1);
pick("#next").onclick = () => skip(active+1);
slider.oninput = () => { seek(Number(slider.value)); play(false); };
pick("#expand").hidden = !document.fullscreenEnabled;
pick("#expand").onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch {
    pick("#expand").hidden = true;
  }
};
document.addEventListener("fullscreenchange", () => {
  const button = pick("#expand");
  button.title = document.fullscreenElement ? "退出全屏" : "全屏观看";
  button.setAttribute("aria-label",button.title);
});
const experiments = pick("#experiments");
pick("#latest").onclick = () => {
  play(false);
  experiments.showModal();
  experiments.scrollTop = 0;
};
pick("#experiments button").onclick = () => experiments.close();
experiments.addEventListener("close", () => pick("#latest").focus({preventScroll: true}));
experiments.addEventListener("click", event => {
  if (event.target !== experiments) return;
  const rect = experiments.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX > rect.right ||
      event.clientY < rect.top || event.clientY > rect.bottom) experiments.close();
});
window.addEventListener("keydown",event => {
  if (experiments.open) return;
  if (event.altKey || event.metaKey || event.ctrlKey || event.target.matches("input,select")) return;
  if (event.key === " " && !event.target.closest("a,button")) play(!running);
  else if (event.key === "ArrowLeft") skip(active-1);
  else if (event.key === "ArrowRight") skip(active+1);
  else return;
  event.preventDefault();
});
document.addEventListener("visibilitychange",() => {
  if (document.hidden) play(false);
});
window.addEventListener("hashchange",onHash);
seek(0);
onHash();
play(false);
