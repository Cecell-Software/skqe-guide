"""Generate the SkQE error guide into site/ from data/ and content/. Python 3, no packages.

usage: python tools/build.py [--out site]
"""
import argparse
import collections
import csv
import html
import json
import os
import re
import shutil
import urllib.parse

import sqlgen

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

# ---- the one place for release and site facts ---------------------------------------
SITE_URL = "https://cecell-software.github.io/skqe-guide/"
SITE_REPO = "cecell-software/skqe-guide"
SKQE_W_RELEASE_NOTE = ("skqe-w is not in a public release yet. It arrives with the next release of SkQE, "
                       "so these skqe-w commands cannot be run from a download today.")
SKQE_RELEASE_NOTE = "The skqe commands and the SQL work with the released SkQE 0.98."
# -------------------------------------------------------------------------------------

TIER_NAMES = {1: "benign", 2: "warning", 3: "serious", 4: "critical"}
FAMILY_OF_KIND = {
    "ck_range": "RANGE", "game_range": "RANGE", "sentinel": "RANGE", "enum": "ENUM",
    "flags_known_bits": "FLAGS", "truncation": "TRUNC", "cross_record": "REF", "cross_field": "COMBO",
    "persistence": "PERSIST", "assert": "SIZE", "default_when_absent": "DEFAULT",
    "structural": "FILE", "asset_nif": "NIF", "asset_hkx": "HKX", "asset_dds": "DDS", "asset_pex": "PEX",
}
FAMILIES = [
    ("RANGE", "Values outside a range", "A number outside the values the Creation Kit or the game takes."),
    ("ENUM", "Unknown choices", "A numbered choice that is not one of the named ones."),
    ("FLAGS", "Unknown flag bits", "Flag bits that no name is known for."),
    ("TRUNC", "Values that get cut off", "A number that does not fit where it is later kept."),
    ("REF", "Wrong or missing references", "A FormID that points at the wrong kind of record, at nothing, or in a circle."),
    ("COMBO", "Fields that disagree", "Two values in one record that do not fit together."),
    ("PERSIST", "Persistent flag", "A reference that needs the Persistent flag and does not have it."),
    ("SIZE", "Sizes, counts and shapes", "A field of the wrong length or a list in the wrong shape."),
    ("FILE", "Plugin file structure", "Damage and inconsistencies in the plugin file itself."),
    ("NIF", "Meshes", "Mesh files Skyrim SE cannot use, or may not."),
    ("HKX", "Animations and behaviours", "Havok files Skyrim SE cannot use, or may not."),
    ("DDS", "Textures", "Damaged or odd texture files."),
    ("PEX", "Compiled scripts", "Script calls that depend on the load order."),
    ("DEFAULT", "Retired: defaults", "Codes that only described a default value. Nothing is checked."),
]
# the four effect labels a code page can carry; only evidence rows choose anything but the last
LABELS = {"confirmed": ("yes", "Effect confirmed"), "none": ("none", "No harmful effect known"),
          "expected": ("expected", "Expected, not a fault"), "unconfirmed": ("no", "Effect not confirmed")}
RECORDED = "Recorded with this check, not confirmed by evidence:"
# expected-value texts that are not English in SkQE's validation_rules.csv; corrected here, to be fixed there
GRAMMAR = re.compile(r"^it must (the number of .*?) is ")
# export names the released skqe does not fill: (record type, field) -> what to export instead (None: nothing)
EXPORT_AS = {("PACK", "PTDA.value"): "PTDA"}
NOT_EXPORTED = {("REGN", "RDOT")}
FIELD_KEYS = set()       # "TYPE.SIG" of every subrecord that has a field page
esc = lambda s: html.escape(s, quote=True)


def natural(text):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text)]


def slug(key):
    return re.sub(r"[^A-Za-z0-9_]+", "-", key)


def sentence(text):
    text = text.strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text[-1] in ".?!" else text + "."


def filled(text):
    """A persistence reason's sentence with its placeholders written out."""
    for mark, words in (("{ref}", "the reference"), ("{base}", "its base object"), ("{referrer_type}", "record"),
                        ("{referrer}", "another record"), ("{field}", "a field")):
        text = text.replace(mark, words)
    text = re.sub(r"\ba (a|an|the|another) ", r"\1 ", text)
    if "{" in text:
        raise SystemExit("unknown placeholder in a persistence reason: " + text)
    return sentence(text)


def record_names():
    """Record type -> the name shown beside it (data/record_names.csv: the Creation Kit's and modding usage)."""
    with open(os.path.join(ROOT, "data", "record_names.csv"), encoding="utf-8", newline="") as f:
        return {r["record_type"]: r["name"] for r in csv.DictReader(f)}


# ---- registry ------------------------------------------------------------------------

def registry(entries):
    """Assign codes: kept for ids that already have one, appended otherwise, never reused."""
    path = os.path.join(ROOT, "data", "check_codes.csv")
    known = []
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            known = list(csv.DictReader(f))
    have = {r["old_id"] for r in known}
    last = collections.defaultdict(int)
    for r in known:
        last[r["family"]] = max(last[r["family"]], int(r["code"].rsplit("-", 1)[1]))
    order = [f[0] for f in FAMILIES]
    new = sorted((e for e in entries if e[0] not in have),
                 key=lambda e: (order.index(FAMILY_OF_KIND[e[1]]), natural(e[0])))
    for old, kind in new:
        family = FAMILY_OF_KIND[kind]
        last[family] += 1
        known.append({"code": "%s-%04d" % (family, last[family]), "old_id": old, "kind": kind, "family": family})
    if new:
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, ["code", "old_id", "kind", "family"], lineterminator="\n")
            w.writeheader()
            w.writerows(known)
    return {r["old_id"]: r for r in known}


