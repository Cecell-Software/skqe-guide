"""The encyclopedia pages: an entry per record type and per field signature, a page per data type and the page
that explains the pattern language. Data: data/patterns.json, data/pattern_examples.json,
data/record_names.csv, data/record_counts.csv, data/entry_notes.csv, content/constructs.json,
content/datatypes.json, and what the field pages already use."""
import collections
import csv
import json
import os
import re

import basecount
from build import (expect_text, ROOT, SKQE_W_RELEASE_NOTE, badge, code_block, esc, filled, natural, para, record_names, report,
                   table, type_label)
from constructs import constructs
import limits
from fieldpages import (FIELD_NOTES, INTEGERS, NEXT_RELEASE_NAMES, Fields, anchor, bits_of, display_words, evidence_line, field_url,
                        kind_slug, reference_condition, sentence_of, shown, sig_slug)

RECORD_HEADER = ("The 24 bytes in front of every record: its type, data size, flags, FormID, version control bytes "
                 "and form version.")
# stored type -> how SkQE shows it, when that differs from what is stored
_ANGLE = 'Stored in radians, shown in degrees'
SHOWS = {"float32_disp_rad2deg": "Stored in radians. SkQE's display form is degrees.",
         "float_rad2deg": "Stored in radians. SkQE shows degrees (0 up to 360).",
         "float_default": 'The bit pattern 0x7F7FFFFF is shown as "Default".',
         "float_default_rad2deg": _ANGLE + '; the bit pattern 0x7F7FFFFF is shown as "Default".',
         "float32_div100": "SkQE shows the stored value divided by 100.",
         "float_color255": "A colour channel: SkQE shows the stored value multiplied by 255, rounded.",
         "uint16_div65535": "SkQE shows the stored value divided by 65535."}
SHOWS.update({t: "SkQE shows the stored value divided by 100."
              for t in ("int32_div100", "int16_div100", "uint8_div100", "uint16_div100", "uint32_div100")})
TARGETS = re.compile(r"(?:(v is None or )|(v is not None and ))?target_type\(v\) in \{([^}]*)\}")
# other forms of a rule that restricts what a FormID may name
TARGET_WHEN = re.compile(r"f\('([A-Z0-9_]{4})\.(\w+)'\) != (\d+) or v is None or target_type\(v\) in \{([^}]*)\}")
TARGET_ONE = re.compile(r"(?:(v is None or )|(v is not None and ))target_type\(v\) == '([A-Z0-9_]{4})'")
TARGET_CHOSEN = re.compile(r"v is None or target_type\(v\) == \((.*) else None\)")
CHOICE = re.compile(r"'([A-Z0-9_]{4})' if f\('([A-Z0-9_]{4})\.(\w+)'\) (?:== (\d+)|in \(([\d, ]+)\))")


def target_sets(expr):
    """The restrictions a rule expression puts on the record type: [(selector, values, record types, empty)].
    selector "" with no values: always; empty: "may", "must" (not be empty) or "" (not said)."""
    m = TARGETS.fullmatch(expr)
    if m:
        return [("", (), tuple(re.findall(r"'([A-Z0-9_]{4})'", m.group(3))),
                 "may" if m.group(1) else "must" if m.group(2) else "")]
    m = TARGET_WHEN.fullmatch(expr)
    if m:
        return [("%s.%s" % (m.group(1), m.group(2)), (int(m.group(3)),),
                 tuple(re.findall(r"'([A-Z0-9_]{4})'", m.group(4))), "may")]
    m = TARGET_ONE.fullmatch(expr)
    if m:
        return [("", (), (m.group(3),), "may" if m.group(1) else "must")]
    m = TARGET_CHOSEN.fullmatch(expr)
    if m:
        out = []
        for found in CHOICE.finditer(m.group(1)):
            values = (int(found.group(4)),) if found.group(4) else tuple(int(x) for x in found.group(5).split(","))
            out.append(("%s.%s" % (found.group(2), found.group(3)), values, (found.group(1),), "may"))
        if len(out) != m.group(1).count(" if "):
            raise SystemExit("a choice of record types was not read: " + expr)
        return out
    return []


# Z -30000 as the place to move things to: a habit of mod makers, kept apart from what any tool reports
PLACED = ("ACHR", "PARW", "PBAR", "PBEA", "PCON", "PFLA", "PGRE", "PHZD", "PMIS", "REFR")
CONVENTION = ("Modding community convention: a disabled object, or a navmesh that cannot be deleted, is moved down "
              "to Z -30000. This is a habit of mod makers, not a limit of the plugin format.")
CONVENTIONS = {(rt + ".DATA", "DATA.pos_z"): CONVENTION + " At exactly -30000 the load warning above applies."
               for rt in PLACED}
CONVENTIONS[("NAVM.NVNM", "NVNM.vertices[n].z")] = CONVENTION + " For navmesh vertices it is the convention alone."
# a check that concerns a value but judges its whole subrecord: (subrecord, value) -> (rule id, sentence, {} = link)
CHECK_MENTIONS = {(rt + ".DATA", "DATA.pos_z"): ("S-SHARED-199", "Check {} lists such positions, information only.")
                  for rt in PLACED}
CHECK_MENTIONS[("NAVM.NVNM", "NVNM.vertices[n].z")] = CHECK_MENTIONS[("REFR.DATA", "DATA.pos_z")]
CHECK_MENTIONS[("ARMO.DNAM", "DNAM.armor_rating")] = (
    "A-ARMO-002", "Check {} reports an armor whose bytes 3 and 4 are not zero: the game uses only the low 2 bytes.")

# one line per kind of check, for the Errors tables: what is wrong, not what would be right
ERROR_WORDS = {
    "ck_range": "value out of range", "game_range": "value outside what the game takes",
    "sentinel": "special value used wrongly", "enum": "unknown choice", "flags_known_bits": "unknown flag bits",
    "truncation": "value too large or too long, gets cut off", "cross_record": "wrong or missing reference",
    "cross_field": "disagrees with another value", "persistence": "Persistent flag missing or misplaced",
    "assert": "wrong size, count or shape", "default_when_absent": "default value",
}
_DATATYPES = {}


