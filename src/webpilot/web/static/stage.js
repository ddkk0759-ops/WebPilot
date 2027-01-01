import {$, escape as h, icon, iconButton, modal} from "./ui.js";

export function stage(preview = false) {
  return `<section class="browser" aria-label="浏览器画面">
    <div class="chrome">
      <span class="traffic" aria-hidden="true"><i></i><i></i><i></i></span>
      <span class="address">${icon("lock", 13)}<span id="url"></span></span>
      <span id="channel"></span>${iconButton("expand", "expand", "放大画面", 18)}
    </div>
    <div id="viewport" class="viewport"></div>
    ${preview ? "" : `<div class="transport">
      ${iconButton("prev", "prev", "上一步")}
      ${iconButton("play", "play", "播放轨迹")}
      ${iconButton("next", "next", "下一步")}
      <input id="scrubber" aria-label="选择回放步骤" type="range" min="1" max="1" value="1">
      <span id="counter"></span><button type="button" class="live" id="follow">回到实时</button>
    </div>`}
  </section>`;
}

function overlay(frame, element) {
  if (!element?.box || !element.visible) return "";
  const box = element.box;
  const x = Math.max(0, box.x), y = Math.max(0, box.y);
  const width = Math.min(frame.width, box.x + box.width) - x;
  const height = Math.min(frame.height, box.y + box.height) - y;
  if (width <= 0 || height <= 0) return "";
  const position = `left:${100*x/frame.width}%;top:${100*y/frame.height}%;width:${100*width/frame.width}%;height:${100*height/frame.height}%`;
  return `<div class="target" style="${position}"><b class="${y < 33 ? "inside" : ""}">#${h(element.id)}</b></div>`;
}

export function paintFrame({url, label, live = false, src, description, placeholder, waiting, frame, target, gymGoal, gymSeed}) {
  const view = $("#viewport");
  const channel = $("#channel");
  channel.textContent = label;
  channel.classList.toggle("active", live);
  $("#url").textContent = (url || "shop.webpilot.test").replace(/^https?:\/\//, "");
  $("#url").title = url || "https://shop.webpilot.test";
  const expand = $("#expand");
  expand.disabled = !src;
  // Keep the screenshot and its overlay in the same coordinate system. A
  // BrowserGym viewport can have a different shape from the shopping lab.
  const ratio = frame?.width > 0 && frame?.height > 0 ? frame.width / frame.height : 1100 / 720;
  view.style.aspectRatio = String(ratio);
  // The pinned MiniWoB pages occupy 160×210 at the top-left of their original
  // 500×320 viewport. Zoom that region for readability. Keep the original frame,
  // including the gray margin, intact for model input, exports and the full-view dialog.
  const zoom = Boolean(src && gymGoal && url?.startsWith("miniwob://") &&
    frame?.width === 500 && frame?.height === 320 &&
    (!target?.box || (target.box.x + target.box.width <= 160 && target.box.y + target.box.height <= 210)));
  if (view.classList.contains("gym-stage") !== zoom) view.replaceChildren();
  view.classList.toggle("gym-stage", zoom);
  expand.title = zoom ? "查看完整视口" : "放大画面";
  expand.setAttribute("aria-label", expand.title);
  if (src) {
    let image = $("img", view);
    if (!image || image.getAttribute("src") !== src) {
      image = document.createElement("img");
      image.alt = description || "任务截图";
      image.onerror = () => {
        if (!view.contains(image)) return;
        view.innerHTML = `<div class="frame-note">${icon("image", 30)}无法载入这一步的截图</div>`;
        expand.disabled = true;
      };
      image.src = src;
      if (zoom) {
        view.innerHTML = `<div class="gym-crop"><div class="gym-source"></div></div>
          <div class="gym-caption">
            <div>MiniWoB++<span>种子 ${h(gymSeed)}</span></div>
            <strong lang="en">${h(gymGoal)}</strong>
            <p>任务区放大显示<br>点击右上角查看完整视口</p>
          </div>`;
        $(".gym-source", view).append(image);
      } else view.replaceChildren(image);
    }
    const surface = $(".gym-source", view) || view;
    $(".target", view)?.remove();
    surface.insertAdjacentHTML("beforeend", overlay(frame, target));
    expand.onclick = () => {
      const dialog = modal((description || "任务截图") + (zoom ? " · 完整视口" : ""), '<div class="viewport"></div>', "wide");
      const large = $(".viewport", dialog);
      dialog.style.setProperty("--image-ratio", String(ratio));
      large.style.aspectRatio = String(ratio);
      large.append(...Array.from(surface.children).map(child => child.cloneNode(true)));
    };
  } else {
    view.innerHTML = `<div class="frame-note">${waiting ? '<span class="spin"></span>' : icon("image", 30)}
      ${h(placeholder || "没有可回放的截图")}</div>`;
  }
}

const sources = [
  ["dom", "code", "DOM 结构"], ["ax", "tree", "可访问性树"], ["vision", "image", "视觉截图"],
];
export function perception(mode, actual) {
  const selected = actual || ({
    dom: ["dom"], ax: ["ax"], auto: ["dom", "ax"], vision: ["vision"], fusion: ["dom", "ax", "vision"],
  })[mode];
  return `<div class="sensors">${sources.map(([key, glyph, text]) => {
    const available = selected.includes(key);
    const onDemand = !actual && mode === "auto" && key === "vision";
    return `<div class="sensor ${available ? "active" : onDemand ? "ondemand" : "off"}">
      <span class="sensor-icon">${icon(glyph, 18)}</span><span class="sensor-name">${text}</span>
      <small>${available ? (actual ? "已用" : "启用") : onDemand ? "按需" : actual ? "未用" : "关闭"}</small></div>`;
  }).join("")}</div>`;
}
