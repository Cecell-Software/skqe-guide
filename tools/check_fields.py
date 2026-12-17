"""Check the field pages against SkQE's own sources (local: needs a checkout, not run in CI).

usage: python tools/check_fields.py --skqe <skqe checkout> --released-db <db> [--site site]

Reads patterns.json and ut_reference.sql itself (not data/fields.json) and the built pages:
every subrecord has a page, every named value an anchor, every value and flag table is exactly
the catalog's, every column of a released database leads to an anchor.
"""
import argparse
import collections
import html
import json
import os
import re
import sqlite3
import sys

INLINE_LIMIT = 100
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
ROW = re.compile(r"<tr>(.*?)</tr>", re.S)
CELL = re.compile(r"<td>(.*?)</td>", re.S)


def slug(sig):
    if sig == "Record Header":
        return "Record-Header"
    return "".join(c if c.isalnum() or c == "_" else "x%02X" % ord(c) for c in sig)


def value_tables(text):
    """(kind of table, pairs) of every Number|Name and Bit|Mask|Name table of a piece of a page."""
    out = []
    for table in re.findall(r"<table>(.*?)</table>", text, re.S):
        head = re.findall(r"<th>(.*?)</th>", table.split("</thead>")[0])
        both = head[-1:] == ["In the reference list"]
        if both:
            head = head[:-1]
        if head == ["Number", "Name"]:
            word = "enum"
        elif head == ["Bit", "Mask", "Name"]:
            word = "flag"
        else:
            continue
        pairs, others = [], []
        for row in ROW.findall(table.split("<tbody>")[1]):
            cells = CELL.findall(row)
            if both:
                number, name, theirs = int(cells[0]), html.unescape(cells[-2]), html.unescape(cells[-1])
                if name != "not named":
                    pairs.append((number, name))
                if theirs != "not named":
                    others.append((number, name if theirs == "same" else theirs))
            else:
                pairs.append((int(cells[0]), html.unescape(cells[-1])))
        out.append((word, tuple(pairs)))
        if both:
            out.append((word, tuple(others)))
    return out


def widths(pairs):
    """A flag list as a field of 8, 16 or 32 bits shows it: the bits it has room for."""
    return [tuple(p for p in pairs if p[0] < width) for width in (8, 16, 32, 64)]


