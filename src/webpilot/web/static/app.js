import {$, $$, api, escape as h, failure, icon, modal, toast} from "./ui.js";
import {createLauncher} from "./launch.js";
import {composer, draftFrom} from "./composer.js";
import {runView} from "./run.js";
import {historyView} from "./history.js";
import {reportsView} from "./reports.js";
import {trackBenchmarks} from "./progress.js";

const app = {config: null, scenarios: [], draft: null, modelStatus: "checking"};
let controller;
const modelLabels = {
  checking: "正在检查", online: "已列出目标模型", loading: "加载中", configured: "已配置，未确认",
  mismatch: "服务未列出该模型", unauthorized: "需要密钥", invalid: "模型列表格式异常",
  offline: "未连接", disabled: "控制台未启用",
};
function serviceAdvice() {
  if (app.modelStatus === "disabled") return "当前配置关闭了工作台的模型调用。本地规则可直接使用。";
  if (!app.config.model_local)
    return "模型服务为外部端点。启用后会将任务和当前网页信息传出本机。请勿输入个人敏感信息。";
  const hints = {
    mismatch: "已有服务在响应，但未找到所选模型。请检查 .env 中的 WEBPILOT_MODEL 和服务端的模型名，修改后重启工作台。",
    invalid: "收到的内容不是可识别的模型列表，请检查 .env 中的 WEBPILOT_BASE_URL 是否包含正确的 API 路径。",
    unauthorized: "本机推理服务要求身份验证。请在 .env 中设置 WEBPILOT_API_KEY，再重启工作台。",
    configured: "本机服务未公开模型列表，当前无法确认模型名。仍可尝试运行任务。状态检查不发送密钥。",
    online: "本机推理服务已列出所选模型。刷新状态只读取模型列表，不发起推理。",
    loading: "模型正在加载。请等待片刻，再刷新状态。",
  };
  return hints[app.modelStatus] || "本地规则随时可用。使用配套模型时，在项目目录启动推理服务，然后刷新状态。<pre>./scripts/serve-model.sh</pre>若首次在 Apple Silicon Mac 上安装，先运行 <code>./scripts/setup.sh --model</code>，需下载约 2.95 GB 权重。自定义模型请按自己的配置启动。";
}

function service(text, ok) {
  const button = $("#service");
  button.classList.toggle("ready", ok);
  button.querySelector("span").textContent = text;
}
async function checkModel() {
  try {
    const data = await api("model");
    app.modelStatus = data.status;
    service("本地服务正常", true);
  } catch {
    app.modelStatus = "offline";
    service("连接中断", false);
  }
  const state = $("#model-state"), advice = $("#model-advice");
  if (state && advice) {
    state.textContent = modelLabels[app.modelStatus];
    advice.innerHTML = serviceAdvice();
  }
  document.dispatchEvent(new Event("modelstatus"));
}
function showService() {
  const config = app.config;
  if (!config) return location.reload();
  const dialog = modal("服务状态", `<div class="dialog-copy">
    <div class="pair"><span>WebPilot</span><strong>v${h(config.version)}</strong></div>
    <div class="pair"><span>工作站点</span><strong>本机实验站点</strong></div>
    <div class="pair"><span>推理位置</span><strong>${config.model_local ? "本机" : "外部模型服务"}</strong></div>
    <div class="pair"><span>模型</span><strong>${h(config.model)}</strong></div>
    <div class="pair"><span>模型状态</span><strong id="model-state">${h(modelLabels[app.modelStatus])}</strong></div>
    <div id="model-advice" class="notice">${serviceAdvice()}</div></div>
    <footer><button id="recheck" class="button">${icon("refresh")}刷新状态</button></footer>`);
  $("#recheck", dialog).onclick = async event => {
    const button = event.currentTarget;
    button.disabled = true;
    await checkModel();
    button.disabled = false;
  };
}
function help() {
  modal("如何使用 WebPilot", `<div class="dialog-copy help">
    <h3>01　选择一个任务</h3>
    <p>在「实验商城」选择示例或输入自然语言目标。购物与预约只在模拟站点中发生。「BrowserGym」可试「读表填写两项」等本机 MiniWoB++ 任务。环境生成英文指令并给出终止奖励。运行设置可改变随机种子。</p>
    <h3>02　设置决策与感知方式</h3>
    <p>本地规则支持示例及有限的中文变体，适合无模型演示。多模态模型可理解更自由的目标。智能切换在遇到色样、画布或定位困难时补充截图。</p>
    <h3>03　执行与验证</h3>
    <p>按 <kbd>⌘</kbd> 或 <kbd>Ctrl</kbd> + <kbd>Enter</kbd> 执行。可以暂停、单步检查或终止。暂停仍会占用总时限。只有通过独立检查的任务才标为验证通过。</p>
    <h3>04　复盘</h3>
    <p>点击步骤或使用 <kbd>←</kbd> <kbd>→</kbd> 回看动作前的截图。回放截图与模型输入分开记录。请勿在指令中填写密码等敏感信息。</p>
    <p>源码包内可直接打开 <code>docs/index.html</code> 观看 80 秒导览，或用 <code>docs/targets.html</code> 在同一页面对比三种控件定位方式。</p>
    <div class="notice">工作台仅开放内置站点。访问经过授权的外部站点请按项目说明配置命令行。</div>
    </div>`);
}
app.edit = request => {
  if (request.scenario?.startsWith("miniwob-")) {
    app.gymDraft = draftFrom(request);
    location.hash = "gym";
  } else {
    app.draft = draftFrom(request);
    location.hash = "studio";
  }
};
app.refreshModel = checkModel;
app.showService = showService;

