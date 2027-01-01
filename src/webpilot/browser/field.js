/* Run synchronously in the same browser task as collect.js. Never serialize a whole grid. */
({name, where, layoutOnly, clarifiers = []}, scope, visible, insideClips) => {
  if (scope !== document.body || document.querySelector('[aria-busy="true"]')) return {status: "busy"};
  const tables = scope.querySelectorAll("table");
  const lists = where ? [] : scope.querySelectorAll("dl");
  if (tables.length + lists.length > 24 || scope.querySelectorAll("tr,dt").length > 256 ||
      scope.querySelectorAll("td,th,dd").length > 1024) return {status: "limit"};

  const rendered = node => node && visible(node) && !node.closest('[aria-hidden="true"],del,s');
  const alpha = color => {
    const match = color.match(/^rgba\(.+,\s*([\d.]+)\)$|\/\s*([\d.]+)\)$/);
    return Number(match?.[1] ?? match?.[2] ?? 1);
  };
  const readableInk = parent => {
    const style = getComputedStyle(parent);
    const ink = style.webkitTextFillColor || style.color;
    let opacity = alpha(ink), background = null;
    for (let node = parent; node; node = node.parentElement) {
      const css = getComputedStyle(node);
      opacity *= Number(css.opacity);
      if (opacity < 0.1 || css.textDecorationLine.includes("line-through")) return false;
      if (!background && alpha(css.backgroundColor)) background = css.backgroundColor;
    }
    return ink !== (background || "rgb(255, 255, 255)");
  };
  const text = node => node.innerText.replace(/\s+/g, " ").trim();
  const box = node => node.getBoundingClientRect();
  const sameRow = (a, b) => Math.abs(box(a).top - box(b).top) <= 1 &&
    Math.abs(box(a).bottom - box(b).bottom) <= 1;
  const sameColumn = (a, b) => Math.abs(box(a).left - box(b).left) <= 1 &&
    Math.abs(box(a).right - box(b).right) <= 1 && box(a).bottom <= box(b).top + 1;
  const plain = node => {
    if (!rendered(node) || node.querySelector("input,textarea,select,button,[contenteditable],img,svg,canvas") ||
        node.querySelectorAll("*").length > 32) return false;
    // innerText can include occluded text or omit a visible CSS prefix/suffix.
    for (const part of [node, ...node.querySelectorAll("*")]) {
      if (!rendered(part)) return false;
      for (const pseudo of ["::before", "::after"]) {
        if (!["none", "normal"].includes(getComputedStyle(part, pseudo).content)) return false;
      }
    }
    const cell = box(node);
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    let count = 0, fragments = 0;
    while (walker.nextNode()) {
      if (++count > 64) return false;
      const child = walker.currentNode;
      if (!child.data.trim()) continue;
      const parent = child.parentElement;
      if (!readableInk(parent)) return false;
      range.selectNodeContents(child);
      for (const r of range.getClientRects()) {
        if (++fragments > 64 || !r.width || !r.height || r.left < 0 || r.top < 0 ||
            r.right > innerWidth || r.bottom > innerHeight || r.left < cell.left - 1 ||
            r.right > cell.right + 1 || r.top < cell.top - 1 || r.bottom > cell.bottom + 1)
          return false;
        const area = insideClips(parent, r);
        if (!area || area.right - area.left < r.width - 1 || area.bottom - area.top < r.height - 1)
          return false;
        for (const fraction of [0.1, 0.5, 0.9]) {
          if (document.elementFromPoint(r.left + r.width * fraction, r.top + r.height / 2) !== parent)
            return false;
        }
      }
    }
    return fragments > 0;
  };

  const matches = [];
  const unsupported = {status: "unsupported"};
  const obscured = {status: "obscured"};
  // Separate pass for the planner. No requested field, row key or cell value
  // crosses this boundary. Attest the shape only for small, fully legible grids.
  if (layoutOnly) {
    if (!tables.length || tables.length > 4 || scope.querySelectorAll("th,td").length > 128)
      return unsupported;
    const shapes = [];
    for (const table of tables) {
      const rows = [...table.rows];
      if (rows.length < 2 || rows.length > 16 || !rendered(table) ||
          table.matches("[role]") || table.closest("dl") ||
          table.querySelector("table,dl,[headers],[rowspan],[colspan],[role]")) return unsupported;
      const headers = [...rows[0].cells];
      if (headers.length < 2 || headers.length > 12 ||
          headers.some(h => !h.matches("th") || !["", "col"].includes(h.scope))) return unsupported;
      for (const [r, row] of rows.entries()) {
        if (row.cells.length !== headers.length) return unsupported;
        for (const [c, cell] of [...row.cells].entries()) {
          if (r && !cell.matches("td,th[scope=row]")) return unsupported;
          if (!plain(cell) || text(cell).length > 60 || !sameRow(row.cells[0], cell) ||
              (r && (!sameColumn(headers[c], cell) ||
                box(rows[r-1].cells[c]).bottom > box(cell).top + 1)) ||
              (c && box(row.cells[c-1]).right > box(cell).left + 1)) return obscured;
        }
      }
      shapes.push({rows: rows.length, columns: headers.length});
    }
    return {status: "aligned", shapes};
  }
  // Scan even off-screen records for competing keys. Only the chosen record and its
  // labels must fit in the current viewport. Never guess across merged headers.
  const filters = !where ? [] : Array.isArray(where) ? where : [where];
  const columns = [name, ...filters.map(item => item.column)];
  if ((where && !filters.length) || filters.length > 4 ||
      new Set(columns).size !== columns.length) return unsupported;
  for (const [index, table] of tables.entries()) {
    if (!rendered(table)) continue;
    const rows = [...table.rows];
    if (![...table.querySelectorAll("th")].some(cell => text(cell) === name)) continue;
    if (table.querySelector("table,dl,[headers],[rowspan],[colspan]") ||
        table.closest("dl") || !rows.length) return unsupported;
    if (!where) {
      for (const row of rows) {
        const [term, value] = row.cells;
        if (!rendered(row) || !term || text(term) !== name) continue;
        if (row.cells.length !== 2 || !term.matches("th") || !value.matches("td") ||
            !["", "row"].includes(term.scope)) return unsupported;
        matches.push({source: "pair", block: index + 1, row: row.rowIndex + 1,
          column: 2, term, value});
      }
      continue;
    }
    const headers = [...rows[0].cells];
    const labels = headers.map(text);
    if (columns.some(label => !labels.includes(label))) return unsupported;
    if (columns.some(label => labels.indexOf(label) !== labels.lastIndexOf(label)))
      return {status: "ambiguous"};
    if (headers.some(cell => !cell.matches("th") || !["", "col"].includes(cell.scope)))
      return unsupported;
    const keys = filters.map(item => labels.indexOf(item.column)), field = labels.indexOf(name);
    for (const row of rows.slice(1)) {
      if (!rendered(row)) continue;
      if (row.cells.length !== headers.length || row.parentElement.matches("thead,tfoot"))
        return unsupported;
      const terms = keys.map(key => row.cells[key]), value = row.cells[field];
      if (!terms.every((term, i) => text(term) === filters[i].value)) continue;
      if (terms.some(term => term.matches("th") && !["", "row"].includes(term.scope)) ||
          !value.matches("td"))
        return unsupported;
      matches.push({source: "table", block: index + 1, row: row.rowIndex + 1,
        column: field + 1, term: terms[0], value, keys, terms, headers, labels, cells: row.cells});
    }
  }

  for (const [index, list] of lists.entries()) {
    if (!rendered(list)) continue;
    for (const [n, term] of list.querySelectorAll("dt").entries()) {
      if (text(term) !== name) continue;
      const value = term.nextElementSibling, group = term.parentElement;
      if (list.closest("table") || list.querySelector("dl,table") ||
          !(group === list || (group.matches("div") && group.parentElement === list)) ||
          term.previousElementSibling?.matches("dt") || !value?.matches("dd") ||
          value.nextElementSibling?.matches("dd")) return unsupported;
      matches.push({source: "definition", block: index + 1, row: n + 1, column: 2, term, value});
    }
  }
  if (!matches.length) return {status: "missing"};
  const aligned = match => {
    const {keys, terms, headers, value, column} = match;
    const heading = headers[column - 1];
    return plain(value) && plain(heading) && sameColumn(heading, value) &&
      terms.every((cell, i) => plain(cell) && plain(headers[keys[i]]) &&
        sameColumn(headers[keys[i]], cell) && sameRow(cell, value));
  };
  if (matches.length > 1) {
    const ambiguous = {status: "ambiguous"};
    const first = matches[0];
    // A suggestion is never a match. Return one vetted column label, never
    // the set of candidate values, answer cells, or arbitrary page strings.
    if (!where || filters.length === 4 || !clarifiers.length || matches.length > 8 ||
        first.headers.length > 12 || !matches.every(m => m.block === first.block && aligned(m)))
      return ambiguous;
    const choices = [];
    for (const [at, label] of first.labels.entries()) {
      if (!clarifiers.includes(label) || columns.includes(label) ||
          first.labels.lastIndexOf(label) !== at || first.labels.indexOf(label) !== at)
        continue;
      const header = first.headers[at];
      const cells = matches.map(m => m.cells[at]);
      if (!plain(header) || cells.some((cell, i) => !plain(cell) ||
          !sameColumn(header, cell) || !sameRow(matches[i].value, cell))) continue;
      const terms = cells.map(text);
      if (terms.some(s => !s || s.length > 60) || new Set(terms).size !== terms.length)
        continue;
      choices.push({name: label, block: first.block, column: at + 1, matches: matches.length});
    }
    return choices.length === 1 ? {...ambiguous, suggest: choices[0]} : ambiguous;
  }
  const {source, block, row, column, term, value, keys} = matches[0];
  if (where ? !aligned(matches[0]) : !plain(term) || !plain(value)) return obscured;
  if (source === "definition") {
    const a = box(term), b = box(value);
    const horizontal = Math.min(a.right, b.right) - Math.max(a.left, b.left);
    const vertical = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
    const beside = horizontal <= 1 && vertical >= Math.min(a.height, b.height) / 2;
    const below = horizontal > 1 && b.top >= a.bottom - 1 && b.top - a.bottom <= a.height;
    if (!beside && !below) return obscured;
    for (const other of term.closest("dl").querySelectorAll("dt,dd")) {
      if (term === other || value === other || !rendered(other)) continue;
      const r = box(other);
      if ([a, b].some(c => Math.min(c.right, r.right) - Math.max(c.left, r.left) > 1 &&
          Math.min(c.bottom, r.bottom) - Math.max(c.top, r.top) > 1)) return obscured;
    }
  } else if (!where && !sameRow(term, value)) return obscured;
  const result = text(value);
  if (!result || result.length > 1000) return unsupported;
  const location = !keys ? {} : keys.length === 1
    ? {keyColumn: keys[0] + 1} : {keyColumns: keys.map(k => k + 1)};
  return {status: "found", source, block, row, column, ...location, value: result};
}
