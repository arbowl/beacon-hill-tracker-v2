(() => {
  const root = document.querySelector(".conf-report");
  const D = JSON.parse(document.getElementById("data").textContent);
  const BILLS = root.dataset.bills;
  const COMMITTEES = root.dataset.committees;
  const TODAY = root.dataset.today;
  const $ = (id) => document.getElementById(id);
  const fmt = new Intl.DateTimeFormat("en-US", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  const monthFmt = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric", timeZone: "UTC" });
  const when = (d) => new Date(d + "T00:00:00Z");
  const days = (a, b) => Math.round((when(b) - when(a)) / 86400000);
  const day = (d) => fmt.format(when(d));
  const num = (n) => n.toLocaleString("en-US");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const plural = (n, one, many) => `${num(n)} ${n === 1 ? one : many}`;
  const LABEL = { Compliant: ["met", "No violation detected"], "Non-Compliant": ["unmet", "Violation detected"], Provisional: ["prov", "Provisional"] };
  const STAGE = {
    joint: "Joint committee",
    first: "First chamber",
    second: "Second chamber",
    wait: "Until conferees named",
    conference: "In conference",
  };
  // The end of formal business for the session (Joint Rule 12A): a fixed date in
  // the calendar, drawn as a reference line, not a judgment.
  const MARKS = [{ date: "2026-07-31", label: "Formal sessions end" }];
  const state = { show: "pending", align: "calendar", sort: "start" };

  // Stage spans from the dates each conference turns on. A chain without a joint
  // committee stage starts its first chamber at the chain's start.
  function stages(c) {
    const end = c.reported || TODAY;
    const out = [];
    let at = c.start;
    const push = (key, to, note) => {
      if (!to || to < at) return;
      out.push({ key, from: at, to, n: days(at, to), note });
      at = to;
    };
    if (c.joint_out) push("joint", c.joint_out);
    if (c.first) push("first", c.first.date, c.first.branch);
    if (c.second) push("second", c.second.date, c.second.branch);
    push("wait", c.formed);
    push("conference", end);
    return out;
  }
  D.conferences.forEach((c) => {
    c.stages = stages(c);
    c.total = days(c.start, c.reported || TODAY);
    c.of = (k) => (c.stages.find((s) => s.key === k) || { n: 0 }).n;
  });

  const shown = () => {
    const cs = D.conferences.filter((c) => state.show === "all" || !c.reported);
    const by = {
      start: (a, b) => a.start.localeCompare(b.start) || a.formed.localeCompare(b.formed),
      total: (a, b) => b.total - a.total,
      joint: (a, b) => b.of("joint") - a.of("joint"),
      conference: (a, b) => b.of("conference") - a.of("conference"),
    }[state.sort];
    return [...cs].sort((a, b) => by(a, b) || a.bill.localeCompare(b.bill));
  };

  // Scale: calendar dates, or days from each chain's own start.
  function scale(cs) {
    if (state.align === "calendar") {
      const lo = cs.reduce((m, c) => (c.start < m ? c.start : m), TODAY);
      const hi = TODAY;
      const span = Math.max(1, days(lo, hi));
      return { x: (c, d) => (100 * days(lo, d)) / span, lo, hi, span };
    }
    const span = Math.max(1, ...cs.map((c) => c.total));
    return { x: (c, d) => (100 * days(c.start, d)) / span, span };
  }

  function axis(sc) {
    const ticks = [];
    if (state.align === "calendar") {
      // Quarter starts inside the range.
      const lo = when(sc.lo);
      const t = new Date(Date.UTC(lo.getUTCFullYear(), Math.floor(lo.getUTCMonth() / 3) * 3 + 3, 1));
      for (; t <= when(sc.hi); t.setUTCMonth(t.getUTCMonth() + 3)) {
        const iso = t.toISOString().slice(0, 10);
        ticks.push([(100 * days(sc.lo, iso)) / sc.span, monthFmt.format(t)]);
      }
    } else {
      const step = sc.span > 500 ? 100 : 50;
      for (let n = 0; n <= sc.span; n += step) ticks.push([(100 * n) / sc.span, n ? `${n} days` : "Start"]);
    }
    $("axis").innerHTML = ticks.map(([p, l]) => `<span class="tick" data-l="${p}">${l}</span>`).join("");
    $("axis").querySelectorAll("[data-l]").forEach((t) => { t.style.left = `${t.dataset.l}%`; });
    return ticks;
  }

  function guides(sc, ticks) {
    // Guides sit over the track column only, so they're placed in track coordinates.
    const host = $("rows");
    const first = host.querySelector(".track");
    host.querySelectorAll(".guide, .guide-label").forEach((g) => g.remove());
    if (!first) return;
    const left = first.offsetLeft;
    const width = first.clientWidth;
    const line = (p, cls) => {
      const g = document.createElement("div");
      g.className = `guide ${cls}`;
      g.style.left = `${left + (width * p) / 100}px`;
      host.prepend(g);
      return g;
    };
    ticks.forEach(([p]) => line(p, ""));
    if (state.align === "calendar") {
      MARKS.forEach((m) => {
        if (m.date < sc.lo || m.date > sc.hi) return;
        const p = (100 * days(sc.lo, m.date)) / sc.span;
        line(p, "mark");
        const l = document.createElement("span");
        l.className = "guide-label";
        l.textContent = m.label;
        l.style.left = `${left + (width * p) / 100}px`;
        host.append(l);
      });
    }
  }

  function rows() {
    const cs = shown();
    const sc = scale(cs);
    const ticks = axis(sc);
    $("rows").innerHTML = cs
      .map((c) => {
        const segs = c.stages
          .map((s, i) => {
            const a = sc.x(c, s.from);
            const b = sc.x(c, s.to);
            const cls = [`seg st-${s.key}`, i === 0 ? "first" : "", i === c.stages.length - 1 ? "last" : "", !c.reported && s.key === "conference" ? "open" : ""].join(" ");
            return `<span class="${cls}" data-l="${a}" data-w="${Math.max(0, b - a)}" data-hint="${c.bill}|${i}"></span>`;
          })
          .join("");
        const done = c.reported ? `<span class="done">reported</span>` : "";
        return `<div class="grow"><div class="who"><a href="#chain-${c.bill}">${esc(c.subject)}</a><span class="id">${c.bill}</span>${done}</div>` +
          `<div class="track" role="img" aria-label="${esc(c.subject)}: ${c.stages.map((s) => `${STAGE[s.key]} ${s.n} days`).join(", ")}">${segs}</div>` +
          `<span class="val"><strong>${num(c.total)}</strong> days</span></div>`;
      })
      .join("");
    $("rows").querySelectorAll(".seg").forEach((s) => {
      s.style.left = `${s.dataset.l}%`;
      s.style.width = `${s.dataset.w}%`;
    });
    guides(sc, ticks);
    table(cs);
  }

  function table(cs) {
    const keys = ["joint", "first", "second", "wait", "conference"];
    $("table").innerHTML =
      `<thead><tr><th scope="col">Conference bill</th><th scope="col">Chain start</th>${keys.map((k) => `<th scope="col" class="num">${STAGE[k]}</th>`).join("")}<th scope="col" class="num">Total</th><th scope="col">Report</th></tr></thead><tbody>` +
      cs
        .map((c) => {
          const cell = (k) => { const s = c.stages.find((x) => x.key === k); return s ? num(s.n) : "—"; };
          return `<tr><td>${esc(c.subject)} <span class="mono">${c.bill}</span></td><td>${day(c.start)}</td>${keys.map((k) => `<td class="num">${cell(k)}</td>`).join("")}<td class="num">${num(c.total)}</td><td>${c.report ? `<a href="${BILLS}/${c.report}">${c.report}</a>, ${day(c.reported)}` : "None yet"}</td></tr>`;
        })
        .join("") + "</tbody>";
  }

  function chains() {
    const cs = shown();
    $("chains").innerHTML = cs
      .map((c) => {
        const committees = c.joint_committees.map((j) => `<a href="${COMMITTEES}/${j.c}">${esc(j.name)}</a>`);
        const where = committees.length ? `Joint committees: ${committees.join(", ")}` : "No joint committee stage";
        const conferees = Object.entries(c.conferees).map(([b, ns]) => `${b}: ${ns.map(esc).join(", ")}`).join("; ");
        const rowsHtml = c.originals
          .map((o) => {
            const chips = o.ratings.length
              ? o.ratings.map((r) => { const [cls, text] = LABEL[r.label] || ["na", r.label]; return `<span class="chip ${cls}"><span class="dot"></span>${text}<b>${r.c}</b></span>`; }).join(" ")
              : `<span class="chip na"><span class="dot"></span>Not before a joint committee</span>`;
            return `<tr><td class="mono"><a href="${BILLS}/${o.bill}">${o.bill}</a></td><td class="ttl">${esc(o.title)}</td><td class="day">${day(o.referred)}</td><td><div class="chips">${chips}</div></td></tr>`;
          })
          .join("");
        const drafts = c.drafts.length ? `<p>Drafts in between: ${c.drafts.map((b) => `<span class="mono"><a href="${BILLS}/${b}">${b}</a></span>`).join(", ")}.</p>` : "";
        const status = c.reported ? `Reported ${day(c.reported)} as <a href="${BILLS}/${c.report}">${c.report}</a>.` : `Conferees named ${day(c.formed)}; no report yet.`;
        return `<details class="chain" id="chain-${c.bill}"><summary>` +
          `<span class="t">${esc(c.subject)}<span class="id">${c.bill}${c.companion ? ` / ${c.companion}` : ""}</span></span>` +
          `<span class="sub">${where} &middot; first referred ${day(c.start)}</span>` +
          `<span class="count"><strong>${num(c.originals.length)}</strong>${c.originals.length === 1 ? "original bill" : "original bills"}</span>` +
          `</summary><div class="body"><p>${status} Conferees: ${conferees}.</p>${drafts}` +
          `<div class="table-scroll"><table class="data-table"><thead><tr><th scope="col">Bill</th><th scope="col">Title</th><th scope="col">Referred</th><th scope="col">In joint committee</th></tr></thead><tbody>${rowsHtml}</tbody></table></div></div></details>`;
      })
      .join("");
    const n = cs.reduce((a, c) => a + c.originals.length, 0);
    $("lmeta").textContent = `${plural(n, "original bill", "original bills")} behind ${plural(cs.length, "conference bill", "conference bills")}`;
  }

  // Tooltips on every stage.
  const tip = $("tip");
  root.addEventListener("pointermove", (e) => {
    const seg = e.target.closest("[data-hint]");
    if (!seg) { tip.style.display = "none"; return; }
    const [bill, i] = seg.dataset.hint.split("|");
    const c = D.conferences.find((x) => x.bill === bill);
    const s = c.stages[+i];
    const where = s.note ? ` (${s.note})` : "";
    const open = !c.reported && s.key === "conference" ? "still open" : day(s.to);
    tip.innerHTML = `<div class="t">${esc(c.subject)}</div>${STAGE[s.key]}${where}: ${plural(s.n, "day", "days")}<br>${day(s.from)} to ${open}`;
    tip.style.display = "block";
    const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
    tip.style.left = `${x}px`;
    tip.style.top = `${e.clientY + 14}px`;
  });
  root.addEventListener("pointerleave", () => { tip.style.display = "none"; });

  // Opening a chain from its row.
  $("rows").addEventListener("click", (e) => {
    const a = e.target.closest('a[href^="#chain-"]');
    if (a) { const d = document.querySelector(a.getAttribute("href")); if (d) d.open = true; }
  });

  ["show", "align", "sort"].forEach((id) =>
    $(id).addEventListener("change", (e) => { state[id] = e.target.value; rows(); chains(); })
  );
  window.addEventListener("resize", () => guides(scale(shown()), axis(scale(shown()))));
  rows();
  chains();
})();