function reviewExample() {
  if (location.hash !== "#review-example") return false;
  history.replaceState(null, "", "#studio");
  try {
    const raw = sessionStorage.getItem("webpilot.example");
    sessionStorage.removeItem("webpilot.example");
    const {goal, seed, created} = JSON.parse(raw);
    if (app.config.reliability && typeof goal === "string" && goal.trim() && goal.length <= 1200 &&
        Number.isInteger(seed) && seed >= 0 && seed <= 2147483647 &&
        Number.isSafeInteger(created) && Math.abs(Date.now() - created) <= 60000) {
      app.draft = draftFrom({goal, seed});
      return true;
    }
  } catch {
    // Storage can be disabled or unavailable after a browser restart.
  }
  toast("没有可用的示例，请返回可靠性实验重新选择。", true);
  return false;
}

async function route() {
  const hash = location.hash.slice(1) || "studio";
  if (hash === "main") {
    history.replaceState(null, "", route.last || "#studio");
    return $("#main").focus();
  }
  route.last = "#" + hash;
  controller?.abort();
  controller = new AbortController();
  const {signal} = controller;
  if ($("#modal").open) $("#modal").close();
  const [key, id] = hash.split("/");
  const section = ["run", "gym"].includes(key) ? "studio" : key;
  const link = $(`nav [data-tab="${["history", "reports"].includes(key) ? key : "studio"}"]`);
  for (const item of $$("nav a")) {
    if (item === link) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  document.title = `${section === "studio" ? "浏览器工作台" : link.textContent} · WebPilot`;
  const main = $("#main");
  main.setAttribute("aria-busy", "true");
  main.innerHTML = '<div class="center-state"><span class="spin"></span>正在加载…</div>';
  window.scrollTo(0, 0);
  try {
    if (key === "history") await historyView(app, signal, id);
    else if (key === "reports") {
      await reportsView(app, signal, id);
      if (signal.aborted) return;
      if (app.config.reliability) {
        const title = $(".page-head", main);
        const link = document.createElement("a");
        link.className = "button";
        link.href = "/reliability";
        link.innerHTML = icon("layers", 16) + "可靠性实验";
        ($(".head-actions", title) || title).prepend(link);
      }
      trackBenchmarks(app, signal);
    }
    else if (key === "run" && /^[a-f0-9]{32}$/.test(id)) await runView(app, signal, id);
    else if (key === "studio") composer(app, signal);
    else if (key === "gym") {
      const [status, samples] = await Promise.all([
        api("gym"),
        fetch("/static/previews/miniwob.json").then(response => response.json()).catch(() => ({})),
      ]);
      if (!signal.aborted) composer(app, signal, {...status, samples});
    }
    else throw new Error("没有这个页面，请检查链接");
  } catch (error) {
    if (!signal.aborted) failure(error.message);
  } finally {
    if (!signal.aborted) main.setAttribute("aria-busy", "false");
  }
}
for (const item of $$("[data-icon]")) item.outerHTML = icon(item.dataset.icon, 18);
$("#service").onclick = showService;
$("#help").onclick = help;
window.addEventListener("offline", () => toast("浏览器处于离线状态，可继续使用本机功能"));
try {
  [app.config, app.scenarios, app.pages] = await Promise.all([
    api("config"), api("scenarios"),
    fetch("/static/previews/pages.json").then(response => response.json()).catch(() => ({})),
  ]);
  app.submit = createLauncher(app.config);
  service("本地服务正常", true);
  window.addEventListener("hashchange", route);
  const reviewing = reviewExample();
  checkModel();
  await route();
  if (reviewing && location.hash === "#studio") $("#inspect-goal")?.click();
} catch (error) {
  service("服务不可用", false);
  failure(error.message);
  $("#main").setAttribute("aria-busy", "false");
}
