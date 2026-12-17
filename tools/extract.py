"""Collect the facts the site is generated from into data/catalog.json.

Run by a maintainer when SkQE changes; the site build (build.py) needs only data/.
Every input is named on the command line.

usage: python tools/extract.py --skqe <skqe checkout> --tiers <check_tiers.csv>
           --skqe-w <skqe-w exe> --released-db <build-db made by the released skqe>
"""
import argparse
import csv
import json
import os
import re
import sqlite3
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# Tiers the project owner has decided; every other tier is shown as proposed.
SETTLED = {"R-SHARED-002", "B-ECZN-004"}
# wording of structural checks as the guide states it, where the tier table's is older
CHECK_TEXT = {
    "ONAM_EXTRA": {"what": "ONAM lists a form that is not an override in this file of a temporary reference, LAND, "
                           "NAVM or dialogue",
                   "reason": "an entry for a master's temporary reference, LAND or NAVM that this file holds no record "
                             "for removes it from the game; other extra entries have no effect",
                   "from_game_code": True},
    "ONAM_MISSING": {"what": "an override of a master's temporary reference, LAND or NAVM in a master-flagged plugin "
                             "is not in the header ONAM",
                     "reason": "the game ignores the override and keeps the master's copy", "from_game_code": True},
}


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(line for line in f if not line.startswith("#")))


def run_json(args):
    p = subprocess.run(args, capture_output=True)
    return json.loads(p.stdout.decode("utf-8"))


def norm(field):
    return field.replace("[n]", "")


def pick_leaves(leaves, sig, rule_id):
    """The catalog leaves a rule's value name points at."""
    if not rule_id:
        return leaves if len(leaves) == 1 else []
    exact = [x for x in leaves if norm(x["field"]) == sig + "." + rule_id]
    if exact:
        return exact
    for test in (lambda f: f.endswith("." + rule_id), lambda f: ("." + rule_id + ".") in f):
        found = [x for x in leaves if test(norm(x["field"]))]
        if found:
            return found
    return leaves if len(leaves) == 1 else []


