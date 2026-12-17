"""Collect what the five base masters hold into data/base_masters.json: which records lack a subrecord, what
SkQE's check reports, how many stored values are outside each range the pages state, and which flag bits are set.
Game files are only read.

Run by a maintainer when SkQE or a stated range changes; the site build needs only data/. The ranges and flag
values are read from a built site, so build first, then run this, then build again.

usage: python tools/extract_base.py --released-db <db> --released-skqe <skqe.exe> --skqe-w <skqe-w.exe>
           --data <game Data> [--site site]
The database is one the released skqe built from the five base masters alone.
"""
import argparse
import json
import os

import basecount


def main():
    ap = argparse.ArgumentParser()
    for name in ("--released-db", "--released-skqe", "--skqe-w", "--data"):
        ap.add_argument(name, required=True)
    ap.add_argument("--site", default=os.path.join(basecount.ROOT, "site"))
    a = ap.parse_args()
    database = basecount.Database(a.released_db)
    limits, bits = {}, {}
    for key, sub in sorted(database.data["subs"].items()):
        widths = {}
        for row in sub["rows"]:
            if row["p"]:
                digits = "".join(c for c in row["t"].split(",")[0].split("int")[-1] if c.isdigit())
                widths[row["p"]] = max(widths.get(row["p"], 0), int(digits or 32))
        for path, block in basecount.valid_blocks(basecount.field_page(a.site, key)):
            for _, words in basecount.stated_limits(block):
                found = database.outside(key, path, words)
                if found and found["outside"]:
                    limits["%s|%s|%s" % (key, path, words)] = found
            if "Flag bits:" in block or "No name is known for bit" in block:
                found = database.bits_set(key, path, widths.get(path, 32))
                if found is not None:
                    bits[key + "|" + path] = {str(n): c for n, c in found.items()}
    print(len(limits), "ranges with values outside,", len(bits), "flag values counted", flush=True)
    presence, records = basecount.presence(a.released_skqe, a.data, database)
    print(len(presence), "subrecords counted", flush=True)
    findings = basecount.check_findings(a.skqe_w, a.data)
    out = {"limits": limits, "bits": bits, "presence": presence, "records": records, "findings": findings,
           "refs": database.references(),
           "values": {"%s|%s" % x: database.values_of(*x) for x in basecount.NOT_FLAGS}}
    with open(os.path.join(basecount.ROOT, "data", "base_masters.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
        f.write("\n")
    print(len(findings), "kinds of finding")


if __name__ == "__main__":
    main()
