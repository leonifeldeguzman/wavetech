(function () {
  var card = document.querySelector(".um-fit"), box = card.querySelector(".table-responsive");
  function fit() {
    var top = box.getBoundingClientRect().top + window.scrollY;
    var below = card.getBoundingClientRect().bottom - box.getBoundingClientRect().bottom;
    var pad = parseFloat(getComputedStyle(card.parentElement).paddingBottom) || 0;
    box.style.setProperty("--fit", Math.max(240, window.innerHeight - top - below - pad) + "px");
  }
  window.addEventListener("resize", fit); window.addEventListener("load", fit); fit();
})();
