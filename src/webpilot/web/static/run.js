import {
  $, $$, api, assessment, copyText, done, duration, escape as h, icon, iconButton, modal, modes, number,
  policies, reviewLabel, states, statusBadge, toast, tokens,
} from "./ui.js";
import {actionLabel, blocked, inspector, showInspector} from "./inspector.js";
import {paintFrame, stage} from "./stage.js";

function controls(view, approval) {
  const terminal = done(view.status);
  const paused = view.status === "paused";
  if (terminal) return `<button type="button" class="button" id="edit">${icon("edit", 16)}${view.result?.engine === "browsergym" ? "调整配置" : "编辑指令"}</button>
    <button type="button" class="button ${view.result?.write_review ? "" : "primary"}" id="again">${icon("refresh", 16)}${view.result?.write_review ? "新会话重跑" : "再跑一次"}</button>`;
  return `${view.status === "queued" ? "" : approval ?
    `<button type="button" class="button primary" data-command="approve" aria-describedby="write-live">${icon("check", 15)}仅确认本次</button>` : paused ?
    `<button type="button" class="button primary" data-command="resume">${icon("play", 15)}继续</button>
    <button type="button" class="button" data-command="step">${icon("step", 15)}单步</button>` :
    `<button type="button" class="button" data-command="pause">${icon("pause", 16)}暂停</button>`}
    <button type="button" class="button danger" data-command="cancel">${icon("stop", 15)}终止</button>`;
}
function decisionsAndReceipts(steps) {
  const approved = steps.filter(step => step.outcome.effect?.approval);
  if (!approved.length) return "";
  const state = {confirmed:"收到成功回执",rejected:"商城拒绝",unknown:"待核对"};
  return `<div class="approval-record">
    <strong>提交前确认 · ${approved.length} 次</strong>
    ${approved.map(step => {
      const effect = step.outcome.effect;
      const label = reviewLabel({index:step.index,operation:effect.operation,recorded:true});
      return `<button type="button" class="text-button" data-approval-step="${step.index}">
        ${h(label)} · ${h(state[effect.status])} ${icon("next",14)}</button>`;
    }).join("")}</div>`;
}

