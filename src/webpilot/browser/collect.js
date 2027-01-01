/* Only rendered text and actionable DOM nodes leave the page. No HTML serialization. */
({ assignRefs, maxElements, maxProbes = 0, maxLabels = 0, readField, query }) => {
  const clean = (s, max = 160) => String(s || "").replace(/\s+/g, " ").trim().slice(0, max);
  const interactive = [
    "a[href]", "button", "input:not([type=hidden])", "textarea", "select", "summary",
    "[contenteditable=true]", "[tabindex]:not([tabindex='-1'])", "[onclick]",
    "[role=button]", "[role=link]", "[role=checkbox]", "[role=radio]", "[role=switch]",
    "[role=tab]", "[role=option]", "[role=menuitem]", "[role=textbox]", "[role=combobox]",
    "[role=searchbox]", "[role=slider]", "[role=spinbutton]",
    "[aria-haspopup]:not([aria-haspopup=false])", "[onmouseenter]", "[onmouseover]"
  ].join(",");
  const sensitive = 'input[type=password], input[type=file], input[autocomplete^=cc-], input[autocomplete*=password], input[autocomplete=one-time-code], [data-private]';
  const popup = node => node.matches("[aria-haspopup]:not([aria-haspopup=false]),[onmouseenter],[onmouseover]");
  const roleOf = node => {
    if (node.hasAttribute("role")) return node.getAttribute("role");
    if (node.matches("button,summary,input[type=submit],input[type=button],input[type=reset]")) return "button";
    if (node.matches("a[href]")) return "link";
    if (node.matches("select")) return "combobox";
    if (node.matches("input[type=checkbox]")) return "checkbox";
    if (node.matches("input[type=radio]")) return "radio";
    if (node.matches("input[type=search]")) return "searchbox";
    if (node.matches("input[type=number]")) return "spinbutton";
    if (node.matches("textarea,input,[contenteditable=true]")) return "textbox";
    if (popup(node) && !node.matches("[onclick]")) return "hover";
    return "button";
  };
  const scope = document.querySelector("dialog[open], [role=dialog][aria-modal=true]") || document.body;
  const visible = node => node.getClientRects().length && !node.closest("[hidden],[inert]") &&
    node.checkVisibility({opacityProperty: true, visibilityProperty: true});
  const seq = globalThis.__webpilotSeq;
  const last = Number.isSafeInteger(seq) && seq > 0 && seq < 1e10 ? seq : 0;
  let counter = last;
  const elements = [];
  const probes = [];
  const groups = new Map();
  const labels = new Map();
  const seen = new Set();
  // A cloned data attribute does not establish that a replacement is the same node.
  const refs = globalThis.__webpilotRefs instanceof WeakMap ? globalThis.__webpilotRefs : new WeakMap();
  if (assignRefs) globalThis.__webpilotRefs = refs;
  const reference = (node, publish = true) => {
    if (!assignRefs) return "";
    let ref = refs.get(node);
    if (!ref || seen.has(ref)) {
      do { ref = String(++counter); } while (seen.has(ref));
      refs.set(node, ref);
    }
    if (publish && node.getAttribute("data-webpilot-id") !== ref) node.setAttribute("data-webpilot-id", ref);
    seen.add(ref);
    return ref;
  };
  const boxOf = r => ({x: Math.round(r.x), y: Math.round(r.y),
    width: Math.round(r.width), height: Math.round(r.height)});
  const clips = new WeakMap();
  const insideClips = (parent, rect) => {
    let {left, top, right, bottom} = rect;
    for (let p = parent; p && p !== document.body; p = p.parentElement) {
      if (!clips.has(p)) {
        const css = getComputedStyle(p);
        clips.set(p, css.overflowX === "visible" && css.overflowY === "visible" ? null : {
          box: p.getBoundingClientRect(), x: css.overflowX !== "visible", y: css.overflowY !== "visible"
        });
      }
      const c = clips.get(p);
      if (!c) continue;
      if (c.x) { left = Math.max(left, c.box.left); right = Math.min(right, c.box.right); }
      if (c.y) { top = Math.max(top, c.box.top); bottom = Math.min(bottom, c.box.bottom); }
      if (right <= left || bottom <= top) return null;
    }
    return {left, top, right, bottom};
  };
  const clipped = (parent, rect) => !insideClips(parent, rect);
  const areas = new Map();
  const privatePage = Boolean(document.querySelector(sensitive));
  // Only an explicit external check requests this sample. It stays outside the
  // planner's observation and is taken before assigning any control references.
  const field = readField && query && !privatePage ? readField(query, scope, visible, insideClips) : null;
  if (assignRefs && !privatePage) {
    const containers = scope.querySelectorAll("section,main,article,aside,ul,ol,table,tbody,nav,div,[role=list],[role=region]");
    const roots = scope === document.body ? [] : [scope];
    for (const node of roots.concat(Array.from(containers).slice(0, 1200))) {
      if (areas.size >= 8) break;
      if (node.clientHeight < 48 || node.clientWidth < 48 ||
          node.scrollHeight <= node.clientHeight + 4 || !visible(node) ||
          !["auto", "scroll"].includes(getComputedStyle(node).overflowY) ||
          node.matches("a[href],button,input,textarea,select,[contenteditable=true],[onclick],[role=button]")) continue;
      const r = node.getBoundingClientRect();
      if (r.right <= 0 || r.bottom <= 0 || r.top >= innerHeight || r.left >= innerWidth ||
          clipped(node.parentElement, r)) continue;
      const label = node.querySelector(":scope > h1,:scope > h2,:scope > h3,:scope > legend");
      const name = clean(node.getAttribute("aria-label") || (label && visible(label) && label.innerText) ||
          node.title || "滚动区域", 80);
      areas.set(node, {role: "scrollarea", ref: reference(node), name, href: "", box: boxOf(r),
        scroll: {top: Math.max(0, Math.round(node.scrollTop)), viewport: node.clientHeight,
          limit: node.scrollHeight - node.clientHeight}});
    }
  }
  // Keep ids in document order, but on very large lists spend the element
  // budget on rows near this viewport. The tail must be reachable by scrolling.
  let candidates = [...scope.querySelectorAll(interactive)].filter(node => !areas.has(node));
  const available = maxElements - areas.size;
  const overflow = candidates.length > available;
  if (overflow) {
    candidates = candidates.flatMap((node, order) => {
      if (!visible(node) || node.tagName === "OPTION") return [];
      const {left, right, top, bottom, width, height} = node.getBoundingClientRect();
      if (width < 1 || height < 1) return [];
      const distance = Math.max(0, top - innerHeight + 1, 1 - bottom)
        + Math.max(0, left - innerWidth + 1, 1 - right);
      return [{node, order, distance}];
    }).sort((a, b) => a.distance - b.distance).slice(0, available)
      .sort((a, b) => a.order - b.order).map(item => item.node);
  }
  // Never promote a cursor style by itself. Only inspect labelled, visible,
  // non-semantic nodes, never the child of a standard control or hidden form.
  const inspect = new Set(), byText = new Set();
  if (maxProbes && !privatePage) {
    const walker = document.createTreeWalker(scope, NodeFilter.SHOW_ELEMENT);
    let remaining = 1600;
    while (remaining-- && inspect.size < maxProbes + byText.size && walker.nextNode()) {
      const node = walker.currentNode;
      if (areas.has(node) || node.matches("script,style,option,svg *,template,br,hr") ||
          node.closest("label,[aria-disabled=true],[aria-hidden=true]")) continue;
      // A focusable scrolling region is not a button or a field. Its visible
      // descendants may register their own click handlers.
      let owner = node.closest(interactive);
      while (owner && areas.has(owner)) owner = owner.parentElement?.closest(interactive);
      if (owner) continue;
      const css = getComputedStyle(node);
      if (css.pointerEvents === "none") continue;
      const plain = css.cursor !== "pointer" && typeof node.onclick !== "function";
      if (plain && (byText.size >= maxLabels || node.childElementCount ||
          !node.matches("span,a,div,li,strong,b,em"))) continue;
      if (!visible(node) || node.querySelector(interactive)) continue;
      const label = clean(node.innerText || node.alt || node.title);
      if (!label || (plain && (label.length < 2 || label.length > 60))) continue;
      const r = insideClips(node.parentElement, node.getBoundingClientRect());
      if (!r) continue;
      const left = Math.max(0, r.left), top = Math.max(0, r.top);
      const right = Math.min(innerWidth, r.right), bottom = Math.min(innerHeight, r.bottom);
      if (right - left < 1 || bottom - top < 1) continue;
      const hit = document.elementFromPoint((left + right) / 2, (top + bottom) / 2);
      if (!hit || !node.contains(hit)) continue;
      inspect.add(node);
      if (plain) byText.add(node);
    }
  }
  for (const node of [...candidates, ...inspect]) {
    if (elements.length >= available && !inspect.has(node)) continue;
    if (!visible(node) || node.tagName === "OPTION") continue;
    const box = node.getBoundingClientRect();
    if (box.width < 1 || box.height < 1) continue;
    const hidden = Boolean(node.closest(sensitive));
    const role = inspect.has(node) ? "button" : roleOf(node);
    const label = node.labels?.[0];
    const labelText = label ? [...label.childNodes].filter(c => c.nodeType === 3).map(c => c.textContent).join(" ") : "";
    const text = clean(hidden ? "" : node.innerText || node.alt || (role === "button" ? node.value : ""));
    const name = clean(labelText || (role === "combobox" ? "" : text) || node.placeholder || node.title);
    const parent = node.closest("tr, article, li, dl > div, [role=row], [role=listitem], fieldset, [role=group]");
    const near = clean((role === "link" && parent?.innerText) || parent?.querySelector("h1,h2,h3,h4,legend,th")?.innerText || parent?.innerText || "", 110);
    const ref = reference(node, !byText.has(node));
    let checked = null;
    if (node.matches("input[type=checkbox],input[type=radio]")) checked = node.checked;
    else if (node.hasAttribute("aria-pressed")) checked = node.getAttribute("aria-pressed") === "true";
    else if (node.hasAttribute("aria-checked")) checked = node.getAttribute("aria-checked") === "true";
    const options = node.options ? Array.from(node.options).slice(0, 50).map(o => clean(o.label, 80)) : [];
    const value = hidden ? "" : node.options ? node.selectedOptions?.[0]?.label : node.value;
    const exact = role === "textbox" || role === "searchbox";
    const control = {
      role, ref, name, text, context: near, sensitive: hidden, options, popup: popup(node),
      value: exact ? String(value ?? "").slice(0, 160) : clean(value), href: clean(node.href, 600),
      disabled: node.matches(":disabled,[aria-disabled=true]"), checked,
      box: boxOf(box), visible: !clipped(node.parentElement, box)
    };
    if (byText.has(node)) control.textOnly = true;
    (inspect.has(node) ? probes : elements).push(control);
    if (parent && name && !hidden && ["button", "link", "hover"].includes(role)) {
      groups.set(control, parent);
      labels.set(name, (labels.get(name) || 0) + 1);
    }
  }
  // A shared card heading can be identical across branches, editions, or variants.
  // Use the rendered row for repeated labels, without serializing arbitrary markup.
  const rows = [], uncertain = new Set(probes);
  const excerpt = group => {
    // Only copy short, fully visible rows. A label can be visible while a status
    // elsewhere in the row is transparent, clipped, covered, or private.
    const definition = group.matches("dl > div") &&
      group.querySelectorAll(":scope > dt").length === 1 &&
      group.querySelector(":scope > dd");
    if (!(definition || group.matches("article,li,tr,[role=row],[role=listitem]")) ||
        group.querySelector("input,textarea,select,[contenteditable=true]")) return "";
    const walker = document.createTreeWalker(group, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    const parts = [];
    let remaining = 32;
    while (walker.nextNode()) {
      if (!remaining--) return "";
      const node = walker.currentNode, parent = node.parentElement;
      if (!node.data.trim() || !parent || parent.matches("script,style,noscript,template") ||
          parent.closest('[aria-hidden="true"]') || !visible(parent)) continue;
      range.selectNodeContents(node);
      const r = range.getBoundingClientRect();
      if (!r.width || !r.height || r.left < 0 || r.top < 0 ||
          r.right > innerWidth || r.bottom > innerHeight) continue;
      const area = insideClips(parent, r);
      if (!area || area.right - area.left < r.width - 1 || area.bottom - area.top < r.height - 1) continue;
      const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      if (hit !== parent && !parent.contains(hit)) continue;
      parts.push(clean(node.data, 180));
    }
    return clean(parts.join(" "), 180);
  };
  let samples = 0;
  for (const [el, group] of groups) {
    if (labels.get(el.name) <= 1) continue;
    el.context = clean(group.innerText, 145) || el.context;
    if (maxLabels && uncertain.has(el) && el.visible && el.text === el.name &&
        el.name.length <= 60 && samples < 12) {
      samples++;
      const row = excerpt(group);
      if (row && row !== el.name && row.includes(el.name)) {
        rows.push({ref:el.ref, name:el.name, row});
      }
    }
  }
  elements.push(...areas.values());
  if (counter !== last) globalThis.__webpilotSeq = counter;
  let text = (scope.innerText || "").replace(/[ \t]+/g, " ").replace(/\n+/g, "\n").trim();
  // innerText and the accessibility tree can agree on the *wrong* pairing,
  // e.g. two separate columns of labels and values or a translated value.
  // Only attest a complete, short sequence of physical rows. No cell data
  // beyond the existing visible text is returned to the application.
  const alignedFields = () => {
    if (!maxLabels || privatePage || overflow || scope !== document.body ||
        elements.length > 1 || text.length > 600 || scrollY || areas.size) return 0;
    const headings = scope.querySelectorAll("h1,h2,h3,h4,h5,h6");
    const groups = scope.querySelectorAll("ul,ol,table,dl");
    if (headings.length !== 1 || groups.length !== 1) return 0;
    const group = groups[0], table = group.matches("table"), terms = group.matches("dl");
    const records = [...group.querySelectorAll(table ? "tr" : terms ? ":scope > div" : ":scope > li")];
    if (!records.length || records.length > 8) return 0;
    const range = document.createRange();
    const leaf = node => {
      if (!node || !visible(node) || node.closest('[aria-hidden="true"]')) return null;
      const parts = [...node.childNodes].filter(child => child.nodeType === 1 ||
        (child.nodeType === 3 && child.data.trim()));
      if (parts.length !== 1 || parts[0].nodeType !== 3) return null;
      const words = clean(parts[0].data);
      if (!words || words !== clean(node.innerText)) return null;
      range.selectNodeContents(parts[0]);
      const rects = range.getClientRects();
      if (rects.length !== 1) return null;
      const r = rects[0], area = insideClips(node, r);
      if (!area || r.width < 1 || r.height < 1 || r.left < 0 || r.top < 0 ||
          r.right > innerWidth || r.bottom > innerHeight ||
          area.right - area.left < r.width - 1 || area.bottom - area.top < r.height - 1) return null;
      const style = getComputedStyle(node);
      if (/^rgba\(.+,\s*0\)$/.test(style.webkitTextFillColor) ||
          (style.webkitTextSecurity && style.webkitTextSecurity !== "none")) return null;
      for (const fraction of [0.1, 0.5, 0.9]) {
        const hit = document.elementFromPoint(r.left + r.width * fraction, r.top + r.height / 2);
        if (hit !== node) return null;
      }
      return {words, r};
    };
    const heading = leaf(headings[0]);
    if (!heading) return 0;
    const expected = [heading.words];
    let previousBottom = heading.r.bottom;
    for (const row of records) {
      if (!visible(row) || row.children.length !== 2) return 0;
      const [label, value] = row.children;
      if (terms && (!label.matches("dt") || !value.matches("dd"))) return 0;
      if (table && (!label.matches("th") || !value.matches("td") ||
          [label, value].some(c => c.rowSpan !== 1 || c.colSpan !== 1))) return 0;
      const a = leaf(label), b = leaf(value);
      if (!a || !b) return 0;
      const overlap = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
      const bottom = Math.max(a.r.bottom, b.r.bottom), top = Math.min(a.r.top, b.r.top);
      const line = row.getBoundingClientRect();
      if (overlap < Math.min(a.r.height, b.r.height) * 0.6 || a.r.right > b.r.left + 1 ||
          top < previousBottom - 1 || top < line.top - 1 || bottom > line.bottom + 1) return 0;
      previousBottom = bottom;
      if (table) expected.push(a.words + " " + b.words);
      else expected.push(a.words, b.words);
    }
    if (elements.length) {
      if (elements[0].role !== "link") return 0;
      expected.push(elements[0].name);
    }
    return expected.join("\n") === text ? records.length : 0;
  };
  const aligned = alignedFields();
  const grid = maxLabels && readField && scope === document.body && !privatePage &&
      !overflow && !elements.length && !areas.size && !scrollY && text.length <= 2400 &&
      document.documentElement.scrollHeight <= innerHeight && scope.querySelector("table")
    ? readField({layoutOnly: true}, scope, visible, insideClips).shapes || []
    : [];
  if (overflow || (text.length > 2400 && (scrollY > 0 || areas.size))) {
    const walker = document.createTreeWalker(scope, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    const focus = [];
    let length = 0;
    while (walker.nextNode() && length < 4500) {
      const node = walker.currentNode;
      const parent = node.parentElement;
      if (!parent || !node.data.trim() || parent.matches("script,style,noscript,option,textarea")
          || parent.closest(sensitive)) continue;
      range.selectNodeContents(node);
      const r = range.getBoundingClientRect();
      if (r.width && r.height && r.left < innerWidth && r.right > 0 && r.top < innerHeight &&
          r.bottom > 0 && visible(parent) && !clipped(parent, r)) {
        const line = clean(node.data, 450);
        focus.push(line);
        length += line.length;
      }
    }
    if (focus.length) text = focus.join("\n") + "\n" + text;
  }
  return {
    elements, probes, rows, text: text.slice(0, 24000), truncated: text.length > 24000 || overflow,
    title: clean(document.title), url: location.href, key: String(performance.timeOrigin),
    scroll: Math.round(scrollY), height: innerHeight, width: innerWidth, full: document.documentElement.scrollHeight,
    canvas: [...scope.querySelectorAll("canvas")].some(visible),
    private: privatePage, modal: scope !== document.body, aligned, field, grid
  };
}
