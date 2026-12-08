(() => {
  const D = JSON.parse(document.getElementById("data").textContent);
  const $ = (id) => document.getElementById(id);
  const root = document.querySelector(".notice-report");
  const BILLS = root.dataset.bills;
  const COMMITTEES = root.dataset.committees;
  const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const LONG = { Mon: "Monday", Tue: "Tuesday", Wed: "Wednesday", Thu: "Thursday", Fri: "Friday", Sat: "Saturday", Sun: "Sunday" };
  const EARLY = new Set(["Mon", "Tue", "Wed"]);
  const LATE = new Set(["Thu", "Fri"]);
  const MAX_BUCKET = 25; // 25 days or more share one column
  const PAGE = 50;
  const num = (n) => n.toLocaleString("en-US");
  const pct = (n, d) => (d ? Math.round((100 * n) / d) + "%" : "—");
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const fmt = new Intl.DateTimeFormat("en-US", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  const date = (d) => fmt.format(new Date(d + "T00:00:00Z"));

  D.notices.forEach((n) => {
    n.wd = DAYS[new Date(n.posted + "T00:00:00Z").getUTCDay()];
    n.n = n.bills.length;
    n.bucket = Math.max(0, Math.min(MAX_BUCKET, n.days));
  });

  const state = { committee: "", unit: "notices", day: "", bucket: null, sort: "heard", dir: -1, all: false };
  const weight = (n) => (state.unit === "bills" ? n.n : 1);
  const unitName = (k) => (state.unit === "bills" ? (k === 1 ? "bill" : "bills") : k === 1 ? "hearing notice" : "hearing notices");
  const tally = (ns) => {
    let all = 0, short = 0;
    ns.forEach((n) => { all += weight(n); if (!n.met) short += weight(n); });
    return { all, short };
  };
  const base = () => D.notices.filter((n) => !state.committee || n.c === state.committee);
  const byDay = (ns) => ns.filter((n) => !state.day || n.wd === state.day);
  const byBucket = (ns) => ns.filter((n) => state.bucket === null || n.bucket === state.bucket);
  const bucketLabel = (b) => (b === 0 ? "0 days or fewer" : b === MAX_BUCKET ? `${MAX_BUCKET} days or more` : b === 1 ? "1 day" : `${b} days`);

  function scorecard() {
    const ns = base();
    const t = tally(ns), e = tally(ns.filter((n) => EARLY.has(n.wd))), l = tally(ns.filter((n) => LATE.has(n.wd)));
    // Distinct bills: a bill heard twice counts once.
    const bills = new Set(ns.flatMap((n) => n.bills)).size;
    const shortBills = new Set(ns.filter((n) => !n.met).flatMap((n) => n.bills)).size;
    $("c-all").textContent = num(ns.length);
    $("c-all-sub").textContent = `hearing notices on ${num(bills)} bills`;
    $("c-early").textContent = pct(e.short, e.all);
    $("c-early-sub").textContent = `${num(e.short)} of ${num(e.all)} ${unitName(e.all)}`;
    $("c-late").textContent = pct(l.short, l.all);
    $("c-late-sub").textContent = `${num(l.short)} of ${num(l.all)} ${unitName(l.all)}`;
    $("c-bills").textContent = num(shortBills);
    $("c-bills-sub").textContent = `of ${num(bills)} bills`;
  }

  function weekdays() {
    const ns = byBucket(base());
    const host = $("weekdays");
    host.classList.toggle("picked", !!state.day);
    host.querySelectorAll(".bar").forEach((b) => {
      const t = tally(ns.filter((n) => n.wd === b.dataset.day));
      b.querySelector(".bar-val").textContent = pct(t.short, t.all);
      b.querySelector(".bar-n").textContent = num(t.all);
      b.querySelector(".bar-fill").style.height = t.all ? `${(100 * t.short) / t.all}%` : "0%";
      b.classList.toggle("on", b.dataset.day === state.day);
      b.setAttribute("aria-pressed", b.dataset.day === state.day ? "true" : "false");
      b.dataset.hint = `day|${b.dataset.day}|${t.short}|${t.all}`;
      b.setAttribute("aria-label", `${LONG[b.dataset.day]}: ${pct(t.short, t.all)} short notice, ${t.short} of ${t.all} ${unitName(t.all)}`);
    });
  }

  function histogram() {
    const ns = byDay(base());
    const cols = Array.from({ length: MAX_BUCKET + 1 }, () => ({ met: 0, short: 0 }));
    ns.forEach((n) => { cols[n.bucket][n.met ? "met" : "short"] += weight(n); });
    const peak = Math.max(1, ...cols.map((c) => c.met + c.short));
    const host = $("hist");
    host.classList.toggle("picked", state.bucket !== null);
    host.innerHTML =
      cols
        .map((c, b) =>
          `<div class="col${b === state.bucket ? " on" : ""}" data-b="${b}" data-hint="hist|${b}|${c.met}|${c.short}">` +
          `<span class="noncompliant" data-h="${(100 * c.short) / peak}"></span>` +
          `<span class="compliant" data-h="${(100 * c.met) / peak}"></span></div>`
        )
        .join("") + `<div class="rule" id="rule"><b>10 days</b></div>`;
    host.querySelectorAll("span[data-h]").forEach((s) => { s.style.height = `${s.dataset.h}%`; });
    const at = (b) => `${((b + 0.5) / (MAX_BUCKET + 1)) * 100}%`;
    $("rule").style.left = `${(10 / (MAX_BUCKET + 1)) * 100}%`;
    $("hist-axis").innerHTML = [0, 5, 10, 15, 20, MAX_BUCKET]
      .map((b) => `<span data-at="${at(b)}">${b === 0 ? "≤0" : b === MAX_BUCKET ? MAX_BUCKET + "+" : b}</span>`)
      .join("");
    $("hist-axis").querySelectorAll("span").forEach((s) => { s.style.left = s.dataset.at; });
  }

  function dots() {
    const rows = Object.entries(D.committees).map(([id, c]) => {
      const ns = D.notices.filter((n) => n.c === id && (state.bucket === null || n.bucket === state.bucket));
      const e = tally(ns.filter((n) => EARLY.has(n.wd)));
      const l = tally(ns.filter((n) => LATE.has(n.wd)));
      return { id, name: c.name, e, l, er: e.all ? e.short / e.all : null, lr: l.all ? l.short / l.all : null };
    }).filter((r) => r.e.all || r.l.all);
    const gap = (r) => (r.er !== null && r.lr !== null ? r.er - r.lr : -Infinity);
    rows.sort((a, b) => gap(b) - gap(a) || (b.er ?? -1) - (a.er ?? -1) || a.id.localeCompare(b.id));
    $("dots").innerHTML =
      rows
        .map((r) => {
          const lo = Math.min(r.er ?? r.lr, r.lr ?? r.er), hi = Math.max(r.er ?? r.lr, r.lr ?? r.er);
          return `<div class="drow${r.id === state.committee ? " on" : ""}" data-id="${r.id}">` +
            `<span class="id"><a href="${COMMITTEES}/${r.id}">${r.id}</a></span>` +
            `<span class="name" title="${esc(r.name)}">${esc(r.name)}</span>` +
            `<div class="dtrack"><span class="span" data-l="${lo * 100}" data-w="${(hi - lo) * 100}"></span>` +
            (r.lr !== null ? `<span class="dot late" data-l="${r.lr * 100}" data-hint="dot|${r.id}|late"></span>` : "") +
            (r.er !== null ? `<span class="dot early" data-l="${r.er * 100}" data-hint="dot|${r.id}|early"></span>` : "") +
            `</div><span class="val"><strong>${pct(r.e.short, r.e.all)}</strong> vs ${pct(r.l.short, r.l.all)}</span></div>`;
        })
        .join("") +
      `<div class="dscale"><span></span><span class="pad2"></span><span class="ticks"><span>0%</span><span>50%</span><span>100%</span></span><span></span></div>`;
    $("dots").querySelectorAll("[data-l]").forEach((s) => {
      s.style.left = `${s.dataset.l}%`;
      if (s.dataset.w !== undefined) s.style.width = `${s.dataset.w}%`;
    });
    $("dots")._rows = Object.fromEntries(rows.map((r) => [r.id, r]));
    const scope = state.bucket === null ? "" : ` · ${bucketLabel(state.bucket)} of notice`;
    $("cmeta").textContent = `${rows.length} committees · share of ${state.unit === "bills" ? "bills" : "announcements"} with short notice, Monday to Wednesday vs Thursday or Friday${scope}`;
  }

  function rowsShown() {
    const ns = byBucket(byDay(base()));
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
        const name = D.committees[n.c].name;
        const bills = n.bills.map((b) => `<a href="${BILLS}/${b}">${b}</a>`).join(" ");
        return `<tr><td class="mono"><a href="${COMMITTEES}/${n.c}">${n.c}</a><span class="cname">${esc(name)}</span></td>` +
          `<td class="day">${date(n.heard)}</td>` +
          `<td class="day">${date(n.posted)}<small>${n.wd}</small>${n.kind === "new date" ? '<span class="cname">New date</span>' : ""}</td>` +
          `<td class="num">${n.days}</td>` +
          `<td class="num"><details><summary>${n.n}</summary><div class="billlist">${bills}</div></details></td>` +
          `<td><span class="verdict ${n.met ? "given" : "short"}">${n.met ? "Given" : "Short"}</span></td></tr>`;
      })
      .join("");
    $("empty").hidden = ns.length > 0;
    $("more-wrap").hidden = ns.length === 0;
    $("more").hidden = state.all || ns.length <= PAGE;
    $("more").textContent = `Show all ${num(ns.length)}`;
    const parts = [];
    if (state.committee) parts.push(state.committee);
    if (state.day) parts.push(`announced on a ${LONG[state.day]}`);
    if (state.bucket !== null) parts.push(bucketLabel(state.bucket) + " of notice");
    const short = ns.filter((n) => !n.met).length;
    $("meta").textContent =
      `${num(ns.length)} hearing notices, ${num(short)} short` + (parts.length ? ` · ${parts.join(" · ")}` : "") +
      (shown.length < ns.length ? ` · showing ${shown.length}` : "");
    document.querySelectorAll("#table th").forEach((th) => {
      const key = th.querySelector("button").dataset.key;
      if (key === state.sort) th.setAttribute("aria-sort", state.dir > 0 ? "ascending" : "descending");
      else th.removeAttribute("aria-sort");
    });
  }

  function render() {
    scorecard();
    weekdays();
    histogram();
    dots();
    table();
  }

  // Controls
  $("committee").onchange = (e) => { state.committee = e.target.value; state.all = false; render(); };
  $("unit").onchange = (e) => { state.unit = e.target.value; render(); };
  $("reset").onclick = () => {
    Object.assign(state, { committee: "", day: "", bucket: null, all: false });
    $("committee").value = "";
    render();
  };
  $("weekdays").addEventListener("click", (e) => {
    const b = e.target.closest(".bar");
    if (!b) return;
    state.day = state.day === b.dataset.day ? "" : b.dataset.day;
    state.all = false;
    render();
  });
  $("hist").addEventListener("click", (e) => {
    const c = e.target.closest(".col");
    if (!c) return;
    const b = +c.dataset.b;
    state.bucket = state.bucket === b ? null : b;
    state.all = false;
    render();
  });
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
    const lines = [["committee", "committee_name", "hearing", "announced", "weekday", "days_notice", "notice", "bills"].join(",")].concat(
      rowsShown().map((n) =>
        [n.c, q(D.committees[n.c].name), n.heard, n.posted, LONG[n.wd], n.days, n.met ? "given" : "short", q(n.bills.join(" "))].join(",")
      )
    );
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n") + "\n"], { type: "text/csv" }));
    a.download = `hearing-notice-${D.session}_${D.generated}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  // Tooltip
  const tip = $("tip");
  document.addEventListener("pointermove", (e) => {
    const el = e.target.closest("[data-hint]");
    if (!el) { tip.style.display = "none"; return; }
    const [kind, a, b, c] = el.dataset.hint.split("|");
    let html;
    if (kind === "day") {
      html = `<div class="t">Announced on a ${LONG[a]}</div>${num(+b)} of ${num(+c)} ${unitName(+c)} short (${pct(+b, +c)})`;
    } else if (kind === "hist") {
      const t = +b + +c;
      html = `<div class="t">${bucketLabel(+a)} of notice</div>${num(t)} ${unitName(t)}` +
        (+c ? `<br>${num(+c)} short of the required period` : "");
    } else {
      const r = $("dots")._rows[a];
      const t = b === "early" ? r.e : r.l;
      html = `<div class="t">${a} ${esc(r.name)}</div>Announced ${b === "early" ? "Monday to Wednesday" : "Thursday or Friday"}: ` +
        `${num(t.short)} of ${num(t.all)} ${unitName(t.all)} short (${pct(t.short, t.all)})`;
    }
    tip.innerHTML = html;
    tip.style.display = "block";
    tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + "px";
    tip.style.top = e.clientY + 14 + "px";
  });
  addEventListener("scroll", () => { tip.style.display = "none"; }, { passive: true });

  render();
})();
