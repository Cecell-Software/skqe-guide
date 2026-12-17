"""One real record for every construct of SkQE's pattern language, into data/pattern_examples.json, and the
catalog's patterns into data/patterns.json, and the record counts of the five base masters into
data/record_counts.csv. Game files are only read.

Run by a maintainer when SkQE changes; the site build needs only data/.

usage: python tools/extract_examples.py --skqe <skqe checkout> --released-skqe <skqe.exe> --skqe-w <skqe-w.exe>
           --data <game Data>
The values come from the released skqe (to find a record) and from "skqe-w show" (the bytes and each value).
"""
import argparse
import json
import os
import subprocess

from constructs import constructs, decode

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
MASTERS = ["Skyrim.esm", "Update.esm", "Dawnguard.esm", "HearthFires.esm", "Dragonborn.esm"]
TRIES = 25          # catalog entries tried for one construct before it is left without an example
MAX_BYTES, MAX_VALUES, MAX_TEXT = 48, 10, 60


def main():
    ap = argparse.ArgumentParser()
    for name in ("--skqe", "--released-skqe", "--skqe-w", "--data"):
        ap.add_argument(name, required=True)
    a = ap.parse_args()
    with open(os.path.join(a.skqe, "data", "patterns.json"), encoding="utf-8") as f:
        patterns = json.load(f)

    def run(args):
        p = subprocess.run(args, capture_output=True)
        return p.stdout.decode("utf-8", "replace") if p.returncode == 0 else ""

    counts = {}
    for master in MASTERS:
        info = json.loads(run([a.released_skqe, "info", os.path.join(a.data, master), "--json"]))
        for rt, n in info["records_by_type"].items():
            counts.setdefault(rt, {})[master] = n

    exported = {}

    def records(key, master):
        """FormIDs of the records of the master that have this subrecord."""
        rt, sig = key.split(".", 1)
        if not counts.get(rt, {}).get(master):
            return []
        if (master, key) not in exported:
            text = run([a.released_skqe, "export", os.path.join(a.data, master), "--type", rt, "--fields", sig])
            rows = json.loads(text) if text else []
            exported[(master, key)] = [r["form"] for r in rows if r["fields"].get(sig) not in (None, [], "")]
        return exported[(master, key)]

    shown = {}

    def show(master, form):
        if (master, form) not in shown:
            text = run([a.skqe_w, "show", os.path.join(a.data, master), "--form", form])
            shown[(master, form)] = json.loads(text) if text else None
        return shown[(master, form)]

    def example(key):
        rt, sig = key.split(".", 1)
        if sig == "Record Header" or any(not 32 < ord(c) < 127 for c in sig):
            return None
        for master in MASTERS:
            for form in records(key, master)[:3]:
                record = show(master, form)
                for sub in (record or {}).get("subs", []):
                    if sub["sig"] != sig or not sub.get("values"):
                        continue
                    values = []
                    for v in sub["values"][:MAX_VALUES]:
                        value = v.get("text") or v.get("value")
                        if isinstance(value, str) and len(value) > MAX_TEXT:
                            value = value[:MAX_TEXT] + "..."
                        values.append([v.get("path", ""), v.get("offset"), v.get("size"), value])
                    editor = [s["values"][0]["value"] for s in record["subs"]
                              if s["sig"] == "EDID" and s.get("values")]
                    return {"key": key, "record": "%s %s" % (rt, form), "edid": editor[0] if editor else "",
                            "size": sub["size"], "hex": sub["hex"][:2 * MAX_BYTES], "values": values,
                            "values_total": len(sub["values"])}
        return None

    out, missing = {}, []
    for token, uses in sorted(constructs(patterns).items()):
        for _, _, key in uses[:TRIES]:
            found = example(key)
            if found:
                out[token] = found
                break
        else:
            missing.append(token)
        print(token, "->", out.get(token, {}).get("record", "NONE"), flush=True)

    def dump(name, value):
        with open(os.path.join(ROOT, "data", name), "w", encoding="utf-8", newline="\n") as f:
            json.dump(value, f, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
            f.write("\n")

    dump("pattern_examples.json", out)
    dump("patterns.json", {k: decode(v) for k, v in patterns.items() if not k.startswith("_")})
    with open(os.path.join(ROOT, "data", "record_counts.csv"), "w", encoding="utf-8", newline="\n") as f:
        f.write("record_type,plugin,records\n")
        for rt in sorted(counts):
            for master in MASTERS:
                if counts[rt].get(master):
                    f.write("%s,%s,%d\n" % (rt, master, counts[rt][master]))
    print(len(out), "examples; without one:", missing)


if __name__ == "__main__":
    main()
