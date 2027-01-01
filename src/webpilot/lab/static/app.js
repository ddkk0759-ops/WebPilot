"use strict";
const world = JSON.parse(document.getElementById("world").textContent);
const app = document.getElementById("app");
const one = (selector) => document.querySelector(selector);
const path = location.pathname;
const query = new URLSearchParams(location.search);
const productOf = (sku) => world.products.find(p => p.sku === sku);
const save = (key, value) => localStorage.setItem(key, JSON.stringify(value));
function load(key, defaultValue) {
  try { return JSON.parse(localStorage.getItem(key)) ?? defaultValue; }
  catch { return defaultValue; }
}
const bag = () => load("bag", []);
const escape = (text) => String(text).replace(/[&<>"']/g, c => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
})[c]);
const count = () => one("#count").textContent = bag().reduce((n, i) => n + i.qty, 0);
const title = (text) => document.title = text + " · 栖野户外";
const delay = (fn) => window.setTimeout(fn, world.delay);
const back = '<a href="/" class="back">← 返回装备商店</a>';
const options = (n, current = 1) => Array.from({length: n}, (_, i) =>
  `<option ${i+1 === current ? "selected" : ""}>${i+1}</option>`).join("");
const successMark = '<span class="success" aria-hidden="true">✓</span>';
function message(text, error = false) {
  const el = one("#notice");
  el.classList.toggle("error", error);
  el.textContent = text;
}

function catalog() {
  title("装备商店");
  app.innerHTML = `<div class="heading"><div><span class="eyebrow">FIELD EQUIPMENT</span>
    <h1>装备商店</h1></div>
    <form id="search" role="search"><input type="search" aria-label="搜索装备" placeholder="搜索商品名或类别" maxlength="50">
      <button>搜索</button></form></div>
    <div class="filters"><div id="categories"></div><span id="summary"></span></div>
    <section id="products" aria-label="商品列表" class="grid"></section>`;
  const categories = ["全部", "背包", "帐篷", "登山杖", "水具", "照明"];
  const render = (category, keyword) => {
    const products = world.products.filter(p =>
      (category === "全部" || p.category === category) &&
      (!keyword || (p.name + p.category).includes(keyword)));
    one("#categories").innerHTML = categories.map(c =>
      `<button aria-pressed="${category === c}">${c}</button>`).join("");
    one("#summary").textContent = `共 ${products.length} 件装备`;
    one("#products").innerHTML = products.map(p => `<article class="card">
      <a class="product" href="/product/${p.sku}" aria-label="${p.name}">
        <figure>${illustration(p)}<span>${p.stock ? "有货" : "售罄"}</span></figure>
        <div class="line"><h3>${p.name}</h3><b>¥${p.price}</b></div>
        <p>${p.description}</p>
      </a></article>`).join("") || '<p>没有找到匹配的商品。</p>';
  };
  const keyword = query.get("q") || "";
  one("#search input").value = keyword;
  render(categories.includes(query.get("category")) ? query.get("category") : "全部", keyword);
  one("#categories").onclick = e => {
    if (e.target.tagName !== "BUTTON" || one("#products").ariaBusy === "true") return;
    const category = e.target.textContent;
    one("#search input").value = "";
    one("#products").ariaBusy = "true";
    one("#products").innerHTML = '<p role="status">正在筛选装备…</p>';
    delay(() => {
      history.replaceState(null, "", "/?category=" + encodeURIComponent(category));
      render(category, "");
      one("#products").ariaBusy = "false";
    });
  };
  one("#search").onsubmit = e => {
    e.preventDefault();
    location.href = "/?q=" + encodeURIComponent(one("#search input").value.trim());
  };
  if (world.dialog && !load("welcome", false)) {
    const dialog = document.createElement("dialog");
    dialog.setAttribute("aria-label", "到店提示");
    dialog.innerHTML = `<span class="eyebrow">WELCOME</span><h2>欢迎来到栖野</h2>
      <p>本周会员优惠已更新，可在会员指南查看。</p><button>知道了</button>`;
    document.body.append(dialog);
    dialog.showModal();
    dialog.querySelector("button").onclick = () => dialog.close();
    dialog.onclose = () => { save("welcome", true); dialog.remove(); };
  }
}

