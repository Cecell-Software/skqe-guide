"""Fail when a built site says something twice, leaves a FormID value without its record types, says no record
type is recorded where the catalogue or the Creation Kit survey has one, or states what the five base masters
contradict without saying so.

usage: python tools/check_pages.py [--site site]
           [--released-db <db> --released-skqe <skqe.exe> --skqe-w <skqe-w.exe> --data <game Data>]

Without the four database arguments only the pages are checked. With them the base masters are counted again
here (data/base_masters.json is not trusted): the database is one the released skqe built from them alone.
"""
import argparse
import collections
import csv
import html
import json
import os
import re
import sys

import basecount

ROOT = basecount.ROOT
MAIN = re.compile(r"<main>(.*?)</main>", re.S)
UNRESTRICTED = "records no restriction on the record type"
PLACED = ("ACHR", "PARW", "PBAR", "PBEA", "PCON", "PFLA", "PGRE", "PHZD", "PMIS", "REFR")
BLOCK_TAGS = re.compile(r"</?(?:p|li|ul|ol|h[1-6]|div|section|nav|tr|details|summary)\b[^>]*>")
TARGETS = re.compile(r'<ul class="types wide targets">(.*?)</ul>', re.S)


def plain(fragment):
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def sentences(fragment):
    """The sentences of the running text: tables, code and lists of record types aside."""
    fragment = re.sub(r"<table.*?</table>|<pre>.*?</pre>|" + TARGETS.pattern, " ", fragment, flags=re.S)
    out = []
    for chunk in BLOCK_TAGS.split(fragment):
        for part in re.split(r"(?<=[.!?])\s+(?=[A-Z])", plain(chunk).strip()):
            part = part.strip().rstrip(".:").lower()
            if len(part) > 3:
                out.append(part)
    return out


def twice(items):
    return [k for k, n in collections.Counter(items).items() if n > 1]


def rows_of(table_html):
    return re.findall(r"<tr[^>]*>(.*?)</tr>", table_html.split("<tbody>", 1)[-1], re.S)


def section(text, name):
    m = re.search(r'<section id="%s">(.*?)</section>' % name, text, re.S)
    return m.group(1) if m else ""


