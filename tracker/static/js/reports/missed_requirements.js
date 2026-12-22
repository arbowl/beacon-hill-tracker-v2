(() => {
  const D = JSON.parse(document.getElementById("data").textContent);
  const $ = (id) => document.getElementById(id);
  const root = document.querySelector(".missed-report");
  const BILLS = root.dataset.bills;
  const upset = $("upset");
  const columns = [...upset.querySelectorAll(".column")];
  const groups = [...upset.querySelectorAll(".group")];
  const BASE = Number(upset.querySelector(".baseline").getAttribute("y1"));
  const HEIGHT = Math.max(...columns.map((c) => Number(c.querySelector(".bar").getAttribute("height"))));
  const TOTAL_WIDTH = 90;
  const FIRST = 50;
  const num = (n) => n.toLocaleString("en-US");
  const pct = (n, d) => (d ? ((100 * n) / d).toFixed(1) : "0") + "%";
  const short = (id) => D.committees[id].replace(/^Joint Committee on (the )?/, "");
  const segments = (n) => `${num(n)} bill segment${n === 1 ? "" : "s"}`;
  const size = (combo) => (combo === "none" ? 0 : combo.length);

  const records = D.records
    .map(([bill, committee, , missed, late, notice]) => ({ bill, committee, combo: missed || "none", late, notice }))
    .sort((a, b) => size(b.combo) - size(a.combo));
  // pick is null, a combination's key, or the number missed when a whole group is selected.
  const state = { committee: "", pick: null, shown: FIRST };
  const picked = (combo) => state.pick === null || state.pick === combo || state.pick === size(combo);
  const scope = () => records.filter((r) => !state.committee || r.committee === state.committee);

  function chart(own) {
    const count = new Map(columns.map((c) => [c.dataset.combo, 0]));
    own.forEach((r) => count.set(r.combo, count.get(r.combo) + 1));
    const peak = Math.max(1, ...count.values());
    upset.classList.toggle("picked", state.pick !== null);
    for (const c of columns) {
      const n = count.get(c.dataset.combo);
      const h = (HEIGHT * n) / peak;
      const text = `${c.dataset.names}: ${num(n)} (${pct(n, own.length)})`;
      const bar = c.querySelector(".bar");
      bar.setAttribute("height", h);
      bar.setAttribute("y", BASE - h);
      c.querySelector(".n").textContent = num(n);
      c.querySelector(".n").setAttribute("y", BASE - h - 6);
      c.querySelector("title").textContent = text;
      c.setAttribute("aria-label", text);
      c.setAttribute("aria-pressed", String(state.pick === c.dataset.combo));
      c.classList.toggle("picked", picked(c.dataset.combo));
    }
    for (const g of groups) {
      const k = Number(g.dataset.size);
      const n = own.filter((r) => size(r.combo) === k).length;
      g.querySelector(".g-n").textContent = num(n);
      g.querySelector(".g-pct").textContent = pct(n, own.length);
      g.setAttribute("aria-label", `${g.querySelector(".g-label").textContent} missed: ${num(n)} (${pct(n, own.length)})`);
      g.setAttribute("aria-pressed", String(state.pick === k));
    }
    const totals = D.requirements.map(([key]) => [key, own.filter((r) => r.combo !== "none" && r.combo.includes(key)).length]);
    const most = Math.max(1, ...totals.map(([, n]) => n));
    for (const [key, n] of totals) {
      const w = (TOTAL_WIDTH * n) / most;
      upset.querySelector(`[data-total="${key}"]`).setAttribute("width", w);
      const label = upset.querySelector(`[data-total-n="${key}"]`);
      label.setAttribute("x", 152 + w);
      label.textContent = num(n);
    }
    $("chart-meta").textContent = `${segments(own.length)}, ${state.committee ? short(state.committee) : "all joint committees"}`;
  }

  function cell(row, text, cls) {
    const td = row.insertCell();
    td.textContent = text;
    if (cls) td.className = cls;
    return td;
  }

  function list(own) {
    const found = own.filter((r) => picked(r.combo));
    const rows = document.createDocumentFragment();
    for (const r of found.slice(0, state.shown)) {
      const tr = document.createElement("tr");
      const a = document.createElement("a");
      a.href = `${BILLS}/${r.bill}`;
      a.textContent = r.bill;
      cell(tr, "", "mono").append(a);
      cell(tr, short(r.committee));
      cell(tr, D.requirements.filter(([k]) => r.combo !== "none" && r.combo.includes(k)).map(([, name]) => name).join(", ") || "None");
      cell(tr, r.late === null ? "" : num(r.late), "num");
      cell(tr, r.notice === null ? "" : r.notice, "num");
      rows.append(tr);
    }
    $("rows").replaceChildren(rows);
    $("more-wrap").hidden = found.length <= state.shown;
    let what = ", most requirements missed first";
    if (typeof state.pick === "number") what = ` with ${groups[state.pick].querySelector(".g-label").textContent.toLowerCase()} missed`;
    else if (state.pick) what = `: ${columns.find((c) => c.dataset.combo === state.pick).dataset.names}`;
    $("list-meta").textContent = segments(found.length) + what;
  }

  function draw() {
    const own = scope();
    chart(own);
    list(own);
  }

  function pickable(el, value) {
    const toggle = () => {
      state.pick = state.pick === value ? null : value;
      state.shown = FIRST;
      draw();
    };
    el.setAttribute("role", "button");
    el.setAttribute("tabindex", "0");
    el.addEventListener("click", toggle);
    el.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      e.preventDefault();
      toggle();
    });
  }
  columns.forEach((c) => pickable(c, c.dataset.combo));
  groups.forEach((g) => pickable(g, Number(g.dataset.size)));

  $("committee").addEventListener("change", (e) => {
    state.committee = e.target.value;
    state.shown = FIRST;
    draw();
  });
  $("reset").addEventListener("click", () => {
    Object.assign(state, { committee: "", pick: null, shown: FIRST });
    $("committee").value = "";
    draw();
  });
  $("more").addEventListener("click", () => {
    state.shown += 200;
    list(scope());
  });

  // Sortable committee table: each cell carries its value in data-v.
  const table = $("committees");
  const heads = [...table.tHead.rows[0].cells];
  heads.forEach((th, column) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "sort";
    button.append(...th.childNodes);
    th.append(button);
    button.addEventListener("click", () => {
      // Names start A to Z; figures start largest first.
      const current = th.getAttribute("aria-sort");
      const down = current ? current === "ascending" : column !== 0;
      heads.forEach((h) => h.removeAttribute("aria-sort"));
      th.setAttribute("aria-sort", down ? "descending" : "ascending");
      const value = (row) => row.cells[column].dataset.v;
      const rows = [...table.tBodies[0].rows].sort((a, b) => {
        const order = column === 0 ? value(a).localeCompare(value(b)) : Number(value(a)) - Number(value(b));
        return down ? -order : order;
      });
      table.tBodies[0].append(...rows);
    });
  });

  // The committee may be restored by the browser on reload.
  state.committee = $("committee").value;
  $("controls").hidden = false;
  $("hint").hidden = false;
  draw();
})();
