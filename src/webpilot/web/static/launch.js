import {api, LostResponse} from "./ui.js";

const storageKey = "webpilot.unacknowledged";
const validId = value => typeof value === "string" && /^[a-f0-9]{32}$/.test(value);

function remember(key) {
  // No goal, configuration or response goes into browser persistence.
  try {
    if (key) sessionStorage.setItem(storageKey, key);
    else sessionStorage.removeItem(storageKey);
  } catch { /* A private browser may only support in-memory retries. */ }
}

function outstanding() {
  try {
    const key = sessionStorage.getItem(storageKey);
    if (/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(key)) return {key};
  } catch { /* Session storage is optional. */ }
  return null;
}

export function createLauncher(config) {
  const lookup = config.idempotent_submissions && config.submission_lookup;
  let pending = lookup ? outstanding() : null, sending = false, notice;

  function clear() {
    pending = null;
    notice?.remove();
    notice = null;
    if (lookup) remember(null);
  }

  async function locate() {
    if (!lookup || !pending) return;
    const original = pending;
    notice?.remove();
    const panel = notice = document.createElement("aside");
    panel.id = "recover-launch";
    panel.className = "wrap notice";
    panel.setAttribute("aria-label", "找回上次启动的任务");
    panel.innerHTML = '<span role="status">正在核对上次启动的任务…</span>' +
      '<a class="button primary" hidden>打开原任务</a>' +
      '<button class="button" type="button" hidden>重新查找</button>' +
      '<button class="button" type="button">忽略提示</button>';
    const status = panel.querySelector("span");
    const link = panel.querySelector("a");
    const [retry, dismiss] = panel.querySelectorAll("button");
    dismiss.onclick = clear;
    link.onclick = clear;
    retry.onclick = locate;
    document.querySelector("#main").before(panel);
    try {
      const reply = await api("submissions", "GET", undefined, original.key);
      if (pending !== original || notice !== panel) return;
      if (validId(reply?.id)) {
        status.textContent = "找到了上次启动的任务，未重复提交。";
        link.href = "#run/" + reply.id;
        link.hidden = false;
        return;
      }
      status.textContent = "暂未查到上次启动的任务。可以稍后再查，或到运行记录中核对。";
    } catch {
      status.textContent = "暂时无法确认任务是否已创建。恢复连接后请重新查找。";
    }
    retry.hidden = false;
  }

  if (pending) void locate();

  return async function submit(request) {
    // Re-running an episode reuses the seed. The environment supplies its goal again.
    const data = request.scenario?.startsWith("miniwob-") ? {...request, goal: ""} : request;
    const body = JSON.stringify(data), origin = location.hash;
    if (sending) throw new Error("正在确认上一次启动，请稍候");
    const repeated = pending?.body === body && pending?.origin === origin;
    if (lookup && pending && !repeated) {
      notice?.scrollIntoView({block: "center"});
      notice?.querySelector("a:not([hidden]), button:not([hidden])")?.focus();
      throw new Error("上一次启动还未确认。先查看上方提示，确认另开任务可点“忽略提示”。");
    }
    const key = config.idempotent_submissions && globalThis.crypto?.randomUUID
      ? (repeated ? pending.key : crypto.randomUUID()) : null;
    const send = async () => {
      const view = await api("runs", "POST", data, key);
      if (!validId(view?.id)) throw new LostResponse("回复缺少有效任务编号");
      return view.id;
    };
    sending = true;
    notice?.remove();
    if (key) pending = {body, origin, key};
    if (lookup && key) remember(key);
    // A refusal on the retry does not settle the original request.
    let uncertain = repeated;
    try {
      let id;
      try {
        id = await send();
      } catch (first) {
        if (!key || !(first instanceof LostResponse)) throw first;
        uncertain = true;
        id = await send();
      }
      clear();
      location.hash = "run/" + id;
    } catch (error) {
      if (key && (uncertain || error instanceof LostResponse)) {
        void locate();
        throw new Error("未确认是否已创建任务。请先核对运行记录，保持此页和设置不变可重试同一次提交。");
      }
      clear();
      throw error;
    } finally {
      sending = false;
    }
  };
}
