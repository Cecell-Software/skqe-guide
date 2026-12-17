"""Fail when the built site claims more than the evidence supports.

usage: python tools/check_truth.py [--site site]
Reads data/ and every page of the built site. The evidence rows are the only source of a
"confirmed" label; this does not reuse the generator's own judgement.
"""
import argparse
import collections
import csv
import html
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
TAG = re.compile(r'<span class="effect \w+" data-effect="(\w+)">([^<]*)</span>')
LABEL = {"confirmed": "Effect confirmed", "none": "No harmful effect known", "expected": "Expected, not a fault",
         "unconfirmed": "Effect not confirmed"}
# wording that says there is no harm, or generalises; never a confirmed danger on its own
HARMLESS = re.compile(r"^(Normal:|Rare, but|Reliable:)|nothing is lost|only costs memory|No crash\.|"
                      r"In a master: tolerated")
GENERIC = "Loading code trusts stored counts"


def read(name):
    with open(os.path.join(ROOT, "data", name), encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def items(text):
    # links inside a statement ("see the count checks") are not part of its words
    return [html.unescape(re.sub(r"</?a\b[^>]*>", "", x)) for x in re.findall(r"<li>(.*?)</li>", text, re.S)]


sys.path.insert(0, os.path.join(ROOT, "tools"))
import limits                                                     # noqa: E402  (only mark() and the sentence forms)
CONDITIONAL = "In some records, depending on other values or settings: "


# the sections of a field signature's entry, in their order; one with nothing in it is left out
SECTIONS = ["what", "pattern", "data-type", "valid-data", "behaviour", "errors", "read"]


TARGETS_READ = {}


def check_entry(rt, sig, key, text, catalog, fail, rel):
    """An encyclopedia entry: its sections, its one description and what it says a FormID accepts."""
    found = re.findall(r'<section id="([a-z-]+)">', text)
    if found != [x for x in SECTIONS if x in found]:
        fail("sections out of order: %s" % found, rel)
    toc = re.search(r'<nav class="toc"[^>]*><ul>(.*?)</ul></nav>', text, re.S)
    if not toc or re.findall(r'href="#([^"]+)"', toc.group(1)) != found:
        fail("table of contents differs from the sections", rel)
    if any(not x.strip() for x in re.findall(r"</h2>(.*?)</section>", text, re.S)):
        fail("empty section", rel)
    notes = {r["key"]: r["text"] for r in read("entry_notes.csv")}
    if sig == "Record Header":
        notes[key] = ("The 24 bytes in front of every record: its type, data size, flags, FormID, version control "
                      "bytes and form version.")
    what = re.search(r'<section id="what"><h2>[^<]*</h2>\s*<p[^>]*>(.*?)</p>', text, re.S)
    if not what or html.unescape(what.group(1)) not in (notes.get(key), "Purpose not yet described."):
        fail("description with no basis", rel)
    with open(os.path.join(ROOT, "data", "fields.json"), encoding="utf-8") as f:
        described = json.load(f)["targets"] if not TARGETS_READ else TARGETS_READ
    TARGETS_READ.update(described)
    accepted = [set(v) for k, v in described.items() if k.split("|")[0] == key]
    # the Creation Kit's types, where SkQE records none
    accepted += [set(r["types"].split()) for r in read("field_evidence_public.csv")
                 if r["source"] == "ck_types" and r["record_type"] + "." + r["sig"] == key]
    accepted += [set(r["types"].split()) for r in read("check_targets.csv") if r["key"] == key]
    empty = set()
    for rule in catalog["rules"]:
        if rule["status"] == "off" or not any(p["key"] == key for p in rule["places"]):
            continue
        if "target_type(v)" in rule["expr"]:
            for braces, one, chosen in re.findall(r"target_type\(v\) in \{([^}]*)\}|target_type\(v\) == '(\w{4})'"
                                                  r"|'(\w{4})' if ", rule["expr"]):
                accepted.append(set(re.findall(r"'([A-Z0-9_]{4})'", braces)) if braces else {one or chosen})
            empty.add("It must not be empty." if "v is not None and" in rule["expr"] else
                      "It may be empty (00000000)." if "v is None or" in rule["expr"] else "")
    check_limits(text, fail, rel)
    for block in re.findall(r'<ul class="types wide targets">(.*?)</ul>', text, re.S):
        listed = {x[:4] for x in re.findall(r"<li>(?:<a [^>]*>)?([^<]*)", block)}
        if listed not in accepted:
            fail("accepted record types that neither a rule nor SkQE's editor lists", rel)
    for said in ("It must not be empty.", "It may be empty (00000000)."):
        if said in text and said not in empty:
            fail("says %s without a rule" % said, rel)


RANGE_WORDS = re.compile(r"(?:-1 \(also written 0xFFFFFFFF\) or )?(?:from -?[\d.e+-]+ to -?[\d.e+]*\d|-?[\d.e+-]*\d or "
                         r"(?:more|less))")
MUST = re.compile(r"Must be (?:-1 or 0xFFFFFFFF or )?(from -?[\d.]+ to -?[\d.]+|at least -?[\d.]+|at most -?[\d.]+)\.")


def interval(words):
    """One spelling for "0 or more" and "at least 0"."""
    words = words.replace("-1 (also written 0xFFFFFFFF) or ", "")
    words = re.sub(r"^at least (.+)$", r"\1 or more", words)
    return re.sub(r"^at most (.+)$", r"\1 or less", words)


def check_limits(text, fail, rel):
    """Each range is written once per value, under Valid Data and nowhere else."""
    valid = re.search(r'<section id="valid-data">(.*?)</section>', text, re.S)
    top = []
    for number, block in enumerate(re.split(r"<h3 ", valid.group(1)) if valid else []):
        found = []
        for attrs, p in re.findall(r'<p class="limit"([^>]*)>(.*?)</p>', block, re.S):
            what = re.search(r'data-what="([^"]*)"', attrs)
            what = what.group(1) if what else ""
            found += [(what, interval(html.unescape(x))) for x in re.findall(r"<strong>(.*?)</strong>", p)]
        rest = re.sub(r'<p class="limit".*?</p>', "", block, flags=re.S)
        found += [("", interval(x)) for x in MUST.findall(re.sub(r"<[^>]+>", "", rest))]
        if number == 0:
            top = found
        else:
            found += top
        if len(found) != len(set(found)):
            fail("a range shown twice: %s" % sorted(found), rel)
    behaviour = re.search(r'<section id="behaviour">(.*?)</section>', text, re.S)
    if behaviour and re.search(r"limits of its load test|takes values|without doing so are", behaviour.group(1)):
        fail("a range outside Valid Data", rel)


def said_by_mark(text, row, fail, rel):
    """True when a limit statement names this evidence row and says its range and who applies it."""
    words = limits.of_evidence(row)
    for marks, body in re.findall(r'<p class="limit" data-ev="([^"]*)"[^>]*>(.*?)</p>', text, re.S):
        if limits.mark(row["sentence"]) in marks.split():
            body = html.unescape(re.sub(r"<[^>]+>", "", body))
            if words and "Creation Kit" not in body:
                fail("limit without who applies it", rel)
            if words and words[1] not in body and not rel.startswith("fields/WEAP/DNAM"):
                fail("range of an evidence row not said: " + words[1], rel)
            return True
    return False


def check_fields_pages(site, catalog, code_of, page, fail):
    """No claim on a field page beyond the field evidence rows and the checks that name the field."""
    with open(os.path.join(ROOT, "data", "fields.json"), encoding="utf-8") as f:
        subs = json.load(f)["subs"]
    places = {k: {x for r in s["rows"] for x in (r["p"], r["r"]) if x} | {""} for k, s in subs.items()}
    for r in read("field_evidence_public.csv"):
        key = r["record_type"] + "." + r["sig"]
        if r["path"] not in places.get(key, ()):
            fail("evidence row names no field of the guide: %s %s" % (key, r["path"]), "data")
    evidence, raw = collections.defaultdict(set), collections.defaultdict(list)
    for r in read("field_evidence_public.csv"):
        raw[(r["record_type"], r["sig"])].append(r)
        text = r["sentence"]
        if r["conditional"] == "yes" and r["source"] != "ck_load_neutral":
            text = CONDITIONAL + text
        evidence[(r["record_type"], r["sig"])].add((r["path"], r["source"], text))
    named = collections.defaultdict(set)
    for rule in catalog["rules"]:
        if rule["status"] == "off":
            continue
        for p in rule["places"]:
            named[p["key"]].add(code_of[rule["id"]])
            for name in p.get("refs", {}).values():
                named[p["key"].split(".")[0] + "." + re.split(r"[.\[]", name)[0]].add(code_of[rule["id"]])
    count = 0
    for key in subs:
        rt, sig = key.split(".", 1)
        slug = "Record-Header" if sig == "Record Header" else "".join(
            c if c.isalnum() or c == "_" else "x%02X" % ord(c) for c in sig)
        rel = "fields/%s/%s/index.html" % (rt, slug)
        if not os.path.exists(os.path.join(site, *rel.split("/"))):
            fail("subrecord without a page", rel)
            continue
        text = page(rel)
        count += 1

        check_entry(rt, sig, key, text, catalog, fail, rel)
        allowed = evidence.get((rt, sig), set())
        sentences = {s for _, _, s in allowed}
        unescaped = html.unescape(text)
        if allowed and "Nothing has been recorded about" in text:
            fail("says nothing is recorded although evidence rows exist", rel)
        for row in raw.get((rt, sig), []):
            full = row["sentence"]
            if row["conditional"] == "yes" and row["source"] != "ck_load_neutral":
                full = CONDITIONAL + full
            if full not in unescaped and not said_by_mark(text, row, fail, rel):
                fail("evidence row not shown: " + full[:80], rel)
        # a result for one reading of a value must not stand unmarked beside the opposite one
        said_by_path = collections.defaultdict(list)
        for path, item in re.findall(r'<li data-path="([^"]*)">(.*?)</li>', text, re.S):
            said_by_path[path].append(html.unescape(item.split("</code>", 1)[-1]))
        for path, said in said_by_path.items():
            if (any(": The Creation Kit 1.7.99 loads this field as written" in x for x in said)
                    and any(x.startswith((": When the Creation Kit", ": In some records")) and "editing window" not in x
                            for x in said)):
                fail("contradicting statements for one field: " + path, rel)
        if "depends on other fields of the record" in text:
            fail("dependency that the reports do not state", rel)
        for block in re.split(r"<h3 id=", text):
            path = re.match(r'"[^"]*"><code>([^<]*)</code>', block)
            if not path:
                continue
            types = {r["t"] for r in subs[key]["rows"] if r["p"] == html.unescape(path.group(1))}
            if types - {"formid"} and re.search(r"<p>Accepted record types:</p>", block.split("</section>")[0]):
                fail("reference rule without its condition: " + path.group(1), rel)
        behaviour = re.search(r'<section id="behaviour">(.*?)</section>', text, re.S)
        for item in items(behaviour.group(1) if behaviour else ""):
            said = item.split("</code>: ", 1)[-1]
            if said not in sentences:
                fail("Creation Kit statement with no evidence row: " + said[:80], rel)
        for said in re.findall(r'<p class="ck"[^>]*>(.*?)</p>', text, re.S):
            if html.unescape(said) not in sentences:
                fail("dialog statement with no evidence row: " + said[:80], rel)
        for code in set(re.findall(r'href="(?:\.\./)+codes/([A-Z]+-\d+)/', text)):
            if code not in named[key]:
                fail("%s does not name this field" % code, rel)
        for code in named[key]:
            if "/%s/" % code not in text:
                fail("check %s not linked" % code, rel)
        if 'data-effect="' in text or "Effect confirmed" in text:
            fail("effect label on a field page", rel)
    return count


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default=os.path.join(ROOT, "site"))
    args = ap.parse_args()
    with open(os.path.join(ROOT, "data", "catalog.json"), encoding="utf-8") as f:
        catalog = json.load(f)
    code_of = {r["old_id"]: r["code"] for r in read("check_codes.csv")}
    rows = collections.defaultdict(list)
    for r in read("evidence_public.csv"):
        rows[(r["rule_id"], r["key"])].append(r)
    bad, seen, counts = [], set(), collections.Counter()
    # an inferred result comes from other records' tests, so it never names the record and field it is filed under
    for name in ("evidence_public.csv", "field_evidence_public.csv"):
        for r in read(name):
            if r["source"] == "ck_inferred" or r["sentence"].startswith("Inferred"):
                bad.append(("inferred evidence row: " + r["sentence"][:60], name))

    def fail(what, page):
        bad.append((what, page))

    def page(rel):
        path = os.path.join(args.site, *rel.split("/"))
        with open(path, encoding="utf-8") as f:
            return f.read()

    def judged(old, key, rel):
        """Check one page that carries its own effect section; returns its label."""
        text = page(rel)
        seen.add(rel)
        tags = TAG.findall(text)
        here = rows.get((old, key), [])
        yes = {r["sentence"] for r in here if r["confirms"] == "yes"}
        want = "confirmed" if yes else next((e for e in ("none", "expected")
                                             if any(r["effect"] == e for r in here)), "unconfirmed")
        if len(tags) != 1 or tags[0] != (want, LABEL[want]):
            fail("label %s, evidence says %s" % (tags, want), rel)
        counts[want] += 1
        section = re.search(r"<section><h2>(?:Potential dangers|Effect)</h2>(.*?)</section>", text, re.S)
        if not section:
            fail("no effect section", rel)
            return want
        body = section.group(1).split("<p>Recorded with this check", 1)[0]
        claims = items(body)
        allowed = yes | {r["sentence"] for r in here if r["effect"] in ("none", "expected")}
        for c in claims:
            if c not in allowed:
                fail("effect statement with no evidence row: " + c[:80], rel)
        if want == "confirmed":
            if not claims or claims[0] not in yes:
                fail("confirmed without a confirmed statement", rel)
            for c in claims:
                if c in yes and HARMLESS.search(c):
                    fail("harmless note shown as a confirmed danger: " + c[:80], rel)
        if want == "unconfirmed" and claims:
            fail("claims on an unconfirmed page", rel)
        return want

    for rule in catalog["rules"]:
        if rule["status"] == "off":
            continue
        code, places = code_of[rule["id"]], rule["places"]
        labels = []
        for p in places:
            key = p["key"]
            rel = ("codes/%s/index.html" % code if len(places) == 1 else
                   "codes/%s/%s/index.html" % (code, re.sub(r"[^A-Za-z0-9_]+", "-", key)))
            labels.append(judged(rule["id"], key, rel))
            text = page(rel)
            sig = key.split(".", 1)[1]
            lead = re.search(r'<p class="lead">([^<]*)</p>', text)
            field = html.unescape(lead.group(1)).split(": ")[0].split(" ", 1)[-1] if lead else ""
            if sig == "Record Header" and rule["leaf"] != "flags" and field != {
                    "form_version": "form version", "vc1": "version control info 1",
                    "vc2": "version control info 2"}.get(rule["leaf"]):
                fail("version field not named", rel)
            if sig == "Record Header" and rule["leaf"] != "flags" and field == "record flags":
                fail("version field labelled record flags", rel)
            if sig == "Record Header" and "AS persistent" in text:
                fail("query selects the persistent bit, not the judged value", rel)
            if re.search(r"case|default|#count", rule["path"]) and "stored values that fail the check" in text:
                fail("query on a union or count value said to list failures", rel)
            # a subrecord with several values: the page must say which one is judged
            if (sig != "Record Header" and not rule["leaf"] and rule["path"] and not p["leaf"] and field == sig):
                fail("judged value not named", rel)
        if len(places) > 1:
            rel = "codes/%s/index.html" % code
            text = page(rel)
            seen.add(rel)
            overall = labels[0] if len(set(labels)) == 1 else "unconfirmed"
            tags = [t[0] for t in TAG.findall(text)]
            if tags[:1] != [overall] or tags[1:] != labels:
                fail("hub labels differ from its field pages", rel)
    for c in catalog["checks"] + catalog["assets"]:
        judged(c["id"], "", "codes/%s/index.html" % code_of[c["id"]])

    for folder, _, names in os.walk(args.site):
        for n in names:
            if not n.endswith(".html"):
                continue
            rel = os.path.relpath(os.path.join(folder, n), args.site).replace("\\", "/")
            text = page(rel)
            if rel not in seen and 'data-effect="' in text:
                fail("effect label on a page no evidence check covers", rel)
            if "Inferred from tests" in text:
                fail("inferred statement not recorded for this field", rel)
            if GENERIC in text:
                fail("generic count consequence", rel)
            if re.search(r"it must (the|a) number", text):
                fail("grammar", rel)
            for command in re.findall(r"skqe export MyMod\.esp[^<\n]*", html.unescape(text)):
                if re.search(r"RDOT|PTDA\.value", command):
                    fail("export name the released skqe leaves empty", rel)

    for r in catalog["rules"]:
        if r["id"] == "D-QUST-008" and "Named flag bits" in page("codes/%s/index.html" % code_of[r["id"]]):
            fail("flag table on a count rule", code_of[r["id"]])
        # CK results on a whole subrecord say nothing about one value deep inside it
        if not r["leaf"] and r["path"] and not re.fullmatch(r"\[\d+\]", r["path"]):
            for p in r["places"]:
                if any(x["source"].startswith("ck_") for x in rows.get((r["id"], p["key"]), [])):
                    fail("evidence about another value", "%s %s" % (r["id"], p["key"]))
    catalog_ids = {r["id"] for r in catalog["rules"]} | {c["id"] for c in catalog["checks"] + catalog["assets"]}
    for key in rows:
        if key[0] not in catalog_ids:
            fail("evidence for an unknown check", "%s %s" % key)
    for r in rows.values():
        for x in r:
            if (x["confirms"] == "yes") != (x["effect"] == "confirmed"):
                fail("confirms and effect disagree", x["rule_id"])
            if x["source"] == "code_reading" and x["confirms"] == "yes":
                fail("unjudged code reading confirms", x["rule_id"])

    field_pages = check_fields_pages(args.site, catalog, code_of, page, fail)

    for what, where in bad[:30]:
        print("%s: %s" % (where, what))
    print("check_truth: %d judged page(s) %s, %d field page(s), %d problem(s)"
          % (sum(counts.values()), dict(sorted(counts.items())), field_pages, len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
