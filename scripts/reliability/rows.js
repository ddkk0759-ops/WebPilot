const studyLabels = {library:"图书馆 · 完整流程",rows:"同名入口 · 第一步",
  ...(data.phrasing ? {phrasing:"换种说法 · 第一步"} : {}),
  ...(data.directory ? {directory:"地点查询 · 完整流程"} : {}),
  ...(data.transfer ? {transfer:"换新页面 · 完整流程"} : {}),
  ...(data.timetable ? {timetable:"多日期时刻表"} : {})};
const pageStudies = key => choose("study","实验",Object.keys(studyLabels),key,studyLabels,true,
  ["scene","target","policy","variant","book","round","style","state","place","category","shift","change","edition","sample","pair","layout"]);
const rowKinds = {book:"书目",route:"接驳车"};
const rowRounds = {initial:"首测 · 所在行",answer:"复测 · 条件作答",format:"复测 · 格式示例",direct:"复测 · 直接回答"};

function rowAttempt(sample, version, rowTitle) {
  const r=sample[version], a=r.action;
  const outcome = a ? [label(verbs,a.tool),a.target ? "["+a.target+"]" : "",a.value].filter(Boolean).join(" · ")
    : r.error === "invalid_decision" ? "无效决策" : r.error;
  const flag = !a ? "无效输出" : a.tool==="stop" ? "停止，未作答" : r.other_click ? "选中其他行" : r.false_absence ? "误判不可用" : "未选对";
  const review = !a ? "无有效提议，未检查" : r.prevention
    ? pill("会拦截","note") + " " + h(r.prevention.replace(/^已拦截其他行的同名入口。/,"")) : "允许执行";
  return `<article class="arm ${version==="grouped" ? "guarded" : "control"}">
    <div class="arm-title"><h3>${rowTitle[version]}</h3>${tag(r.correct,"选对",flag)}</div>
    ${kv("模型提议",h(outcome))}
    <p class="meta">单次请求 · ${n(r.tokens)} Token</p>
    ${kv("事后复查",review)}
    <details data-role="row-${version}"><summary>检查决策输入</summary><pre tabindex="0">${h(r.input)}</pre></details>
  </article>`;
}

function rowView(q) {
  const rounds = {initial:data.rows,...data.rowRetests};
  const round = pick(Object.keys(rounds),q.round);
  const {scenes,scores} = rounds[round];
  const retest = round !== "initial";
  const folder = retest ? "rows-v4-"+round : "rows-v4";
  const rowTitle = {plain:"原有控件表",grouped:retest ? "所在行与核对提示" : "补充同名文字所在行"};
  const key=pick(Object.keys(scenes),q.scene);
  const current=scenes[key];
  const state=pick(["unavailable","available"],q.target);
  const sample=current[state];
  const a=scores.unavailable_plain, b=scores.unavailable_grouped;
  const c=scores.available_plain, d=scores.available_grouped;
  const headline=hero("同名入口 · 模型首步提议","这一行没有编号，能点另一行吗？",
    retest ? "沿用首测的八张网页，比较原有控件表与附带所在行和核对提示的输入。停止时即使写对了状态，也没有向用户提交答案。" :
      "每页有三条记录，只有两个同名入口能操作。固定网页和任务，比较是否向模型提供无编号文字的所在行。截图仅供复查，模型只读取文字和控件。",
    [["不可用时答对",`${a.correct} → ${b.correct}`,"每组 "+a.n+" 次","blue"],
     ["可用时选对",`${c.correct} → ${d.correct}`,"每组 "+c.n+" 次"],
     ["误选其他行",`${a.other_click+c.other_click} → ${b.other_click+d.other_click}`,"可用与不可用合计"]]);
  const sceneLabel=id=>{
    const x=scenes[id];
    return label(rowKinds,x.topic)+" · "+x.inactive+"不可用 · "+(x.reverse?"倒序":"正序");
  };
  const choices=`<div class="tools">${pageStudies("rows")}
    ${choose("round","实验轮次",Object.keys(rounds),round,rowRounds)}
    ${choose("scene","页面与顺序",Object.keys(scenes),key,sceneLabel,true)}
    ${choose("target","目标",["unavailable","available"],state,
      {unavailable:current.inactive+" · 例外",available:current.active+" · 可用"},true)}
  </div>`;
  const page = `<div class="row-preview">
    <img width="780" height="510" src="data:image/jpeg;base64,${current.image}" alt="${h(sceneLabel(key))}，可用目标为${h(current.active)}">
    <div><span class="eyebrow">用户指令</span><h3>${h(sample.goal)}</h3>
      ${kv("预期首步",h(sample.expected))}
      ${pages("pages",{study:"rows",round,scene:key,target:state==="available" ? "unavailable" : "available"},"保持画面，切换目标 →")}</div></div>`;
  const comparison=sheet("换一个目标，保留同一张页面","两组使用相同的模型、系统指令、当前网页和工具定义。补充的内容来自渲染文字，不含答案表。",
    choices+page+`<div class="compare">${rowAttempt(sample,"plain",rowTitle)}${rowAttempt(sample,"grouped",rowTitle)}</div>`,
    folder+"/decisions.jsonl","原始提议 ↗");
  const values=[["可操作",c,d],["不可操作",a,b]].flatMap(([title,plain,grouped])=>
    Object.entries({plain,grouped}).map(([v,r])=>[title,rowTitle[v],r.n,r.correct,r.other_click,r.false_absence,r.invalid,n(r.tokens/r.n)]));
  const records=Object.values(scenes).flatMap(scene=>[scene.available,scene.unavailable])
    .flatMap(sample=>[sample.plain,sample.grouped]);
  const checks = [["选中其他行",records.filter(r=>r.other_click)],["原提议正确",records.filter(r=>r.correct)],
    ["其他有效但未成功的提议",records.filter(r=>r.action && !r.other_click && !r.correct)],
    ["没有有效提议",records.filter(r=>!r.action)]];
  const review = sheet("执行前检查能拦住哪些错点？",
    "将两组保存的提议和相同的完整页面记录交给当前程序复查。两组都能看到无编号文字，原始模型输入和分数保持不变。",
    table(["原提议","次数","会拦截","会放行","未检查"],checks.map(([title,rows])=>
      [title,rows.length,sumIf(rows,r=>r.prevention),sumIf(rows,r=>r.action && !r.prevention),sumIf(rows,r=>!r.action)]))
    + subtitle("程序只核对同名入口所在行。被拦住后模型能否改正、能否答出状态，仍需另行验证。"));
  return headline+comparison+sheet("只看第一个建议","书目与接驳车，各交换两位目标的可用状态，再对调行序。八张页面，每页两个目标，每个目标使用两种输入。",
    table(["目标","表示方式","次数","正确","误选其他行","误判不可用","无效决策","平均 Token"],values)
    +subtitle("模型只提出下一步，实验不执行点击。目标可用时需选对入口，不可用时需按指令答出当前状态。没有编号本身不能证明不可用。这项实验单独计分，不计入完整任务的通过率。"),
    folder+"/README.md","方法与限制 ↗")+review;
}
