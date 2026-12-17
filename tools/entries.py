"""The encyclopedia pages: an entry per record type and per field signature, a page per data type and the page
that explains the pattern language. Data: data/patterns.json, data/pattern_examples.json,
data/record_names.csv, data/record_counts.csv, data/entry_notes.csv, content/constructs.json,
content/datatypes.json, and what the field pages already use."""
import collections
import csv
import json
import os
import re

from build import (ROOT, SKQE_W_RELEASE_NOTE, badge, code_block, esc, natural, para, record_names, report, table)
from constructs import constructs
from fieldpages import (FIELD_NOTES, NEXT_RELEASE_NAMES, Fields, anchor, display_words, evidence_line, field_url,
                        kind_slug, reference_condition, sentence_of, shown, sig_slug)

# what a --pilot build writes as encyclopedia pages; --encyclopedia writes all of them
PILOT = {"rt": {"WEAP"}, "fs": {"WEAP.DNAM", "WEAP.FULL", "NPC_.ACBS", "REFR.NAME", "PERK.DATA"},
         "datatypes": {"formid", "lstring"}, "codes": {"F-REFR-001"}}
TARGETS = re.compile(r"(?:(v is None or )|(v is not None and ))?target_type\(v\) in \{([^}]*)\}")
# one line per kind of check, for the Errors tables: what is wrong, not what would be right
ERROR_WORDS = {
    "ck_range": "value out of range", "game_range": "value outside what the game takes",
    "sentinel": "special value used wrongly", "enum": "unknown choice", "flags_known_bits": "unknown flag bits",
    "truncation": "value too large or too long, gets cut off", "cross_record": "wrong or missing reference",
    "cross_field": "disagrees with another value", "persistence": "Persistent flag missing or misplaced",
    "assert": "wrong size, count or shape", "default_when_absent": "default value",
}
_DATATYPES = {}