# ---- page shell ----------------------------------------------------------------------

class Site:
    def __init__(self, out):
        self.out = out
        self.written = set()
        self.meta = {}

    def write(self, rel, text):
        path = os.path.join(self.out, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if rel in self.written:
            raise SystemExit("two pages for " + rel)
        self.written.add(rel)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text.encode("ascii", "xmlcharrefreplace").decode("ascii"))

    def page(self, rel, title, body, scripts=(), description=""):
        up = "../" * rel.count("/")
        canonical = SITE_URL + rel.replace("index.html", "")
        tags = "".join('<script src="%sassets/%s" defer></script>' % (up, s) for s in ("search.js",) + tuple(scripts))
        meta = '<meta name="description" content="%s">' % esc(description) if description else ""
        self.write(rel, (
            '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<title>%s</title>\n%s<link rel="canonical" href="%s">\n'
            '<link rel="stylesheet" href="%sassets/style.css">\n</head>\n<body data-root="%s">\n'
            '<header><a class="home" href="%sindex.html">SkQE encyclopedia</a>\n'
            '<form id="jump" role="search" autocomplete="off"><input id="q" type="search" '
            'placeholder="Code, record or field" aria-label="Search"><button>Go</button></form>\n'
            '<ul id="hits" hidden></ul></header>\n<main>\n%s\n</main>\n'
            '<footer><p><a href="%sindex.html">All families</a> | <a href="%stypes/index.html">Checks by record type</a> | '
            '<a href="%sfields/index.html">Record types and fields</a> | '
            '<a href="%sabout/index.html">About and licences</a></p>\n'
            '<p>Generated from SkQE source %s. Text: CC BY-SA 4.0; names taken from the catalog keep their '
            'own terms.</p></footer>\n%s\n</body>\n</html>\n')
            % (esc(title), meta, esc(canonical), up, up, up, body, up, up, up, up, self.meta["skqe_commit"], tags))

    def redirect(self, rel, target, label):
        self.write(rel, (
            '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>%s</title>\n'
            '<meta http-equiv="refresh" content="0; url=%s">\n<meta name="robots" content="noindex">\n'
            '<link rel="canonical" href="%s">\n</head>\n<body>\n<p>%s is now <a href="%s">%s</a>.</p>\n'
            '</body>\n</html>\n') % (esc(label), esc(target[0]), esc(SITE_URL + target[1]), esc(label),
                                    esc(target[0]), esc(target[2])))


# ---- shared blocks -------------------------------------------------------------------

def badge(tier, settled):
    if not tier:
        return '<span class="tier t0">not checked</span>'
    note = "" if settled else " <em>proposed</em>"
    return '<span class="tier t%d">%d %s%s</span>' % (tier, tier, TIER_NAMES[tier], note)


def effect_tag(effect):
    css, text = LABELS[effect]
    return '<span class="effect %s" data-effect="%s">%s</span>' % (css, effect, text)


def effect_of(rows):
    """The label the evidence rows of one rule at one field support."""
    if any(r["confirms"] == "yes" for r in rows):
        return "confirmed"
    for effect in ("none", "expected"):
        if any(r["effect"] == effect for r in rows):
            return effect
    return "unconfirmed"


def table(headers, rows, cls=""):
    head = "".join("<th>%s</th>" % h for h in headers)
    return ('<div class="scroll"><table%s><thead><tr>%s</tr></thead><tbody>\n%s\n</tbody></table></div>'
            % (' class="%s"' % cls if cls else "", head, "\n".join(rows)))


def section(title, *parts):
    return "<section><h2>%s</h2>\n%s\n</section>" % (title, "\n".join(p for p in parts if p))


def para(text, cls=""):
    return '<p%s>%s</p>' % (' class="%s"' % cls if cls else "", esc(text))


def code_block(text):
    return "<pre><code>%s</code></pre>" % esc(text)


def bullets(items):
    return "<ul>%s</ul>" % "".join("<li>%s</li>" % i for i in items) if items else ""


def report(code, up):
    url = "https://github.com/%s/issues/new?title=%s" % (SITE_REPO, urllib.parse.quote(code + ": "))
    return ('<p class="report"><a href="%s" rel="noopener">Report a problem with %s</a> (opens a new issue on '
            'GitHub; do not attach private files).</p>' % (url, esc(code)))


def rows_table(items, up):
    """The Severity / Description / Error code table. items: (tier, settled, description, code, url)."""
    rows = []
    for tier, settled, text, code, url in items:
        rows.append('<tr data-tier="%d"><td>%s</td><td>%s</td><td><a href="%s%s">%s</a></td></tr>'
                    % (tier, badge(tier, settled), esc(text), up, url, code))
    bar = ('<div class="filter"><input type="search" class="rowfilter" placeholder="Filter this table" '
           'aria-label="Filter this table"><select class="tierfilter" aria-label="Severity">'
           '<option value="">All severities</option><option value="4">4 critical</option>'
           '<option value="3">3 serious</option><option value="2">2 warning</option>'
           '<option value="1">1 benign</option><option value="0">not checked</option></select>'
           '<span class="count"></span></div>')
    return bar + table(["Severity", "Description", "Error code"], rows, "codes")


# ---- commands ------------------------------------------------------------------------

