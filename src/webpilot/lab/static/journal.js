// Only installed in a new private simulation context. Keep the shop's own script
// identical to archived runs. Record successful Storage writes synchronously so a
// reload, another tab, or a lost Playwright response cannot erase the event.
(() => {
  "use strict";
  if (window.top !== window || location.origin !== "https://shop.webpilot.test") return;
  const name = "__webpilot_simulation_journal_v1";
  const keys = ["bag", "coupon", "booking", "soldOut"];
  const store = window.localStorage;
  const get = Storage.prototype.getItem.bind(store);
  const set = Storage.prototype.setItem;
  const read = key => JSON.parse(get(key));
  const state = () => Object.fromEntries(keys.map(key => [key, read(key)]));
  const save = journal => set.call(store, name, JSON.stringify(journal));
  if (get(name) === null) save({initial: state(), events: [], products: {}, overflow: false});
  function append(key, before, after, extra = {}) {
    const journal = read(name);
    if (!journal) return;
    if (journal.events.length >= 128) journal.overflow = true;
    else journal.events.push({key, path: location.pathname, before, after, ...extra});
    save(journal);
  }
  Storage.prototype.setItem = function (key, value) {
    if (this !== store || !keys.includes(key)) return set.call(this, key, value);
    const before = read(key);
    set.call(this, key, value);
    append(key, before, read(key));
  };
  function visibleText(selector) {
    const matches = document.querySelectorAll(selector);
    const el = matches[0];
    if (matches.length !== 1 || !el.checkVisibility({visibilityProperty: true, opacityProperty: true})) return "";
    return el.innerText.replace(/\s/g, "");
  }
  function productFields() {
    return [visibleText(".product-view h1"), visibleText(".product-view .details > p")];
  }
  Object.defineProperty(window, "__webpilotSimulation", {
    value: Object.freeze({
      observed() {
        const path = location.pathname;
        if (path === "/guide") {
          const terms = visibleText(".voucher strong").match(/^满(\d{1,7})元减(\d{1,7})元$/);
          append("guide", null, visibleText(".voucher b"), {
            terms: terms ? [Number(terms[1]), Number(terms[2])] : [0, 0],
          });
        } else if (path.startsWith("/product/")) {
          const journal = read(name);
          if (!journal) return;
          journal.products[path] = productFields();
          save(journal);
        }
      },
      snapshot() {
        const journal = read(name);
        if (!journal) return null;
        if (Object.hasOwn(journal.products, location.pathname)) {
          journal.products[location.pathname] = productFields();
        }
        return {...journal, state: state()};
      }
    })
  });
})();
