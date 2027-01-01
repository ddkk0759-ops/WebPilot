import {
  $, $$, api, copyText, escape as h, exampleIcons, GoalReview, icon, modal, modes, modeDetails, policies, toast,
} from "./ui.js";
import {paintFrame, perception, stage} from "./stage.js";

const criteria = [
  ["expect_text", "页面需包含的文字", 300, "如 模拟预约成功"],
  ["expect_answer", "最终答案需匹配", 1000, "按文字匹配，忽略多余的空白"],
  ["expect_title", "完整页面标题", 240, "如 购物袋 · 栖野户外"],
  ["expect_url", "完整页面地址", 2048, "如 https://shop.webpilot.test/bag"],
];
const hasChecks = draft => criteria.some(([key]) => draft[key]);
export function draftFrom(request = {}) {
  return {
    scenario: request.scenario ?? null, reuse_navigation: request.reuse_navigation ?? false,
    stop_on_evidence: request.stop_on_evidence ?? false,
    finish_from_receipt: request.finish_from_receipt ?? false,
    confirm_writes: request.confirm_writes ?? false,
    goal: request.goal || "", policy: request.policy || "local", mode: request.mode || "auto",
    seed: request.seed ?? 42, record: request.record ?? true, pace_ms: request.pace_ms ?? 550,
    budget: {steps: 16, seconds: 180, tokens: 80000, replans: 4, ...request.budget},
    ...Object.fromEntries(criteria.map(([key]) => [key, request[key] ?? null])),
  };
}
function settings(draft, changed, gym, confirmations = false) {
  const fields = [
    ["seed", "随机种子", 0, 2147483647, gym ? "环境按种子生成目标和页面" : "同一种子复用价格和库存"],
    ["pace_ms", "步骤间隔（毫秒）", 0, 3000, "0 至 3000，影响演示速度"],
    ["steps", "最大步数", 1, 100, "包括决策与答案核验"],
    ["seconds", "总时限（秒）", 1, 1800, "包括暂停和步骤间隔"],
    ["tokens", "Token 上限", 1, 2000000, "模型调用后检查使用量"],
    ["replans", "重规划上限", 0, 12, "失败后再次规划的次数"],
  ];
  const dialog = modal("运行设置", `<form id="preferences">
    <div class="form-grid">${fields.map(([name, label, min, max, help]) => `
      <label>${label}<input class="input" type="number" required name="${name}" min="${min}" max="${max}"
        value="${h(draft[name] ?? draft.budget[name])}" step="${name === "seconds" ? "any" : "1"}"><small>${help}</small></label>`).join("")}
    </div>
    <label class="record"><span><strong>保存回放截图</strong><small>关闭后仍会保存指令、页面文本和步骤。模型可按需读取截图。</small></span>
      <input type="checkbox" name="record" ${draft.record ? "checked" : ""}></label>
    ${confirmations && !gym ? `<label class="record"><span><strong>提交前让我确认</strong>
      <small>加购、用券、预约时逐次核对。等待计入总时限，超时不提交本次操作。</small></span>
      <input type="checkbox" name="confirm_writes" ${draft.confirm_writes ? "checked" : ""}></label>` : ""}
    <details id="criteria" class="criteria" ${gym ? "hidden" : ""} ${hasChecks(draft) ? "open" : ""}>
      <summary>追加验收条件（可选）</summary>
      <p>填写的条件必须全部满足。示例仍需通过内置核验。条件只交给核验器，不会提示给模型。</p>
      ${criteria.map(([key, label, limit, hint]) => `<label>${label}
        <input name="${key}" class="input" maxlength="${limit}" placeholder="${hint}"
          value="${h(draft[key])}" autocomplete="off"></label>`).join("")}
    </details>
    <footer><button class="text-button" id="reset" type="button">恢复默认</button>
      <button class="button primary" type="submit">保存设置</button></footer></form>`);
  const form = $("#preferences", dialog);
  $("#reset", form).onclick = () => {
    const defaults = draftFrom();
    for (const [name] of fields) form.elements[name].value = defaults[name] ?? defaults.budget[name];
    form.elements.record.checked = true;
    if (form.elements.confirm_writes) form.elements.confirm_writes.checked = false;
    for (const [key] of criteria) form.elements[key].value = "";
  };
  form.onsubmit = event => {
    event.preventDefault();
    for (const [name] of fields) {
      const target = name in draft ? draft : draft.budget;
      target[name] = form.elements[name].valueAsNumber;
    }
    draft.record = form.elements.record.checked;
    if (form.elements.confirm_writes) draft.confirm_writes = form.elements.confirm_writes.checked;
    for (const [key] of criteria) draft[key] = form.elements[key].value.trim() || null;
    dialog.close();
    changed();
    toast("本次运行设置已更新");
  };
}
async function inspectGoal(goal, signal, draft, changeConfirmation, review) {
  const original = goal.value;
  const value = original.trim();
  if (!value) return;
  const dialog = modal(review ? "任务未启动 · 核对指令" : "核对指令",
    '<div class="goal-summary" role="status">正在读取指令…</div>');
  const body = $(".goal-summary", dialog);
  const current = () => dialog.open && body.isConnected && !signal.aborted && original === goal.value;
  try {
    const data = review || await api("lab/preview", "POST", {goal: value});
    if (!current()) return;
    const query = !data.intent && !data.operations.length && data.clarification;
    const options = query && query.options.every(item => original.length - value.length + item.goal.length <= goal.maxLength)
      ? query.options : [];
    const estimate = data.estimate && original.length - value.length + data.estimate.goal.length <= goal.maxLength
      ? data.estimate : null;
    const choice = options.length ? `<p>选一种写法放回草稿，核对后再决定是否运行。</p>
      <div class="example-menu" role="group" aria-label="选择价格限制">
        ${options.map((item, index) => `<button type="button" class="example-row" data-draft="${index}">
          <span class="example-icon" aria-hidden="true">${index ? "单价" : "合计"}</span>
          <span><strong>${h(item.label)}</strong><small>${h(item.goal)}</small></span>${icon("next",16)}
        </button>`).join("")}</div>` : `<p>${h(data.note)}</p>`;
    body.innerHTML = `<p class="goal-readout">内置实验商城 · 尚未运行</p>
      <h3 class="${data.intent ? "" : "warn"}">${h(options.length ? query.question : data.title)}</h3>
      <dl>${Object.entries(data.fields).map(([key, v]) => `<dt>${h(key)}</dt><dd>${h(v)}</dd>`).join("")}</dl>
      ${choice}
      ${changeConfirmation && data.operations.length ? `<label class="reuse-row">
        <input type="checkbox" id="review-confirm" ${draft.confirm_writes ? "checked" : ""}>
        提交前让我确认，等待计入总时限</label>` : ""}
      ${estimate ? `<div class="example-menu"><button id="quote-draft" type="button" class="example-row">
        <span class="example-icon" aria-hidden="true">¥</span>
        <span><strong>${h(estimate.label)}</strong><small>${h(estimate.goal)}<br>只更新草稿，运行后试算，不加购。</small></span>
        ${icon("next",16)}</button></div>` : ""}
      <div class="line"><small>只读取文字，不调用模型</small>
      <button type="button" class="button" id="review-dismiss">返回编辑</button></div>`;
    const toggle = $("#review-confirm", body);
    if (toggle) toggle.onchange = () => changeConfirmation(toggle.checked);
    const replaceDraft = draft => {
      if (!current()) return;
      goal.value = original.replace(value, () => draft.goal);
      goal.dispatchEvent(new Event("input", {bubbles:true}));
      dialog.close();
      goal.focus();
      toast("已更新草稿，尚未运行");
    };
    for (const button of $$("[data-draft]", body)) {
      button.onclick = () => replaceDraft(options[Number(button.dataset.draft)]);
    }
    if (estimate) $("#quote-draft", body).onclick = () => replaceDraft(estimate);
    $("#review-dismiss", body).onclick = () => {
      dialog.close();
      goal.focus();
    };
  } catch (error) {
    if (current()) body.textContent = error.message;
  }
}

