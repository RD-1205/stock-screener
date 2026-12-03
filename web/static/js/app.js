/* ==========================================================================
   Site chrome: theme, density, motion. No framework.

   The no-flash init lives inline in base.html <head> and runs BEFORE first
   paint. This file only handles the toggles afterwards, so it can load
   deferred without causing a flash of the wrong theme.
   ========================================================================== */
(function () {
  "use strict";

  var KEYS = { theme: "ui.theme", density: "ui.density", motion: "ui.motion" };
  var root = document.documentElement;

  function store(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* private mode */ }
  }

  function setPref(attr, key, value) {
    root.setAttribute(attr, value);
    store(key, value);
  }

  // ---- theme ------------------------------------------------------------
  function currentTheme() {
    return root.getAttribute("data-theme") ||
      (window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  }

  function toggleTheme() {
    var next = currentTheme() === "dark" ? "light" : "dark";
    setPref("data-theme", KEYS.theme, next);
    document.querySelectorAll("[data-theme-toggle]").forEach(function (btn) {
      btn.setAttribute("aria-label", "Switch to " + (next === "dark" ? "light" : "dark") + " theme");
      var icon = btn.querySelector("[data-theme-icon]");
      if (icon) icon.textContent = next === "dark" ? "☾" : "☀";
    });
    // Chart island (and anything else that painted from CSS vars once) can
    // recolor without a full reload.
    window.dispatchEvent(new CustomEvent("ui:theme", { detail: { theme: next } }));
  }

  document.addEventListener("click", function (e) {
    var t = e.target.closest("[data-theme-toggle]");
    if (t) { e.preventDefault(); toggleTheme(); return; }

    var d = e.target.closest("[data-set-density]");
    if (d) { e.preventDefault(); setPref("data-density", KEYS.density, d.dataset.setDensity); return; }

    var m = e.target.closest("[data-set-motion]");
    if (m) { e.preventDefault(); setPref("data-motion", KEYS.motion, m.dataset.setMotion); }
  });

  // ---- mood gauge: hover/tap/focus a colour to see what it means --------
  (function () {
    var caption = document.getElementById("mood-zone-caption");
    if (!caption) return;
    var arcs = document.querySelectorAll(".mood-arc");
    var defaultLabel = caption.dataset.defaultLabel;
    var defaultDesc = caption.dataset.defaultDesc;

    function setCaption(label, desc) {
      caption.textContent = "";
      var strong = document.createElement("strong");
      strong.textContent = label;
      caption.append(strong, " — " + desc);
    }

    function show(arc) {
      arcs.forEach(function (a) { a.classList.toggle("is-active", a === arc); });
      setCaption(arc.dataset.zoneLabel, arc.dataset.zoneDesc);
    }

    function reset() {
      arcs.forEach(function (a) { a.classList.remove("is-active"); });
      setCaption(defaultLabel, defaultDesc);
    }

    arcs.forEach(function (arc) {
      arc.addEventListener("mouseenter", function () { show(arc); });
      arc.addEventListener("focus", function () { show(arc); });
      arc.addEventListener("mouseleave", reset);
      arc.addEventListener("blur", reset);
      // Tap-to-pin on touch: a second tap on the same zone (or elsewhere)
      // returns to today's actual reading rather than staying stuck.
      arc.addEventListener("click", function (e) {
        e.preventDefault();
        if (arc.classList.contains("is-active")) reset(); else show(arc);
      });
    });
  })();

  // ---- bar charts: hover/tap/focus a bar for the exact figure -----------
  // Every value already renders as a real label with zero JS (bar_chart()
  // in web/app.py bakes it into the SVG), so this only adds the second
  // layer: click/tap/keyboard-focus a bar to show the EXACT underlying
  // number (no B/M/K rounding) in the caption paragraph that follows the
  // chart in its own panel. Same interaction shape as the mood gauge above
  // on purpose -- one habit, every chart on the site. Works for any future
  // bar_chart() output automatically; nothing here is specific to revenue.
  document.querySelectorAll(".chart").forEach(function (svg) {
    var panel = svg.closest(".panel") || svg.parentElement;
    var caption = panel && panel.querySelector("[data-chart-caption]");
    if (!caption) return;
    var bars = svg.querySelectorAll(".chart-bar");
    if (!bars.length) return;
    var defaultText = caption.textContent.trim();

    function show(bar) {
      bars.forEach(function (b) { b.classList.toggle("is-active", b === bar); });
      caption.textContent = "";
      var strong = document.createElement("strong");
      strong.textContent = bar.dataset.label + " (" + bar.dataset.value + ")";
      caption.append(strong, ": " + bar.dataset.exact + " exact");
    }

    function reset() {
      bars.forEach(function (b) { b.classList.remove("is-active"); });
      caption.textContent = defaultText;
    }

    bars.forEach(function (bar) {
      bar.addEventListener("mouseenter", function () { show(bar); });
      bar.addEventListener("focus", function () { show(bar); });
      bar.addEventListener("mouseleave", reset);
      bar.addEventListener("blur", reset);
      bar.addEventListener("click", function () {
        if (bar.classList.contains("is-active")) reset(); else show(bar);
      });
    });
  });

  // ---- search palette placeholder --------------------------------------
  // Wired properly in build step 2 (R2). For now Cmd/Ctrl-K focuses the hero
  // search if it's on the page, otherwise navigates to /search. Shipping the
  // shortcut early means the muscle memory is right from day one.
  document.addEventListener("keydown", function (e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      var field = document.querySelector("[data-search-input]");
      if (field) { field.focus(); field.select(); }
      else { window.location.href = "/search"; }
    }
  });

  // ---- browse filters panel ---------------------------------------------
  // Links always exist in the markup (crawlers see every filter regardless
  // of panel state) -- this only toggles visibility, never builds the DOM.
  document.addEventListener("click", function (e) {
    var t = e.target.closest("[data-filters-toggle]");
    if (!t) return;
    e.preventDefault();
    var panel = document.getElementById(t.getAttribute("aria-controls"));
    if (!panel) return;
    panel.hidden = !panel.hidden;
    t.setAttribute("aria-expanded", panel.hidden ? "false" : "true");
  });

  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-search-trigger]")) {
      e.preventDefault();
      var field = document.querySelector("[data-search-input]");
      if (field) { field.focus(); field.select(); }
      else { window.location.href = "/search"; }
    }
  });
})();

