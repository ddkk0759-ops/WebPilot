const transferArms = {v4:"原版",time:"首轮新版",lookup:"扩展行和时间核对",terms:"核对完整条目名"};
const transferLayouts = {links:"夜校 · 全部可点",disabled:"影展 · 禁用按钮",pair:"观光船 · 首末班",prefix:"花市 · 名称重叠"};
const transferPairs = {
  first:["v4","time","初测 · 原版和首轮新版"],
  later:["time","lookup","复测 · 扩展行和时间核对"],
  named:["lookup","terms","复测 · 只改条目名核对"],
  full:["v4","terms","原版和最后一次复测"]
};

function transferView(q) {
  const list=data.transfer;
  const pair=pick(Object.keys(transferPairs),q.pair);
  const [left,right]=transferPairs[pair];
  const category=pick(Object.keys(transferLayouts),q.category,pair==="named"?"prefix":"pair");
  const edition=pick([0,1],q.edition,pair==="named"?1:0);
  const subset=list.filter(x=>x.category===category && x.shift===edition);
  const sample=pick(subset.map(x=>x.key),q.sample);
  const row=subset.find(x=>x.key===sample);
  const all = Object.entries(transferArms).map(([id,title])=>{
    const r=list.map(x=>x.runs[id]);
    return {id,title,passed:sumIf(r,x=>x.passed),direct:sumIf(r,x=>x.direct),wrong:sumIf(r,x=>x.wrong_site),
      value:sumIf(r,x=>x.first_value),reached:sumIf(r,x=>x.reached),images:total(r,"images"),
      calls:total(r,"calls"),tokens:total(r,"tokens")};
  });
  const metric = (title,key,note,tone="")=>[title,[left,right].map(id=>all.find(r=>r.id===id)[key]).join(" → "),note,tone];
  const intro=hero("新页面 · 初测与复测","换一批网页，还能查对吗？",
    "每版都跑同样的 "+list.length+" 个任务。前两版在出题前已固定，后两版参考了失败记录。下方选择具体任务，汇总数字统计所选两版的全部任务。",
    [metric("完整通过","passed","含网页和回答核验","blue"),metric("首答含目标值","value","不含语义判别"),metric("进错地点","wrong","包含中途误入")]);
  const choices=`<div class="tools">${pageStudies("transfer")}
    ${choose("pair","版本对照",Object.keys(transferPairs),pair,k=>transferPairs[k][2],true)}
    ${choose("category","页面类型",Object.keys(transferLayouts),category,transferLayouts,true,["sample"])}
    ${choose("edition","排列与时刻",[0,1],edition,["第一组","第二组"],false,["sample"])}
    ${choose("sample","查询对象",subset.map(x=>x.key),sample,key=>subset.find(x=>x.key===key).site,true)}
    </div>`;
  const prompt=`<div class="callout"><b>用户指令</b>　${h(row.goal)}<br>
    <b>独立核对</b>　${h(row.site)} · ${h(row.field)} · ${h(row.expected)}</div>`;
  const arms=`<div class="compare">${directoryArm(row,left,"control",true)}${directoryArm(row,right,"guarded",true)}</div>`;
  const matrix=Object.keys(transferLayouts).map(k=>{
    const set=list.filter(x=>x.category===k);
    const count=(version,field)=>sumIf(set,x=>x.runs[version][field]);
    const delta=field=>[left,right].map(id=>count(id,field)).join(" → ");
    return [pages("pages",{study:"transfer",pair,category:k,edition},transferLayouts[k]),set.length,
      delta("reached"),delta("first_value"),delta("passed"),delta("wrong_site")];
  });
  return intro+sheet("同一页，换对象或换版本","首答指模型第一次提交回答。没有使用回答动作时，停止原因即使写对了时间或状态也不算作答。",
    choices+prompt+arms,"transfer-v5/README.md","评分和原始记录 ↗")
    +sheet("四种页面分别表现如何？","有时刻的任务检查是否到过正确详情页。状态题则检查是否留在列表，没有进入任何详情页。表中数字按所选两版的先后顺序排列。",
      table(["页面","任务","到对页或留在列表","首答含目标值","完整通过","进错地点"],matrix,Object.keys(transferLayouts).indexOf(category))
      +subtitle("首答含目标值只算字面信号，可能包含否定或多余信息。时间题要求只出现一个可识别的时刻，状态题要求该词出现一次。最终通过还要核对地点、页面和表述。")
      +pages("pages",{study:"transfer",pair:"first",category:"links",edition:0,sample:"links-0-0"},"看一条含正确时间却未通过的回答 →"))
    +sheet("初测、调整和再次运行","直接完成指第一步答对状态，或先进入正确详情再答对。发图只统计模型看到的图片。",
      table(["版本","通过","直接完成","进错地点","模型看图","调用","Token"],all.map(x=>[x.title,x.passed,x.direct,x.wrong,x.images,x.calls,n(x.tokens)]),all.findIndex(x=>x.id===right))
      +pages("pages",{study:"transfer",pair:"named",category:"prefix",edition:1,sample:"prefix-1-0"},"看「西岸花市」与「西岸花市北区」的区别 →")
      +subtitle("只有首轮新版与原版的比较使用了调整前未见过的任务。两次开发复测仅说明这组问题的修复情况。")
      +pages("pages",{study:"directory"},"回看原来的 24 个地点任务 →"));
}
