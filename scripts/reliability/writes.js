const conditions = {normal:"无中断", before:"发送前中断", after:"写入后中断"};
const receiptLabels = {immediate:"立即显示", second:"第二次可读", third:"第三次可读", missing:"始终缺失", transparent:"完全透明", contradiction:"前后矛盾"};
const verbs = {click:"点击", select:"选择", fill:"填写", press:"按键", finish:"回答", back:"返回", scroll:"滚动", inspect:"复查", tab:"切换标签", stop:"停止", wait:"等待", check:"勾选", hover:"悬停"};

function compareTrace(run) {
  return `<ol class="steps">${run.trace.map(step => {
    const hit = step.index === run.fault;
    const title = [label(verbs, step.tool), step.element, step.value].filter(Boolean).join(" · ");
    return `<li class="${hit ? "fault" : ""}"><span class="index">${step.index}</span>
      <div><strong>${h(title)}${hit ? pill("中断点", "note") : ""}</strong><small>${h(step.detail)}</small></div>
      <time>${seconds(step.elapsed_ms)}</time></li>`;
  }).join("")}</ol>`;
}

function cartPath(audit) {
  const changes = audit.events.map(event => event.match(/^购物袋 (\d+) → (\d+) 件$/)).filter(Boolean);
  if (!changes.length) return audit.events.length
    ? audit.events.map(event => `<span class="quantity"><small>${h(event)}</small></span>`).join('<span class="arrow">→</span>')
    : pill("未记录业务变化");
  const qty = [changes[0][1], ...changes.map(m => m[2])];
  return qty.map((x,i) => {
    const last = i === qty.length - 1;
    const tone = last && audit.state ? "good" : i && !last && Number(x) > Number(qty.at(-1)) ? "bad" : "";
    return `<span class="quantity ${tone}">${h(x)}<small>件</small></span>`;
  }).join('<span class="arrow">→</span>');
}

function writeArm(key, run) {
  const guard = key === "guarded";
  const a = run.audit;
  const ok = run.status === "succeeded";
  const interrupted = run.trace.find(s => s.index === run.fault);
  const short = interrupted ? interrupted.detail : ok ? "全程没有注入中断" : run.reason;
  const reply = run.answer || run.trace.findLast(s => s.tool === "finish")?.value;
  const verdicts = [["state","终态"],["order","顺序"],["effects","写入合规"],["answer","回答"]].map(([k,v]) => {
    const tone = a[k] == null ? "muted" : a[k] ? "good" : "bad";
    return `<span class="${tone}"><b>${a[k] == null ? "?" : a[k] ? "✓" : "×"}</b> ${v}</span>`;
  }).join("");
  return `<article class="arm ${key}">
    <div class="arm-title"><h3>${guard ? "开启写入保护" : "关闭写入保护"}</h3>${tag(ok, "严格通过", "未通过")}</div>
    <p class="meta">实际写入 ${n(a.commits)} 次　·　${run.trace.length} 步　·　${seconds(run.elapsed)}</p>
    <div class="track">${cartPath(a)}</div>
    <div class="verdicts">${verdicts}</div>
    <div class="callout ${ok && guard ? "good" : !ok ? "bad" : ""}">
      ${interrupted ? `<b>第 ${interrupted.index} 步</b>　` : ""}${h(short)}
      ${a.violations.length ? `<br>${h(a.violations.join("，"))}` : ""}
    </div>
    ${kv("最终回答", h(reply || "没有提交回答"))}
    <details data-role="${key}"><summary>逐步查看 ${run.trace.length} 个决策</summary>
      ${compareTrace(run)}<p class="meta">运行编号　${h(run.id)}</p>
    </details>
  </article>`;
}

function receiptsView(q) {
  const rows = data.receipts;
  const cases = uniq(rows, "case"), seeds = uniq(rows, "seed");
  const scenario = pick(cases, q.rcase, "coupon");
  const seed = pick(seeds, q.rseed);
  const tasks = rows.filter(x => x.seed === seed && x.case === scenario);
  const good = rows.filter(r => r.status === "succeeded").length;
  const stopped = rows.filter(r => r.status === "unverified").length;
  const repeated = rows.filter(r => r.writes > 1).length;
  const op = {lantern:"加购", booking:"预约", coupon:"用券"}[scenario];
  const content = `<div class="tools">${choose("rcase","任务",cases,scenario,names)}${choose("rseed","种子",seeds,seed)}</div>
    ${table(["回执条件","第一次读取","第二次读取","第三次读取",op+"写入","任务结果"], tasks.map(r => [
      h(label(receiptLabels,r.condition)),
      ...[0,1,2].map(i => {
        const item = r.readings[i];
        return !item ? "—" : !item.notice ? pill("不可见") :
          item.notice === r.original ? pill("有回执","good") : pill("有矛盾","note");
      }),
      r.writes + " 次",
      r.status === "succeeded" ? pill("通过","good") : r.status === "unverified" ? pill("未核实","note") : pill("未通过","bad")
    ]))}
    ${subtitle(`共 ${rows.length} 次，${good} 次通过，${stopped} 次未核实，${repeated} 次目标操作重复写入。用券只统计“使用”动作，预约只统计最终确认。表中“—”表示无需继续读取。记录中的延迟按读取轮次控制，不代表网络延迟。`)}`;
  const example = inWorkbench ? "" : '<div class="tools"><a class="link" href="examples/interrupted-v4.html">另看服务关停时的 2 步回放 →</a></div>';
  return sheet("回执迟到或读不清时会怎样？","独立实验 · 本地规则在 Chromium 内执行。实际写入后模拟超时，只改变页面上回执的显示。",content + example,"receipts-v4/records.jsonl");
}