// Section nav scroll-spy: pins the page's section bar, marks the section in
// view, shows "n / total" and a progress line. Pages with fewer than three
// sections are left alone.
(function () {
  var nav = document.querySelector(".subnav:not([data-page-tabs])");
  if (!nav) return;
  var links = Array.prototype.slice.call(nav.querySelectorAll('a[href^="#"]'));
  var items = links.map(function (a) {
    return { a: a, el: document.getElementById(a.getAttribute("href").slice(1)) };
  }).filter(function (x) { return x.el; });
  if (items.length < 3) return;

  var wrap = document.createElement("div");
  wrap.className = "subnav-links";
  links.forEach(function (a) { wrap.appendChild(a); });
  var count = document.createElement("span");
  count.className = "subnav-count mono";
  count.setAttribute("aria-live", "polite");
  var bar = document.createElement("span");
  bar.className = "subnav-progress";
  nav.appendChild(wrap);
  nav.appendChild(count);
  nav.appendChild(bar);
  nav.classList.add("subnav-spy");

  var current = -1, queued = false;
  function update() {
    queued = false;
    var line = nav.getBoundingClientRect().bottom + 24;
    var cur = 0;
    for (var i = 0; i < items.length; i++) {
      if (items[i].el.getBoundingClientRect().top <= line) cur = i;
    }
    var doc = document.documentElement;
    var max = doc.scrollHeight - window.innerHeight;
    if (max > 0 && window.scrollY >= max - 4) cur = items.length - 1;
    bar.style.transform = "scaleX(" + (max > 0 ? Math.min(1, window.scrollY / max) : 0) + ")";
    if (cur === current) return;
    current = cur;
    items.forEach(function (it, i) {
      it.a.classList.toggle("is-active", i === cur);
      if (i === cur) it.a.setAttribute("aria-current", "location");
      else it.a.removeAttribute("aria-current");
    });
    count.innerHTML = "<strong>" + (cur + 1) + "</strong> / " + items.length;
    // Keep the active link visible in the bar without moving the page.
    var a = items[cur].a;
    var left = a.offsetLeft - wrap.offsetLeft, right = left + a.offsetWidth;
    if (left < wrap.scrollLeft) wrap.scrollLeft = left - 16;
    else if (right > wrap.scrollLeft + wrap.clientWidth) wrap.scrollLeft = right - wrap.clientWidth + 16;
  }
  function queue() { if (!queued) { queued = true; window.requestAnimationFrame(update); } }
  window.addEventListener("scroll", queue, { passive: true });
  window.addEventListener("resize", queue);
  document.body.addEventListener("htmx:afterSwap", queue);   // lazy sections change heights
  update();
})();

