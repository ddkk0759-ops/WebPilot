// This page runs the actual field reader, with no model or network calls.
(() => {
  "use strict";
  const collect = /* COLLECT */ null;
  const readField = /* FIELD */ null;
  const schedule = /* SCHEDULE */ null;
  const {entity, other, key, field, alternate, sibling, value, neighbor} = schedule;
  const station = {column: key, value: entity};
  const get = selector => document.querySelector(selector);
  const board = get("table");
  const defaultTip = get("#intro-tip").textContent;
  const moves = Array.from(document.querySelectorAll("[data-scene]"));
  const scene = () => moves.find(b => b.dataset.scene === location.hash.slice(1))?.dataset.scene || "original";
  let proposal = neighbor;
  let direction = "";
  const selectors = Array.from(document.querySelectorAll("[data-direction]"));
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
    repeat: "表里有两个西门。选一个方向，看看应该核对哪一行。",
    update: "第一次读到 " + value + "，复核时西门的末班车改成了 " + neighbor + "。"
  };
  function showTable(state, after) {
    const swap = state === "swap", columns = state === "columns";
    const labels = columns ? [field, key, sibling] : [key, state === "repeat" ? "方向" : sibling, field];
    const west = swap || (state === "update" && after) ? neighbor : value;
    const rows = [
      {[key]: entity, [field]: west, [sibling]: alternate, "方向": "去程"},
      {[key]: state === "repeat" ? entity : other, [field]: swap ? value : neighbor, [sibling]: alternate, "方向": "返程"}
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
        cell.classList.toggle("sought", row[key] === entity && label === field &&
          (!direction || row["方向"] === direction));
        cell.classList.toggle("selected", row[label] === proposal);
        tr.append(cell);
      }
      return tr;
    }));
  }
  const sample = query => typeof Element.prototype.checkVisibility === "function"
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
    if (state !== "repeat") direction = "";
    const subject = entity + direction;
    const where = direction ? [station, {column: "方向", value: direction}] : station;
    const query = {name: field, where, clarifiers: ["方向"]};
    get("#clarify").hidden = state !== "repeat";
    get("#single-report").hidden = state === "repeat";
    get("#multi-report").hidden = state !== "repeat";
    get("#intro-tip").textContent = state === "repeat" ?
      "同一站名有两个时间。试着切换去程和返程，看同一个答案什么时候成立。" : defaultTip;
    for (const b of selectors) b.setAttribute("aria-pressed", String(b.dataset.direction === direction));
    get("#options").textContent = "--verify-field 末班车 --where '站点=西门'" +
      (direction ? " --where '方向=" + direction + "'" : "");
    get("#check-name").textContent = direction ? "核对站点、方向和列名" : "核对站点和列名";
    for (const button of moves) button.setAttribute("aria-pressed", String(button.dataset.scene === state));
    for (const button of choices) button.setAttribute("aria-pressed", String(button.textContent === proposal));
    get("#change").textContent = direction ? "现在只核对「" + subject + "」这一行的末班车时间。" : scenes[state];
    showTable(state, false);
    const rect = board.getBoundingClientRect();
    if (center && (rect.top < 0 || rect.bottom > innerHeight)) board.scrollIntoView({block: "center"});
    const initial = sample(query);
    if (state === "update") showTable(state, true);
    const fresh = sample(query);
    const hit = board.innerText.includes(proposal);
    const quick = get("#text-result");
    quick.textContent = hit ? "找到" : "未找到";
    quick.className = hit ? "ok" : "no";
    if (fresh.status === "incompatible") {
      verdict("unknown", "浏览器不支持可见性检查", "请用新版浏览器打开，或继续阅读下方的实验记录。");
    } else if (fresh.status === "ambiguous") {
      const ask = initial.suggest?.name === "方向" &&
        JSON.stringify(initial) === JSON.stringify(fresh);
      verdict("unknown", "两个站点都叫西门", ask ?
        "方向能区分这两行。你要查去程还是返程？" :
        "需要更多条件。请让两行完整显示后再核对。", !ask);
    } else if (initial.status !== "found" || fresh.status !== "found") {
      verdict("unknown", "暂时看不清这张表", "请让表头、站名和两个时间完整显示后再试。", true);
    } else if (JSON.stringify(initial) !== JSON.stringify(fresh)) {
      verdict("unknown", "两次读到的时间不同", "同一格从 " + initial.value + " 变为 " + fresh.value + "。这次先不确认回答。");
    } else if (fresh.value === proposal) {
      verdict("ok", subject + "末班车是 " + proposal, "两次都读到同一个值。位置是含表头的第 " + fresh.row + " 行、第 " + fresh.column + " 列。");
    } else if (hit) {
      const owner = !direction ? "南门" : direction === "去程" ? "西门返程" : "西门去程";
      verdict("no", proposal + " 属于" + owner, subject + "的末班车是 " + fresh.value + "。");
    } else {
      verdict("no", "没有 " + proposal + " 这趟车", subject + "的末班车是 " + fresh.value + "，与选中的时间不一致。");
    }
  }
  for (const button of moves) {
    button.onclick = () => {
      if (button.dataset.scene === scene()) show(true);
      else location.hash = button.dataset.scene;
    };
  }
  for (const b of selectors) {
    b.onclick = () => {
      direction = b.dataset.direction;
      show(true);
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
