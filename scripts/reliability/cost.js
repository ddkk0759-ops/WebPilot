const setups = {v3:"V3", v4:"V4 默认", reuse:"V4 复用导航"};
const layouts = {form:"六个筛选表单",cards:"十八张图书卡片",long:"六百个按钮",article:"长文与导航按钮",pointers:"手形光标与真实入口",plain:"无手形光标的入口"};
function changePct(start,end) {
  const value = (end/start - 1)*100;
  return (value > 0 ? "+" : "") + value.toFixed(1) + "%";
}
function miniArm(title, run, style) {
  const steps = run.trace.map((s,i) => {
    const action = [label(verbs,s.tool),s.element,s.value].filter(Boolean).join(" · ");
    return `<li><b>${i+1}. ${h(action || "未得到有效动作")}</b>
      ${s.adapted ? `<p class="adapted">${h(s.adapted)}</p>` : ""}
      <p>${h(s.detail || s.outcome)}</p></li>`;
  }).join("");
  return `<article class="arm ${style}">
    <div class="arm-title"><h3>${title}</h3>${tag(run.success,"通过","未通过")}</div>
    <p class="meta">${run.calls} 次调用 · ${n(run.tokens)} Token</p>
    <ol class="mini-steps">${steps}</ol>
    ${kv("环境核验",h(run.reward || "没有收到终止奖励"))}
  </article>`;
}

function miniView(baseline, bench, fixed, q) {
  const groups = fixed ? [baseline,bench,fixed] : [baseline,bench];
  const cases = uniq(bench.runs,"case");
  const cells = cases.map(k => {
    const parts = groups.map(group=>group.runs.filter(r=>r.case===k));
    const change = (key, average = false) => parts.map(part =>
      n(total(part,key)/(average ? part.length : 1))).join(" → ");
    return [h(k),parts[0].length,change("success"),change("calls"),change("invalid"),change("tokens",true)];
  });
  const titles = ["V3","V4 初测","V4 复测"];
  const report = groups.map(({summary:s},i)=>`${titles[i]} 通过 ${s.passed}/${s.total}`).join(" → ");
  const summary = sheet("外部任务格式 · 本地 MiniWoB++",`按真实 BrowserGym 终止奖励计，${report}。表内各列按此顺序排列。`,
    table(["任务","配对数","通过","模型调用","无效决策","平均 Token"],cells)
    + subtitle("根据初测的失败调整了大小写检查和按钮遮挡时的操作方式。复测沿用原有任务和种子，属于回归检查，不能推断新任务的成功率。"),
    "miniwob-v4-auto/README.md","初测报告 ↗");
  if (!fixed) return summary;
  const headline=hero("BrowserGym · MiniWoB++","名字相似、按钮重叠，还能点对吗？",
    "八个英文任务各跑五个相同的种子。点击、填写和选择都在本机真实浏览器里执行，最后由 MiniWoB++ 给出奖励。",
    groups.map(({summary:s},i)=>[titles[i]+" 通过",fraction(s.passed,s.total),n(s.model_calls)+" 次模型调用",i===2?"blue":""]));
  const task = pick(cases,q.mcase,"click-button");
  const seeds = uniq(bench.runs.filter(r=>r.case===task),"seed");
  const seed = pick(seeds,q.mseed,seeds.includes(7307) ? 7307 : seeds[0]);
  const [old,now]=[bench,fixed].map(group=>group.runs.find(r=>r.case===task && r.seed===seed));
  const tools = `<div class="tools">${costStudy("mini")}${choose("mcase","英文任务",cases,task,null,true)}
    ${choose("mseed","任务种子",seeds,seed)}</div>`;
  return headline+sheet("同一条指令，实际执行了什么？",
    "检查 click-button 的 7307 可对照字母大小写。切到 click-button-sequence 的 7313，查看按钮被部分遮住时的执行记录。",
    tools+`<div class="mini-proof"><div class="goal">${h(old.goal)}</div>
      <div class="compare">${miniArm(titles[1],old,"control")}${miniArm(titles[2],now,"guarded")}</div></div>`
      +subtitle("程序只在满足限定条件时把点击转换为同一按钮上的回车操作。没有收到终止奖励和收到 0 分均计为未通过。"),
    "miniwob-v4-fields/README.md","复测报告 ↗")+summary;
}