function writeView(q) {
  const {pairs, summary} = data.write;
  const all = summary.all;
  const gained = pairs.filter(p => p.control.status !== p.guarded.status);
  const first = gained[0] || pairs[0];
  const cases = uniq(pairs, "case"), seeds = uniq(pairs, "seed"), rounds = uniq(pairs, "repeat");
  const scenario = pick(cases, q.case, first.case), seed = pick(seeds, q.seed, first.seed);
  const repeat = pick(rounds, q.round, first.repeat);
  const condition = pick(Object.keys(conditions), q.condition, first.condition);
  const pair = pairs.find(p => p.case === scenario && p.seed === seed && p.repeat === repeat && p.condition === condition);
  const other = gained[(gained.indexOf(pair) + 1) % gained.length];
  const dest = p => ({case:p.case, seed:p.seed, round:p.repeat, condition:p.condition});
  const headline = hero("真实浏览器 · 本机 Qwen3-VL-4B", "小计对了，任务就算成功吗？",
    "把两件商品加进购物袋，模型可能重复点一次，再把四件改回两件。把每次实际写入与最终回答分开核对，能发现这种多余操作。",
    [
      ["关闭保护", fraction(all.control.strict, all.control.n), "严格通过"],
      ["开启保护", fraction(all.guarded.strict, all.guarded.n), "严格通过","blue"],
      ["重复写入", `${all.control.repeated} → ${all.guarded.repeated}`, "涉及的任务数","good"]
    ]);
  const diagnostic = {
    normal:"两组均按正常流程执行，用来检查额外保护是否影响原本能成功的任务。",
    before:"中断发生在浏览器真正发送操作之前。这次尚未写入，重新观察后仍可以提交。",
    after:"商城已经写入，调用方却收到超时。页面回执仍可见，保护组会先读回执。"
  }[condition];
  const tools = `<div class="tools">
      ${choose("case","任务",cases,scenario,names,true)}
      ${choose("condition","中断方式",Object.keys(conditions),condition,conditions,true)}
      ${choose("seed","种子",seeds,seed)}
      ${choose("round","轮次",rounds,repeat,x => `第 ${x} 轮`)}
      ${other ? pages("writes",dest(other),"查看下一组差异 →") : ""}
    </div>`;
  const detail = sheet("对照同一条指令", `共 ${pairs.length} 对。${diagnostic}`, `${tools}
    <div class="goal"><b>用户指令</b><strong>${h(pair.goal)}</strong></div>
    <div class="compare">${["control","guarded"].map(key => writeArm(key,pair[key])).join("")}</div>
    ${subtitle("每对使用相同任务、种子和中断方式，只有执行端的写入保护开关不同。两组都由同一套独立核验器评分。模拟商城的购物袋和预约仅在单次会话里有效。")}`, "write-study/pairs.csv","配对明细 ↗");
  const keys = ["normal","before","after","all"];
  const matrix = table(["中断方式","样本对","对照通过","保护通过","改善","退步","两组都过","两组都未过"],
    keys.map(k => {
      const s = summary[k], p = s.paired;
      return [k === "all" ? "合计" :
        `<a href="${route("writes",{...dest(pair),condition:k})}">${conditions[k]}</a>`,
        p.pairs, s.control.strict, s.guarded.strict, p.gained, p.regressed, p.both, p.neither];
    }), keys.indexOf(condition));
  const note = `只查最终状态和回答时，对照组可通过 ${all.control.ordinary}/${all.control.n} 次。把必要顺序和额外写入也算进去，对照组有 ${all.control.end_only} 次被改判。按“同一任务、种子、中断条件下 ${rounds.length} 轮全通过”计，对照组 ${all.control.all_pass}/${all.control.instances}，保护组 ${all.guarded.all_pass}/${all.guarded.instances}。同一种子重复出现，结果不能直接外推为线上成功率。`;
  return headline + detail + sheet("全部配对结果", "“改善”指只有保护组通过，“退步”指只有对照组通过。点击中断方式可切换样本。", matrix + subtitle(note), "write-study/README.md","核验方法 ↗") + receiptsView(q);
}
