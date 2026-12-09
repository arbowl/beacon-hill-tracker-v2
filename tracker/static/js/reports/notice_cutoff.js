(() => {
  const D = JSON.parse(document.getElementById("data").textContent);
  const $ = (id) => document.getElementById(id);
  const root = document.querySelector(".cutoff-report");
  const BILLS = root.dataset.bills;
  const COMMITTEES = root.dataset.committees;
  const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const MAX_BUCKET = 25; // 25 days or more share one column
  const PAGE = 50;
  const num = (n) => n.toLocaleString("en-US");
  const pct = (n, d) => (d ? Math.round((100 * n) / d) + "%" : "—");
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const fmt = new Intl.DateTimeFormat("en-US", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  const mfmt = new Intl.DateTimeFormat("en-US", { year: "numeric", month: "long", timeZone: "UTC" });
  const date = (d) => fmt.format(new Date(d + "T00:00:00Z"));
  const monthName = (m) => mfmt.format(new Date(m + "-01T00:00:00Z"));
  const CUTOFF = date(D.cutoff);

  D.notices.forEach((n) => {
    n.wd = DAYS[new Date(n.posted + "T00:00:00Z").getUTCDay()];
    n.n = n.bills.length;
    n.m = n.posted.slice(0, 7);
    n.bucket = Math.max(0, Math.min(MAX_BUCKET, n.days));
  });

  const state = { committee: "", unit: "notices", period: "", sort: "heard", dir: -1, all: false };
  const weight = (n) => (state.unit === "bills" ? n.n : 1);
  const unitName = (k) => (state.unit === "bills" ? (k === 1 ? "bill" : "bills") : k === 1 ? "hearing notice" : "hearing notices");
  const tally = (ns) => {
    let all = 0, met = 0;
    ns.forEach((n) => { all += weight(n); if (n.met) met += weight(n); });
    return { all, met };
  };
  // Median days of notice, each notice weighted by the current unit.
  const median = (ns) => {
    const xs = ns.flatMap((n) => Array(weight(n)).fill(n.days)).sort((a, b) => a - b);
    if (!xs.length) return null;
    const h = xs.length >> 1;
    return xs.length % 2 ? xs[h] : (xs[h - 1] + xs[h]) / 2;
  };
  const base = () => D.notices.filter((n) => !state.committee || n.c === state.committee);
  const before = (ns) => ns.filter((n) => n.exempt);
  const after = (ns) => ns.filter((n) => !n.exempt);
  const bucketLabel = (b) => (b === 0 ? "0 days or fewer" : b === MAX_BUCKET ? `${MAX_BUCKET} days or more` : b === 1 ? "1 day" : `${b} days`);
  const span = (ns) => (ns.length ? `${date(ns[0].posted)} to ${date(ns[ns.length - 1].posted)}` : "No announcements");

  function scorecard() {
    const ns = base(), b = before(ns), a = after(ns), tb = tally(b), ta = tally(a);
    $("c-before").textContent = pct(tb.met, tb.all);
    $("c-before-sub").textContent = `${num(tb.met)} of ${num(tb.all)} ${unitName(tb.all)}`;
    $("c-after").textContent = pct(ta.met, ta.all);
    $("c-after-sub").textContent = `${num(ta.met)} of ${num(ta.all)} ${unitName(ta.all)}`;
    const mb = median(b), ma = median(a);
    $("c-mbefore").textContent = mb === null ? "—" : `${mb} days`;
    $("c-mafter").textContent = ma === null ? "—" : `${ma} days`;
    $("c-mbefore-sub").textContent = span(b);
    $("c-mafter-sub").textContent = span(a);
  }

  function months() {
    const ns = base();
    $("months").querySelectorAll(".month").forEach((m) => {
      const t = tally(ns.filter((n) => n.m === m.dataset.m && n.exempt === (m.dataset.p === "b")));
      m.classList.toggle("empty", !t.all);
      m.querySelector(".bar-val").textContent = t.all ? pct(t.met, t.all) : "";
      m.querySelector(".bar-n").textContent = num(t.all);
      m.querySelector(".bar-fill").style.height = t.all ? `${(100 * t.met) / t.all}%` : "0%";
      const part = m.querySelector(".bar-label small").textContent;
      m.dataset.hint = `month|${m.dataset.m}|${t.met}|${t.all}|${m.dataset.p}|${/\u2013/.test(part) ? part : ""}`;
    });
  }

  function histogram() {
    const ns = base();
    const share = (group) => {
      const cols = Array(MAX_BUCKET + 1).fill(0);
      group.forEach((n) => { cols[n.bucket] += weight(n); });
      const total = cols.reduce((s, x) => s + x, 0);
      return { cols, total };
    };
    const b = share(before(ns)), a = share(after(ns));
    const fb = b.cols.map((x) => (b.total ? x / b.total : 0));
    const fa = a.cols.map((x) => (a.total ? x / a.total : 0));
    const peak = Math.max(0.01, ...fb, ...fa);
    $("hist").innerHTML =
      fb.map((_, i) =>
        `<div class="col" data-hint="hist|${i}|${b.cols[i]}|${b.total}|${a.cols[i]}|${a.total}">` +
        `<span class="b" data-h="${(100 * fb[i]) / peak}"></span><span class="a" data-h="${(100 * fa[i]) / peak}"></span></div>`
      ).join("") + `<div class="rule" id="rule"><b>10 days</b></div>`;
    $("hist").querySelectorAll("span[data-h]").forEach((s) => { s.style.height = `${s.dataset.h}%`; });
    const at = (i) => `${((i + 0.5) / (MAX_BUCKET + 1)) * 100}%`;
    $("rule").style.left = `${(10 / (MAX_BUCKET + 1)) * 100}%`;
    $("hist-axis").innerHTML = [0, 5, 10, 15, 20, MAX_BUCKET]
      .map((i) => `<span data-at="${at(i)}">${i === 0 ? "≤0" : i === MAX_BUCKET ? MAX_BUCKET + "+" : i}</span>`)
      .join("");
    $("hist-axis").querySelectorAll("span").forEach((s) => { s.style.left = s.dataset.at; });
  }

  function dots() {
    const rows = Object.entries(D.committees).map(([id, c]) => {
      const ns = D.notices.filter((n) => n.c === id);
      const b = tally(before(ns)), a = tally(after(ns));
      return { id, name: c.name, b, a, br: b.all ? b.met / b.all : null, ar: a.all ? a.met / a.all : null };
    });
    const change = (r) => (r.br !== null && r.ar !== null ? r.ar - r.br : -Infinity);
    rows.sort((x, y) => change(y) - change(x) || (y.ar ?? -1) - (x.ar ?? -1) || x.id.localeCompare(y.id));
    $("dots").innerHTML =
      rows.map((r) => {
        const lo = Math.min(r.br ?? r.ar, r.ar ?? r.br), hi = Math.max(r.br ?? r.ar, r.ar ?? r.br);
        return `<div class="drow${r.id === state.committee ? " on" : ""}" data-id="${r.id}">` +
          `<span class="id"><a href="${COMMITTEES}/${r.id}">${r.id}</a></span>` +
          `<span class="name" title="${esc(r.name)}">${esc(r.name)}</span>` +
          `<div class="dtrack"><span class="span" data-l="${lo * 100}" data-w="${(hi - lo) * 100}"></span>` +
          (r.br !== null ? `<span class="dot b" data-l="${r.br * 100}" data-hint="dot|${r.id}|b"></span>` : "") +
          (r.ar !== null ? `<span class="dot a" data-l="${r.ar * 100}" data-hint="dot|${r.id}|a"></span>` : "") +
          `</div><span class="val">${pct(r.b.met, r.b.all)}${r.b.all ? ` <small>(${r.b.all})</small>` : ""} → <strong>${pct(r.a.met, r.a.all)}</strong> <small>(${r.a.all})</small></span></div>`;
      }).join("") +
      `<div class="dscale"><span></span><span class="pad2"></span><span class="ticks"><span>0%</span><span>50%</span><span>100%</span></span><span></span></div>`;
    $("dots").querySelectorAll("[data-l]").forEach((s) => {
      s.style.left = `${s.dataset.l}%`;
      if (s.dataset.w !== undefined) s.style.width = `${s.dataset.w}%`;
    });
    $("dots")._rows = Object.fromEntries(rows.map((r) => [r.id, r]));
    const both = rows.filter((r) => r.br !== null && r.ar !== null).length;
    $("cmeta").textContent = `${rows.length} committees, ${both} with announcements in both periods · share of ${state.unit === "bills" ? "bills" : "announcements"} giving 10 days' notice, before → after`;
  }

  function rowsShown() {
    const ns = base().filter((n) => !state.period || (state.period === "before") === n.exempt);
    const k = state.sort;
    const val = (n) => (k === "met" ? +n.met : n[k]);
    return [...ns].sort((a, b) => {
      const x = val(a), y = val(b);
      return (x < y ? -1 : x > y ? 1 : 0) * state.dir || (a.heard < b.heard ? 1 : -1);
    });
  }

  function table() {
    const ns = rowsShown();
    const shown = state.all ? ns : ns.slice(0, PAGE);
    $("tbody").innerHTML = shown
      .map((n) => {
        const bills = n.bills.map((b) => `<a href="${BILLS}/${b}">${b}</a>`).join(" ");
        return `<tr><td class="mono"><a href="${COMMITTEES}/${n.c}">${n.c}</a><span class="cname">${esc(D.committees[n.c].name)}</span></td>` +
          `<td class="day">${date(n.heard)}</td>` +
          `<td class="day">${date(n.posted)}<small>${n.wd}</small>${n.kind === "new date" ? '<span class="cname">New date</span>' : ""}</td>` +
          `<td class="num">${n.days}</td>` +
          `<td class="num"><details><summary>${n.n}</summary><div class="billlist">${bills}</div></details></td>` +
          `<td><span class="verdict ${n.met ? "given" : "short"}">${n.met ? "Given" : "Short"}${n.exempt ? "<small>Exempt: before the rules</small>" : ""}</span></td></tr>`;
      })
      .join("");
    $("empty").hidden = ns.length > 0;
    $("more-wrap").hidden = ns.length === 0;
    $("more").hidden = state.all || ns.length <= PAGE;
    $("more").textContent = `Show all ${num(ns.length)}`;
    const parts = [];
    if (state.committee) parts.push(state.committee);
    if (state.period) parts.push(state.period === "before" ? `before ${CUTOFF}` : `on or after ${CUTOFF}`);
    const met = ns.filter((n) => n.met).length;
    $("meta").textContent =
      `${num(ns.length)} hearing notices, ${num(met)} with 10 days' notice` + (parts.length ? ` · ${parts.join(" · ")}` : "") +
      (shown.length < ns.length ? ` · showing ${shown.length}` : "");
    document.querySelectorAll("#table th").forEach((th) => {
      const key = th.querySelector("button").dataset.key;
      if (key === state.sort) th.setAttribute("aria-sort", state.dir > 0 ? "ascending" : "descending");
      else th.removeAttribute("aria-sort");
    });
  }

  function render() {
    scorecard();
    months();
    histogram();
    dots();
    table();
  }

  // Controls
  $("committee").onchange = (e) => { state.committee = e.target.value; state.all = false; render(); };
  $("unit").onchange = (e) => { state.unit = e.target.value; render(); };
  $("period").onchange = (e) => { state.period = e.target.value; state.all = false; table(); };
  $("reset").onclick = () => {
    Object.assign(state, { committee: "", period: "", all: false });
    $("committee").value = "";
    $("period").value = "";
    render();
  };
  $("dots").addEventListener("click", (e) => {
    if (e.target.closest("a")) return;
    const r = e.target.closest(".drow");
    if (!r) return;
    state.committee = state.committee === r.dataset.id ? "" : r.dataset.id;
    $("committee").value = state.committee;
    state.all = false;
    render();
  });
  document.querySelectorAll("#table th button").forEach((btn) => {
    btn.onclick = () => {
      const k = btn.dataset.key;
      state.dir = state.sort === k ? -state.dir : k === "c" ? 1 : -1;
      state.sort = k;
      table();
    };
  });
  $("more").onclick = () => { state.all = true; table(); };
  $("export").onclick = () => {
    const q = (v) => `"${String(v).replace(/"/g, '""')}"`;
    const lines = [["committee", "committee_name", "hearing", "announced", "days_notice", "ten_days", "period", "bills"].join(",")].concat(
      rowsShown().map((n) =>
        [n.c, q(D.committees[n.c].name), n.heard, n.posted, n.days, n.met ? "given" : "short", n.exempt ? "before (exempt)" : "after", q(n.bills.join(" "))].join(",")
      )
    );
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n") + "\n"], { type: "text/csv" }));
    a.download = `hearing-notice-before-after-${D.session}_${D.generated}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  // Tooltip
  const tip = $("tip");
  document.addEventListener("pointermove", (e) => {
    const el = e.target.closest("[data-hint]");
    if (!el) { tip.style.display = "none"; return; }
    const [kind, a, b, c, d, f] = el.dataset.hint.split("|");
    let html;
    if (kind === "month") {
      const [mon, yr] = monthName(a).split(" ");
      html = `<div class="t">Announced ${f ? `${mon} ${f}, ${yr}` : `in ${monthName(a)}`}</div>` +
        (+c ? `${num(+b)} of ${num(+c)} ${unitName(+c)} gave 10 days' notice (${pct(+b, +c)})` : "No announcements");
    } else if (kind === "hist") {
      html = `<div class="t">${bucketLabel(+a)} of notice</div>` +
        `Before: ${num(+b)} of ${num(+c)} ${unitName(+c)} (${pct(+b, +c)})<br>After: ${num(+d)} of ${num(+f)} ${unitName(+f)} (${pct(+d, +f)})`;
    } else {
      const r = $("dots")._rows[a];
      const t = b === "b" ? r.b : r.a;
      html = `<div class="t">${a} ${esc(r.name)}</div>${b === "b" ? `Before ${CUTOFF}` : `On or after ${CUTOFF}`}: ` +
        `${num(t.met)} of ${num(t.all)} ${unitName(t.all)} gave 10 days' notice (${pct(t.met, t.all)})`;
    }
    tip.innerHTML = html;
    tip.style.display = "block";
    tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + "px";
    tip.style.top = e.clientY + 14 + "px";
  });
  addEventListener("scroll", () => { tip.style.display = "none"; }, { passive: true });

  render();
})();
