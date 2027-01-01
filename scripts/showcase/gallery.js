(() => {
  const filters = [...document.querySelectorAll("[data-filter]")];
  const cards = [...document.querySelectorAll(".card")];
  const group = kind => cards.filter(card => card.dataset.groups.split(" ").includes(kind));
  function filter(key) {
    const selected = group(key);
    if (!selected.length) return filter("all");
    for (const card of cards) card.hidden = !selected.includes(card);
    for (const button of filters) {
      button.setAttribute("aria-pressed", String(button.dataset.filter === key));
    }
    document.querySelector("#count").textContent = key === "all"
      ? "共 " + cards.length + " 个任务" : selected.length + " / " + cards.length + " 个任务";
  }
  for (const btn of filters) {
    const name = btn.dataset.filter;
    btn.hidden = group(name).length === 0;
    btn.addEventListener("click", () => {
      filter(name);
      history.replaceState(null, "", "#" + name);
    });
  }
  window.addEventListener("hashchange", () => filter(location.hash.slice(1)));
  filter(location.hash.slice(1));
  document.querySelector(".tools").hidden = false;
})();
