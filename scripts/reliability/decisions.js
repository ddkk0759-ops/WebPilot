const decoding = {
  A:"JSON", B:"JSON ＋ 复用导航", C:"JSON Schema", D:"JSON Schema ＋ 复用导航"
};
const cross = {
  AC:"改输出格式 · 不复用", BD:"改输出格式 · 复用导航",
  AB:"改导航 · JSON", CD:"改导航 · JSON Schema"
};
function decisionArm(run) {
  const errors = run.trace.filter(s => s.outcome === "invalid_decision");
  const timedOut = run.status === "timeout";
  const unverified = run.status === "unverified";
  const unfinished = run.calls + run.reuse - run.trace.length;
  const summary = errors.length ? errors.map(s => "第 " + s.index + " 步 · " + h(s.detail)).join("<br>") :
    timedOut ? "已记录的步骤没有无效决策。运行超时，无法从这条记录判断输出格式对任务成败的影响。" :
    "没有记录到格式无效的决策。操作能否执行还需结合页面和任务核验。";
  return `<article class="arm">
    <div class="arm-title"><h3>${h(decoding[run.arm])}</h3>${tag(run.passed,"通过",timedOut ? "超时 · 未通过" : unverified ? "未核实" : "未通过")}</div>
    <p class="meta">本组第 ${run.position} 个运行 · ${run.calls} 次调用 · ${n(run.tokens)} Token · ${seconds(run.elapsed_ms)}</p>
    <div class="edges">
      ${pill(run.invalid+" 次无效决策",run.invalid ? "note" : "good")}
      ${pill(run.replans+" 次重规划")}
      ${pill(run.reuse+" 次导航复用")}
    </div>
    <p class="callout ${errors.length ? "bad" : ""}">${summary}</p>
    ${kv(run.passed ? "已验收的回答" : unverified ? "模型回答" : "结果",h(run.answer))}
    ${!run.passed && run.answer !== run.reason ? kv("核验说明",h(run.reason)) : ""}
    ${unfinished > 0 ? `<p class="meta">有 ${unfinished} 次调用已计入用量，但没有完整步骤记录。</p>` : ""}
    <details data-role="format-${run.arm}"><summary>逐步查看 ${run.trace.length} 条完整记录</summary>
      <ol class="steps">${run.trace.map(s=>`<li class="${s.outcome==="invalid_decision" ? "fault" : ""}">
        <span class="index">${s.index}</span><div>
        <strong>${s.reused ? "复用导航 · " : ""}${h([label(verbs,s.tool) || "无有效动作",s.element,s.value].filter(Boolean).join(" · "))}</strong>
        <small>${h(s.detail)}</small></div></li>`).join("")}
      </ol></details></article>`;
}

