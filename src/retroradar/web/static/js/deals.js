// Deals brand dropdown: close on outside click / Escape, keep the summary in sync, Clear button.
(function () {
  function summarize(dd) {
    var picked = Array.prototype.map.call(dd.querySelectorAll("input:checked"), function (i) { return i.dataset.label; });
    dd.querySelector("[data-brand-summary]").textContent = picked.length ? picked.join(", ") : "All brands";
  }

  document.addEventListener("click", function (ev) {
    document.querySelectorAll("[data-dropdown][open]").forEach(function (dd) {
      if (!dd.contains(ev.target)) dd.removeAttribute("open");
    });
    var clear = ev.target.closest("[data-brand-clear]");
    if (!clear) return;
    var dd = clear.closest("[data-dropdown]");
    var boxes = dd.querySelectorAll("input:checked");
    if (!boxes.length) return;
    boxes.forEach(function (i) { i.checked = false; });
    summarize(dd);
    // One change event re-runs the search (the form's htmx trigger listens for it).
    boxes[0].dispatchEvent(new Event("change", { bubbles: true }));
  });

  document.addEventListener("change", function (ev) {
    var dd = ev.target.closest && ev.target.closest("[data-dropdown]");
    if (dd) summarize(dd);
  });

  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    document.querySelectorAll("[data-dropdown][open]").forEach(function (dd) { dd.removeAttribute("open"); });
  });
})();
