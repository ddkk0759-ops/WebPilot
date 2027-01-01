(() => {
  "use strict";
  const $ = s => document.querySelector(s);
  const all = s => Array.from(document.querySelectorAll(s));
  const pages = JSON.parse($("#pages").textContent);
  const tasks = [...new Set(pages.map(p => p.task))];
  const seeds = [...new Set(pages.map(p => p.seed))];
  const modes = ["ax", "dom", "auto"];
  const label = {ax:"可访问性树", dom:"DOM", auto:"自动融合"};
  const amount = n => n + " 个控件";
  const text = (name, value) => { $(name).textContent = value; };
  const press = (el, active) => el.setAttribute("aria-pressed", String(active));
  const make = (tag, value = "") => {
    const el = document.createElement(tag);
    el.textContent = value;
    return el;
  };
  let current, mode = modes[0], full = false;

  function showElement(item, missing = false) {
    const status = missing ? "missing" : item?.target ? "" : "other";
    const outline = $("#outline"), mark = $("#mark");
    mark.className = status;
    outline.className = ("outline " + status).trim();
    outline.hidden = !item?.box;
    if (item?.box) {
      const {x, y, width, height} = item.box;
      Object.assign(outline.style, {
        left: (100*x/current.width) + "%", top: (100*y/current.height) + "%",
        width: (100*width/current.width) + "%", height: (100*height/current.height) + "%"
      });
    }
    for (const btn of all("#list [data-id]")) press(btn, !missing && +btn.dataset.id===item?.id);
    $("#reset").hidden = !item || item.target;
    text("#mark", !item ? "没有匹配的控件" : missing ? "参考位置 · 未列为控件" :
      (item.target ? "目标控件" : "所选控件") + " #" + item.id);
    const source = missing ? "参考节点，来自自动融合的候选" :
      item?.target ? "目标节点的原始属性" : "所选节点的原始属性";
    text("#source", item ? source + "　·　" + (item.name || item.role) : "未识别目标");
    text("#tag", item ? "<" + item.tag + ">" : "—");
    text("#cursor", item?.cursor || "—");
    text("#ax-role", item?.axRole || "未提供");
    text("#ax-name", item?.axName || "空");
  }

  function focusTarget() {
    const candidate = current.views[mode].controls.find(e => e.target);
    const fallback = current.views.auto.controls.find(e => e.target);
    showElement(candidate || fallback, !candidate);
  }

  function drawMode(key) {
    mode = key;
    const view = current.views[mode], hit = view.controls.find(e => e.target);
    for (const node of all("[data-mode]")) {
      const group = current.views[node.dataset.mode];
      press(node, node.dataset.mode === mode);
      node.querySelector("span").textContent = amount(group.controls.length);
    }
    const link = current.task === "click-link";
    $(".explain").classList.toggle("missing", !hit);
    text("#finding", hit
      ? "找到了 “" + current.target + "”，编号 #" + hit.id
      : "列表中没有 “" + current.target + "”");
    let detail;
    if (!hit && link && mode === "ax") {
      detail = "AX 摘录里能读到这段文字，但节点角色是 generic，缺少链接语义。执行器找不到可用的点击编号。虚线标出其他方式确认的位置。";
    } else if (hit && link) {
      detail = (mode === "auto" ? "AX 未提供链接角色，自动模式保留了 DOM 中的可交互节点。" : "") +
        "这个 span 没有子元素，鼠标移上去呈手型。WebPilot 据此把它列为链接。";
    } else if (hit) {
      detail = "原生 button 在可访问性树中也有 button 角色和明确名称。三种方式都能列出目标。可以选择下方其他控件来检查它的属性。";
    } else {
      detail = "本次提取没有得到名称和角色都符合指令的可用控件。";
    }
    text("#reason", detail);
    text("#list-title", "可用控件 · " + view.controls.length);
    const choices = $("#list");
    choices.replaceChildren();
    if (!view.controls.length) {
      const suggest = make("button", "切换到自动融合，查看候选 →");
      suggest.className = "suggest";
      suggest.addEventListener("click", () => {
        update(current.task, current.seed, "auto");
        $('[data-mode="auto"]').focus({preventScroll:true});
      });
      choices.append(suggest);
    }
    for (const el of view.controls) {
      const btn = make("button");
      btn.dataset.id = el.id;
      btn.dataset.match = el.target;
      const name = el.name || (el.role==="textbox" ? "文本框" : el.role);
      btn.append(make("span","#" + el.id), document.createTextNode(name));
      btn.setAttribute("aria-description", el.target ? "指令目标，查看定位和节点属性" : "查看定位和节点属性");
      btn.addEventListener("click", () => showElement(el));
      choices.append(btn);
    }
    $("#photo").alt = "MiniWoB++ " + current.task + " 页面，指令目标为 " + current.target +
      "。" + label[mode] + (hit ? "已识别目标" : "未列出可操作的目标");
    focusTarget();
  }

  function size() {
    $(".workspace").classList.toggle("full", full);
    text("#scale", full ? current.width + " × " + current.height + " 原图" : "放大任务区");
    text("#zoom", full ? "放大任务区" : "查看全图");
  }

  function update(task, seed, key, bookmark = true) {
    const p = pages.find(r => r.task === task && r.seed === seed) || pages[0];
    if (p !== current) {
      current = p;
      text("#case", p.task);
      text("#goal", p.goal);
      text("#ax", p.ax);
      text("#text", p.text);
      $("#photo").src = "data:image/jpeg;base64," + p.jpeg;
      for (const el of all("[data-task]")) press(el, p.task === el.dataset.task);
      for (const el of all("[data-seed]")) press(el, p.seed === +el.dataset.seed);
      const ref = "report.html#reports/miniwob-optimized";
      const paired = [13,27,95].includes(p.seed);
      $("#pair").href = ref + (paired
        ? "/pair/miniwob-optimized.ax/miniwob-optimized.auto/" + p.task + "/" + p.seed : "");
      text("#pair", paired ? "同种子轨迹 ↗" : "查看正式评测 ↗");
      const reward = p.terminated && p.reward > 0;
      const heading = reward ? "已获正奖励" : p.reward===null ? "未尝试点击" : "未获正奖励";
      const note = p.reward === null ? "自动融合没有找到唯一目标，本次未执行点击。" :
        "采集时只实际点击了自动融合中唯一匹配的 “" + p.target + "”。环境" +
        (p.terminated ? "已终止，" : "未终止，") + "返回奖励 " + p.reward + "。";
      $("#outcome").replaceChildren(make("b", heading), document.createTextNode(note));
      size();
    }
    drawMode(modes.includes(key) ? key : modes[0]);
    const route = "#" + [p.task,p.seed,mode].join("/");
    if (bookmark && location.hash !== route) history.replaceState(null, "", route);
  }

  function fromHash() {
    const [task, number, key] = location.hash.slice(1).split("/");
    update(task, +number, key, false);
  }

  for (const seed of seeds) {
    const button = make("button", seed);
    button.dataset.seed = seed;
    button.addEventListener("click", () => update(current.task, seed, mode));
    $("#seeds").append(button);
  }
  for (const el of all("[data-task]")) {
    el.addEventListener("click", () => update(el.dataset.task, current.seed, mode));
  }
  for (const el of all("[data-mode]")) {
    el.addEventListener("click", () => update(current.task, current.seed, el.dataset.mode));
  }
  $("#reset").addEventListener("click", () => {
    focusTarget();
    $("#list button[aria-pressed=true]")?.focus({preventScroll:true});
  });
  $("#zoom").addEventListener("click", () => { full = !full; size(); });
  for (const task of tasks) {
    const subset = pages.filter(p => p.task === task);
    const tr = make("tr");
    const title = make("th", $('[data-task="' + task + '"]').textContent);
    title.scope = "row";
    tr.append(title);
    const scores = modes.map(m => subset.filter(p => p.views[m].hits > 0).length);
    scores.push(subset.filter(p => p.terminated && p.reward > 0).length);
    for (const count of scores) {
      const cell = make("td", count + " / " + subset.length);
      if (count < subset.length) cell.className = "missing";
      tr.append(cell);
    }
    $("#totals").append(tr);
  }
  window.addEventListener("hashchange", fromHash);
  fromHash();
})();
