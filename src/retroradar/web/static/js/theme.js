// Theme: dark by default; the choice is remembered per browser. Loaded in <head> to avoid a flash.
// The "js" class lets CSS hide things that only make sense once scripts run (e.g. the inactive colour palette).
(function () {
  var KEY = "retroradar.theme";
  var root = document.documentElement;
  root.classList.add("js");
  try {
    var saved = localStorage.getItem(KEY);
    if (saved === "light" || saved === "dark") root.setAttribute("data-theme", saved);
  } catch (e) { /* storage unavailable: keep default */ }

  function setTheme(next) {
    root.setAttribute("data-theme", next);
    try { localStorage.setItem(KEY, next); } catch (e) { /* ignore */ }
    document.dispatchEvent(new CustomEvent("retroradar:theme", { detail: next }));
  }
  window.retroradarSetTheme = setTheme;

  document.addEventListener("click", function (ev) {
    if (!ev.target.closest("[data-theme-toggle]")) return;
    setTheme(root.getAttribute("data-theme") === "light" ? "dark" : "light");
  });
})();
