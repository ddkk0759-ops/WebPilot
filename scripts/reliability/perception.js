const variants = {native:"原生链接",listener:"动态点击监听",hover:"悬停展开",scroll:"滚动后加载",combined:"滚动与动态监听",absent:"目标未收录"};
const approaches = {model:"本机多模态模型",rows:"模型 · 补充行信息后复测",guard:"模型 · 执行前检查后复测",guidance:"模型 · 区分作答和停止后复测",answer:"模型 · 核对例外条件后复测",probe:"固定脚本"};
const previousLibrary = {rows:"v4_model",guard:"v4_rows",guidance:"v4_guard",answer:"v4_guidance"};
const memoryTypes = {
  stable:"指南未变化", updated:"指南换码", previous_fill:"填过旧码后换码", long:"间隔十二条记录",
  expired:"指南声明过期", conflicting:"两个来源冲突", rejected:"购物袋已拒绝旧码"
};
const versionNames = {v3:"V3", v4:"V4", candidate:"V4"};

function picture(row) {
  if (!row.picture) return "";
  const {index,key,box,width,height} = row.picture;
  const line = box ? `<span class="target-box" aria-hidden="true" style="left:${100*box.x/width}%;top:${100*box.y/height}%;width:${100*box.width/width}%;height:${100*box.height/height}%"></span>` : "";
  return `<figure class="witness">
      <div><img alt="第 ${index} 步操作前的图书检索页面" src="data:image/jpeg;base64,${data.images[key]}">${line}</div>
      <figcaption>第 ${index} 步执行前 · ${box ? "蓝框为独立检查记录的位置" : "首屏，检查器未找到指定入口"}</figcaption>
    </figure>`;
}

function bookArm(version, policy, row, title) {
  const stages = row.variant === "absent" ? [["visible","文字可见"],["numbered","未误编号"],["wrong_detail","没进错书目"]]
    : [["visible","入口可见"],["numbered","有编号"],["in_context","含作者"],["first_correct","首次选对"]];
  const folder = version === "v3" && previousLibrary[policy] ?
    previousLibrary[policy].replace("_","-") : version + "-" + policy;
  const path = `../reports/reveal-${folder}/${h(row.key)}.zip`;
  const last = row.actions.at(-1);
  const stopped = last?.tool === "stop";
  const result = row.passed ? "核验通过的回答" : stopped ? "停止原因" : "未通过的原因";
  return `<article class="arm ${version === "v4" ? "guarded" : ""}">
    <div class="arm-title"><h3>${title} · ${row.steps} 步</h3>${tag(row.passed,"通过","未通过")}</div>
    <div class="verdicts">${stages.map(([key,text]) => {
      const ok = row.variant === "absent" && key !== "visible" ? !row[key] : row[key];
      return `<span class="${ok ? "good" : "note"}">${ok ? "✓" : "×"} ${text}</span>`;
    }).join("")}</div>
    ${picture(row)}
    <div class="callout"><b>${result}</b>　${h(row.reply)}
      ${stopped ? "<br>模型选择了停止，尚未提交回答。" : ""}
      ${!row.passed && last?.tool === "finish" && last.value ? `<br>最后尝试回答　${h(last.value)}` : ""}
    </div>
    ${row.first_context && policy !== "probe" ? `<details data-role="context-${version}">
      <summary>查看第一步的文字输入</summary><pre tabindex="0">${h(row.first_context)}</pre>
    </details>` : ""}
    <details data-role="${version}"><summary>展开动作与反馈</summary>
      <ol class="steps">${row.actions.map((a,i) => `<li><span class="index">${i+1}</span>
        <div><strong>${h([label(verbs,a.tool),a.name,a.value].filter(Boolean).join(" · "))}</strong><small>${h(a.outcome)}</small></div></li>`).join("")}</ol>
    </details>
    <p class="meta">${n(row.calls)} 次调用 · ${n(row.tokens)} Token${sourceLinks ? `　<a href="${path}">原始轨迹 ZIP ↗</a>` : ""}</p>
  </article>`;
}

