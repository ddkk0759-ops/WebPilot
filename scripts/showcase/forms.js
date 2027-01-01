(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const data = JSON.parse($("records").textContent);
  const items = Object.values(data).flatMap(part => part.items);
  const modeButtons = [...document.querySelectorAll("[data-mode]")];
  const groupButtons = [...document.querySelectorAll("[data-group]")];
  const first = "dev/202/2";
  const versions = {original:"原版", labels:"只认标签", paired:"逐项核对"};
  const groups = {case:"本题", dev:"开发组", holdout:"留出组"};
  const fmt = n => n.toLocaleString("zh-CN");
  const create = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const button = (label, action) => {
    const el = create("button", label);
    el.type = "button";
    el.addEventListener("click", action);
    return el;
  };
  let item, version, index, selected, timer, content, checked;
  let group = "case";
  const origin = () => item.key.split("/")[0];
  const interactive = () => version === "practice";
  const run = () => item.runs[version];
  const goal = () => item.labels.map(label => item.rows.find(r => r[0] === label)[1]);
  const match = values => goal().filter((value, i) => value === values[i]).length;
  const total = () => item.labels.length;
  const position = step => item.targets.indexOf(step.id);
  const result = trial => trial.passed ? "奖励 1" : trial.reward === 0 ? "奖励 0" : "未完成";
  const reading = step => step.code === "gym_action" ? "未执行" :
    step.code === "precondition" || step.code === "loop" ? "已拦截" : "";
  const updateURL = () => {
    const state = item.key + "/" + version + (interactive() ? "" : "/" + (index + 1));
    const url = "#" + state;
    if (location.hash !== url) {
      try { history.replaceState(null, "", url); }
      catch { location.replace(url); }
    }
  };
  const explain = (title, text, tone = "") => {
    $("explanation").className = tone;
    $("explanation").replaceChildren(create("strong", title), create("span", text));
  };
  const modeInfo = () => {
    for (const el of modeButtons) {
      const key = el.dataset.mode;
      el.hidden = key !== "practice" && !item.runs[key];
      el.setAttribute("aria-pressed", key === version);
    }
    $("sample").value = item.key;
    $("phase").textContent = groups[origin()] + " · " + (total() === 1 ? "单框" : "双框");
    $("ask").textContent = total() === 1 ?
      "找出 " + item.labels[0] + " 对应的值，填进文本框后提交。" :
      "根据两个输入框旁的标签查表，填写后提交。";
    $("goal").textContent = item.goal;
    const leadCase = item.key === first && version === "labels";
    const revised = item.key === first && version === "paired";
    $("headline").textContent = interactive() ? "你能按标签填对吗？" :
      revised ? "同一张表，这次为什么填对了？" :
      leadCase ? "填对两格后，为什么还会失败？" : "从表格到表单，模型做了几步？";
    $("lead").textContent = interactive() ? "按表格原文填写，注意拼写、大小写和空格。" :
      revised ? "第 2 步两项都与原文匹配，模型在第 3 步直接提交。切到「只认标签」查看改写发生在哪一步。" :
      leadCase ? "第 2 步已填对两项。对照两个版本，看第 4 步发生了什么。" :
      "选择任一步，查看模型执行动作后表单里的值。";
    $("walk").hidden = $("replayed").hidden = interactive();
    $("help").hidden = $("practice-actions").hidden = !interactive();
    $("caption").textContent = interactive() ?
      "本地练习 · 按复现页面的原文核对。切换题目或查看方式会清空本次填写。" :
      "Qwen3-VL-4B · 真实模型记录，按原动作重放表单。高亮与逐格对错说明由本页添加。";
  };
  function source() {
    const body = $("source").tBodies[0];
    body.replaceChildren();
    for (const [key, value] of item.rows) {
      const row = body.insertRow();
      const label = create("th", key);
      label.scope = "row";
      row.append(label);
      const cell = row.insertCell();
      if (interactive()) {
        const pick = button(value, () => {
          content[selected] = value;
          inputs()[selected].value = value;
          const next = content.indexOf("");
          selectField(next >= 0 ? next : selected);
          practiceChanged();
          if (next < 0) $("verify").focus({preventScroll:true});
        });
        pick.setAttribute("aria-label", key + "，填入 " + value);
        cell.append(pick);
      } else cell.textContent = value;
    }
  }
  const inputs = () => [...$("boxes").querySelectorAll("input")];
  function renderFields() {
    $("boxes").replaceChildren();
    item.labels.forEach((label, i) => {
      const field = create("label", undefined, "field");
      const heading = create("span", label);
      heading.append(create("small", "#" + item.targets[i]));
      field.append(heading);
      if (interactive()) {
        const entry = create("input");
        entry.autocomplete = "off";
        entry.spellcheck = false;
        entry.maxLength = 100;
        entry.placeholder = "输入原文或点选表格";
        entry.setAttribute("aria-label", label);
        entry.addEventListener("focus", () => {
          selectField(i);
          if (!checked) practiceChanged();
        });
        entry.addEventListener("input", () => {
          content[i] = entry.value;
          practiceChanged();
        });
        entry.addEventListener("keydown", e => {
          if (e.key === "Enter" && !e.isComposing) {
            if (i < total() - 1) inputs()[i+1].focus();
            else $("verify").click();
          }
        });
        field.append(entry);
      } else field.append(create("span", "", "value"));
      field.append(create("span", "", "validation"));
      $("boxes").append(field);
    });
  }
  function showValues(values, mark, highlight = -1) {
    const target = goal();
    [...$("boxes").children].forEach((field,i) => {
      const value = values[i];
      const correct = value === target[i];
      const valid = mark && correct;
      const bad = mark && !correct && (interactive() || value !== "");
      field.classList.toggle("good", valid);
      field.classList.toggle("bad", bad);
      field.classList.toggle("active", i === highlight);
      const label = field.querySelector(".validation");
      label.textContent = valid ? "✓ 与原文一致" : bad ? "× 与原文不符" : "";
      if (interactive()) field.querySelector("input").setAttribute("aria-invalid", String(bad));
      if (!interactive()) {
        const output = field.querySelector(".value");
        output.textContent = value || "未填";
        output.classList.toggle("empty", !value);
      }
    });
    $("matched").textContent = mark ? match(values) + "/" + total() + " 项匹配" :
      values.filter(v => v).length + "/" + total() + " 项已填";
    [...$("source").tBodies[0].rows].forEach((row, i) => {
      const [name, text] = item.rows[i];
      const wanted = highlight >= 0 && mark && name === item.labels[highlight];
      row.classList.toggle("wanted", wanted);
      row.classList.toggle("other", !interactive() && highlight >= 0 &&
        text === values[highlight] && text !== target[highlight]);
    });
  }
  function selectField(i) {
    selected = i;
    showValues(content, checked, selected);
  }
  function practiceChanged() {
    checked = false;
    showValues(content, false, selected);
    const complete = content.every(v => v);
    explain(complete ? "填写完成" : "当前选择 " + item.labels[selected],
      complete ? "点「核对填写」查看结果，还可以回到任意一格修改。" :
      "按对应的行名查值。选中表格中的值会把它放进当前输入框。");
  }
  $("verify").onclick = () => {
    checked = true;
    const bad = goal().findIndex((v,i) => v !== content[i]);
    selectField(bad < 0 ? selected : bad);
    explain(bad < 0 ? "全部匹配" : "再看 " + item.labels[bad] + " 这一行",
      bad < 0 ? "每项都和来源表格一致。可以换一道题，或查看模型怎样操作。" :
      "有一项或多项和表格原文不同。请核对标签和拼写，再试一次。", bad < 0 ? "ok" : "warn");
  };
  $("reset").onclick = () => {
    content = item.labels.map(() => "");
    inputs().forEach(input => { input.value = ""; });
    selected = 0;
    practiceChanged();
    inputs()[0].focus({preventScroll:true});
  };

  function stop() {
    clearInterval(timer);
    timer = null;
    $("play").textContent = "从头播放";
  }
  function renderSteps() {
    const list = $("steps");
    list.replaceChildren();
    run().steps.forEach((step, i) => {
      const label = item.labels[position(step)];
      const text = step.tool === "click" ? "提交表单" :
        (label || (/^\d+$/.test(step.element) ? "控件 #" + step.element : step.element) ||
          "未记录目标") + " ← " + step.value;
      const node = button(undefined, () => selectStep(i));
      const info = create("span");
      info.append(create("strong", text));
      const status = reading(step) || (step.code === "reward" ? "通过" :
        step.code === "no_reward" ? "未通过" : "");
      info.append(create("small", (status ? status + " · " : "") + fmt(step.tokens) + " Token"));
      node.append(create("span", i+1, "number"), info);
      node.className = reading(step) || step.code === "no_reward" ? "invalid" : "";
      const li = create("li");
      li.append(node);
      list.append(li);
    });
  }
  function selectStep(i, automatic = false) {
    if (!automatic) stop();
    const steps = run().steps;
    index = Math.max(0, Math.min(Number.isInteger(i) ? i : 0, steps.length - 1));
    const step = steps[index];
    const field = position(step);
    const values = step.before.slice();
    const active = step.tool === "fill" && step.code === "ok" && field !== -1;
    if (active) values[field] = step.value;
    const overwritten = active && match(step.before) > match(values);
    showValues(values, true, active ? field : -1);
    $("progress").textContent = "第 " + (index+1) + " / " + steps.length + " 步";
    $("prev").disabled = index === 0;
    $("next").disabled = index === steps.length - 1;
    [...$("steps").querySelectorAll("button")].forEach((b,n) => {
      if (n === index) b.setAttribute("aria-current", "step");
      else b.removeAttribute("aria-current");
    });
    const last = index === steps.length - 1;
    const ended = step.code === "reward" || step.code === "no_reward";
    const state = $("replayed");
    state.textContent = ended ? "已经提交 · " + result(run()) : last ? "已停止" : "尚未提交";
    state.className = ended ? (run().passed ? "ok" : "warn") : "";
    if (overwritten) {
      const other = item.rows.find(row => row[1] === step.value);
      explain("覆盖了正确的填写结果", item.labels[field] + " 从 " + step.before[field] +
        " 改成了 " + step.value + "。" + (other ? "这个值属于 " + other[0] + "。" : ""), "warn");
    } else if (ended) {
      explain(run().passed ? "环境确认通过" : "环境给出 0 分",
        run().passed ? "提交后收到正奖励。按相同种子重放这些动作也通过了。" :
        "提交时仍有内容与原文不符。回到前几步，查看哪个值被改写。", run().passed ? "ok" : "warn");
    } else if (reading(step)) {
      const target = step.element === "Submit" ? "提交按钮不能填入文字。" :
        step.code === "gym_action" && field < 0 ? "目标不在可填写的文本框里。" : "";
      explain("动作未执行", target + "输入框保持原值。", "warn");
    } else if (active && values[field] === step.before[field]) {
      explain("重复填写", item.labels[field] + " 已经填过同一个值。这一步没有改变表单。");
    } else if (active && values[field] !== goal()[field]) {
      explain("值和标签不匹配", "检查 " + item.labels[field] + " 对应的那一行。", "warn");
    } else if (match(values) === total()) {
      explain("现在可以提交", "所有值都与原文一致。继续看模型下一步怎样做。", "ok");
    } else {
      explain("按标签查到原文", "当前已匹配 " + match(values) + " 项，还需要核对剩下的输入框。");
    }
    if (last) stop();
    updateURL();
  }
  $("prev").onclick = () => selectStep(index-1);
  $("next").onclick = () => selectStep(index+1);
  $("play").onclick = () => {
    if (timer) { stop(); return; }
    selectStep(0);
    if (run().steps.length < 2) return;
    $("play").textContent = "暂停播放";
    timer = setInterval(() => selectStep(index+1, true), 1900);
  };
  document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); });
  function showLogs() {
    const list = $("logs");
    list.replaceChildren();
    for (const [name, log] of Object.entries(item.runs)) {
      const col = create("div");
      col.append(create("h3", versions[name] + " · " + result(log)));
      const steps = create("ol");
      for (const step of log.steps) {
        const entry = create("li");
        const target = step.element || (step.tool === "fill" ? "未记录框号" : "");
        entry.append(create("code", [step.tool, target, step.value].filter(Boolean).join(" ")),
          create("small", step.code + " · " + fmt(step.tokens) + " Token" + (step.image ? " · 含图" : "")));
        steps.append(entry);
      }
      col.append(steps);
      list.append(col);
    }
  }
  function stats(scope) {
    group = scope;
    groupButtons.forEach(el => el.setAttribute("aria-pressed", el.dataset.group === group));
    const single = group === "case";
    $("results").textContent = single ? "同一题的模型记录" : groups[group] + " · 两种任务合计";
    const main = $("stats");
    main.replaceChildren();
    const detail = single ? item.runs : data[group].scores;
    for (const name of Object.keys(detail)) {
      const s = single ? detail[name] : detail[name].all;
      const block = create("div", undefined, "stat");
      const title = create("h3", versions[name]);
      title.append(create("strong", single ? result(s) : s.passed + "/" + s.total + " 通过",
        single ? (s.passed ? "pass" : "fail") : ""));
      block.append(title, create("div", fmt(s.tokens) + " Token", "usage"),
        create("span", s.calls + " 次调用 · " + s.images + " 次图像输入"));
      if (!single) {
        const a = detail[name]["read-table"], b = detail[name]["read-table-2"];
        block.append(create("small", "单框 " + a.passed + "/" + a.total + "　双框 " + b.passed + "/" + b.total));
        block.append(create("small", "以最少步数通过 " + s.direct + " 次"));
      }
      main.append(block);
    }
    $("scope").textContent = single ? "每个版本单独统计。图像输入按发给模型的图片计数。" :
      group === "dev" ? "6 个调试用种子，每个种子各做一次单框、双框。三种设置分别统计。" :
      "固定代码后换用 18 个新种子。每种设置 36 次，包含失败任务。";
  }
  function openItem(record, mode, stepNumber) {
    stop();
    item = record;
    version = mode === "practice" || (mode === "labels" && item.runs.labels) ? mode : "paired";
    index = 0;
    selected = 0;
    checked = false;
    content = item.labels.map(() => "");
    modeInfo();
    source();
    renderFields();
    if (interactive()) { practiceChanged(); updateURL(); }
    else {
      renderSteps();
      const start = item.key === first && version === "labels" ? 4 : run().steps.length;
      selectStep((stepNumber || start) - 1);
    }
    stats(group);
    showLogs();
  }
  function navigate() {
    const m = /^#(dev|holdout)\/(\d+)\/([12])(?:\/(labels|paired|practice)(?:\/(\d+))?)?$/.exec(location.hash);
    const record = m && items.find(it => it.key === m.slice(1,4).join("/"));
    if (record) openItem(record, m[4] || (record.key === first ? "labels" : "paired"), Number(m[5]));
    else openItem(items.find(it => it.key === first), "labels");
  }
  for (const [name, batch] of Object.entries(data)) {
    const opts = create("optgroup");
    opts.label = groups[name];
    for (const it of batch.items) {
      const opt = create("option", groups[name] + " · " + it.seed + (it.labels.length === 2 ? " 双框" : " 单框"));
      opt.value = it.key;
      opts.append(opt);
    }
    $("sample").append(opts);
  }
  modeButtons.forEach(el => { el.onclick = () => {
    if (el.dataset.mode !== version) openItem(item, el.dataset.mode);
  }; });
  groupButtons.forEach(el => { el.onclick = () => stats(el.dataset.group); });
  $("show-answer").onclick = () => openItem(item, "paired");
  $("sample").onchange = e => openItem(items.find(it => it.key === e.target.value), version);
  $("next-sample").onclick = () => openItem(items[(items.indexOf(item)+1)%items.length], version);
  window.addEventListener("hashchange", navigate);
  if (location.protocol === "https:") {
    const sourceLink = create("a", "逐次记录与复查方法 ↗");
    sourceLink.href = "https://github.com/ddkk0759-ops/WebPilot/tree/main/reports/forms-v7";
    $("origin").replaceChildren(sourceLink);
  }
  navigate();
})();