class Check:
    def __init__(self, site):
        self.site = site
        self.bad = collections.defaultdict(list)    # class of fault -> [(page, what)]
        self.data = basecount.fields_data()
        with open(os.path.join(ROOT, "data", "record_names.csv"), encoding="utf-8", newline="") as f:
            self.names = {r["record_type"]: r["name"] for r in csv.DictReader(f)}

        with open(os.path.join(ROOT, "data", "catalog.json"), encoding="utf-8") as f:
            catalog = json.load(f)
        # an information-level check never "is reported when this is not true" as a fault
        with open(os.path.join(ROOT, "data", "check_codes.csv"), encoding="utf-8", newline="") as f:
            code_of = {r["old_id"]: r["code"] for r in csv.DictReader(f)}
        self.info_codes = {code_of[r["id"]] for r in catalog["rules"]
                           if r["severity"] == "info" and r["status"] != "off" and r["id"] in code_of}
        # what the catalogue records: (subrecord key, path) -> record types, from SkQE's editor ...
        self.described = {tuple(k.split("|", 1)): set(v) for k, v in self.data["targets"].items()}
        # ... and from its checks (the values they restrict, by name)
        self.restricted = collections.defaultdict(set)
        for rule in catalog["rules"]:
            found = re.findall(r"target_type\(v\)[^}]*?(?:in \{([^}]*)\}|== '([A-Z0-9_]{4})')", rule["expr"])
            if rule["status"] == "off" or not found:
                continue
            for place in rule["places"]:
                for name in place["fields"]:
                    self.restricted[(place["key"], name)].update(
                        re.findall(r"[A-Z0-9_]{4}", "".join(a or b for a, b in found)))
        with open(os.path.join(ROOT, "data", "check_targets.csv"), encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                self.restricted[(r["key"], r["path"])].update(r["types"].split())
        # what the Creation Kit survey has, where the catalogue has nothing
        self.survey = collections.defaultdict(list)
        with open(os.path.join(ROOT, "data", "field_evidence_public.csv"), encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if r["source"] == "ck_types":
                    self.survey[(r["record_type"] + "." + r["sig"], r["path"])].append(r)

    def fail(self, kind, page, what):
        self.bad[kind].append((page, what))

    def pages(self):
        for folder, _, names in os.walk(self.site):
            for n in names:
                if n.endswith(".html"):
                    path = os.path.join(folder, n)
                    with open(path, encoding="utf-8") as f:
                        yield os.path.relpath(path, self.site).replace("\\", "/"), f.read()

    def read(self, rel):
        with open(os.path.join(self.site, *rel.split("/")), encoding="utf-8") as f:
            return f.read()

    # ---- what the pages alone show --------------------------------------------------------

    def formid_values(self, key, text, rel):
        """Every FormID value says which record types it accepts."""
        paths = []
        for row in rows_of(section(text, "data-type")):
            cells = re.findall(r"<td>(.*?)</td>", row, re.S)
            name = re.match(r"<code>(.*?)</code>", cells[3]) if len(cells) == 5 else None
            if name and plain(cells[2]).split(" (")[0] == "formid":
                paths.append(plain(name.group(1)))
        blocks = dict(basecount.valid_blocks(text))
        listed = set()
        for found in re.findall(r'<p class="types-any" data-paths="([^"]*)"', text):
            listed.update(html.unescape(found).split(" "))
        for path in dict.fromkeys(paths):
            said = blocks.get(path, "")
            if path not in listed and not re.search(r'Accepted record types|class="ck-types"|types-by-function|'
                                                    r'class="types-any"', said):
                self.fail("formid without accepted types", rel, path)
            if said and "Accepted record types" in said and path in listed:
                self.fail("formid without accepted types", rel, "listed and unrestricted: " + path)

    def any_statements(self, key, text, rel):
        """"Records no restriction" and the Creation Kit's types, against the catalogue and the survey."""
        if "any record type" in plain(text):
            self.fail("any record type claimed", rel, "")
        blocks = dict(basecount.valid_blocks(text))
        unrestricted, other = [], []
        for found in re.findall(r'<p class="types-any" data-paths="([^"]*)"', text):
            unrestricted.extend(html.unescape(found).split(" "))
        for path, block in blocks.items():
            if "In other cases: SkQE " + UNRESTRICTED in plain(block):
                other.append(path)
        shown_path = lambda p: basecount.shown(p)
        rows = {shown_path(p): (p, found) for (k, p), found in self.survey.items() if k == key}
        for path in unrestricted:
            if (key, path) in self.described or (key, path) in self.restricted:
                self.fail("no restriction said, the catalogue has one", rel, path)
        for path in unrestricted + other:
            if path in rows:
                self.fail("no restriction said, the Creation Kit survey has one", rel, path)
        for path, (raw, found) in rows.items():
            if (key, raw) in self.described:
                continue
            block = blocks.get(path, "")
            listed = [set(plain(x).split(" - ")[0] for x in re.findall(r"<li>(.*?)</li>", one))
                      for one in TARGETS.findall(block)]
            for row in found:
                if 'class="types wide targets"' in block and "Accepted record types" in block \
                        and 'class="ck-types"' not in block:
                    continue        # SkQE's own list stands there
                if row["sentence"] not in plain(block):
                    self.fail("Creation Kit record types not stated", rel, path)
                elif set(row["types"].split()) not in listed:
                    self.fail("Creation Kit record types listed wrongly", rel, path)

    def not_flags(self, key, text, rel):
        for of, path in basecount.NOT_FLAGS:
            if of == key:
                said = plain(dict(basecount.valid_blocks(text)).get(path, ""))
                if "Flag bits:" in said or "No name is known for bit" in said or "weight meshes" not in said:
                    self.fail("count shown as flags", rel, path)

    def height_rule(self, key, text, rel):
        """Z -30000: the load warning and the community convention, each under its own name."""
        rt, sig = key.split(".", 1)
        blocks = dict(basecount.valid_blocks(text))
        if rt in PLACED and sig == "DATA":
            said = plain(blocks.get("DATA.pos_z", ""))
            for want in ("Creation Kit load warning: a value of -30000 or less, for a reference in an exterior or "
                         "interior cell", "Modding community convention: ", "moved down to Z -30000"):
                if want not in said:
                    self.fail("height rule", rel, want[:60])
            for path in ("DATA.pos_x", "DATA.pos_y"):
                if "interior cell" not in plain(blocks.get(path, "")):
                    self.fail("height rule", rel, path + ": indoors only not said")
        if key == "NAVM.NVNM":
            said = plain(blocks.get("NVNM.vertices[n].z", ""))
            for want in ("Modding community convention: ", "moved down to Z -30000",
                         "No warning at -30000 has been found"):
                if want not in said:
                    self.fail("height rule", rel, want[:60])
            if re.search(r"warning[^.]*-30000 or less", said):
                self.fail("height rule", rel, "a navmesh warning at -30000 is claimed")

    def refers(self, key, text, rel):
        """A record type that a field lists says the field refers to it."""
        rt, sig = key.split(".", 1)
        for block in TARGETS.findall(section(text, "valid-data")):
            for item in re.findall(r"<li>(.*?)</li>", block, re.S):
                name = plain(item)
                target = name.split(" - ")[0]
                link = re.search(r'href="\.\./\.\./\.\./fields/([^/]+)/index\.html"', item)
                if not link:
                    if self.names.get(target, target) != name.split(" - ")[-1]:
                        self.fail("record type without its name", rel, name)
                    continue
                page = self.read("fields/%s/index.html" % link.group(1))
                if "fields/%s/%s/index.html" % (rt, basecount.slug(sig)) not in section(page, "references").split(
                        "<h3>Records it refers to</h3>")[0]:
                    self.fail("referrer missing on the record page", rel, target)

    def field_page(self, key, text, rel):
        rt, sig = key.split(".", 1)
        if sig != "Record Header":
            self.formid_values(key, text, rel)
        self.refers(key, text, rel)
        if sig != "Record Header":
            self.any_statements(key, text, rel)
        self.height_rule(key, text, rel)
        self.not_flags(key, text, rel)
        blocks = basecount.valid_blocks(text)
        headed = {p for p, _ in blocks if p}
        for path, block in blocks:
            said = plain(block).lower()
            if "must not be empty" in said and "may be empty" in said:
                self.fail("must and may be empty", rel, path)
            for repeated in twice(sentences(block)):
                self.fail("sentence twice", rel, "%s: %s" % (path, repeated[:90]))
            rows = [r for t in re.findall(r"<table>.*?</table>", block, re.S) for r in rows_of(t)]
            if twice(rows):
                self.fail("table row twice", rel, path)
            stated = [w for _, w in basecount.stated_limits(block)]
            for must in re.findall(r"Must be (?:the largest float \(the \"none\" marker\) or )?"
                                   r"(from -?[\d.]+ to -?[\d.]+)", said):
                if must in stated:
                    self.fail("range said twice", rel, "%s: %s" % (path, must))
            if "must not be one of 0 or 1" in said and "must be from 2 to" in said:
                self.fail("range said twice", rel, path + ": not 0 or 1")
            tables = re.findall(r"<table>.*?</table>", block, re.S)
            if any(re.search(r"<td>Unknown \d+</td>", t) for t in tables) and "placeholders" not in block:
                self.fail("placeholder shown as a name", rel, path)
        for listed in re.findall(r"No limit or list of names is recorded for: (.*?)\.</p>", text, re.S):
            for path in re.findall(r"<code>(.*?)</code>", listed):
                if html.unescape(path) in headed:
                    self.fail("value said to have no limit", rel, path)
        if sig == "Record Header" and blocks and '<p class="limit"' in blocks[0][1]:
            self.fail("limit that names no value", rel, "Record Header")
        for row in rows_of(section(text, "data-type")):
            said = plain(row)
            for what, value in re.findall(r"when ([^;]+?) is not (-?\d+)(?=;|$)", said):
                if re.search(r"when %s is %s(?=;|$)" % (re.escape(what), value), said):
                    self.fail("condition that cannot hold", rel, said[-90:])
        if rel.endswith("/CTDA/index.html") and re.search(
                r"CTDA\.reference</code>: [^<]*FormID of a global", text):
            self.fail("note on the wrong value", rel, "CTDA.reference")

    def every_page(self, rel, text):
        m_ = re.match(r"codes/([A-Z]+-\d+)/", rel)
        if m_ and m_.group(1) in self.info_codes and "A value is reported when" in text:
            self.fail("information-level check worded as a fault", rel, m_.group(1))
        m_ = re.match(r"fields/([^/]+)/index\.html$", rel)
        if m_ and '<p class="note">A record type.</p>' in text and '<section id="references">' not in text:
            self.fail("record page without References", rel, m_.group(1))
        main = MAIN.search(text)
        main = main.group(1) if main else ""
        if re.search(r"Nothing has been recorded about|No test result for this record type|"
                     r"<h3>Records (?:that refer to it|it refers to)</h3>\n<p>None recorded", main):
            self.fail("section with nothing in it", rel, "")
        if re.search(r"<h1>[^<]* - unnamed</h1>", main):
            self.fail("title says unnamed", rel, "")
        if "(a field)" in main:
            self.fail("placeholder in text", rel, "(a field)")
        if "or a 1-byte number (str8)" in main:
            self.fail("type the catalog does not use", rel, "str8")
        for table_ in re.findall(r'<table class="errors">.*?</table>', main, re.S):
            rows = [plain(" ".join(re.findall(r"<td>(.*?)</td>", r, re.S)[:2])) for r in rows_of(table_)]
            if twice(rows):
                self.fail("identical error rows", rel, twice(rows)[0])
        if rel.startswith("datatypes/"):
            for table_ in re.findall(r'<table class="sortable">.*?</table>', main, re.S):
                if any("<td></td>" in r for r in rows_of(table_)):
                    self.fail("empty cell", rel, "")
        if rel.startswith("codes/"):
            parts = re.findall(r"<p class=\"lead\">.*?</p>|<section><h2>(?:What it looks for|Potential dangers|"
                               r"Effect|How it is known)</h2>.*?</section>", main, re.S)
            said = sentences(" ".join(p for p in parts))
            said = [re.sub(r"^in a master: ", "", s) for s in said]
            for repeated in twice(said):
                self.fail("sentence twice", rel, repeated[:90])
        if rel == "patterns/index.html":
            for token in ("bool32", "uint64"):
                block = re.search(r'<h3><a href="\.\./datatypes/[a-z0-9]+/index\.html">%s</a></h3>(.*?)(?=<h3|</section>)'
                                  % ("bool" if token == "bool32" else token), main, re.S)
                wanted = r"<td>(True|False)</td>" if token == "bool32" else r"<td>\d+</td></tr>"
                if token == "bool32":
                    blocks = re.findall(r"<h3>(.*?)</h3>(.*?)(?=<h3|</section>)", main, re.S)
                    block = next((b for h, b in blocks if "bool32" in plain(h)), "")
                else:
                    block = block.group(1) if block else ""
                if not re.search(wanted, block):
                    self.fail("example does not show its type", rel, token)

    def listings(self):
        """Every listing has its index page, and the first page leads to it."""
        home = self.read("index.html")
        for name in ("datatypes", "enums", "flags", "functions", "fields", "types", "patterns"):
            if not os.path.exists(os.path.join(self.site, name, "index.html")):
                self.fail("listing without an index page", name + "/", "")
            elif 'href="%s/index.html"' % name not in home:
                self.fail("listing the first page does not link", "index.html", name)

    def search_index(self):
        with open(os.path.join(self.site, "assets", "search-fields.js"), encoding="utf-8") as f:
            entries = json.loads(f.read().split("=", 1)[1].rstrip(";\n"))
        targets = {e[1] for e in entries}
        for want in ("patterns/index.html", "datatypes/index.html", "datatypes/formid/index.html"):
            if want not in targets:
                self.fail("search does not offer a page", "assets/search-fields.js", want)

    # ---- against the base masters -------------------------------------------------------------

    def against_masters(self, a):
        database = basecount.Database(a.released_db)
        presence, _ = basecount.presence(a.released_skqe, a.data, database)
        findings = basecount.check_findings(a.skqe_w, a.data)
        with open(os.path.join(ROOT, "data", "catalog.json"), encoding="utf-8") as f:
            catalog = json.load(f)
        with open(os.path.join(ROOT, "data", "check_codes.csv"), encoding="utf-8", newline="") as f:
            code_of = {r["old_id"]: r["code"] for r in csv.DictReader(f)}
        on_field = collections.defaultdict(set)
        for rule in catalog["rules"]:
            if rule["status"] != "off" and rule["kind"] != "persistence":
                for place in rule["places"]:
                    on_field[place["key"]].add(rule["id"])
        references = database.references()
        for key, sub in sorted(database.data["subs"].items()):
            rt, sig = key.split(".", 1)
            text = basecount.field_page(self.site, key)
            self.base_references(references, key, text, "fields/%s/%s/index.html" % (rt, basecount.slug(sig)))
            rel = "fields/%s/%s/index.html" % (rt, basecount.slug(sig))
            self.limits(database, key, text, rel)
            self.bits(database, key, sub, text, rel)
            self.counts(database, key, text, rel)
            self.present(presence, key, text, rel)
            for rule in sorted(on_field.get(key, ())):
                n = findings.get("%s|%s|%s" % (rule, rt, sig), 0)
                if n > basecount.FEW and not re.search(
                        r'<p class="base">(?:SkQE\'s check <a [^>]*>%s</a> reports %s |In the five base masters, %s of )'
                        % (code_of[rule], format(n, ","), format(n, ",")), text):
                    self.fail("check the base masters break", rel, "%s: %d" % (code_of[rule], n))
        for rt in sorted({k.split(".")[0] for k in database.data["subs"]}):
            rel = "fields/%s/index.html" % rt
            table_ = re.search(r'<table class="subs">.*?</table>', self.read(rel), re.S)
            for row in rows_of(table_.group(0)) if table_ else []:
                cells = re.findall(r"<td>(.*?)</td>", row, re.S)
                sig = re.search(r">([^<]*)</a>", cells[1]).group(1)
                found = presence.get(rt + "." + html.unescape(sig))
                if found and cells[3] == "yes" and found[0] > basecount.FEW:
                    self.fail("always present", rel, "%s: %d of %d lack it" % (sig, found[0], found[1]))

    def base_references(self, references, key, text, rel):
        """What a page says the base masters name in a FormID value is what they do name."""
        for path, block in basecount.valid_blocks(text):
            found = references.get("%s|%s" % (key, path), {})
            listed = set()
            for one in TARGETS.findall(block):
                listed.update(plain(x).split(" - ")[0] for x in re.findall(r"<li>(.*?)</li>", one))
            for sentence in re.findall(r'<p class="base-refs">(.*?)</p>', block):
                said = dict((t, int(n.replace(",", ""))) for t, n in
                            re.findall(r"([A-Z0-9_]{4}) \(([\d,]+)\)", plain(sentence)))
                want = {t: n for t, n in found.items() if "outside that list" not in sentence or t not in listed}
                if said != want:
                    self.fail("base master record types wrong", rel, "%s: %s, the masters: %s" % (path, said, want))
            if 'class="ck-types"' in block and "When this value is" not in plain(block) \
                    and set(found) - listed and "outside that list" not in block:
                self.fail("survey and base masters disagree, not said", rel,
                          "%s: %s" % (path, sorted(set(found) - listed)))

    def counts(self, database, key, text, rel):
        """Bytes that are counts, not flags: no flag list, and the base masters' values as counted here."""
        blocks = dict(basecount.valid_blocks(text))
        for of, path in basecount.NOT_FLAGS:
            if of != key:
                continue
            said = plain(blocks.get(path, ""))
            want = ", ".join("%s in %s records" % (v, format(n, ","))
                             for v, n in sorted(database.values_of(key, path).items()))
            if "In the five base masters: %s." % want not in said:
                self.fail("count of values wrong", rel, "%s: %s" % (path, want))

    def limits(self, database, key, text, rel):
        for path, block in basecount.valid_blocks(text):
            for _, words in basecount.stated_limits(block):
                for one in words.split("|"):
                    found = database.outside(key, path, one)
                    if not found or found["outside"] <= basecount.FEW:
                        continue
                    said = "%s of %s stored values" % (format(found["outside"], ","), format(found["total"], ","))
                    notes = [plain(x) for x in re.findall(r'<p class="base">(.*?)</p>', block, re.S)]
                    # two wordings of one range share their count, which is given once
                    if not any(n.startswith("In the five base masters, " + said) for n in notes):
                        self.fail("limit the base masters break", rel, "%s %s: %s" % (path, one, said))

    def bits(self, database, key, sub, text, rel):
        widths = {}
        for row in sub["rows"]:
            if row["p"]:
                digits = "".join(c for c in row["t"].split(",")[0].split("int")[-1] if c.isdigit())
                widths[row["p"]] = max(widths.get(row["p"], 0), int(digits or 32))
        for path, block in basecount.valid_blocks(text):
            for sentence, numbers, after in re.findall(r'<p class="unnamed">((?:No name is known for )?[Bb]its? '
                                                       r'([\d, to]+?)(?::|\.)([^<]*))</p>', block):
                found = database.bits_set(key, path, widths.get(path, 32))
                if found is None:
                    continue
                unnamed = set()
                for part in numbers.split(", "):
                    lo, _, hi = part.partition(" to ")
                    unnamed.update(range(int(lo), int(hi or lo) + 1))
                missed = [n for n in sorted(unnamed & set(found))
                          if "bit %d (in %s value" % (n, format(found[n], ",")) not in after]
                if missed:
                    self.fail("unused bit the base masters set", rel, "%s: %s" % (path, missed))

    def present(self, presence, key, text, rel):
        found = presence.get(key)
        if not found:
            return
        lack, total = found
        if "<th>Always present</th><td>yes</td>" in text and lack > basecount.FEW:
            self.fail("always present", rel, "%d of %d lack it" % (lack, total))
        said = re.search(r"<th>In every record of the five base masters</th><td>([^<]*)</td>", text)
        if said:
            want = ("they hold no record of this type" if not total else "yes (all %s)" % format(total, ",")
                    if not lack else "no (%s of %s records lack it)" % (format(lack, ","), format(total, ",")))
            if said.group(1) != want:
                self.fail("always present", rel, "says %s, the masters: %s" % (said.group(1), want))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default=os.path.join(ROOT, "site"))
    for name in ("--released-db", "--released-skqe", "--skqe-w", "--data"):
        ap.add_argument(name)
    a = ap.parse_args()
    given = [a.released_db, a.released_skqe, a.skqe_w, a.data]
    if any(given) and not all(given):
        ap.error("--released-db, --released-skqe, --skqe-w and --data go together")
    check = Check(a.site)
    pages = 0
    for rel, text in check.pages():
        pages += 1
        check.every_page(rel, text)
        m = re.match(r"fields/([^/]+)/([^/]+)/index\.html$", rel)
        if m:
            title = re.search(r"<tr><th>Subrecord</th><td><code>([^<]*)</code>", text)
            check.field_page(m.group(1) + "." + html.unescape(title.group(1)), text, rel)
    check.search_index()
    check.listings()
    if all(given):
        check.against_masters(a)
    total = 0
    for kind, found in sorted(check.bad.items()):
        total += len(found)
        print("%s: %d on %d page(s)" % (kind, len(found), len({p for p, _ in found})))
        for page, what in found[:5]:
            print("    %s: %s" % (page, what))
    print("check_pages: %d page(s), base masters %s, %d problem(s)"
          % (pages, "counted" if all(given) else "not counted", total))
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
