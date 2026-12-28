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
  const split = (s) => fold(s).split(/\s+/).filter(Boolean);
  const hasWords = (r, q) => q.every((w) => haystack.get(r).includes(w));
  const byBill = (a, b) =>
    a.dataset.bill[0].localeCompare(b.dataset.bill[0]) || Number(a.dataset.bill.slice(1)) - Number(b.dataset.bill.slice(1));
  const byText = (key) => (a, b) => a.dataset[key].localeCompare(b.dataset[key], "en-US");
  const COMPARE = {
    bill: byBill, title: byText("title"), committee: byText("committee"), text: byText("text"), day: byText("day"),
  };
  const widest = Math.max(...words.map((a) => Number(a.querySelector(".n").textContent)));
  const exampleText = $("request-text").textContent;
  const exampleMeta = $("request-meta").textContent;
  const sort = { key: "bill", dir: 1 };
  const picked = new Set();
  let shown = rows;
  let limit = PAGE;

  function render() {
    const q = split($("q").value), action = $("action").value, committee = $("committee").value;
    const pool = rows.filter(
      (r) => (!action || r.dataset.action === action) && (!committee || r.dataset.committee === committee)
    );
    shown = pool.filter((r) => hasWords(r, q));
    shown.sort((a, b) => sort.dir * COMPARE[sort.key](a, b) || byBill(a, b));
    rows.forEach((r) => (r.hidden = true));
    shown.slice(0, limit).forEach((r) => (r.hidden = false));
    body.append(...shown);
    const filtered = shown.length !== rows.length;
    $("meta").textContent = filtered ? `${num(shown.length)} of ${num(rows.length)} entries` : `${num(rows.length)} entries`;
    $("empty").hidden = shown.length > 0;
    $("export").hidden = !filtered || !shown.length;
    $("more-wrap").hidden = shown.length <= limit;
    // Each word counts the bills it would list under the other filters.
    words.forEach((a) => {
      const n = pool.filter((r) => hasWords(r, split(a.dataset.word))).length;
      a.querySelector(".n").textContent = num(n);
      a.querySelector("rect").setAttribute("width", ((100 * n) / widest).toFixed(1));
      if (split(a.dataset.word).join(" ") === q.join(" ")) a.setAttribute("aria-current", "true");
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

  const longDay = (iso) =>
    new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" });

  function requestText(list) {
    const one = list.length === 1;
    const committees = Map.groupBy
      ? Map.groupBy(list, (r) => r.dataset.committee)
      : list.reduce((m, r) => m.set(r.dataset.committee, [...(m.get(r.dataset.committee) || []), r]), new Map());
    const groups = [...committees].map(([committee, own]) =>
      [committee, ...own.map((r) => {
        const d = r.dataset;
        return `- ${d.bill}, "${d.title}." The bill's history on malegislature.gov says "${d.text}" on ${longDay(d.day)}.`;
      })].join("\n")
    );
    return [
      "This is a request for public records.",
      "Please send me a copy of the roll call or electronic poll showing how each member voted in committee on the following:",
      ...groups,
      one
        ? "I looked for this record on malegislature.gov and couldn't find it. If it's already posted, a link is fine. If no such record exists, please say so."
        : "I looked for these records on malegislature.gov and couldn't find them. If any are already posted, links are fine. If no such record exists for a bill, please say so for that bill.",
    ].join("\n\n");
  }

  function renderPicked() {
    const list = [...picked].sort((a, b) => byText("committee")(a, b) || byBill(a, b));
    const count = `${num(list.length)} ${list.length === 1 ? "bill" : "bills"} selected`;
    $("request-text").textContent = list.length ? requestText(list) : exampleText;
    $("request-meta").textContent = list.length ? count : exampleMeta;
    $("picked-n").textContent = count;
    $("picked").hidden = $("unpick").hidden = !list.length;
  }

  function pick(row, on) {
    row.querySelector(".pick input").checked = on;
    row.classList.toggle("on", on);
    if (on) picked.add(row);
    else picked.delete(row);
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
      // Picking the current word again clears it.
      $("q").value = a.hasAttribute("aria-current") ? "" : a.dataset.word;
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
  body.addEventListener("change", (e) => {
    pick(e.target.closest("tr"), e.target.checked);
    renderPicked();
  });
  $("unpick").addEventListener("click", () => {
    [...picked].forEach((r) => pick(r, false));
    renderPicked();
  });

  table.querySelectorAll(".pick").forEach((c) => (c.hidden = false));
  $("request-hint").hidden = false;
  // A reload can restore checked boxes.
  rows.forEach((r) => r.querySelector(".pick input").checked && pick(r, true));
  restore();
  render();
  renderPicked();
})();