function productPage(p) {
  if (!p) return missing();
  title(p.name);
  app.innerHTML = `${back}<article class="product-view">
    <figure id="picture">${illustration(p)}</figure>
    <div class="details"><span class="eyebrow">${p.category} &nbsp; / &nbsp; ${p.stock ? "现货" : "售罄"}</span>
      <h1>${p.name}</h1><p>${p.description} · 净重 ${p.weight} 克</p><strong>¥${p.price}</strong>
      ${p.swatches.length ? `<fieldset><legend id="color">颜色 · 请选择色样</legend>
        <div class="swatches">${p.swatches.map((name, i) =>
          `<button type="button" class="swatch" aria-label="色样 ${i+1}" aria-pressed="false"
            style="--swatch:${world.colors[name]}"><span>${i+1}</span></button>`
        ).join("")}</div></fieldset>` : ""}
      <label class="quantity">数量 <select aria-label="数量">${options(p.stock)}</select></label>
      <button class="full" id="add" ${p.stock ? "" : "disabled"}>加入购物袋</button>
      <div id="notice" role="status"></div><a href="/bag" id="go" hidden>查看购物袋 →</a>
    </div></article>`;
  let color = "";
  const swatches = [...document.querySelectorAll(".swatch")];
  swatches.forEach((btn, index) => {
    btn.onclick = () => {
      color = p.swatches[index];
      for (const item of swatches) item.ariaPressed = String(item === btn);
      one("#picture").innerHTML = illustration(p, world.colors[color]);
      one("#color").textContent = "颜色 · 已选" + color;
      message("");
    };
  });
  one("#add").onclick = () => {
    if (!color && swatches.length) return message("请先选择一个色样", true);
    const qty = Number(one("select").value);
    const items = bag();
    const item = items.find(i => i.sku === p.sku && i.color === color);
    if (qty + (item?.qty || 0) > p.stock) return message("已超出库存数量", true);
    if (item) item.qty += qty;
    else items.push({sku: p.sku, qty, color});
    save("bag", items);
    count();
    message(`已加入购物袋 · 本次 ${qty} 件`);
    one("#go").hidden = false;
  };
}

let refreshBasket = () => false;
function shoppingBag() {
  title("购物袋");
  const items = bag();
  const shown = JSON.stringify(items);
  const applied = load("coupon", "");
  // Recheck in the handler as well as on a storage event. The other
  // document can change the basket before this tab receives that event.
  const stale = () => {
    if (JSON.stringify(bag()) === shown && load("coupon", "") === applied) return false;
    count();
    shoppingBag();
    if (one("#notice")) message("购物袋已更新，请重新核对商品和金额", true);
    return true;
  };
  refreshBasket = stale;
  const subtotal = items.reduce((v, i) => v + productOf(i.sku).price * i.qty, 0);
  const discount = applied === world.coupon && subtotal >= world.minimum
    ? world.reduction : 0;
  app.innerHTML = `${back}<h1>购物袋</h1>`;
  if (!items.length) {
    app.innerHTML += '<section class="panel">购物袋还是空的。<a href="/">去逛逛</a></section>';
    return;
  }
  app.innerHTML += `<div class="bag-view"><section class="panel">${items.map((i, index) => {
      const p = productOf(i.sku);
      return `<article class="item"><figure>${illustration(p, world.colors[i.color])}</figure>
        <div><h3>${p.name}</h3><p>${escape(i.color || "标准款")} · 单价 ¥${p.price}</p>
        <button class="remove" data-index="${index}">移除</button></div>
        <label>数量 <select data-index="${index}">${options(p.stock, i.qty)}</select></label>
        <b>¥${p.price * i.qty}</b></article>`;
    }).join("")}</section>
    <aside class="panel"><h2>金额明细</h2>
      <form id="discount"><input aria-label="优惠码" placeholder="输入会员优惠码" maxlength="24"
        value="${discount ? world.coupon : ""}"><button>使用</button></form>
      <div id="notice" role="status">${discount ? "已使用 " + world.coupon : ""}</div>
      <div class="line"><span>商品小计</span> <b>¥${subtotal}</b></div>
      <div class="line"><span>会员减免</span> <b>−¥${discount}</b></div>
      <div class="line total"><span>应付金额</span> <strong>¥${subtotal - discount}</strong></div>
    </aside></div>`;
  one("#discount").onsubmit = e => {
    e.preventDefault();
    if (stale()) return;
    const code = one("#discount input").value.trim().toUpperCase();
    if (code !== world.coupon) return message("优惠码无效，请查看会员指南", true);
    if (subtotal < world.minimum) return message("金额未达使用门槛", true);
    save("coupon", code);
    shoppingBag();
  };
  for (const btn of document.querySelectorAll("button.remove")) {
    btn.onclick = () => {
      if (stale()) return;
      items.splice(Number(btn.dataset.index), 1);
      save("bag", items);
      count();
      shoppingBag();
    };
  }
  for (const select of document.querySelectorAll("select")) {
    select.onchange = () => {
      if (stale()) return;
      items[Number(select.dataset.index)].qty = Number(select.value);
      save("bag", items);
      count();
      shoppingBag();
    };
  }
}

