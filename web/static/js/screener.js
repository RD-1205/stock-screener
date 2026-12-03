/* ==========================================================================
   Simple screener: filter chips with presets, live results, URL state.

   No framework. The chips are a friendlier face on the same text query the
   Advanced box edits: compile() turns chip ranges into "pe >= 0 and pe <= 25"
   and that string is the only filter that reaches the server (as `q`), so
   screener.screen.compile_query() stays the single source of truth and every
   screen is still an ordinary, shareable /screener?q=... URL.

   A query the chips can't represent (anything with `or`, `!=` or `=`, or a
   field with no chip) puts the page in "raw" mode: the text is used as-is
   and the chips step aside until "Back to filters".
   ========================================================================== */
(function () {
  "use strict";

  var cfgEl = document.getElementById("chip-config");
  var form = document.getElementById("screen-form");
  if (!cfgEl || !form) return;                       // only on /screener
  var CFG = JSON.parse(cfgEl.textContent);

  var $ = function (id) { return document.getElementById(id); };
  var chipsEl = $("metric-chips"), pop = $("chip-popover"), moreMenu = $("more-menu");
  var qHidden = $("q"), qText = $("q-text"), rawNote = $("raw-note");

  var SUFFIX = { k: 1e3, m: 1e6, b: 1e9, t: 1e12, cr: 1e7 };
  var state = {
    ranges: {},                       // metric -> [min|null, max|null]
    shown: CFG.chips.slice(),         // chips on the bar, in order
    raw: null,                        // text query the chips can't show
    index: $("f-index").value,
    sector: $("f-sector") ? $("f-sector").value : "",
    order: $("f-order").value, dir: $("f-dir").value,
    view: $("f-view").value, limit: $("f-limit").value,
    asOf: $("as_of") ? $("as_of").value : ""
  };

  // ------------------------------------------------------------ numbers

  function parseNum(text) {
    var m = String(text).trim().toLowerCase().replace(/[$,%\s]/g, "")
      .match(/^(-?\d+(?:\.\d+)?)(k|m|b|t|cr)?$/);
    if (!m) return null;
    return parseFloat(m[1]) * (m[2] ? SUFFIX[m[2]] : 1);
  }

  // Compact form for the query string: 2000000000 -> "2b".
  function qNum(v) {
    var a = Math.abs(v);
    var units = [[1e12, "t"], [1e9, "b"], [1e6, "m"]];
    for (var i = 0; i < units.length; i++) {
      if (a >= units[i][0]) return +(v / units[i][0]).toFixed(3) + units[i][1];
    }
    return String(+v.toFixed(4));
  }

  function show(metric, v) {
    var fmt = (CFG.metrics[metric] || {}).format;
    if (fmt === "money") {
      var a = Math.abs(v), units = [[1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "K"]];
      for (var i = 0; i < units.length; i++) {
        if (a >= units[i][0]) return "$" + +(v / units[i][0]).toFixed(2) + units[i][1];
      }
      return "$" + v;
    }
    if (fmt === "pct") return +v.toFixed(2) + "%";
    return String(+v.toFixed(2));
  }

  // ------------------------------------------------------------ query <-> chips

  function compile() {
    if (state.raw !== null) return state.raw;
    var parts = [];
    Object.keys(state.ranges).sort().forEach(function (m) {
      var r = state.ranges[m];
      if (r[0] !== null) parts.push(m + " >= " + qNum(r[0]));
      if (r[1] !== null) parts.push(m + " <= " + qNum(r[1]));
    });
    return parts.join(" and ");
  }

  // "roe >= 15 and pe <= 25" -> ranges, or null if the chips can't express it.
  function parse(q) {
    var ranges = {};
    q = (q || "").trim();
    if (!q) return ranges;
    if (/\sor\s/i.test(q)) return null;
    var terms = q.split(/\s+and\s+/i);
    for (var i = 0; i < terms.length; i++) {
      var m = terms[i].trim().match(/^([a-z_]+)\s*(>=|<=|>|<)\s*(-?[\d.]+\s*(?:k|m|b|t|cr)?)$/i);
      if (!m || !CFG.metrics[m[1].toLowerCase()]) return null;
      var key = m[1].toLowerCase(), v = parseNum(m[3]);
      if (v === null) return null;
      var r = ranges[key] || [null, null];
      if (m[2][0] === ">") r[0] = v; else r[1] = v;
      ranges[key] = r;
    }
    return ranges;
  }

  function setQuery(q) {
    var ranges = parse(q);
    if (ranges === null) {
      state.raw = q; state.ranges = {};
    } else {
      state.raw = null; state.ranges = ranges;
      Object.keys(ranges).forEach(function (k) {
        if (state.shown.indexOf(k) < 0) state.shown.push(k);
      });
    }
  }

  // ------------------------------------------------------------ chips

  function presetFor(metric, r) {
    var ps = (CFG.metrics[metric] || {}).presets || [];
    for (var i = 0; i < ps.length; i++) {
      if (ps[i][1] === r[0] && ps[i][2] === r[1]) return ps[i][0];
    }
    return null;
  }

  function chipValue(metric) {
    var r = state.ranges[metric];
    if (!r) return "Any";
    var named = presetFor(metric, r);
    if (named) return named;
    if (r[0] !== null && r[1] !== null) return show(metric, r[0]) + " – " + show(metric, r[1]);
    if (r[0] !== null) return "≥ " + show(metric, r[0]);
    return "≤ " + show(metric, r[1]);
  }

  function renderChips() {
    chipsEl.innerHTML = "";
    state.shown.forEach(function (m) {
      var meta = CFG.metrics[m];
      if (!meta) return;
      var b = document.createElement("button");
      b.type = "button";
      b.className = "chip metric-chip" + (state.ranges[m] ? " is-set" : "");
      b.dataset.metric = m;
      b.setAttribute("aria-haspopup", "dialog");
      b.innerHTML = '<span class="mc-label"></span> <span class="mc-value"></span>';
      b.querySelector(".mc-label").textContent = meta.label.replace(/ %.*$| \(.*\)$/, "") + ":";
      b.querySelector(".mc-value").textContent = chipValue(m);
      chipsEl.appendChild(b);
    });
    var raw = state.raw !== null;
    form.classList.toggle("is-raw", raw);
    rawNote.hidden = !raw;
  }

  function renderMore() {
    moreMenu.innerHTML = "";
    CFG.groups.forEach(function (g) {
      var box = document.createElement("div");
      box.className = "dropdown-group";
      box.innerHTML = "<h4></h4>";
      box.querySelector("h4").textContent = g[0];
      g[1].forEach(function (m) {
        if (!CFG.metrics[m]) return;
        var b = document.createElement("button");
        b.type = "button";
        b.className = "dropdown-item" + (state.shown.indexOf(m) >= 0 ? " is-on" : "");
        b.dataset.add = m;
        b.textContent = CFG.metrics[m].label;
        box.appendChild(b);
      });
      moreMenu.appendChild(box);
    });
  }

  // ------------------------------------------------------------ popover

  var openMetric = null;

  function openPopover(chip) {
    var m = chip.dataset.metric, meta = CFG.metrics[m], r = state.ranges[m] || [null, null];
    openMetric = m;
    var html = '<div class="pop-head"><strong></strong><button type="button" class="linklike" data-pop="remove">Remove</button></div>';
    if (meta.presets.length) {
      html += '<div class="pop-presets">';
      meta.presets.forEach(function (p, i) {
        var on = p[1] === r[0] && p[2] === r[1];
        html += '<button type="button" class="pop-preset' + (on ? " is-on" : "") + '" data-preset="' + i + '"></button>';
      });
      html += "</div>";
    }
    var ph = meta.range || [null, null];
    html += '<div class="pop-custom"><label>Min<input type="text" inputmode="decimal" data-pop="min"></label>' +
            '<span>–</span><label>Max<input type="text" inputmode="decimal" data-pop="max"></label></div>' +
            '<div class="pop-foot"><span class="dim pop-hint"></span>' +
            '<button type="button" data-pop="clear" class="btn btn-secondary">Any</button>' +
            '<button type="button" data-pop="apply">Apply</button></div>';
    pop.innerHTML = html;
    pop.querySelector("strong").textContent = meta.label;
    pop.querySelectorAll("[data-preset]").forEach(function (b) {
      b.textContent = meta.presets[+b.dataset.preset][0];
    });
    var mn = pop.querySelector('[data-pop="min"]'), mx = pop.querySelector('[data-pop="max"]');
    mn.value = r[0] !== null ? qNum(r[0]) : "";
    mx.value = r[1] !== null ? qNum(r[1]) : "";
    if (ph[0] !== null && ph[0] !== undefined) mn.placeholder = show(m, ph[0]);
    if (ph[1] !== null && ph[1] !== undefined) mx.placeholder = show(m, ph[1]);
    pop.querySelector(".pop-hint").textContent =
      meta.format === "money" ? "e.g. 500m, 2b" : (meta.format === "pct" ? "in %" : "");
    pop.hidden = false;
    var rc = chip.getBoundingClientRect();
    var left = Math.min(rc.left + window.scrollX, window.scrollX + document.documentElement.clientWidth - pop.offsetWidth - 12);
    pop.style.left = Math.max(8, left) + "px";
    pop.style.top = (rc.bottom + window.scrollY + 6) + "px";
    chip.setAttribute("aria-expanded", "true");
    (meta.presets.length ? pop.querySelector(".pop-preset") : mn).focus();
  }

  function closePopover() {
    pop.hidden = true;
    openMetric = null;
    chipsEl.querySelectorAll("[aria-expanded]").forEach(function (c) { c.removeAttribute("aria-expanded"); });
  }

  function clearStart() {
    document.querySelectorAll("[data-start].is-active").forEach(function (x) { x.classList.remove("is-active"); });
  }

  function setRange(m, r) {
    if (!r || (r[0] === null && r[1] === null)) delete state.ranges[m];
    else state.ranges[m] = r;
    state.raw = null;
    clearStart();
    closePopover(); renderChips(); run();
  }

  pop.addEventListener("click", function (ev) {
    var b = ev.target.closest("button");
    if (!b || !openMetric) return;
    var m = openMetric, meta = CFG.metrics[m];
    if (b.dataset.preset !== undefined) {
      var p = meta.presets[+b.dataset.preset];
      return setRange(m, [p[1], p[2]]);
    }
    var act = b.dataset.pop;
    if (act === "clear") return setRange(m, null);
    if (act === "remove") {
      state.shown = state.shown.filter(function (x) { return x !== m; });
      return setRange(m, null);
    }
    if (act === "apply") {
      var lo = pop.querySelector('[data-pop="min"]').value, hi = pop.querySelector('[data-pop="max"]').value;
      var r = [lo.trim() ? parseNum(lo) : null, hi.trim() ? parseNum(hi) : null];
      if ((lo.trim() && r[0] === null) || (hi.trim() && r[1] === null)) {
        pop.querySelector(".pop-hint").textContent = "Numbers only, e.g. 15 or 2b";
        return;
      }
      setRange(m, r);
    }
  });
  pop.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter" && ev.target.matches("input")) {
      ev.preventDefault();
      pop.querySelector('[data-pop="apply"]').click();
    }
    if (ev.key === "Escape") closePopover();
  });

  // ------------------------------------------------------------ running

  function params(forCsv) {
    var p = new URLSearchParams();
    var q = compile();
    if (q) p.set("q", q);
    if (state.index) p.set("index", state.index);
    if (state.sector) p.set("sector", state.sector);
    if (state.asOf) p.set("as_of", state.asOf);
    if (state.order !== "market_cap" || forCsv) p.set("order", state.order);
    if (state.dir !== "desc" || forCsv) p.set("dir", state.dir);
    if (state.view !== "overview" || forCsv) p.set("view", state.view);
    if (forCsv) p.set("limit", "2000");
    return p;
  }

  var timer = null;
  function run() {
    var q = compile();
    qHidden.value = q;
    if (document.activeElement !== qText) qText.value = q;
    clearTimeout(timer);
    timer = setTimeout(function () {
      var p = params(false);
      history.replaceState(null, "", "/screener" + (p.toString() ? "?" + p : ""));
      p.set("order", state.order); p.set("dir", state.dir);
      p.set("view", state.view); p.set("limit", state.limit);
      if (window.htmx) {
        htmx.ajax("GET", "/results?" + p, { target: "#results", swap: "innerHTML" });
      }
    }, 150);
  }

  // ------------------------------------------------------------ wiring

  chipsEl.addEventListener("click", function (ev) {
    var chip = ev.target.closest(".metric-chip");
    if (!chip) return;
    if (openMetric === chip.dataset.metric) return closePopover();
    openPopover(chip);
  });

  $("more-filters").addEventListener("click", function (ev) {
    ev.stopPropagation();
    renderMore();
    moreMenu.hidden = !moreMenu.hidden;
    this.setAttribute("aria-expanded", String(!moreMenu.hidden));
  });
  moreMenu.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-add]");
    if (!b) return;
    var m = b.dataset.add;
    if (state.shown.indexOf(m) < 0) state.shown.push(m);
    moreMenu.hidden = true;
    renderChips();
    var chip = chipsEl.querySelector('[data-metric="' + m + '"]');
    if (chip) openPopover(chip);
  });

  document.addEventListener("click", function (ev) {
    if (!pop.hidden && !pop.contains(ev.target) && !ev.target.closest(".metric-chip")) closePopover();
    if (!moreMenu.hidden && !ev.target.closest(".more-wrap")) moreMenu.hidden = true;
    // Whole results row opens the company, not just the ticker link.
    var row = ev.target.closest("tr.row-link");
    if (row && !ev.target.closest("a")) window.location = row.dataset.href;
    // Sort / view clicks inside the swapped-in results: htmx fetches them;
    // remember them so the next filter change keeps them, and so the URL does.
    var s = ev.target.closest("[data-sort]");
    if (s) { state.order = s.dataset.sort; state.dir = s.dataset.dir; syncUrl(); }
    var v = ev.target.closest("[data-view]");
    if (v) { state.view = v.dataset.view; syncUrl(); }
  });

  function syncUrl() {
    var p = params(false);
    history.replaceState(null, "", "/screener" + (p.toString() ? "?" + p : ""));
  }

  $("f-index").addEventListener("change", function () { state.index = this.value; run(); });
  if ($("f-sector")) $("f-sector").addEventListener("change", function () { state.sector = this.value; run(); });
  if ($("as_of")) $("as_of").addEventListener("change", function () { state.asOf = this.value; run(); });

  $("reset-filters").addEventListener("click", function () {
    state.ranges = {}; state.raw = null; state.shown = CFG.chips.slice();
    state.index = ""; state.sector = "";
    $("f-index").value = ""; if ($("f-sector")) $("f-sector").value = "";
    clearStart(); closePopover(); renderChips(); run();
  });

  document.querySelectorAll("[data-start]").forEach(function (b) {
    b.addEventListener("click", function () {
      state.shown = CFG.chips.slice();
      setQuery(b.dataset.start);
      document.querySelectorAll("[data-start]").forEach(function (x) { x.classList.toggle("is-active", x === b); });
      closePopover(); renderChips(); run();
    });
  });

  $("apply-text").addEventListener("click", function () {
    setQuery(qText.value);
    clearStart();
    renderChips(); run();
  });
  qText.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") { ev.preventDefault(); $("apply-text").click(); }
  });
  $("back-to-filters").addEventListener("click", function () {
    state.raw = null; state.ranges = {}; clearStart(); renderChips(); run();
  });

  $("export-csv").addEventListener("click", function () {
    window.location = "/results.csv?" + params(true);
  });
  $("copy-link").addEventListener("click", function () {
    var btn = this, url = window.location.origin + "/screener?" + params(false);
    (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject())
      .then(function () { btn.textContent = "Copied"; },
            function () { window.prompt("Copy this link:", url); })
      .then(function () { setTimeout(function () { btn.textContent = "Copy link"; }, 1500); });
  });

  // Initial state comes from the URL the server already rendered results for.
  setQuery(qHidden.value);
  renderChips();
})();
