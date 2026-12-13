/*
 * charts.js - Draws the Charts page in the browser.
 *
 * Each chart's data arrives as a "spec" (see chart_spec.py) in a
 * <script type="application/json"> tag. This file turns it into an SVG you can
 * hover over for details, and opens a larger version (a <dialog>) with summary
 * numbers when you press Expand. No libraries. Colours come from CSS variables
 * so light and dark mode need no extra work here.
 */
(function () {
  "use strict";

  var NS = "http://www.w3.org/2000/svg";
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep",
                "Oct", "Nov", "Dec"];
  var DAY_MS = 86400000;

  // ---- small helpers ------------------------------------------------------
  function svgEl(tag, attrs, parent) {
    var node = document.createElementNS(NS, tag);
    for (var key in attrs) { node.setAttribute(key, attrs[key]); }
    if (parent) { parent.appendChild(node); }
    return node;
  }
  function htmlEl(tag, cls, text, parent) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text != null) { node.textContent = text; }
    if (parent) { parent.appendChild(node); }
    return node;
  }
  function colour(name) { return "var(--c-" + name + ")"; }

  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  function fmtValue(v, fmt) {
    v = Math.round(v * 10) / 10;
    if (fmt === "pace" || fmt === "time") {
      var total = Math.round(v), h = Math.floor(total / 3600),
          m = Math.floor((total % 3600) / 60), s = total % 60;
      return h ? h + ":" + pad2(m) + ":" + pad2(s) : m + ":" + pad2(s);
    }
    return String(v);
  }
  function dateText(days, withYear) {
    var d = new Date(days * DAY_MS);
    var text = MONTHS[d.getUTCMonth()] + " " + d.getUTCDate();
    return withYear ? text + " ’" + pad2(d.getUTCFullYear() % 100) : text;
  }
  function niceStep(span, fmt, maxTicks) {
    var steps;
    if (fmt === "pace" || fmt === "time") {
      steps = [5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400];
    } else {
      steps = [];
      [0.1, 1, 10, 100, 1000].forEach(function (p) {
        [1, 2, 5].forEach(function (m) { steps.push(m * p); });
      });
    }
    for (var i = 0; i < steps.length; i++) {
      if (span / steps[i] <= maxTicks) { return steps[i]; }
    }
    return steps[steps.length - 1];
  }

  // ---- tooltip ------------------------------------------------------------
  function makeTooltip(host) {
    var tip = htmlEl("div", "chart-tip", null, host);
    tip.setAttribute("role", "status");
    tip.hidden = true;
    return {
      show: function (item, x, y) {
        tip.textContent = "";
        htmlEl("strong", null, item.title, tip);
        item.lines.forEach(function (line) { htmlEl("span", null, line, tip); });
        tip.hidden = false;
        var w = tip.offsetWidth, h = tip.offsetHeight, hw = host.clientWidth;
        var left = x + 14;
        if (left + w > hw - 4) { left = x - w - 14; }
        var top = y - h - 12;
        if (top < 2) { top = y + 16; }
        tip.style.left = Math.max(2, left) + "px";
        tip.style.top = top + "px";
      },
      hide: function () { tip.hidden = true; }
    };
  }

  // ---- drawing ------------------------------------------------------------
  /*
   * draw(spec, host, opts)
   *   opts.width, opts.height   pixel size of the picture
   *   opts.expanded             true in the big view (labels, selecting)
   *   opts.hidden               {seriesKey: true} for hidden series
   *   opts.since                first day shown (time charts), or null
   *   opts.onOpen()             called when the picture is clicked (small view)
   *   opts.onSelect(item|null)  called when a point is clicked (big view)
   *   opts.selected             {s, i} of the pinned point
   */
  function draw(spec, host, opts) {
    host.textContent = "";
    host.style.position = "relative";
    var width = opts.width, height = opts.height;
    var margin = {l: opts.expanded ? 58 : 50, r: 14, t: 14, b: 30};
    var pw = width - margin.l - margin.r, ph = height - margin.t - margin.b;
    var svg = svgEl("svg", {width: width, height: height,
                            viewBox: "0 0 " + width + " " + height,
                            role: "img", "aria-label": spec.title}, host);
    svg.setAttribute("class", "chart-svg");
    var tip = makeTooltip(host);
    var items = [];                 // everything hoverable, with pixel position

    var ymin, ymax, xmin, xmax, yOf, xOf, series = [];

    if (spec.kind === "bars") {
      var groups = spec.groups, n = groups.length, top = 0;
      groups.forEach(function (g) { top = Math.max(top, g.planned, g.actual || 0); });
      var step = niceStep(top || 1, spec.yfmt, Math.max(3, Math.floor(ph / 40)));
      ymin = 0; ymax = Math.max(step, Math.ceil(top / step) * step);
      yOf = function (v) { return margin.t + ph - (v - ymin) / (ymax - ymin) * ph; };
      gridAndTicks(ymin, ymax, step);
      var band = pw / n, bw = Math.max(3, Math.min(band * 0.38, 30));
      // With no planned bars at all, the blue bar sits in the middle.
      var solo = groups.every(function (g) { return g.planned == null; });
      if (solo) { bw = Math.max(3, Math.min(band * 0.55, 40)); }
      groups.forEach(function (g, i) {
        var cx = margin.l + band * (i + 0.5);
        var bg = svgEl("rect", {x: cx - band / 2, y: margin.t, width: band,
                                height: ph, class: "chart-band"}, svg);
        bg.style.opacity = 0;
        var base = yOf(0);
        function bar(x, value, name) {
          var y = yOf(value);
          var rect = svgEl("rect", {x: x, y: y, width: bw,
                                    height: Math.max(0, base - y), rx: 2}, svg);
          rect.style.fill = colour(name);
        }
        if (g.planned != null) { bar(cx - bw - 1, g.planned, "grey"); }
        if (g.actual != null) { bar(solo ? cx - bw / 2 : cx + 1, g.actual, "blue"); }
        items.push({px: cx, py: yOf(Math.max(g.planned, g.actual || 0)),
                    band: bg, title: g.title, lines: g.lines, s: "bars", i: i});
        if (g.current) {
          svgEl("line", {x1: cx, x2: cx, y1: margin.t, y2: margin.t + ph,
                         class: "chart-now"}, svg);
          var label = svgEl("text", {x: cx + 4, y: margin.t + 11,
                                     class: "chart-text"}, svg);
          label.textContent = spec.currentLabel || "this week";
        }
      });
      var every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(pw / 58))));
      groups.forEach(function (g, i) {
        if (i % every) { return; }
        var text = svgEl("text", {x: margin.l + band * (i + 0.5),
                                  y: height - 9, "text-anchor": "middle",
                                  class: "chart-text"}, svg);
        text.textContent = g.label;
      });
    } else {
      series = spec.series.filter(function (s) { return !opts.hidden[s.key]; });
      var xs = [], ys = [];
      series.forEach(function (s) {
        s.points.forEach(function (p) {
          if (opts.since != null && p.x < opts.since) { return; }
          xs.push(p.x); ys.push(p.y);
        });
      });
      (spec.refs || []).forEach(function (r) { ys.push(r.y); });
      if (!xs.length) {
        xmin = opts.since || 0; xmax = xmin + 30;
      } else {
        xmin = Math.min.apply(null, xs); xmax = Math.max.apply(null, xs);
      }
      if (xmax - xmin < 1) { xmin -= 15; xmax += 15; }
      var xpad = (xmax - xmin) * 0.04; xmin -= xpad; xmax += xpad;
      var lo = ys.length ? Math.min.apply(null, ys) : 0;
      var hi = ys.length ? Math.max.apply(null, ys) : 1;
      var minPad = spec.yfmt === "pace" ? 15 : spec.yfmt === "time" ? 120 : 2;
      var ypad = Math.max((hi - lo) * 0.12, minPad);
      ymin = spec.ymin != null ? spec.ymin : lo - ypad;
      ymax = spec.ymax != null ? spec.ymax : hi + ypad;
      // a pace axis is usually a few minutes tall: leave room for a mark every minute
      var tickRoom = spec.yfmt === "pace" ? 30 : 42;
      var ystep = niceStep(ymax - ymin, spec.yfmt, Math.max(3, Math.floor(ph / tickRoom)));
      xOf = function (x) { return margin.l + (x - xmin) / (xmax - xmin) * pw; };
      yOf = spec.yinvert
        ? function (v) { return margin.t + (v - ymin) / (ymax - ymin) * ph; }
        : function (v) { return margin.t + ph - (v - ymin) / (ymax - ymin) * ph; };
      gridAndTicks(ymin, ymax, ystep);

      // x axis labels, evenly spread
      var count = Math.max(2, Math.min(7, Math.floor(pw / 78)));
      var withYear = (xmax - xmin) > 300;
      for (var k = 0; k < count; k++) {
        var xv = xmin + (xmax - xmin) * (count === 1 ? 0.5 : k / (count - 1));
        var anchor = k === 0 ? "start" : k === count - 1 ? "end" : "middle";
        var tx = svgEl("text", {x: xOf(xv), y: height - 9, "text-anchor": anchor,
                                class: "chart-text"}, svg);
        tx.textContent = dateText(Math.round(xv), withYear);
      }

      // goal / target lines
      (spec.refs || []).forEach(function (r) {
        var y = yOf(r.y);
        svgEl("line", {x1: margin.l, x2: margin.l + pw, y1: y, y2: y,
                       class: "chart-ref"}, svg);
        // Put the label at whichever end has no dots near the line.
        var crowded = false;
        series.forEach(function (sr) {
          if (sr.dots === false) { return; }
          sr.points.forEach(function (p) {
            if (opts.since != null && p.x < opts.since) { return; }
            if (xOf(p.x) > margin.l + pw - 190 && Math.abs(yOf(p.y) - y) < 18) {
              crowded = true;
            }
          });
        });
        var rl = svgEl("text", {x: crowded ? margin.l + 6 : margin.l + pw - 4,
                                y: y - 5,
                                "text-anchor": crowded ? "start" : "end",
                                class: "chart-text"}, svg);
        rl.textContent = r.label;
      });

      // lines first, then dots on top
      series.forEach(function (s) {
        var pts = s.points.filter(function (p) {
          return opts.since == null || p.x >= opts.since; });
        if (s.line && pts.length > 1) {
          var d = pts.map(function (p, i) {
            return (i ? "L" : "M") + xOf(p.x).toFixed(1) + " " + yOf(p.y).toFixed(1);
          }).join(" ");
          var path = svgEl("path", {d: d, class: "chart-line"}, svg);
          path.style.stroke = colour(s.color);
          if (s.dash) { path.style.strokeDasharray = "6 4"; }
        }
      });
      series.forEach(function (s) {
        s.points.forEach(function (p, i) {
          if (opts.since != null && p.x < opts.since) { return; }
          var px = xOf(p.x), py = yOf(p.y);
          if (s.dots) { marker(s, px, py, 5, svg); }
          if (s.hover !== false && s.dots) {
            items.push({px: px, py: py, title: p.title, lines: p.lines,
                        s: s.key, i: i, series: s});
          }
        });
      });
    }

    function gridAndTicks(lo, hi, step) {
      var first = Math.ceil(lo / step - 1e-9) * step;
      for (var v = first; v <= hi + 1e-9; v += step) {
        var y = yOf(v);
        svgEl("line", {x1: margin.l, x2: margin.l + pw, y1: y, y2: y,
                       class: "chart-gridline"}, svg);
        var t = svgEl("text", {x: margin.l - 8, y: y + 4, "text-anchor": "end",
                               class: "chart-text"}, svg);
        t.textContent = fmtValue(v, spec.yfmt);
      }
    }

    function marker(s, x, y, r, parent) {
      var node;
      if (s.shape === "square") {
        node = svgEl("rect", {x: x - r, y: y - r, width: 2 * r, height: 2 * r,
                              rx: 1.5}, parent);
      } else if (s.shape === "diamond") {
        node = svgEl("rect", {x: x - r * 0.85, y: y - r * 0.85,
                              width: r * 1.7, height: r * 1.7,
                              transform: "rotate(45 " + x + " " + y + ")"}, parent);
      } else {
        node = svgEl("circle", {cx: x, cy: y, r: r}, parent);
      }
      node.style.fill = colour(s.color);
      node.setAttribute("class", "chart-dot");
      return node;
    }

    // ---- hover, click and keyboard ----------------------------------------
    var ring = svgEl("circle", {r: 9, class: "chart-ring"}, svg);
    ring.style.display = "none";
    var overlay = svgEl("rect", {x: margin.l, y: margin.t, width: pw, height: ph,
                                 class: "chart-hit", tabindex: opts.expanded ? 0 : -1}, svg);
    var current = null, lastPointer = "mouse";

    function nearest(x, y) {
      var best = null, bestD = Infinity;
      items.forEach(function (it) {
        var d = spec.kind === "bars" ? Math.abs(it.px - x)
          : Math.hypot(it.px - x, it.py - y);
        if (d < bestD) { bestD = d; best = it; }
      });
      if (!best) { return null; }
      if (spec.kind === "bars") { return bestD <= pw / items.length / 2 + 1 ? best : null; }
      return bestD <= 34 ? best : null;
    }
    function focusItem(it, pinned) {
      if (current && current.band) { current.band.style.opacity = 0; }
      current = it;
      if (!it) { tip.hide(); if (!pinned) { markPinned(); } return; }
      if (it.band) { it.band.style.opacity = 0.5; }
      if (spec.kind !== "bars") {
        ring.setAttribute("cx", it.px); ring.setAttribute("cy", it.py);
        ring.style.display = "";
        ring.style.stroke = colour(it.series.color);
      }
      tip.show(it, it.px, it.py);
    }
    function markPinned() {
      ring.style.display = "none";
      var sel = opts.selected;
      if (!sel || spec.kind === "bars") { return; }
      items.forEach(function (it) {
        if (it.s === sel.s && it.i === sel.i) {
          ring.setAttribute("cx", it.px); ring.setAttribute("cy", it.py);
          ring.style.stroke = colour(it.series.color);
          ring.style.display = "";
        }
      });
    }
    function local(ev) {
      var box = svg.getBoundingClientRect();
      return [ev.clientX - box.left, ev.clientY - box.top];
    }
    overlay.addEventListener("pointerdown", function (ev) {
      lastPointer = ev.pointerType || "mouse";
      if (lastPointer !== "mouse") {
        var p = local(ev); focusItem(nearest(p[0], p[1]));
      }
    });
    overlay.addEventListener("pointermove", function (ev) {
      if (ev.pointerType && ev.pointerType !== "mouse") { return; }
      var p = local(ev); focusItem(nearest(p[0], p[1]));
    });
    overlay.addEventListener("pointerleave", function (ev) {
      if (ev.pointerType && ev.pointerType !== "mouse") { return; }
      focusItem(null);
      markPinned();
    });
    overlay.addEventListener("click", function (ev) {
      if (!opts.expanded) {
        if (lastPointer === "mouse" && opts.onOpen) { opts.onOpen(); }
        return;
      }
      var p = local(ev), it = nearest(p[0], p[1]);
      if (opts.onSelect) { opts.onSelect(it ? {s: it.s, i: it.i, title: it.title,
                                               lines: it.lines} : null); }
    });
    overlay.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" && !opts.expanded && opts.onOpen) { opts.onOpen(); return; }
      if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight" && ev.key !== "Enter") { return; }
      var ordered = items.slice().sort(function (a, b) { return a.px - b.px; });
      if (!ordered.length) { return; }
      var at = ordered.indexOf(current);
      if (ev.key === "Enter") {
        if (current && opts.onSelect) {
          opts.onSelect({s: current.s, i: current.i, title: current.title,
                         lines: current.lines});
        }
      } else {
        at = at < 0 ? (ev.key === "ArrowRight" ? 0 : ordered.length - 1)
          : Math.max(0, Math.min(ordered.length - 1, at + (ev.key === "ArrowRight" ? 1 : -1)));
        focusItem(ordered[at]);
      }
      ev.preventDefault();
    });
    if (!opts.expanded) { overlay.setAttribute("tabindex", "-1"); }
    markPinned();
  }

  // ---- legend -------------------------------------------------------------
  function legend(spec, host, opts, redraw) {
    host.textContent = "";
    var entries = spec.kind === "bars" ? spec.legend
      : spec.series.filter(function (s) { return s.legend !== false; });
    if (entries.length < 2 && spec.kind !== "bars" && !(spec.refs || []).length) { return; }
    entries.forEach(function (s) {
      var key = s.key || s.name;
      var toggle = opts.expanded && spec.kind !== "bars";
      var item = htmlEl(toggle ? "button" : "span", "chart-key", null, host);
      var sw = htmlEl("i", "chart-swatch chart-swatch-" + (s.shape || "square"), null, item);
      sw.style.background = colour(s.color);
      htmlEl("span", null, s.name, item);
      if (toggle) {
        item.type = "button";
        item.setAttribute("aria-pressed", opts.hidden[key] ? "false" : "true");
        if (opts.hidden[key]) { item.classList.add("off"); }
        item.addEventListener("click", function () {
          opts.hidden[key] = !opts.hidden[key];
          redraw();
        });
      }
    });
    (spec.refs || []).forEach(function (r) {
      var item = htmlEl("span", "chart-key", null, host);
      htmlEl("i", "chart-swatch chart-swatch-dash", null, item);
      htmlEl("span", null, r.label, item);
    });
  }

  // ---- the page -----------------------------------------------------------
  function sizeFor(host, expanded) {
    var w = Math.max(280, Math.floor(host.clientWidth));
    var h = expanded ? Math.max(300, Math.min(Math.round(w * 0.5),
                                              Math.round(window.innerHeight * 0.44)))
                     : Math.max(220, Math.round(w * 0.58));
    return [w, h];
  }

  function init() {
    var cards = document.querySelectorAll("[data-chart]");
    var dialog = document.getElementById("chart-dialog");
    if (!cards.length) { return; }
    var big = null;     // state of the open expanded chart

    function openBig(spec) {
      if (!dialog || !dialog.showModal) { return; }
      big = {spec: spec, hidden: {}, since: null, selected: null};
      dialog.querySelector("[data-dialog-title]").textContent = spec.title;
      var stats = dialog.querySelector("[data-stats]");
      stats.textContent = "";
      spec.stats.forEach(function (row) {
        htmlEl("dt", null, row[0], stats);
        htmlEl("dd", null, row[1], stats);
      });
      dialog.querySelector("[data-stats-box]").hidden = !spec.stats.length;
      showNotes(spec);
      showPicked(null);
      buildRanges();
      dialog.showModal();
      drawBig();
    }
    // the explanation under the chart, and the "Outliers" list of runs left off it
    function showNotes(spec) {
      var notes = dialog.querySelector("[data-notes]");
      notes.textContent = "";
      (spec.notes || []).forEach(function (text) { htmlEl("p", "muted small", text, notes); });
      var box = dialog.querySelector("[data-outliers]");
      var list = spec.outliers || [];
      box.hidden = !list.length;
      box.open = false;
      if (!list.length) { return; }
      box.querySelector("summary").textContent = "Outliers (" + list.length + ")";
      var ul = box.querySelector("[data-outliers-list]");
      ul.textContent = "";
      list.forEach(function (run) {
        var li = htmlEl("li", null, null, ul);
        var link = htmlEl("a", null, run.title, li);
        link.href = run.href;
        li.appendChild(document.createTextNode(" "));
        htmlEl("strong", null, run.pace, li);
        htmlEl("span", "muted", " \u00b7 " + run.detail + " \u00b7 " + run.why, li);
      });
    }
    function showPicked(item) {
      var box = dialog.querySelector("[data-picked]");
      box.textContent = "";
      if (!item) {
        htmlEl("p", "muted small", "Click a " + (big.spec.kind === "bars" ? (big.spec.unit || "week") : "point") +
               " to pin its details here.", box);
        return;
      }
      htmlEl("strong", null, item.title, box);
      item.lines.forEach(function (line) { htmlEl("span", null, line, box); });
    }
    function buildRanges() {
      var box = dialog.querySelector("[data-ranges]");
      box.textContent = "";
      var spec = big.spec;
      if (spec.kind !== "time") { return; }
      var xs = [];
      spec.series.forEach(function (s) { s.points.forEach(function (p) { xs.push(p.x); }); });
      var last = Math.max.apply(null, xs), first = Math.min.apply(null, xs);
      [["All", null], ["Last 6 months", 183], ["Last 3 months", 92],
       ["Last month", 31]].forEach(function (r) {
        if (r[1] != null && last - first <= r[1]) { return; }
        var b = htmlEl("button", "chart-range", r[0], box);
        b.type = "button";
        b.setAttribute("aria-pressed", String(big.since === (r[1] == null ? null : last - r[1])));
        b.addEventListener("click", function () {
          big.since = r[1] == null ? null : last - r[1];
          showPicked(null); big.selected = null;
          buildRanges(); drawBig();
        });
      });
      if (box.children.length < 2) { box.textContent = ""; }
    }
    function drawBig() {
      var host = dialog.querySelector("[data-plot]");
      var size = sizeFor(host, true);
      draw(big.spec, host, {
        width: size[0], height: size[1], expanded: true, hidden: big.hidden,
        since: big.since, selected: big.selected,
        onSelect: function (item) {
          big.selected = item ? {s: item.s, i: item.i} : null;
          showPicked(item); drawBig();
        }
      });
      legend(big.spec, dialog.querySelector("[data-legend]"),
             {expanded: true, hidden: big.hidden}, drawBig);
    }
    if (dialog) {
      dialog.querySelector("[data-close]").addEventListener("click", function () {
        dialog.close();
      });
      dialog.addEventListener("click", function (ev) {
        if (ev.target === dialog) { dialog.close(); }     // click outside
      });
      dialog.addEventListener("close", function () { big = null; });
      window.addEventListener("resize", function () {
        if (big && dialog.open) { drawBig(); }
      });
    }

    cards.forEach(function (card) {
      var spec = JSON.parse(card.querySelector("script[type='application/json']").textContent);
      var host = card.querySelector("[data-plot]");
      var key = card.querySelector("[data-legend]");
      var button = card.querySelector("[data-expand]");
      var hasData = spec.kind === "bars" ? spec.groups.length : spec.series.length;
      card.classList.add("js");
      if (!hasData) {
        host.textContent = "";
        htmlEl("p", "chart-empty", spec.empty, host);
        if (button) { button.hidden = true; }
        return;
      }
      function render() {
        var size = sizeFor(host, false);
        draw(spec, host, {width: size[0], height: size[1], expanded: false,
                          hidden: {}, since: null,
                          onOpen: function () { openBig(spec); }});
        legend(spec, key, {expanded: false, hidden: {}}, render);
      }
      render();
      if (button) {
        button.hidden = false;
        button.addEventListener("click", function () { openBig(spec); });
      }
      var wide = host.clientWidth;
      if (window.ResizeObserver) {
        new ResizeObserver(function () {
          if (Math.abs(host.clientWidth - wide) > 2) { wide = host.clientWidth; render(); }
        }).observe(host);
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