def read(name):
    with open(os.path.join(ROOT, "data", name), encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return json.load(f)


def load_datatypes():
    """slug -> [title, the catalog's type names, what makes it different]"""
    if not _DATATYPES:
        _DATATYPES.update(load("content", "datatypes.json"))
    return _DATATYPES


def datatype_of(kind):
    """The data type page a layout row's type belongs to, or None for bytes that are not read."""
    if kind.startswith("flags "):
        return "flags"
    if kind.startswith("packed ") or ", bit" in kind:
        return "bit-fields"
    for slug, (_, types, _) in load_datatypes().items():
        if kind in types:
            return slug
    if kind in ("skipped", "value_ref"):
        return None
    raise SystemExit("no data type page covers " + kind)


def pretty(node, indent=0):
    """A pattern as JSON, one member per line where it does not fit."""
    text = json.dumps(node, ensure_ascii=True)
    if len(text) + indent <= 76 or not isinstance(node, (list, dict)) or not node:
        return text
    pad = " " * (indent + 2)
    if isinstance(node, list):
        inner = [pretty(x, indent + 2) for x in node]
        brackets = "[]"
    else:
        inner = ["%s: %s" % (json.dumps(k), pretty(v, indent + 2)) for k, v in node.items()]
        brackets = "{}"
    return brackets[0] + "\n" + ",\n".join(pad + x for x in inner) + "\n" + " " * indent + brackets[1]


def toc(parts):
    """parts: (id, title, body). The table of contents and the sections that have something in them."""
    parts = [p for p in parts if p[2]]
    links = "".join('<li><a href="#%s">%s</a></li>' % (i, t) for i, t, _ in parts)
    return ['<nav class="toc" aria-label="Contents"><ul>%s</ul></nav>' % links] + [
        '<section id="%s"><h2>%s</h2>\n%s\n</section>' % (i, t, body) for i, t, body in parts]


class Encyclopedia(Fields):
    def __init__(self, data, catalog, codes, evidence_path):
        super().__init__(data, catalog, codes, evidence_path)
        self.persistence = catalog["persistence"]
        self.names = record_names()
        self.notes = {r["key"]: r["text"] for r in read("entry_notes.csv")}
        # checks written as code that name the record type a value must have
        self.check_targets = {(r["key"], r["path"]): (r["types"].split(), r["rule"])
                              for r in read("check_targets.csv")}
        self.limit_notes = {(r["key"], r["path"]): r["text"] for r in read("limit_notes.csv")}
        self.patterns = load("data", "patterns.json")
        self.examples = load("data", "pattern_examples.json")
        self.counts = collections.defaultdict(list)
        for r in read("record_counts.csv"):
            self.counts[r["record_type"]].append((r["plugin"], int(r["records"])))

    def type_ref(self, up, rt, name=True):
        if rt not in self.types:
            return esc(type_label(rt) if name and rt in self.names else rt)
        label = type_label(rt) if name else rt
        return '<a href="%sfields/%s/index.html">%s</a>' % (up, rt, esc(label))

    def datatype_ref(self, up, slug, text=None):
        text = esc(text or slug)
        return '<a href="%sdatatypes/%s/index.html">%s</a>' % (up, slug, text)

    def types_of(self, key):
        """data type -> the paths of this subrecord's values that have it."""
        out = collections.OrderedDict()
        for row in self.subs[key]["rows"]:
            slugs = [datatype_of(row["t"])]
            if row["p"]:
                options, bits, _, _ = self.lists(key, row)
                if options and row["t"] != "fourcc":
                    slugs.append("enum")
                if bits:
                    slugs.append("flags")
            for slug in dict.fromkeys(slugs):
                if slug:
                    paths = out.setdefault(slug, [])
                    if row["p"] and row["p"] not in paths:
                        paths.append(row["p"])
        return out

    # ---- the field signature entry ----------------------------------------------------------

    def description(self, key):
        if key.endswith(".Record Header"):
            return para(RECORD_HEADER)
        if key in self.notes:
            return para(self.notes[key])
        self.undescribed.append(key)
        return para("Purpose not yet described.", "todo")

    def what_it_is(self, key, up):
        others = [k for k in self.same[key] if k != key]
        same = ""
        if others:
            same = "<p>The same layout and values are in %s.</p>" % ", ".join(
                '<a href="%s%s">%s</a>' % (up, field_url(*k.split(".", 1)), k.split(".", 1)[0]) for k in others)
        return self.description(key) + self.facts(key, up) + same

    def pattern_part(self, key, up):
        if key not in self.patterns:
            return ""
        return (code_block(pretty(self.patterns[key]))
                + '<p class="note">How to read it: <a href="%spatterns/index.html">patterns</a>.</p>' % up)

    def data_type_part(self, key, up, have_id):
        rows, notes = [], []
        for r in self.subs[key]["rows"]:
            cond = list(r["c"])
            if r["r"]:
                start = ""
                if r.get("a"):
                    start = (", which starts at +%d of each outer entry" if "[n]" in r["r"][:-3]
                             else ", which starts at byte %d") % r["a"]
                cond.insert(0, "in each entry of %s (%s)%s" % (shown(r["r"]), r.get("n", ""), start))
            offset = "varies" if r["o"] is None else ("+%d" % r["o"] if r["r"] else str(r["o"]))
            slug = datatype_of(r["t"])
            kind = self.datatype_ref(up, slug, r["t"]) if slug else esc(r["t"])
            if r["p"]:
                options, bits, _, _ = self.lists(key, r)
                extra = []
                if r["t"].startswith("enum") or (options and r["t"] != "fourcc"):
                    extra.append("enum")
                if bits and slug != "flags":
                    extra.append("flags")
                if extra:
                    kind += " (%s)" % ", ".join(self.datatype_ref(up, s) for s in extra)
            name = shown(r["p"]) if r["p"] else ""
            field = "<code>%s</code>" % esc(name) if r["p"] else ""
            if r["l"] and not name.endswith(r["l"]):
                field = (field + " " if field else "") + esc(r["l"])
            ident = ""
            if r["p"] and anchor(r["p"]) not in have_id:
                have_id.add(anchor(r["p"]))
                ident = ' id="%s"' % anchor(r["p"])
            rows.append("<tr%s><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                ident, offset, "varies" if r["s"] is None else r["s"], kind, field, esc("; ".join(cond))))
            if r.get("d"):
                notes.append("Display form of %s: %s. The stored value is unchanged." % (name, display_words(r["d"])))
            if r["t"] in SHOWS and name:
                notes.append("%s: %s" % (name, SHOWS[r["t"]]))
        text = ("Offsets and sizes are in bytes, from the start of the record header." if key.endswith("Record Header")
                else "Offsets and sizes are in bytes, from the start of the subrecord's data; +n counts from the "
                     "start of an entry of a list.")
        parts = [para(text, "note"), table(["Offset", "Size", "Type", "Field", "Condition"], rows, "layout")]
        parts += [para(n, "note") for n in dict.fromkeys(notes)]
        return "\n".join(parts)

    def facts_of_rule(self, key, path, rule, place, up):
        """(the sentence, the list that goes with it, the record type restrictions) of a rule as a fact about the
        data; all empty when the name tables already say it."""
        when = " This applies only %s." % place["when"] if place.get("when") else ""
        found = target_sets(rule["expr"])
        if found:
            rows = self.leaves(key).get(path, [])
            arm = reference_condition(rows, rule["path"]) if rows else ""
            rest = "empty" if TARGET_CHOSEN.fullmatch(rule["expr"]) else ""
            return "", "", [{"arm": arm, "when": place.get("when", ""), "types": types, "empty": empty, "rest": rest,
                             "selector": selector, "values": values}
                            for selector, values, types, empty in found]
        sentence = re.sub(r"^it must ", "Must ", expect_text(rule, place.get("expect", rule["expect"])))
        sentence = sentence[0].upper() + sentence[1:] + ("" if sentence.endswith(".") else ".")
        if rule["kind"] in ("enum", "flags_known_bits"):
            block = self.accepted_block(key, path, rule, place, up)
            if not block:
                return "", "", []
            # a table in which no value has a name adds nothing to the range the limit statement gives
            cells = re.findall(r"<tr><td>[^<]*</td><td>([^<]*)</td></tr>", block)
            if cells and set(cells) == {"name not known"} and self.range_of(rule, place, True, False):
                return "", "", []
            return para(sentence + when), re.sub(r"<p><a href=.*?</a> accepts:.*?</p>", "", block, count=1), []
        return para(sentence + when), "", []

    def choice_words(self, key, selector, values):
        """"PTDA.type is 0 (Specific Reference)" """
        options = {}
        other = "%s.%s" % (key.split(".", 1)[0], selector.split(".")[0])
        for row in self.subs.get(other, {}).get("rows", []):
            if row["p"] == selector:
                options.update(dict(self.lists(other, row)[0] or []))
        return "%s is %s" % (selector, " or ".join(
            "%d (%s)" % (v, options[v]) if v in options else str(v) for v in values))

    def type_lists(self, key, path, entries, said_empty, up):
        """The "Accepted record types" lists of one value, and whether they cover every way it is read."""
        rows = [r for r in self.leaves(key).get(path, []) if r["t"] == "formid"]
        conditions = {" and ".join(r["c"]) for r in rows}
        only_formid = len(rows) == len(self.leaves(key).get(path, []))
        grouped = collections.OrderedDict()
        for e in entries:
            grouped.setdefault((e["types"], e["selector"], e["values"], e["when"], e["empty"]), []).append(e)
        # every check applies, so a list that holds a narrower one (same condition) is left out
        for types, selector, values, when, empty in list(grouped):
            if any(k[1:4] == (selector, values, when) and set(k[0]) < set(types) for k in grouped):
                del grouped[(types, selector, values, when, empty)]
        out, tails, covered = [], [], set()
        for (types, selector, values, when, empty), group in grouped.items():
            arms = [e["arm"] for e in group]
            met = set()
            for arm in arms:
                met.update(conditions if arm == "" else arm.split(" or "))
            conditional = [] if only_formid and conditions <= met else list(dict.fromkeys(a for a in arms if a))
            if selector:
                conditional.append("when " + self.choice_words(key, selector, values))
            elif not when or (len(conditions) == 1 and conditions != {""}):
                # a rule with its own condition covers the value when the value is only read in one case
                covered.update(met)
            lead = "Accepted record types" + (" (%s)" % " or ".join(conditional) if conditional else "")
            tail = []
            if not said_empty:
                if empty == "must":
                    tail.append("It must not be empty.")
                elif empty == "may":
                    tail.append("It may be empty (00000000).")
            if when:
                tail.append("This applies only %s." % when)
            out.append('<p>%s:</p><ul class="types wide targets">%s</ul>' % (
                esc(lead), "".join("<li>%s</li>" % self.type_ref(up, t) for t in types)))
            tails.append("<p>%s</p>" % esc(" ".join(tail)) if tail else "")
        # what holds for every one of the lists is said once, after them
        if len(set(tails)) == 1:
            out.append(tails[0])
        else:
            out = [a + b for a, b in zip(out, tails)]
        complete = bool(entries) and conditions <= covered
        rest = list(dict.fromkeys(e["selector"] for e in entries if e["rest"] == "empty"))
        if rest:
            out.append("<p>%s</p>" % esc("With another %s the check accepts only an empty value." % rest[0]))
            complete = True
        return [x for x in out if x], complete

    def formid_paths(self, key):
        """The values of a subrecord that hold a FormID (a record header's own FormID names no other record)."""
        if key.endswith(".Record Header"):
            return []
        return [p for p, rows in self.leaves(key).items() if any(r["t"] == "formid" for r in rows)]

    def rows_of(self, key, path):
        """The evidence rows about one value: its own, and the subrecord's when the subrecord is that value."""
        rows = list(self.evidence.get((key, path), []))
        if list(self.leaves(key)) == [path]:
            rows += self.evidence.get((key, ""), [])
        return rows

    def limit_list(self, key, path, found, rows, up):
        """The limits of one value, each once: (check ranges, the sentence, the evidence rows now said)."""
        said = []
        unsigned = all(r["t"].startswith(("uint", "enum_uint", "hex_uint")) for r in self.leaves(key).get(path, [])
                       or [{"t": ""}])
        named = path is not None and bool(self.names_of(key, path))
        ranges, texts, choices, spare = [], [], [], []
        for rule, place, sentence, *_ in found:
            own = self.range_of(rule, place, unsigned, named)
            if own and self.says_nothing(key, path, own[0]):
                sentence = ""
            elif own:
                besides = " (which %s)" % esc(own[2]) if own[2] else ""
                entry = (own[0], own[1], "check " + self.check_link(rule, place, up) + besides, None)
                if named and rule["kind"] == "enum":
                    choices.append(entry)
                    spare.append(sentence)
                else:
                    ranges.append(entry)
            elif sentence:
                texts.append(sentence)
        for row in rows:
            own = limits.of_evidence(row)
            if own:
                ranges.append((own[0], own[1], esc(own[2]), row["sentence"]))
                said.append(row["sentence"])
        # "from 2 to .. or from .. to -1" already leaves out 0 and 1
        if any(t.startswith("<p>Must be from 2 to ") for t in texts):
            texts = [t for t in texts if not t.startswith("<p>Must not be one of 0 or 1.")]
        # a choice with named values is a range only beside another one; alone, the table says it
        if ranges:
            ranges = choices + ranges
        else:
            texts += [x for x in spare if x]
        return ranges, texts, said

    def says_nothing(self, key, path, span):
        """True when a range is all that the value's type can hold anyway."""
        whole = {INTEGERS.get(r["t"]) for r in self.leaves(key).get(path, [])}
        if len(whole) != 1 or None in whole:
            return False
        low, high = whole.pop()
        lo, hi = span[0]
        return (lo is None or lo <= low) and (hi is None or hi >= high) and (lo, hi) != (None, None)

    def range_of(self, rule, place, unsigned, named):
        if place.get("when"):
            return None
        return limits.of_rule(rule, place.get("expect", rule["expect"]), unsigned, named)

    def names_of(self, key, path):
        return any(options for options, _, _, _ in (self.lists(key, r) for r in self.leaves(key).get(path, [])))

    def base_refs(self, key, path, up, listed=None):
        """What the five base masters name in one FormID value: all of it, or what is outside a stated list."""
        found = self.base.get("refs", {}).get("%s|%s" % (key, path)) or {}
        types = sorted(t for t in found if listed is None or t not in listed)
        if not types:
            return ""
        names = ", ".join("%s (%s)" % (self.type_ref(up, t, False), format(found[t], ",")) for t in types)
        lead = ("In the five base masters this value refers to records of these types (number of references)"
                if listed is None else
                "In the five base masters this value also refers to records of types outside that list")
        return '<p class="base-refs">%s: %s.</p>' % (lead, names)

    def base_note(self, key, path, words):
        """What the five base masters hold that is outside a stated range."""
        found = self.base["limits"].get("%s|%s|%s" % (key, path, words))
        if not found or found["outside"] <= basecount.FEW:
            return ""
        number = lambda n: format(n, ",")
        text = "In the five base masters, %s of %s stored values%s are not %s" % (
            number(found["outside"]), number(found["total"]),
            " of placed references" if "exterior" in found else "", words)
        if "exterior" in found:
            text += ": %s of %s in exterior cells and %s of %s in interior cells" % (
                number(found["exterior"][0]), number(found["exterior"][1]),
                number(found["interior"][0]), number(found["interior"][1]))
        if "one" in found:
            value = ('the largest float, the "none" marker' if found["one"] > 3.4e38 else
                     "exactly %g" % found["one"])
            text += "; all %s of them are %s" % (number(found["outside"]), value)
        return '<p class="base">%s.</p>' % esc(text)

    def finding_notes(self, key, found, up):
        """What SkQE's own check reports there in the five base masters."""
        out = []
        rt, sig = key.split(".", 1)
        for x in found:
            rule, place = x[0], x[1]
            n = self.base["findings"].get("%s|%s|%s" % (rule["id"], rt, sig), 0)
            if n > basecount.FEW:
                out.append('<p class="base">SkQE\'s check %s reports %s values of %s in the five base masters.</p>'
                           % (self.check_link(rule, place, up), format(n, ","), esc(shown(sig))))
        return list(dict.fromkeys(out))

    def valid_part(self, key, up, have_id):
        """The Valid Data section and the evidence sentences it says."""
        header = key.endswith(".Record Header")
        by_path = collections.defaultdict(list)
        for rule, place in sorted(self.checks.get(key, []), key=lambda x: natural(self.codes[x[0]["id"]])):
            if header:
                path = "Record Header." + rule["leaf"] if rule["leaf"] else None
            else:
                path = self.rule_row(key, rule, place)
            by_path[path].append((rule, place) + self.facts_of_rule(key, path, rule, place, up))
        said = []

        def one(path, found, rows, what=""):
            """The statement and the lists of one value."""
            ranges, texts, own = self.limit_list(key, path, found, rows, up)
            said.extend(own)
            lists = list(dict.fromkeys(x[3] for x in found if x[3]))
            note = self.limit_notes.get((key, path))
            counted = {}
            for r in ranges if path else []:
                # two wordings of one range give the same count: it is said once
                found_ = self.base["limits"].get("%s|%s|%s" % (key, path, r[1]))
                text_ = self.base_note(key, path, r[1])
                if text_:
                    counted.setdefault((found_["outside"], found_["total"]), text_)
            notes = list(counted.values())
            if note:
                window = [r["sentence"] for r in rows
                          if r["source"] in ("ck_dialog", "ck_load") and not r["conditional"]]
                said.extend(window)
                own = list(dict.fromkeys(own + window))
                links = {x[0]["id"]: self.check_link(x[0], x[1], up) for x in found}
                marks = " ".join(limits.mark(x) for x in own)
                words = "|".join(dict.fromkeys(r[1] for r in ranges))
                text = re.sub(r"\{([A-Z0-9_-]+)\}", lambda m: links[m.group(1)], esc(note))
                return ['<p class="limit" data-ev="%s" data-words="%s">%s</p>' % (marks, esc(words), text)
                        ] + notes + lists
            statement = limits.paragraph(ranges, what)
            return ([statement] if statement else []) + notes + list(dict.fromkeys(texts)) + lists

        def limits_of(path):
            """(the blocks, the record type restrictions, True when they cover every reading)."""
            found = [x for x in by_path.get(path, []) if x[0]["kind"] != "persistence"]
            rows = self.rows_of(key, path) if path else []
            if path is None and len(self.leaves(key)) != 1:
                rows = self.evidence.get((key, ""), [])
            # an unconditional "must not be empty" is said once, not again with each list of types
            said_empty = any(x[0]["expr"] == "v is not None" and not x[1].get("when") for x in found)
            entries = [e for x in found for e in x[4]]
            types, complete = self.type_lists(key, path, entries, said_empty, up)
            tail = types + self.finding_notes(key, found, up)

            def told(part):
                """A count the limit's own note gives is not given again for the check."""
                counts = set(re.findall(r'<p class="base">In the five base masters, ([\d,]+) of', "".join(part)))
                return [x for x in part if not any(' reports %s values of ' % n in x for n in counts)]
            # several values can stand behind one path: each is named, and their ranges are not joined
            if path is not None and not key.endswith(".VMAD"):
                return told(one(path, found, rows) + tail), entries, complete
            groups = collections.OrderedDict()
            for x in found:
                rule, place = x[0], x[1]
                what = place.get("name") or rule["leaf"] or self.codes[rule["id"]]
                if header or (path is None and not rule["leaf"] and not place.get("name")):
                    what = ""
                groups.setdefault(what, []).append(x)
            out = []
            if rows:
                out += one(path, [], rows, "The subrecord as a whole" if groups or path is None else "")
            for what, items in groups.items():
                part = one(path, items, [], what)
                if what and part and not part[0].startswith('<p class="limit"'):
                    part.insert(0, para(what + ":"))
                out += part
            return told(list(dict.fromkeys(out + tail))), entries, complete

        def survey_types(path, entries):
            """What the Creation Kit was found to take where SkQE records no restriction."""
            out = []
            for row in (r for r in self.rows_of(key, path) if r["source"] == "ck_types"):
                said.append(row["sentence"])
                types = row["types"].split()
                out.append('<p class="ck-types">%s%s</p>' % ("In other cases: " if entries else "",
                                                             esc(row["sentence"])))
                out.append('<ul class="types wide targets">%s</ul>'
                           % "".join("<li>%s</li>" % self.type_ref(up, t) for t in types))
                # a value with several readings holds more in the masters than the one the sentence is about
                if not row["sentence"].startswith("When this value is"):
                    out.append(self.base_refs(key, path, up, types))
            return "\n".join(x for x in out if x)

        def other_types(path, entries, complete):
            """(what to say under the value, True when it may name a record of any type)."""
            if path not in self.formid_paths(key) or complete:
                return "", False
            if any(x[0]["expr"] == "v == 0" and x[1].get("when") for x in by_path.get(path, [])):
                return "", False        # the other cases must be empty, which is said above
            described = self.data["targets"].get(key + "|" + path)
            if described and not entries:
                return ('<p>Accepted record types:</p><ul class="types wide targets">%s</ul>'
                        % "".join("<li>%s</li>" % self.type_ref(up, t) for t in described)), False
            if key.split(".", 1)[1] == "CTDA" and path.startswith("CTDA.param"):
                return ('<p class="types-by-function">%s the accepted record types depend on the condition function '
                        'named in CTDA.func_idx.</p>' % ("In other cases" if entries else "As a FormID,")), False
            if (key, path) in self.check_targets and not entries:
                types, rule = self.check_targets[(key, path)]
                link = next(self.check_link(x, p, up) for x, p in self.checks[key] if x["id"] == rule)
                return ('<p>Accepted record types, as check %s has them:</p><ul class="types wide targets">%s</ul>'
                        % (link, "".join("<li>%s</li>" % self.type_ref(up, t) for t in types))
                        + self.base_refs(key, path, up, types)), False
            survey = survey_types(path, entries)
            if survey:
                return survey, False
            if entries:
                return ('<p class="types-any">In other cases: SkQE records no restriction on the record type.</p>'), False
            return self.base_refs(key, path, up), True

        parts = list(limits_of(None)[0])
        unlimited, anything = [], []
        for path, rows in self.leaves(key).items():
            self.leaf_count += 1
            blocks = self.table_blocks(key, path, rows, up)
            if key.endswith(".CTDA") and path == "CTDA.func_idx":
                blocks.append('<p>The number names a condition function from the <a href="%sfunctions/index.html">'
                              'list of condition functions</a>.</p>' % up)
            if (key, path) in FIELD_NOTES:
                blocks.append(para(FIELD_NOTES[(key, path)], "note"))
            found_values = self.base.get("values", {}).get("%s|%s" % (key, path))
            if found_values:
                blocks.append('<p class="base">In the five base masters: %s.</p>' % ", ".join(
                    "%s in %s records" % (value, format(n, ",")) for value, n in sorted(found_values.items())))
            if any(self.value_link(key, r["p"]) for r in rows):
                blocks.append(para(NEXT_RELEASE_NAMES, "note"))
            found, entries, complete = limits_of(path)
            blocks += found
            if (key, path) in CONVENTIONS:
                blocks.append('<p class="convention">%s</p>' % esc(CONVENTIONS[(key, path)]))
            if (key, path) in CHECK_MENTIONS:
                rule_id, text = CHECK_MENTIONS[(key, path)]
                link = next(self.check_link(x, p, up) for x, p in self.checks[key] if x["id"] == rule_id)
                blocks.append('<p class="note">%s</p>' % esc(text).replace("{}", link))
            text, any_type = other_types(path, entries, complete)
            if text:
                blocks.append(text)
            if any_type:
                anything.append(path)
            for e in self.rows_of(key, path):
                if e["source"] == "corpus":
                    blocks.append(evidence_line(e))
                    said.append(e["sentence"])
            if blocks:
                label = " / ".join(dict.fromkeys(r["l"] for r in rows if r["l"]))
                title = "<code>%s</code>" % esc(shown(path))
                if label and not shown(path).endswith(label):
                    title += " " + esc(label)
                have_id.add(anchor(path))
                parts.append('<h3 id="%s">%s</h3>\n%s' % (anchor(path), title, "\n".join(blocks)))
            elif not any_type:
                unlimited.append("<code>%s</code>" % esc(shown(path)))
        for path in self.lists_of(key):
            if path not in self.leaves(key):
                parts += one(path, [], self.evidence.get((key, path), []), shown(path) + " (the list)")
        # what the base masters hold, stated for a list or the subrecord as a whole
        for (of, path), found in sorted(self.evidence.items()):
            if of == key and path not in self.leaves(key) and not (path == "" and len(self.leaves(key)) == 1):
                for e in found:
                    if e["source"] == "corpus":
                        parts.append(evidence_line(e))
                        said.append(e["sentence"])
        if anything:
            parts.append('<p class="types-any" data-paths="%s">SkQE records no restriction on the record type of '
                         '%s.</p>' % (
                             esc(" ".join(shown(p) for p in anything)),
                             ", ".join("<code>%s</code>" % esc(shown(p)) for p in anything)))
        if unlimited and parts:
            parts.append("<p>No limit or list of names is recorded for: %s.</p>" % ", ".join(unlimited))
        if not parts:
            parts.append(para("No limit or list of names is recorded for this field signature."))
        return "\n".join(parts), set(said)

    def table_blocks(self, key, path, rows, up):
        """The named values and flag bits of one value. Readings that differ only in width share one table."""
        variants = collections.OrderedDict()
        for r in rows:
            options, bits, word, kind = self.lists(key, r)
            variants.setdefault(json.dumps([options, bits, kind]), []).append(r)
        blocks = []
        for same in variants.values():
            widest = max(same, key=lambda r: bits_of(r["t"]) or 32)
            tables = self.value_tables(key, widest, up)
            if not tables:
                continue
            when = " / ".join(dict.fromkeys("; ".join(r["c"]) for r in same if r["c"]))
            if when and len(variants) > 1:
                tables = para(when[0].upper() + when[1:] + ":") + tables
            narrower = collections.OrderedDict()
            for r in same:
                width = bits_of(r["t"]) or 32
                if width < (bits_of(widest["t"]) or 32) and "Flag bits:" in tables:
                    narrower.setdefault(width, []).append("; ".join(r["c"]))
            for width, conditions in narrower.items():
                text = " / ".join(dict.fromkeys(c for c in conditions if c))
                tables += para("%s the value is %d byte%s, so it has bits 0 to %d only." % (
                    (text[0].upper() + text[1:] + ",") if text else "In one reading", width // 8,
                    "" if width == 8 else "s", width - 1), "note")
            blocks.append(tables)
        return blocks

    def behaviour_part(self, key, said):
        items = []
        lists = [p for p in self.lists_of(key) if p not in self.leaves(key)]
        for path in [""] + lists + list(self.leaves(key)):
            for e in self.evidence.get((key, path), []):
                if e["source"] in ("corpus", "ck_types") or e["sentence"] in said:
                    continue
                name = shown(path) if path else "The subrecord as a whole"
                if path in lists:
                    name += " (the list)"
                items.append('<li data-path="%s"><code>%s</code>: %s</li>' % (esc(path), esc(name),
                                                                             esc(sentence_of(e))))
        if items:
            return '<ul class="evidence">%s</ul>' % "".join(dict.fromkeys(items))
        if said:
            return para("What the Creation Kit was found to do with this field is under Valid Data.")
        return ""

    def error_rows(self, key, found, up):
        seen = {}
        for rule, place in found:
            seen.setdefault(rule["id"], (rule, place))
        rows, said = [], []
        for rule, place in sorted(seen.values(), key=lambda x: (-x[0]["tier"], natural(self.codes[x[0]["id"]]))):
            sig = place["key"].split(".", 1)[1]
            path = None if sig == "Record Header" else self.rule_row(place["key"], rule, place)
            where = shown(path) if path else sig
            if place["key"] != key:
                where = "%s %s" % (place["key"].split(".")[0], where)
            what = ERROR_WORDS[rule["kind"]]
            if sig == "Record Header" and rule["leaf"]:
                where = "Record Header." + rule["leaf"]
            if rule["kind"] == "persistence":
                what = (filled(self.persistence[rule["id"]]["why_short"]).rstrip(".")
                        if rule["id"] in self.persistence else rule["expect"])
            said.append((rule, place, badge(rule["tier"], rule["settled"]), "%s: %s" % (where, what)))
        texts = [(x[2], x[3]) for x in said]
        longer = []
        for rule, place, tier, text in said:
            if texts.count((tier, text)) > 1:
                asked = place.get("expect", rule["expect"])
                if place.get("when"):
                    asked += " (%s)" % place["when"]
                text = "%s - %s" % (text, filled(asked).rstrip("."))
            longer.append((rule, place, tier, text))
        texts = [(x[2], x[3]) for x in longer]
        for rule, place, tier, text in longer:
            if texts.count((tier, text)) > 1:
                text += " (%s)" % rule["id"]
            rows.append("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (tier, esc(text),
                                                                       self.check_link(rule, place, up)))
        return rows

    def errors_part(self, key, up):
        rows = self.error_rows(key, self.checks.get(key, []) + self.read_by.get(key, []), up)
        return (table(["Severity", "Error", "Code"], rows, "errors") if rows
                else para("No check of SkQE names this field signature."))

    def field_entry(self, site, key):
        rt, sig = key.split(".", 1)
        rel = field_url(rt, sig)
        up = "../" * rel.count("/")
        display = self.subs[key].get("display") or ("record header" if sig == "Record Header" else "")
        title = "%s %s - %s" % (rt, shown(sig), display) if display else "%s %s" % (rt, shown(sig))
        have_id = set()
        valid, said = self.valid_part(key, up, have_id)       # first: its headings carry the value anchors
        read_it = re.sub(r"^<section><h2>Read it with SkQE</h2>|</section>$", "", self.read_section(key))
        body = ["<h1>%s</h1>" % esc(title),
                '<p class="note">A field signature of %s.</p>' % self.type_ref(up, rt)]
        body += toc([("what", "What it is", self.what_it_is(key, up)),
                     ("pattern", "Pattern", self.pattern_part(key, up)),
                     ("data-type", "Data type", self.data_type_part(key, up, have_id)),
                     ("valid-data", "Valid Data", valid),
                     ("behaviour", "What the Creation Kit and the game do", self.behaviour_part(key, said)),
                     ("errors", "Errors", self.errors_part(key, up)),
                     ("read", "Read it with SkQE", read_it)])
        body.append(report("%s %s" % (rt, shown(sig)), up))
        site.page(rel, title, "\n".join(body), description="%s: layout, valid data and errors." % title)

    # ---- the record type entry --------------------------------------------------------------

    def references(self):
        """(record type, signature) -> the record types its FormIDs may point at."""
        out = collections.defaultdict(set)
        for key, found in self.checks.items():
            rt, sig = key.split(".", 1)
            lists = collections.defaultdict(list)       # one value under one condition -> its type lists
            for rule, place in found:
                for selector, values, types, _ in target_sets(rule["expr"]):
                    where = (self.rule_row(key, rule, place), selector, values, place.get("when", ""), rule["path"])
                    lists[where].append(set(types))
            for same in lists.values():
                for types in same:
                    if not any(other < types for other in same):
                        out[(rt, sig)].update(types)
        for name, types in self.data["targets"].items():
            rt, sig = name.split("|")[0].split(".", 1)
            out[(rt, sig)].update(types)
        for (key, _), (types, _) in self.check_targets.items():
            out[tuple(key.split(".", 1))].update(types)
        for (key, _), rows in self.evidence.items():
            for row in rows:
                if row["source"] == "ck_types":
                    out[tuple(key.split(".", 1))].update(row["types"].split())
        return out

    def formid_sigs(self, rt):
        return [s for s in self.types[rt] if s != "Record Header"
                and any(r["t"] == "formid" for r in self.subs[rt + "." + s]["rows"])]

    def type_entry(self, site, rt, check_types):
        up = "../../"
        order = collections.defaultdict(list)
        for o in self.data["order"].get(rt, []):
            order[o[0]].append(o)
        sigs = sorted(self.types[rt], key=lambda s: (s != "Record Header",
                                                     min(o[1] for o in order[s]) if s in order else 10 ** 6, s))
        rows = []
        for sig in sigs:
            key = rt + "." + sig
            found = order.get(sig, [])
            always = "yes" if sig == "Record Header" else self.presence(key)[0]
            kinds = ", ".join(self.datatype_ref(up, s) for s in self.types_of(key))
            rows.append('<tr><td>%s</td><td><a href="%s/index.html">%s</a></td><td>%s</td><td>%s</td><td>%s</td>'
                        '<td>%s</td></tr>' % (", ".join(map(str, sorted({o[1] for o in found}))), sig_slug(sig),
                                              esc(shown(sig)), esc(self.subs[key].get("display", "")), always,
                                              "yes" if self.subs[key].get("multi") else "no", kinds))
        signatures = (para("In the order the Creation Kit writes them; those without a position are not in SkQE's "
                           "write order. \"In all base records\" says whether every record of this type in the five "
                           "base masters has the field signature (deleted records left out; - where they hold none). "
                           "It does not say what the game's loading code requires.", "note")
                      + table(["Order", "Signature", "Name", "In all base records", "Repeats", "Data type"], rows,
                              "subs"))

        into, out = collections.defaultdict(set), collections.defaultdict(set)
        recorded = self.references()
        used = collections.defaultdict(set)         # (record type, signature) -> types the base masters name there
        for name, found in self.base.get("refs", {}).items():
            used[tuple(name.split("|")[0].split(".", 1))].update(found)
        for other, sig in set(recorded) | set(used):
            targets = recorded.get((other, sig), set()) | used.get((other, sig), set())
            if rt in targets:
                into[other].add(sig)
            if other == rt:
                for t in targets:
                    out[t].add(sig)
        parts = []
        for heading, found, column in (("Records that refer to it", into, "Through their"),
                                       ("Records it refers to", out, "Through its")):
            lines = []
            for other in sorted(found):
                links = []
                for s in sorted(found[other]):
                    pair = (other, s) if found is into else (rt, s)
                    target = rt if found is into else other
                    links.append('<a href="%s%s">%s</a>%s' % (
                        up, field_url(pair[0], s), esc(shown(s)),
                        "" if target in recorded.get(pair, ()) else " (base masters)"))
                links = ", ".join(links)
                lines.append("<tr><td>%s</td><td>%s</td></tr>" % (self.type_ref(up, other), links))
            if lines:
                body_ = table(["Record type", column], lines, "refs")
            elif found is into:
                body_ = para("No field is recorded as taking a %s record, and no reference in the five base masters "
                             "points to one through a field." % rt)
            elif self.formid_sigs(rt):
                body_ = para("No record type is recorded for a FormID of %s, and the five base masters hold no "
                             "reference from one." % rt)
            else:
                body_ = para("No field signature of %s holds a FormID." % rt)
            parts.append("<h3>%s</h3>\n%s" % (heading, body_))
        parts.append(para("A field counts when SkQE or the Creation Kit gives the record type for it, or when a "
                          "reference in the five base masters goes through it; where only the base masters show it, "
                          'the field is marked "(base masters)". A field without a recorded type and without such a '
                          "reference is not listed.", "note"))

        facts = []
        total = self.counts.get(rt, [])
        if total:
            facts.append(para("Records in the five base masters: %s." % ", ".join(
                "%s in %s" % (format(n, ","), plugin) for plugin, n in total)))
        kind = rt.lower() + "_head"
        if kind in self.data["flags"]:
            facts.append('<p>Record flags with a name, from the <a href="%sflags/%s/index.html">list %s</a>:</p>'
                         % (up, kind_slug(kind), esc(kind)))
            facts.append(table(["Bit", "Mask", "Name"], [
                "<tr><td>%d</td><td>0x%X</td><td>%s</td></tr>" % (n, 1 << n, esc(t))
                for n, t in self.data["flags"][kind]]))
            facts.append(self.extra_names(kind))
        header = self.checks.get(rt + ".Record Header", [])
        if any(r["kind"] == "persistence" for r, _ in header):
            facts.append(para("Some records of this type need the Persistent flag (0x400); the reasons are the "
                              "PERSIST codes under Errors."))
        errors = []
        if header:
            errors.append(para("Errors of the record as a whole. Errors of one value are on its field signature's "
                               "entry."))
            errors.append(table(["Severity", "Error", "Code"],
                                self.error_rows(rt + ".Record Header", header, up), "errors"))
        if rt in check_types:
            errors.append('<p><a href="%stypes/%s/index.html">All checks on %s records</a></p>' % (up, rt, rt))

        title = type_label(rt)
        what = (self.description(rt)
                + table(["", ""], ["<tr><th>Signature</th><td><code>%s</code></td></tr>" % rt,
                                   "<tr><th>Name</th><td>%s</td></tr>" % esc(self.names[rt]),
                                   "<tr><th>Field signatures</th><td>%d</td></tr>" % len(sigs)], "kv"))
        body = ["<h1>%s</h1>" % esc(title), '<p class="note">A record type.</p>']
        body += toc([("what", "What it is", what), ("signatures", "Field signatures", signatures),
                     ("references", "References", "\n".join(parts)),
                     ("facts", "Record facts", "\n".join(facts)), ("errors", "Errors", "\n".join(errors))])
        body.append(report(rt, up))
        site.page("fields/%s/index.html" % rt, title, "\n".join(body),
                  description="%s records: field signatures, references and errors." % title)

    # ---- data types and patterns --------------------------------------------------------------

    def example_block(self, up, token):
        e = self.examples.get(token)
        if not e:
            return ""
        rt, sig = e["key"].split(".", 1)
        record = e["record"] + (" (%s)" % e["edid"] if e["edid"] else "")
        hexed = " ".join(e["hex"][i:i + 2] for i in range(0, len(e["hex"]), 2))
        if e["size"] * 2 > len(e["hex"]):
            hexed += " ..."
        rows = ["<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            esc(path or "(the value)"), offset, size, esc(str(value) if value != "" else "(empty)"))
            for path, offset, size, value in e["values"]]
        if e["values_total"] > len(e["values"]):
            rows.append('<tr><td colspan="4">and %d more</td></tr>' % (e["values_total"] - len(e["values"])))
        lines = pretty(self.patterns[e["key"]]).split("\n")
        if len(lines) > 24:
            lines = lines[:24] + ["  ..."]
        return ('<p><a href="%s%s">%s %s</a> of %s, %d bytes.</p>\n%s\n<p>Bytes:</p>\n%s\n%s'
                % (up, field_url(rt, sig), rt, esc(shown(sig)), esc(record), e["size"], code_block("\n".join(lines)),
                   code_block(hexed), table(["Value", "Offset", "Size", "Decoded"], rows, "example")))

    def datatype_page(self, site, slug):
        up = "../../"
        title, types, about = load_datatypes()[slug]
        rows = []
        for key in sorted(self.subs):
            paths = self.types_of(key).get(slug)
            if paths is None:
                continue
            rt, sig = key.split(".", 1)
            # a value inside script data has only positions in its path: its name says more
            labels = {r["p"]: r["l"] for r in self.subs[key]["rows"] if r["p"] and r["l"]}
            values = []
            for p in paths:
                tail = shown(p)[len(shown(sig)):].lstrip(".")
                if tail.startswith("[") and labels.get(p):
                    tail = labels[p]
                values.append(tail or "(the value)")
            if not values:
                # a count or a size has no name of its own: say what the row is
                values = [r["l"] or r["t"] for r in self.subs[key]["rows"] if datatype_of(r["t"]) == slug]
            names = ", ".join(dict.fromkeys(values))
            if len(names) > 90:
                names = names[:90].rsplit(",", 1)[0] + ", and more"
            rows.append('<tr><td>%s</td><td><a href="%s%s#data-type">%s %s</a></td><td>%s</td></tr>'
                        % (esc(type_label(rt)), up, field_url(rt, sig), rt, esc(shown(sig)), esc(names)))
        heads = "".join('<th><button type="button" data-col="%d">%s</button></th>' % (i, t)
                        for i, t in enumerate(("Record type", "Field", "Values")))
        listing = ('<details class="all"><summary>Every field signature with this data type (%d)</summary>\n'
                   '<table class="sortable"><thead><tr>%s</tr></thead><tbody>\n%s\n</tbody></table></details>'
                   % (len(rows), heads, "\n".join(rows)))
        tokens = {"enum": ["key:enum"], "flags": ["type:bitfield"], "bit-fields": ["type:packed"]}.get(
            slug, ["type:" + kind for kind in types])
        example = next((b for b in (self.example_block(up, t) for t in tokens) if b), "") or para(
            "No example bytes: the only field of this type is in the plugin header, which skqe-w show does not list.")
        body = ["<h1>%s</h1>" % esc(title), '<p class="note">A data type.</p>',
                "<section><h2>What makes it different</h2>\n%s\n</section>" % "".join(para(p) for p in about),
                "<section><h2>Example</h2>\n%s\n</section>" % example,
                "<section><h2>Where it is used</h2>\n%s\n</section>" % listing]
        site.page("datatypes/%s/index.html" % slug, "%s data type" % title, "\n".join(body), ("sort.js",),
                  "The %s data type in Skyrim SE plugins and every field that has it." % title)

    def pattern_page(self, site):
        up = "../"
        explain = load("content", "constructs.json")
        used = constructs(self.patterns)
        missing = sorted(set(used) - set(explain))
        if missing:
            raise SystemExit("content/constructs.json does not explain: %s" % ", ".join(missing))
        groups = [("value", "Value types"), ("layout", "Order and grouping"), ("lists", "Lists and counts"),
                  ("choice", "Unions and conditions"), ("names", "Names and notes")]
        intro = [para("SkQE's catalog says how each subrecord is laid out with one pattern, written in JSON. A pattern "
                      "is a value type's name, a list [ ... ] of patterns, or an object whose \"t\" names a value type "
                      "or a construct."),
                 para("Each example below is a subrecord of a record in one of the five base masters: its pattern, "
                      "its bytes as stored, and what they decode to. Long patterns, byte runs and value lists are "
                      "cut short."),
                 para("The bytes were read with skqe-w show. " + SKQE_W_RELEASE_NOTE, "release")]
        order = list(explain)
        parts = []
        for group, heading in groups:
            blocks = []
            for token in sorted((t for t in used if explain[t][0] == group), key=order.index):
                _, title, text = explain[token]
                head = esc(title)
                if group == "value":
                    slug = datatype_of(token.split(":", 1)[1])
                    head = self.datatype_ref(up, slug, title)
                    text = text or load_datatypes()[slug][2][0]
                example = self.example_block(up, token) or para(
                    "No example bytes: its only use is in the plugin header, which skqe-w show does not list.", "note")
                blocks.append("<h3>%s</h3>\n%s\n%s" % (head, para(text), example))
            parts.append((group, heading, "\n".join(blocks)))
        body = ["<h1>Patterns</h1>"] + intro + toc(parts)
        site.page("patterns/index.html", "Patterns", "\n".join(body),
                  description="The pattern language of SkQE's catalog, with a real example of every value type.")
