(function () {
  "use strict";
  Array.prototype.forEach.call(document.querySelectorAll("table.sortable"), function (table) {
    var body = table.tBodies[0];
    var compare = new Intl.Collator("en", { numeric: true }).compare;
    var buttons = table.tHead.querySelectorAll("button");
    Array.prototype.forEach.call(buttons, function (button) {
      button.addEventListener("click", function () {
        var col = +button.getAttribute("data-col");
        var th = button.parentNode;
        var down = th.getAttribute("aria-sort") === "ascending";
        Array.prototype.forEach.call(buttons, function (b) { b.parentNode.removeAttribute("aria-sort"); });
        th.setAttribute("aria-sort", down ? "descending" : "ascending");
        var rows = Array.prototype.map.call(body.rows, function (r) { return [r.cells[col].textContent, r]; });
        rows.sort(function (a, b) { return down ? compare(b[0], a[0]) : compare(a[0], b[0]); });
        var all = document.createDocumentFragment();
        rows.forEach(function (r) { all.appendChild(r[1]); });
        body.appendChild(all);
      });
    });
  });
})();
