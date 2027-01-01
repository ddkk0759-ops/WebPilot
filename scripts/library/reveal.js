/* Local fixture only. Keep unevaluated templates out of the rendered results. */
(() => {
  if (location.origin !== "https://library.webpilot.test" || location.pathname !== "/search") return;
  function bind(root) {
    for (const item of root.querySelectorAll("[data-action]")) {
      item.addEventListener("click", () => location.assign(item.dataset.action));
    }
  }
  document.addEventListener("DOMContentLoaded", () => {
    bind(document);
    const panel = document.querySelector(".results-window");
    const more = document.querySelector("#next-rows");
    if (!panel || !more) return;
    const load = () => {
      if (panel.scrollTop < 30) return;
      panel.removeEventListener("scroll", load);
      panel.setAttribute("aria-busy", "true");
      panel.querySelector(".more").textContent = "正在加载下一批书目…";
      setTimeout(() => {
        panel.replaceChildren(more.content.cloneNode(true));
        bind(panel);
        panel.scrollTop = 0;
        panel.removeAttribute("aria-busy");
        document.querySelector(".page-mark").textContent = "精确匹配 · 已加载全部";
      }, Number(panel.dataset.delay));
    };
    panel.addEventListener("scroll", load);
  }, {once:true});
})();
