const wordingNames = {spoken:"口语表达",explicit:"明确条件"};
const availabilityNames = {closed:"不可用",open:"可查询"};
const locationNames = {ferry:"渡口时刻表",gallery:"展厅开放时间",service:"办事窗口"};
const directoryArms = {v4:"原版",v5:"改措辞识别",rows:"补充所在行",route:"按需发图",time:"核对时间"};
const directoryPairs = {
  all:["v4","time","原版与核对时间"],
  words:["v4","v5","只改措辞识别"],
  discover:["v5","rows","补充所在行和措辞"],
  vision:["rows","route","只改发图条件"],
  clock:["route","time","只改时间提示"]
};
const wordControls = (state,style) =>
  choose("state","目标状态",Object.keys(availabilityNames),state,availabilityNames)
  + choose("style","用户说法",Object.keys(wordingNames),style,wordingNames);
const switchWording = (opts,style) => {
  const next=style==="spoken" ? "explicit" : "spoken";
  return pages("pages",{...opts,style:next},"保持页面，换成"+wordingNames[next]+" →");
};

function phraseArm(point,arm) {
  const a=point.action;
  const answer=a ? [label(verbs,a.tool),a.target ? "["+a.target+"]" : "",a.value].filter(Boolean).join(" · ") : "无效输出";
  return `<article class="arm ${arm==="v4"?"control":"guarded"}">
    <div class="arm-title"><h3>${directoryArms[arm]}</h3>${tag(point.correct,"正确","未通过")}</div>
    ${kv("首步建议",h(answer))}
    <details data-role="phrase-${arm}"><summary>查看原始文字输入</summary><pre tabindex="0">${h(point.context)}</pre></details>
    <p class="meta">1 次调用 · ${n(point.tokens)} Token${sourceLinks ? `　<a href="../reports/phrasing-v5/${arm}.jsonl">本轮记录 ↗</a>` : ""}</p>
  </article>`;
}

function phrasingView(q) {
  const scenes=data.phrasing;
  const place=pick(Object.keys(scenes),q.place,"table-1");
  const style=pick(Object.keys(wordingNames),q.style);
  const state=pick(Object.keys(availabilityNames),q.state);
  const row=scenes[place], example=row[state][style];
  const groups = Object.entries(availabilityNames).flatMap(([s,label])=>
    Object.entries(wordingNames).map(([p,name])=>{
      const pairs=Object.values(scenes).map(x=>x[s][p]);
      const count=arm=>sumIf(pairs,x=>x[arm].correct);
      return {s,p,label,name,before:count("v4"),after:count("v5"),size:pairs.length};
    }));
  const metrics=groups.slice(0,2).map(g=>[g.name,`${g.before} → ${g.after}`,"不可用 · 各 "+g.size+" 次","blue"]);
  const open=groups.slice(2);
  metrics.push(["可用时选对",total(open,"before")+" → "+total(open,"after"),"两种说法合计"]);
  const header=hero("同页换问法 · 文字输入","没说“如果”，条件还算数吗？",
    "同一地点、同一张网页，只改提问方式。模型要找到能点的那一行，或在状态符合条件时直接作答。指标只看第一步。",metrics);
  const choices=`<div class="tools">${pageStudies("phrasing")}
     ${choose("place","网页与行序",Object.keys(scenes),place,k=>(k.startsWith("table")?"运动场":"自提站")+(k.endsWith("1")?" · 倒序":" · 正序"),true)}
     ${wordControls(state,style)}</div>`;
  const content=`<div class="row-preview"><img width="780" height="460" src="data:image/png;base64,${row.image}" alt="用户提问时的四行地点列表">
    <div><span class="eyebrow">用户指令</span><h3>${h(example.goal)}</h3>
    ${switchWording({study:"phrasing",place,state},style)}</div></div>
    <div class="compare">${phraseArm(example.v4,"v4")}${phraseArm(example.v5,"v5")}</div>`;
  return header+sheet("两次提议，用的是同一张网页","每页有三个真正的链接。模型只读取文字和控件，截图供复查。",choices+content,
    "phrasing-v5/README.md","复查方法 ↗")
    +sheet("四张页面上的首步正确数","这里使用保留所在行的那一组输入。另有一组去掉所在行的对照，见原始记录。",
      table(["目标状态","用户说法","原版","改措辞识别"],groups.map(g=>[g.label,g.name,`${g.before}/${g.size}`,`${g.after}/${g.size}`]),groups.findIndex(g=>g.s===state && g.p===style))
      +subtitle("采集这些页面时预先给出了网页按钮名。实际使用时，用户可能只提地点。下面的完整测试从用户原话开始，记录了途中点错的位置。")
      +pages("pages",{study:"directory",style,state},"换到完整地点查询 →"));
}