function guide() {
  title("会员指南");
  app.innerHTML = `<section class="panel narrow guide"><span class="eyebrow">QIYE / MEMBERS</span>
    <h1>会员指南</h1><p>春季徒步专享 · 本周优惠</p>
    <div class="voucher"><strong>满 ${world.minimum} 元减 ${world.reduction} 元</strong>
      <div>会员优惠码 <b>${world.coupon}</b></div></div>
    <p>在购物袋的优惠码栏填写后点击“使用”。每单仅限使用一次。</p>
    <button id="close">返回商店</button></section>`;
  one("#close").onclick = () => {
    window.close();
    setTimeout(() => location.href = "/", 100);
  };
}

function orders() {
  title("订单查询");
  app.innerHTML = `<section class="panel narrow"><span class="eyebrow">MY ORDERS</span>
    <h1>订单查询</h1><p>请输入订单编号，查看物流信息。</p>
    <form id="lookup"><input aria-label="订单编号" placeholder="例如 QY-0000" maxlength="16" required>
      <button>查询物流</button></form><div id="notice" role="status"></div>
    <div id="result"></div></section>`;
  const input = one("#lookup input");
  const button = one("#lookup button");
  const result = one("#result");
  let generation = 0;
  input.oninput = () => {
    ++generation;
    result.replaceChildren();
    result.ariaBusy = "false";
    button.disabled = false;
    message("");
  };
  one("#lookup").onsubmit = async e => {
    e.preventDefault();
    if (button.disabled) return;
    const ticket = ++generation;
    const number = input.value.trim().toUpperCase();
    button.disabled = true;
    result.replaceChildren();
    result.ariaBusy = "true";
    message("正在查询物流…");
    try {
      await new Promise(resolve => delay(resolve));
      if (ticket !== generation) return;
      if (!/^QY-[0-9]{4}$/.test(number)) return message("未找到该订单，请核对编号", true);
      const response = await fetch("/delivery", {headers: {"X-Order-Number": number}});
      if (!response.ok) throw new Error("lookup");
      const order = await response.json();
      if (ticket !== generation || input.value.trim().toUpperCase() !== number) return;
      if (order.number !== number) return message("未找到该订单，请核对编号", true);
      message("");
      const fields = [["state", "物流状态"], ["date", "预计送达"], ["pickup", "取件码"]];
      const lines = fields.filter(([key]) => order[key]).map(([key, label]) =>
        `<div class="line">${label} <b>${escape(order[key])}</b></div>`);
      result.innerHTML = `<article class="shipment"><h3>物流回执</h3>
        <p>订单编号 ${escape(number)}</p>${lines.join("")}</article>`;
    } catch {
      if (ticket === generation) message("物流查询失败，请重试", true);
    } finally {
      if (ticket === generation) {
        button.disabled = false;
        result.ariaBusy = "false";
      }
    }
  };
}

