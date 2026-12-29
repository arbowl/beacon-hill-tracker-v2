(() => {
  const $ = (id) => document.getElementById(id);
  const form = $("controls");
  const table = $("table");
  const body = table.tBodies[0];
  const rows = [...body.rows];
  const heads = [...table.tHead.rows[0].cells].filter((th) => th.querySelector("button"));
  const words = [...$("words").querySelectorAll("a")];
  const FIELDS = ["q", "action", "committee"];
  const COLUMNS = ["bill", "title", "committee", "date", "action", "text", "same_title", "searched", "link"];
  const PAGE = 100;
  const num = (n) => n.toLocaleString("en-US");
  const fold = (s) =>
    s.toLowerCase().replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d]/g, '"').replace(/[\u2013\u2014]/g, "-");
  const haystack = new Map(rows.map((r) => [r, fold(`${r.dataset.bill} ${r.dataset.title}`)]));
  // Every word or "quoted phrase" has to match, in any one of the parts separated by OR.
  const parse = (s) =>
    s.trim().split(/\s+OR\s+/).map((part) =>
      (fold(part).match(/"[^"]+"|\S+/g) || []).map((t) => t.replace(/"/g, "")).filter(Boolean)
    );
  const matches = (r, q) => q.some((terms) => terms.every((t) => haystack.get(r).includes(t)));
  const byBill = (a, b) =>
    a.dataset.bill[0].localeCompare(b.dataset.bill[0]) || Number(a.dataset.bill.slice(1)) - Number(b.dataset.bill.slice(1));
  const byText = (key) => (a, b) => a.dataset[key].localeCompare(b.dataset[key], "en-US");
  const COMPARE = {
    bill: byBill, title: byText("title"), committee: byText("committee"), text: byText("text"), day: byText("day"),
  };
  const widest = Math.max(...words.map((a) => Number(a.querySelector(".n").textContent)));
  const sort = { key: "bill", dir: 1 };
  let shown = rows;
  let limit = PAGE;

  function render() {
    const q = parse($("q").value), action = $("action").value, committee = $("committee").value;
    const pool = rows.filter(
      (r) => (!action || r.dataset.action === action) && (!committee || r.dataset.committee === committee)
    );
    shown = pool.filter((r) => matches(r, q));
    shown.sort((a, b) => sort.dir * COMPARE[sort.key](a, b) || byBill(a, b));
    rows.forEach((r) => (r.hidden = true));
    shown.slice(0, limit).forEach((r) => (r.hidden = false));
    body.append(...shown);
    const filtered = shown.length !== rows.length;
    $("meta").textContent = filtered ? `${num(shown.length)} of ${num(rows.length)} entries` : `${num(rows.length)} entries`;
    $("empty").hidden = shown.length > 0;
    $("export").hidden = !filtered || !shown.length;
    $("more-wrap").hidden = shown.length <= limit;
    // Each search counts the bills it would list under the other filters.
    words.forEach((a) => {
      const n = pool.filter((r) => matches(r, parse(a.dataset.query))).length;
      a.querySelector(".n").textContent = num(n);
      a.querySelector("rect").setAttribute("width", ((100 * n) / widest).toFixed(1));
      if (JSON.stringify(parse(a.dataset.query)) === JSON.stringify(q)) a.setAttribute("aria-current", "true");
      else a.removeAttribute("aria-current");
    });
    heads.forEach((th) => {
      if (th.querySelector("button").dataset.key === sort.key)
        th.setAttribute("aria-sort", sort.dir > 0 ? "ascending" : "descending");
      else th.removeAttribute("aria-sort");
    });
    syncUrl();
  }

  function refilter() {
    limit = PAGE;
    render();
  }

  function syncUrl() {
    const params = new URLSearchParams();
    FIELDS.forEach((f) => $(f).value.trim() && params.set(f, $(f).value.trim()));
    if (sort.key !== "bill" || sort.dir < 0) params.set("sort", (sort.dir < 0 ? "-" : "") + sort.key);
    const search = params.toString();
    history.replaceState(null, "", (search ? `?${search}` : location.pathname) + location.hash);
  }

  function restore() {
    const params = new URLSearchParams(location.search);
    FIELDS.forEach((f) => params.has(f) && ($(f).value = params.get(f)));
    const s = params.get("sort") || "";
    const key = s.replace(/^-/, "");
    if (key in COMPARE) Object.assign(sort, { key, dir: s.startsWith("-") ? -1 : 1 });
  }

  const cell = (v) => (/[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v);
  function exportCsv() {
    const lines = shown.map(({ dataset: d }) =>
      [d.bill, d.title, d.committee, d.day, d.action, d.text, d.same, d.searched, d.link].map(cell).join(",")
    );
    const blob = new Blob([[COLUMNS.join(","), ...lines].join("\n") + "\n"], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "missing-votes_filtered.csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href));
  }

  form.addEventListener("input", refilter);
  form.addEventListener("submit", (e) => e.preventDefault());
  form.addEventListener("reset", () => setTimeout(refilter));
  $("export").addEventListener("click", exportCsv);
  $("more").addEventListener("click", () => { limit += PAGE; render(); });
  $("all").addEventListener("click", () => { limit = rows.length; render(); });
  words.forEach((a) =>
    a.addEventListener("click", (e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey) return;
      e.preventDefault();
      // Picking the current search again clears it.
      $("q").value = a.hasAttribute("aria-current") ? "" : a.dataset.query;
      refilter();
    })
  );
  heads.forEach((th) =>
    th.querySelector("button").addEventListener("click", (e) => {
      const key = e.currentTarget.dataset.key;
      sort.dir = sort.key === key ? -sort.dir : 1;
      sort.key = key;
      render();
    })
  );
  restore();
  render();
})();
