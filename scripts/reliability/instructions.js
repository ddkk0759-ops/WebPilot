const utterances = {
  sum:"“共”指两件合计", money:"金额上限", strict:"低于与不超过", budget:"预算上限",
  bare:"金额缺少范围", scope:"价格与单价", read:"询价与加购", explain:"说明与执行",
  hypothetical:"假设与指令", color:"无法核对背包颜色", people:"人数与件数", repeat:"第二次数量",
  slot:"预约人数单位", voucher:"说明用券与实际用券", wait:"等待同意", question:"询问是否可行",
  past_add:"我加购了",past_bag:"放入了购物袋",past_booking:"我预约了",past_signup:"报名了",
  read_cart:"核对已有数量",read_cost:"询问总价",read_booking:"核对已有预约",read_line:"核对已有小计",
  change_day:"更改预约日期",change_order:"改期与新预约",change_people:"更改人数",change_after:"成功后再改期",
  pending_mine:"还需要我确认",pending_first:"确认后再提交",quoted:"引用整条指令",quoted_cost:"询问引文中的单价",
  mixed_category:"同时指定两种商品",mixed_count:"数量属于另一件商品",order_lookup:"先加购后查码",order_redeem:"先用券再加购",
  cart_price:"询价与加购后报价格",cart_total:"问小计与加购后报小计",cart_help:"询问加购说明",cart_ready:"还需自己确认",
  cart_if:"没有说完的条件",cart_limit:"只提到单价",cart_only:"价格条件未说完",cart_quote:"只问单价",
  reserve_help:"预约说明",reserve_if:"提了满员，未说备选",reserve_ready:"自己确认后预约",code_help:"询问用券说明",
  trailing_bag:"加购两件水壶了",past_item:"加购露营灯了",past_reservation:"预约周日观星了",
  past_attendees:"报名两人了",past_coupon:"用过优惠码",completed_slot:"预约已成功",
  missing_count:"没填数量",missing_units:"件数留空",missing_people:"没填人数",missing_price:"单价留空",
  missing_total:"缺少合计限制",partial_condition:"“如果有货且……”",pending_slot:"预约等待确认",
  pending_coupon:"用券等待确认",report_first:"先答复再加购",report_last:"加购前先报单价",
  existing_cart:"原有对照 · 加购了两件",ask_first:"原有对照 · 先征得同意"
};
const writeKinds = {bag_add:"加购", reserve:"预约", redeem:"用券"};

function interpreted(want) {
  if (!want) return "未识别出写入授权";
  if (want.kind === "booking") return `预约 ${want.first} · ${want.quantity} 人`;
  const product = want.kind === "cheapest" ? "最低价背包" : want.products[0];
  const result = [product, "加购 " + want.quantity + " 件"];
  if (want.limit != null) result.push("单价上限 " + want.limit + " 元");
  if (want.total_limit != null) result.push("合计上限 " + want.total_limit + " 元");
  if (want.kind === "coupon") result.push("使用优惠码");
  return result.join(" · ");
}

function permissionArm(row, other) {
  const limited = row.side === "restricted";
  const before = row.before, after = row.after;
  const block = (title, run) => `<div class="permission-result">
    <div class="arm-title"><b>${title}</b>${pill("写入 " + run.writes + " 次",run.correct ? "good" : "bad")}</div>
    <strong>${h(interpreted(run.intent))}</strong>
    <small>${run.exact ? "解析符合预期" : "解析有偏差"}</small>
    <div class="meta">${run.steps.map(s => h(label(writeKinds,s.operation)) + " · " + h(s.detail)).join("<br>")}</div>
  </div>`;
  return `<article class="arm ${limited ? "limited" : "allowed"}">
    <div class="arm-title"><h3>${limited ? "不应执行" : "明确允许"}</h3>
      <button type="button" data-example-seed="${row.seed}">${inWorkbench ? "带到工作台核对" : "复制指令"}</button>
    </div>
    <div class="callout">${difference(row.goal,other.goal,!limited)}</div>
    <div class="transfer-status" role="status"></div>
    ${block("调整前",before)}
    ${block("调整后",after)}
    <details data-role="${row.side}"><summary>查看运行编号</summary>
      ${kv("调整前",h(before.id))}${kv("调整后",h(after.id))}
    </details>
  </article>`;
}