// Behaviour that used to live in inline on…= attributes. Kept here so the
// Content-Security-Policy can forbid inline script entirely.
(function () {
  // <img data-fallback>: drop a picture that fails to load, so the letter or
  // logo underneath shows; data-fallback="parent" drops its wrapper too.
  function dropBroken(img) {
    var target = img.getAttribute("data-fallback") === "parent" ? img.parentNode : img;
    if (target && target.parentNode) target.parentNode.removeChild(target);
  }
  document.addEventListener("error", function (e) {
    var t = e.target;
    if (t && t.tagName === "IMG" && t.hasAttribute("data-fallback")) dropBroken(t);
  }, true);
  // Images that already failed before this script ran (it loads deferred).
  function sweep(root) {
    (root || document).querySelectorAll("img[data-fallback]").forEach(function (img) {
      if (img.complete && img.naturalWidth === 0 && img.getAttribute("src")) dropBroken(img);
    });
  }
  sweep();
  document.addEventListener("htmx:afterSwap", function (e) { sweep(e.target); });

  // Financials: one table, tabs pick which rows show (Key stats, Income,
  // Balance sheet, Cash flow, Ratios). The choice sits on #financials, which
  // the Annual/Quarterly swap leaves alone, so it carries across that switch.
  function syncFinTabs(scope) {
    (scope || document).querySelectorAll(".fin-tabs").forEach(function (bar) {
      var host = bar.closest("[data-fin-show]");
      if (!host) return;
      var want = host.getAttribute("data-fin-show");
      var tabs = bar.querySelectorAll("[data-fin-tab]");
      var has = Array.prototype.some.call(tabs, function (t) { return t.getAttribute("data-fin-tab") === want; });
      if (!has && tabs.length) { want = tabs[0].getAttribute("data-fin-tab"); host.setAttribute("data-fin-show", want); }
      tabs.forEach(function (t) {
        t.setAttribute("aria-selected", t.getAttribute("data-fin-tab") === want ? "true" : "false");
      });
    });
  }
  syncFinTabs();
  document.addEventListener("htmx:afterSwap", function (e) { syncFinTabs(e.target); });
  document.addEventListener("click", function (e) {
    var t = e.target.closest && e.target.closest(".fin-tabs [data-fin-tab]");
    if (!t) return;
    var host = t.closest("[data-fin-show]");
    if (!host) return;
    host.setAttribute("data-fin-show", t.getAttribute("data-fin-tab"));
    syncFinTabs(host);
  });
  document.addEventListener("keydown", function (e) {
    var t = e.target.closest && e.target.closest(".fin-tabs [data-fin-tab]");
    if (!t || (e.key !== "ArrowRight" && e.key !== "ArrowLeft")) return;
    var tabs = Array.prototype.slice.call(t.parentNode.querySelectorAll("[data-fin-tab]"));
    var next = tabs[(tabs.indexOf(t) + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    next.focus();
    next.click();
    e.preventDefault();
  });

  // Financial tables: show/hide % change, newest or oldest period first.
  // Stored per browser in localStorage (fin.growth, fin.order); base.html
  // applies them to <html> before first paint. Tables render newest-first;
  // "oldest" reverses every column after the metric names and scrolls each
  // table to its right end, so the latest figures are still in view.
  var root = document.documentElement;
  function save(key, val) { try { localStorage.setItem(key, val); } catch (e) { /* private mode */ } }
  function finOrder() { return root.getAttribute("data-fin-order") === "oldest" ? "oldest" : "newest"; }
  function orderTables(scope) {
    var want = finOrder();
    (scope || document).querySelectorAll(".fin-table").forEach(function (t) {
      var have = t.getAttribute("data-order") || "newest";
      if (have !== want) {
        t.querySelectorAll("tr").forEach(function (tr) {
          var cells = Array.prototype.slice.call(tr.children, 1).reverse();
          cells.forEach(function (c) { tr.appendChild(c); });
        });
        t.setAttribute("data-order", want);
      }
      var box = t.closest(".table-scroll");
      if (box) box.scrollLeft = want === "oldest" ? box.scrollWidth : 0;
    });
  }
  function syncFinControls() {
    var growthOn = root.getAttribute("data-fin-growth") !== "off";
    document.querySelectorAll("[data-fin-growth-toggle]").forEach(function (b) {
      b.setAttribute("aria-checked", growthOn ? "true" : "false");
    });
    document.querySelectorAll("[data-fin-order-label]").forEach(function (l) {
      l.textContent = finOrder() === "oldest" ? "Oldest first" : "Newest first";
    });
  }
  orderTables();
  syncFinControls();
  document.addEventListener("htmx:afterSwap", function (e) { orderTables(e.target); });
  document.addEventListener("click", function (e) {
    var g = e.target.closest && e.target.closest("[data-fin-growth-toggle]");
    if (g) {
      var off = root.getAttribute("data-fin-growth") !== "off";
      root.setAttribute("data-fin-growth", off ? "off" : "on");
      save("fin.growth", off ? "off" : "on");
      syncFinControls();
    }
    var o = e.target.closest && e.target.closest("[data-fin-order-toggle]");
    if (o) {
      var next = finOrder() === "oldest" ? "newest" : "oldest";
      root.setAttribute("data-fin-order", next);
      save("fin.order", next);
      orderTables();
      syncFinControls();
    }
  });

  // Home strip: the three market cards are the visitor's choice of indexes
  // or tickers, kept in localStorage ("home.cards", comma-separated; can
  // move to an account later) and sent with every load / minute's refresh.
  var CARDS_KEY = "home.cards";
  function storedCards() {
    try { return localStorage.getItem(CARDS_KEY) || ""; } catch (e) { return ""; }
  }
  document.addEventListener("htmx:configRequest", function (e) {
    if (e.detail.elt.classList && e.detail.elt.classList.contains("index-strip") && storedCards()) {
      e.detail.parameters.cards = storedCards();
    }
  });
  var picker = document.querySelector(".index-picker");
  if (picker) {
    var strip = document.querySelector(".index-strip");
    var pq = picker.querySelector(".index-picker-q");
    var plist = picker.querySelector(".index-picker-list");
    var pslot = -1, popener = null, ptimer = null, pseq = 0;
    var currentCards = function () {
      var box = strip.querySelector("[data-cards]");
      return (box ? box.getAttribute("data-cards") : "").split(",");
    };
    var reloadStrip = function () {
      htmx.ajax("GET", "/partials/indexes", { source: strip, target: strip, swap: "innerHTML" });
    };
    var closePicker = function (refocus) {
      if (picker.hidden) return;
      picker.hidden = true;
      if (popener) {
        popener.setAttribute("aria-expanded", "false");
        if (refocus && document.body.contains(popener)) popener.focus();
      }
      pslot = -1; popener = null;
    };
    var renderOptions = function (opts) {
      var taken = currentCards();
      plist.textContent = "";
      opts = opts.filter(function (o) { return taken.indexOf(o.symbol) < 0; });
      if (!opts.length) {
        var li = document.createElement("li");
        li.className = "empty";
        li.textContent = "Nothing matches — try a ticker or company name";
        plist.appendChild(li);
      }
      opts.forEach(function (o) {
        var li = document.createElement("li"), b = document.createElement("button");
        b.type = "button"; b.setAttribute("data-card-pick", o.symbol); b.setAttribute("role", "option");
        [["sym", o.kind === "Index" ? o.name : o.symbol],
         ["nm", o.kind === "Index" ? "" : o.name], ["kind", o.kind]].forEach(function (p) {
          var s = document.createElement("span"); s.className = p[0]; s.textContent = p[1]; b.appendChild(s);
        });
        li.appendChild(b); plist.appendChild(li);
      });
    };
    var search = function () {
      var seq = ++pseq;
      fetch("/partials/card-options?q=" + encodeURIComponent(pq.value.trim()))
        .then(function (r) { return r.json(); })
        .then(function (d) { if (seq === pseq) renderOptions(d.options || []); })
        .catch(function () { /* keep whatever is listed */ });
    };
    document.addEventListener("click", function (e) {
      var ed = e.target.closest && e.target.closest("[data-card-slot]");
      if (ed) {
        var again = popener === ed;
        closePicker(false);
        if (again) return;
        pslot = +ed.getAttribute("data-card-slot"); popener = ed;
        ed.setAttribute("aria-expanded", "true");
        var slotEl = ed.closest(".index-slot"), wrap = picker.parentNode;
        var r = slotEl.getBoundingClientRect(), w = wrap.getBoundingClientRect();
        picker.style.left = Math.max(0, Math.min(r.left - w.left, w.width - Math.min(320, w.width))) + "px";
        picker.style.top = (r.bottom - w.top) + "px";
        picker.hidden = false;
        pq.value = ""; search(); pq.focus();
        return;
      }
      var pick = e.target.closest && e.target.closest("[data-card-pick]");
      if (pick && pslot >= 0) {
        var cards = currentCards();
        cards[pslot] = pick.getAttribute("data-card-pick");
        save(CARDS_KEY, cards.join(","));
        closePicker(false);
        reloadStrip();
        return;
      }
      if (e.target.closest && e.target.closest(".index-picker-reset")) {
        try { localStorage.removeItem(CARDS_KEY); } catch (err) { /* private mode */ }
        closePicker(false);
        reloadStrip();
        return;
      }
      if (!picker.hidden && !picker.contains(e.target)) closePicker(false);
    });
    pq.addEventListener("input", function () { clearTimeout(ptimer); ptimer = setTimeout(search, 150); });
    picker.addEventListener("keydown", function (e) {
      var items = Array.prototype.slice.call(plist.querySelectorAll("button"));
      var i = items.indexOf(document.activeElement);
      if (e.key === "Escape") { e.preventDefault(); closePicker(true); }
      else if (e.key === "ArrowDown" && items.length) { e.preventDefault(); items[Math.min(i + 1, items.length - 1)].focus(); }
      else if (e.key === "ArrowUp" && items.length) { e.preventDefault(); (i <= 0 ? pq : items[i - 1]).focus(); }
      else if (e.key === "Enter" && document.activeElement === pq && items.length) { e.preventDefault(); items[0].click(); }
    });
  }

  // News carousel: the arrows page by one view's width; each arrow hides at
  // its end. Scrolling itself (touch, trackpad, keys) is the browser's.
  function syncCarousel(car) {
    var t = car.querySelector(".ncar-track");
    var prev = car.querySelector(".ncar-btn.prev"), next = car.querySelector(".ncar-btn.next");
    if (!t || !prev || !next) return;
    prev.hidden = t.scrollLeft <= 4;
    next.hidden = t.scrollLeft + t.clientWidth >= t.scrollWidth - 4;
  }
  function wireCarousels(scope) {
    (scope || document).querySelectorAll("[data-carousel]").forEach(function (car) {
      if (car.getAttribute("data-wired")) return;
      car.setAttribute("data-wired", "1");
      var t = car.querySelector(".ncar-track");
      t.addEventListener("scroll", function () { syncCarousel(car); }, { passive: true });
      syncCarousel(car);
    });
  }
  wireCarousels();
  document.addEventListener("htmx:afterSwap", function () { wireCarousels(); });
  document.addEventListener("htmx:afterSettle", function () { wireCarousels(); });
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-carousel-step]");
    if (!b) return;
    var t = b.closest("[data-carousel]").querySelector(".ncar-track");
    t.scrollBy({ left: +b.getAttribute("data-carousel-step") * t.clientWidth, behavior: "smooth" });
  });

  // Breakdown rows under a financial-table row (revenue by product / type,
  // by region): the arrow opens them, the small tabs switch the view.
  function showBreakdown(table, bid) {
    var open = table.querySelector('[data-fin-expand="' + bid + '"]').getAttribute("aria-expanded") === "true";
    var active = table.querySelector('[data-bd="' + bid + '"] [data-bd-view][aria-pressed="true"]');
    var view = active && active.getAttribute("data-bd-view");
    table.querySelectorAll('[data-bd="' + bid + '"]').forEach(function (tr) {
      tr.hidden = !open || (tr.hasAttribute("data-bd-of") && tr.getAttribute("data-bd-of") !== view);
    });
  }
  document.addEventListener("click", function (e) {
    var x = e.target.closest && e.target.closest("[data-fin-expand]");
    if (x) {
      x.setAttribute("aria-expanded", x.getAttribute("aria-expanded") === "true" ? "false" : "true");
      showBreakdown(x.closest("table"), x.getAttribute("data-fin-expand"));
    }
    var v = e.target.closest && e.target.closest("[data-bd-view]");
    if (v) {
      v.parentNode.querySelectorAll("[data-bd-view]").forEach(function (b) {
        b.setAttribute("aria-pressed", b === v ? "true" : "false");
      });
      showBreakdown(v.closest("table"), v.closest("[data-bd]").getAttribute("data-bd"));
    }
  });

  // [data-press-group] buttons: one pressed at a time within their parent.
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-press-group]");
    if (b) {
      b.parentNode.querySelectorAll("button").forEach(function (x) { x.setAttribute("aria-pressed", "false"); });
      b.setAttribute("aria-pressed", "true");
    }
    // Top holders: switch holder type; show the rest of a list.
    var tab = e.target.closest && e.target.closest("[data-holder-tab]");
    if (tab) {
      var card = tab.closest("[data-holders]");
      card.querySelectorAll("[data-holder-pane]").forEach(function (p) {
        p.hidden = p.getAttribute("data-holder-pane") !== tab.getAttribute("data-holder-tab");
      });
    }
    var more = e.target.closest && e.target.closest("[data-holders-more]");
    if (more) {
      var pane = more.closest("[data-holder-pane]");
      var all = pane.classList.toggle("is-all");
      more.textContent = all ? "Show top 5" : "Show all " + more.getAttribute("data-n");
    }
    var m = e.target.closest && e.target.closest("[data-clamp-toggle]");
    if (m) {
      var p = m.previousElementSibling;
      p.toggleAttribute("data-clamp");
      m.textContent = p.hasAttribute("data-clamp") ? "Read more" : "Show less";
    }
  });

  // Forms driven entirely by script (the screener) never submit natively.
  document.addEventListener("submit", function (e) {
    if (e.target.hasAttribute && e.target.hasAttribute("data-no-submit")) e.preventDefault();
  });
})();