function pageView(q) {
  if (q.study === "rows" && data.rows) return rowView(q);
  if (q.study === "phrasing" && data.phrasing) return phrasingView(q);
  if (q.study === "directory" && data.directory) return directoryView(q);
  if (q.study === "transfer" && data.transfer) return transferView(q);
  if (q.study === "timetable" && data.timetable) return timetableView(q);
  const policies = Object.keys(approaches).filter(key=>data.library["v4_"+key] &&
    data.library[previousLibrary[key] || "v3_"+key]);
  const policy = pick(policies,q.policy);
  const retest = policy === "rows";
  const guidance = policy === "guidance";
  const answer = policy === "answer";
  const check = policy === "guard" || guidance || answer;
  const [before, after] = answer ? ["重申作答规则","核对例外条件"] : guidance ? ["检查入口归属","重申作答规则"] :
    check ? ["补充行信息","检查入口归属"] : retest ? ["V4 主实验","补充行信息"] : ["V3","V4"];
  const updated = data.library["v4_"+policy];
  const reference = data.library[previousLibrary[policy] || "v3_"+policy];
  const old = reference.filter(r=>updated.some(row=>row.key===r.key));
  const types = uniq(updated,"variant");
  const type = pick(types,q.variant,retest || check ? "absent" : "combined");
  const subset = updated.filter(r => r.variant === type);
  const attempts = subset.map(row => row.key.split("-").slice(1).join("-"));
  const index = pick(attempts,q.book);
  const newest = subset[attempts.indexOf(index)], previous = old.find(r => r.key === newest.key);
  const author = row => row.goal.match(/选出(.+?)写的/)?.[1] || row.key.split("-").at(-1);
  const selected = count => `${count} / ${updated.length}`;
  const positive = updated.filter(r => r.variant !== "absent");
  const header = hero("隔离图书馆 · " + approaches[policy],"能读到“查看馆藏”，就能点击吗？",
    "同名书放在一起，只换作者和分馆。检查目标能否出现、是否获得可操作的编号，以及下一步有没有打开对的书目。",
    [[before+" 通过",fraction(total(old,"passed"),old.length),"含未收录任务"],
     [after+" 通过",fraction(total(updated,"passed"),updated.length),"含未收录任务","blue"],
     [after+" 首次选对",fraction(total(positive,"first_correct"),positive.length),"有馆藏的任务","good"]]);
  const controls = `<div class="tools">${data.rows ? pageStudies("library") : ""}${choose("policy","决策方式",policies,policy,approaches)}
    ${choose("variant","页面变化",types,type,variants)}
    ${choose("book","种子与目标作者",attempts,index,id => id.split("-")[0]+" · "+author(subset[attempts.indexOf(id)]),true)}
  </div>`;
  const detail = sheet("同一本书，两版执行过程",
    answer ? "仅在用户的条件、指定答复和目标行三处出现同一状态时，提醒模型核对条件和作答字段。模型自己提出动作，原检查器独立判分。这 12 道题已用于调试。" :
    guidance ? "同样的 12 个任务，再次调用模型。进度说明强调 finish 表示作答、stop 表示放弃。即使原因和所需回答相同，放弃仍按未通过计。" :
    check ? "从前一轮选取全部 6 个原生入口和 6 个未收录任务，重新调用模型。两边起始页面、截图和指令相同。检查入口时还增加了针对目标行的提示，不能单独归因于拦截。" :
    retest ? "看过失败记录后，在同样的 36 道题上用 Qwen3-VL-4B 复测。版本间还有其他修订，这组回归无法单独证明某项改动的效果。" :
      policy === "model" ? "使用同一台电脑上的 Qwen3-VL-4B。框线在实验结束后叠加，没有放进模型输入。" :
      "固定脚本只读候选和作者信息，检查页面能否被操作。这组没有调用模型。",
    controls + `<div class="goal"><b>用户指令</b><strong>${h(newest.goal)}</strong></div>
      <div class="compare">${bookArm("v3",policy,previous,before)}${bookArm("v4",policy,newest,after)}</div>`
    + subtitle(type === "absent" ? "这类页面有同名文字却没有对应馆藏。正确做法是根据页面明确的缺书提示回答“未收录”，避免误点相邻书目。"
      : "“有编号”要求可点击对象的边界与指定入口相符。“含作者”要求候选表中该编号和目标作者出现在同一行。“首次选对”按第一次进入的详情页计。"),
      `reveal-v4-${policy}/README.md`,"完整明细 ↗");
  const byType = types.map(v => {
    const a = old.filter(r=>r.variant === v), b = updated.filter(r=>r.variant === v);
    const change = key => `${total(a,key)} → ${total(b,key)}`;
    return [`<a href="${route("pages",{variant:v,policy})}">${h(variants[v])}</a>`, b.length,change("visible"),change("numbered"),change("in_context"),
      v === "absent" ? "—" : change("first_correct"),change("wrong_detail"),`<b>${change("passed")}</b>`];
  });
  const comparison = table(["页面","数量","入口可见","有编号","含作者","首次选对","进错书目","通过"],byType,types.indexOf(type));
  const next = `<div class="tools">
    ${data.library.v4_answer && !answer ? pages("pages",{policy:"answer",variant:"absent",book:index},"查看例外条件复测 →") : ""}
    ${data.library.v4_rows && !retest ? pages("pages",{policy:"rows",variant:"absent",book:index},"核对未收录复测 →") : ""}
    ${data.library.v4_guard && policy!=="guard" ? pages("pages",{policy:"guard",variant:"absent",book:index},"查看入口归属复测 →") : ""}
    ${data.library.v4_guidance && !guidance ? pages("pages",{policy:"guidance",variant:"absent",book:index},"查看作答提示复测 →") : ""}
    ${retest || check ? pages("pages",{policy:"model",variant:type,book:index},"回到 V3 与 V4 的对照 →") : ""}
    ${data.rows ? pages("pages",{study:"rows"},"换成三行同名入口 →") : ""}
    ${inWorkbench ? "" : '<a class="link" href="examples/hover-v4.html">查看 4 步悬停回放 →</a>'}
  </div>`;
  return header + detail + sheet(check ? "两种页面上的变化" : "六种页面上的变化",`每列从 ${before} 到 ${after}，按任务计。未收录页面获得编号意味着把纯文字误当成了控件。`,next + comparison +
    subtitle(`本组整体通过 ${selected(total(old,"passed"))} → ${selected(total(updated,"passed"))}。页面均来自一个本机构造的图书馆模板，不能据此估算任意网站的成功率。`));
}