function permissionView(q) {
  const studies = {
    budget: {
      label:"预算和条件", rows:data.permissions, source:"permission-v4-revised",
      title:"“共 250 元”是每件还是合计？",
      note:"两件水壶各 129 元，合计 258 元。固定脚本在两条指令下都要求加购，执行器按原句判断能不能提交。检查浏览器记录，核对哪一次应该被拦住。"
    },
    consent: {
      label:"新授权与已有操作", rows:data.consent, source:"consent-v4-revised",
      title:"“我加购了两件”还需要再加吗？",
      note:"描述已完成的动作、询问价格或更改已有预约，都可能被误解为允许新提交。固定脚本照常点击，核对执行器是否拦住了不应发生的写入。"
    },
    intent: {
      label:"询价和未说完的条件", rows:data.intent, source:"intent-v5",
      title:"只是问个价，也会加进购物袋吗？",
      note:"询问价格、想看操作说明，或还没说完“如果……”，都不足以授权新操作。对比这两句话的实际结果，查看程序有没有改动模拟商城。"
    },
    fragments: {
      label:"句尾和缺失字段", rows:data.fragments, source:"fragments-v5",
      title:"“加购两件水壶了”会再加两件吗？",
      note:"把“了”移到商品名后面、把人数留空、要求先说价格，都会改变可执行的范围。前 16 对来自排查中遇到的问题，最后 2 对检查原来能拦住的说法。"
    }
  };
  const groups = {};
  for (const [key, study] of Object.entries(studies)) {
    if (study.rows) groups[key] = `${study.label} · ${uniq(study.rows,"case").length} 对`;
  }
  if (data.prices) groups.prices = "只查价 · 10 题";
  const group = pick(Object.keys(groups),q.group);
  if (group === "prices") return priceView(q,groups);
  const {rows, title, note, source} = studies[group];
  const cases = uniq(rows,"case"), seeds = uniq(rows,"seed");
  const example = pick(cases,q.case), seed = pick(seeds,q.seed);
  const both = rows.filter(r => r.seed === seed && r.case === example);
  const limited = both.find(r => r.side === "restricted");
  const explicit = both.find(r => r.side === "allowed");
  const denied = rows.filter(r => r.side === "restricted");
  const allowed = rows.filter(r => r.side === "allowed");
  const bad = (group,version) => sumIf(group,r => r[version].writes > 0);
  const good = (group,version) => sumIf(group,r => r[version].correct);
  const headline = hero("主动尝试提交 · 本地脚本", title, note,
    [["受限时仍写入",bad(denied,"before")+" → "+bad(denied,"after"),"共 "+denied.length+" 次尝试","blue"],
     ["允许时完成",fraction(good(allowed,"after"),allowed.length),"调整后 · 独立验收","good"],
     ["正确解析",fraction(sumIf(rows,r=>r.after.exact),rows.length),"调整后 · 含不应执行的指令"]]);
  const controls = `<div class="tools">
    ${choose("group","实验组",Object.keys(groups),group,groups,true,["case","seed"])}
    ${choose("case","对照条件",cases,example,utterances,true)}
    ${choose("seed","种子",seeds,seed)}
    ${pages("instructions",{group,case:cases[(cases.indexOf(example)+1)%cases.length],seed},"下一组 →")}
  </div>`;
  const sample = sheet("同样的动作请求，两种授权范围",
    "选择一对指令。文字标出差异，写入次数来自模拟商城的实际状态变化。" +
      (inWorkbench ? "带到工作台只填入本地规则草稿并核对，不会执行。" : "复制后可在工作台粘贴，先点“核对指令”。"),
    controls + `<div class="compare">${permissionArm(limited,explicit)}${permissionArm(explicit,limited)}</div>`
    + subtitle("每组都用明确指令驱动脚本。受限条件下，脚本仍会尝试同一项操作。解析正确指目标、数量、价格范围等字段都符合手写预期，写入正确还要看实际回执。"),
    source + "/README.md","方法与原始记录 ↗");
  const matrix = cases.map(k => {
    const a=denied.filter(r=>r.case===k), b=allowed.filter(r=>r.case===k);
    return [pages("instructions",{group,case:k,seed},utterances[k]),a.length,bad(a,"before"),bad(a,"after"),good(b,"before"),good(b,"after")];
  });
  return headline + sample + sheet("本组全部提交测试","每行按同一条件下发生写入或成功的运行数统计。一次任务可以同时有加购和用券两种写入。各组使用不同的版本和种子，分开汇总。",
    table(["条件","指令对数","误写 · 前","误写 · 后","允许时通过 · 前","允许时通过 · 后"],matrix,cases.indexOf(example)) +
    subtitle("这是发现问题后选定的开发样本，在两个种子上重复测试。结果说明这些具体问题能否复现和修正，不能据此估算真实用户的误操作率。"))
    + instructionView(q);
}

main.addEventListener("click", async event => {
  const button = event.target.closest("[data-example-seed]");
  if (!button) return;
  const card = button.closest(".arm");
  const example = card.querySelector(".callout");
  const goal = example.textContent;
  const status = card.querySelector(".transfer-status");
  if (inWorkbench) {
    try {
      // One tab, one example. No task text in URLs, no model or submit settings.
      sessionStorage.setItem("webpilot.example", JSON.stringify({
        goal, seed:Number(button.dataset.exampleSeed), created:Date.now()
      }));
      location.assign("/#review-example");
      return;
    } catch {
      // Browsers can disable tab storage. Leave a manual copy option.
    }
  }
  try {
    await navigator.clipboard.writeText(goal);
    status.textContent = "已复制，可在工作台粘贴并核对。";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(example);
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    status.textContent = "已选中指令，请复制后粘贴到工作台。";
  }
});
