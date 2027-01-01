(() => {
  "use strict";

  const $ = id => document.getElementById(id);
  const { pages, scores, systems } = JSON.parse($("records").textContent);
  const buttons = (field, fn) => document.querySelectorAll("[data-" + field + "]")
    .forEach(button => fn(button, button.dataset[field]));
  const number = n => n.toLocaleString("zh-CN");
  const make = (tag, text, className) => {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const mode = {
    live: "从空历史开始，看模型能否直接读对。以下是全部 24 道留出题的结果，顺序为原版 → 新版。",
    neighbor: "先由脚本提交配对行的错值，再由模型纠正。以下 24 题单独计分，脚本不消耗模型调用。原版 → 新版。",
  };
  const labels = {
    verified: "核验通过", verification_failed: "与所问字段不符", unverified: "证据不足",
    stale: "找不到该控件", loop: "重复动作已拦截", invalid_decision: "格式无效",
    stopped: "主动停止", ok: "已执行", blocked: "操作受限", model_timeout: "模型超时",
    context_limit: "上下文超限", precondition: "条件未满足", token_limit: "用量超限",
  };

  let pageIndex = 0, side = 0, start = "live";
  const retried = pages.flatMap(page => page.tasks).find(t =>
    t.neighbor[1].pass && t.neighbor[1].steps[0]?.code === "verification_failed");
  function metrics() {
    const [a, b] = scores.map(group => group[start]);
    $("explain").textContent = mode[start];
    if (retried && start === "live") {
      const link = make("a", "看一次错答与重试 →");
      link.href = "#neighbor/" + retried.id;
      $("explain").append(" ", link);
    }
    const blocks = [
      ["首次决策答对", r => r.first_model_correct, " / " + a.questions],
      ["最终答对", r => r.success, " / " + a.questions],
      ["两题都答对的表", r => r.both_on_page, " / " + pages.length],
      ["模型调用", r => r.requests, " 次"],
      ["总 Token", r => r.input + r.output, ""],
    ].map(([title, value, unit]) => {
      const item = make("div", "");
      const line = make("dd", "");
      line.append(make("span", number(value(a))), make("span", " → ", "arrow"),
        make("strong", number(value(b))), make("small", unit));
      item.append(make("dt", title), line);
      return item;
    });
    $("metrics").replaceChildren(...blocks);
    $("more-metrics").textContent = "这一组的原版与新版分别提出 " + a.clicks + " 和 " +
      b.clicks + " 次点击，使用 " + a.images + " 和 " + b.images + " 张截图，核验器误接受 " +
      a.false_accept + " 和 " + b.false_accept + " 次。";
  }

  function stepText(step) {
    if (step.tool === "finish") return "回答「" + step.value + "」";
    if (step.tool === "click") return "尝试点击 " + step.target + " 号";
    return ({inspect: "查看截图", wait: "等待更新", back: "返回", stop: "停止",
      scroll: "滚动页面"})[step.tool] || step.tool || "未产生有效动作";
  }

  function trace(record, index) {
    const card = make("section", "", "trace");
    const caption = index === 0 ? "原版" : "新版";
    const verdict = record.pass ? "答对" : record.status === "unverified" ? "未核验" :
      record.status === "timeout" ? "超时" : "未通过";
    const top = make("div", "", "trace-title");
    top.append(make("h3", caption), make("b", verdict, record.pass ? "pass" : "fail"));
    const steps = make("ol", "");
    record.steps.forEach((step, i) => {
      const item = make("li", "");
      const result = step.extra && step.code === "verification_failed" ?
        "含标准值，还有多余内容" : labels[step.code] || step.code;
      item.append(make("span", String(i + 1), "order"), make("span", stepText(step), "action"),
        make("span", result, step.code === "verified" ? "ok" : "outcome"));
      steps.append(item);
    });
    if (!record.steps.length) steps.append(make("li", "没有已完成的模型决策"));
    const note = number(record.calls) + " 次调用　" + number(record.tokens) +
      " Token　" + number(record.images) + " 张图";
    card.append(top, steps, make("p", note, "cost"));
    return card;
  }

  function tables(page, task) {
    const grids = page.groups.map(group => {
      const table = make("table", "");
      const title = page.title + (group.caption ? " · " + group.caption : "");
      table.createCaption().textContent = title;
      const row = table.createTHead().insertRow();
      page.headers.forEach((label, column) => {
        const th = make("th", label, column === page.column ? "active" : "");
        th.scope = "col";
        row.append(th);
      });
      const body = table.createTBody();
      group.rows.forEach(values => {
        const tr = body.insertRow();
        const key = values[page.key];
        const kind = key === task.name ? "picked" : key === page.tasks[1 - side].name ? "other" : "";
        values.forEach((value, column) => {
          const node = make(column === page.key ? "th" : "td", value);
          if (column === page.key) node.scope = "row";
          if (column === page.column || column === page.key) node.className = kind;
          tr.append(node);
        });
      });
      const scroller = make("div", "", "scroll");
      scroller.tabIndex = 0;
      scroller.setAttribute("role", "region");
      scroller.setAttribute("aria-label", title + "，可以左右滚动");
      scroller.append(table);
      return scroller;
    });
    $("tables").replaceChildren(...grids);
    centerColumn();
  }

  function centerColumn() {
    if (!$("original").open) return;
    document.querySelectorAll(".scroll").forEach(area => {
      const th = area.querySelector(".active");
      area.scrollLeft = th.offsetLeft + (th.offsetWidth - area.clientWidth) / 2;
    });
  }

  function compareTexts(texts, annotations) {
    return texts.map((text, i) => {
      const section = make("section", "", "part");
      const title = i === 0 ? "原版" : "新版";
      const body = make("pre", "");
      const other = new Set(texts[1 - i].split("\n"));
      text.split("\n").forEach((line, j) => {
        if (j) body.append("\n");
        body.append(other.has(line) ? line : make("mark", line));
      });
      section.append(make("h3", title + annotations[i]), body);
      return section;
    });
  }

  function showInputs() {
    if (!$("inputs").open) return;
    const trials = pages[pageIndex].tasks[side][start];
    $("contexts").replaceChildren(...compareTexts(trials.map(t => t.context),
      trials.map(t => t.withImage ? " · 文字和截图" : " · 仅文字")));
  }

  function render() {
    const key = location.hash.slice(1);
    pageIndex = 0;
    side = 0;
    start = "live";
    pages.forEach((page, i) => page.tasks.forEach((task, j) => {
      for (const candidate of Object.keys(mode)) {
        if (key === candidate + "/" + task.id) {
          pageIndex = i;
          side = j;
          start = candidate;
        }
      }
    }));
    const page = pages[pageIndex], task = page.tasks[side];
    $("sheet").selectedIndex = pageIndex;
    buttons("side", (button, n) => {
      button.textContent = page.tasks[Number(n)].name;
      button.setAttribute("aria-pressed", String(Number(n) === side));
    });
    buttons("start", (button, name) => button.setAttribute("aria-pressed", String(name === start)));
    metrics();
    $("goal").textContent = task.goal;
    $("answer").textContent = task.answer;
    const [block, row, column] = task.position;
    $("location").textContent = page.headers[page.key] + "「" + task.name + "」 · " +
      page.headers[page.column] + " · " + (page.groups.length > 1 ? "第 " + block + " 张表 " : "") +
      "第 " + row + " 行第 " + column + " 列（含表头）";
    $("injected").hidden = start === "live";
    $("injected").textContent = "模型出场前，两版都先收到「" + task.wrong +
      "」的拒绝反馈。这是脚本给出的错行值，不计入下方的模型决策。";
    $("traces").replaceChildren(...task[start].map(trace));
    tables(page, task);
    showInputs();
    $("update").textContent = task.goal + " 标准答案 " + task.answer + "。" +
      [...document.querySelectorAll(".trace-title")].map(n => n.innerText.replace(/\s+/g, "")).join("，");
  }

  function go(index, which, condition) {
    const page = pages[(index + pages.length) % pages.length];
    location.hash = condition + "/" + page.tasks[which].id;
  }

  pages.forEach((page, i) => {
    const order = (i + 1).toString().padStart(2, "0");
    $("sheet").add(new Option(order + " · " + page.title, i));
  });
  $("sheet").onchange = e => go(e.target.selectedIndex, side, start);
  $("previous").onclick = () => go(pageIndex - 1, side, start);
  $("next").onclick = () => go(pageIndex + 1, side, start);
  buttons("side", (b, n) => { b.onclick = () => go(pageIndex, Number(n), start); });
  buttons("start", (b, name) => { b.onclick = () => go(pageIndex, side, name); });
  $("original").addEventListener("toggle", centerColumn);
  $("inputs").addEventListener("toggle", showInputs);
  $("instructions").replaceChildren(...compareTexts(systems, ["", ""]));
  window.addEventListener("hashchange", render);
  render();
})();
