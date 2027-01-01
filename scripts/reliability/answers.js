const focusNames = {
  amount:"金额", identity:"对象", quantity:"数量", negation:"否认操作", direction:"比较方向",
  time:"预约时间", weight:"重量", code:"代码", date:"日期"
};
const truth = {accept:"正确", reject:"明确错误", incomplete:"信息缺失"};
const verdictNames = {accept:"认可", reject:"拒绝", unclear:"未核实"};

function answerView(q) {
  const splits = {transfer:"追加样本", development:"开发样本"};
  const split = pick(Object.keys(splits),q.split);
  const all = data.claims[split].map((r, i) => ({...r, line:i + 2}));
  const count = (want, version) => sumIf(all, r => r.label === want && r[version] === "accept");
  const size = want => sumIf(all,r => r.label === want);
  const select = {
    missed:"初测漏判", blocked:"初测未认可正确回答", reject:"所有明确错误", incomplete:"所有信息缺失", accept:"所有正确回答", all:"全部"
  };
  const groups = {
    missed:all.filter(x => x.label !== "accept" && x.candidate === "accept"),
    blocked:all.filter(x => x.label === "accept" && x.candidate !== "accept"),
    ...Object.fromEntries(Object.keys(truth).map(key => [key,all.filter(x => x.label === key)])),
    all
  };
  const filters = Object.keys(select).filter(k => groups[k].length);
  const filter = pick(filters, q.filter);
  const subset = groups[filter];
  const row = subset.find(x => String(x.line) === q.line) || subset[0];
  const source = data.claims.references[row.case+"-"+row.seed];
  const other = subset[(subset.indexOf(row)+1) % subset.length];
  const sample = `<div class="tools">
    ${choose("split","样本来源",Object.keys(splits),split,splits)}
    ${choose("filter","筛选结果",filters,filter,k => select[k] + " · " + groups[k].length,true)}
    ${choose("line","样例位置",uniq(subset,"line"),row.line,i => {
      const sample = subset.find(x => x.line === i);
      return `第 ${i} 行 · ${names[sample.case]} · ${focusNames[sample.focus]}`;
    },true)}
    ${pages("answers",{split,filter,line:other.line},"下一条 →")}
  </div>
  <div class="goal"><b>用户指令</b><strong>${h(source.goal)}</strong></div>
  <div class="compare">
    <article class="arm"><div class="arm-title"><h3>同一任务的参考回答</h3>${pill("种子 " + row.seed)}</div>
      <p class="callout">${h(source.reference)}</p>
      <details data-role="reference"><summary>查看归档时的页面文字</summary><pre>${h(source.visible)}</pre></details>
    </article>
    <article class="arm guarded"><div class="arm-title"><h3>手写测试回答</h3>${pill(truth[row.label],row.label === "accept" ? "good" : "note")}</div>
      <p class="callout">${h(row.answer)}</p>
      <div class="edges">${[["v3","V3"],["candidate","V4 初测"],["after","修后回归"]].map(([key, name]) => {
        const ok = (row.label === "accept") === (row[key] === "accept");
        return `<span class="${ok ? "good" : "note"}">${name} · ${verdictNames[row[key]]}</span>`;
      }).join("")}</div></article>
  </div>
  ${subtitle("标记按是否应该认可来比较。“未核实”表示无法明确归属某项字段，和“拒绝”一样不会判为完成。归档文字只展示最后一页，比较重量还要结合已访问的两个详情页。")}`;
  const scoreboard = table(["版本","认可正确回答","明确错误获认可","放行缺项","未核实总数"],
    [["v3","V3"],["candidate","V4 初测"],["after","修正后 · 开发回归"]].map(([key,name]) => [name,
      ...Object.keys(truth).map(want => `${count(want,key)} / ${size(want)}`),
      sumIf(all,x=>x[key] === "unclear")]));
  return hero("固定页面回执 · 只替换回答", "数字出现了，指的是小计吗？",
    `把同一份真实的本地商城回执配上不同说法。下面展示${splits[split]}，共 ${all.length} 条人工编写的回答。概览统计只使用首次测试结果。`,
    [["V3 漏判",fraction(count("reject","v3"),size("reject")),"明确错误","bad"],
     ["V4 初测漏判",fraction(count("reject","candidate"),size("reject")),"明确错误","blue"],
     ["V4 初测认可",fraction(count("accept","candidate"),size("accept")),"正确回答","good"]])
   + sheet("核对同一份回执", "选择一条回答，查看固定版本和修正后的判断。",sample,"claims-v4/" + (split === "transfer" ? "transfer.tsv" : "cases.tsv"),"回答样本 ↗")
   + sheet("分开看初测和回归", "初测结果保留在原报告里，修正后重新运行相同题目。",scoreboard +
      subtitle("开发样本共 105 条，用于编写规则。冻结初版后换两个种子，另写 64 条追加样本。看到初测错误后又修改了代码，因此最后一行只能说明已知问题是否修复。手写样本不能代表真实模型的错误比例。"),"claims-v4/regression.json","回归明细 ↗");
}