def references(expr):
    """Other fields a rule expression reads: (function, 'SIG' or 'SIG.leaf')."""
    return re.findall(r"\b(f|has|count|size)\('([A-Z0-9_]{4}(?:\.[A-Za-z0-9_. ]+)?)'", expr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skqe", required=True)
    ap.add_argument("--tiers", required=True)
    ap.add_argument("--skqe-w", required=True, dest="skqew")
    ap.add_argument("--released-db", required=True, dest="db")
    args = ap.parse_args()
    data = os.path.join(args.skqe, "data")

    rules = read_csv(os.path.join(data, "validation_rules.csv"))
    tiers = {r["id"]: r for r in read_csv(args.tiers)}
    with open(os.path.join(data, "patterns.json"), encoding="utf-8") as f:
        patterns = json.load(f)
    commit = subprocess.run(["git", "-C", args.skqe, "rev-parse", "--short", "HEAD"],
                            capture_output=True, text=True).stdout.strip()

    db = sqlite3.connect("file:%s?mode=ro" % args.db.replace("\\", "/"), uri=True)
    schema = db.execute("select ddl_version from skqe_version").fetchone()[0]
    columns = {}
    for rt, path, table, column, sql_type, kind in db.execute(
            "select t.record_type, c.path, c.table_name, c.column_name, c.sql_type, t.kind "
            "from st_columns c join st_tables t on t.table_name = c.table_name "
            "where c.path is not null order by t.record_type, c.path, c.table_name"):
        # one column per (type, path); the type's own view wins over a child table
        if (rt, path) not in columns or kind == "type":
            columns[(rt, path)] = {"table": table, "column": column, "type": sql_type, "child": kind != "type"}

    described = {}

    def describe(rt, sig):
        if (rt, sig) not in described:
            r = run_json([args.skqew, "describe", "--type", rt, "--field", sig, "--json"])
            described[(rt, sig)] = r.get("leaves", []) if r.get("ok") else []
        return described[(rt, sig)]

    fields = {}
    out_rules = []
    for r in rules:
        rid = r["rule_id"]
        t = tiers[rid]
        reason = t["reason"]
        judged_by = "COUNT_MISMATCH" if reason.startswith("judged by COUNT_MISMATCH") else ""
        if reason.startswith("rule severity") or reason.startswith("judged by"):
            reason = ""
        evidence = t["evidence"]
        places = []
        for key in r["keys"].split(";"):
            rt, sig = key.split(".", 1)
            place = {"key": key, "fields": [], "leaf": [], "columns": {}}
            if sig != "Record Header":
                leaves = pick_leaves(describe(rt, sig), sig, r["id"])
                names = []
                for leaf in leaves:
                    n = norm(leaf["field"])
                    names.append(n if "[" not in n else sig)
                names = sorted(set(names))
                if len(names) != 1:
                    names = [sig]
                place["fields"] = names
                # a union can give the same name several types: say nothing about type or values then
                shapes = {json.dumps([x.get("type"), x.get("options"), x.get("flags"), x.get("targets")]) for x in leaves}
                if leaves and len(shapes) == 1:
                    place["leaf"] = [leaves[0]]
                expr = r["rule"]
                for _, ref in references(expr):
                    if "." in ref:
                        other_sig, other_id = ref.split(".", 1)
                        found = pick_leaves(describe(rt, other_sig), other_sig, other_id)
                        name = norm(found[0]["field"]) if found else other_sig
                        name = name if "[" not in name else other_sig
                    else:
                        name = ref
                    place.setdefault("refs", {})[ref] = name
                for name in names + sorted(place.get("refs", {}).values()):
                    if (rt, name) in columns:
                        place["columns"][name] = columns[(rt, name)]
                display = patterns.get("_display", {}).get(key)
                if display:
                    place["display"] = display
            places.append(place)
        out_rules.append({
            "id": rid, "severity": r["severity"], "kind": r["kind"], "status": r["status"],
            "leaf": r["id"], "path": r["path"], "expr": r["rule"], "expect": r["expect"], "why": r["why"], "skip": r["skip"],
            "reason": reason, "judged_by": judged_by, "tier": int(t["tier"]) if t["tier"] else 0, "settled": rid in SETTLED,
            "merged": t["status"] == "merged",
            "from_game_code": "game-loader" in evidence,
            "from_index_reading": "array_index" in evidence,
            "places": places,
        })

    sources = ""
    for root, _, names in os.walk(os.path.join(args.skqe, "src")):
        for n in names:
            if n.endswith((".cpp", ".h", ".inc")):
                with open(os.path.join(root, n), encoding="utf-8", errors="replace") as f:
                    sources += f.read()
    checks = []
    for t in tiers.values():
        if t["source"] != "check":
            continue
        if '"%s"' % t["id"] not in sources:
            sys.exit("structural code not found in the SkQE sources: " + t["id"])
        checks.append({"id": t["id"], "type": t["type"], "tier": int(t["tier"]), "what": t["what"],
                       "reason": t["reason"], "from_index_reading": "array_index" in t["evidence"],
                       "from_game_code": "game-loader" in t["evidence"],
                       "from_ck_test": "round-trip test" in t["evidence"]})
        checks[-1].update(CHECK_TEXT.get(t["id"], {}))
    assets = run_json([args.skqew, "check-assets", "--list-checks", "--json"])
    meta = {"skqe_commit": commit, "released_db_schema": schema}
    reasons = {r["id"]: {k: r[k] for k in ("why_short", "why_steps", "confidence", "consequence_esm",
                                           "consequence_esp")}
               for r in read_csv(os.path.join(data, "persistence_reasons.csv"))}
    catalog = {"persistence": reasons, "meta": meta, "rules": out_rules, "checks": sorted(checks, key=lambda c: c["id"]),
               "assets": assets}
    with open(os.path.join(HERE, "..", "data", "catalog.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(catalog, f, indent=1, sort_keys=True, ensure_ascii=True)
        f.write("\n")
    print(len(out_rules), "rules,", len(checks), "structural checks,", len(assets), "asset checks")


if __name__ == "__main__":
    main()