function result(view, steps) {
  const result = view.result;
  if (!result) return "";
  const check = result.check;
  const review = result.write_review;
  const reason = result.reason || check?.detail;
  const passed = check?.independent && check.passed && view.status === "succeeded";
  const text = result.answer || reason || states[view.status];
  return `<div class="answer ${passed ? "pass" : "notice"}">
    <div class="line"><strong>${icon(passed ? "verified" : "alert", 16)}
      ${review ? "提交待核对" : passed ? "任务结果" : check?.assessment?.stop_reason ? "条件不满足，已停止" : result.answer ? "待核验回答" : "结束原因"}</strong>
      ${iconButton("copy", "copy", "复制结果", 15)}</div>
    ${result.error_code === "stopped" && !check?.assessment?.stop_reason ? "<small>模型或规则选择停止，未提交答案核验。</small>" : ""}
    <p>${h(text)}</p>
    ${steps.at(-1)?.decision?.receipt_answer ? "<small>答案由本机根据回执整理，本步未调用模型。</small>" : ""}
    ${review ? `<div class="review-info">${review.recorded ?
      `<button id="review-step" class="text-button" type="button">查看${h(reviewLabel(review))}记录 ${icon("next", 14)}</button>` :
      "<small>这一步没有完整记录，无法从回放判断是否已生效。</small>"}
      <small>重跑会打开全新的模拟商城，无法核实上次的提交。</small></div>` : ""}
    ${result.answer && !passed && reason ? `<small>${h(reason)}</small>` : ""}
    ${decisionsAndReceipts(steps)}
    ${assessment(check)}
    ${check?.evidence.length ? `<details><summary>核验依据 · ${check.evidence.length} 项</summary>
      <ul>${check.evidence.map(value => `<li>${h(value)}</li>`).join("")}</ul></details>` : ""}
  </div>`;
}
function stats(view) {
  const m = view.metrics;
  const entries = [
    ["决策步数", `${m.steps}<small> / ${view.request.budget.steps}</small>`],
    ["耗时", duration(m.elapsed_ms)],
    ["Token", (m.usage.estimated ? "≈" : "") + number(tokens(m.usage))],
    ["重规划", m.replans],
  ];
  return entries.map(([label, value]) => `<div><span>${label}</span><strong>${value}</strong></div>`).join("");
}
function traceItem(step, chosen) {
  const {outcome, decision} = step;
  const confirmed = outcome.effect?.status === "confirmed";
  const recovered = confirmed && outcome.effect.interruption;
  const label = decision?.receipt_answer ? "本机整理" : step.replan ? "重规划" : decision?.evidence_stop ? "提前停止" : decision?.reused ? "只读导航" : recovered ? "中断恢复" :
    outcome.relocated ? "重定位" : confirmed ? "已确认" : outcome.code === "write_unknown" ? "未核实" : "";
  const tag = decision?.reused || decision?.receipt_answer ? "reuse-tag" : confirmed ? "receipt-tag" : "";
  const title = blocked(step) ? "已拦截 · " + (decision?.intent || outcome.code)
    : decision?.intent || "决策异常";
  return `<button type="button" class="trace-step ${outcome.ok ? "ok" : "problem"}"
    data-index="${step.index}" aria-pressed="${step.index === chosen}" title="${h(outcome.detail)}">
    <span class="node">${step.index}</span>
    <span class="step-lines"><strong>${h(title)}</strong>
      <small>${h(outcome.ok ? actionLabel(step) : outcome.detail)}</small></span>
    <span class="duration">${label ? `<em class="${tag}">${label}</em>` : ""}${duration(step.elapsed_ms)}</span>
  </button>`;
}
function waitingNotice(waiting) {
  const el = $("#waiting-live");
  el.hidden = !waiting;
  if (!waiting) {
    el.replaceChildren();
    delete el.dataset.stage;
    return;
  }
  const key = [waiting.reason, waiting.paused, waiting.awaiting_approval].join("-");
  if (el.dataset.stage === key) return;
  el.dataset.stage = key;
  const {reason, paused, awaiting_approval: approvals, capacity} = waiting;
  const labels = {
    model: ["等待模型空闲", "工作台一次只运行一个模型任务。"],
    capacity: ["等待执行空位", `工作台最多同时运行 ${capacity} 项任务。`],
    browser: ["正在启动浏览器", "正在准备 Chromium，任务会自动继续。"],
    environment: ["正在准备评测环境", "等待 MiniWoB++ 加载页面和任务说明。"],
  };
  const [title, detail] = labels[reason] || ["准备中", "任务会自动继续。"];
  const queued = reason === "model" || reason === "capacity";
  const link = approvals ? `<a class="text-button" href="#history/approval">${h(approvals)} 项等待我确认 ${icon("next",14)}</a>` :
    paused ? `<a class="text-button" href="#history/paused">${h(paused)} 项已暂停 ${icon("next",14)}</a>` : "";
  el.innerHTML = `<strong>${h(title)}</strong><p>${h(detail)}${queued ? "排队不计入任务时限，无需重新运行。" : ""}</p>${link}`;
}

function writeProgress(view, pending) {
  if (!pending?.write || done(view.status)) return "";
  const label = reviewLabel({index:pending.index, operation:pending.write.operation, recorded:true});
  if (pending.write.phase === "approval")
    return pending.write.summary + " 尚未提交。确认后会再次核对页面，等待计入总时限。";
  if (pending.write.phase === "held")
    return view.status === "paused" ? label + "尚未发出。继续或单步时会重新核对页面。" : "";
  if (view.status === "paused") return label + "已开始，正在核对回执。暂停不会撤回本次操作。";
  return "";
}

function previousAttempt(steps, operation) {
  const last = steps.findLast(s => s.outcome.effect?.operation === operation);
  const effect = last?.outcome.effect;
  if (effect?.status !== "not_sent") return "";
  const reason = effect.interruption === "timeout" ? "检查超时" : "检查未通过";
  return `<p class="write-retry">第 ${h(last.index)} 步${reason}，那次操作没有发出。请重新核对本次内容。</p>`;
}