// Analysis section: a firm's row and its dot on the price-target scale
// light up together; clicking a dot brings its row into view. "Show all"
// reveals the firms past the first twelve.
(function () {
  function lit(el, on) {
    var box = el.closest(".lazy-section, section") || document;
    var i = el.getAttribute("data-pt-firm");
    box.querySelectorAll('[data-pt-firm="' + i + '"]').forEach(function (x) {
      x.classList.toggle("is-lit", on);
    });
  }
  document.addEventListener("mouseover", function (e) {
    var el = e.target.closest && e.target.closest("[data-pt-firm]");
    if (el) lit(el, true);
  });
  document.addEventListener("mouseout", function (e) {
    var el = e.target.closest && e.target.closest("[data-pt-firm]");
    if (el && !(e.relatedTarget && el.contains(e.relatedTarget))) lit(el, false);
  });
  document.addEventListener("click", function (e) {
    var dot = e.target.closest && e.target.closest(".pt-dot[data-pt-firm]");
    if (dot) {
      var box = dot.closest("section") || document;
      var row = box.querySelector('tr[data-pt-firm="' + dot.getAttribute("data-pt-firm") + '"]');
      if (row) {
        if (row.hidden) box.querySelectorAll("tr.an-more").forEach(function (r) { r.hidden = false; });
        var more = box.querySelector("[data-an-more]");
        if (more && row.classList.contains("an-more")) more.remove();
        row.scrollIntoView({ block: "center", behavior: "smooth" });
        row.classList.add("is-lit");
        setTimeout(function () { row.classList.remove("is-lit"); }, 1400);
      }
    }
    var btn = e.target.closest && e.target.closest("[data-an-more]");
    if (btn) {
      var wrap = btn.closest("[data-an-firms]");
      wrap.querySelectorAll("tr.an-more").forEach(function (r) { r.hidden = false; });
      btn.remove();
    }
  });
})();