function costStudy(key) {
  return choose("study","实验内容",["lab","mini"],key,
    {lab:"商城 · 导航与调用",mini:"BrowserGym · 按钮与表单"},true,["task","seed","mcase","mseed"]);
}

function observeView(rows) {
  const headers = ["合成页面","每版测量","入口编号 V3 → V4","V3 中位数","V4 中位数","V3 P95","V4 P95"];
  const rows2 = Object.entries(rows).map(([name, values]) => {
    const {v3:a,candidate:b} = values;
    return [h(label(layouts,name)),a.count, name === "pointers" || name === "plain" ? `${a.targets} → ${b.targets}` : "—",
      ...[a.median_ms,b.median_ms,a.p95_ms,b.p95_ms].map(v=> n(v)+" ms")];
  });
  const count = Object.values(rows).reduce((s,r)=>s+r.v3.count+r.candidate.count,0);
  return sheet("多找可点击入口，需要多等多久？",
    `共 ${n(count)} 次页面读取。两个版本交替测量，排除预热、任务执行和模型推理。`,
    table(headers,rows2) + subtitle("“入口编号”只检查名叫“查看馆藏”的动态入口。有些页面没有这个目标，表中标为“—”。P95 是按用时从小到大排序后位于 95% 位置的测量值，单机时延会受系统负载影响。"),
    "observe-v4/summary.json","原始汇总 ↗");
}

function costMatrix(bench,cases,seeds,task,seed,selected) {
  const pair = (key,k,s) => bench[key].runs.find(r=>r.case===k && r.seed===s);
  const cell = (k,s) => {
    const a = pair("v4",k,s), b = pair("reuse",k,s);
    const delta = b.calls - a.calls;
    const type = delta<0 ? "saved" : delta>0 ? "added" : b.reuses ? "offset" : "same";
    const value = delta>0 ? "+" + delta : delta<0 ? "−" + Math.abs(delta) : b.reuses ? "0" : "—";
    const caption = `${label(names,k)}，种子 ${s}，${b.reuses ? "复用导航" : "未复用"}，模型调用从 ${a.calls} 次到 ${b.calls} 次`;
    return `<td><a href="${h(route("cost",{task:k,seed:s}))}" data-pair="${type}"
      title="${h(caption)}" aria-label="${h(caption)}" ${k===task && s===seed ? 'aria-current="true"' : ""}>${value}</a></td>`;
  };
  const matrix = `<table class="call-grid" aria-label="复用组与默认组的模型调用次数差">
    <thead><tr><th scope="col">任务</th>${seeds.map(s=>`<th scope="col">${h(s)}</th>`).join("")}</tr></thead>
    <tbody>${cases.map(k=>`<tr><th scope="row">${h(label(names,k))}</th>${seeds.map(s=>cell(k,s)).join("")}</tr>`).join("")}</tbody></table>`;
  const [a,b] = selected.slice(1);
  const call = b.calls===a.calls ? "模型调用次数相同" : `${b.calls<a.calls ? "少" : "多"}调用 ${Math.abs(b.calls-a.calls)} 次模型`;
  const line = b.reuses ? "复用了打开购物袋这一步" : "没有复用导航";
  const difference = b.tokens-a.tokens;
  const tokens = !difference ? "Token 相同" : `${difference<0 ? "节省" : "多用"} ${n(Math.abs(difference))} Token`;
  const rows = [["模型调用","calls"],["无效决策","invalid"],["重规划","replans"],["总 Token","tokens"]];
  const legend = "−1 表示节省一次调用，0 表示复用后调用数相同，— 表示没有复用且调用数相同。蓝框是所选样本。";
  return `<div class="call-pair"><div>${matrix}${subtitle(legend)}</div>
    <section class="call-note" aria-live="polite" aria-atomic="true">
      <span class="eyebrow">${h(label(names,task))} · 种子 ${h(seed)}</span>
      <h3>${call}</h3><p>${line}，${tokens}。</p>
      ${table(["同一次任务","默认","复用组"],rows.map(([name,key])=>[name,n(a[key]),n(b[key])]))}
    </section></div>`;
}

