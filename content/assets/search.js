(function () {
  "use strict";
  var form = document.getElementById("jump");
  var input = document.getElementById("q");
  var hits = document.getElementById("hits");
  var root = document.body.getAttribute("data-root") || "";
  var loading = {}, waiting = {};

  // the index is in two script files, fetched on first use (works from a server and from a folder):
  // the codes, and the field pages, lists and functions (not needed for a code such as ENUM-0001)
  function withFile(name, variable, then) {
    if (window[variable]) { then(window[variable]); return; }
    (waiting[variable] = waiting[variable] || []).push(then);
    if (loading[variable]) { return; }
    loading[variable] = true;
    var s = document.createElement("script");
    s.src = root + "assets/" + name;
    s.onload = function () { waiting[variable].splice(0).forEach(function (f) { f(window[variable]); }); };
    document.head.appendChild(s);
  }

  function withIndex(then) {
    withFile("search-index.js", "SKQE_INDEX", function (codes) {
      if (/^[a-z]+-[0-9]/i.test(input.value.trim())) { then(codes); return; }
      withFile("search-fields.js", "SKQE_FIELDS", function (fields) { then(codes.concat(fields)); });
    });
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
        a.textContent = e[0] + (e[2] ? " (" + e[2] + ") " : " ") + e[4].slice(0, 110);
        li.appendChild(a);
        hits.appendChild(li);
      });
      if (input.value.trim() && (found.length > 40 || !found.length)) {
        var more = document.createElement("li"), span = document.createElement("span");
        span.textContent = found.length ? (found.length - 40) + " more; type more to narrow" : "Nothing matches";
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