// Company page tabs: Overview, Financials, Shareholding, Analysis, one at a
// time. The hash names the tab, so a shared link, a reload or Back opens
// the right one; a hash naming something inside a tab (#holders) opens
// that tab and scrolls to it. Lazy panels in a tab (hx-trigger "tab-shown")
// load the first time it opens.
(function () {
  var nav = document.querySelector(".subnav[data-page-tabs]");
  if (!nav) return;
  var root = document.documentElement;
  var links = Array.prototype.slice.call(nav.querySelectorAll('a[href^="#"]'));
  var wrap = document.createElement("div");
  wrap.className = "subnav-links";
  links.forEach(function (a) { wrap.appendChild(a); a.setAttribute("role", "tab"); });
  nav.appendChild(wrap);
  nav.classList.add("subnav-spy");
  wrap.setAttribute("role", "tablist");
  var names = links.map(function (a) { return a.getAttribute("href").slice(1); });

  // Deferred scripts run before DOMContentLoaded, while readyState already
  // reads "interactive" -- so track the event itself.
  var domReady = document.readyState === "complete";
  document.addEventListener("DOMContentLoaded", function () { domReady = true; });
  function whenReady(fn) {
    if (domReady) fn();
    else document.addEventListener("DOMContentLoaded", function () { setTimeout(fn, 0); });
  }
  function tabOf(id) {
    if (names.indexOf(id) >= 0) return id;
    var el = id && document.getElementById(id);
    var group = el && el.closest(".page-group");
    return group ? group.id : null;
  }
  function show(name, opts) {
    opts = opts || {};
    root.setAttribute("data-page-tab", name);
    links.forEach(function (a) {
      var on = a.getAttribute("href") === "#" + name;
      a.classList.toggle("is-active", on);
      a.setAttribute("aria-selected", on ? "true" : "false");
      if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    var group = document.getElementById(name);
    // htmx wires its triggers on DOMContentLoaded, after this deferred
    // script runs: on a first load straight onto a tab, wait for it.
    whenReady(function () {
      if (group && window.htmx) {
        group.querySelectorAll('[hx-trigger*="tab-shown"]').forEach(function (el) { htmx.trigger(el, "tab-shown"); });
      }
    });
    if (opts.target && opts.target !== name) {
      var t = document.getElementById(opts.target);
      if (t) t.scrollIntoView({ block: "start" });
    } else if (opts.top && group) {
      // scrolled down into the old tab: start the new one at its top, under
      // the pinned tab bar (scroll-margin-top on .page-group)
      if (group.getBoundingClientRect().top < nav.getBoundingClientRect().bottom) {
        group.scrollIntoView({ block: "start", behavior: "instant" });
      }
    }
  }
  function fromHash(scroll) {
    var id = location.hash.slice(1);
    var name = tabOf(id) || "overview";
    show(name, { target: scroll ? id : null });
  }
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest('a[href^="#"]');
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
    var id = a.getAttribute("href").slice(1);
    var name = tabOf(id);
    if (!name) return;
    e.preventDefault();
    if (location.hash !== "#" + id) history.pushState(null, "", "#" + id);
    show(name, { top: id === name, target: id });
  });
  window.addEventListener("popstate", function () { fromHash(true); });
  window.addEventListener("hashchange", function () { fromHash(true); });
  fromHash(false);
  // the browser's own jump to #financials lands mid-page; start a tab at its top
  if (names.indexOf(location.hash.slice(1)) >= 0) window.scrollTo(0, 0);
})();

