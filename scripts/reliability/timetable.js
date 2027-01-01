const scheduleArms = {original:"初测",emphasis:"只改入口识别",weekday:"再核对日期和项目"};
const scheduleLayouts = {rows:"日期在行头",columns:"日期在列头",blocks:"每天单独一栏"};
const schedulePairs = {
  facts:["emphasis","weekday","加上日期和项目核对"],
  link:["original","emphasis","只改入口识别"],
  both:["original","weekday","初测与两项改动"]
};

function scheduleArm(row, id, side) {
  const item = row.runs[id], name = scheduleArms[id];
  const path = `../reports/timetable-v5/${id}/${row.key}.zip`;
  const arrival = item.detail_screen;
  const screen = arrival || item.screen;
  const marked = arrival ? item.detail_numbered : item.numbered;
  const actions = item.actions.map((a,i) => `<li><span class="index">${i+1}</span><div>
    <strong>${h([a.tool ? label(verbs,a.tool) : "没有有效动作",a.text,a.value].filter(Boolean).join(" · "))}</strong>
    <small>${h(a.outcome)}</small></div></li>`).join("");
  return `<article class="arm ${side}" data-version="${id}">
    <div class="arm-title"><h3>${name} · ${n(item.steps)} 步</h3>${tag(item.passed,"核验通过","未通过")}</div>
    <div class="verdicts">${pill(item.reached?"到过指定页面":"未到指定页面",item.reached?"good":"bad")}
      ${pill(item.cell_hint?"已给出日期和项目提示":"无单元格提示",item.cell_hint?"good":"")}</div>
    <figure class="witness"><div><img src="data:image/jpeg;base64,${data.images[screen]}"
      alt="${name} · ${h(row.site)}${arrival?"详情页":"目录页"}"></div>
      <figcaption>${arrival?"首次到达详情":"初始目录"} · ${marked?"此图发给了模型":"此图仅供回放"}</figcaption></figure>
    <div class="callout ${item.passed?"good":"bad"}"><b>首次回答</b>　${h(item.first_answer || "未提交回答")}<br>
      <b>${item.passed?"最终回答":"结束原因"}</b>　${h(item.passed?item.answer:item.reason)}</div>
    <p class="meta">${n(item.calls)} 次调用 · ${n(item.images)} 张图 · ${n(item.tokens)} Token · ${n(item.invalid)} 次无效决策</p>
    <details data-role="schedule-detail-${side}"><summary>查看详情页的文字输入</summary>
      <pre tabindex="0">${h(item.arrival||"未到达详情页")}</pre></details>
    <details data-role="schedule-start-${side}"><summary>查看目录和首步输入</summary>
      <p class="meta">${item.numbered?"首步发送带编号截图":"首步只发送文字"}</p>
      <img class="schedule-list" alt="${name}的初始目录" src="data:image/jpeg;base64,${data.images[item.screen]}">
      <pre tabindex="0">${h(item.context)}</pre></details>
    <details data-role="schedule-steps-${side}"><summary>展开动作与反馈</summary><ol class="steps">${actions}</ol></details>
    ${sourceLinks?`<p class="meta"><a href="${path}">原始轨迹 ZIP ↗</a></p>`:""}
  </article>`;
}

function timetableView(q) {
  const rows=data.timetable;
  const pair=pick(Object.keys(schedulePairs),q.pair);
  const [left,right]=schedulePairs[pair];
  const layout=pick(Object.keys(scheduleLayouts),q.layout,"blocks");
  const questions=rows.filter(r=>r.layout===layout).sort((a,b)=>a.sample.localeCompare(b.sample));
  const samples=questions.map(r=>r.sample);
  const sample=pick(samples,q.sample,"0-2");
  const row=questions.find(r=>r.sample===sample);
  const results=id=>rows.map(r=>r.runs[id]);
  const delta=(key,items=rows)=>[left,right].map(id=>n(total(items.map(r=>r.runs[id]),key))).join(" → ");
  const intro=hero("地点查询 · 8 个问题 × 3 种排版","换一张时刻表，模型要试几次？",
    "同一地点有两天、每天两个时刻。保留原问题和数值，只改变表格方向或分栏方式。先点进指定详情，再按要求只答 HH:MM。下方比较的两轮都用本机 4B 模型。",
    [["完整通过",delta("passed"),"每轮 24 次","blue"],["模型调用",delta("calls"),"包含无效决策"],["发送图片",delta("images"),"不含仅供回放的截图"]]);
  const controls=`<div class="tools">${pageStudies("timetable")}
    ${choose("pair","比较哪一步",Object.keys(schedulePairs),pair,key=>schedulePairs[key][2],true)}
    ${choose("layout","时刻表排版",Object.keys(scheduleLayouts),layout,scheduleLayouts)}
    ${choose("sample","同一组问题",samples,sample,key=>questions.find(r=>r.sample===key).site,true)}</div>`;
  const prompt=`<div class="callout" data-schedule="goal"><b>用户指令</b>　${h(row.goal)}<br>
    <b>独立核对</b>　${h([row.site,row.day,row.field,row.expected].join(" · "))}</div>`;
  const attempts=`<div class="compare">${scheduleArm(row,left,"control")}${scheduleArm(row,right,"guarded")}</div>`;
  const totals=Object.entries(scheduleArms).map(([id,title])=>{
    const r=results(id);
    return [h(title),r.length,...["passed","direct","wrong","invalid","images","calls","tokens"].map(key=>n(total(r,key)))];
  });
  const byLayout=Object.entries(scheduleLayouts).map(([id,title])=>{
    const part=rows.filter(r=>r.layout===id);
    const target=pages("pages",{study:"timetable",pair,layout:id,sample},title);
    return [target,part.length,...["passed","direct","invalid","calls"].map(key=>delta(key,part))];
  });
  return intro+sheet("对照同一题的输入和回答","换排版会保留当前问题。点击现场图可放大，两侧的动作和文字输入也能展开。",
      controls+prompt+attempts,"timetable-v5/README.md","题目和复算方法 ↗")
    +sheet("哪种排版容易多走几步？","表内箭头从左侧版本指向右侧版本。直接完成要求第一步进入指定详情、第二步答对。",
      table(["排版","任务","通过","直接完成","无效决策","模型调用"],byLayout,Object.keys(scheduleLayouts).indexOf(layout)))
    +sheet("把少发图和答对放在一起看","首次运行时引擎已固定。后两轮用相同页面复测，结果只反映这 8 个问题。无效决策指无法解析为有效动作的模型输出。",
      table(["版本","任务","通过","直接完成","误入","无效决策","图片","调用","Token"],totals)
      +subtitle("先只核对加粗的条目名和相邻链接，再用可见文字与无障碍树交叉核对日期和字段。核对只提供提示，最终作答仍由模型完成。")
      +pages("pages",{study:"timetable",pair:"link",layout:"blocks",sample:"0-2"},"看一次少发图却没能作答的查询 →"));
}
