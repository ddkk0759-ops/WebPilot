// This page runs the actual field reader, with no model or network calls.
(() => {
  "use strict";
  const collect = /* COLLECT */ null;
  const readField = /* FIELD */ null;
  const schedule = /* SCHEDULE */ null;
  const {entity, other, key, field, alternate, sibling, value, neighbor} = schedule;
  const query = {name: field, where: {column: key, value: entity}};
  const get = selector => document.querySelector(selector);
  const board = get("table");
  const moves = Array.from(document.querySelectorAll("[data-scene]"));
  const scene = () => moves.find(b => b.dataset.scene === location.hash.slice(1))?.dataset.scene || "original";
  let proposal = neighbor;
  const choices = [neighbor, value, "23:30"].map(time => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = time;
    button.onclick = () => {
      proposal = time;
      show(true);
    };
    get(".choices").append(button);
    return button;
  });
  const scenes = {
    original: "蓝框标出了西门这一行的末班车时间。",
    swap: "两个站的末班车时间互换，表里出现的时间没有变。",
    columns: "站点移到了第二列，西门移到了最后一行。列名仍然有效。",
    repeat: "表里有两个西门，单凭站名找不到唯一的一行。",
    update: "第一次读到 " + value + "，复核时西门的末班车改成了 " + neighbor + "。"
  };
  function showTable(state, after) {
    const swap = state === "swap", columns = state === "columns";
    const labels = columns ? [field, key, sibling] : [key, sibling, field];
    const west = swap || (state === "update" && after) ? neighbor : value;
    const rows = [
      {[key]: entity, [field]: west, [sibling]: alternate},
      {[key]: state === "repeat" ? entity : other, [field]: swap ? value : neighbor, [sibling]: alternate}
    ];
    if (columns) rows.reverse();
    const head = document.createElement("tr");
    for (const label of labels) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = label;
      head.append(th);
    }
    board.tHead.replaceChildren(head);
    board.tBodies[0].replaceChildren(...rows.map(row => {
      const tr = document.createElement("tr");
      for (const label of labels) {
        const cell = document.createElement(label === key ? "th" : "td");
        if (label === key) cell.scope = "row";
        cell.textContent = row[label];
        cell.classList.toggle("sought", row[key] === entity && label === field);
        cell.classList.toggle("selected", row[label] === proposal);
        tr.append(cell);
      }
      return tr;
    }));
  }
  const sample = () => typeof Element.prototype.checkVisibility === "function"
    ? collect({assignRefs: false, maxElements: 0, query, readField}).field
    : {status: "incompatible"};
  function verdict(kind, title, why, reposition = false) {
    const outcome = get("#field-result");
    outcome.textContent = {ok: "通过", no: "拒绝", unknown: "未核验"}[kind];
    outcome.className = kind;
    get("#verdict").className = kind;
    get("#verdict h3").textContent = title;
    get("#verdict p").textContent = why;
    get("#refocus").hidden = !reposition;
  }
  function show(center = false) {
    const state = scene();
    for (const button of moves) button.setAttribute("aria-pressed", String(button.dataset.scene === state));
    for (const button of choices) button.setAttribute("aria-pressed", String(button.textContent === proposal));
    get("#change").textContent = scenes[state];
    showTable(state, false);
    const rect = board.getBoundingClientRect();
    if (center && (rect.top < 0 || rect.bottom > innerHeight)) board.scrollIntoView({block: "center"});
    const initial = sample();
    if (state === "update") showTable(state, true);
    const fresh = sample();
    const hit = board.innerText.includes(proposal);
    const quick = get("#text-result");
    quick.textContent = hit ? "找到" : "未找到";
    quick.className = hit ? "ok" : "no";
    if (fresh.status === "incompatible") {
      verdict("unknown", "浏览器不支持可见性检查", "请用新版浏览器打开，或继续阅读下方的实验记录。");
    } else if (fresh.status === "ambiguous") {
      verdict("unknown", "两个站点都叫西门", "需要更多条件来区分这两行。即使碰巧选对一个时间，也不能确认。");
    } else if (initial.status !== "found" || fresh.status !== "found") {
      verdict("unknown", "暂时看不清这张表", "请让表头、站名和两个时间完整显示后再试。", true);
    } else if (JSON.stringify(initial) !== JSON.stringify(fresh)) {
      verdict("unknown", "两次读到的时间不同", "同一格从 " + initial.value + " 变为 " + fresh.value + "。这次先不确认回答。");
    } else if (fresh.value === proposal) {
      verdict("ok", "西门末班车是 " + proposal, "两次都读到同一个值。位置是含表头的第 " + fresh.row + " 行、第 " + fresh.column + " 列。");
    } else if (hit) {
      verdict("no", proposal + " 属于南门", "西门的末班车是 " + fresh.value + "。");
    } else {
      verdict("no", "没有 " + proposal + " 这趟车", "西门这一行的末班车是 " + fresh.value + "，与选中的时间不一致。");
    }
  }
  for (const button of moves) {
    button.onclick = () => {
      if (button.dataset.scene === scene()) show(true);
      else location.hash = button.dataset.scene;
    };
  }
  get("#refocus").onclick = () => show(true);
  addEventListener("hashchange", () => show(true));
  let next;
  addEventListener("resize", () => {
    cancelAnimationFrame(next);
    next = requestAnimationFrame(() => show());
  });
  // Small landscape windows can initially show only the question and controls.
  // Recheck once the table enters view, without moving the visitor's scroll position.
  addEventListener("scroll", () => {
    if (get("#refocus").hidden) return;
    const rect = board.getBoundingClientRect();
    if (rect.top >= 0 && rect.bottom <= innerHeight) show();
  }, {passive: true});
  show();
})();
