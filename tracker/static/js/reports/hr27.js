(() => {
  const $ = (id) => document.getElementById(id);
  const form = $("controls");
  const body = $("table").tBodies[0];
  const rows = Array.from(body.rows);
  const heads = Array.from($("table").tHead.rows[0].cells);
  const FIELDS = ["q", "committee", "order", "day"];
  const COLUMNS = ["bill", "title", "committee", "date", "count", "text", "link"];
  const fold = (s) =>
    s.toLowerCase().replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d]/g, '"').replace(/[\u2013\u2014]/g, "-");
  const haystack = new Map();
  const num = (n) => n.toLocaleString("en-US");
  const billNumber = (s) => Number(s.slice(1));
  const committeeName = (r) => r.querySelector(".committee").textContent;
  const COMPARE = {
    bill: (a, b) => billNumber(a.dataset.bill) - billNumber(b.dataset.bill),
    committee: (a, b) => committeeName(a).localeCompare(committeeName(b), "en-US"),
    order: (a, b) => billNumber(a.dataset.order) - billNumber(b.dataset.order),
    day: (a, b) => a.dataset.day.localeCompare(b.dataset.day),
    title: (a, b) => a.dataset.title.localeCompare(b.dataset.title, "en-US"),
  };
  const sort = { key: "bill", dir: 1 };
  let shown = rows;

  rows.forEach((r) => haystack.set(r, fold(`${r.dataset.bill} ${r.dataset.order} ${r.dataset.title}`)));
  // Every word must appear in the bill number, study order number or title.
  const query = () => fold($("q").value).split(/\s+/).filter(Boolean);
  const matches = (r, q, committee, order, day) =>
    q.every((w) => haystack.get(r).includes(w)) &&
    (!committee || r.dataset.committee === committee) &&
    (!order || r.dataset.order === order) &&
    (!day || r.dataset.day === day);

  function render() {
    const q = query(), committee = $("committee").value, order = $("order").value, day = $("day").value;
    shown = rows.filter((r) => matches(r, q, committee, order, day));
    const cmp = COMPARE[sort.key];
    shown.sort((a, b) => sort.dir * cmp(a, b) || COMPARE.bill(a, b));
    const visible = new Set(shown);
    rows.forEach((r) => (r.hidden = !visible.has(r)));
    body.append(...shown);
    const filtered = shown.length !== rows.length;
    $("meta").textContent = filtered ? `${num(shown.length)} of ${num(rows.length)} bills` : `${num(rows.length)} bills`;
    $("empty").hidden = shown.length > 0;
    $("export").hidden = !filtered || !shown.length;
    heads.forEach((th) => {
      const key = th.querySelector("button").dataset.key;
      if (key === sort.key) th.setAttribute("aria-sort", sort.dir > 0 ? "ascending" : "descending");
      else th.removeAttribute("aria-sort");
    });
    syncUrl();
  }

  function syncUrl() {
    const params = new URLSearchParams();
    FIELDS.forEach((f) => $(f).value.trim() && params.set(f, $(f).value.trim()));
    if (sort.key !== "bill" || sort.dir < 0) params.set("sort", (sort.dir < 0 ? "-" : "") + sort.key);
    const search = params.toString();
    history.replaceState(null, "", search ? `?${search}` : location.pathname);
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
    const lines = shown.map((r) =>
      [r.dataset.bill, r.dataset.title, r.dataset.committee, r.dataset.day, r.dataset.count, r.dataset.text, r.dataset.link]
        .map(cell).join(",")
    );
    const blob = new Blob([[COLUMNS.join(","), ...lines].join("\r\n") + "\r\n"], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "hr27-list_filtered.csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href));
  }

  form.addEventListener("input", render);
  form.addEventListener("submit", (e) => e.preventDefault());
  form.addEventListener("reset", () => setTimeout(render));
  $("export").addEventListener("click", exportCsv);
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
