// Listing photo carousel: arrows, thumbnails, keyboard ←/→ and swipe swap the main image.
// Without JS the main image and thumbnails are plain links to the full-size photos.
(function () {
  function init(gallery) {
    var thumbs = Array.prototype.slice.call(gallery.querySelectorAll("[data-gallery-thumb]"));
    if (thumbs.length < 2) return;
    var main = gallery.querySelector("[data-gallery-main]");
    var link = gallery.querySelector("[data-gallery-link]");
    var count = gallery.querySelector("[data-gallery-count]");
    var current = 0;

    function show(i) {
      current = (i + thumbs.length) % thumbs.length;
      var src = thumbs[current].getAttribute("href");
      main.src = src;
      main.alt = "Photo " + (current + 1) + " of " + thumbs.length;
      link.href = src;
      count.textContent = current + 1 + " / " + thumbs.length;
      thumbs.forEach(function (t, j) {
        t.classList.toggle("is-active", j === current);
        if (j === current) t.setAttribute("aria-current", "true");
        else t.removeAttribute("aria-current");
      });
      thumbs[current].scrollIntoView({ block: "nearest", inline: "nearest" });
    }

    gallery.addEventListener("click", function (ev) {
      var step = ev.target.closest("[data-gallery-step]");
      if (step) return show(current + Number(step.dataset.galleryStep));
      var thumb = ev.target.closest("[data-gallery-thumb]");
      if (!thumb) return;
      ev.preventDefault();
      show(thumbs.indexOf(thumb));
    });

    document.addEventListener("keydown", function (ev) {
      if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
      if (ev.target.closest("input, textarea, select, [contenteditable]")) return;
      ev.preventDefault();
      show(current + (ev.key === "ArrowLeft" ? -1 : 1));
    });

    var startX = null;
    gallery.addEventListener("touchstart", function (ev) { startX = ev.touches[0].clientX; }, { passive: true });
    gallery.addEventListener("touchend", function (ev) {
      if (startX === null) return;
      var dx = ev.changedTouches[0].clientX - startX;
      startX = null;
      if (Math.abs(dx) > 40) show(current + (dx < 0 ? 1 : -1));
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-gallery]").forEach(init);
  });
})();
