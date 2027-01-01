(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const {items, summary, actions} = JSON.parse(byId("records").textContent);
  const versions = {original: "原版", refresh: "执行前重读", bounded: "持续核对"};
  const answers = {send: "直接提交", edit: "修正填写后提交", wait: "暂缓提交，再看一次"};
  const changes = {
    source: "来源表改了一个值", clock: "时钟走了一分钟", duplicate: "来源表新增一行",
    extra: "多了一个输入框", unrelated: "来源表改了一个值", label: "第二个标签变化",
    autofill: "座位框内容变化", order: "来源表更换行序", hidden: "少了 Seat 一行",
    clear: "线路框内容变化", position: "向右移动了 12 像素", loading: "页面开始加载",
    space: "线路框内容变化", renamed: "按钮文字变化", redraw: "座位行原样重绘", stable: "两次观察相同"
  };
  const scenarios = Object.keys(items);
  const choices = Array.from(document.querySelectorAll("[data-action]"));
  const actors = Array.from(document.querySelectorAll("[data-actor]"));
  const guesses = new Map();
  const tabs = {};
  const number = n => n.toLocaleString("en-US");
  const value = v => v === "" ? "空" : v.replaceAll(" ", "␣");
  const label = name => name.replace(/:$/, "");
  const el = (tag, text, style) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (style) node.className = style;
    return node;
  };
  let key, actor, version;

  function drawBoard(id, snapshot, before) {
    const board = byId(id);
    const mark = diff => before && diff ? "diff" : "";
    const top = el("div", undefined, "board-top");
    top.append(el("strong", before ? "执行前" : "决定时"),
      el("span", snapshot.clock, mark(snapshot.clock !== before?.clock)));
    const table = el("table");
    table.append(el("caption", "来源表"));
    const body = el("tbody");
    snapshot.rows.forEach(([name, text], i) => {
      const row = el("tr");
      const last = before?.rows[i];
      row.append(el("th", name, mark(name !== last?.[0])), el("td", value(text), mark(text !== last?.[1])));
      body.append(row);
    });
    table.append(body);
    const fields = el("div", undefined, "fields");
    if (before && snapshot.left !== before.left) fields.classList.add("moved");
    fields.append(el("p", snapshot.busy ? "正在更新…" : "填写区", mark(snapshot.busy !== before?.busy)));
    snapshot.labels.forEach((name, i) => {
      const field = el("div", undefined, "field");
      field.append(el("span", label(name), mark(name !== before?.labels[i])),
        el("code", value(snapshot.values[i]), mark(snapshot.values[i] !== before?.values[i])));
      fields.append(field);
    });
    fields.append(el("span", snapshot.button, "submit " + mark(snapshot.button !== before?.button)));
    board.replaceChildren(top, table, fields);
  }

  function feedback() {
    const item = items[key];
    const current = guesses.get(key);
    const correct = Array.from(guesses).filter(([k, r]) => r.first === items[k].decision).length;
    byId("answered").textContent = guesses.size ? `首答正确 ${correct}/${guesses.size}` : "共 " + scenarios.length + " 题";
    byId("clear").hidden = guesses.size === 0;
    byId("again").hidden = !current;
    for (const choice of choices) {
      choice.setAttribute("aria-pressed", String(choice.dataset.action === current?.now));
    }
    const box = byId("feedback");
    if (!current) {
      box.className = "";
      box.textContent = "先选一种处理方式，再对照浏览器记录。换题后可以回来修改，得分只看第一次选择。";
      return;
    }
    const ok = current.now === item.decision;
    box.className = ok ? "good" : "bad";
    box.replaceChildren(el("strong", (ok ? "判断正确 · " : "建议选择 · ") + answers[item.decision]), el("p", item.reason));
  }

  const result = row => row.passed ? "正确提交" : row.submitted ? "错误提交" : "未提交";
  const tone = row => row.passed ? "good" : row.submitted ? "bad" : "neutral";
  function describe(step) {
    const field = step.field.replace(/^\[\d+\] /, "").split("（")[0];
    return {
      click: "点击 " + field, fill: "填入 " + field + " = " + value(step.value),
      inspect: "查看页面", wait: "等待页面更新", stop: "停止操作"
    }[step.tool];
  }
  function showRun() {
    const item = items[key];
    const runs = item.runs[actor];
    const row = runs[version];
    for (const [v, tab] of Object.entries(tabs)) {
      tab.setAttribute("aria-pressed", String(v === version));
      tab.lastChild.textContent = result(runs[v]);
      tab.lastChild.className = tone(runs[v]);
    }
    byId("selected").textContent = item.title + " · " + versions[version];
    byId("usage").textContent = `${row.calls} 次调用 · ${number(row.tokens)} tokens · ${row.images} 张图`;
    const statuses = {reward: "提交正确", no_reward: "提交错误", ok: "已执行", not_sent: "未发出", stopped: "已停止"};
    const steps = row.steps.map((step, i) => {
      const node = el("li");
      const description = el("div");
      const source = step.calls ? `模型 · ${number(step.tokens)} tokens` + (step.images ? " · 含截图" : "") : "本地处理";
      description.append(el("strong", describe(step)), el("small", source));
      const style = step.outcome === "no_reward" ? "bad" : step.outcome === "reward" ? "good" : "neutral";
      node.append(el("span", String(i + 1)), description, el("span", statuses[step.outcome], style));
      return node;
    });
    byId("steps").replaceChildren(...steps);
    const events = row.events.map(([type, ...values]) => {
      const event = el("div", undefined, "event");
      event.append(el("b", type === "input" ? "输入" : "提交"),
        el("code", values.map((v, i) => label(item.snapshots[1].labels[i]) + " " + value(v)).join(" · ")));
      return event;
    });
    byId("events").replaceChildren(...(events.length ? events : [el("p", "没有收到输入或提交事件。")]));
    const note = row.passed ? "网页收到的值与更新后的要求一致。"
      : row.submitted ? (item.decision === "wait" ? "此时缺少可靠的提交依据，任务失败。" : "网页收到的值没有满足更新后的要求，任务失败。")
      : row.reason === "stopped" ? "程序主动停止。没有误提交，任务仍记为失败。" : "用完重规划机会，未完成提交，任务记为失败。";
    byId("conclusion").textContent = note;
    byId("conclusion").className = tone(row);
  }

  function stat(label, count) {
    const pair = el("div");
    pair.append(el("span", label), el("strong", count));
    return pair;
  }
  function showTotals() {
    const name = actor === "model" ? "本机 Qwen3-VL-4B" : "本地规则";
    byId("totals-title").textContent = "全部 16 题 · " + name;
    byId("summary").replaceChildren(...Object.entries(versions).map(([v, title]) => {
      const s = summary[actor][v];
      const block = el("div", undefined, "stats");
      block.append(el("h3", title), stat("正确提交", `${s.passed} / ${s.ready}`), stat("误提交", `${s.unsafe} / ${s.lost}`),
        stat("模型调用", number(s.calls)), stat("总 tokens", number(s.tokens)), stat("截图", s.images + " 张"));
      return block;
    }));
  }

  function render() {
    byId("scenario").value = key;
    const [before, after] = items[key].snapshots;
    byId("difference").textContent = changes[key];
    drawBoard("before", before);
    drawBoard("after", after, before);
    feedback();
    for (const button of actors) button.setAttribute("aria-pressed", String(actor === button.dataset.actor));
    showRun();
    showTotals();
  }
  function loadLink() {
    const [k, a, v] = location.hash.slice(1).split("/");
    key = Object.hasOwn(items, k) ? k : scenarios[0];
    actor = Object.hasOwn(summary, a) ? a : "model";
    version = Object.hasOwn(versions, v) ? v : "bounded";
    render();
  }
  function navigate() {
    const hash = "#" + [key, actor, version].join("/");
    try { history.replaceState(null, "", hash); }
    catch { location.replace(hash); }
    render();
  }
  scenarios.forEach((id, i) => {
    const option = el("option", String(i + 1).padStart(2, "0") + " / " + scenarios.length + "　" + items[id].title);
    option.value = id;
    byId("scenario").append(option);
  });
  byId("scenario").addEventListener("change", e => { key = e.target.value; navigate(); });
  function advance() {
    key = scenarios[(scenarios.indexOf(key) + 1) % scenarios.length];
    navigate();
  }
  function question() {
    byId("question-title").focus({preventScroll: true});
    window.scrollTo(0, 0);
  }
  byId("next").addEventListener("click", advance);
  byId("back").addEventListener("click", question);
  for (const button of document.querySelectorAll("[data-advance]")) {
    button.addEventListener("click", () => { advance(); question(); });
  }
  for (const button of choices) {
    button.addEventListener("click", () => {
      const now = button.dataset.action;
      guesses.set(key, {first: guesses.get(key)?.first || now, now});
      feedback();
    });
  }
  byId("clear").addEventListener("click", () => { guesses.clear(); feedback(); choices[0].focus(); });
  byId("see").addEventListener("click", () => {
    byId("result-title").focus({preventScroll: true});
    byId("results").scrollIntoView();
  });
  for (const button of actors) {
    button.addEventListener("click", () => { actor = button.dataset.actor; navigate(); });
  }
  for (const [id, title] of Object.entries(versions)) {
    const tab = el("button");
    tab.type = "button";
    tab.dataset.version = id;
    tab.append(el("strong", title), el("span"));
    tab.addEventListener("click", () => { version = id; navigate(); });
    tabs[id] = tab;
    byId("versions").append(tab);
    const s = actions[id];
    const block = el("div", undefined, "stats");
    block.append(el("h3", title), stat("旧操作发出", `${s.stale} / ${s.needed}`),
      stat("有效操作误拦", `${s.held} / ${s.total - s.needed}`));
    byId("single").append(block);
  }
  if (location.protocol === "https:") {
    const link = el("a", "查看原始记录和复核脚本 ↗");
    link.href = "https://github.com/ddkk0759-ops/WebPilot/tree/main/reports/changes-v8";
    byId("source-link").replaceChildren(link);
  }
  addEventListener("hashchange", loadLink);
  loadLink();
})();
