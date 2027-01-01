const lookupVersions = {original:"原版",revised:"出错后给示例",evidence:"核对字段",position:"再核对行位置"};
const lookupStarts = {live:"模型起步",inject:"注入一次格式错误"};
const lookupLayouts = {list:"列表",table:"表格",terms:"术语与定义"};
const lookupPairs = {
  both:["original","position","原版与最新版"],
  hint:["original","revised","只加纠错示例"],
  field:["revised","evidence","再核对字段"],
  position:["evidence","position","再核对行位置"]
};

function lookupArm(row, id, prefix, side) {
  const name = prefix+id;
  const run = row.runs[name];
  const first = run.steps.find(step=>step.context);
  const firstText = first.action==="finish" ? first.value :
    first.action ? "提议"+label(verbs,first.action) : "没有有效动作";
  const history = run.steps.map((step,i)=>{
    const injected = !step.context;
    const title = injected ? "注入无效动作 · 没有调用模型" :
      [step.action ? label(verbs,step.action) : "无效动作",step.value].filter(Boolean).join(" · ");
    return `<li class="${step.code==="invalid_decision"?"fault":""}">
      <span class="index">${i+1}</span><div><strong>${h(title)}</strong>
      <small>${h(step.detail)}</small>${injected?"":`<details data-role="card-${side}-${i}">
        <summary>${step.image?"含截图":"纯文字"} · ${n(step.tokens)} Token · 展开输入</summary>
        <pre tabindex="0">${h(step.context)}</pre></details>`}</div></li>`;
  }).join("");
  const final = run.passed ? run.answer : run.reason;
  return `<article class="arm ${side}" data-card="${name}">
    <div class="arm-title"><h3>${lookupVersions[id]}</h3>${tag(run.passed,"核验通过","未通过")}</div>
    <div class="edges">${pill(run.calls+" 次调用")}${pill(run.images+" 张图")}
      ${pill(n(run.tokens)+" Token")}${run.hinted?pill("用过回答示例","note"):""}</div>
    ${kv("首次提议",h(firstText))}
    <p class="callout ${run.passed?"good":"bad"}"><b>${run.passed?"最终回答":"结束原因"}</b>　${h(final)}</p>
    <details data-role="card-steps-${side}"><summary>展开 ${run.steps.length} 步记录与模型输入</summary>
      <ol class="steps lookup-steps">${history}</ol></details>
    ${sourceLinks?`<p class="meta"><a href="../reports/lookup-v5/${name}/${h(row.key)}.zip">完整轨迹 ZIP ↗</a></p>`:""}
  </article>`;
}

function lookupView(q) {
  const rows = data.lookup;
  const start = pick(Object.keys(lookupStarts),q.start);
  const prefix = start==="live"?"live-":"";
  const pair = pick(Object.keys(lookupPairs),q.pair);
  const [left,right] = lookupPairs[pair];
  const run = (row,id)=>row.runs[prefix+id];
  const changed = rows.filter(r=>run(r,left).passed!==run(r,right).passed);
  const row = rows.find(r=>r.key===q.sample) || changed[0] || rows[0];
  const next = changed[(changed.indexOf(row)+1)%changed.length];
  const totalFor = (id,key)=>rows.reduce((sum,r)=>sum+Number(run(r,id)[key]),0);
  const delta = key=>n(totalFor(left,key))+" → "+n(totalFor(right,key));
  const intro = prefix ?
    "直接从资料详情页开始。模型自己选择第一步，回答要与所问字段完全一致，保留空格、编号和单位。" :
    "先给两个版本同一个不存在的读取工具。解析器拒绝后才让模型接手。注入步骤不消耗模型调用，单独观察后续能否恢复。";
  const headline = hero(lookupStarts[start]+" · 12 张资料页","能把字段值原样读出来吗？",intro,[
    ["完整通过",delta("passed"),"每侧 "+rows.length+" 题","blue"],
    ["首次就答对",delta("direct"),"从模型接手算起"],
    ["模型调用",delta("calls"),"包含重试"]
  ]);
  const labels = Object.fromEntries(rows.map(r=>[r.key,r.name+" · "+r.field]));
  const tools = `<div class="tools">${decisionStudy("lookup")}
    ${choose("start","起步方式",Object.keys(lookupStarts),start,lookupStarts)}
    ${choose("pair","对比版本",Object.keys(lookupPairs),pair,id=>lookupPairs[id][2])}
    ${choose("sample","资料和字段",uniq(rows,"key"),row.key,labels,true)}
    ${next && next!==row?pages("decisions",{study:"lookup",start,pair,sample:next.key},"下一题差异 →"):""}</div>`;
  const gained = sumIf(changed,r=>run(r,right).passed);
  const compare = sheet(lookupVersions[left]+" → "+lookupVersions[right],
    "只在右侧通过 "+gained+" 题，只在左侧通过 "+(changed.length-gained)+" 题。两侧从相同首屏开始。",tools+
    `<div class="goal"><b>原问题</b><strong>${h(row.goal)}</strong></div>
      <div class="compare">${lookupArm(row,left,prefix,"baseline")}${lookupArm(row,right,prefix,"guarded")}</div>
      <div class="retry-evidence">
        <figure class="witness"><div><img alt="${h(row.name)}的资料页" src="data:image/jpeg;base64,${data.images[row.screen]}"></div>
          <figcaption>${lookupLayouts[row.layout]} · 相同首屏，点击放大核对</figcaption></figure>
        <div><h3>${h(row.field)}　${h(row.expected)}</h3>
          <p>核验时还会读一次当前页面。标题、字段、可见值和回答都要对上。多写解释或漏掉空格也可能被拒绝。</p>
          <p>右侧展示的用量只统计真正发给模型的输入和输出。预览图不一定发给模型，展开记录可逐步查看。</p>
        </div>
      </div>`,"lookup-v5/runs.csv","逐次记录 CSV ↗");
  const versions = Object.keys(lookupVersions);
  const totals = versions.map(id=>[lookupVersions[id],totalFor(id,"passed")+" / "+rows.length,
    ...["direct","invalid","images","calls","tokens"].map(key=>n(totalFor(id,key)))]);
  return headline+compare+sheet("同一组题，四种处理方式",lookupStarts[start]+"。两种起步方式各有四组，互相独立统计。"+
    (prefix?"":"无效动作列只数真实模型的错误。"),
    table(["版本","完整通过","首次就答对","无效动作","发送图片","模型调用","总 Token"],totals,versions.indexOf(right))+
    subtitle("依次加上纠错示例、字段核对和屏幕位置检查。最后一版要求字段名与值在同一行内可见。模型仍自行提交答案。这些题经过重复调试，只反映模拟资料页上的表现。"),
    "lookup-v5/README.md","查看实验口径 ↗");
}