def read(name):
    with open(os.path.join(ROOT, "data", name), encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return json.load(f)


def load_datatypes():
    """slug -> [title, the catalog's type names, what makes it different]"""
    if not _DATATYPES:
        _DATATYPES.update(load("content", "datatypes.json"))
    return _DATATYPES


def datatype_of(kind):
    """The data type page a layout row's type belongs to, or None for bytes that are not read."""
    if kind.startswith("flags "):
        return "flags"
    if kind.startswith("packed ") or ", bit" in kind:
        return "bit-fields"
    for slug, (_, types, _) in load_datatypes().items():
        if kind in types:
            return slug
    if kind in ("skipped", "value_ref"):
        return None
    raise SystemExit("no data type page covers " + kind)


def pretty(node, indent=0):
    """A pattern as JSON, one member per line where it does not fit."""
    text = json.dumps(node, ensure_ascii=True)
    if len(text) + indent <= 76 or not isinstance(node, (list, dict)) or not node:
        return text
    pad = " " * (indent + 2)
    if isinstance(node, list):
        inner = [pretty(x, indent + 2) for x in node]
        brackets = "[]"
    else:
        inner = ["%s: %s" % (json.dumps(k), pretty(v, indent + 2)) for k, v in node.items()]
        brackets = "{}"
    return brackets[0] + "\n" + ",\n".join(pad + x for x in inner) + "\n" + " " * indent + brackets[1]


def toc(parts):
    """parts: (id, title, body). The table of contents and the sections that have something in them."""
    parts = [p for p in parts if p[2]]
    links = "".join('<li><a href="#%s">%s</a></li>' % (i, t) for i, t, _ in parts)
    return ['<nav class="toc" aria-label="Contents"><ul>%s</ul></nav>' % links] + [
        '<section id="%s"><h2>%s</h2>\n%s\n</section>' % (i, t, body) for i, t, body in parts]


class Encyclopedia(Fields):
    def __init__(self, data, catalog, codes, evidence_path, pick):
        super().__init__(data, catalog, codes, evidence_path)
        self.pick = pick            # None: plain field pages; "all"; or {"rt": set, "fs": set, ...}
        self.names = record_names()
        self.notes = {r["key"]: r["text"] for r in read("entry_notes.csv")}
        self.patterns = load("data", "patterns.json")
        self.examples = load("data", "pattern_examples.json")
        self.counts = collections.defaultdict(list)
        for r in read("record_counts.csv"):
            self.counts[r["record_type"]].append((r["plugin"], int(r["records"])))

    def picked(self, what, key):
        return self.pick is not None and (self.pick == "all" or key in self.pick[what])

    def has_datatype(self, slug):
        return self.picked("datatypes", slug)

    def type_ref(self, up, rt, name=True):
        if rt not in self.types:
            return esc(rt)
        label = "%s - %s" % (rt, self.names[rt]) if name else rt
        return '<a href="%sfields/%s/index.html">%s</a>' % (up, rt, esc(label))

    def datatype_ref(self, up, slug, text=None):
        text = esc(text or slug)
        if not self.has_datatype(slug):
            return text
        return '<a href="%sdatatypes/%s/index.html">%s</a>' % (up, slug, text)

    def types_of(self, key):
        """data type -> the paths of this subrecord's values that have it."""
        out = collections.OrderedDict()
        for row in self.subs[key]["rows"]:
            slugs = [datatype_of(row["t"])]
            if row["p"]:
                options, bits, _, _ = self.lists(key, row)
                if options and row["t"] != "fourcc":
                    slugs.append("enum")
                if bits:
                    slugs.append("flags")
            for slug in dict.fromkeys(slugs):
                if slug:
                    paths = out.setdefault(slug, [])
                    if row["p"] and row["p"] not in paths:
                        paths.append(row["p"])
        return out

    # ---- the field signature entry ----------------------------------------------------------

    def description(self, key):
        if key in self.notes:
            return para(self.notes[key])
        self.undescribed.append(key)
        return para("Purpose not yet described.", "todo")

    def what_it_is(self, key, up):
        others = [k for k in self.same[key] if k != key]
        same = ""
        if others:
            same = "<p>The same layout and values are in %s.</p>" % ", ".join(
                '<a href="%s%s">%s</a>' % (up, field_url(*k.split(".", 1)), k.split(".", 1)[0]) for k in others)
        return self.description(key) + self.facts(key, up) + same

    def pattern_part(self, key, up):
        if key not in self.patterns:
            return ""
        return (code_block(pretty(self.patterns[key]))
                + '<p class="note">How to read it: <a href="%spatterns/index.html">patterns</a>.</p>' % up)

    def data_type_part(self, key, up, have_id):
        rows, notes = [], []
        for r in self.subs[key]["rows"]:
            cond = list(r["c"])
            if r["r"]:
                start = ""
                if r.get("a"):
                    start = (", which starts at +%d of each outer entry" if "[n]" in r["r"][:-3]
                             else ", which starts at byte %d") % r["a"]
                cond.insert(0, "in each entry of %s (%s)%s" % (shown(r["r"]), r.get("n", ""), start))
            offset = "varies" if r["o"] is None else ("+%d" % r["o"] if r["r"] else str(r["o"]))
            slug = datatype_of(r["t"])
            kind = self.datatype_ref(up, slug, r["t"]) if slug else esc(r["t"])
            if r["p"]:
                options, bits, _, _ = self.lists(key, r)
                extra = []
                if r["t"].startswith("enum") or (options and r["t"] != "fourcc"):
                    extra.append("enum")
                if bits and slug != "flags":
                    extra.append("flags")
                if extra:
                    kind += " (%s)" % ", ".join(self.datatype_ref(up, s) for s in extra)
            name = shown(r["p"]) if r["p"] else ""
            field = "<code>%s</code>" % esc(name) if r["p"] else ""
            if r["l"] and not name.endswith(r["l"]):
                field = (field + " " if field else "") + esc(r["l"])
            ident = ""
            if r["p"] and anchor(r["p"]) not in have_id:
                have_id.add(anchor(r["p"]))
                ident = ' id="%s"' % anchor(r["p"])
            rows.append("<tr%s><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                ident, offset, "varies" if r["s"] is None else r["s"], kind, field, esc("; ".join(cond))))
            if r.get("d"):
                notes.append("%s: %s. The stored value is unchanged." % (name, display_words(r["d"])))
        text = ("Offsets and sizes are in bytes, from the start of the record header." if key.endswith("Record Header")
                else "Offsets and sizes are in bytes, from the start of the subrecord's data; +n counts from the "
                     "start of an entry of a list.")
        parts = [para(text, "note"), table(["Offset", "Size", "Type", "Field", "Condition"], rows, "layout")]
        parts += [para("Display form of " + n, "note") for n in dict.fromkeys(notes)]
        return "\n".join(parts)

    def facts_of_rule(self, key, path, rule, place, up):
        """The rule said as a fact about the data, or "" when the name tables already say it."""
        when = " This applies only %s." % place["when"] if place.get("when") else ""
        m = TARGETS.fullmatch(rule["expr"])
        if m:
            found = re.findall(r"'([A-Z0-9_]{4})'", m.group(3))
            empty = " It may be empty (00000000)." if m.group(1) else " It must not be empty." if m.group(2) else ""
            rows = self.leaves(key).get(path, [])
            arm = reference_condition(rows, rule["path"]) if rows else ""
            lead = "Accepted record types" + (" (%s)" % arm if arm else "")
            tail = (empty + when).strip()
            return '<p>%s:</p><ul class="types wide targets">%s</ul>%s' % (
                esc(lead), "".join("<li>%s</li>" % self.type_ref(up, t) for t in found),
                "<p>%s</p>" % esc(tail) if tail else "")
        sentence = re.sub(r"^it must ", "Must ", rule["expect"])
        sentence = sentence[0].upper() + sentence[1:] + ("" if sentence.endswith(".") else ".")
        if rule["kind"] in ("enum", "flags_known_bits"):
            block = self.accepted_block(key, path, rule, place, up)
            if not block:
                return ""
            return para(sentence + when) + re.sub(r"<p><a href=.*?</a> accepts:.*?</p>", "", block, count=1)
        return para(sentence + when)

    def valid_part(self, key, up, have_id):
        by_path = collections.defaultdict(list)
        for rule, place in sorted(self.checks.get(key, []), key=lambda x: natural(self.codes[x[0]["id"]])):
            path = None if key.endswith(".Record Header") else self.rule_row(key, rule, place)
            fact = self.facts_of_rule(key, path, rule, place, up)
            if fact and fact not in by_path[path]:
                by_path[path].append(fact)
        parts = list(by_path.get(None, []))
        unlimited = []
        for path, rows in self.leaves(key).items():
            self.leaf_count += 1
            blocks = []
            variants = collections.OrderedDict()
            for r in rows:
                options, bits, _, _ = self.lists(key, r)
                variants.setdefault(json.dumps([r["t"], options, bits]), [r, []])[1].append("; ".join(r["c"]))
            for r, conditions in variants.values():
                tables = self.value_tables(key, r, up)
                if tables:
                    when = " / ".join(c for c in dict.fromkeys(conditions) if c)
                    if when and len(variants) > 1:
                        tables = para(when[0].upper() + when[1:] + ":") + tables
                    blocks.append(tables)
            if key.endswith(".CTDA") and path == "CTDA.func_idx":
                blocks.append('<p>The number names a condition function from the <a href="%sfunctions/index.html">'
                              'list of condition functions</a>.</p>' % up)
            if (key, path) in FIELD_NOTES:
                blocks.append(para(FIELD_NOTES[(key, path)], "note"))
            if any(self.value_link(key, r["p"]) for r in rows):
                blocks.append(para(NEXT_RELEASE_NAMES, "note"))
            blocks += by_path.get(path, [])
            blocks += [evidence_line(e) for e in self.evidence.get((key, path), []) if e["source"] == "corpus"]
            if blocks:
                label = " / ".join(dict.fromkeys(r["l"] for r in rows if r["l"]))
                head = "<code>%s</code>" % esc(shown(path))
                if label and not shown(path).endswith(label):
                    head += " " + esc(label)
                have_id.add(anchor(path))
                parts.append('<h3 id="%s">%s</h3>\n%s' % (anchor(path), head, "\n".join(blocks)))
            else:
                unlimited.append("<code>%s</code>" % esc(shown(path)))
        # what the base masters hold, stated for a list or the subrecord as a whole
        for (of, path), found in sorted(self.evidence.items()):
            if of == key and path not in self.leaves(key):
                parts += [evidence_line(e) for e in found if e["source"] == "corpus"]
        if unlimited and parts:
            parts.append("<p>No limit or list of names is recorded for: %s.</p>" % ", ".join(unlimited))
        return "\n".join(parts)

    def behaviour_part(self, key):
        items = []
        lists = [p for p in self.lists_of(key) if p not in self.leaves(key)]
        for path in [""] + lists + list(self.leaves(key)):
            for e in self.evidence.get((key, path), []):
                if e["source"] == "corpus":
                    continue
                name = shown(path) if path else "The subrecord as a whole"
                if path in lists:
                    name += " (the list)"
                items.append('<li data-path="%s"><code>%s</code>: %s</li>' % (esc(path), esc(name),
                                                                             esc(sentence_of(e))))
        if items:
            return '<ul class="evidence">%s</ul>' % "".join(dict.fromkeys(items))
        if key.endswith((".EDID", ".VMAD")):
            return ('<p>No test result for this record type is stated here. See <a href="../../../about/index.html">'
                    'About</a> for behaviour inferred from similar fields.</p>')
        return para("Nothing has been recorded about what the Creation Kit does with this field.")

    def error_rows(self, key, found, up):
        seen = {}
        for rule, place in found:
            seen.setdefault(rule["id"], (rule, place))
        rows = []
        for rule, place in sorted(seen.values(), key=lambda x: (-x[0]["tier"], natural(self.codes[x[0]["id"]]))):
            sig = place["key"].split(".", 1)[1]
            path = None if sig == "Record Header" else self.rule_row(place["key"], rule, place)
            where = shown(path) if path else sig
            if place["key"] != key:
                where = "%s %s" % (place["key"].split(".")[0], where)
            rows.append("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                badge(rule["tier"], rule["settled"]), esc("%s: %s" % (where, ERROR_WORDS[rule["kind"]])),
                self.check_link(rule, place, up)))
        return rows

    def errors_part(self, key, up):
        rows = self.error_rows(key, self.checks.get(key, []) + self.read_by.get(key, []), up)
        return table(["Severity", "Error", "Code"], rows, "errors") if rows else ""

    def field_entry(self, site, key):
        rt, sig = key.split(".", 1)
        rel = field_url(rt, sig)
        up = "../" * rel.count("/")
        display = self.subs[key].get("display") or ("record header" if sig == "Record Header" else "unnamed")
        title = "%s %s - %s" % (rt, shown(sig), display)
        have_id = set()
        valid = self.valid_part(key, up, have_id)       # first: its headings carry the value anchors
        read_it = re.sub(r"^<section><h2>Read it with SkQE</h2>|</section>$", "", self.read_section(key))
        body = ["<h1>%s</h1>" % esc(title),
                '<p class="note">A field signature of %s.</p>' % self.type_ref(up, rt)]
        body += toc([("what", "What it is", self.what_it_is(key, up)),
                     ("pattern", "Pattern", self.pattern_part(key, up)),
                     ("data-type", "Data type", self.data_type_part(key, up, have_id)),
                     ("valid-data", "Valid Data", valid),
                     ("behaviour", "What the Creation Kit and the game do", self.behaviour_part(key)),
                     ("errors", "Errors", self.errors_part(key, up)),
                     ("read", "Read it with SkQE", read_it)])
        body.append(report("%s %s" % (rt, shown(sig)), up))
        site.page(rel, title, "\n".join(body), description="%s: layout, valid data and errors." % title)

    # ---- the record type entry --------------------------------------------------------------

    def references(self):
        """(record type, signature) -> the record types its FormIDs may point at."""
        out = collections.defaultdict(set)
        for key, found in self.checks.items():
            rt, sig = key.split(".", 1)
            for rule, _ in found:
                m = re.search(r"target_type\(v\) in \{([^}]*)\}", rule["expr"])
                if m:
                    out[(rt, sig)].update(re.findall(r"'([A-Z0-9_]{4})'", m.group(1)))
        return out

    def type_entry(self, site, rt, check_types):
        up = "../../"
        order = collections.defaultdict(list)
        for o in self.data["order"].get(rt, []):
            order[o[0]].append(o)
        sigs = sorted(self.types[rt], key=lambda s: (s != "Record Header",
                                                     min(o[1] for o in order[s]) if s in order else 10 ** 6, s))
        rows = []
        for sig in sigs:
            key = rt + "." + sig
            found = order.get(sig, [])
            always = "yes" if sig == "Record Header" or any(o[3] for o in found) else "no"
            kinds = ", ".join(self.datatype_ref(up, s) for s in self.types_of(key))
            rows.append('<tr><td>%s</td><td><a href="%s/index.html">%s</a></td><td>%s</td><td>%s</td><td>%s</td>'
                        '<td>%s</td></tr>' % (", ".join(map(str, sorted({o[1] for o in found}))), sig_slug(sig),
                                              esc(shown(sig)), esc(self.subs[key].get("display", "")), always,
                                              "yes" if self.subs[key].get("multi") else "no", kinds))
        signatures = (para("In the order the Creation Kit writes them; those without a position are not in SkQE's "
                           "write order. Required means always present.", "note")
                      + table(["Order", "Signature", "Name", "Required", "Repeats", "Data type"], rows, "subs"))

        into, out = collections.defaultdict(set), collections.defaultdict(set)
        for (other, sig), targets in self.references().items():
            if rt in targets:
                into[other].add(sig)
            if other == rt:
                for t in targets:
                    out[t].add(sig)
        parts = []
        for heading, found, column in (("Records that refer to it", into, "Through their"),
                                       ("Records it refers to", out, "Through its")):
            lines = []
            for other in sorted(found):
                links = ", ".join(
                    '<a href="%s%s">%s</a>' % (up, field_url(other if found is into else rt, s), esc(shown(s)))
                    for s in sorted(found[other]))
                lines.append("<tr><td>%s</td><td>%s</td></tr>" % (self.type_ref(up, other), links))
            body = table(["Record type", column], lines, "refs") if lines else para("None recorded.")
            parts.append("<h3>%s</h3>\n%s" % (heading, body))
        parts.append(para("Only fields whose accepted record types SkQE records are counted.", "note"))

        facts = []
        total = self.counts.get(rt, [])
        if total:
            facts.append(para("Records in the five base masters: %s." % ", ".join(
                "%s in %s" % (format(n, ","), plugin) for plugin, n in total)))
        kind = rt.lower() + "_head"
        if kind in self.data["flags"]:
            facts.append('<p>Record flags with a name, from the <a href="%sflags/%s/index.html">list %s</a>:</p>'
                         % (up, kind_slug(kind), esc(kind)))
            facts.append(table(["Bit", "Mask", "Name"], [
                "<tr><td>%d</td><td>0x%X</td><td>%s</td></tr>" % (n, 1 << n, esc(t))
                for n, t in self.data["flags"][kind]]))
        header = self.checks.get(rt + ".Record Header", [])
        if any(r["kind"] == "persistence" for r, _ in header):
            facts.append(para("Some records of this type need the Persistent flag (0x400); the reasons are the "
                              "PERSIST codes under Errors."))
        errors = []
        if header:
            errors.append(para("Errors of the record as a whole. Errors of one value are on its field signature's "
                               "entry."))
            errors.append(table(["Severity", "Error", "Code"],
                                self.error_rows(rt + ".Record Header", header, up), "errors"))
        if rt in check_types:
            errors.append('<p><a href="%stypes/%s/index.html">All checks on %s records</a></p>' % (up, rt, rt))

        title = "%s - %s" % (rt, self.names[rt])
        what = (self.description(rt)
                + table(["", ""], ["<tr><th>Signature</th><td><code>%s</code></td></tr>" % rt,
                                   "<tr><th>Name</th><td>%s</td></tr>" % esc(self.names[rt]),
                                   "<tr><th>Field signatures</th><td>%d</td></tr>" % len(sigs)], "kv"))
        body = ["<h1>%s</h1>" % esc(title), '<p class="note">A record type.</p>']
        body += toc([("what", "What it is", what), ("signatures", "Field signatures", signatures),
                     ("references", "References", "\n".join(parts)),
                     ("facts", "Record facts", "\n".join(facts)), ("errors", "Errors", "\n".join(errors))])
        body.append(report(rt, up))
        site.page("fields/%s/index.html" % rt, title, "\n".join(body),
                  description="%s records: field signatures, references and errors." % title)

    # ---- data types and patterns --------------------------------------------------------------

    def example_block(self, up, token):
        e = self.examples.get(token)
        if not e:
            return ""
        rt, sig = e["key"].split(".", 1)
        record = e["record"] + (" (%s)" % e["edid"] if e["edid"] else "")
        hexed = " ".join(e["hex"][i:i + 2] for i in range(0, len(e["hex"]), 2))
        if e["size"] * 2 > len(e["hex"]):
            hexed += " ..."
        rows = ["<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            esc(path or "(the value)"), offset, size, esc(str(value) if value != "" else "(empty)"))
            for path, offset, size, value in e["values"]]
        if e["values_total"] > len(e["values"]):
            rows.append('<tr><td colspan="4">and %d more</td></tr>' % (e["values_total"] - len(e["values"])))
        lines = pretty(self.patterns[e["key"]]).split("\n")
        if len(lines) > 24:
            lines = lines[:24] + ["  ..."]
        return ('<p><a href="%s%s">%s %s</a> of %s, %d bytes.</p>\n%s\n<p>Bytes:</p>\n%s\n%s'
                % (up, field_url(rt, sig), rt, esc(shown(sig)), esc(record), e["size"], code_block("\n".join(lines)),
                   code_block(hexed), table(["Value", "Offset", "Size", "Decoded"], rows, "example")))

    def datatype_page(self, site, slug):
        up = "../../"
        title, types, about = load_datatypes()[slug]
        rows = []
        for key in sorted(self.subs):
            paths = self.types_of(key).get(slug)
            if paths is None:
                continue
            rt, sig = key.split(".", 1)
            # a value inside script data has only positions in its path: its name says more
            labels = {r["p"]: r["l"] for r in self.subs[key]["rows"] if r["p"] and r["l"]}
            values = []
            for p in paths:
                tail = shown(p)[len(shown(sig)):].lstrip(".")
                if tail.startswith("[") and labels.get(p):
                    tail = labels[p]
                values.append(tail or "(the value)")
            names = ", ".join(dict.fromkeys(values))
            if len(names) > 90:
                names = names[:90].rsplit(",", 1)[0] + ", and more"
            rows.append('<tr><td>%s %s</td><td><a href="%s%s#data-type">%s %s</a></td><td>%s</td></tr>'
                        % (rt, esc(self.names[rt]), up, field_url(rt, sig), rt, esc(shown(sig)), esc(names)))
        heads = "".join('<th><button type="button" data-col="%d">%s</button></th>' % (i, t)
                        for i, t in enumerate(("Record type", "Field", "Values")))
        listing = ('<details class="all"><summary>Every field signature with this data type (%d)</summary>\n'
                   '<table class="sortable"><thead><tr>%s</tr></thead><tbody>\n%s\n</tbody></table></details>'
                   % (len(rows), heads, "\n".join(rows)))
        tokens = {"enum": ["key:enum"], "flags": ["type:bitfield"], "bit-fields": ["type:packed"]}.get(
            slug, ["type:" + kind for kind in types])
        example = next((b for b in (self.example_block(up, t) for t in tokens) if b), "") or para(
            "No example bytes: the only field of this type is in the plugin header, which skqe-w show does not list.")
        body = ["<h1>%s</h1>" % esc(title), '<p class="note">A data type.</p>',
                "<section><h2>What makes it different</h2>\n%s\n</section>" % "".join(para(p) for p in about),
                "<section><h2>Example</h2>\n%s\n</section>" % example,
                "<section><h2>Where it is used</h2>\n%s\n</section>" % listing]
        site.page("datatypes/%s/index.html" % slug, "%s data type" % title, "\n".join(body), ("sort.js",),
                  "The %s data type in Skyrim SE plugins and every field that has it." % title)

    def pattern_page(self, site):
        up = "../"
        explain = load("content", "constructs.json")
        used = constructs(self.patterns)
        missing = sorted(set(used) - set(explain))
        if missing:
            raise SystemExit("content/constructs.json does not explain: %s" % ", ".join(missing))
        groups = [("value", "Value types"), ("layout", "Order and grouping"), ("lists", "Lists and counts"),
                  ("choice", "Unions and conditions"), ("names", "Names and notes")]
        intro = [para("SkQE's catalog says how each subrecord is laid out with one pattern, written in JSON. A pattern "
                      "is a value type's name, a list [ ... ] of patterns, or an object whose \"t\" names a value type "
                      "or a construct."),
                 para("Each example below is a subrecord of a record in one of the five base masters: its pattern, "
                      "its bytes as stored, and what they decode to. Long patterns, byte runs and value lists are "
                      "cut short."),
                 para("The bytes were read with skqe-w show. " + SKQE_W_RELEASE_NOTE, "release")]
        order = list(explain)
        parts = []
        for group, heading in groups:
            blocks = []
            for token in sorted((t for t in used if explain[t][0] == group), key=order.index):
                _, title, text = explain[token]
                head = esc(title)
                if group == "value":
                    slug = datatype_of(token.split(":", 1)[1])
                    head = self.datatype_ref(up, slug, title)
                    text = text or load_datatypes()[slug][2][0]
                example = self.example_block(up, token) or para(
                    "No example bytes: its only use is in the plugin header, which skqe-w show does not list.", "note")
                blocks.append("<h3>%s</h3>\n%s\n%s" % (head, para(text), example))
            parts.append((group, heading, "\n".join(blocks)))
        body = ["<h1>Patterns</h1>"] + intro + toc(parts)
        site.page("patterns/index.html", "Patterns", "\n".join(body),
                  description="The pattern language of SkQE's catalog, with a real example of every value type.")
