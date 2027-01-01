import {$, $$, duration, escape as h, icon, number, receipt, tokens, tools, usd} from "./ui.js";
import {perception} from "./stage.js";

const tabs = [
  ["decision", "决策详情"], ["context", "上下文"], ["elements", "页面控件"], ["dom", "页面文本"],
  ["ax", "可访问性树"], ["cost", "用量"],
];
export function inspector() {
  return `<section class="panel inspector" aria-label="感知与决策">
    <div class="tabs">${tabs.map(([key, text]) =>
      `<button type="button" data-pane="${key}">${text}</button>`).join("")}</div>
    <div id="inspect"></div></section>`;
}
export function blocked(step) {
  return ["loop", "blocked", "token_limit", "precondition", "not_sent"].includes(step.outcome.code);
}
export function actionLabel(step) {
  const action = step.decision?.action;
  if (!action) return "未生成有效动作";
  const el = step.observation.elements.find(item => item.id === action.target);
  const operand = action.tool === "tab" ? "标签 " + action.target :
    action.target ? "#" + action.target + " " + (el?.name || el?.role || "") : "";
  const value = el?.sensitive && action.value ? "••••" : action.value;
  return [blocked(step) ? "已拦截" : "", tools[action.tool] || action.tool, operand, value].filter(Boolean).join(" ");
}
function row(title, value, warn = false) {
  return `<div class="fact ${warn ? "warn" : ""}"><span>${h(title)}</span><div>${h(value)}</div></div>`;
}
function formBefore(obs) {
  if (!obs.form_rows || !obs.url.startsWith("miniwob://")) return "";
  const fields = obs.elements.filter(el => el.role === "textbox" && !el.sensitive);
  if (!fields.length) return "";
  const state = fields.map(el => {
    const name = el.name || "文本框";
    return `#${el.id} ${name}${el.context ? "（" + el.context + "）" : ""} · ${el.value || "未填"}`;
  }).join("　/　");
  return row("操作前表单", state);
}
function panelBefore(obs) {
  if (!obs.url.startsWith("miniwob://") || !obs.channels.includes("dom")) return "";
  const headings = obs.elements.filter(el => el.role === "tab" && typeof el.panel_active === "boolean");
  if (!headings.length) return "";
  const active = headings.find(el => el.panel_active);
  if (!active) return row("操作前区域", "全部收起");
  const links = obs.elements.filter(el => el.role === "link" && el.visible && !el.sensitive)
    .map(el => `#${el.id} ${el.name}`);
  return row("操作前区域", `#${active.id} ${active.name} 已展开`) +
    row("可见链接", links.join("　/　") || "未识别到链接");
}
function decision(step) {
  const {observation, decision, outcome} = step;
  return `<div class="facts">
    ${row("页面", observation.title || observation.url)}
    ${row("感知", observation.rationale)}
    ${formBefore(observation)}
    ${panelBefore(observation)}
    ${decision ? row("意图", decision.intent) : ""}
    ${decision?.receipt_answer ? row("回答来源", "本机根据页面回执整理。本步未调用模型，答案仍需独立核验。") : ""}
    ${row("操作", actionLabel(step), blocked(step))}
    ${outcome.effect?.approval ? row("提交前确认", outcome.effect.approval +
      (outcome.effect.approval_ms ? " 等待 " + duration(outcome.effect.approval_ms) + "，计入本步耗时。" : "")) : ""}
    ${decision?.adaptation ? row(decision.reused ? "只读导航" : decision.evidence_stop ? "提前停止" : "参数修正", decision.adaptation) : ""}
    ${row("结果", outcome.detail, !outcome.ok)}
    ${receipt(outcome.effect)}
    ${decision?.note ? row("建议摘录", decision.note) : ""}
    ${outcome.relocated ? row("恢复", "原控件已失效，通过语义匹配重新定位") : ""}
    ${outcome.changed != null ? row("页面变化", outcome.changed ? "检测到变化" : "指纹未变化") : ""}
    ${step.check?.evidence.length ? row("核验依据", step.check.evidence.join(" · ")) : ""}
    ${observation.tabs.length > 1 ? row("标签页", observation.tabs.map(item =>
      (item.current ? "当前 → " : "") + item.id + " " + item.title).join(" ｜ ")) : ""}
    ${decision?.plan.length ? `<div class="fact"><span>计划</span><ol>${decision.plan.map(value => `<li>${h(value)}</li>`).join("")}</ol></div>` : ""}
  </div>`;
}
function context(step, policy) {
  const ctx = step.context;
  if (!ctx) return '<p class="quiet">此版本的轨迹未单独保存决策上下文。</p>';
  const help = step.decision?.receipt_answer
    ? "本机根据当前页面和刚才的操作整理答案。两次读取结果一致，下方的上下文未发送给模型。"
    : step.decision?.evidence_stop
    ? "本步由程序复核公开页面后停止，未调用模型。下方是该步构建的上下文。"
    : step.decision?.reused
    ? "本步按已核实的加购回执打开购物袋。以下是同一步生成的上下文，未调用模型。"
    : policy === "model"
    ? "下方为本步构建的模型上下文。系统指令、任务目标与可选图片单独传入。"
    : "本地规则直接读取结构化观察。下方展示同一步生成的上下文，未调用模型。";
  return `<div class="context-counts">
      <div><span>字符预算</span><strong>${number(step.context_chars)} / ${number(ctx.char_limit)}</strong></div>
      <div><span>近期轨迹</span><strong>${ctx.recent_steps} 步</strong></div>
      <div><span>已压缩历史</span><strong>${ctx.compressed_steps} 步</strong></div>
      <div><span>已存摘录</span><strong>${ctx.stored_notes} 条</strong></div>
    </div>
    ${ctx.sources?.length || ctx.superseded ? `<div class="fact-links">
      ${ctx.sources?.length ? `<p>上下文中的页面摘录 · 点击查看原文</p>
        ${ctx.sources.map(source => `<button type="button" data-source-step="${number(source.step)}">
        <span>第 ${number(source.step)} 步</span>${h(source.quote)}</button>`).join("")}` : ""}
      ${ctx.superseded ? `<p>此前更新或失效的摘录 · ${number(ctx.superseded)} 条</p>` : ""}
    </div>` : ""}
    <p class="disclaimer">${help}</p>
    <pre class="raw">${h(ctx.text)}</pre>`;
}
function elements(step, focus) {
  if (!step.observation.elements.length) return '<p class="quiet">当前步骤没有可用控件。</p>';
  return `<div class="element-list">${step.observation.elements.map(el => `
    <button class="element" type="button" data-element="${el.id}" aria-pressed="${el.id === focus}"
      ${!(el.visible && el.box && step.frame) ? 'disabled title="控件在视口外或没有截图"' : ""}>
      <code>#${el.id}</code><span class="role">${el.scroll ? "滚动区域" :
        typeof el.panel_active === "boolean" ? (el.panel_active ? "已展开" : "已收起") : h(el.role)}</span>
      <span>${h(el.name || el.text || "无名称")}${el.visual_color ? " · 截图主色约为" + h(el.visual_color) : ""}${el.listener ? " · 已确认点击监听" : ""}${el.popup ? " · 可展开" : ""}${el.scroll ? " · " + number(el.scroll.top) + "/" + number(el.scroll.limit) : ""}${el.disabled ? "（禁用）" : ""}${el.visible ? "" : "（视口外）"}</span>
      ${el.visible && el.box && step.frame ? icon("cursor", 15) : ""}</button>`).join("")}</div>`;
}
function costs(step, metrics) {
  const usage = metrics.usage;
  return `<div class="facts">
    ${row("本步耗时", `感知 ${duration(step.observe_ms)}　决策 ${duration(step.plan_ms)}　执行 ${duration(step.execute_ms)}`)}
    ${row("上下文", number(step.context_chars) + " 字符")}
    ${row("本步用量", `${number(tokens(step.usage))} Token · ${step.usage.calls} 次模型调用 · ${step.usage.images} 张图`)}
    ${row("本步费用", usd(step.usage.cost_usd))}
    ${metrics.navigation_reuses ? row("只读导航", "复用 " + number(metrics.navigation_reuses) + " 次，复用步骤无模型调用") : ""}
    ${metrics.receipt_answers ? row("回执整理", "本机作答 " + number(metrics.receipt_answers) + " 次，整理步骤无模型调用") : ""}
    ${row("任务总用量", `输入 ${number(usage.input_tokens)} · 输出 ${number(usage.output_tokens)} Token${usage.estimated ? "（含估计）" : ""} · ${usage.calls} 次调用 · ${usage.images} 张图`)}
    ${row("任务总费用", usd(usage.cost_usd) + "（仅 API 费用，不含设备与电费）")}
    ${row("执行统计", `${metrics.actions} 次浏览器操作 · ${metrics.vision_steps} 步使用视觉 · ${metrics.compressions} 次历史压缩`)}
    ${row("异常处理", `重规划 ${metrics.replans} 次 · 拦截循环 ${metrics.loops} 次 · 重定位 ${metrics.relocations} 次`)}
  </div>`;
}
export function showInspector(pane, step, pending, metrics, focus, policy) {
  for (const button of $$("button[data-pane]"))
    button.setAttribute("aria-pressed", String(button.dataset.pane === pane));
  const container = $("#inspect");
  if (!step) {
    container.innerHTML = pending ? perception("", pending.channels) +
      `<p class="quiet">${h(pending.rationale)}。本步完成后可查看详情。</p>` :
      '<p class="quiet">还没有可检查的步骤。</p>';
    return;
  }
  const obs = step.observation;
  let body;
  if (pane === "elements") body = elements(step, focus);
  else if (pane === "decision") body = perception("", obs.channels) + decision(step);
  else if (pane === "context") body = context(step, policy);
  else if (pane === "cost") body = costs(step, metrics);
  else {
    const value = pane === "ax" ? obs.ax : obs.text;
    body = value ? `<pre class="raw">${h(value)}</pre>` :
      `<p class="quiet">本步没有记录${pane === "ax" ? "可访问性树" : "页面文本"}。</p>`;
    const channel = pane === "ax" ? "ax" : "dom";
    if (!obs.channels.includes(channel))
      body = '<p class="disclaimer">这一通道未作为当前策略的感知输入。下方仅用于检查浏览器记录。</p>' + body;
    if (obs.truncated) body += '<p class="disclaimer">页面记录已截断。</p>';
  }
  if (container.innerHTML !== body) {
    const previous = $(".element-list, .raw", container)?.scrollTop || 0;
    const same = container.dataset.index === String(step.index) && container.dataset.currentPane === pane;
    container.innerHTML = body;
    const scroll = $(".element-list, .raw", container);
    if (same && previous && scroll) scroll.scrollTop = previous;
    container.dataset.index = String(step.index);
    container.dataset.currentPane = pane;
  }
}
