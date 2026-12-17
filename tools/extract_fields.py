"""Collect the field catalog the field pages are generated from into data/fields.json.

Run by a maintainer when SkQE changes; the site build needs only data/.

usage: python tools/extract_fields.py --skqe <skqe checkout> --skqe-w <skqe-w.exe>
           --released-db <build-db made by the released skqe>
"""
import argparse
import csv
import json
import os
import re
import sqlite3
import subprocess

from layout import layout

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(line for line in f if not line.startswith("#")))


def reference_tables(path):
    """The lookup tables of ut_reference.sql, loaded by SQLite itself."""
    db = sqlite3.connect(":memory:")
    with open(path, encoding="utf-8") as f:
        db.executescript(f.read())
    out = {}
    for word, table in (("enum", "label"), ("flag", "label")):
        number = "value" if word == "enum" else "bit"
        kinds = {name: [] for (name,) in db.execute("select kind_name from ut_%s_kinds order by kind_name" % word)}
        columns = [r[1] for r in db.execute("pragma table_info(ut_%s_values)" % word)]
        number = "value" if "value" in columns else ("bit" if "bit" in columns else "position")
        for name, n, label in db.execute(
                "select k.kind_name, v.%s, v.%s from ut_%s_values v join ut_%s_kinds k on k.id = v.fk_kind "
                "order by k.kind_name, v.%s" % (number, table, word, word, number)):
            kinds[name].append([n, label])
        out[word] = kinds
    # names shown for values no database column is linked to (SkQE's describe): "RT.SIG.field" -> [word, list]
    out["value_links"] = {}
    if db.execute("select 1 from sqlite_master where name = 'ut_value_links'").fetchone():
        for rt, sub, field, enum_kind, flag_kind in db.execute("select * from ut_value_links"):
            out["value_links"]["%s.%s.%s" % (rt, sub, field)] = ["enum", enum_kind] if enum_kind else ["flag", flag_kind]
    out["functions"] = [list(r) for r in db.execute(
        "select func_index, name, param1_fmt, param2_fmt from ut_ctda_functions order by func_index")]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skqe", required=True)
    ap.add_argument("--released-db", dest="db",
                    help="without it, the released columns already in data/fields.json are kept")
    ap.add_argument("--skqe-w", required=True, dest="skqew", help="for the record types a FormID field may name")
    args = ap.parse_args()
    data = os.path.join(args.skqe, "data")
    with open(os.path.join(data, "patterns.json"), encoding="utf-8") as f:
        patterns = json.load(f)
    names, display = patterns.get("_names", {}), patterns.get("_display", {})
    multi, localized = set(patterns.get("_multi", [])), patterns.get("_lstrings", {})

    columns = {}
    if args.db:
        db = sqlite3.connect("file:%s?mode=ro" % args.db.replace("\\", "/"), uri=True)
        for rt, path, table, column, kind, enum_kind, flag_kind, disp in db.execute(
                "select t.record_type, c.path, c.table_name, c.column_name, t.kind, c.enum_kind, c.flag_kind, "
                "c.disp_transform from st_columns c join st_tables t on t.table_name = c.table_name "
                "where c.path is not null order by t.record_type, c.path, c.table_name"):
            if (rt, path) not in columns or kind == "type":
                columns[(rt, path)] = [table, column, enum_kind, flag_kind, disp]
    else:
        with open(os.path.join(ROOT, "data", "fields.json"), encoding="utf-8") as f:
            columns = {tuple(k.split(".", 1)): v for k, v in json.load(f)["columns"].items()}

    order = {}
    for r in read_csv(os.path.join(data, "field_order.csv")):
        order.setdefault(r["record_type"], []).append(
            [r["field_signature"], int(r["position"]), r["group"], 1 if r["always"] else 0])

    subs = {}
    for key, pattern in patterns.items():
        if key.startswith("_"):
            continue
        rt, sig = key.split(".", 1)
        rows = layout(pattern, sig, names.get(key) or names.get("*." + sig) or {})
        sub = {"rows": rows}
        if key in display:
            sub["display"] = display[key]
        if key in multi:
            sub["multi"] = 1
        if key in localized:
            sub["strings"] = localized[key]
        subs[key] = sub

    # "RT.SIG|path" -> the record types SkQE's editor accepts there, where it restricts them
    targets = {}
    for key, sub in subs.items():
        rt, sig = key.split(".", 1)
        if sig == "Record Header" or not any(r["t"] == "formid" for r in sub["rows"]):
            continue
        answer = subprocess.run([args.skqew, "describe", "--type", rt, "--field", sig, "--json"], capture_output=True)
        for leaf in json.loads(answer.stdout.decode("utf-8")).get("leaves", []):
            if leaf["kind"] == "formid" and leaf["targets"] != "any":
                targets[key + "|" + leaf["field"]] = leaf["targets"]

    tables = reference_tables(os.path.join(data, "ut_reference.sql"))
    commit = subprocess.run(["git", "-C", args.skqe, "rev-parse", "--short", "HEAD"],
                            capture_output=True, text=True).stdout.strip()
    out = {"meta": {"skqe_commit": commit}, "targets": targets,
           "subs": subs, "order": order,
           "enums": tables["enum"], "flags": tables["flag"], "functions": tables["functions"],
           "value_links": tables["value_links"],
           "columns": {"%s.%s" % k: v for k, v in columns.items() if k[1].split(".")[0].split("[")[0] != ""}}
    with open(os.path.join(ROOT, "data", "fields.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
        f.write("\n")
    print(len(subs), "subrecords,", len(order), "ordered types,", len(tables["enum"]), "enum kinds,",
          len(tables["flag"]), "flag kinds,", len(tables["functions"]), "functions,", len(columns), "columns")


if __name__ == "__main__":
    main()