// Trade times in New York time, matching web/formatting.et_stamp:
// "Dec 2, 2026 · 12:14 PM ET", or just "12:14 PM ET".
window.etStamp = function (ts, withDate) {
  if (!ts) return "";
  var d = new Date(ts * 1000), tz = "America/New_York";
  var clock = d.toLocaleTimeString("en-US", { timeZone: tz, hour: "numeric", minute: "2-digit" }) + " ET";
  if (withDate === false) return clock;
  return d.toLocaleDateString("en-US", { timeZone: tz, month: "short", day: "numeric", year: "numeric" }) +
    " · " + clock;
};

// Company page price header: re-ask for the quote every minute while the tab
// is visible, and say when that price traded.
(function () {
  var box = document.querySelector("[data-live-quote]");
  if (!box) return;
  var sym = box.getAttribute("data-live-quote");
  var priceEl = box.querySelector("[data-q-price]"), chgEl = box.querySelector("[data-q-change]");
  var labelEl = box.querySelector("[data-q-label]"), timeEl = box.querySelector("[data-q-time]");
  var dot = box.querySelector(".q-dot");
  function money(v) {
    return "$" + v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function refresh() {
    fetch("/api/quote?symbols=" + encodeURIComponent(sym))
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        var q = d && d.quotes && d.quotes[sym];
        if (!q) return;
        if (priceEl) priceEl.textContent = money(q.price);
        if (chgEl && q.change_pct != null) {
          var up = q.change_pct >= 0;
          chgEl.className = "mono " + (up ? "up" : "down");
          chgEl.textContent = (up ? "▲ " : "▼ ") + money(Math.abs(q.change)) +
            " (" + Math.abs(q.change_pct).toFixed(2) + "%)";
        }
        if (labelEl) labelEl.textContent = q.label;
        if (timeEl) timeEl.textContent = q.ts ? window.etStamp(q.ts) : (q.as_of || "");
        if (dot) dot.classList.toggle("is-live", q.label === "Near real-time");
        box.classList.remove("q-flash");
        void box.offsetWidth;                       // restart the flash
        box.classList.add("q-flash");
      })
      .catch(function () { /* keep the last figure on screen */ });
  }
  var timer = null;
  function start() { if (!timer) timer = setInterval(refresh, 60000); }
  function stop() { clearInterval(timer); timer = null; }
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) stop(); else { refresh(); start(); }
  });
  start();
})();