function trace(steps, pending, view, chosen) {
  const busy = pending?.write?.phase === "approval" ? `第 ${pending.index} 步等待确认` :
    pending?.write?.phase === "started" ? "正在核对提交回执" :
    view.status === "queued" ? "等待执行资源" : view.status === "paused" ? "等待继续" :
    pending ? `正在分析第 ${pending.index} 步` : steps.length ? "正在观察页面" : "正在打开浏览器";
  return steps.map(step => traceItem(step, chosen)).join("") +
    (done(view.status) ? steps.length ? "" : '<p class="quiet">没有已完成的步骤。</p>'
      : `<div class="trace-step pending"><span class="node">${view.status === "paused" ? icon("pause", 13) :
        '<span class="spin"></span>'}</span><span class="step-lines">${h(busy)}
        <small>${h(pending?.title || "")}</small></span></div>`);
}

export async function runView(app, signal, id) {
  const path = "runs/" + id;
  const replay = app.replay;
  const first = replay ? {run: replay.run, pending: null} : await api(path);
  if (signal.aborted) return;
  let snapshot = first, newest = first;
  const request = first.run.request;
  const gymTask = request.scenario?.startsWith("miniwob-") ? request.scenario.slice(8) : null;
  const gym = gymTask || first.run.result?.engine === "browsergym";
  const main = $("#main");
  main.innerHTML = `<div class="page-head">
    <div class="row"><h1 id="run-title">任务执行</h1><span id="status" aria-live="polite"></span></div>
    ${replay ? '<span class="muted">离线记录 · 用左右方向键切换步骤</span>' : `<div class="row head-actions">
      ${app.config?.summary_export ? `<button class="button" id="open-summary" title="不含指令、答案或截图" hidden>${icon("chart", 16)}统计摘要</button>` : ""}
      <a class="button" id="offline" title="完整回放，含指令、页面内容和已保存的截图" href="/api/${path}/replay" hidden>${icon("file", 16)}离线回放</a>
      <a class="button" id="export" title="完整 ZIP，含指令、页面内容和已保存的截图" href="/api/${path}/export" hidden>${icon("download", 16)}导出轨迹</a>
      <a class="button" href="#studio" id="new">${icon("plus", 17)}新建任务</a></div>`}
    </div>
    <div class="studio current${request.confirm_writes && !replay ? " supervised" : ""}">
      <div class="left">${stage()}${inspector()}</div>
      <aside class="run-column">
        <section class="panel summary">
          <div class="line"><h2>任务指令</h2><span class="run-id">#${id.slice(0, 8)}</span></div>
          <p id="current-goal">${h(request.goal)}</p>
          <div class="run-tags">${gym ? "<span>BrowserGym</span>" : ""}
            <span>${h(first.run.profile?.model || policies[request.policy])}</span><span>${h(modes[request.mode])}</span><span>种子 ${request.seed}</span>
            ${request.reuse_navigation ? "<span>允许复用只读导航</span>" : ""}
            ${request.finish_from_receipt ? "<span>允许本机整理回执</span>" : ""}
            ${request.confirm_writes ? "<span>逐次确认</span>" : ""}</div>
          <div id="stats" class="stats"></div>
          <div id="outcome" aria-live="polite"></div>
          <div id="waiting-live" role="status" class="answer" hidden></div>
          <div id="write-live" role="status" class="answer notice" hidden></div>
          <div id="control" class="controls"></div>
        </section>
        <section class="panel timeline">
          <div class="line"><h2>执行轨迹</h2><span id="step-count"></span></div>
          <div id="trace" aria-label="执行轨迹"></div>
        </section>
      </aside>
    </div>`;
  const steps = replay?.steps || [];
  let chosen = 0, follow = true, pane = "decision", focus = null, playback, citation;
  let stream, latest, fetching = false, reconnect, lastStatus, lastTicket, controlBusy = false;
  const commandBar = $("#control");
  function syncCommandButtons() {
    // A live event can replace the buttons before the preceding POST has returned.
    // Always update this run's current controls, even if the user has navigated away.
    for (const button of $$("button[data-command]", commandBar)) button.disabled = controlBusy;
  }
  const grants = new WeakMap();
  let confirmationClock;
  function countdown(node, deadline) {
    clearTimeout(confirmationClock);
    const end = Date.parse(deadline);
    if (!node || !Number.isFinite(end)) return;
    const tick = () => {
      if (signal.aborted || !node.isConnected) return;
      const remaining = Math.max(0, Math.ceil((end-Date.now())/1000));
      const display = [Math.floor(remaining/60),remaining%60].map(n=>String(n).padStart(2,"0")).join(":");
      node.textContent = remaining ? "约剩 "+display : "正在核对时限";
      if (remaining) confirmationClock = setTimeout(tick,1000);
    };
    tick();
  }
  const total = () => Math.max(steps.length, snapshot.pending?.index || 0);
  const terminal = () => done(snapshot.run.status);
  function frame() {
    if (signal.aborted) return;
    const step = steps[chosen - 1];
    const pending = !step && chosen === snapshot.pending?.index ? snapshot.pending : null;
    const hasFrame = step?.frame || pending?.frame;
    const obs = step?.observation || pending;
    const target = focus ?? (step?.decision?.action.tool === "tab" ? null : step?.decision?.action.target);
    const element = step?.observation.elements.find(el => el.id === target);
    const live = follow && !terminal() && snapshot.run.status === "running";
    paintFrame({
      url: obs?.url || (gymTask ? "miniwob://" + gymTask : null),
      label: pending?.write?.phase === "approval" ? "待确认" :
        live ? "实时画面" : follow && !terminal() ? states[snapshot.run.status] : "步骤回放",
      gymGoal: gym ? snapshot.run.request.goal : null, gymSeed: request.seed,
      live, src: hasFrame ? (replay ? step.frame : `/api/${path}/frames/${chosen}`) : null,
      description: `第 ${chosen} 步 · ${obs?.title || "任务画面"} · 动作前`,
      frame: obs, target: element, waiting: !obs && !terminal(),
      placeholder: !request.record ? "本次任务未保存回放截图" : terminal() ? "此任务没有可回放的画面" :
        snapshot.run.status === "queued" ? "等待执行…" : "正在打开站点…",
    });
    $("#counter").textContent = `${chosen} / ${total()}`;
    $("#scrubber").max = Math.max(1, total());
    $("#scrubber").value = chosen;
    $("#scrubber").disabled = total() < 2;
    $("#prev").disabled = chosen <= 1;
    $("#next").disabled = chosen >= total();
    $("#follow").hidden = follow || terminal();
    $("#play").disabled = steps.length < 2;
    showInspector(pane, step, pending, snapshot.run.metrics, target, request.policy);
    if (citation && chosen === citation.source && !follow && !$("#back-to-caller")) {
      $("#inspect").insertAdjacentHTML("afterbegin",
        `<button type="button" id="back-to-caller" class="text-button">返回第 ${number(citation.from)} 步的上下文</button>`);
    }
    for (const button of $$("#trace [data-index]"))
      button.setAttribute("aria-pressed", String(Number(button.dataset.index) === chosen));
  }
  function stopPlayback() {
    clearInterval(playback);
    playback = null;
    const button = $("#play");
    if (!button || signal.aborted) return;
    button.innerHTML = icon("play", 17);
    button.title = "播放轨迹";
    button.setAttribute("aria-label", button.title);
  }
  function move(index, track = false, auto = false) {
    if (!auto) stopPlayback();
    chosen = total() ? Math.min(Math.max(1, index), total()) : 0;
    follow = track;
    focus = null;
    frame();
    const item = $(`#trace [data-index="${chosen}"]`);
    const list = $("#trace");
    if (track) list.scrollTop = list.scrollHeight;
    else if (item) {
      const diff = item.getBoundingClientRect().top - list.getBoundingClientRect().top;
      if (diff < 0 || diff > list.clientHeight - item.offsetHeight)
        list.scrollTop += diff - list.clientHeight / 2 + item.offsetHeight / 2;
    }
  }
  function draw() {
    const view = snapshot.run;
    $("#current-goal").textContent = gymTask && view.request.goal === "miniwob." + gymTask ?
      (terminal() ? "环境目标尚未生成" : "正在生成英文任务目标…") : view.request.goal;
    if (follow || chosen > total()) {
      chosen = total();
      focus = null;
    }
    const ended = terminal();
    const approval = view.status === "paused" && snapshot.pending?.write?.phase === "approval"
      ? snapshot.pending.write : null;
    if (lastStatus !== view.status || lastTicket !== approval?.ticket) {
      $("#run-title").textContent = ended ? "任务回放" : "任务执行";
      $("#status").innerHTML = approval
        ? '<span class="badge paused"><i class="dot"></i>待确认</span>' : statusBadge(view.status, view.result);
      commandBar.hidden = Boolean(replay);
      if (!replay) {
        commandBar.innerHTML = controls(view, approval);
        syncCommandButtons();
        if (approval) {
          // Bind only the prompt rendered with this button. No ticket in URLs or storage.
          grants.set($('[data-command="approve"]', commandBar), {index:snapshot.pending.index, ticket:approval.ticket});
        }
        $("#export").hidden = $("#offline").hidden = !ended;
        if ($("#open-summary")) $("#open-summary").hidden = !ended;
      }
      $("#outcome").innerHTML = result(view, steps);
      lastStatus = view.status;
      lastTicket = approval?.ticket;
    }
    $("#stats").innerHTML = stats(view);
    waitingNotice(!ended && !replay ? snapshot.waiting : null);
    const progress = writeProgress(view, snapshot.pending);
    const prompt = $("#write-live");
    prompt.hidden = !progress;
    $(".studio.current").classList.toggle("awaiting", Boolean(approval));
    if (approval && prompt.dataset.step !== String(snapshot.pending.index)) {
      prompt.dataset.step = String(snapshot.pending.index);
      const label = reviewLabel({index:snapshot.pending.index,operation:approval.operation,recorded:true});
      prompt.innerHTML = `<div class="line"><strong>${h(label)} · 尚未提交</strong>
        ${snapshot.pending.frame ? '<button type="button" id="write-page" class="text-button">看当前页面</button>' : ""}</div>
        ${previousAttempt(steps,approval.operation)}<p>${h(approval.summary)}</p>
        <div class="line"><small>确认后会重新核对页面</small>
          <small id="write-clock" role="timer" aria-label="任务总时限剩余时间" aria-live="off">等待计入总时限</small>
        </div>`;
      countdown($("#write-clock"), approval.deadline);
      const link = $("#write-page");
      if (link) link.onclick = () => {
        move(total(), true);
        $(".current .browser").scrollIntoView({block:"center"});
        $("#expand").focus({preventScroll:true});
      };
    } else if (!approval) {
      clearTimeout(confirmationClock);
      delete prompt.dataset.step;
      if (prompt.textContent !== progress) prompt.textContent = progress;
    }
    $("#step-count").textContent = `${steps.length} 步 · ${view.metrics.actions} 次操作`;
    const list = $("#trace");
    const top = list.scrollTop;
    const focused = document.activeElement?.dataset.index;
    list.innerHTML = trace(steps, snapshot.pending, view, chosen);
    if (focused) $(`#trace [data-index="${focused}"]`)?.focus({preventScroll: true});
    list.scrollTop = follow && !ended ? list.scrollHeight : top;
    if (follow && ended && list.scrollHeight > list.clientHeight) list.scrollTop = list.scrollHeight;
    frame();
  }
  // Events are complete snapshots. Coalesce them while fetching missing steps.
  async function sync(incoming) {
    // A delayed GET may arrive after an SSE message while steps are still loading.
    // Compare against the latest accepted event, even if it has not been painted.
    if (signal.aborted || incoming.run.revision < newest.run.revision ||
        (incoming.run.revision === newest.run.revision &&
         (incoming.sequence ?? 0) < (newest.sequence ?? 0))) return;
    newest = incoming;
    latest = incoming;
    if (fetching) return;
    fetching = true;
    try {
      while (latest && !signal.aborted) {
        const next = latest;
        latest = null;
        if (next.run.metrics.steps > steps.length) {
          const tail = await api(`${path}/steps?after=${steps.length}`);
          if (signal.aborted) return;
          steps.push(...tail);
          if (latest) continue;
        }
        snapshot = next;
        draw();
        if (terminal()) {
          stream?.close();
          clearTimeout(reconnect);
          break;
        }
      }
    } finally {
      fetching = false;
    }
  }
  function retry(error) {
    if (signal.aborted || terminal()) return;
    stream?.close();
    clearTimeout(reconnect);
    $("#status").innerHTML = '<span class="badge paused"><i class="dot"></i>连接重试中</span>';
    lastStatus = null;
    if (error) toast(error.message, true);
    reconnect = setTimeout(async () => {
      try {
        await sync(await api(path));
        listen();
      } catch (error) {
        if (signal.aborted) return;
        if (error.message === "未找到任务") {
          toast("该任务已被删除", true);
          location.hash = "history";
        } else retry();
      }
    }, 1800);
  }
  function listen() {
    if (terminal() || signal.aborted) return;
    stream?.close();
    stream = new EventSource("/api/" + path + "/events");
    stream.onmessage = event => sync(JSON.parse(event.data)).catch(retry);
    stream.onerror = () => retry();
    stream.addEventListener("removed", () => { location.hash = "history"; });
  }
  signal.addEventListener("abort", () => {
    clearTimeout(confirmationClock);
    clearInterval(playback);
    clearTimeout(reconnect);
    stream?.close();
  }, {once: true});
  async function command(name, payload) {
    if (controlBusy || terminal()) return;
    if (name === "approve" && (!payload || payload.ticket !== snapshot.pending?.write?.ticket)) return;
    controlBusy = true;
    syncCommandButtons();
    try {
      await api(path + "/" + name, "POST", payload);
      if (signal.aborted) return;
      await sync(await api(path));
      if (signal.aborted) return;
      if (name === "step" || name === "resume" || name === "approve") move(total(), true);
    } catch (error) {
      if (signal.aborted) return;
      if (name === "approve") {
        // The server could have accepted the decision. Only refresh, never replay a grant.
        try {
          await sync(await api(path));
          if (!signal.aborted) toast("已重新读取任务状态，请核对当前步骤。");
        } catch {
          if (!signal.aborted) toast("暂时无法核实确认结果，请恢复连接后检查当前步骤。", true);
        }
      } else toast(error.message, true);
    } finally {
      controlBusy = false;
      syncCommandButtons();
    }
  }
  $("#open-summary")?.addEventListener("click", () => {
    modal("导出统计摘要", `<div class="dialog-copy">
      <p>一页可离线打开的 HTML，列出每步操作类型、结果、模型用量和总耗时。</p>
      <p>不含指令、答案、网页、截图、模型名称或任务编号。操作顺序仍可能体现工作习惯，转发前建议先预览。</p>
      <p class="notice">离线回放和轨迹 ZIP 保留完整记录，可能包含敏感信息。</p></div>
      <footer><a class="button" href="/api/${path}/summary" id="view-summary" target="_blank" rel="noopener noreferrer">预览摘要</a>
      <a class="button primary" href="/api/${path}/summary?download=true" id="save-summary">${icon("download", 16)}下载摘要</a></footer>`);
  });
  commandBar.onclick = async event => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.id === "edit") return app.edit(request);
    if (button.id === "again") {
      button.disabled = true;
      try {
        await app.submit(request);
      } catch (error) {
        if (!signal.aborted) toast(error.message, true);
        button.disabled = false;
      }
      return;
    }
    const action = button.dataset.command;
    if (action === "cancel") {
      const warning = snapshot.pending?.write?.phase === "started"
        ? "提交已开始，终止不会撤回操作。请先核对结果，避免重复提交。"
        : "已完成的步骤会保留在运行记录中。";
      const dialog = modal("终止这次运行？", `<p class="dialog-copy">${warning}</p>
        <footer><button class="button" id="dismiss">返回</button><button class="button danger" id="confirm">终止运行</button></footer>`);
      $("#dismiss", dialog).onclick = () => dialog.close();
      $("#confirm", dialog).onclick = () => {
        dialog.close();
        command("cancel");
      };
    } else if (action) command(action, grants.get(button));
  };
  $("#outcome").onclick = event => {
    const approved = event.target.closest("[data-approval-step]");
    if (approved) {
      pane = "decision";
      citation = null;
      move(Number(approved.dataset.approvalStep));
      const facts = $("#inspect .facts");
      if (facts) {
        facts.tabIndex = -1;
        facts.focus({preventScroll:true});
        facts.scrollIntoView({block:"center"});
      }
      return;
    }
    if (event.target.closest("#review-step")) {
      const review = snapshot.run.result?.write_review;
      if (review?.recorded) {
        pane = "decision";
        citation = null;
        move(review.index);
        const evidence = $("#inspect .write-receipt");
        if (evidence) {
          evidence.tabIndex = -1;
          evidence.focus({preventScroll: true});
          evidence.scrollIntoView({block: "nearest"});
        }
      }
      return;
    }
    if (!event.target.closest("#copy")) return;
    const value = snapshot.run.result;
    copyText(value.answer || value.reason);
  };
  if (!replay) $("#new").onclick = () => { app.draft = null; };
  $("#trace").onclick = event => {
    const step = event.target.closest("[data-index]");
    if (step) move(Number(step.dataset.index));
  };
  $(".inspector").onclick = event => {
    const source = Number(event.target.closest("button[data-source-step]")?.dataset.sourceStep);
    if (source > 0 && source < chosen && steps[source - 1]) {
      citation = {source, from: chosen};
      pane = steps[source - 1].observation.text ? "dom" : "ax";
      move(source);
      $("#back-to-caller")?.focus({preventScroll: true});
      return;
    }
    if (citation && event.target.closest("#back-to-caller")) {
      const {source, from} = citation;
      citation = null;
      pane = "context";
      move(from);
      $(`[data-source-step="${source}"]`)?.focus({preventScroll: true});
      return;
    }
    const nextPane = event.target.closest("button[data-pane]")?.dataset.pane;
    const el = event.target.closest("[data-element]");
    if (nextPane) {
      pane = nextPane;
      focus = null;
      frame();
    } else if (el) {
      stopPlayback();
      follow = false;
      focus = Number(el.dataset.element);
      frame();
      $(`[data-element="${focus}"]`)?.focus({preventScroll: true});
    }
  };
  $("#prev").onclick = () => move(chosen - 1);
  $("#next").onclick = () => move(chosen + 1);
  $("#scrubber").oninput = event => move(Number(event.target.value));
  $("#follow").onclick = () => move(total(), true);
  $("#play").onclick = () => {
    if (playback) return stopPlayback();
    if (chosen >= steps.length) move(1);
    follow = false;
    const button = $("#play");
    button.innerHTML = icon("pause", 17);
    button.title = "暂停回放";
    button.setAttribute("aria-label", button.title);
    playback = setInterval(() => {
      if (chosen >= steps.length) return stopPlayback();
      move(chosen + 1, false, true);
      if (chosen === steps.length) stopPlayback();
    }, 1150);
  };
  document.addEventListener("keydown", event => {
    if ($("#modal").open || event.target.matches("input,select,textarea") || event.altKey || event.metaKey) return;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      move(chosen + (event.key === "ArrowLeft" ? -1 : 1));
    }
  }, {signal});
  if (replay) {
    follow = false;
    chosen = steps.length ? 1 : 0;
    draw();
  } else {
    await sync(first);
    listen();
  }
}
