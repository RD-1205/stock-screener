// Heatmap hover card + simple client-side tabs. Event delegation on the
// document, because HTMX swaps the heatmap (and its tiles) in and out when
// the index tabs change -- listeners bound to the old nodes would be lost.
(function () {
  "use strict";

  function card(wrap) { return wrap && wrap.querySelector(".heatmap-card"); }

  function show(tile, ev) {
    var wrap = tile.closest(".heatmap-wrap");
    var box = card(wrap);
    if (!box) return;
    var d = tile.dataset;
    var pct = parseFloat(d.pct);
    var cls = pct > 0 ? "up" : (pct < 0 ? "down" : "");
    box.innerHTML =
      '<div class="hc-top"><span class="with-logo">' +
      (d.logo ? '<span class="logo" style="--logo-size:22px"><img src="' + d.logo + '" alt=""></span>' : '') +
      '<strong class="mono">' + d.ticker + '</strong></span>' +
      '<span class="dim">' + d.sector + '</span></div>' +
      '<div class="hc-name">' + d.name + '</div>' +
      '<div class="hc-nums mono"><span>$' + Number(d.price).toLocaleString(undefined,
        {minimumFractionDigits: 2, maximumFractionDigits: 2}) + '</span>' +
      '<span class="' + cls + '">' + (pct > 0 ? "+" : "") + pct.toFixed(2) + '%</span></div>' +
      '<div class="dim hc-cap">Market cap ' + d.cap + '</div>';
    box.hidden = false;
    move(wrap, box, ev);
  }

  function move(wrap, box, ev) {
    var r = wrap.getBoundingClientRect();
    var x = ev.clientX - r.left + 14, y = ev.clientY - r.top + 14;
    // Flip to the other side of the cursor near the right / bottom edge.
    if (x + box.offsetWidth > r.width) x = ev.clientX - r.left - box.offsetWidth - 14;
    if (y + box.offsetHeight > r.height) y = ev.clientY - r.top - box.offsetHeight - 14;
    box.style.transform = "translate(" + Math.max(0, x) + "px," + Math.max(0, y) + "px)";
  }

  document.addEventListener("mouseover", function (ev) {
    var tile = ev.target.closest && ev.target.closest(".hm-tile");
    if (tile) show(tile, ev);
  });
  document.addEventListener("mousemove", function (ev) {
    var tile = ev.target.closest && ev.target.closest(".hm-tile");
    if (!tile) return;
    var wrap = tile.closest(".heatmap-wrap"), box = card(wrap);
    if (box && !box.hidden) move(wrap, box, ev);
  });
  document.addEventListener("mouseout", function (ev) {
    var tile = ev.target.closest && ev.target.closest(".hm-tile");
    if (!tile || (ev.relatedTarget && tile.contains(ev.relatedTarget))) return;
    var box = card(tile.closest(".heatmap-wrap"));
    if (box) box.hidden = true;
  });

  // Shareholding: clicking the institutions slice (or its legend row)
  // opens the by-holder sub-pie beside the main one.
  function toggleOwn(el) {
    var root = el.closest("[data-own]");
    var sub = root && root.querySelector("[data-own-sub]");
    if (!sub) return;
    sub.hidden = !sub.hidden;
    root.classList.toggle("is-open", !sub.hidden);
  }
  document.addEventListener("click", function (ev) {
    var el = ev.target.closest && ev.target.closest("[data-own] [data-own-drill]");
    if (el) toggleOwn(el);
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Enter" && ev.key !== " ") return;
    var el = ev.target.closest && ev.target.closest("[data-own] [data-own-drill]");
    if (el) { ev.preventDefault(); toggleOwn(el); }
  });

  // [data-tabs] blocks: buttons with data-tab switch panes with data-pane.
  document.addEventListener("click", function (ev) {
    var btn = ev.target.closest && ev.target.closest("[data-tabs] [data-tab]");
    if (!btn) return;
    var root = btn.closest("[data-tabs]");
    root.querySelectorAll("[data-tab]").forEach(function (b) {
      b.classList.toggle("is-active", b === btn);
    });
    root.querySelectorAll("[data-pane]").forEach(function (p) {
      p.hidden = p.dataset.pane !== btn.dataset.tab;
    });
  });
})();