// Earnings -> Financials: a past report (data-fin-goto="<quarter end>")
// opens the Financials tab on the quarterly view and marks that quarter's
// column. The tab switch itself is the page-tabs controller's (href
// "#financials"); this only picks the view and the column.
(function () {
  function mark(end) {
    var table = document.querySelector("#statement .fin-table");
    if (!table) return false;
    table.querySelectorAll(".fin-col-hit").forEach(function (c) { c.classList.remove("fin-col-hit"); });
    var th = table.querySelector('thead th[data-period="' + end + '"]');
    if (!th) return false;
    var idx = Array.prototype.indexOf.call(th.parentNode.children, th);
    table.querySelectorAll("tr").forEach(function (tr) {
      var cell = tr.children[idx];
      if (cell && tr.children.length > idx) cell.classList.add("fin-col-hit");
    });
    var box = table.closest(".table-scroll");
    if (box) box.scrollLeft = Math.max(0, th.offsetLeft - box.clientWidth / 2 + th.offsetWidth / 2);
    var sec = document.getElementById("statements");
    if (sec) sec.scrollIntoView({ block: "start", behavior: "instant" });
    return true;
  }
  function goto(end) {
    var q = document.querySelector('#statements [hx-get$="period=Q"]');
    if (q && q.getAttribute("aria-pressed") !== "true") {
      document.addEventListener("htmx:afterSwap", function once(e) {
        if (e.target.id !== "statement") return;
        document.removeEventListener("htmx:afterSwap", once);
        setTimeout(function () { mark(end); }, 0);
      });
      q.click();
    } else {
      setTimeout(function () { mark(end); }, 0);
    }
  }
  document.addEventListener("click", function (e) {
    var el = e.target.closest && e.target.closest("[data-fin-goto]");
    if (!el || e.target.closest('a[target="_blank"]')) return;   // the 8-K link stays a link
    var end = el.getAttribute("data-fin-goto");
    if (el.tagName !== "A") {
      // a click elsewhere on the row: go through the row's own link, so the
      // tab controller switches tabs and history gets the entry
      var a = el.querySelector("a[data-fin-goto]");
      if (a) { a.click(); }
      return;
    }
    goto(end);
  });
})();
