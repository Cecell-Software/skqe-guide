"""Fail when anything that will be public breaks the public-text rules.

usage: python tools/check_public.py [--site site]
Scans the built site and the committed inputs (data/, content/, tools/, README).
"""
import argparse
import csv
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
OWN = "check_public.py"
ACKNOWLEDGEMENT = ("content/about.html", "about/index.html")

FORBIDDEN = [
    ("local path", r"\b[A-Za-z]:\\|\b[C-Z]:/(?!/)|/[a-z]/projects|/[a-z]/shared|SteamLibrary|AppData[\\/]Local[\\/]Temp"),
    ("personal data", r"[A-Za-z0-9._%+-]+@(?!users\.noreply)[A-Za-z0-9.-]+\.[a-z]{2,}"),
]
EDITOR = r"xedit|tes5edit|sseedit|wbDefinitions"
PLUGINS_ALLOWED = {"mymod.esp", "skyrim.esm", "update.esm", "dawnguard.esm", "hearthfires.esm", "dragonborn.esm"}
# words before these names are ordinary text, so only the last token is compared
PLUGIN_NAME = r"[A-Za-z0-9_'()\[\]-]+\.es[pml]\b"


def files(base, label=""):
    for folder, dirs, names in os.walk(base):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
        for n in names:
            path = os.path.join(folder, n)
            yield path, label + os.path.relpath(path, base).replace("\\", "/")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default=os.path.join(ROOT, "site"))
    args = ap.parse_args()
    todo = list(files(args.site))
    if not todo:
        sys.exit("no built site at " + args.site)
    for part in ("data", "content", "tools", ".github"):
        todo += files(os.path.join(ROOT, part), part + "/")
    todo.append((os.path.join(ROOT, "README.md"), "README.md"))
    rules = [(name, re.compile(rx, re.I)) for name, rx in FORBIDDEN]
    # More patterns the maintainer keeps locally (one per line); the file is not committed.
    private = os.path.join(os.path.dirname(os.path.abspath(__file__)), "private_patterns.txt")
    if os.path.exists(private):
        with open(private, encoding="utf-8") as f:
            rules += [("private pattern", re.compile(x.strip(), re.I)) for x in f if x.strip() and not x.startswith("#")]
    editor, plugin = re.compile(EDITOR, re.I), re.compile(PLUGIN_NAME, re.I)
    bad = []
    for path, name in todo:
        if name.endswith((OWN, "MPL-2.0.txt", "private_patterns.txt")):
            continue
        with open(path, "rb") as f:
            raw = f.read()
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError as e:
            bad.append((name, "not ASCII", repr(raw[max(0, e.start - 20):e.start + 20])))
            continue
        for label, rx in rules:
            m = rx.search(text)
            if m:
                bad.append((name, label, text[max(0, m.start() - 40):m.end() + 20].replace("\n", " ")))
        if name not in ACKNOWLEDGEMENT:
            m = editor.search(text)
            if m:
                bad.append((name, "editor named outside the acknowledgement page",
                            text[max(0, m.start() - 40):m.end() + 20].replace("\n", " ")))
        for found in plugin.findall(text):
            if found.lower().strip("'()[]") not in PLUGINS_ALLOWED:
                bad.append((name, "plugin name", found))
    # the public evidence file names fields only by their plain paths, never in an analyst's words
    with open(os.path.join(ROOT, "data", "fields.json"), encoding="utf-8") as f:
        subs = json.load(f)["subs"]
    with open(os.path.join(ROOT, "data", "field_evidence_public.csv"), encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            rows = subs.get(r["record_type"] + "." + r["sig"], {}).get("rows", [])
            if r["path"] and not any(r["path"] in (x["p"], x["r"]) for x in rows):
                bad.append(("data/field_evidence_public.csv", "path is not a plain field path", r["path"]))
    for item in bad[:40]:
        print("%s: %s: %s" % item)
    print("check_public: %d file(s) scanned, %d problem(s)" % (len(todo), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