function decisionView(q) {
  if (q.study==="retry") return retryView(q);
  if (q.study==="lookup") return lookupView(q);
  const {runs,arms,pairs,planned,recorded,paired} = data.decisions;
  const incomplete = recorded < planned;
  const contrast = pick(Object.keys(cross),q.contrast,"AC");
  const [before,after]=[...contrast], a=arms[before], b=arms[after], diff=pairs[contrast];
  const starters = runs.filter(row=>row.arm===before);
  const match = (item,arm) => runs.find(r=>r.arm===arm && r.case===item.case && r.seed===item.seed);
  const changed = starters.filter(row=>{
    const other=match(row,after);
    return row.passed !== other.passed || row.invalid !== other.invalid;
  });
  const start = changed.find(row=>row.passed!==match(row,after).passed) || changed[0] || starters[0];
  const cases=uniq(starters,"case"), task=pick(cases,q.task,start.case);
  const seeds=uniq(starters.filter(row=>row.case===task),"seed");
  const seed=pick(seeds,q.seed,seeds.includes(start.seed) ? start.seed : seeds[0]);
  const item=starters.find(r=>r.case===task && r.seed===seed);
  const next=changed[(changed.indexOf(item)+1)%changed.length];
  const chip = key => `${a[key]} → ${b[key]}`;
  const headline=hero(incomplete ? "阶段结果 · 尚未完成全部轮次" : "本地模型 · 四种配置轮换运行","格式正确，动作就可靠吗？",
    "JSON 只要求输出一个对象。JSON Schema 还描述字段、类型和可用工具。两种设置都要在本地复查目标编号、参数和写入授权，再核验任务结果。",
    [["无效决策",chip("invalid"),["AC","BD"].includes(contrast) ? "只改输出格式" : "只改导航设置","blue"],
     ["严格通过",chip("passed"),"每组 "+a.tasks+" 次"],
     ["模型调用",chip("calls"),"包含纠错重试"]]);
  const tools=`<div class="tools">
    ${decisionStudy("full")}
    ${choose("contrast","只改一个设置",Object.keys(cross),contrast,cross,true)}
    ${choose("task","任务",cases,task,names)}
    ${choose("seed","种子",seeds,seed)}
    ${next ? pages("decisions",{contrast,task:next.case,seed:next.seed},"下一组差异 →") : ""}
  </div>`;
  const comparison = sheet("对照同一条指令",`${decoding[before]} → ${decoding[after]}。有 ${changed.length} 对的通过状态或无效决策次数发生变化。`,
    tools + `<div class="goal"><b>用户指令</b><strong>${h(item.goal)}</strong></div>
    <div class="compare">${decisionArm(item)}${decisionArm(match(item,after))}</div>`
    + subtitle(`在这 ${a.tasks} 对中，两组都通过 ${diff.both} 对，都未通过 ${diff.neither} 对，只有后一组通过 ${diff.gained} 对，只有前一组通过 ${diff.lost} 对。单次差值的中位数为 ${n(diff.median_delta_ms/1000)} 秒，负数表示后一组更快。`)
    + commonCost(starters.filter(row=>row.passed && match(row,after).passed), row=>match(row,after))
    + (inWorkbench || !runs.some(r=>r.seed===1277 && r.case==="backpack") ? "" :
      `<div class="tools">${pages("decisions",{contrast:"BD",task:"backpack",seed:1277},"查看金额未核实的原记录 →")}
       <a class="link" href="examples/subtotal-v4.html">另看补充字段提示后的 6 步回放 →</a></div>`),
    incomplete ? "decision-v4/paired.csv" : "decision-v4/runs.csv","逐次明细 ↗");
  const scores=Object.entries(arms).map(([key,s])=>[decoding[key],s.passed+" / "+s.tasks,
    sumIf(runs,r=>r.arm===key && r.status==="timeout"),s.invalid,
    s.any_invalid,s.calls,s.reuse,s.replans,n(s.tokens/s.tasks),seconds(s.p50_ms),seconds(s.p95_ms)]);
  const note = incomplete ? `<div class="callout" data-progress>原计划 ${planned} 次，已记录 ${recorded} 次。其中 ${paired/4} 组任务跑完了四种配置，共 ${paired} 次，计入比较。${recorded>paired ? `未配齐的 ${recorded-paired} 次只保留原始记录。` : ""}运行顺序还没轮换完，不能据此判断哪种配置更好。</div>` : "";
  return headline + note + comparison + sheet("全部配置","选低价商品、选颜色、查物流。每个任务和种子都用四种设置分别运行。查物流不涉及加购，可以检查复用选项在无适用动作时的表现。",
    table(["设置","严格通过","超时","无效决策","涉及任务","模型调用","导航复用","重规划","平均 Token","中位用时","P95"],scores)
    + subtitle("超时计为未通过，保留已发生的调用。无效决策只统计已记录的步骤。超时或少执行几步都可能使总调用量变小。")
    + subtitle("完整计划中，同一任务下每种设置在第一至第四位各出现一次。无效决策包含同名字段重复、工具参数不合规等本地拒绝的输出。它与页面阻止执行、写入未被授权、最终回答未通过验收分别统计。")
    + table(["设置","拦截写入","写入未核实","副作用核验失败","缺少写入核验"],Object.entries(arms).map(([key,s])=>[decoding[key],s.prevented,s.unknown,s.extra,s.missing_audit]))
    + subtitle("前两项按动作计，后两项按任务计。多个实验共用本机模型，绝对耗时受机器当时负载影响。"),
    "decision-v4/README.md","核验方法 ↗");
}

function commonCost(first, paired) {
  if (!first.length) return "";
  const second = first.map(paired);
  const change = key => `${n(total(first,key))} → ${n(total(second,key))}`;
  return `<p class="callout">仅看两边都通过的 ${first.length} 对，模型调用 ${change("calls")} 次，Token ${change("tokens")}。这组对照便于核对做完同一件事的用量，完整结果仍包含失败。</p>`;
}