def shell_arg(text):
    return '"%s"' % text if re.search(r"[^A-Za-z0-9_.,*-]", text) else text


def not_exported(rt, field):
    return (rt, field.split(".")[0]) in NOT_EXPORTED


def export_command(rt, fields):
    fields = [EXPORT_AS.get((rt, f), f) for f in fields if not not_exported(rt, f)]
    names = list(dict.fromkeys(["EDID"] + fields))
    return "skqe export MyMod.esp --type %s --fields %s --csv" % (rt, shell_arg(",".join(names)))


def check_command(rule):
    extra = ""
    if rule["kind"] in ("cross_record", "persistence"):
        extra += " --data Data"
    if rule["severity"] == "info":
        extra += " --validation info"
    return "skqe-w check MyMod.esp%s --rule %s --json" % (extra, rule["id"])


BUILD_DB = "skqe build-db --out mymod.db --data Data --load-order plugins.txt"
PLACEHOLDERS = ("In these commands MyMod.esp is your plugin, Data is your game's Data folder and plugins.txt is "
                "your load order file.")


def leaf_options(place):
    leaf = place["leaf"][0] if place["leaf"] else {}
    return leaf.get("options", [])


def place_sql(rule, place):
    rt = place["key"].split(".", 1)[0]
    names = place["fields"]
    value = place["columns"].get(names[0]) if len(names) == 1 else None
    others = {ref: place["columns"].get(name) for ref, name in place.get("refs", {}).items()}
    if rule["kind"] == "persistence":
        return None, False, False
    sql, exact, targets = (None, False, False)
    if rule["status"] == "expr":
        sql, exact, targets = sqlgen.rule_sql(rule["expr"], value, others, leaf_options(place))
    if sql is None and value is not None:
        sql = sqlgen.listing_sql(value)
    # A query is exact only when it applies every condition the check applies: not for a value that exists
    # in one arm of a union, an entry count, a whole-number test on a float, or a case measured to differ.
    if exact and (re.search(r"case|default|#count", rule["path"]) or "int(v)" in rule["expr"]
                  or place.get("candidates")):
        exact = False
        return sql, "candidates", targets
    return sql, exact, targets


HEADER_COLUMNS = {
    "flags": ("printf('0x%08X', f.flags) AS record_flags", "The record flags are the flags column of forms."),
    "form_version": ("f.form_version", "The form version is the form_version column of forms."),
}


def see_data(rule, place):
    rt, sig = place["key"].split(".", 1)
    parts = ["<h3>Run the check itself</h3>", para(SKQE_W_RELEASE_NOTE, "release"),
             code_block(check_command(rule)),
             para("skqe-w names this check %s in its output." % rule["id"])]
    parts.append("<h3>Look at the values with skqe</h3>")
    if sig == "Record Header":
        column = HEADER_COLUMNS.get(rule["leaf"])
        if column:
            parts.append(para("This value is not an export field. Build a database and read it there. " + column[1] +
                              " The query lists the values; it does not apply the check."))
            parts.append(code_block(BUILD_DB))
            parts.append(code_block("SELECT (SELECT name FROM plugins WHERE plugin_no = f.form_key >> 24) || ':' ||\n"
                                    "       printf('%%06X', f.form_key & 0xFFFFFF) AS form, f.edid,\n"
                                    "       %s\nFROM forms f\nWHERE f.type = '%s';" % (column[0], rt)))
        else:
            parts.append(para("The released SkQE 0.98 does not show this value: it is not an export field and the "
                              "database has no column for it."))
    elif rt == "TES4":
        parts.append(code_block("skqe info MyMod.esp --json"))
    else:
        fields = list(place["fields"]) + sorted(set(place.get("refs", {}).values()) - set(place["fields"]))
        parts.append(code_block(export_command(rt, fields) + "\nskqe fields MyMod.esp %s" % rt))
        note = "Export lists the values of every record of the type; it does not filter."
        if any(not_exported(rt, f) for f in fields):
            note += " The released SkQE 0.98 does not export the value this check judges."
        elif any((rt, f) in EXPORT_AS for f in fields):
            note += " SkQE 0.98 does not export this value on its own, so the command exports the whole subrecord."
        parts.append(para(note))
    sql, exact, targets = place_sql(rule, place)
    if sql:
        parts.append("<h3>Search a whole load order with SQL</h3>")
        parts.append(code_block(BUILD_DB))
        if exact == "candidates":
            text = ("This query lists candidates. It does not reproduce every condition of the check, so not "
                    "every row is a failure.")
        elif exact:
            text = "This query lists the stored values that fail the check, in every copy of every record."
            if targets:
                text += (" It cannot tell an empty reference from a missing field (both are NULL), and it reports "
                         "references to the engine's built-in forms (object IDs below 000800 in Skyrim.esm), which "
                         "are not records.")
        else:
            text = "This query only lists the stored values; the check itself is not written in SQL here."
        parts.append(para(text))
        parts.append(code_block(sql))
    parts.append(para(PLACEHOLDERS + " " + SKQE_RELEASE_NOTE, "note"))
    return section("See the same data with SkQE", *parts)


# ---- what, dangers, knowledge --------------------------------------------------------

def values_table(place):
    if not place["leaf"]:
        return ""
    leaf = place["leaf"][0]
    out = []
    if leaf.get("options"):
        out.append("<h3>Named values</h3>")
        out.append(table(["Value", "Name"], ["<tr><td>%d</td><td>%s</td></tr>" % (n, esc(t)) for n, t in leaf["options"]]))
    if leaf.get("flags"):
        out.append("<h3>Named flag bits</h3>")
        out.append(table(["Bit", "Mask", "Name"], ["<tr><td>%d</td><td>0x%X</td><td>%s</td></tr>" % (n, 1 << n, esc(t))
                                                   for n, t in leaf["flags"]]))
    return "\n".join(out)


