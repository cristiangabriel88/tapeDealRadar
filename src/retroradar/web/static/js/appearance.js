// Settings → Appearance: live preview of the font and colours before saving.
// Preview values go on <html> as CSS properties (allowed by the CSP, unlike inline style attributes). Only the
// palette of the theme on screen is applied; picking "Dark/Light theme" to edit also switches the page to it.
// Nothing is stored until the form is saved; leaving the page drops the preview.
(function () {
  var form = document.querySelector("[data-appearance]");
  if (!form) return;
  var root = document.documentElement;
  var HEX = /^#[0-9a-f]{6}$/;

  // Same rule as appearance.accent_ink(): near-black text on a light accent, white on a dark one.
  function accentInk(hex) {
    var lin = [1, 3, 5].map(function (i) {
      var c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2] > 0.3 ? "#161310" : "#ffffff";
  }

  function currentTheme() { return root.getAttribute("data-theme") === "light" ? "light" : "dark"; }

  function apply() {
    var theme = currentTheme();
    form.querySelectorAll("[data-palette]").forEach(function (p) {
      p.classList.toggle("is-editing", p.dataset.palette === theme);
    });
    form.querySelectorAll("[data-edit-theme]").forEach(function (r) { r.checked = r.value === theme; });
    form.querySelectorAll('[data-palette="' + theme + '"] input[type="color"]').forEach(function (input) {
      root.style.setProperty(input.dataset.var, input.value);
      if (input.dataset.var === "--accent") root.style.setProperty("--accent-ink", accentInk(input.value));
    });
    var font = form.querySelector('input[name="font"]:checked');
    if (font) root.style.setProperty("--font-sans", font.dataset.family + ', ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif');
  }

  function setColor(input, value) {
    input.value = value;
    var hex = input.parentNode.querySelector("[data-hex]");
    hex.value = value;
    hex.removeAttribute("aria-invalid");
  }

  form.addEventListener("input", function (ev) {
    var t = ev.target;
    if (t.type === "color") {
      setColor(t, t.value);
    } else if (t.matches("[data-hex]")) {
      var v = t.value.trim().toLowerCase();
      if (/^[0-9a-f]{6}$/.test(v)) v = "#" + v;
      if (!HEX.test(v)) { t.setAttribute("aria-invalid", "true"); return; }
      t.removeAttribute("aria-invalid");
      t.parentNode.querySelector('input[type="color"]').value = v;
    }
    apply();
  });

  form.addEventListener("change", function (ev) {
    if (ev.target.matches("[data-edit-theme]")) window.retroradarSetTheme(ev.target.value);
    else apply();
  });

  form.addEventListener("click", function (ev) {
    var preset = ev.target.closest(".preset");
    if (!preset) return;
    setColor(form.querySelector("#c-dark-accent"), preset.dataset.presetDark);
    setColor(form.querySelector("#c-light-accent"), preset.dataset.presetLight);
    apply();
  });

  document.addEventListener("retroradar:theme", apply);
  apply();
})();
