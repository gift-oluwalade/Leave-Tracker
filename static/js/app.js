// Team Leave Tracker: mobile sidebar + chart tooltips. No dependencies.
(function () {
  "use strict";

  // ---- Mobile sidebar -------------------------------------------------------
  function setSidebar(open) {
    document.documentElement.classList.toggle("sidebar-open", open);
    document.querySelectorAll("[data-sidebar-toggle]").forEach(function (b) {
      b.setAttribute("aria-expanded", String(open));
    });
  }
  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-sidebar-toggle]")) setSidebar(!document.documentElement.classList.contains("sidebar-open"));
    else if (e.target.closest("[data-sidebar-close]")) setSidebar(false);
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") { setSidebar(false); hideTip(); } });

  // ---- Chart tooltips -------------------------------------------------------
  // Any element with [data-tip] holds a <template> with server-rendered (escaped) tooltip markup.
  // Tooltips enhance, never gate: every value is also in the chart's table view.
  var tip = null;
  function ensureTip() {
    if (!tip) {
      tip = document.createElement("div");
      tip.className = "chart-tip";
      tip.setAttribute("role", "tooltip");
      document.body.appendChild(tip);
    }
    return tip;
  }
  function showTip(target, x, y) {
    var tpl = target.querySelector(":scope > template");
    if (!tpl) return;
    var el = ensureTip();
    el.replaceChildren(tpl.content.cloneNode(true));
    el.style.display = "block";
    var r = target.getBoundingClientRect();
    var px = x !== undefined ? x : r.left + r.width / 2;
    var py = y !== undefined ? y : r.top;
    var w = el.offsetWidth, h = el.offsetHeight;
    var left = Math.min(Math.max(8, px - w / 2), window.innerWidth - w - 8);
    var top = py - h - 12 < 8 ? py + 16 : py - h - 12;
    el.style.left = left + window.scrollX + "px";
    el.style.top = top + window.scrollY + "px";
    target.classList.add("is-hovered");
  }
  function hideTip() {
    if (tip) tip.style.display = "none";
    document.querySelectorAll("[data-tip].is-hovered").forEach(function (n) { n.classList.remove("is-hovered"); });
  }
  document.addEventListener("pointermove", function (e) {
    var t = e.target.closest && e.target.closest("[data-tip]");
    if (t) { hideOthers(t); showTip(t, e.clientX, e.clientY); } else hideTip();
  });
  function hideOthers(t) {
    document.querySelectorAll("[data-tip].is-hovered").forEach(function (n) { if (n !== t) n.classList.remove("is-hovered"); });
  }
  document.addEventListener("focusin", function (e) {
    var t = e.target.closest && e.target.closest("[data-tip]");
    if (t) { hideOthers(t); showTip(t); }
  });
  document.addEventListener("focusout", hideTip);
  window.addEventListener("scroll", hideTip, { passive: true });
})();