function events() {
  title("户外活动");
  const activities = [
    {id: "hike", name: "初春徒步", text: "林间小径 · 4 公里", icon: "pack"},
    {id: "stars", name: "山野观星", text: "星空讲解 · 90 分钟", icon: "tent"},
    {id: "camp", name: "露营入门", text: "营地搭建 · 2 小时", icon: "lamp"}
  ];
  app.innerHTML = `<div class="heading"><div><span class="eyebrow">MEET OUTSIDE</span>
    <h1>户外活动</h1></div></div><section class="grid">
    ${activities.map(item => `<article class="card">
      <a class="product" href="/events/${item.id}" aria-label="${item.name}">
      <figure>${illustration({sku:"pine", icon:item.icon})}</figure>
      <h3>${item.name}</h3><p>${item.text}</p></a></article>`).join("")}</section>`;
}

function book(id) {
  const name = {stars:"山野观星", hike:"初春徒步", camp:"露营入门"}[id];
  if (!name) return missing();
  title(name);
  const existing = load("booking", null);
  if (existing && existing.id === id) {
    app.innerHTML = `<section class="panel narrow receipt">${successMark}<h1>模拟预约成功</h1>
      <h2>${name}</h2>
      <div class="line">已确认场次 <b>${escape(existing.slot)}</b></div>
      <div class="line">预约人数 <b>${escape(existing.qty)} 人</b></div>
      <p>本次预约仅在模拟站点内有效。</p>${back}</section>`;
    return;
  }
  app.innerHTML = `<section class="panel narrow"><span class="eyebrow">EVENTS / RESERVATION</span>
    <h1>${name}</h1><p>选择一个可用场次，每人最多预约 3 个名额。</p>
    <fieldset><legend>场次</legend><div id="slots"></div></fieldset>
    <label class="quantity">预约人数 <select aria-label="预约人数">${options(3)}</select></label>
    <button class="full" id="reserve">确认模拟预约</button>
    <div id="notice" role="alert"></div></section>`;
  let chosen = "";
  const renderSlots = () => {
    const time = id === "stars" ? "19:00" : "09:00";
    one("#slots").innerHTML = ["周五","周六","周日"].map((d, i) => {
      const full = i === 0 || (i === 1 && id === "stars" && load("soldOut", false));
      return `<button aria-pressed="false" ${full ? "disabled" : ""}>${d} ${time}${full ? " 已满" : ""}</button>`;
    }).join("");
    for (const btn of document.querySelectorAll("#slots button")) {
      btn.onclick = () => {
        chosen = btn.textContent;
        for (const other of document.querySelectorAll("#slots button")) {
          other.ariaPressed = String(other === btn);
        }
        message("");
      };
    }
  };
  renderSlots();
  one("#reserve").onclick = () => {
    if (!chosen) return message("请先选择场次", true);
    one("#reserve").disabled = true;
    one("#slots").ariaBusy = "true";
    one("#slots").inert = true;
    one("select").disabled = true;
    message("正在核对剩余名额…");
    delay(() => {
      if (id === "stars" && chosen.startsWith("周六")) {
        save("soldOut", true);
        chosen = "";
        renderSlots();
        one("#slots").ariaBusy = "false";
        one("#slots").inert = false;
        one("#reserve").disabled = false;
        one("select").disabled = false;
        return message("周六场次刚刚满员，请重新选择其他场次", true);
      }
      save("booking", {id, slot:chosen, qty:Number(one("select").value)});
      location.reload();
    });
  };
}

function missing() {
  title("未找到");
  app.innerHTML = `<section class="panel"><h1>未找到页面</h1>${back}</section>`;
}
count();
function syncBasket() {
  if (!refreshBasket()) count();
}
window.addEventListener("pageshow", syncBasket);
window.addEventListener("storage", syncBasket);
if (path === "/") catalog();
else if (path === "/bag") shoppingBag();
else if (path === "/orders") orders();
else if (path === "/guide") guide();
else if (path === "/events") events();
else if (path.startsWith("/events/")) book(path.split("/")[2]);
else if (path.startsWith("/product/")) productPage(productOf(path.split("/")[2]));
else missing();
