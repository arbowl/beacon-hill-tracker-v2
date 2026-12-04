(() => {
  const D = JSON.parse(document.getElementById("data").textContent);
  const $ = (id) => document.getElementById(id);
  const fmt = new Intl.DateTimeFormat("en-US", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  const long = new Intl.DateTimeFormat("en-US", { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" });
  const when = (d) => new Date(d + "T00:00:00Z");
  const day = (i) => fmt.format(when(D.dates[i]));
  const num = (n) => n.toLocaleString("en-US");
  const share = (n, d) => (d ? (100 * n) / d : 0);
  const pct = (n, d) => Math.round(share(n, d)) + "%";
  // Stored order is [good, bad, waiting]; drawn good | waiting | bad, as the site does.
  const ORDER = [0, 2, 1];
  const CLASS = ["compliant", "noncompliant", "provisional"];
  const NAMES = {
    "": ["No violation detected", "Violation detected", "Provisional"],
    req: ["Met", "Unmet", "Provisional"],
  };
  const LABEL_MIN_PX = 40;
  const state = { i: D.dates.length - 1, req: "", chamber: "", sort: "id", scale: "share" };
  let timer = null;

  const total = (v) => v[0] + v[1] + v[2];
  const names = () => (state.req ? NAMES.req : NAMES[""]);
  const unit = () => (state.req ? "obligations" : "bill segments");
  const series = (c) => (state.req ? c.req[state.req] : c.all);
  // Committees that owe nothing at any date in this view are left out.
  const shown = () =>
    D.committees.filter(
      (c) => (!state.chamber || c.chamber === state.chamber) && series(c).some((v) => total(v))
    );

  function legend() {
    $("legend").innerHTML = ORDER.map(
      (k) => `<li><span class="swatch ${CLASS[k]}"></span>${names()[k]}</li>`
    ).join("");
  }

  function overview() {
    const cs = shown();
    const sums = D.dates.map((_, i) =>
      cs.reduce((a, c) => { const v = series(c)[i]; return [a[0] + v[0], a[1] + v[1], a[2] + v[2]]; }, [0, 0, 0])
    );
    const peak = Math.max(1, ...sums.map(total));
    const el = $("overview");
    el.innerHTML = sums
      .map((v, i) => {
        const segs = ORDER.map((k) => `<span class="${CLASS[k]}" data-h="${(100 * v[k]) / peak}"></span>`).join("");
        return `<div class="col${i === state.i ? " on" : ""}" data-i="${i}" data-hint="${i}">${segs}</div>`;
      })
      .join("");
    el.querySelectorAll("span[data-h]").forEach((s) => { s.style.height = `${s.dataset.h}%`; });
    el._sums = sums;
    $("axis").innerHTML = `<span>${day(0)}</span><span>${day(D.dates.length - 1)}</span>`;
  }

  function delta(k, i) {
    // Change in share, in percentage points, since the previous date.
    if (i === 0) return "";
    const now = $("overview")._sums[i];
    const before = $("overview")._sums[i - 1];
    if (!total(before)) return "";
    const d = share(now[k], total(now)) - share(before[k], total(before));
    const rounded = Math.round(d * 10) / 10;
    // Provisional moving either way is neither good nor bad news.
    const good = k === 0 ? rounded > 0 : rounded < 0;
    const cls = rounded === 0 || k === 2 ? "flat" : good ? "up" : "down";
    const sign = rounded > 0 ? "+" : rounded < 0 ? "\u2212" : "\u00b1";
    return `<div class="delta"><div class="${cls}">${sign}${Math.abs(rounded).toFixed(1)} pts</div>` +
      `<div class="period">since ${day(i - 1)}</div></div>`;
  }

  function scorecard() {
    const i = state.i;
    const v = $("overview")._sums[i];
    const t = total(v);
    $("when").textContent = long.format(when(D.dates[i]));
    $("judged").textContent = t ? `${num(t)} ${unit()} judged` : "Nothing judged yet";
    ORDER.forEach((k) => {
      $(`card-${k}`).innerHTML =
        delta(k, i) +
        `<p class="card-label"><span class="card-marker ${CLASS[k]}"></span>${names()[k]}</p>` +
        `<p class="card-value">${t ? pct(v[k], t) : "\u2014"}</p>` +
        `<p class="card-sub">${num(v[k])} ${unit()}</p>`;
    });
  }

  function rows() {
    const cs = shown();
    const i = state.i;
    const peak = Math.max(1, ...cs.map((c) => Math.max(...series(c).map(total))));
    const rate = (c) => { const v = series(c)[i]; const t = total(v); return t ? v[0] / t : -1; };
    const sorted = [...cs];
    if (state.sort === "rate") sorted.sort((a, b) => rate(b) - rate(a) || a.id.localeCompare(b.id));
    else if (state.sort === "bad") sorted.sort((a, b) => series(b)[i][1] - series(a)[i][1] || a.id.localeCompare(b.id));
    const host = $("rows");
    const keep = new Map([...host.children].map((r) => [r.dataset.id, r]));
    host.replaceChildren(
      ...sorted.map((c) => {
        let r = keep.get(c.id);
        if (!r) {
          r = document.createElement("div");
          r.className = "row";
          r.dataset.id = c.id;
          r.innerHTML =
            `<span class="id">${c.id}</span><span class="name" title="${c.name}">${c.name}</span>` +
            `<div class="track">${ORDER.map((k) => `<div class="seg ${CLASS[k]}" data-k="${k}"><b></b></div>`).join("")}</div>` +
            `<span class="val"></span>`;
        }
        const v = series(c)[i];
        const t = total(v);
        const base = state.scale === "share" ? t : peak;
        const segs = [...r.querySelectorAll(".seg")];
        const on = segs.filter((s) => v[+s.dataset.k] > 0);
        segs.forEach((s) => {
          const k = +s.dataset.k;
          s.hidden = !v[k];
          s.style.width = base ? `${(100 * v[k]) / base}%` : "0%";
          s.dataset.hint = `${c.id}|${k}`;
          s.classList.toggle("first", s === on[0]);
          s.classList.toggle("last", s === on[on.length - 1]);
        });
        r.querySelector(".val").innerHTML = t
          ? `<strong>${pct(v[0], t)}</strong> of ${num(t)}`
          : "none yet";
        return r;
      })
    );
    // Print each part's share inside it where it fits: a second cue beside color.
    host.querySelectorAll(".row").forEach((r) => {
      const c = D.committees.find((x) => x.id === r.dataset.id);
      const v = series(c)[i];
      const width = r.querySelector(".track").clientWidth;
      const base = state.scale === "share" ? total(v) : peak;
      r.querySelectorAll(".seg").forEach((s) => {
        const k = +s.dataset.k;
        const px = base ? (width * v[k]) / base : 0;
        s.firstChild.textContent = px >= LABEL_MIN_PX ? pct(v[k], total(v)) : "";
      });
    });
    $("list-meta").textContent = `${sorted.length} committees \u00b7 share with no violation detected, of ${unit()} judged on ${day(i)}`;
    $("table").innerHTML =
      `<thead><tr><th>Committee</th>${ORDER.map((k) => `<th>${names()[k]}</th>`).join("")}<th>Total</th></tr></thead><tbody>` +
      sorted
        .map((c) => {
          const v = series(c)[i];
          return `<tr><td>${c.id} ${c.name}</td>${ORDER.map((k) => `<td>${num(v[k])}</td>`).join("")}<td>${num(total(v))}</td></tr>`;
        })
        .join("") + "</tbody>";
  }

  function setIndex(i) {
    state.i = Math.max(0, Math.min(D.dates.length - 1, i));
    $("slider").value = state.i;
    $("overview").querySelectorAll(".col").forEach((c) => c.classList.toggle("on", +c.dataset.i === state.i));
    scorecard();
    rows();
  }

  function full() {
    legend();
    overview();
    setIndex(state.i);
  }

  // Controls
  const req = $("req");
  req.innerHTML =
    `<option value="">Every rule</option>` +
    D.requirements.map((r) => `<option value="${r.id}">${r.name}</option>`).join("");
  req.onchange = () => { state.req = req.value; full(); };
  $("chamber").onchange = (e) => { state.chamber = e.target.value; $("rows").replaceChildren(); full(); };
  $("sort").onchange = (e) => { state.sort = e.target.value; rows(); };
  $("scale").onchange = (e) => { state.scale = e.target.value; rows(); };
  const slider = $("slider");
  slider.max = D.dates.length - 1;
  slider.oninput = () => { stop(); setIndex(+slider.value); };
  addEventListener("resize", () => rows());

  function stop() {
    if (timer) clearInterval(timer);
    timer = null;
    $("play").textContent = "Play";
  }
  $("play").onclick = () => {
    if (timer) return stop();
    if (state.i >= D.dates.length - 1) setIndex(0);
    $("play").textContent = "Pause";
    timer = setInterval(() => {
      if (state.i >= D.dates.length - 1) return stop();
      setIndex(state.i + 1);
    }, 320);
  };

  // Scrub the overview by click or drag.
  const ov = $("overview");
  const pick = (e) => {
    const box = ov.getBoundingClientRect();
    setIndex(Math.floor(((e.clientX - box.left) / box.width) * D.dates.length));
  };
  ov.addEventListener("pointerdown", (e) => { stop(); ov.setPointerCapture(e.pointerId); pick(e); });
  ov.addEventListener("pointermove", (e) => { if (ov.hasPointerCapture(e.pointerId)) pick(e); });

  // Tooltip
  const tip = $("tip");
  document.addEventListener("pointermove", (e) => {
    const el = e.target.closest("[data-hint]");
    if (!el) { tip.style.display = "none"; return; }
    let html;
    if (el.classList.contains("col")) {
      const i = +el.dataset.hint;
      const v = ov._sums[i];
      const t = total(v);
      html = `<div class="t">${day(i)}</div>` +
        ORDER.map((k) => `${names()[k]}: ${num(v[k])} (${pct(v[k], t)})`).join("<br>");
    } else {
      const [id, k] = el.dataset.hint.split("|");
      const c = D.committees.find((x) => x.id === id);
      const v = series(c)[state.i];
      html = `<div class="t">${c.id} ${c.name}</div>${names()[k]}: ${num(v[k])} of ${num(total(v))} ` +
        `${unit()} (${pct(v[k], total(v))})<br>on ${day(state.i)}`;
    }
    tip.innerHTML = html;
    tip.style.display = "block";
    const x = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8);
    tip.style.left = x + "px";
    tip.style.top = e.clientY + 14 + "px";
  });

  full();
})();