def what_section(rule, place, persistence):
    parts = [para("The check reports a value when this is not true: " + rule["expect"] + ".")]
    if place.get("when"):
        parts.append(para("It applies only %s." % place["when"]))
    if rule["status"] == "expr":
        parts.append("<p>Rule, as SkQE evaluates it (<code>v</code> is the value):</p>" + code_block(rule["expr"]))
    else:
        parts.append(para("This rule is written into the skqe-w program rather than as an expression. In its "
                          "words: " + rule["expr"] + "."))
    reason = persistence.get(rule["id"])
    if reason:
        parts.append(para("The reason: " + filled(reason["why_short"])))
        parts.append(bullets([esc(filled(x)) for x in reason["why_steps"].split("|")]))
    return section("What it looks for", *parts)


def field_name(place):
    rt, sig = place["key"].split(".", 1)
    if place.get("name"):
        return "%s %s" % (rt, place["name"])
    if len(place["fields"]) == 1 and place["fields"][0] != sig:
        return "%s %s" % (rt, place["fields"][0])
    return "%s %s" % (rt, sig)


def shown_field(rule, place):
    """The value the check judges, as the pages name it."""
    if place["key"].endswith("Record Header"):
        return {"flags": "record flags", "form_version": "form version", "vc1": "version control info 1",
                "vc2": "version control info 2"}[rule["leaf"]]
    return place.get("name") or ", ".join(place["fields"])


def where_section(rule, place, up):
    rt, sig = place["key"].split(".", 1)
    import fieldpages
    link = up + fieldpages.field_url(rt, sig)
    rows = [("Record type", "%s - %s" % (rt, record_names()[rt])),
            ("Subrecord", sig + (" (%s)" % place["display"] if place.get("display") else ""))]
    rows.append(("Field", shown_field(rule, place)))
    if place["leaf"]:
        rows.append(("Stored as", place["leaf"][0]["type"]))
        targets = place["leaf"][0].get("targets")
        if isinstance(targets, list):
            rows.append(("Catalog lists these target types", ", ".join(targets)))
    elif rule["leaf"] and sig != "Record Header" and not place.get("name"):
        rows.append(("Value judged", rule["leaf"]))
    if place.get("refs"):
        rows.append(("Also reads", ", ".join(sorted(set(place["refs"].values())))))
    return section("Where it looks",
                   table(["", ""], ["<tr><th>%s</th><td>%s</td></tr>" % (esc(a), esc(b)) for a, b in rows], "kv"),
                   '<p><a href="%s">The field page of %s %s</a></p>' % (link, rt, esc(fieldpages.shown(sig)))
                   if place["key"] in FIELD_KEYS else "",
                   "" if rule.get("judged_count") else values_table(place))


def judge(rule, place, evidence, persistence):
    """(effect, dangers, effects, possible, known): what is established for this rule at this field.

    Only evidence rows make a claim. The check's own recorded reason is listed as not confirmed unless a
    hand-judged evidence row covers it."""
    rows = evidence.get((rule["id"], place["key"]), [])
    reason = persistence.get(rule["id"])
    text = ("In a master: " + reason["consequence_esm"]) if reason else (rule["why"] or rule["reason"])
    effect = effect_of(rows)
    dangers = [r["sentence"] for r in rows if r["confirms"] == "yes"]
    effects = [r["sentence"] for r in rows if r["effect"] in ("none", "expected")]
    possible = [sentence(text)] if text and not any(r["covers"] == "yes" for r in rows) else []
    known = [r["sentence"] for r in rows]
    if rule["from_game_code"]:
        known.append("The game's loading code was read for this check.")
    if rule["kind"] in ("enum", "flags_known_bits"):
        known.append("The names come from SkQE's catalog. A value without a name is one the catalog does not know; "
                     "that alone does not show that the game mishandles it.")
    return effect, dedupe(dangers), dedupe(effects), dedupe(possible), dedupe(known)


def dedupe(items):
    return list(dict.fromkeys(items))


def dangers_section(effect, dangers, effects, possible, tier, settled, note=""):
    parts = []
    if effect == "confirmed":
        parts.append(bullets([esc(d) for d in dangers]))
        if effects:
            parts.append(bullets([esc(e) for e in effects]))
    elif effects:
        parts.append(para(LABELS[effect][1] + ":"))
        parts.append(bullets([esc(e) for e in effects]))
    else:
        parts.append(para("The effect of a value that fails this check has not been confirmed."))
    if possible:
        parts.append("<p>%s</p>" % RECORDED + bullets([esc(p) for p in possible]))
    if note:
        parts.append(para(note))
    if tier:
        parts.append("<p>Severity: %s%s</p>" % (badge(tier, settled), "" if settled else
                     ". The tier is a proposal and may change."))
    return section("Potential dangers" if effect in ("confirmed", "unconfirmed") else "Effect", *parts)


def not_master_note(reason):
    if not reason:
        return ""
    text = re.sub(r"^none: ", "", reason["consequence_esp"])
    return "In a plugin that is not a master there is no effect, because " + text.rstrip(".") + "."


def known_section(known):
    if not known:
        return section("How it is known", para("No separate evidence has been recorded for this check. It rests on "
                                               "SkQE's definition of the field."))
    return section("How it is known", bullets([esc(k) for k in known]))


