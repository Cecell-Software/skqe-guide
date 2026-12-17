(function () {
  "use strict";
  var form = document.getElementById("jump");
  var input = document.getElementById("q");
  var hits = document.getElementById("hits");
  var root = document.body.getAttribute("data-root") || "";
  var loading = false, waiting = [];

  // the index is one script file, fetched on first use (works from a server and from a folder)
  function withIndex(then) {
    if (window.SKQE_INDEX) { then(window.SKQE_INDEX); return; }
    waiting.push(then);
    if (loading) { return; }
    loading = true;
    var s = document.createElement("script");
    s.src = root + "assets/search-index.js";
    s.onload = function () { waiting.splice(0).forEach(function (f) { f(window.SKQE_INDEX); }); };
    document.head.appendChild(s);
  }

  function find(index, text) {
    var t = text.trim().toLowerCase();
    if (!t) { return []; }
    var exact = [], start = [], rest = [];
    var words = t.split(/\s+/);
    index.forEach(function (e) {
      var code = e[0].toLowerCase(), old = e[2].toLowerCase();
      if (code === t || old === t) { exact.push(e); return; }
      if (code.indexOf(t) === 0 || old.indexOf(t) === 0) { start.push(e); return; }
      var all = (code + " " + old + " " + e[4]).toLowerCase();
      if (words.every(function (w) { return all.indexOf(w) >= 0; })) { rest.push(e); }
    });
    return exact.concat(start, rest);
  }

  function show() {
    withIndex(function (index) {
      var found = find(index, input.value);
      hits.textContent = "";
      found.slice(0, 40).forEach(function (e) {
        var li = document.createElement("li"), a = document.createElement("a");
        a.href = root + e[1];
        a.textContent = e[0] + " (" + e[2] + ") " + e[4].slice(0, 110);
        li.appendChild(a);
        hits.appendChild(li);
      });
      if (input.value.trim() && (found.length > 40 || !found.length)) {
        var more = document.createElement("li"), span = document.createElement("span");
        span.textContent = found.length ? (found.length - 40) + " more; type more to narrow" : "No code matches";
        more.appendChild(span);
        hits.appendChild(more);
      }
      hits.hidden = !hits.firstChild;
    });
  }

  input.addEventListener("input", show);
  input.addEventListener("keydown", function (ev) { if (ev.key === "Escape") { hits.hidden = true; } });
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    withIndex(function (index) {
      var found = find(index, input.value);
      if (found.length) { window.location.href = root + found[0][1]; } else { show(); }
    });
  });
})();