function examples(scenarios, active, select) {
  const dialog = modal("选择示例任务", `<details class="practice">
    <summary>试一试 · 查询范围和预算上限</summary>
    <p>只查一笔订单的状态。对比下方的「查询物流」，看看回放中少了哪些信息。</p>
    <div class="row"><button type="button" id="status-example" class="button">只查物流状态</button></div>
    <p>先查两件青湖水壶的合计，再选一个加购预算。运行后对比结果和购物袋写入次数。</p>
    <div class="row"><button type="button" id="quote-example" class="button">只查价</button>
      <button type="button" data-cap="250" class="button">总预算 250 元</button>
      <button type="button" data-cap="258" class="button">总预算 258 元</button></div>
    </details><div class="example-menu">
    ${scenarios.map(item => `<button type="button" data-key="${h(item.id)}" class="example-row ${item.id === active ? "selected" : ""}">
      <span class="example-icon">${icon(exampleIcons[item.id], 20)}</span>
      <span><strong>${h(item.title)}<em>${h(item.focus)}</em></strong><small>${h(item.goal)}</small></span>
      ${icon(item.id === active ? "check" : "next", 16)}</button>`).join("")}</div>`, "catalog");
  for (const button of $$("[data-key]", dialog)) button.onclick = () => {
    select(button.dataset.key);
    dialog.close();
  };
  $("#status-example", dialog).onclick = () => {
    select(null, "只查订单 QY-1042 的物流状态，别显示取件码。");
    dialog.close();
  };
  $("#quote-example", dialog).onclick = () => {
    select(null, "只查价：2 件青湖水壶，合计不超过 250 元");
    dialog.close();
  };
  for (const button of $$("[data-cap]", dialog)) button.onclick = () => {
    select(null, `将两件青湖水壶加入购物袋，总预算不超过 ${button.dataset.cap} 元。打开购物袋，回答商品名称和小计。`);
    dialog.close();
  };
}
const labels = {
  "click-test": "单按钮点击", "click-test-2": "指定按钮点击", "click-button": "识别目标按钮",
  "click-button-sequence": "按顺序点击", "click-link": "辨认文字链接",
  "enter-text": "填写文本", "choose-list": "下拉选择", "click-checkboxes": "勾选多项并提交",
  "read-table": "读表填写一项", "read-table-2": "读表填写两项",
  "click-tab-2": "跨选项卡找链接", "click-tab-2-hard": "数字选项卡找链接",
  "click-collapsible-2-nodelay": "展开区域找链接", "click-collapsible-2": "有动画的折叠区",
};
function environmentFields(gym, draft) {
  return `<div class="goal-block gym-task">
    <div class="line"><h2><label for="gym-task" class="heading">MiniWoB++ 任务</label></h2>
      <span class="gym-availability ${gym.available ? "valid" : ""}">${gym.available ? "本机环境就绪" : "未就绪"}</span>
    </div>
    <div class="select-field"><select id="gym-task" aria-describedby="gym-note">
      ${gym.tasks.map(key => `<option value="miniwob-${h(key)}" ${draft.scenario === "miniwob-" + key ? "selected" : ""}>
        ${h(labels[key])}　·　${h(key)}</option>`).join("")}
    </select>${icon("down", 15)}</div>
    <p id="gym-note" class="muted">${gym.tasks.length} 个任务 · 英文指令由环境按种子生成</p>
    ${gym.panel_notice ? `<div class="notice">${h(gym.panel_notice)}</div>` : ""}
    ${gym.available ? "" : `<div class="notice"><p>${h(gym.reason)}</p>
      ${gym.bundled_setup ? `<div class="line"><code>./scripts/setup.sh</code>
        <button id="copy-gym-setup" type="button" class="text-button">${icon("copy",14)}复制命令</button>
      </div>` : ""}</div>`}
  </div>
  <div class="example-block gym-info">
    <div class="line"><h3>环境验收</h3>
      <button type="button" id="gym-seed" class="text-button"></button></div>
    <p id="gym-purpose"></p>
    <div class="gym-tip">${icon("image", 16)}预览来自种子 42。运行后显示实际页面与目标。</div>
  </div>`;
}
export function composer(app, signal, gym = null) {
  const scenarios = app.scenarios;
  const draft = gym ? (app.gymDraft ??= draftFrom({scenario:"miniwob-click-checkboxes"}))
    : (app.draft ??= draftFrom({goal: scenarios[0].goal}));
  if (gym && !gym.tasks.some(key => "miniwob-" + key === draft.scenario)) {
    draft.scenario = "miniwob-" + gym.tasks[0];
  }
  const active = () => scenarios.find(item => item.goal === draft.goal.trim());
  const main = $("#main");
  const featured = ["backpack", "color", "coupon", "booking"];
  main.innerHTML = `<div class="page-head studio-head">
    <h1>浏览器工作台</h1>
    <div class="env-switch" role="group" aria-label="任务环境">
      <a href="#studio" ${!gym ? 'aria-current="page"' : ""}>实验商城</a>
      <a href="#gym" ${gym ? 'aria-current="page"' : ""}>BrowserGym</a>
    </div>
    <button type="button" id="settings" class="button">${icon("settings", 17)}运行设置</button>
  </div>
  <div class="studio compose">
    <div class="left">
      ${stage(true)}
      <div class="panel sense-bar" id="sensors"></div>
    </div>
    <form class="panel command" id="create-task">
      <div class="command-body">
        ${gym ? environmentFields(gym, draft) : `<div class="goal-block">
          <div class="line"><h2><label for="goal" class="heading">任务指令</label></h2>
            <div class="row"><button type="button" class="text-button" id="inspect-goal" aria-haspopup="dialog">核对指令</button>
            <button type="button" class="text-button muted" id="clear">清空</button></div></div>
          <div class="goal-field">
            <textarea id="goal" name="goal" required maxlength="1200" aria-describedby="counter-text"
              placeholder="描述希望智能体在栖野商店中完成的任务…" spellcheck="false">${h(draft.goal)}</textarea>
            <div><span>${icon("lock", 12)}内置实验站点</span><small id="counter-text"></small></div>
          </div>
        </div>
        <div class="example-block">
          <div class="line"><h3>示例任务</h3><button type="button" class="text-button" id="all-examples">全部 ${scenarios.length} 个${icon("next", 14)}</button></div>
          <div id="featured" class="examples"></div>
        </div>`}
        <div class="rule"></div>
        <fieldset><legend>决策策略</legend>
          <div id="policies" class="segments">${Object.entries(policies).map(([key, name]) =>
            `<button type="button" data-policy="${key}">${icon(key === "local" ? "bolt" : "chip", 16)}${name}</button>`).join("")}</div>
          <div id="policy-info"></div>
        </fieldset>
        <div class="mode-field">
          <label for="mode">感知方式</label>
          <div class="select-field">${icon("layers", 17)}
            <select id="mode" aria-describedby="mode-note">${Object.entries(modes).map(([mode, name]) =>
              `<option value="${mode}">${name}　·　${({auto:"Auto",dom:"DOM",ax:"AX",vision:"Vision",fusion:"Fusion"})[mode]}</option>`).join("")}</select>${icon("down", 15)}</div>
          <p id="mode-note" class="muted"></p>
        </div>
      </div>
      <button id="launch" class="button primary launch" type="submit">
        ${icon("play", 17)}<span id="launch-label">运行任务</span><kbd>${/Mac/.test(navigator.platform) ? "⌘" : "Ctrl"} ↵</kbd>
      </button>
    </form>
  </div>`;
  const goal = $("#goal");
  const form = $("#create-task");
  const launch = $("#launch");
  let busy = false;
  let lastActive;
  function sampleChanged() {
    if (gym) {
      const key = draft.scenario.slice("miniwob-".length);
      $("#gym-purpose").textContent = ({
        "read-table": "在左侧表格找出英文指令点名的值，填进文本框后提交。环境核对答案并给分。",
        "read-table-2": "按两个输入框旁的标签分别查表。可用本地规则和智能切换逐步看填写、回读和提交。环境核对两项后给分。",
        "click-tab-2": "检查当前选项卡里带下划线的链接。找不到目标时，点另一个标题，直到链接名称与指令完全相同。",
        "click-tab-2-hard": "标题是数字，选项卡数量也会变化。切换后先看展开状态，再点与指令完全匹配的链接。",
        "click-collapsible-2-nodelay": "初始区域全部收起。依次点开标题查找链接，再次点同一标题会把内容收起。",
        "click-collapsible-2": "标题展开时有过渡动画。回放时在「决策详情」里查看每次操作前展开的区域和链接。",
      })[key] || "每次启动独立的 Chromium。完成任务后，只有环境返回正奖励才算通过。";
      paintFrame({
        url: "miniwob://" + key, label: "示例预览", src: "/static/previews/" + draft.scenario + ".jpg",
        frame: {width: 500, height: 320}, gymGoal: gym.samples[key], gymSeed: 42,
        description: "MiniWoB++ · " + labels[key] + " · 种子 42",
      });
      return;
    }
    const current = active();
    $("#counter-text").textContent = goal.value.length + " / 1200";
    $("#inspect-goal").disabled = !draft.goal.trim();
    $("#clear").disabled = !draft.goal;
    if (lastActive === current?.id && $("#featured").children.length) return;
    lastActive = current?.id;
    const ids = [...featured];
    if (current && !ids.includes(current.id)) ids[ids.length - 1] = current.id;
    $("#featured").innerHTML = ids.map(key => {
      const item = scenarios.find(example => example.id === key);
      return `<button type="button" class="example" data-example="${h(item.id)}"
        aria-pressed="${item.id === lastActive}" title="${h(item.goal)}">
        ${icon(exampleIcons[item.id], 17)}${h(item.title)}</button>`;
    }).join("");
    const key = current?.id || scenarios[0].id;
    paintFrame({
      url: app.pages[key], label: "示例预览", src: "/static/previews/" + key + ".jpg",
      description: "示例预览 · " + (current?.title || "栖野商店") + " · 种子 42",
    });
  }
  function selectExample(key, custom = "") {
    const text = custom || scenarios.find(item => item.id === key).goal;
    if (draft.goal !== text && hasChecks(draft)) {
      for (const [field] of criteria) draft[field] = null;
      toast("切换示例后已清除上一任务的验收条件");
    }
    goal.value = draft.goal = text;
    sampleChanged();
    renderOptions();
  }
  function renderOptions() {
    const model = draft.policy === "model";
    for (const option of $$("[data-policy]"))
      option.setAttribute("aria-pressed", String(option.dataset.policy === draft.policy));
    const mode = $("#mode");
    $("option[value=vision]", mode).disabled = !model;
    if (draft.mode === "vision" && !model) draft.mode = "auto";
    mode.value = draft.mode;
    $("#mode-note").textContent = modeDetails[draft.mode];
    $("#sensors").innerHTML = perception(draft.mode);
    const info = $("#policy-info");
    const ready = ["online", "configured"].includes(app.modelStatus);
    if (model) {
      const status = ({
        offline: "模型未连接", checking: "正在检查", loading: "模型加载中",
        mismatch: "未找到模型", invalid: "模型列表异常", unauthorized: "需要密钥",
        disabled: "控制台调用未启用", online: "本机模型", configured: "服务已配置",
      })[app.modelStatus];
      info.innerHTML = `<div class="model-info ${ready ? "" : "warn"}"><span><i class="dot"></i>
        ${h(status)} · ${h(app.config.model)}</span><button class="text-button" type="button" id="model-help">查看设置</button></div>
        ${app.config.model_local ? "" : '<p class="warn">指令及网页信息将发往已配置的外部模型服务。</p>'}`;
      if (!gym && draft.mode === "auto") {
        info.insertAdjacentHTML("beforeend", `<label class="reuse-row" title="仅在目标要求查购物袋，且已确认加购后生效">
          <input type="checkbox" id="reuse-navigation" ${draft.reuse_navigation ? "checked" : ""}>
          <span>确认加购后可直接打开购物袋，减少模型调用</span></label>`);
        $("#reuse-navigation").onchange = event => { draft.reuse_navigation = event.target.checked; };
        info.insertAdjacentHTML("beforeend", `<label class="reuse-row" title="两次读取同一页，复核超预算、缺货、未达门槛或场次已满。停止计入未完成。">
          <input type="checkbox" id="stop-on-evidence" ${draft.stop_on_evidence ? "checked" : ""}>
          <span>页面两次显示条件不满足时提前停止</span></label>`);
        $("#stop-on-evidence").onchange = event => { draft.stop_on_evidence = event.target.checked; };
        if (app.config.finish_from_receipt) {
          const extra = hasChecks(draft);
          info.insertAdjacentHTML("beforeend", `<label class="reuse-row" title="订单、购物袋、用券和预约的回执一致时，本机整理答案，再独立核验。">
            <input type="checkbox" id="finish-from-receipt" ${draft.finish_from_receipt && !extra ? "checked" : ""} ${extra ? "disabled" : ""}>
            <span>${extra ? "已设置额外验收条件，保留模型作答" : "回执核对一致时由本机整理答案，少请求一次模型"}</span></label>`);
          $("#finish-from-receipt").onchange = event => { draft.finish_from_receipt = event.target.checked; };
        }
      }
      $("#model-help").onclick = app.showService;
    } else {
      info.innerHTML = gym || active() ? "" : '<p class="muted">规则可理解部分示例变体。自由指令建议使用模型。</p>';
    }
    if (gym) $("#gym-seed").textContent = "种子 " + draft.seed + "　修改";
    launch.disabled = busy || (gym ? !gym.available : !draft.goal.trim()) || (model && !ready);
    $("#launch-label").textContent = !gym && draft.confirm_writes ? "运行并逐次确认" : "运行任务";
    $("#settings").classList.toggle("modified", hasChecks(draft) || draft.confirm_writes || draft.seed !== 42 || !draft.record ||
      draft.pace_ms !== 550 || draft.budget.steps !== 16 || draft.budget.seconds !== 180 ||
      draft.budget.tokens !== 80000 || draft.budget.replans !== 4);
  }
  $("#settings").onclick = () => settings(draft, renderOptions, gym, app.config.confirm_writes);
  if (gym) {
    const copySetup = $("#copy-gym-setup");
    if (copySetup) copySetup.onclick = () => copyText("./scripts/setup.sh");
    $("#gym-task").onchange = event => {
      draft.scenario = event.target.value;
      sampleChanged();
    };
    $("#gym-seed").onclick = () => {
      settings(draft, renderOptions, gym);
      $("#preferences [name=seed]").focus();
    };
  } else {
    goal.oninput = () => {
      draft.goal = goal.value;
      sampleChanged();
      renderOptions();
    };
    $("#inspect-goal").onclick = () => inspectGoal(goal, signal, draft,
      app.config.confirm_writes ? enabled => {
        draft.confirm_writes = enabled;
        renderOptions();
      } : null);
    $("#clear").onclick = () => {
      goal.value = "";
      goal.dispatchEvent(new Event("input"));
      goal.focus();
    };
    $("#all-examples").onclick = () => examples(scenarios, active()?.id, selectExample);
    $("#featured").onclick = event => {
      const key = event.target.closest("[data-example]")?.dataset.example;
      if (key) {
        selectExample(key);
        $(`[data-example="${key}"]`).focus({preventScroll: true});
      }
    };
  }
  $("#policies").onclick = event => {
    const key = event.target.closest("[data-policy]")?.dataset.policy;
    if (!key) return;
    draft.policy = key;
    renderOptions();
    if (key === "model") app.refreshModel();
  };
  $("#mode").onchange = event => {
    draft.mode = event.target.value;
    renderOptions();
  };
  document.addEventListener("modelstatus", renderOptions, {signal});
  document.addEventListener("keydown", event => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && !$("#modal").open && !launch.disabled) {
      event.preventDefault();
      form.requestSubmit();
    }
  }, {signal});
  form.onsubmit = async event => {
    event.preventDefault();
    if (launch.disabled) return;
    busy = launch.disabled = true;
    const original = goal?.value;
    try {
      const shortcuts = !gym && draft.policy === "model" && draft.mode === "auto";
      const request = gym ? {...draft} : {...draft, goal: draft.goal.trim(), scenario: active()?.id || null};
      if (!shortcuts || !draft.reuse_navigation) delete request.reuse_navigation;
      if (!shortcuts || !draft.stop_on_evidence) delete request.stop_on_evidence;
      if (!shortcuts || !app.config.finish_from_receipt || hasChecks(draft) || !draft.finish_from_receipt) delete request.finish_from_receipt;
      if (gym || !draft.confirm_writes) delete request.confirm_writes;
      await app.submit(request);
    } catch (error) {
      if (!signal.aborted) {
        busy = false;
        renderOptions();
        if (!gym && error instanceof GoalReview && goal.value === original && !$("#modal").open) {
          // A definitive refusal can suggest a draft. Never retry a submission,
          // overwrite newer edits, or replace a dialog the operator opened.
          await inspectGoal(goal, signal, draft, null, error.review);
        } else toast(error.message, true);
      }
    }
  };
  sampleChanged();
  renderOptions();
}