def key_url(code, key):
    return "codes/%s/%s/index.html" % (code, slug(key))


# ---- build ---------------------------------------------------------------------------

def build(out, pick=None):
    with open(os.path.join(ROOT, "data", "catalog.json"), encoding="utf-8") as f:
        catalog = json.load(f)
    evidence = collections.defaultdict(list)
    with open(os.path.join(ROOT, "data", "evidence_public.csv"), encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            evidence[(row["rule_id"], row["key"])].append(row)
    with open(os.path.join(ROOT, "data", "field_notes.csv"), encoding="utf-8", newline="") as f:
        notes = list(csv.DictReader(f))
    with open(os.path.join(ROOT, "data", "sql_candidates.csv"), encoding="utf-8", newline="") as f:
        differ = {(r["rule_id"], r["key"]) for r in csv.DictReader(f)}
    with open(os.path.join(ROOT, "data", "fields.json"), encoding="utf-8") as f:
        FIELD_KEYS.update(json.load(f)["subs"])
    rules = catalog["rules"]
    for r in rules:
        r["expect"] = GRAMMAR.sub(r"\1 must be ", r["expect"])
        # the rule counts subrecords: the flag or value names of the subrecord do not describe it
        r["judged_count"] = r["id"] == "D-QUST-008"
        for p in r["places"]:
            for n in notes:
                if n["rule_id"] == r["id"] and n["key"] in ("*", p["key"]):
                    p.update({k: n[k] for k in ("name", "when") if n[k]})
            p["candidates"] = (r["id"], p["key"]) in differ
    persistence = catalog["persistence"]
    entries = [(r["id"], r["kind"]) for r in rules]
    entries += [(c["id"], "structural") for c in catalog["checks"]]
    entries += [(a["id"], "asset_" + a["type"]) for a in catalog["assets"]]
    codes = registry(entries)
    code_of = {old: r["code"] for old, r in codes.items()}

    site = Site(out)
    site.meta = catalog["meta"]
    listing = []                 # (tier, settled, description, code, url, family)
    types = collections.defaultdict(list)
    index = []                   # search entries
    on_field = collections.defaultdict(list)
    for r in rules:
        if r["status"] != "off":
            for p in r["places"]:
                on_field[p["key"]].append(r["id"])
    effects = collections.Counter()
    counts = collections.Counter()
    by_old = {r["id"]: r for r in rules}

    def related_block(rule, place, code, up, hub):
        links = []
        if hub:
            links.append('<a href="%scodes/%s/index.html">%s on all its fields</a>' % (up, code, code))
        others = [o for o in on_field[place["key"]] if o != rule["id"]]
        if len(others) > 14:
            others = []  # the record type's page lists them all
        for o in sorted(others, key=lambda o: natural(code_of[o])):
            r = by_old[o]
            url = "codes/%s/index.html" % code_of[o]
            if len(r["places"]) > 1:
                url = key_url(code_of[o], place["key"])
            links.append('<a href="%s%s">%s</a>: %s' % (up, url, code_of[o], esc(r["expect"])))
        if rule.get("judged_by") == "COUNT_MISMATCH":
            c = code_of["COUNT_MISMATCH"]
            links.append('<a href="%scodes/%s/index.html">%s</a>: skqe-w reports this case under this code'
                         % (up, c, c))
        rt = place["key"].split(".", 1)[0]
        links.append('<a href="%stypes/%s/index.html">All checks on %s</a>' % (up, rt, rt))
        family = codes[rule["id"]]["family"]
        links.append('<a href="%sfamilies/%s/index.html">The %s family</a>' % (up, family, family))
        return section("Related", bullets(links))

    def field_page(rel, rule, place, code, hub):
        up = "../" * rel.count("/")
        effect, dangers, effects_text, possible, known = judge(rule, place, evidence, persistence)
        title = "%s (%s)" % (code, field_name(place)) if hub else code
        lead = "%s: %s%s." % (field_name(place), rule["expect"],
                              " (%s)" % place["when"] if place.get("when") else "")
        if pick is not None and (pick == "all" or rule["id"] in pick["codes"]):
            slim_page(rel, rule, place, code, (effect, dangers, effects_text, possible, known))
            effects[effect] += 1
            return effect
        body = ['<h1>%s</h1>' % code,
                '<p class="lead">%s</p>' % esc(lead),
                '<p>%s %s <span class="old">also known as <code>%s</code></span></p>'
                % (badge(rule["tier"], rule["settled"]), effect_tag(effect), esc(rule["id"])),
                what_section(rule, place, persistence), where_section(rule, place, up), see_data(rule, place),
                dangers_section(effect, dangers, effects_text, possible, rule["tier"], rule["settled"],
                                not_master_note(persistence.get(rule["id"]))),
                known_section(known), related_block(rule, place, code, up, hub), report(code, up)]
        site.page(rel, title, "\n".join(body), description=lead)
        effects[effect] += 1
        return effect

    def slim_page(rel, rule, place, code, judged):
        """A code page that keeps what is the check's own; the field's facts are on its entry."""
        import fieldpages
        from entries import ERROR_WORDS
        effect, dangers, effects_text, possible, known = judged
        up = "../" * rel.count("/")
        rt, sig = place["key"].split(".", 1)
        entry = up + fieldpages.field_url(rt, sig)
        part = "#valid-data" if pick == "all" or place["key"] in pick["fs"] else ""
        lead = "%s: %s." % (field_name(place), ERROR_WORDS[rule["kind"]])
        if "target_type(v) in" in rule["expr"]:
            trigger = [para("A value is reported when the FormID points at a record of a type the field does not "
                            "accept%s." % (", or is empty" if "v is not None" in rule["expr"] else ""))]
        else:
            trigger = [para("A value is reported when this is not true: %s." % rule["expect"]),
                       code_block(rule["expr"])]
        if place.get("when"):
            trigger.append(para("It applies only %s." % place["when"]))
        if sig != "Record Header" and place["key"] in FIELD_KEYS:
            trigger.append('<p>The field, with what it may hold: <a href="%s%s">%s %s</a>.</p>'
                           % (entry, part, rt, esc(fieldpages.shown(sig))))
        body = ['<h1>%s</h1>' % code, '<p class="lead">%s</p>' % esc(lead),
                '<p>%s %s <span class="old">also known as <code>%s</code></span></p>'
                % (badge(rule["tier"], rule["settled"]), effect_tag(effect), esc(rule["id"])),
                section("What triggers it", *trigger), see_data(rule, place),
                dangers_section(effect, dangers, effects_text, possible, rule["tier"], rule["settled"],
                                not_master_note(persistence.get(rule["id"]))),
                known_section(known), report(code, up)]
        site.page(rel, code, "\n".join(body), description=lead)

    # ---- rules
    for rule in rules:
        code = code_of[rule["id"]]
        family = codes[rule["id"]]["family"]
        url = "codes/%s/index.html" % code
        types_here = dedupe([p["key"].split(".", 1)[0] for p in rule["places"]])
        if rule["status"] == "off":
            counts["stubs"] += 1
            target = re.search(r"merged into ([A-Z]-[A-Za-z0-9_-]+?\d{3})", rule["skip"])
            body = ['<h1>%s</h1>' % code,
                    '<p>%s <span class="old">also known as <code>%s</code></span></p>' % (badge(0, False), esc(rule["id"])),
                    para("SkQE does not check this code. The number stays reserved and is not used again.")]
            if rule["skip"]:
                body.append(section("Why", para(sentence(rule["skip"]))))
            if target and target.group(1) in code_of:
                c = code_of[target.group(1)]
                body.append('<p>See <a href="../%s/index.html">%s</a>.</p>' % (c, c))
            import fieldpages
            body.append(section("Field", "<p>%s</p>" % ", ".join(
                '<a href="../../%s">%s</a>' % (fieldpages.field_url(*p["key"].split(".", 1)), esc(p["key"]))
                if p["key"] in FIELD_KEYS else esc(p["key"]) for p in rule["places"])))
            body.append(report(code, "../../"))
            site.page("codes/%s/index.html" % code, code, "\n".join(body))
            text = "%s: not checked" % ", ".join(types_here[:4])
            listing.append((0, False, text, code, url, family))
            index.append([code, url, rule["id"], 0, text])
            continue
        places = rule["places"]
        hub = len(places) > 1
        if not hub:
            field_page("codes/%s/index.html" % code, rule, places[0], code, False)
            counts["single"] += 1
            text = "%s: %s" % (field_name(places[0]), rule["expect"])
        else:
            rows, states = [], []
            for p in places:
                rel = key_url(code, p["key"])
                ok = field_page(rel, rule, p, code, True)
                states.append(ok)
                counts["field_pages"] += 1
                rt, sig = p["key"].split(".", 1)
                rows.append('<tr><td><a href="%s/index.html">%s</a></td><td>%s</td><td>%s</td></tr>'
                            % (slug(p["key"]), esc(p["key"]),
                               esc(shown_field(rule, p)),
                               effect_tag(ok)))
                types[rt].append((rule["tier"], rule["settled"], "%s: %s" % (field_name(p), rule["expect"]), code, rel))
            counts["hubs"] += 1
            overall = states[0] if len(set(states)) == 1 else "unconfirmed"
            effects[overall] += 1
            shown = ", ".join(types_here[:6]) + (" and %d more" % (len(types_here) - 6) if len(types_here) > 6 else "")
            text = "%s: %s" % (shown, rule["expect"])
            if len(set(states)) == 1:
                note = "Every field below: %s." % LABELS[overall][1].lower()
            else:
                note = "Of %d fields: %s." % (len(states), ", ".join(
                    "%s for %d" % (LABELS[k][1].lower(), states.count(k)) for k in LABELS if k in states))
            body = ['<h1>%s</h1>' % code, '<p class="lead">%s</p>' % esc(sentence(rule["expect"])),
                    '<p>%s %s <span class="old">also known as <code>%s</code></span></p>'
                    % (badge(rule["tier"], rule["settled"]), effect_tag(overall), esc(rule["id"])),
                    section("What it looks for",
                            para("One check, made on %d fields. It reports a value when this is not true: %s."
                                 % (len(places), rule["expect"])),
                            code_block(rule["expr"])),
                    section("Where it looks", para("Each field has its own page with its values, queries and effects."),
                            table(["Field", "Value", "Effect"], rows)),
                    section("See the same data with SkQE", para(SKQE_W_RELEASE_NOTE, "release"),
                            code_block(check_command(rule)),
                            para("The queries for skqe and SQL are on each field's page. " + PLACEHOLDERS, "note")),
                    section("Potential dangers", para(note),
                            "<p>Severity: %s</p>" % badge(rule["tier"], rule["settled"])),
                    section("Related", bullets(['<a href="../../families/%s/index.html">The %s family</a>'
                                                % (family, family)])),
                    report(code, "../../")]
            site.page("codes/%s/index.html" % code, code, "\n".join(body), description=text)
        if not hub:
            rt = places[0]["key"].split(".", 1)[0]
            types[rt].append((rule["tier"], rule["settled"], text, code, url))
        listing.append((rule["tier"], rule["settled"], text, code, url, family))
        index.append([code, url, rule["id"], rule["tier"], text + " " + " ".join(p["key"] for p in places)])

    build_checks(site, catalog, codes, code_of, by_old, listing, index, effects, counts, evidence)

    import fieldpages
    counts.update(fieldpages.build(site, catalog, code_of, set(types), pick))

    # ---- redirects for the old ids
    for old, code in sorted(code_of.items()):
        rel = "codes/%s/index.html" % old
        site.redirect(rel, ("../%s/index.html" % code, "codes/%s/" % code, code), old)
        counts["redirects"] += 1

    # ---- index pages
    listing.sort(key=lambda x: natural(x[3]))
    family_rows = []
    for name, title, about in FAMILIES:
        items = [x[:5] for x in listing if x[5] == name]
        if not items:
            continue
        body = ["<h1>%s: %s</h1>" % (name, esc(title)), para(about), rows_table(items, "../../")]
        site.page("families/%s/index.html" % name, "%s codes" % name, "\n".join(body), ("filter.js",), about)
        family_rows.append('<tr><td><a href="families/%s/index.html">%s</a></td><td>%s</td><td>%s</td><td>%d</td></tr>'
                           % (name, name, esc(title), esc(about), len(items)))
        counts["index"] += 1
    type_links = []
    names = record_names()
    for rt in sorted(types):
        items = sorted(types[rt], key=lambda x: natural(x[3]))
        body = ["<h1>Checks on %s (%s) records</h1>" % (rt, esc(names[rt])), rows_table(items, "../../")]
        site.page("types/%s/index.html" % rt, "%s checks" % rt, "\n".join(body), ("filter.js",))
        type_links.append('<li><a href="%s/index.html">%s - %s</a> <span>%d</span></li>'
                          % (rt, rt, esc(names[rt]), len(items)))
        counts["index"] += 1
    site.page("types/index.html", "Checks by record type",
              "<h1>Checks by record type</h1>\n<ul class=\"types named\">%s</ul>" % "".join(type_links))
    for tier in (4, 3, 2, 1):
        items = [x[:5] for x in listing if x[0] == tier]
        body = ["<h1>Tier %d: %s</h1>" % (tier, TIER_NAMES[tier]), rows_table(items, "../../")]
        site.page("tiers/%d/index.html" % tier, "Tier %d codes" % tier, "\n".join(body), ("filter.js",))
        counts["index"] += 1

    with open(os.path.join(ROOT, "content", "home.html"), encoding="utf-8") as f:
        home = f.read()
    home = home.replace("{{families}}", table(["Family", "Name", "What it covers", "Codes"], family_rows))
    home = home.replace("{{skqew}}", esc(SKQE_W_RELEASE_NOTE))
    site.page("index.html", "SkQE encyclopedia of records and fields, and error guide", home,
              description="Skyrim SE record types and field signatures, and every check SkQE makes on plugins and assets.")
    with open(os.path.join(ROOT, "content", "about.html"), encoding="utf-8") as f:
        about = f.read()
    site.page("about/index.html", "About and licences", about)
    counts["index"] += 3

    # 404: GitHub serves it from any depth, so it alone needs a base address
    site.page("404.html", "Page not found", "<h1>Page not found</h1><p><a href=\"index.html\">Go to the guide's "
              "first page</a> or search for a code above.</p>")
    page404 = os.path.join(out, "404.html")
    with open(page404, encoding="utf-8") as f:
        text = f.read()
    with open(page404, "w", encoding="utf-8", newline="\n") as f:
        f.write(text.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n<base href="/skqe-guide/">'))

    index.sort(key=lambda x: natural(x[0]))
    site.write("assets/search-index.js", "window.SKQE_INDEX=" +
               json.dumps(index, separators=(",", ":"), ensure_ascii=True) + ";\n")
    for name in ("style.css", "search.js", "filter.js", "sort.js"):
        with open(os.path.join(ROOT, "content", "assets", name), encoding="utf-8") as f:
            site.write("assets/" + name, f.read())
    with open(os.path.join(ROOT, "LICENSES", "MPL-2.0.txt"), encoding="utf-8") as f:
        site.write("about/MPL-2.0.txt", f.read())
    site.write(".nojekyll", "")

    stale = []
    for base, _, names in os.walk(out):
        for n in names:
            rel = os.path.relpath(os.path.join(base, n), out).replace("\\", "/")
            if rel not in site.written:
                stale.append(rel)
    if stale:
        raise SystemExit("%s holds %d file(s) this build did not write, e.g. %s; move the folder away and rebuild"
                         % (out, len(stale), stale[0]))
    summary = {"pages_written": sum(1 for p in site.written if p.endswith(".html"))}
    summary.update({"effect_" + k: effects[k] for k in LABELS})
    summary.update(counts)
    return summary


def build_checks(site, catalog, codes, code_of, by_old, listing, index, effects, counts, evidence):
    """Pages of the structural checks and the asset checks."""
    cycles = {"LEVELED_CYCLE": ["X-LVLI-CYCLE", "X-LVLN-CYCLE", "X-LVSP-CYCLE"],
              "LOCATION_PARENT_CYCLE": ["X-LCTN-PNAM-CYCLE"], "PERK_CHAIN_CYCLE": ["X-PERK-NNAM-CYCLE"],
              "TEMPLATE_CYCLE": ["X-NPC_-TPLT-CYCLE"], "WORLD_PARENT_CYCLE": ["X-WRLD-WNAM-CYCLE"]}
    look = {
        "masters": "skqe info MyMod.esp --json",
        "header": "skqe info MyMod.esp --json",
        "ids": "skqe info MyMod.esp --json\nskqe export MyMod.esp --fields EDID --csv",
    }
    cycle_exports = {
        "LEVELED_CYCLE": [("LVLI", "LVLO"), ("LVLN", "LVLO"), ("LVSP", "LVLO")],
        "LOCATION_PARENT_CYCLE": [("LCTN", "PNAM")], "PERK_CHAIN_CYCLE": [("PERK", "NNAM")],
        "TEMPLATE_CYCLE": [("NPC_", "TPLT")], "WORLD_PARENT_CYCLE": [("WRLD", "WNAM")],
    }

    def emit(old, what, tier, why, known, where, see, family, extra_related=()):
        code = code_of[old]
        rows = evidence.get((old, ""), [])
        effect = effect_of(rows)
        dangers = dedupe(r["sentence"] for r in rows if r["confirms"] == "yes")
        effects_text = dedupe(r["sentence"] for r in rows if r["effect"] in ("none", "expected"))
        possible = [sentence(why)] if why and not any(r["covers"] == "yes" for r in rows) else []
        known = dedupe([r["sentence"] for r in rows] + known)
        body = ['<h1>%s</h1>' % code, '<p class="lead">%s</p>' % esc(sentence(what)),
                '<p>%s %s <span class="old">also known as <code>%s</code></span></p>'
                % (badge(tier, False), effect_tag(effect), esc(old)),
                section("What it looks for", para(sentence(what))), section("Where it looks", para(where)),
                section("See the same data with SkQE", see),
                dangers_section(effect, dangers, effects_text, possible, tier, False), known_section(known),
                section("Related", bullets(list(extra_related) +
                                           ['<a href="../../families/%s/index.html">The %s family</a>' % (family, family)])),
                report(code, "../../")]
        url = "codes/%s/index.html" % code
        site.page(url, code, "\n".join(body), description=sentence(what))
        effects[effect] += 1
        counts["single"] += 1
        listing.append((tier, False, what, code, url, family))
        index.append([code, url, old, tier, what])

    for c in catalog["checks"]:
        old = c["id"]
        why, known, related = c["reason"], [], []
        if old in cycles:
            why = ""  # the reason only names the rules of the same loops
            for x in cycles[old]:
                r = by_old[x]
                related.append('<a href="../%s/index.html">%s</a>: %s' % (code_of[x], code_of[x], esc(r["expect"])))
        if c["from_game_code"]:
            known.append("The game's loading code was read for this check.")
        if c["from_index_reading"]:
            known.append("The code that reads counts and lists was read for this check.")
        parts = [para(SKQE_W_RELEASE_NOTE, "release"), code_block("skqe-w check MyMod.esp --data Data --json"),
                 para('This runs every check. Look for findings whose "code" is %s.' % old)]
        if old == "INVALID_REF":
            parts += [para("The released skqe can list references to forms that do not exist:"),
                      code_block(BUILD_DB + "\nskqe invalid-refs MyMod.esp --db mymod.db")]
        elif old in cycle_exports:
            parts += [para("The released skqe shows the links that form the loop:"),
                      code_block("\n".join(export_command(rt, [f]) for rt, f in cycle_exports[old]))]
        elif c["type"] in look:
            parts += [para("The released skqe shows the header and the records concerned:"),
                      code_block(look[c["type"]])]
        parts.append(para(PLACEHOLDERS, "note"))
        where = {"file": "The structure of the plugin file.", "header": "The TES4 header of the plugin.",
                 "masters": "The master list in the plugin's header.", "ids": "The FormIDs the plugin uses.",
                 "references": "Every FormID in every record.", "counts": "Counted lists in records.",
                 "cycles": "Links between records.", "flags": "Record flags.", "records": "Records and groups.",
                 "encoding": "Subrecord contents."}[c["type"]]
        emit(old, c["what"], c["tier"], why, known, where, "\n".join(parts), "FILE", related)

    asset_where = {"nif": "Mesh files (.nif).", "hkx": "Havok animation and behaviour files (.hkx).",
                   "dds": "Texture files (.dds).", "pex": "Compiled Papyrus scripts (.pex)."}
    for a in catalog["assets"]:
        see = "\n".join([para(SKQE_W_RELEASE_NOTE, "release"),
                         code_block("skqe-w check-assets MyModFolder --tier 1-4 --json"),
                         para('Findings of this check carry the id %s. MyModFolder is a folder of loose files '
                              'and archives; an archive or a single file can be named instead.' % a["id"]),
                         para("The released skqe has no command that applies this check.")])
        emit(a["id"], a["what"], a["tier"], a["why"], [],
             asset_where[a["type"]], see, a["type"].upper())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "site"))
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--pilot", action="store_true", help="a few pages in the encyclopedia form, to be approved")
    group.add_argument("--encyclopedia", action="store_true", help="every page in the encyclopedia form")
    args = ap.parse_args()
    import entries
    pick = "all" if args.encyclopedia else entries.PILOT if args.pilot else None
    summary = build(os.path.abspath(args.out), pick)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    import sys
    sys.modules.setdefault("build", sys.modules[__name__])
    main()
