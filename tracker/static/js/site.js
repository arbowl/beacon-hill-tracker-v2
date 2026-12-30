(function () {
  "use strict";
  var charts = [];

  document.addEventListener("click", function (event) {
    var btn = event.target.closest("[data-copy]");
    if (!btn) return;
    var target = document.getElementById(btn.getAttribute("data-copy"));
    if (!target || !navigator.clipboard) return;
    navigator.clipboard.writeText(target.textContent.trim()).then(function () {
      var original = btn.textContent;
      btn.textContent = "Copied";
      setTimeout(function () { btn.textContent = original; }, 1500);
    });
  });

  function initCharts() {
    charts.forEach(function (c) { c.destroy(); });
    charts = [];
    var holder = document.getElementById("charts");
    if (!holder || !holder.dataset.charts || !window.Chart) return;
    var data = JSON.parse(holder.dataset.charts);
    var css = getComputedStyle(document.documentElement);
    var token = function (name) { return css.getPropertyValue(name).trim(); };
    var fmt = function (n) { return n.toLocaleString("en-US"); };

    Chart.defaults.font.family = token("--font-ui");
    Chart.defaults.font.size = 12;
    Chart.defaults.color = token("--c-muted");
    var tooltip = {
      backgroundColor: token("--c-text"), titleColor: token("--c-bg"), bodyColor: token("--c-bg"),
      padding: 10, cornerRadius: 4, displayColors: true, boxPadding: 4,
      titleFont: { family: token("--font-serif"), weight: "700" },
      bodyFont: { family: token("--font-ui") }
    };

    var b = data.breakdown;
    var total = b.values.reduce(function (a, v) { return a + v; }, 0);
    charts.push(new Chart(document.getElementById("pie"), {
      type: "pie",
      data: {
        labels: b.labels,
        datasets: [{
          data: b.values,
          backgroundColor: [token("--c-compliant"), token("--c-provisional"), token("--c-noncompliant")],
          borderColor: token("--c-surface"), borderWidth: 2, hoverOffset: 6
        }]
      },
      options: {
        maintainAspectRatio: false, layout: { padding: 8 },
        onClick: function (_event, elements) {
          if (!elements.length) return;
          var radio = document.querySelector('input[name="status"][value="' + b.filters[elements[0].index] + '"]');
          if (radio) { radio.checked = true; radio.dispatchEvent(new Event("change", { bubbles: true })); }
        },
        onHover: function (event, elements) {
          event.native.target.style.cursor = elements.length ? "pointer" : "default";
        },
        plugins: {
          legend: { display: false },
          tooltip: Object.assign({}, tooltip, {
            callbacks: {
              label: function (ctx) {
                return " " + fmt(ctx.parsed) + " bill segments (" + (100 * ctx.parsed / total).toFixed(1) + "%)";
              }
            }
          })
        }
      }
    }));

    var f = data.funnel;
    var barLabels = {
      id: "barLabels",
      afterDatasetsDraw: function (chart) {
        var ctx = chart.ctx;
        var meta = chart.getDatasetMeta(0);
        ctx.save();
        ctx.font = "600 12px " + token("--font-ui");
        ctx.textBaseline = "middle";
        meta.data.forEach(function (bar, i) {
          var text = fmt(f.values[i]);
          var width = ctx.measureText(text).width;
          var left = Math.min(bar.x, bar.base);
          var span = Math.abs(bar.x - bar.base);
          if (width + 16 <= span) {
            ctx.fillStyle = token("--c-surface");
            ctx.textAlign = "center";
            ctx.fillText(text, left + span / 2, bar.y);
          } else {
            ctx.fillStyle = token("--c-text");
            ctx.textAlign = "left";
            ctx.fillText(text, left + span + 6, bar.y);
          }
        });
        ctx.restore();
      }
    };
    var last = f.values.length - 1;
    var widest = Math.max(f.values[0], 1);
    charts.push(new Chart(document.getElementById("funnel"), {
      type: "bar",
      data: {
        labels: f.labels,
        datasets: [{
          data: f.values.map(function (v) { return [-v / 2, v / 2]; }),
          backgroundColor: f.values.map(function (_, i) { return i === last ? token("--c-compliant") : token("--c-accent-soft"); }),
          borderRadius: 4, borderSkipped: false, maxBarThickness: 24, categoryPercentage: 0.9, barPercentage: 0.9
        }]
      },
      options: {
        indexAxis: "y", maintainAspectRatio: false,
        scales: {
          x: { display: false, min: -widest / 2, max: widest / 2 },
          y: { grid: { display: false }, border: { display: false }, ticks: { color: token("--c-text"), font: { size: 12 } } }
        },
        plugins: {
          legend: { display: false },
          tooltip: Object.assign({}, tooltip, {
            displayColors: false,
            callbacks: {
              label: function (ctx) {
                var i = ctx.dataIndex;
                var line = fmt(f.values[i]) + " bill segments";
                if (i > 0 && f.values[i - 1]) line += ", -" + (100 * (1 - f.values[i] / f.values[i - 1])).toFixed(1) + "% from previous stage";
                return line;
              }
            }
          })
        }
      },
      plugins: [barLabels]
    }));
  }

  function initToc() {
    var links = Array.prototype.slice.call(document.querySelectorAll(".toc a[href^='#']"));
    var targets = links.map(function (a) { return document.getElementById(a.getAttribute("href").slice(1)); });
    if (!links.length) return;
    var pending = false;
    function update() {
      pending = false;
      var active = 0;
      var atBottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
      targets.forEach(function (t, i) { if (t && t.getBoundingClientRect().top <= 120) active = i; });
      if (atBottom) active = links.length - 1;
      links.forEach(function (a, i) {
        if (i === active) a.setAttribute("aria-current", "location"); else a.removeAttribute("aria-current");
      });
    }
    window.addEventListener("scroll", function () {
      if (!pending) { pending = true; requestAnimationFrame(update); }
    }, { passive: true });
    update();
  }

  function initEmbedBuilder() {
    var form = document.querySelector("form[data-embed-builder]");
    if (!form) return;
    function sync() {
      var checked = form.querySelector('input[name="kind"]:checked');
      var kind = checked ? checked.value : null;
      form.querySelectorAll(".field[data-kind]").forEach(function (field) {
        var off = field.getAttribute("data-kind") !== kind;
        field.hidden = off;
        field.querySelectorAll("input, select").forEach(function (el) { el.disabled = off; });
      });
    }
    form.addEventListener("change", function (event) {
      if (event.target.name === "kind") sync();
    });
    sync();
  }

  // Suggestions under the header's search box. The handlers are on the document because htmx
  // replaces the header when it restores a page from history.
  var MIN_CHARS = 2;
  function searchBox() { return document.getElementById("site-search"); }
  function suggestions() { return document.getElementById("site-suggest"); }

  function highlight(option) {
    Array.prototype.forEach.call(suggestions().children, function (o) {
      o.setAttribute("aria-selected", String(o === option));
    });
    if (option) searchBox().setAttribute("aria-activedescendant", option.id);
    else searchBox().removeAttribute("aria-activedescendant");
  }

  function showSuggestions(open) {
    if (!searchBox()) return;
    suggestions().hidden = !open;
    searchBox().setAttribute("aria-expanded", String(open));
    highlight(null);
  }

  function tooShort() { return searchBox().value.trim().length < MIN_CHARS; }

  document.addEventListener("input", function (event) {
    if (event.target === searchBox() && tooShort()) {
      htmx.trigger(searchBox(), "htmx:abort");
      showSuggestions(false);
    }
  });
  document.addEventListener("htmx:beforeRequest", function (event) {
    if (event.target === searchBox() && tooShort()) event.preventDefault();
  });
  document.addEventListener("htmx:afterSwap", function (event) {
    if (event.target !== suggestions()) return;
    showSuggestions(suggestions().children.length > 0 && document.activeElement === searchBox());
  });

  document.addEventListener("keydown", function (event) {
    if (event.target !== searchBox() || event.isComposing) return;
    var list = suggestions();
    var options = Array.prototype.slice.call(list.children);
    var at = options.findIndex(function (o) { return o.getAttribute("aria-selected") === "true"; });
    if (event.key === "Escape" && !list.hidden) {
      // Without this, Escape also clears the box.
      event.preventDefault();
      showSuggestions(false);
    } else if (event.key === "Enter" && at >= 0) {
      event.preventDefault();
      window.location.href = options[at].href;
    } else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && options.length && !tooShort()) {
      event.preventDefault();
      if (list.hidden) showSuggestions(true);
      // One stop past either end is the box itself, with nothing highlighted.
      var stops = options.length + 1;
      var next = (at + 1 + (event.key === "ArrowDown" ? 1 : stops - 1)) % stops;
      highlight(next ? options[next - 1] : null);
    }
  });
  // Keeps focus in the box, so that pressing a suggestion does not close the list before the click.
  document.addEventListener("mousedown", function (event) {
    if (suggestions() && suggestions().contains(event.target)) event.preventDefault();
  });
  document.addEventListener("focusout", function (event) {
    if (event.target === searchBox()) showSuggestions(false);
  });
  window.addEventListener("pagehide", function () { showSuggestions(false); });

  document.addEventListener("DOMContentLoaded", initEmbedBuilder);
  document.addEventListener("DOMContentLoaded", initCharts);
  document.addEventListener("DOMContentLoaded", initToc);
  document.addEventListener("htmx:load", function (event) {
    if (event.detail.elt.id === "charts") initCharts();
  });
})();
