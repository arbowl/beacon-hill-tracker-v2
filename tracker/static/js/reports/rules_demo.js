(() => {
  const D = JSON.parse(document.getElementById("data").textContent);
  const $ = (id) => document.getElementById(id);
  const root = document.querySelector(".demo-report");
  const BILLS = root.dataset.bills;
  const COMMITTEES = root.dataset.committees;
  const PAGE = 50;
  const REQUIREMENTS = ["Reporting deadline", "Hearing notice", "Plain-language summary", "Committee votes"];
  const RATING = { M: "Compliant", P: "Provisional", U: "Non-Compliant" };
  const STATUS = { M: "Met", P: "Provisional", U: "Unmet", "-": "Not owed" };
  const num = (n) => n.toLocaleString("en-US");
  const pct = (n, d) => (d ? ((100 * n) / d).toFixed(1) + "%" : "—");
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  // The checker's own roll-up: any unmet, else anything still waiting, else all met.
  const rate = (s) => (s.includes("U") ? "U" : s.includes("P") ? "P" : "M");
  const outcomes = D.outcomes.map(([base, fake, baseText, fakeText]) => ({
    base, fake, baseText, fakeText, from: rate(base), mixed: fake, to: rate(fake),
  }));
  const segments = D.segments.map(([bill, c, o], i) => ({ i, bill, c, o: outcomes[o] }));

  // swap[i] is true when requirement i is judged by the fake rule.
  const state = { swap: [true, true, true, true], committee: "", change: "changed", q: "", shown: PAGE, open: new Set() };
  const isFake = () => state.swap.some(Boolean);
  const mixName = () => {
    const n = state.swap.filter(Boolean).length;
    if (n === 4) return "All fake rules";
    if (n === 0) return "2025 rules, none swapped";
    return `2025 rules with ${n} fake ${n === 1 ? "rule" : "rules"}`;
  };

  function judge() {
    outcomes.forEach((o) => {
      o.mixed = state.swap.map((fake, i) => (fake ? o.fake[i] : o.base[i])).join("");
      o.to = rate(o.mixed);
    });
  }
  const scope = () => segments.filter((s) => !state.committee || s.c === state.committee);
  const tally = (ss, key) => {
    const t = { M: 0, P: 0, U: 0, all: ss.length };
    ss.forEach((s) => { t[s.o[key]] += 1; });
    t.clear = t.all - t.U;
    return t;
  };

  function names() {
    const name = mixName();
    root.querySelectorAll(".mix-name").forEach((el) => {
      el.textContent = el.closest(".card-label") ? name[0].toLowerCase() + name.slice(1) : name;
    });
  }

  function scorecard(ss) {
    const b = tally(ss, "from"), m = tally(ss, "to");
    $("c-base").textContent = pct(b.clear, b.all);
    $("c-base-sub").textContent = `${num(b.clear)} of ${num(b.all)} segments`;
    $("c-mix").textContent = pct(m.clear, m.all);
    $("c-mix-sub").textContent = `${num(m.clear)} of ${num(m.all)} segments`;
    $("c-cleared").textContent = num(ss.filter((s) => s.o.from === "U" && s.o.to !== "U").length);
    $("c-added").textContent = num(ss.filter((s) => s.o.from !== "U" && s.o.to === "U").length);
    REQUIREMENTS.forEach((_, i) => {
      $(`v-base-${i}`).textContent = num(ss.filter((s) => s.o.base[i] === "U").length);
      $(`v-fake-${i}`).textContent = num(ss.filter((s) => s.o.fake[i] === "U").length);
    });
    const bar = (label, t, fake) =>
      `<div><div class="bar-name">${fake ? '<span class="fake-tag">Fake</span> ' : ""}${label}</div><div class="bar">` +
      ["M", "P", "U"].filter((k) => t[k]).map((k) => {
        const share = (100 * t[k]) / t.all;
        return `<span class="r-${k}" data-w="${share}" data-hint="bar|${label}|${RATING[k]}|${t[k]}|${t.all}">${share >= 8 ? Math.round(share) + "%" : ""}</span>`;
      }).join("") + "</div></div>";
    $("bars").innerHTML = bar("2025 Joint Rules", b, false) + bar(mixName(), m, isFake());
    $("bars").querySelectorAll("[data-w]").forEach((s) => { s.style.width = `${s.dataset.w}%`; });
  }

  function dots() {
    const groups = new Map(Object.keys(D.committees).map((c) => [c, []]));
    segments.forEach((s) => groups.get(s.c).push(s));
    const rows = [...groups].map(([id, ss]) => {
      const b = tally(ss, "from"), m = tally(ss, "to");
      return { id, name: D.committees[id], b, m, br: b.clear / b.all, mr: m.clear / m.all };
    });
    rows.sort((x, y) => (y.mr - y.br) - (x.mr - x.br) || y.br - x.br || x.id.localeCompare(y.id));
    $("dots").innerHTML = rows.map((r) =>
      `<div class="drow${r.id === state.committee ? " on" : ""}" data-id="${r.id}" data-hint="dot|${esc(r.name)}|${r.b.clear}|${r.m.clear}|${r.b.all}">` +
      `<span class="id"><a href="${COMMITTEES}/${r.id}">${r.id}</a></span><span class="name">${esc(r.name)}</span>` +
      `<div class="dtrack"><span class="span" data-l="${100 * Math.min(r.br, r.mr)}" data-w="${100 * Math.abs(r.mr - r.br)}"></span>` +
      `<span class="dot real" data-l="${100 * r.br}"></span><span class="dot mix" data-l="${100 * r.mr}"></span></div>` +
      `<span class="val">${Math.round(100 * r.br)}% → <strong>${Math.round(100 * r.mr)}%</strong></span></div>`
    ).join("") +
      `<div class="dscale"><span></span><span class="pad"></span><span class="ticks"><span>0%</span><span>50%</span><span>100%</span></span><span></span></div>`;
    $("dots").querySelectorAll("[data-l]").forEach((s) => {
      s.style.left = `${s.dataset.l}%`;
      if (s.dataset.w !== undefined) s.style.width = `${s.dataset.w}%`;
    });
  }

  const CHANGE = {
    changed: (o) => o.from !== o.to,
    cleared: (o) => o.from === "U" && o.to !== "U",
    added: (o) => o.from !== "U" && o.to === "U",
    "": () => true,
  };
  function rows() {
    const q = state.q.toUpperCase().replace(/[^A-Z0-9]/g, "");
    return scope().filter((s) => CHANGE[state.change](s.o) && s.bill.includes(q));
  }

  const rating = (k, names) => `<span class="rating ${k}">${names[k]}</span>`;
  function why(s) {
    const cell = (status, text) => `<td>${rating(status, STATUS)}${text === null ? "" : esc(D.texts[text])}</td>`;
    return `<tr class="why"><td colspan="5"><table><thead><tr><th scope="col">Requirement</th><th scope="col">2025 rule</th><th scope="col"><span class="fake-tag">Fake</span> Made-up rule</th></tr></thead><tbody>` +
      REQUIREMENTS.map((name, i) =>
        `<tr><th scope="row">${name}</th>${cell(s.o.base[i], s.o.baseText[i])}${cell(s.o.fake[i], s.o.fakeText[i])}</tr>`
      ).join("") + "</tbody></table></td></tr>";
  }

  function table() {
    const ss = rows();
    const shown = ss.slice(0, state.shown);
    $("tbody").innerHTML = shown.map((s) => {
      const open = state.open.has(s.i);
      return `<tr><td class="mono"><a href="${BILLS}/${s.bill}">${s.bill}</a></td>` +
        `<td><a class="mono" href="${COMMITTEES}/${s.c}">${s.c}</a><span class="cname">${esc(D.committees[s.c])}</span></td>` +
        `<td>${rating(s.o.from, RATING)}</td><td>${rating(s.o.to, RATING)}</td>` +
        `<td class="num"><button class="btn small" type="button" data-open="${s.i}" aria-expanded="${open}" aria-label="Why ${s.bill} is rated this way">${open ? "Hide" : "Why?"}</button></td></tr>` +
        (open ? why(s) : "");
    }).join("");
    $("empty").hidden = ss.length > 0;
    $("more-wrap").hidden = ss.length === 0;
    $("more").hidden = shown.length === ss.length;
    $("meta").textContent = `${num(ss.length)} of ${num(scope().length)} segments` + (shown.length < ss.length ? ` · showing ${num(shown.length)}` : "");
  }

  function render() {
    judge();
    names();
    scorecard(scope());
    dots();
    table();
  }

  // Controls
  const radios = [...root.querySelectorAll(".swap input")];
  const choose = (swap) => {
    state.swap = swap;
    state.shown = PAGE;
    radios.forEach((r) => { r.checked = (r.value === "1") === swap[+r.closest(".swap").dataset.rule]; });
    render();
  };
  radios.forEach((r) => {
    r.onchange = () => choose(state.swap.map((v, i) => (i === +r.closest(".swap").dataset.rule ? r.value === "1" : v)));
  });
  $("all-real").onclick = () => choose([false, false, false, false]);
  $("all-fake").onclick = () => choose([true, true, true, true]);
  const pick = (committee) => {
    state.committee = committee;
    state.shown = PAGE;
    $("committee").value = committee;
    render();
  };
  $("committee").onchange = (e) => pick(e.target.value);
  $("dots").addEventListener("click", (e) => {
    const row = e.target.closest(".drow");
    if (row && !e.target.closest("a")) pick(state.committee === row.dataset.id ? "" : row.dataset.id);
  });
  $("change").onchange = (e) => { state.change = e.target.value; state.shown = PAGE; table(); };
  $("q").oninput = (e) => { state.q = e.target.value; state.shown = PAGE; table(); };
  $("more").onclick = () => { state.shown += PAGE; table(); };
  $("tbody").addEventListener("click", (e) => {
    const button = e.target.closest("[data-open]");
    if (!button) return;
    const i = +button.dataset.open;
    if (!state.open.delete(i)) state.open.add(i);
    table();
    $("tbody").querySelector(`[data-open="${i}"]`).focus();
  });
  $("export").onclick = () => {
    const q = (v) => `"${String(v).replace(/"/g, '""')}"`;
    const slug = ["reporting_deadline", "hearing_notice", "summary", "votes"];
    const head = ["bill", "committee", "committee_name", "rating_2025_rules", "rating_with_fake_rules", "fake_rules_applied"]
      .concat(slug.flatMap((r) => [`${r}_2025_rule`, `${r}_fake_rule`]));
    const applied = slug.filter((_, i) => state.swap[i]).join(" ") || "none";
    const lines = [head.join(",")].concat(rows().map((s) =>
      [s.bill, s.c, q(D.committees[s.c]), RATING[s.o.from], RATING[s.o.to], applied]
        .concat(slug.flatMap((_, i) => [STATUS[s.o.base[i]], STATUS[s.o.fake[i]]])).join(",")
    ));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n") + "\n"], { type: "text/csv" }));
    a.download = `FAKE-rules-demo-${D.session}_${D.generated}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  // Tooltip
  const tip = $("tip");
  document.addEventListener("pointermove", (e) => {
    const el = e.target.closest("[data-hint]");
    if (!el) { tip.style.display = "none"; return; }
    const [kind, a, b, c, d] = el.dataset.hint.split("|");
    tip.innerHTML = kind === "bar"
      ? `<div class="t">${esc(a)}</div>${b}: ${num(+c)} of ${num(+d)} segments (${pct(+c, +d)})`
      : `<div class="t">${esc(a)}</div>No violation, 2025 Joint Rules: ${num(+b)} of ${num(+d)} (${pct(+b, +d)})<br>${mixName()}: ${num(+c)} of ${num(+d)} (${pct(+c, +d)})`;
    tip.style.display = "block";
    tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + "px";
    tip.style.top = e.clientY + 14 + "px";
  });
  addEventListener("scroll", () => { tip.style.display = "none"; }, { passive: true });

  // A reload can restore earlier choices; start from the page's default instead.
  $("committee").value = "";
  $("change").value = "changed";
  $("q").value = "";
  choose([true, true, true, true]);
})();