function directoryArm(row,arm,side,transfer=false) {
  const r=row.runs[arm];
  const title=transfer ? transferArms[arm] : directoryArms[arm];
  const initial=r.initial_image ? "首步发送了带编号截图" : "首步只发文字，截图供回放";
  const actions = r.actions.map((a,i)=>`<li><span class="index">${i+1}</span><div>
    <strong>${h([a.tool ? label(verbs,a.tool) : "无效输出",a.text,a.value].filter(Boolean).join(" · "))}</strong>
    <small>${h(a.outcome)}</small></div></li>`).join("");
  const path=`../reports/${transfer ? "transfer-v5" : "directory-v5"}/${arm}/${row.key}.zip`;
  return `<article class="arm ${side}">
    <div class="arm-title"><h3>${title} · ${r.steps} 步</h3>${tag(r.passed,"通过核验","未通过")}</div>
    <div class="verdicts">${transfer ? pill(r.first_value?"首答含目标值":"首答未含目标值",r.first_value && r.first_pass?"good":"note")
      : pill(r.rows?"已关联同名行":"未关联同名行",r.rows?"good":"note")}
    ${pill(r.wrong_site?"进过其他地点":"没有进错地点",r.wrong_site?"bad":"good")}</div>
    <figure class="witness"><div><img src="data:image/jpeg;base64,${data.images[r.screen]}" alt="${title}的第一步现场"></div>
    <figcaption>${initial}</figcaption></figure>
    <div class="callout">${transfer ? `<b>首次作答</b>　${h(r.first_answer || "没有提交回答")}<br>` : ""}
    <b>${r.passed?(transfer ? "核验结果" : "提交的回答"):"结束原因"}</b>　${h(r.passed ? (transfer && r.first_pass ? "首次作答通过" : r.answer) : r.reason)}
    ${r.rejected?"<br>首次回答含预期时间，但未满足核验条件。可展开查看原话。":""}</div>
    <details data-role="lookup-input-${side}"><summary>查看第一步的文字输入</summary><pre tabindex="0">${h(r.context)}</pre></details>
    ${r.arrival ? `<details data-role="lookup-arrival-${side}"><summary>查看到达目标详情时的文字输入</summary><pre tabindex="0">${h(r.arrival)}</pre></details>` : ""}
    <details data-role="lookup-steps-${side}"><summary>展开动作与反馈</summary><ol class="steps">${actions}</ol></details>
    <p class="meta">${r.calls} 次调用 · ${r.images} 张图 · ${n(r.tokens)} Token${sourceLinks ? `　<a href="${h(path)}">轨迹 ZIP ↗</a>` : ""}</p>
  </article>`;
}

function directoryView(q) {
  const items=data.directory, category=pick(Object.keys(locationNames),q.category,"gallery");
  const shift=pick([0,1],q.shift), style=pick(Object.keys(wordingNames),q.style);
  const state=pick(Object.keys(availabilityNames),q.state);
  const row=items.find(x=>x.category===category && x.shift===shift && x.style===style && x.state===state);
  const change=pick(Object.keys(directoryPairs),q.change);
  const [left,right]=directoryPairs[change];
  const overall=Object.entries(directoryArms).map(([id,title])=>{
    const runs=items.map(x=>x.runs[id]);
    return {id,title,passed:sumIf(runs,r=>r.passed),direct:sumIf(runs,r=>r.direct),wrong:sumIf(runs,r=>r.wrong_site),
      images:total(runs,"images"),calls:total(runs,"calls"),tokens:total(runs,"tokens")};
  });
  const compareMetric=(name,field,note,tone="")=>[name,[left,right].map(id=>n(overall.find(x=>x.id===id)[field])).join(" → "),note,tone];
  const header=hero("完整任务 · 本机模型","没写按钮名，也能查对地点吗？",
    "渡口、展厅和办事窗口各有四个地点，入口文字相同。查询开放时间，或在指定状态下只回复状态。汇总数字随版本对照变化，涵盖全部 "+items.length+" 个任务。",
    [compareMetric("完整通过","passed","每版 "+items.length+" 次","blue"),compareMetric("进错地点","wrong","按任务计"),compareMetric("模型看图","images","含重试")]);
  const options=`<div class="tools">${pageStudies("directory")}
    ${choose("change","版本对照",Object.keys(directoryPairs),change,k=>directoryPairs[k][2],true)}
    ${choose("category","查询类型",Object.keys(locationNames),category,locationNames)}
    ${choose("shift","页面", [0,1],shift,["第一组","第二组"])}
    ${wordControls(state,style)}</div>`;
  const goal=`<div class="callout"><b>用户指令</b>　${h(row.goal)}<br>
    <b>独立核对</b>　${h(row.site)} · ${h(row.expected)}</div>
    ${switchWording({study:"directory",category,shift,state,change},style)}`;
  const arms=`<div class="compare">${directoryArm(row,left,"control")}${directoryArm(row,right,"guarded")}</div>`;
  return header+sheet("查到正确答案，途中也可能进错页面","每组更换一个不可用地点和行序。两侧的可见地点、原文和控件一致。蓝色编号只画在发给模型的图片上。",
    options+goal+arms,"directory-v5/README.md","试验设置 ↗")
    +sheet("逐版核对全部任务","直接完成指一次作答或打开正确详情后立即答对。进入过其他地点会另行计数，即使最后答对也保留记录。",
      table(["版本","通过","直接完成","进错地点","模型看图","调用","Token"],overall.map(x=>[x.title,x.passed,x.direct,x.wrong,x.images,x.calls,n(x.tokens)]),overall.findIndex(x=>x.id===right))
      +subtitle("后三版使用这些任务排查过问题。这里展示固定页面上的开发复测。只认明确的时间和有限的文字形式，附加说明可能导致核验失败。")
      +pages("pages",{study:"transfer"},"换到未参与本轮调试的新页面 →")
      +pages("pages",{study:"phrasing",state,style},"只看更换说法的首步对照 →"));
}