function costView(q) {
  const keys = Object.keys(setups);
  const bench = data.bench;
  if (bench.fixed && (q.study==="mini" || (!q.study && q.mcase))) {
    return miniView(bench.mini3,bench.mini,bench.fixed,q);
  }
  const old = bench.v4.summary, now = bench.reuse.summary;
  const count = total(bench.reuse.runs,"reuses");
  const top = hero("商城对照 · 同一模型与任务", "哪些步骤能少问一次模型？",
    "仅在加购已有明确回执、指令需要打开购物袋、链接唯一且页面没变化时，复用这次只读导航。写入、用券、预约和最终作答始终不复用。",
    [["调用次数",`${old.model_calls} → ${now.model_calls}`,"默认 → 复用","blue"],
     ["平均 Token",changePct(old.mean_tokens,now.mean_tokens),"与 V4 默认相比",now.mean_tokens < old.mean_tokens ? "good" : ""],
     ["复用组通过",fraction(now.passed,now.total),"严格核验"]]);
  const summary = keys.map(key => {
    const s = bench[key].summary, r = bench[key].runs;
    return [setups[key], `${s.passed} / ${s.total}`, s.model_calls, total(r,"reuses"),total(r,"invalid"),total(r,"replans"),
      n(s.mean_tokens), seconds(s.mean_ms), seconds(s.p95_ms), n(s.mean_steps)];
  });
  const all = sheet("相同任务逐组比较","八个商城任务，各用五个相同种子。V3 只核验旧版已支持的条件，V4 还要检查实际写入和必要顺序。",
    (bench.fixed ? `<div class="tools">${costStudy("lab")}${pages("cost",{study:"mini",mcase:"click-button",mseed:7307},"对比英文按钮复测 →")}</div>` : "")+
    table(["配置","通过","模型调用","复用导航","无效决策","重规划","平均 Token","平均用时","P95 用时","平均步数"],summary) +
    subtitle(`复用组中有 ${count} 步由执行器提出只读导航。两组总调用差为 ${old.model_calls - now.model_calls} 次，其他步骤也可能变化。各组分批运行，机器负载有差异，耗时只作描述。`),
    "lab-v4-navigation/README.md","复用组明细 ↗");
  const cases = uniq(bench.v4.runs,"case"), seeds = uniq(bench.v4.runs,"seed");
  const task = pick(cases,q.task,"color"), seed = pick(seeds,q.seed);
  const choices = keys.map(key => bench[key].runs.find(r => r.case === task && r.seed === seed));
  const tools = `<div class="tools">${choose("task","任务",cases,task,names)}${choose("seed","种子",seeds,seed)}</div>`;
  const clues = choices.flatMap((r,i) => r.decisions.map(s =>
    `<li><b>${setups[keys[i]]} · 第 ${s.index} 步</b>　${s.outcome === "invalid_decision" ? "无效决策" : "复用导航"}　${h(s.detail)}</li>`));
  const sample = sheet("每次复用都省下了调用吗？","每格对应同一任务和种子。点击格子，查看复用组和默认组的差异。",
    costMatrix(bench,cases,seeds,task,seed,choices) + tools
      + table(["配置","结果","模型调用","复用导航","无效决策","重规划","业务写入","总 Token","规划用时","总用时"],
      choices.map((r,i) => [setups[keys[i]],tag(r.success,"通过","未通过"),r.calls,r.reuses,r.invalid,r.replans,r.writes ?? "—",
        n(r.tokens),seconds(r.plan),seconds(r.elapsed)]))
      + (clues.length ? `<ul class="decisions">${clues.join("")}</ul>` : "")
      + subtitle("规划用时为各步骤 plan_ms 之和，包括规划期间的调用开销。V3 没有独立写入记录。按次或按 Token 的费用取决于实际模型和部署方式。"));
  const replay = inWorkbench ? "" : sheet("查看一次完整用券回放",
    "独立演示，种子 8723。第 6 步直接打开购物袋。切到第 9 步的「上下文」，点击优惠码就能回到第 2 步查看原文。",
    '<a class="link" href="examples/coupon-v4.html">打开 9 步回放 →</a>',
    null);
  return top + all + sample + replay + observeView(data.observe);
}
