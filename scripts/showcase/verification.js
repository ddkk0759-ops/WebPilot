(() => {
  const panels = [...document.querySelectorAll("[data-case]")];
  const controls = [...document.querySelectorAll("[data-for]")];
  const delta = document.querySelector("#delta");
  const status = document.querySelector("#count");
  const buttonFor = key => controls.find(button => button.dataset.for === key);

  function render() {
    const [request, flag] = location.hash.slice(1).split("/");
    const key = (buttonFor(request) || controls[0]).dataset.for;
    delta.checked = flag === "changes";
    for (const button of controls) {
      button.setAttribute("aria-pressed", String(button.dataset.for === key));
    }
    for (const panel of panels) {
      panel.hidden = panel.dataset.case !== key;
      if (panel.hidden) continue;
      const all = panel.querySelectorAll("tbody tr");
      const equal = panel.querySelectorAll("tr.same");
      equal.forEach(row => { row.hidden = delta.checked; });
      const visible = all.length - (delta.checked ? equal.length : 0);
      status.textContent = buttonFor(key).textContent + " · 显示 " + visible + " / " + all.length +
        " 条回答，" + (all.length - equal.length) + " 条判定发生变化";
    }
  }

  function set(key) {
    const fragment = "#" + key + (delta.checked ? "/changes" : "");
    if (location.hash !== fragment) history.replaceState(null, "", fragment);
    render();
  }
  controls.forEach(button => button.addEventListener("click", () => set(button.dataset.for)));
  delta.addEventListener("change", () => set(controls.find(b => b.getAttribute("aria-pressed") === "true").dataset.for));
  window.addEventListener("hashchange", render);
  document.querySelector("#choices").hidden = false;
  delta.closest("label").hidden = false;
  render();
})();
