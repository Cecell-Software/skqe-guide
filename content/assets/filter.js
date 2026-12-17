(function () {
  "use strict";
  var table = document.querySelector("table.codes");
  if (!table) { return; }
  var text = document.querySelector(".rowfilter");
  var tier = document.querySelector(".tierfilter");
  var count = document.querySelector(".filter .count");
  var rows = Array.prototype.slice.call(table.tBodies[0].rows);
  function apply() {
    var words = text.value.trim().toLowerCase().split(/\s+/), shown = 0;
    rows.forEach(function (r) {
      var all = r.textContent.toLowerCase();
      var ok = (tier.value === "" || r.getAttribute("data-tier") === tier.value) &&
        words.every(function (w) { return all.indexOf(w) >= 0; });
      r.hidden = !ok;
      if (ok) { shown += 1; }
    });
    count.textContent = shown + " of " + rows.length;
  }
  text.addEventListener("input", apply);
  tier.addEventListener("change", apply);
  apply();
})();
