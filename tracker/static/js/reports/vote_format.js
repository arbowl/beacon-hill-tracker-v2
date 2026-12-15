(() => {
  const D = JSON.parse(document.getElementById("data").textContent);
  const $ = (id) => document.getElementById(id);
  const root = document.querySelector(".format-report");
  const { bills: BILLS, committees: COMMITTEES } = root.dataset;
  const PAGE = 50;
  const MORE = 200;
  const FORMATS = { h: "Web page", b: "Both", d: "Document", n: "No vote found" };
  const PLACES = { c: "Committee's Documents tab", m: "Attached to a hearing", r: "Linked from the bill" };
  const num = (n) => n.toLocaleString("en-US");
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const fmt = new Intl.DateTimeFormat("en-US", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  const date = (d) => (d ? fmt.format(new Date(d + "T00:00:00Z")) : "–");
  const places = (p) => [...p].map((c) => PLACES[c]).join("; ");

  // Newest hearing first.
  const records = D.records
    .map(([bill, committee, heard, format, dated, found]) => ({ bill, committee, heard, format, dated, found }))
    .reverse();
  let limit = PAGE;

  function matching() {
    const bill = $("bill").value.toUpperCase().replace(/[^HS0-9]/g, "");
    const [chamber, committee, format] = ["chamber", "committee", "format"].map((id) => $(id).value);
    return records.filter((r) =>
      (!bill || (/^[HS]/.test(bill) ? r.bill.startsWith(bill) : r.bill.slice(1).startsWith(bill))) &&
      (!chamber || r.bill[0] === chamber) &&
      (!committee || r.committee === committee) &&
      (!format || r.format === format)
    );
  }

  function render() {
    const rows = matching();
    const shown = rows.slice(0, limit);
    $("tbody").innerHTML = shown
      .map((r) =>
        `<tr><td class="mono"><a href="${BILLS}/${r.bill}">${r.bill}</a></td>` +
        `<td><a class="mono" href="${COMMITTEES}/${r.committee}">${r.committee}</a><span class="cname">${esc(D.committees[r.committee])}</span></td>` +
        `<td class="day">${date(r.heard)}</td><td>${FORMATS[r.format]}</td>` +
        `<td class="day">${date(r.dated)}</td><td>${places(r.found) || "–"}</td></tr>`
      )
      .join("");
    $("meta").textContent = `${num(rows.length)} records` + (shown.length < rows.length ? ` · showing ${num(shown.length)}` : "");
    $("records").hidden = !rows.length;
    $("empty").hidden = rows.length > 0;
    $("more-wrap").hidden = !rows.length;
    $("more").hidden = shown.length === rows.length;
  }

  const refilter = () => { limit = PAGE; render(); };
  $("bill").addEventListener("input", refilter);
  ["chamber", "committee", "format"].forEach((id) => $(id).addEventListener("change", refilter));
  $("reset").addEventListener("click", () => {
    ["bill", "chamber", "committee", "format"].forEach((id) => { $(id).value = ""; });
    refilter();
  });
  $("more").addEventListener("click", () => { limit += MORE; render(); });
  $("export").addEventListener("click", () => {
    const q = (v) => `"${String(v).replace(/"/g, '""')}"`;
    const lines = [["bill", "committee", "committee_name", "first_heard", "posted_as", "dated", "document_found"].join(",")].concat(
      matching().map((r) =>
        [r.bill, r.committee, q(D.committees[r.committee]), r.heard, q(FORMATS[r.format]), r.dated || "", q(places(r.found))].join(",")
      )
    );
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n") + "\n"], { type: "text/csv" }));
    a.download = `vote-format-${D.session}_${D.generated}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  });

  $("controls").hidden = false;
  render();
})();