def catalog_lists(node, ids, lists):
    """Every name ("id") and every inline value or bit list of a pattern."""
    if isinstance(node, list):
        for x in node:
            catalog_lists(x, ids, lists)
    elif isinstance(node, dict):
        if node.get("t") == "skip":
            return
        if isinstance(node.get("id"), str):
            ids.add(node["id"])
        for key, word in (("enum", "enum"), ("bits", "flag")):
            if isinstance(node.get(key), dict) and node[key]:
                lists.add((word, tuple(sorted((int(k), v) for k, v in node[key].items()))))
        for key, value in node.items():
            if key in ("do", "cases", "default"):
                if key == "cases":
                    for arm in value.values():
                        catalog_lists(arm, ids, lists)
                else:
                    catalog_lists(value, ids, lists)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skqe", required=True)
    ap.add_argument("--released-db", required=True, dest="db")
    ap.add_argument("--site", default=os.path.join(ROOT, "site"))
    a = ap.parse_args()
    with open(os.path.join(a.skqe, "data", "patterns.json"), encoding="utf-8") as f:
        patterns = json.load(f)
    ref = sqlite3.connect(":memory:")
    with open(os.path.join(a.skqe, "data", "ut_reference.sql"), encoding="utf-8") as f:
        ref.executescript(f.read())
    kinds = {}
    for word, number in (("enum", "position"), ("flag", "bit")):
        columns = [r[1] for r in ref.execute("pragma table_info(ut_%s_values)" % word)]
        number = "value" if "value" in columns else number
        for (name,) in ref.execute("select kind_name from ut_%s_kinds" % word):
            kinds[(word, name)] = tuple(ref.execute(
                "select v.%s, v.label from ut_%s_values v join ut_%s_kinds k on k.id = v.fk_kind "
                "where k.kind_name = ? order by v.%s" % (number, word, word, number), (name,)))
    bad, count = [], collections.Counter()

    def page(rel):
        with open(os.path.join(a.site, *rel.split("/")), encoding="utf-8") as f:
            return f.read()

    def field(rt, sig):
        return "fields/%s/%s/index.html" % (rt, slug(sig))

    anchors = {}
    for key, pattern in patterns.items():
        if key.startswith("_"):
            continue
        rt, sig = key.split(".", 1)
        rel = field(rt, sig)
        count["subrecords"] += 1
        if not os.path.exists(os.path.join(a.site, *rel.split("/"))):
            bad.append((key, "no page"))
            continue
        own = described = page(rel)
        anchors[key] = set(re.findall(r'\bid="(f-[^"]+)"', own))
        if isinstance(pattern, str) and pattern[:1] in '[{"':
            pattern = json.loads(pattern)
        ids, lists = set(), set()
        catalog_lists(pattern, ids, lists)
        parts = {p for x in anchors[key] for p in x.split("-")}
        # a value that is the whole subrecord (or a whole list entry) has its name beside the anchor's path
        labels = set()
        for head in re.findall(r'<h3 id="f-[^"]*">(.*?)</h3>', described, re.S):
            labels.update(html.unescape(head.split("</code>", 1)[1]).strip().split(" / "))
        # an encyclopedia entry names it in the Field cell of its data type table
        for table_ in re.findall(r"<th>Field</th><th>Condition</th></tr></thead><tbody>(.*?)</tbody>", described, re.S):
            for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table_, re.S):
                cell = re.sub(r"<code>.*?</code>", "", CELL.findall(row)[3])
                labels.add(html.unescape(cell).strip())
        for name in ids:
            count["named values"] += 1
            want = re.sub(r"[^A-Za-z0-9_-]+", "-", name).split("-")
            if not set(want) <= parts and name not in labels:
                bad.append((key, "no anchor for " + name))
        shown = set(value_tables(described))
        for word, pairs in lists:
            count["inline lists"] += 1
            # a column of a released database can give the same field a list of its own as well
            if (word, pairs) not in shown and len(pairs) <= INLINE_LIMIT:
                bad.append((key, "inline %s list differs: %s" % (word, pairs[:3])))
        for word, pairs in shown:
            count["tables"] += 1
            full = [v for (w, _), v in kinds.items() if w == word]
            if word == "flag":
                full = [cut for v in full for cut in widths(v)]
            if (word, pairs) not in lists and pairs not in full:
                bad.append((key, "%s table that no source has: %s" % (word, pairs[:3])))

    for (word, name), pairs in kinds.items():
        rel = "%ss/%s/index.html" % (word, re.sub(r"[^A-Za-z0-9_]+", "-", name))
        count[word + " lists"] += 1
        shown = value_tables(page(rel))
        if shown != ([(word, pairs)] if pairs else []):
            bad.append((rel, "differs from ut_reference"))

    db = sqlite3.connect("file:%s?mode=ro" % a.db.replace("\\", "/"), uri=True)
    for rt, path, enum_kind, flag_kind in db.execute(
            "select distinct t.record_type, c.path, c.enum_kind, c.flag_kind from st_columns c "
            "join st_tables t on t.table_name = c.table_name where c.path is not null"):
        top = re.split(r"[.\[]", path, maxsplit=1)[0]
        key = rt + "." + top
        count["released columns"] += 1
        text = "".join(c if 32 <= ord(c) < 127 else "\\x%02X" % ord(c) for c in path)
        want = "f-" + re.sub(r"[^A-Za-z0-9_-]+", "-", text.replace("[]", "-n").replace("[", "-").replace("]", ""))
        have = anchors.get(key, set())
        if want not in have and not any(x.startswith(want + "-") for x in have):
            bad.append((key, "no anchor for released column " + path))
            continue
        for word, kind in (("enum", enum_kind), ("flag", flag_kind)):
            if not kind or want not in have:
                continue
            count["linked values"] += 1
            described = page(field(rt, top))
            def under(name):
                split = described.split('<h3 id="%s">' % name, 1)
                return re.split(r"<h3 |</section>", split[1])[0] if len(split) == 2 else ""

            # a subrecord that is one flag value has one column, named after the subrecord
            part = under(want) + under(want + "-flags")
            pairs = kinds[(word, kind)]
            if len(pairs) > INLINE_LIMIT:
                ok = "%ss/%s/" % (word, kind) in part
            else:
                allowed = widths(pairs) if word == "flag" else [pairs]
                tables = value_tables(part)
                ok = not pairs or any((word, x) in tables for x in allowed if x)
            if not ok:
                bad.append((key, "%s does not show list %s" % (path, kind)))

    functions = ref.execute("select func_index, name from ut_ctda_functions").fetchall()
    for index, name in functions:
        count["functions"] += 1
        if "<h1>Condition function %d: %s</h1>" % (index, html.escape(name)) not in page(
                "functions/%d/index.html" % index):
            bad.append(("functions/%d" % index, "differs from ut_reference"))

    for what in bad[:30]:
        print("%s: %s" % what)
    print("check_fields: %s; %d problem(s)" % (dict(sorted(count.items())), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