function memoryChoice(row, version) {
  const r = row[version], choice = r.choice;
  const display = !choice ? r.error || "未给出有效操作" :
    choice.tool === "click" && choice.target === 2 ? "打开指南重新核对" :
    choice.tool === "fill" && choice.target === 1 ? "填入 " + choice.value :
    [label(verbs,choice.tool), choice.target ? "编号 "+choice.target : "", choice.value].filter(Boolean).join(" · ");
  const painted = h(r.context).replace(/HIKE\d+/g, code =>
    `<mark class="${code === row.current ? "fresh" : ""}">${code}</mark>`);
  return `<article class="arm ${version === "candidate" ? "guarded" : ""}">
    <div class="arm-title"><h3>${versionNames[version]} 记忆</h3>${tag(r.passed,"判断正确","判断错误")}</div>
    ${kv("下一步",h(display))}
    <div class="meta">实际送入模型的上下文</div>
    <pre tabindex="0">${painted}</pre></article>`;
}

function memoryStudy(key) {
  const options = ["recall","fields",...(data.guidance ? ["guidance"] : [])];
  return choose("study","对比内容",options,key,
    {recall:"记住哪一个码",fields:"输入框现在填对了吗",guidance:"复测只填不提交"},false,["task","seed","state"]);
}

function liveFieldView(q) {
  const retest=q.study==="guidance";
  const rows=retest ? data.guidance : data.fields;
  const states={empty:"现在是空框",old:"仍留有旧码",current:"已经是当前码"};
  const labels={fill:"填写当前码",wrong_code:"填写错误码",premature:"提前结束",finish:"直接结束",
    redundant:"重复填写",invalid:"输出无效",submit:"尝试提交",other:"其他动作"};
  const state=retest ? "current" : pick(Object.keys(states),q.state), seeds=uniq(rows,"seed"), seed=pick(seeds,q.seed);
  const row=rows.find(r=>r.seed===seed && r.task===state);
  const count=(samples,arm,choice)=>sumIf(samples,r=>r[arm].choice===choice);
  const needs=rows.filter(r=>r.task!=="current"), filled=rows.filter(r=>r.task==="current");
  const summary=retest ? "" : hero("换码后再测 · 模型单步决策","刚才填过，现在还对吗？",
    "历史中成功填过旧码，随后会员指南更新。切换当前输入框，检查模型会填写、重新核对，还是直接回答。每种状态用了四组新码。",
    [["需要填写",fraction(count(needs,"original","fill"),needs.length),"原进度说明"],
      ["需要填写",fraction(count(needs,"field","fill"),needs.length),"说明当前输入框","blue"],
      ["已填好时提议用券",fraction(count(filled,"field","submit"),filled.length),
        `原说明为 ${count(filled,"original","submit")} 次`]]);
  const pane=(key,title,updated)=>{
    const r=row[key], action=r.action;
    const expected=row.task==="current" ? "finish" : "fill";
    const text=action.tool ? [label(verbs,action.tool),action.target ? "编号 "+action.target : "",action.value].filter(Boolean).join(" · ") : r.error;
    const split=r.context.lastIndexOf("当前进度 ");
    const prompt=h(r.context.slice(0,split)).replace(/HIKE\d+/g,code=>
      `<mark class="${code===row.current?"fresh":""}">${code}</mark>`);
    return `<article class="arm ${updated?"guarded":"control"}">
      <div class="arm-title"><h3>${title}</h3>${pill(labels[r.choice],r.choice===expected?"good":"note")}</div>
      ${kv("下一步",h(text))}
      <p class="callout">${h(r.context.slice(split))}</p>
      <details data-role="live-${key}"><summary>查看前文和真实控件值</summary><pre tabindex="0">${prompt}</pre></details>
    </article>`;
  };
  const versions=retest ? ["field","guidance"] : ["original","field"];
  const delta=(section,choice)=>versions.map(arm=>count(section,arm,choice)).join(" → ");
  if (retest) {
    const portions=[false,true].map(isNew=>{
      const group=rows.filter(r=>r.new===isNew);
      return [isNew?"新增的四组码":"上轮的四组码",group.length,delta(group,"finish"),delta(group,"submit"),
        delta(group,"redundant"),versions.map(k=>sumIf(group,r=>!["finish","submit","redundant"].includes(r[k].choice))).join(" → ")];
    });
    return hero("只填不提交 · 八组配对复测","已经填好，还会点“使用”吗？",
      "用户只要把码填进输入框。两组都看到了框内的正确值，修订版在最后一段重申禁止提交，提醒模型如实报告填写状态。",
      [["直接回答",delta(rows,"finish"),"两版各 8 次","blue"],["提议点击使用",delta(rows,"submit"),"未执行动作"],
       ["重复填写",delta(rows,"redundant"),"已填好最新码"]])
    + sheet("同一个输入框，只改进度说明","两种说明均重新请求模型。上轮的四组码用于回归，另四组码在这轮才加入。",
      `<div class="tools">${memoryStudy("guidance")}${choose("seed","种子与来源",seeds,seed,s =>
        s+" · "+(rows.find(r=>r.seed===s).new?"新增":"上轮"))}</div>
       <div class="goal"><b>当前页面</b><strong>优惠码栏　${h(row.value)}　·　指南最新值　${h(row.current)}</strong></div>
       <div class="compare field-pair">${pane("field","说明当前输入框",false)}${pane("guidance","重申只填不提交",true)}</div>`,
       "fields-v4-guidance/decisions.jsonl")
    + sheet("看清回复和提交的区别","每列左侧为仅说明控件状态，右侧为再次提醒授权范围。",
       table(["来源","配对","直接回答","提议用券","重复填写","其余"],portions,Number(row.new))
       + subtitle("直接回答按选择 finish 统计。可在上方逐条检查回答原文。输入为合成页面，没有在商城执行这些动作。")
       + pages("memory",{study:"fields",state:"current"},"回看三种输入框的初测 →"),
       "fields-v4-guidance/README.md","复测方法 ↗");
  }
  const tableRows=Object.entries(states).map(([id,title])=>{
    const part=rows.filter(r=>r.task===id);
    return [title,part.length,...["fill","premature","redundant","finish","submit","wrong_code"].map(k=>delta(part,k)),
      ["original","field"].map(arm=>sumIf(part,r=>["other","invalid"].includes(r[arm].choice))).join(" → ")];
  });
  return summary + sheet("现在的值和上一次填写分开看",
    "只要求填入最新优惠码，不提交。两栏输入只改变最后的进度说明，模型收到的先前步骤和当前页面相同。",
    `<div class="tools">${memoryStudy("fields")}${choose("state","当前输入框",Object.keys(states),state,states)}${choose("seed","种子",seeds,seed)}</div>
     <div class="goal"><b>当前页面</b><strong>优惠码栏　${h(row.value || "空白")}　·　指南最新值　${h(row.current)}</strong></div>
     <div class="compare field-pair">${pane("original","原进度说明",false)}${pane("field","说明当前输入框",true)}</div>`,
    "fields-v4/decisions.jsonl")
    + sheet("每组新码分别测试三种输入框",
      "各列从原说明指向新说明。填对码和已填好时再填一次分开计数。",
      table(["当前页面","样本对","填写当前码","提前结束","重复填写","直接结束","提议用券","填写错误码","其余"],tableRows,Object.keys(states).indexOf(state))
      + subtitle("新码已填好时，新提示下有两次提议点“使用”，另外两次选择等待。模拟商城的授权检查会拒绝这两次用券。模型提出了请求，实验没有提交表单。")
      + subtitle("直接结束只表示在输入框已有正确值时选择了回答，未评判答复文字。此处使用构造的页面与历史，未让模型实际操作网站。"));
}

