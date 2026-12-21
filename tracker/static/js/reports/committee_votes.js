(() => {
  const root = document.querySelector(".votes-report");
  const filter = document.getElementById("motion");
  const buttons = [...filter.querySelectorAll("button")];
  const views = [...root.querySelectorAll(".view")];

  // The motion filter swaps between views the server already rendered.
  function show(key) {
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === key)));
    views.forEach((v) => (v.hidden = v.dataset.view !== key));
  }
  buttons.forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
  filter.hidden = false;

  // Sortable committee tables: each column's cells carry their value in data-v.
  for (const table of root.querySelectorAll("table.committees")) {
    const body = table.tBodies[0];
    const heads = [...table.tHead.rows[0].cells].filter((th) => th.rowSpan === 2).concat([...table.tHead.rows[1].cells]);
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
        const rows = [...body.rows].sort((a, b) => {
          const [x, y] = [value(a), value(b)];
          const order = column === 0 ? x.localeCompare(y) : Number(x) - Number(y);
          return down ? -order : order;
        });
        body.append(...rows);
      });
    });
  }
})();
