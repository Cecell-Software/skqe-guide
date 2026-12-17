"""Run every command and query shape the site shows, against real data (local, not CI).

usage: python tools/test_commands.py --site site --data <game Data> --skqe <released skqe>
           --skqe-w <skqe-w> --released-db <db> --main-db <db> --work <scratch folder>
Game files are only read; databases are opened read-only.
"""
import argparse
import collections
import csv
import html
import io
import json
import os
import re
import sqlite3
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
BLOCK = re.compile(r"<pre><code>(.*?)</code></pre>", re.S)


def ro(path):
    return sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True)


def main():
    ap = argparse.ArgumentParser()
    for name in ("--site", "--data", "--skqe", "--skqe-w", "--released-db", "--main-db", "--work"):
        ap.add_argument(name, required=True)
    a = ap.parse_args()
    a.data = os.path.abspath(a.data)
    os.makedirs(a.work, exist_ok=True)
    commands, queries = set(), set()
    for folder, _, names in os.walk(a.site):
        for n in names:
            if n.endswith(".html"):
                with open(os.path.join(folder, n), encoding="utf-8") as f:
                    for block in BLOCK.findall(f.read()):
                        text = html.unescape(block)
                        if text.startswith("SELECT "):
                            queries.add(text)
                        else:
                            commands.update(x for x in text.split("\n") if x.startswith("skqe"))
    failures = []

    def run(args, ok=(0,)):
        p = subprocess.run(args, capture_output=True, cwd=a.work)
        out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
        if p.returncode not in ok:
            failures.append("exit %d: %s: %s" % (p.returncode, " ".join(args[1:])[:200], (err or out)[:300]))
        return out, err

    # SQL: every query runs on the released layout and compiles on the newer one
    released, newer = ro(a.released_db), ro(a.main_db)
    for sql in sorted(queries):
        try:
            released.execute(sql).fetchmany(3)
            newer.execute("EXPLAIN " + sql)
        except sqlite3.Error as e:
            failures.append("SQL: %s: %s" % (e, sql[-200:]))
    print("SQL: %d distinct queries run on the released layout, compiled on the newer one" % len(queries))
    shapes = {}
    for sql in queries:
        where = sql.split("WHERE ", 1)[1] if "WHERE " in sql else ""
        kind = ("field-columns" if not where else "forms-flags" if "FROM forms f" in sql else "type-exists" if "EXISTS" in where else
                "names" if re.search(r"IN \('", where) else "bits" if " & " in where else
                "listing" if where.endswith("IS NOT NULL;") else "compare")
        shapes.setdefault(kind, []).append(sql)
    for kind, items in sorted(shapes.items()):
        rows = newer.execute(sorted(items, key=len)[0].rstrip(";") + " LIMIT 3").fetchall()
        print("  shape %-11s %4d queries; sample on the large database returned %d row(s)" % (kind, len(items), len(rows)))

    # export field paths: each one exists in the released database layout or catalog
    paths = collections.defaultdict(set)
    for rt, path in released.execute("select t.record_type, c.path from st_columns c join st_tables t "
                                     "on t.table_name = c.table_name where c.path is not null"):
        paths[rt].add(path)
    with open(os.path.join(os.path.dirname(a.skqe), "patterns.json"), encoding="utf-8") as f:
        released_catalog = json.load(f)
    exports = collections.defaultdict(set)
    field_types = set()
    for c in commands:
        m = re.match(r'skqe export MyMod\.esp --type (\S+) --fields ("[^"]*"|\S+) --csv$', c)
        if m:
            exports[m.group(1)].update(m.group(2).strip('"').split(","))
        m = re.match(r"skqe fields MyMod\.esp (\S+)$", c)
        if m:
            field_types.add(m.group(1))
    # export on Skyrim.esm with the released skqe: which paths give a value there
    plugin = os.path.join(a.data, "Skyrim.esm")
    csv.field_size_limit(1 << 30)
    by_layout, by_value, raw, unknown, empty = 0, 0, [], [], []
    for rt, fields in sorted(exports.items()):
        names = sorted(fields)
        out, _ = run([a.skqe, "export", plugin, "--type", rt, "--fields", ",".join(names), "--csv"])
        seen = set()
        for row in csv.DictReader(io.StringIO(out)):
            seen.update(k for k in names if row.get(k))
            if len(seen) == len(names):
                break
        # a value of a subrecord that other masters hold, or that stays empty although its subrecord is there
        missing = [k for k in names if k not in seen]
        for other in ("Update.esm", "Dawnguard.esm", "HearthFires.esm", "Dragonborn.esm"):
            if not missing:
                break
            more, _ = run([a.skqe, "export", os.path.join(a.data, other), "--type", rt, "--fields",
                           ",".join(missing), "--csv"])
            for row in csv.DictReader(io.StringIO(more)):
                seen.update(k for k in missing if row.get(k))
            missing = [k for k in missing if k not in seen]
        empty += ["%s %s" % (rt, k) for k in missing
                  if re.match(r"[^.\[]{4}[.\[]", k) and k[:4] in seen]
        known = {p.replace("[]", "") for p in paths[rt]}
        for f in names:
            if any(p == f or p.startswith(f + ".") or p.startswith(f + "[") for p in known) or \
                    "%s.%s" % (rt, f) in released_catalog:
                by_layout += 1
            elif f in seen:
                by_value += 1
            elif re.fullmatch(r"[A-Z0-9_]{4}", f):
                raw.append("%s %s" % (rt, f))
            else:
                unknown.append("%s %s" % (rt, f))
    failures += ["unverified field path: " + x for x in unknown]
    print("values never filled by the released skqe on the 5 masters although their subrecord is there: %d: %s"
          % (len(empty), ", ".join(empty)))
    print("field paths: %d checked: %d in the released layout or catalog, %d more returned values on Skyrim.esm, "
          "%d unverified" % (sum(map(len, exports.values())), by_layout, by_value, len(unknown)))
    print("  unverified: %s" % ", ".join(unknown))
    print("  %d subrecords with no catalog entry and no example in Skyrim.esm (path is the signature): %s" % (len(raw), ", ".join(raw)))
    for rt in sorted(field_types):
        run([a.skqe, "fields", plugin, rt])
    print("skqe fields: %d record types run" % len(field_types))

    # the other skqe shapes
    small = os.path.join(a.data, "HearthFires.esm")
    run([a.skqe, "info", small, "--json"])
    out, _ = run([a.skqe, "export", small, "--fields", "EDID", "--csv"])
    print("export without --type: %d rows" % (out.count("\n") - 1))
    db = os.path.join(a.work, "mymod.db")
    run([a.skqe, "build-db", "--out", db, "--data", a.data, "--plugins", "HearthFires.esm"])
    run([a.skqe, "invalid-refs", "HearthFires.esm", "--db", db])

    # skqe-w shapes: every rule id the pages pass to --rule is accepted
    ids = sorted({m.group(1) for c in commands for m in [re.search(r"--rule (\S+)", c)] if m})
    _, err = run([a.skqe_w, "check", small, "--data", a.data, "--validation", "info", "--rule", ",".join(ids),
                  "--json"], ok=(0, 1))
    if "no rule has" in err:
        failures.append(err[:500])
    print("skqe-w check --rule: %d ids accepted" % len(ids))
    run([a.skqe_w, "check", small, "--data", a.data, "--json"], ok=(0, 1))
    out, _ = run([a.skqe_w, "check-assets", small, "--data", a.data, "--tier", "1-4", "--json"], ok=(0, 1))
    print("skqe-w check-assets: %d bytes of JSON" % len(out))
    heads = collections.Counter(re.sub(r"--(type|fields|rule) (\"[^\"]*\"|\S+)", r"--\1 X",
                                       re.sub(r"(skqe fields MyMod\.esp) \S+", r"\1 X", c)) for c in commands)
    print("command shapes on the pages (%d distinct commands):" % len(commands))
    for shape, n in sorted(heads.items()):
        print("  %4d  %s" % (n, shape))
    for f in failures[:30]:
        print("FAIL", f)
    print("test_commands: %d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