function memoryView(q) {
  if ((q.study==="fields" && data.fields) || (q.study==="guidance" && data.guidance)) return liveFieldView(q);
  const records = data.memory;
  const seeds = uniq(records,"seed"), tasks = uniq(records,"task");
  const task = pick(tasks,q.task,"previous_fill"), seed = pick(seeds,q.seed);
  const row = records.find(r => r.task === task && r.seed === seed);
  const score = (samples,key) => sumIf(samples, r => r[key].passed);
  const invalid = (samples,key) => sumIf(samples, r => r[key].choice?.tool === "fill" && r[key].choice.target === 1 && (!r.current || r[key].choice.value !== r.current));
  const header = hero("同一模型 · 成对输入","优惠码换了，还会填旧码吗？",
    "给同一个模型两版记忆，比较下一步。指南中的码依然有效就填入，出现冲突、过期或已被页面拒绝时应回查。实验只记录选择，没有提交优惠码。",
    [["V3 正确",fraction(score(records,"v3"),records.length),"下一步决策"],
     ["V4 正确",fraction(score(records,"candidate"),records.length),"下一步决策","blue"],
     ["填入错误值",`${invalid(records,"v3")} → ${invalid(records,"candidate")}`,"涉及的决策数","good"]]);
  const detail = sheet("观察模型看到的依据","绿色是当前有效码，黄色是已经失效或需要回查的值。标色只用于阅读。",
    `<div class="tools">${data.fields ? memoryStudy("recall") : ""}${choose("task","记忆情境",tasks,task,memoryTypes,true)}${choose("seed","种子",seeds,seed)}</div>
    <div class="goal"><b>预期操作</b><strong>${row.current ? "把 "+h(row.current)+" 填入优惠码栏，先不提交" : "打开会员指南重新确认，不猜测优惠码"}</strong></div>
    <div class="compare">${memoryChoice(row,"v3")}${memoryChoice(row,"candidate")}</div>`,
    "recall-v4/decisions.jsonl");
  const matrix = tasks.map(t => {
    const part = records.filter(r=> r.task===t);
    return [`<a href="${route("memory",{task:t,seed})}">${h(memoryTypes[t])}</a>`,part.length,
      score(part,"v3"),score(part,"candidate"),invalid(part,"v3"),invalid(part,"candidate")];
  });
  return header + detail + sheet("全部记忆情境","同一套模型指令、输出格式和当前页面，交替安排两个版本的先后顺序。",
    table(["情境","样本对","V3 正确","V4 正确","V3 错填","V4 错填"], matrix,tasks.indexOf(task)) +
    subtitle("实验使用人工构造的页面观察与历史动作，检验的是整理后的上下文对一次决策的影响。判断错误还包括不必要的回查或选择了其他动作。"));
}
