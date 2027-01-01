() => {
  const nodes = [];
  const probes = [];
  const controls = [];
  let hasFields = false;
  function box(el) {
    if (el.closest("[hidden],[inert],[aria-hidden=true]") ||
        !el.checkVisibility({opacityProperty:true,visibilityProperty:true})) return null;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.top < 0 || r.left < 0 ||
        r.right > innerWidth || r.bottom > innerHeight) return null;
    return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === el ? r : null;
  }
  function sameRow(a,b) {
    return a && b && a.right <= b.left + 1 &&
      Math.min(a.bottom,b.bottom) - Math.max(a.top,b.top) >= Math.min(a.height,b.height) * .5;
  }
  // A floating input can sit beside an unassociated <label>. This is a layout
  // cue only. Do not override accessible names or infer from document order.
  function adjacentLabel(el) {
    const label = el.previousElementSibling;
    if (!el.matches("input[type=text],input:not([type]),textarea") ||
        el.hasAttribute("aria-label") || el.hasAttribute("aria-labelledby") ||
        el.labels?.length || !label?.matches("label:not([for])") || label.control ||
        label.childElementCount || el.parentElement.children.length !== 2 ||
        [...el.parentElement.childNodes].some(n => n.nodeType === 3 && n.data.trim())) return "";
    const left = box(label), right = box(el);
    if (!sameRow(left,right) || right.left - left.right > 100) return "";
    const name = label.innerText.trim().replace(/[:：]\s*$/, "").trim();
    return /^[\p{L}\p{N} ._-]{1,48}$/u.test(name) ? name : "";
  }
  // Keep the existing innerText as the sole source of cell content. Attest
  // just the count when every tab-separated pair is a visible, physical row.
  function formRows(text) {
    const tables = document.querySelectorAll("table");
    if (tables.length !== 1 || !document.querySelector("input,textarea") ||
        document.querySelector("dialog[open],[aria-modal=true],[aria-busy=true]") ||
        scrollY || scrollX || text.length > 8000) return 0;
    const rows = tables[0].rows;
    if (!rows.length || rows.length > 12) return 0;
    const pairs = text.split("\n").filter(line => line.includes("\t"));
    if (pairs.length !== rows.length) return 0;
    let bottom = 0;
    for (let i=0; i<rows.length; ++i) {
      const cells = [...rows[i].cells];
      if (cells.length !== 2 || cells.some(c => c.colSpan !== 1 || c.rowSpan !== 1 ||
          c.childElementCount || !c.innerText.trim() || c.innerText.length > 72)) return 0;
      const [a,b] = cells.map(box);
      if (!sameRow(a,b) || Math.min(a.top,b.top) < bottom - 1 ||
          cells.map(c => c.innerText).join("\t") !== pairs[i]) return 0;
      bottom = Math.max(a.bottom,b.bottom);
    }
    return rows.length;
  }
  function partlyCovered(button) {
    if (button.tagName !== "BUTTON" || button.disabled || button.tabIndex < 0 ||
        button.closest("form,dialog,[inert],[aria-modal=true],[aria-disabled=true]") ||
        document.querySelector(":modal") || getComputedStyle(button).pointerEvents === "none")
      return false;
    const box = button.getBoundingClientRect();
    const at = (x, y) => document.elementFromPoint(
      box.left + x * box.width, box.top + y * box.height
    )?.closest("button");
    const center = at(.5, .5);
    if (!center || center === button || center.parentElement !== button.parentElement ||
        !center.hasAttribute("bid")) return false;
    // Require two unobscured points. Never route keys to a fully covered control.
    let visible = 0;
    for (const x of [.12, .5, .88]) for (const y of [.12, .5, .88]) {
      if (at(x, y) === button && ++visible >= 2) return true;
    }
    return false;
  }
  // One small group of tabs or accordion headings. Only inspect the state
  // attributes and geometry of inactive panels. Their text is never queried.
  function panelGroup() {
    const tabs = Array.from(document.querySelectorAll('[role=tab]'));
    if (tabs.length < 2 || tabs.length > 8 ||
        document.querySelector('dialog[open],[aria-modal=true],[aria-busy=true]')) return null;
    const group = tabs[0].closest('[role=tablist]');
    if (!group) return null;
    const shown = el => el && el.getClientRects().length &&
      el.checkVisibility({opacityProperty:true,visibilityProperty:true});
    const sections = new Set(), names = new Set(), entries = [], aliases = [];
    let active = null;
    for (const tab of tabs) {
      if (tab.closest('[role=tablist]') !== group || !shown(tab) ||
          tab.closest('[aria-hidden=true],[aria-disabled=true],[inert],[hidden]')) return null;
      const selected = tab.getAttribute('aria-selected');
      if (!['true','false'].includes(selected) ||
          (tab.hasAttribute('aria-expanded') && tab.getAttribute('aria-expanded') !== selected)) return null;
      const bid = tab.getAttribute('bid'), id = tab.getAttribute('aria-controls');
      const section = id && document.getElementById(id);
      if (!bid || !section || section.getAttribute('role') !== 'tabpanel' ||
          document.querySelectorAll('#' + CSS.escape(id)).length !== 1 ||
          sections.has(section) || section.contains(tab) || tab.contains(section)) return null;
      const open = selected === 'true';
      if (Boolean(shown(section)) !== open ||
          (section.hasAttribute('aria-hidden') && section.getAttribute('aria-hidden') !== String(!open)))
        return null;
      if (open) {
        if (active) return null;
        active = section;
      }
      const name = tab.innerText.trim().replace(/\s+/g, ' ');
      if (!name || name.length > 48 || names.has(name)) return null;
      names.add(name);
      sections.add(section);
      entries.push({bid, open, name, id});
      // jQuery UI wraps the labelled anchor in a tab. Hide the duplicate
      // only if it has the same name and points at this exact panel.
      for (const anchor of tab.querySelectorAll('a[href]')) {
        if (!shown(anchor) || anchor.parentElement !== tab || !anchor.hasAttribute('bid') ||
            anchor.getAttribute('href') !== '#' + id || anchor.innerText.trim().replace(/\s+/g, ' ') !== name)
          return null;
        aliases.push(anchor.getAttribute('bid'));
      }
    }
    const links = [...nodes, ...probes].filter(n => n.role === 'link' && !aliases.includes(n.bid));
    if (links.length && !active) return null;
    const inside = new Map();
    if (active) {
      for (const el of active.querySelectorAll('[bid],a[href],[role=link],span')) {
        if (!shown(el) || el.closest('[aria-hidden=true],[inert],[hidden]')) continue;
        const bid = el.getAttribute('bid');
        if (!bid || inside.has(bid)) return null;
        inside.set(bid, el);
      }
    }
    if (links.some(link => !inside.has(link.bid))) return null;
    const bids = [...entries.map(e => e.bid), ...aliases, ...links.map(l => l.bid)];
    if (new Set(bids).size !== bids.length || links.some(link => link.disabled)) return null;
    return {entries, aliases, links:links.map(({bid,name}) => {
      const el = inside.get(bid);
      return {bid, name, href:el.getAttribute('href'), label:el.getAttribute('aria-label')};
    })};
  }
  // A new control can appear before BrowserGym assigns it a bid. Count it for
  // invalidation only. It cannot become a target until a fresh observation.
  for (const el of document.querySelectorAll("[bid],input,textarea,select,button")) {
    if (!el.getClientRects().length || el.closest("[hidden],[inert],[aria-hidden=true]") ||
        !el.checkVisibility({opacityProperty:true,visibilityProperty:true})) continue;
    let tag = el.tagName.toLowerCase();
    let role = el.getAttribute("role");
    let tentative = false;
    if (tag === "input") role = ({
      checkbox:"checkbox",radio:"radio",submit:"button",button:"button"
    })[el.type] || "textbox";
    else if (tag === "textarea") role = "textbox";
    else if (tag === "select") role = "combobox";
    else if (tag === "a" && el.hasAttribute("href")) role = "link";
    else if (tag === "button") role = "button";
    else if (!role && tag !== "option" && !el.children.length &&
             !el.closest("button,a[href],label,[role=button],[role=link]") &&
             getComputedStyle(el).pointerEvents !== "none" &&
             (getComputedStyle(el).cursor === "pointer" || typeof el.onclick === "function")) {
      role = el.matches("span,a") ? "link" : "button";
      tentative = true;
    }
    if (!role) continue;
    const label = el.labels?.[0]?.innerText || el.placeholder || "";
    const adjacent = !label && role === "textbox" ? adjacentLabel(el) : "";
    const item = {bid: el.getAttribute("bid"), role,
      adjacent, nativeLabel: !!el.labels?.[0]?.innerText,
      centerCovered: tag === "button" && partlyCovered(el),
      name: role === "combobox" ? label : label || el.innerText || (role === "button" ? el.value : "") || "",
      checked: ["checkbox","radio"].includes(role) ? el.checked : null,
      value: el.options ? el.selectedOptions[0]?.label || "" : (el.value || ""),
      disabled: el.matches(":disabled,[aria-disabled=true]"),
      options: el.options ? [...el.options].map(o => o.label) : []};
    if (el.matches("input,textarea,select,button")) {
      if (role !== "button") hasFields = true;
      const labels = (el.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean);
      controls.push({
        ...item, tag, type: el.type, readOnly: !!el.readOnly,
        aria: el.getAttribute("aria-label"),
        labelled: labels.map(id => document.getElementById(id)?.innerText || ""),
        selected: el.options ? el.selectedIndex : null,
        blocked: !box(el)
      });
    }
    if (item.bid) (tentative ? probes : nodes).push(item);
  }
  const text = document.body.innerText;
  // Only the worker keeps this comparison. Never put it in model messages or traces.
  const form = hasFields ? {
    controls, busy: !!document.querySelector("dialog[open],[aria-modal=true],[aria-busy=true]")
  } : null;
  return {nodes, probes, text, form, formRows:formRows(text), title:document.title, panels:panelGroup()};
}
