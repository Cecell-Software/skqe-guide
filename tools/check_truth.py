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
    return [html.unescape(x) for x in re.findall(r"<li>(.*?)</li>", text, re.S)]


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
            field = re.search(r"<th>Field</th><td>([^<]*)</td>", text)
            field = html.unescape(field.group(1)) if field else ""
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

    for what, where in bad[:30]:
        print("%s: %s" % (where, what))
    print("check_truth: %d judged page(s) %s, %d problem(s)" % (sum(counts.values()), dict(sorted(counts.items())),
                                                              len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
