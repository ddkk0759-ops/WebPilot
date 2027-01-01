function decisionStudy(current) {
  return choose("study","实验",["full","retry","lookup"],current,
    {full:"商城完整任务",retry:"出错后的第一步",lookup:"读出字段原文"},false,
    ["contrast","task","seed","vary","fixed","sample","start","pair"]);
}
const retryNames = {
  retry:"原反馈",feedback:"文字提示",example:"附回答示例",object:"JSON",schema:"JSON Schema",
  text:"纯文字",image:"文字加截图"
};
const retryFactors = {format:"输出格式",picture:"页面截图",hint:"加文字提示",example:"加回答示例",switch:"文字提示换成示例"};
const retryOptions = {
  format:[1,"object","schema"],picture:[2,"text","image"],hint:[0,"retry","feedback"],
  example:[0,"retry","example"],switch:[0,"feedback","example"]
};
const retryLabels = {"directory-v5":"地点","transfer-v5":"多字段","timetable-v5":"星期表"};

function retryArm(row, arm, side) {
  const result = row.arms[arm];
  const [hint, format, picture] = arm.split("_");
  const body = picture === "image" ? row.context :
    row.context.split("\n").filter(line=>line!==data.retry.mark).join("\n");
  const text = body + (hint==="retry" ? "" : "\n"+data.retry[hint]);
  const value = !result.valid ? result.error :
    result.finished ? result.value : "提议"+label(verbs,result.tool)+"，本次未执行。";
  const verdict = !result.valid ? "格式无效" :
    !result.finished ? "没有回答" : result.accepted ? "符合原题" : "未通过原题判分";
  return `<article class="arm ${side}" data-retry="${arm}">
    <div class="arm-title"><h3>${retryNames[hint]}</h3>${tag(result.accepted,verdict,verdict)}</div>
    <div class="edges">${pill(retryNames[format])}${pill(retryNames[picture])}</div>
    <div class="callout ${result.accepted?"good":"bad"}">${h(value)}</div>
    <p class="meta">输入 ${n(result.input)} · 输出 ${n(result.tokens-result.input)} · 合计 ${n(result.tokens)} Token</p>
    <details data-role="retry-raw-${side}"><summary>模型原始输出</summary>
      <pre tabindex="0">${h(result.raw)}</pre></details>
    <details data-role="retry-text-${side}"><summary>本步页面和历史提示</summary>
      <pre tabindex="0">${h(text)}</pre></details>
  </article>`;
}

function retryView(q) {
  const {rows,eligible} = data.retry;
  const factors = Object.keys(retryFactors);
  const vary = pick(factors,q.vary,"format");
  const [axis,...options] = retryOptions[vary];
  const pairs = {};
  for (const name of Object.keys(rows[0].arms)) {
    const parts = name.split("_");
    const slot = options.indexOf(parts.splice(axis,1)[0]);
    if (slot<0) continue;
    (pairs[parts.join("_")] ??= [])[slot] = name;
  }
  const fixed = pick(Object.keys(pairs),q.fixed);
  const [left,right] = pairs[fixed];
  const passed = (row,id) => row.arms[id].accepted;
  const diff = rows.filter(row=>passed(row,left)!==passed(row,right));
  const row = rows.find(item=>item.key===q.sample) || diff[0] || rows[0];
  const next = diff[(diff.indexOf(row)+1)%diff.length];
  const gained = sumIf(diff,item=>passed(item,right));
  const count = (id,key) => sumIf(rows,r=>r.arms[id][key]);
  const metric = key => count(left,key)+" → "+count(right,key);
  const [first,second] = options.map(id=>retryNames[id]);
  const labels = Object.fromEntries(rows.map((r,i)=>[r.key,
    (i+1)+" · "+retryLabels[r.key.split("/")[0]]+" · "+r.expected]));
  const name = key=>key.split("_").map(part=>retryNames[part]).join(" · ");
  const headline = hero("本地模型 · 每题只重试一步","格式错了，下一步能答对吗？",
    "模型第一次输出的动作无效。保留同一页内容和历史，只改一个条件，检查下一次能否直接按要求回答。没有执行新动作，也没有计入后续补救。",
    [["格式有效",metric("valid"),"本地能解析动作"],
     ["提交答案",metric("finished"),"选择了结束并回答"],
     ["符合原题",metric("accepted"),"每侧 "+rows.length+" 题","blue"]]);
  const tools = `<div class="tools">${decisionStudy("retry")}
    ${choose("vary","只改一个条件",factors,vary,retryFactors,false,["fixed"])}
    ${choose("fixed","保持不变",Object.keys(pairs),fixed,name,true)}
    ${choose("sample","样本与参考值",uniq(rows,"key"),row.key,labels)}
    ${next && next!==row ? pages("decisions",{study:"retry",vary,fixed,sample:next.key},"下一题差异 →") : ""}
  </div>`;
  const picture = pairs[fixed].filter(id=>id.endsWith("_image"));
  const caption = picture.length===2 ? "两侧都收到此图" : picture.length===0 ? "两侧都只收到文字，此图供核对" : "仅右侧收到此图";
  const compare = sheet(first+" → "+second,"保持"+name(fixed)+"。只在右侧答对 "+gained+" 题，只在左侧答对 "+(diff.length-gained)+" 题。",
    tools+`<div class="goal"><b>原问题</b><strong>${h(row.goal)}</strong></div>
    <div class="compare">${retryArm(row,left,"baseline")}${retryArm(row,right,"guarded")}</div>
    <div class="retry-evidence">
      <figure class="witness"><div><img alt="第 ${row.step} 步页面" src="data:image/jpeg;base64,${data.images[row.screen]}"></div>
        <figcaption>${caption} · 点击放大核对</figcaption></figure>
      <div><h3>参考值　${h(row.expected)}</h3>
        <p>依据原题的规则评分。有些题只允许返回时间，多写说明也可能未通过。没有向模型额外提供参考答案。</p>
        <p>格式有效仅表示动作能解析，编号是否存在、操作能否成功都需要另行检查。</p>
      </div>
    </div>`,row.path,"查看第 "+row.step+" 步原轨迹 ZIP ↗");
  const entries = Object.keys(rows[0].arms);
  const totals = entries.map(id=>[name(id),count(id,"valid"),count(id,"finished"),
    count(id,"accepted")+" / "+rows.length,n(rows.reduce((sum,item)=>sum+item.arms[id].tokens,0))]);
  const sources = sourceLinks ? `<p class="meta">
    <a href="../reports/format-retry-v5/replies.jsonl">原反馈输出 ↗</a> ·
    <a href="../reports/format-feedback-v5/replies.jsonl">文字提示输出 ↗</a> ·
    <a href="../reports/format-example-v5/replies.jsonl">附示例输出 ↗</a></p>` : "";
  return headline + compare + sheet("每一组都保留","共 "+eligible+" 条符合条件的历史记录。按原题去重后有 "+rows.length+" 题，每题在 "+entries.length+" 种设置各发一次请求。",
    table(["配置","格式有效","提交答案","符合原题","总 Token"],totals,entries.indexOf(right))+
    subtitle("蓝色行对应右侧。三轮先后采集，每轮内轮换四种配置。只涵盖目标已可见、上一步格式出错的时间查询。示例根据部分样本调过，不能用这里的结果估计完整任务成功率。")+sources,
    "format-retry-v5/README.md","查看取样及判分 ↗");
}
