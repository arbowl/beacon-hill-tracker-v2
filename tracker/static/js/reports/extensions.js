(() => {
  const D = JSON.parse(document.getElementById("data").textContent);
  const $ = (id) => document.getElementById(id);
  const root = document.querySelector(".ext-report");
  const { bills: BILLS, committees: COMMITTEES } = root.dataset;
  const PAGE = 50;
  const MORE = 200;
  const FIELDS = ["q", "committee", "outcome", "disposition"];
  const REPORTS = { r: "Reported out", a: "Accompanied another bill", s: "Sent to study", d: "Discharged" };
  const num = (n) => n.toLocaleString("en-US");
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const fmt = new Intl.DateTimeFormat("en-US", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  const date = (d) => (d ? fmt.format(new Date(d + "T00:00:00Z")) : "–");
  const days = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 86400000);
  const plural = (n, word) => `${num(n)} ${word}${n === 1 ? "" : "s"}`;
  const fold = (s) => s.toLowerCase().replace(/[\u2018\u2019]/g, "'").replace(/[\u2013\u2014]/g, "-");

  function outcome(r) {
    if (r.outcome === "o") return "On time";
    if (r.outcome === "l") return `Late by ${plural(days(r.due, r.reported), "day")}`;
    return r.outcome === "p" ? "Deadline ahead" : "Not reported";
  }

  const records = D.records.map(([bill, committee, heard, base, extended, due, reported, outcome, disposition]) => ({
    bill, committee, heard, base, extended, due, reported, outcome, disposition,
    text: fold(`${bill} ${D.titles[bill] || ""}`),
  }));
  let limit = PAGE;

  function matching() {
    const words = fold($("q").value).split(/\s+/).filter(Boolean);
    const [committee, result, disposition] = ["committee", "outcome", "disposition"].map((id) => $(id).value);
    return records.filter((r) =>
      words.every((w) => r.text.includes(w)) &&
      (!committee || r.committee === committee) &&
      (!result || r.outcome === result) &&
      (!disposition || r.disposition === disposition)
    );
  }

  function row(r) {
    const capped = r.due !== r.extended ? `<span class="sub">measured against ${date(r.due)}</span>` : "";
    const report = r.disposition ? `<span class="sub">${REPORTS[r.disposition]}</span>` : "";
    return (
      `<tr><td><a class="mono" href="${BILLS}/${r.bill}">${r.bill}</a> ` +
      `<a class="source" href="https://malegislature.gov/Bills/${D.session}/${r.bill}" rel="noopener" aria-label="${r.bill} on malegislature.gov">(source)</a>` +
      `<span class="title">${esc(D.titles[r.bill] || "")}</span></td>` +
      `<td><a class="mono" href="${COMMITTEES}/${r.committee}">${r.committee}</a><span class="cname">${esc(D.committees[r.committee].replace(/^Joint Committee on (the )?/, ""))}</span></td>` +
      `<td class="day">${date(r.heard)}</td><td class="day">${date(r.base)}</td>` +
      `<td class="day">${date(r.extended)}${capped}</td><td class="day">${date(r.reported)}</td>` +
      `<td class="outcome ${r.outcome}">${outcome(r)}${report}</td></tr>`
    );
  }

  function render() {
    const rows = matching();
    const shown = rows.slice(0, limit);
    $("tbody").innerHTML = shown.map(row).join("");
    $("meta").textContent = `${num(rows.length)} records` + (shown.length < rows.length ? ` · showing ${num(shown.length)}` : "");
    $("records").hidden = !rows.length;
    $("empty").hidden = rows.length > 0;
    $("more-wrap").hidden = !rows.length;
    $("more").hidden = shown.length === rows.length;
    syncUrl();
  }

  function syncUrl() {
    const params = new URLSearchParams();
    FIELDS.forEach((f) => $(f).value.trim() && params.set(f, $(f).value.trim()));
    const search = params.toString();
    history.replaceState(null, "", (search ? `?${search}` : location.pathname) + location.hash);
  }

  function restore() {
    const params = new URLSearchParams(location.search);
    FIELDS.forEach((f) => {
      const v = params.get(f);
      const el = $(f);
      if (v === null) return;
      if (el.tagName !== "SELECT" || [...el.options].some((o) => o.value === v)) el.value = v;
    });
  }

  const refilter = () => { limit = PAGE; render(); };
  $("q").addEventListener("input", refilter);
  ["committee", "outcome", "disposition"].forEach((id) => $(id).addEventListener("change", refilter));
  $("reset").addEventListener("click", () => {
    FIELDS.forEach((id) => { $(id).value = ""; });
    refilter();
  });
  $("more").addEventListener("click", () => { limit += MORE; render(); });
  $("export").addEventListener("click", () => {
    const q = (v) => `"${String(v).replace(/"/g, '""')}"`;
    const head = ["bill", "title", "committee", "committee_name", "heard", "original_deadline", "extended_to", "measured_against", "reported", "outcome", "report"];
    const lines = [head.join(",")].concat(
      matching().map((r) =>
        [r.bill, q(D.titles[r.bill] || ""), r.committee, q(D.committees[r.committee]), r.heard, r.base, r.extended, r.due,
          r.reported || "", q(outcome(r)), q(REPORTS[r.disposition] || "")].join(",")
      )
    );
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n") + "\n"], { type: "text/csv" }));
    a.download = `extensions-${D.session}_${D.generated}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href));
  });

  // Committee names filter the records below instead of reloading the page.
  document.querySelectorAll("[data-filter]").forEach((a) =>
    a.addEventListener("click", (e) => {
      e.preventDefault();
      FIELDS.forEach((id) => { $(id).value = ""; });
      $("committee").value = a.dataset.filter;
      refilter();
      $("every").scrollIntoView({ behavior: "smooth", block: "start" });
    })
  );

  // The study toggle swaps each figure between its two server-rendered forms.
  const toggle = $("study");
  toggle.closest(".toggle").hidden = false;
  toggle.addEventListener("change", () => {
    const key = toggle.checked ? "with" : "without";
    root.querySelectorAll("[data-with]").forEach((el) => { el.textContent = el.dataset[key]; });
  });

  $("controls").hidden = false;
  restore();
  render();
})();
