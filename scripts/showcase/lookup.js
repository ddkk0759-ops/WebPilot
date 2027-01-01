(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const {pages, scores, totals} = JSON.parse($("records").textContent);
  const keys = Object.keys(pages);
  const groups = {holdout: "原留出组", development: "原开发组"};
  const fmt = n => n.toLocaleString("en-US");
  const first = "workshop/3/1/full";
  let page, side, mode;
  function make(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (className) item.className = className;
    return item;
  }
  function route(raw) {
    const [topic, count, n, action, ...rest] = raw.split("/");
    const key = topic + "/" + count;
    if (!keys.includes(key) || !/^[0-3]$/.test(n) || rest.length ||
        !(action === "full" || action === "absent" ||
          (/^drop[0-3]$/.test(action) && Number(action[4]) < Number(count)))) {
      return route(first);
    }
    return [pages[key], Number(n), action];
  }
  function navigate(key, next, kind) {
    const hash = "#" + key + "/" + next + "/" + kind;
    if (location.hash !== hash) location.hash = hash;
  }
  for (const [key, title] of Object.entries(groups)) {
    const group = make("optgroup");
    group.label = title;
    for (const sheet of Object.values(pages).filter(p => p.split === key)) {
      const count = Object.keys(sheet.cases[0].filters).length;
      const option = make("option", sheet.title + " · " + count + " 个条件");
      option.value = sheet.key;
      group.append(option);
    }
    $("page").append(group);
  }

  // A query can be shared by two source questions after deleting a key. Resolve
  // the exact archived filter set rather than synthesizing an answer.
  function recordFor(query) {
    const pairs = Object.entries(query.filters);
    const kind = mode === "full" ? "exact" : mode === "absent" ? "absent" : "missing";
    const wanted = pairs.filter((_, i) => mode !== "drop" + i);
    if (kind === "absent") wanted[0] = [wanted[0][0], wanted[0][1] + "之外"];
    const examples = page.records.filter(r => r.field === query.field && r.kind === kind &&
      Object.keys(r.filters).length === wanted.length &&
      wanted.every(([name, value]) => r.filters[name] === value));
    if (examples.length !== 1) throw new Error("查询记录无法唯一定位");
    return examples[0];
  }

  function controls(q, record) {
    $("page").value = page.key;
    $("target").textContent = "查「" + q.field + "」";
    const buttons = Object.entries(q.filters).map(([label, value], i) => {
      const checked = mode !== "drop" + i;
      const actual = record.filters[label] || value;
      const button = make("button");
      button.setAttribute("aria-pressed", String(checked));
      button.setAttribute("aria-label", (checked ? "去掉" : "恢复") + label + "等于" + actual);
      button.dataset.filter = String(i);
      if (actual !== value) button.className = "invalid";
      const icon = make("i", checked ? "✓" : "");
      icon.setAttribute("aria-hidden", "true");
      button.append(make("span", label), icon, make("strong", actual));
      button.onclick = () => navigate(page.key, side, checked ? "drop" + i : "full");
      return button;
    });
    const focus = document.activeElement.dataset.filter;
    $("filters").replaceChildren(...buttons);
    if (focus !== undefined) buttons[Number(focus)]?.focus({preventScroll: true});
    $("absent").setAttribute("aria-pressed", String(mode === "absent"));
    $("absent").textContent = mode === "absent" ? "取消不存在的值" : "试一个不存在的值";
    const swap = page.cases[side ^ 1];
    const different = Object.keys(q.filters).find(k => swap.filters[k] !== q.filters[k]);
    $("swap-row").textContent = "换成" + swap.filters[different];
    $("swap-column").textContent = "改查" + page.cases[side ^ 2].field;
  }

  function verdict(q, record) {
    $("result").dataset.kind = record.kind;
    $("state").textContent = {exact: "两次核对一致", missing: "还需补充条件", absent: "没有对应行"}[record.kind];
    $("count").textContent = record.matches + " 行符合";
    $("proof").textContent = "查表记录 " + record.number + " / 432";
    $("answer").textContent = record.answer || "暂不作答";
    if (record.kind === "exact") {
      $("reason").textContent = "第 " + record.position[0] + " 行 · 第 " + record.position[1] + " 列，含表头";
    } else if (record.kind === "missing") {
      $("reason").textContent = record.hint ? "程序会追问「" + record.hint + "」的值。" :
        "程序不会提示列名。需要主动输入另一项“列名=值”。";
    } else {
      $("reason").textContent = "第一项故意换成了表里没有的值。";
    }
    $("table-title").textContent = page.title;
    $("goal").textContent = q.goal;
  }

  function grid(q, record) {
    const full = record.kind === "exact";
    const firstAnswer = q.original.answers[0];
    const hits = [];
    if (full && firstAnswer && firstAnswer !== record.answer) {
      page.rows.forEach((row, r) => row.forEach((v, c) => {
        if (v === firstAnswer) hits.push([r, c]);
      }));
    }
    const [badRow, badColumn] = hits.length === 1 ? hits[0] : [-1, -1];
    const conflict = badRow < 0 ? [] : page.headers.filter((label, c) =>
      Object.hasOwn(record.filters, label) && record.filters[label] !== page.rows[badRow][c]);
    const head = make("tr");
    ["行", ...page.headers].forEach(label => {
      const th = make("th", label, label === q.field ? "wanted" : "");
      th.scope = "col";
      head.append(th);
    });
    const rows = page.rows.map((values, r) => {
      const matches = Object.entries(record.filters).every(([label, value]) =>
        values[page.headers.indexOf(label)] === value);
      const row = make("tr", undefined, matches ? "match" : "");
      const number = make("th", r + 2);
      number.scope = "row";
      row.append(number);
      values.forEach((v, c) => {
        const cell = make("td", v);
        if (record.position?.[0] === r + 2 && record.position[1] === c + 1) cell.className = "hit";
        if (r === badRow && c === badColumn) cell.className = "miss";
        if (r === badRow && conflict.includes(page.headers[c])) cell.className = "diff";
        row.append(cell);
      });
      return row;
    });
    const grid = $("grid");
    grid.querySelector("thead").replaceChildren(head);
    grid.querySelector("tbody").replaceChildren(...rows);
    revealColumn();
    const legend = $("legend");
    legend.replaceChildren(make("span", "符合条件的行"));
    if (full) legend.append(make("span", "核验通过", "correct"));
    if (badRow >= 0) legend.append(make("span", "原版首答及冲突项", "wrong"));
    let note;
    if (full && badRow >= 0) {
      const args = conflict.map(label => label + "是" + page.rows[badRow][page.headers.indexOf(label)]);
      if (badColumn !== page.headers.indexOf(q.field)) args.push("列名是" + page.headers[badColumn]);
      note = "原版首答 " + firstAnswer + " 在第 " + (badRow + 2) + " 行，那里" + args.join("，") + "。";
    } else if (full) {
      note = firstAnswer === record.answer ? "原版第一次就找对了。往下看，给它额外提示是否划算？" :
        "原版首轮没有给出可在表内唯一定位的正确答案。下方保留逐次记录。";
    } else if (record.kind === "missing") {
      const missing = Object.keys(q.filters).find(k => !Object.hasOwn(record.filters, k));
      note = "实测脚本补上「" + missing + "=" + record.reply + "」后，核对得到 " + record.after + "。";
      note += record.reply === q.filters[missing] ? "点回这一项可还原完整查询。" : "脚本选了另一行，点回这一项可还原当前题目。";
    } else {
      note = "没有行能同时符合所有条件。程序不会退回相近的名称或省掉条件。";
    }
    $("explain").textContent = note;
  }

  function revealColumn() {
    const grid = $("grid"), wanted = grid.querySelector(".wanted");
    if (!wanted) return;
    $("scroll-note").hidden = grid.scrollWidth <= grid.clientWidth;
    grid.scrollLeft = Math.max(0, wanted.offsetLeft - grid.querySelector("th").offsetLeft - grid.clientWidth / 3);
  }

  function trials(q) {
    const panels = [["原版", q.original], ["增加整行提示", q.paired]].map(([name, run]) => {
      const panel = make("section");
      const line = make("div", undefined, "line");
      line.append(make("h3", name), make("span", run.passed ? "通过" : "未通过", run.passed ? "good" : "bad"));
      panel.append(line, make("strong", run.answers.map(a => a || "未给答案").join(" → ")),
        make("p", run.calls + " 次调用 · " + fmt(run.tokens) + " Token"));
      return panel;
    });
    $("attempts").replaceChildren(...panels);
    const delta = q.paired.tokens - q.original.tokens;
    $("cost").textContent = (delta ? "本题" + (delta > 0 ? "多用 " : "少用 ") + fmt(Math.abs(delta)) + " Token。" :
      "本题两版用量相同。") + "这里比较完整问题的两版模型调用。上方改变条件只切换 V10 的查表记录。";
    const row = page.rows.find(values => Object.entries(q.filters).every(([label, value]) =>
      values[page.headers.indexOf(label)] === value));
    $("pairs").replaceChildren(...page.headers.map((label, at) => {
      const pair = make("div", undefined, q.field === label ? "wanted" : "");
      pair.append(make("dt", label), make("dd", row[at]));
      return pair;
    }));
    const {original: a, paired: b, higher} = scores[page.split];
    $("group").textContent = "V9 · " + groups[page.split].slice(1) + "的 12 张表";
    $("group-text").textContent = "每张各问四题，全对的表从 " + a.complete_pages + " 张增至 " +
      b.complete_pages + " 张。通过 " + a.passed + " → " + b.passed + " 题，共调用模型 " +
      a.calls + " → " + b.calls + " 次。总用量 " + fmt(a.tokens) + " → " + fmt(b.tokens) +
      " Token，其中 " + higher + " 题开销增加。";
    $("totals").textContent = "复用两组已知表格。条件齐全的 " + totals.exact + " 次都找对了位置和值。" +
      totals.missing + " 次缺条件、" + totals.absent + " 次无匹配，均先停下。" + totals.suggested +
      " 次能提示列名，其余 " + totals.manual + " 次由脚本主动补全条件。";
  }

  function exportTable(q, record) {
    const name = "webpilot-" + page.key.replace("/", "-") + ".csv";
    $("csv").download = name;
    $("csv").href = "data:text/csv;charset=utf-8," + encodeURIComponent("\ufeff" + page.csv);
    const args = Object.entries(record.filters).map(([k, v]) => "--where '" + k + "=" + v + "'");
    $("command").textContent = [".venv/bin/webpilot table --csv", name, "--field '" + q.field + "'",
      ...args, record.kind === "missing" ? "--ask" : "--json"].join(" ");
    $("source").textContent = "模型记录 " + q.id + "　·　查表记录 observations.json 第 " + record.number + " 项";
    $("copied").textContent = "";
  }

  function render() {
    [page, side, mode] = route(location.hash.slice(1));
    const q = page.cases[side];
    const current = recordFor(q);
    controls(q, current);
    verdict(q, current);
    grid(q, current);
    trials(q);
    exportTable(q, current);
  }
  $("page").onchange = e => navigate(e.target.value, 0, "full");
  $("next").onclick = () => navigate(keys[(keys.indexOf(page.key) + 1) % keys.length], 0, "full");
  $("absent").onclick = () => navigate(page.key, side, mode === "absent" ? "full" : "absent");
  $("restore").onclick = () => navigate(page.key, side, "full");
  $("swap-row").onclick = () => navigate(page.key, side ^ 1, "full");
  $("swap-column").onclick = () => navigate(page.key, side ^ 2, "full");
  $("copy").onclick = async () => {
    const line = $("command").textContent;
    try {
      await navigator.clipboard.writeText(line);
      if (line === $("command").textContent) $("copied").textContent = "已复制";
    } catch {
      if (line !== $("command").textContent) return;
      const range = document.createRange();
      range.selectNodeContents($("command"));
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      $("copied").textContent = "已选中，请手动复制";
    }
  };
  addEventListener("hashchange", render);
  if (location.protocol === "https:") {
    const path = "https://github.com/ddkk0759-ops/WebPilot/tree/main/reports/";
    for (const [id, group, title] of [["group-text","multikey-v9","模型对照与轨迹"], ["totals","table-v10","查表记录与脚本"]]) {
      const link = make("a", title + " ↗");
      link.href = path + group;
      $(id).after(link);
    }
  }
  render();
  new ResizeObserver(revealColumn).observe($("grid"));
})();
