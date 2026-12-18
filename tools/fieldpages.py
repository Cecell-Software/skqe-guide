"""What the record type and field signature entries share (see entries.py), and the pages of the shared
value and flag lists and the condition functions. Facts come from data/fields.json, data/catalog.json (the checks) and
data/field_evidence_public.csv (what the Creation Kit was found to do)."""
import collections
import csv
import json
import os
import re

import basecount
from layout import keys_text

from build import (BUILD_DB, EXPORT_AS, NOT_EXPORTED, PLACEHOLDERS, ROOT, SKQE_RELEASE_NOTE, badge, bullets, code_block,
                   deprecated_mark, esc, natural, para, record_names, report, section, shell_arg, table, type_label)

INLINE_LIMIT = 100          # a longer list is shown on its own page only
NEXT_RELEASE_NAMES = ("The names in this list are shown by the next release of SkQE (skqe-w describe); the released "
                      "0.98.1 gives the number.")
# the operator of a condition, as the Creation Kit's own table of operators orders them
OPERATORS = ["==", "!=", ">", ">=", "<", "<="]
# values only a check constrains, with names taken from SkQE's lists: check id -> (list, list name) or names
CHECK_NAMES = {"S-SHARED-085": ("flag", "vmad_fragment"), "S-SHARED-086": ("flag", "vmad_fragment"),
               "S-SHARED-087": ("flag", "vmad_fragment")}
CHECK_NAMES.update({"S-SHARED-055": ("enum", "vmad_script_status"), "S-SHARED-056": ("enum", "vmad_script_status"),
                    "S-SHARED-057": ("enum", "vmad_property_type"), "S-SHARED-058": ("enum", "vmad_property_type"),
                    "B-IMAD-059": ("enum", "imad_dnam_mode")})
CHECK_NAMES.update({"S-SHARED-%03d" % n: ("flag", "vmad_object_handle_flags") for n in range(63, 73)})
# ARMA DNAM bytes 2 and 3: the Creation Kit's counting code, and the game's copy of it
WEIGHT_MESHES = ("A count, not flag bits: the number of weight meshes (_0, _1 and so on) of the %s model, so 2 "
                 "means two weight meshes. The Creation Kit counts the model files again when its window for this "
                 "record is accepted, and stores the count. The game counts the files too, and tests whether the "
                 "count is above 1.")
FIELD_NOTES = {
    ("CELL.XCLC", "XCLC.land_flags"): 'The Creation Kit\'s Cell window has four "Force Hide Land" boxes, Quad 1 to '
                                      "Quad 4; which bit is which box is not established.",
    ("ARMA.DNAM", "DNAM.weight_slider_male"): WEIGHT_MESHES % "male",
    ("ARMA.DNAM", "DNAM.weight_slider_female"): WEIGHT_MESHES % "female",
    ("REFR.Record Header", "Record Header.flags"): "SkQE's list achr_head, for placed actors, names bit 15 Visible "
                                                   "When Distant. The list for placed objects does not name it.",
}
NOT_A_NAME = re.compile(r"^(unknown|unused|data|flags|marker)\b", re.I)
FORM_SQL = ("(SELECT name FROM plugins WHERE plugin_no = c.form_key >> 24) || ':' ||\n"
            "       printf('%06X', c.form_key & 0xFFFFFF) AS form")
INTEGERS = {
    "uint8": (0, 255), "int8": (-128, 127), "uint16": (0, 65535), "int16": (-32768, 32767),
    "uint32": (0, 4294967295), "int32": (-2147483648, 2147483647), "uint64": (0, 18446744073709551615),
    "enum_uint8": (0, 255), "enum_uint16": (0, 65535), "enum_uint32": (0, 4294967295), "hex_uint8": (0, 255),
    "int32_div100": (-2147483648, 2147483647), "int16_div100": (-32768, 32767), "uint16_div65535": (0, 65535),
    "uint8_div100": (0, 255), "uint16_div100": (0, 65535), "uint32_div100": (0, 4294967295),
}
def shown(sig):
    """A signature as text: unprintable bytes written out."""
    return "".join(c if 32 <= ord(c) < 127 else "\\x%02X" % ord(c) for c in sig)


def sig_slug(sig):
    if sig == "Record Header":
        return "Record-Header"
    return "".join(c if c.isalnum() or c == "_" else "x%02X" % ord(c) for c in sig)


def field_url(rt, sig):
    return "fields/%s/%s/index.html" % (rt, sig_slug(sig))


def anchor(path):
    text = shown(path).replace("[n]", "-n").replace("[", "-").replace("]", "")
    return "f-" + re.sub(r"[^A-Za-z0-9_-]+", "-", text)


def kind_slug(kind):
    return re.sub(r"[^A-Za-z0-9_]+", "-", kind) or "unnamed"


def plain(path):
    return path.replace("[n]", "[]")


def bits_of(kind):
    base = kind.split()[-1] if kind.startswith(("flags", "packed")) else kind
    for width in (8, 16, 32, 64):
        if base in ("uint%d" % width, "int%d" % width, "enum_uint%d" % width):
            return width
    return 0


class Fields:
    def __init__(self, data, catalog, codes, evidence_path):
        self.data = data
        with open(os.path.join(ROOT, "data", "export_empty.csv"), encoding="utf-8", newline="") as f:
            self.empty = {(r["record_type"], r["field"]) for r in csv.DictReader(f)}
        self.subs = data["subs"]
        self.types = collections.defaultdict(list)
        for key in self.subs:
            rt, sig = key.split(".", 1)
            self.types[rt].append(sig)
        self.codes = codes
        base = os.path.join(ROOT, "data", "base_masters.json")
        self.base = {"presence": {}, "records": {}, "findings": {}, "limits": {}, "bits": {}, "refs": {}}
        if os.path.exists(base):        # absent only while tools/extract_base.py makes it
            with open(base, encoding="utf-8") as f:
                self.base = json.load(f)
        self.extra_bits = collections.defaultdict(list)     # flag list -> [(bit, name, basis)]
        with open(os.path.join(ROOT, "data", "extra_bit_names.csv"), encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                self.extra_bits[r["list"]].append((int(r["bit"]), r["name"], r["basis"]))
        self.evidence = collections.defaultdict(list)
        with open(evidence_path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                key = r["record_type"] + "." + r["sig"]
                if r["path"] and r["path"] not in self.leaves(key) and r["path"] not in self.lists_of(key):
                    raise SystemExit("evidence row names no field: %s %s" % (key, r["path"]))
                self.evidence[(key, r["path"])].append(r)
        # checks that name a subrecord, or read it
        self.checks, self.read_by = collections.defaultdict(list), collections.defaultdict(list)
        for rule in catalog["rules"]:
            if rule["status"] == "off":
                continue
            for place in rule["places"]:
                key = place["key"]
                self.checks[key].append((rule, place))
                for name in set(place.get("refs", {}).values()):
                    other = key.split(".", 1)[0] + "." + name.split(".")[0].split("[")[0]
                    if other != key and other in self.subs:
                        self.read_by[other].append((rule, place))
        # columns of a database built by the released skqe: path -> (table, column, enum, flag, display)
        self.columns = collections.defaultdict(list)
        for key, info in data["columns"].items():
            rt, path = key.split(".", 1)
            top = re.split(r"[.\[]", path, maxsplit=1)[0]
            self.columns[rt + "." + top].append((path, info))
        self.kind_users = collections.defaultdict(set)
        for key, info in data["columns"].items():
            rt, path = key.split(".", 1)
            for word, kind in (("enum", info[2]), ("flag", info[3])):
                if kind:
                    self.kind_users[(word, kind)].add((rt, path))
        for name, (word, kind) in data.get("value_links", {}).items():
            rt, sig, inner = name.split(".", 2)
            path = sig if not inner else sig + inner if inner.startswith("[") else sig + "." + inner
            self.kind_users[(word, kind)].add((rt, path))
        for rt in self.types:
            kind = rt.lower() + "_head"
            if kind in data["flags"] and rt + ".Record Header" in self.subs:
                self.kind_users[("flag", kind)].add((rt, "Record Header.flags"))
        groups = collections.defaultdict(list)
        for key in sorted(self.subs):
            groups[self.layout_key(key)].append(key)
        self.same = {key: group for group in groups.values() for key in group}
        self.layouts = len(groups)
        self.undescribed = []
        self.leaf_count = 0

    # ---- values --------------------------------------------------------------------------

    def column_of(self, key, path):
        rt = key.split(".", 1)[0]
        found = self.data["columns"].get(rt + "." + plain(path))
        if found is None and path.endswith(".flags"):
            # a subrecord that is one flag value has one column, named after the subrecord
            found = self.data["columns"].get(rt + "." + plain(path)[:-6])
        return found

    def lists(self, key, row):
        """(enum options, flag bits, kind word, kind name) of one row."""
        rt, sig = key.split(".", 1)
        options, bits, word, kind = row.get("e"), row.get("b"), "", ""
        integer = row["t"] in INTEGERS or row["t"] == "fourcc" or row["t"].startswith(("flags", "uint, bit", "int, bit", "bool, bit"))
        column = self.column_of(key, row["p"]) if row["p"] else None
        if column and integer:
            if column[3]:
                word, kind = "flag", column[3]
                bits = bits or self.data["flags"][kind]
            elif column[2]:
                word, kind = "enum", column[2]
                options = options or self.data["enums"][kind]
        link = self.value_link(key, row["p"])
        if (key, row["p"]) in basecount.NOT_FLAGS:
            return None, None, "", ""
        # XLOC's first byte is the lock level: the released database links its column to the flag list instead
        if link and integer and not options and (not word or (key, row["p"]) == ("REFR.XLOC", "XLOC[0]")):
            word, kind = link
            if word == "flag":
                bits = bits or self.data["flags"][kind]
            else:
                options, bits = self.data["enums"][kind], None
        if sig == "Record Header" and row["p"] == "Record Header.flags" and rt.lower() + "_head" in self.data["flags"]:
            word, kind = "flag", rt.lower() + "_head"
            bits = self.data["flags"][kind]
        return options, bits, word, kind

    def value_link(self, key, path):
        """(word, list) of a value name link, or None."""
        sig = key.split(".", 1)[1]
        if not path:
            return None
        inner = path[len(sig):].lstrip(".")
        links = self.data.get("value_links", {})
        return links.get(key + "." + inner) or links.get(key + "." + re.sub(r"(?<=\w)\[\d+\]", "[n]", inner))

    def layout_key(self, key):
        sig = key.split(".", 1)[1]
        sub = self.subs[key]
        rows = []
        for row in sub["rows"]:
            options, bits, word, kind = self.lists(key, row)
            rows.append([row.get(k) for k in ("o", "s", "t", "p", "l", "c", "r", "d", "n", "a")] + [options, bits])
        return json.dumps([sig, sub.get("display"), sub.get("multi", 0), sub.get("strings"), rows])

    def leaves(self, key):
        """path -> rows, in the order SkQE reads them."""
        out = collections.OrderedDict()
        for row in self.subs[key]["rows"]:
            if row["p"]:
                out.setdefault(row["p"], []).append(row)
        return out

    def lists_of(self, key):
        """The lists of a subrecord, in the order SkQE reads them."""
        return list(dict.fromkeys(r["r"] for r in self.subs[key]["rows"] if r["r"]))

    def leaf_checks(self, key, path):
        sig = key.split(".", 1)[1]
        want = plain(path).replace("[]", "")
        found = []
        for rule, place in self.checks.get(key, []):
            names = {n.replace("[]", "") for n in place["fields"]}
            if want in names and (want != sig or len(self.leaves(key)) == 1):
                found.append((rule, place))
        return found

    def check_link(self, rule, place, up):
        code = self.codes[rule["id"]]
        url = "codes/%s/index.html" % code
        if len(rule["places"]) > 1:
            url = "codes/%s/%s/index.html" % (code, re.sub(r"[^A-Za-z0-9_]+", "-", place["key"]))
        return '<a href="%s%s">%s</a>' % (up, url, code)

    def extra_names(self, kind, width=64):
        """What is known of a bit that a flag list does not name."""
        return "".join(para("Not in this list: bit %d (0x%X) is %s, %s." % (bit, 1 << bit, name, basis))
                       for bit, name, basis in self.extra_bits.get(kind, []) if bit < width)

    def value_tables(self, key, row, up):
        options, bits, word, kind = self.lists(key, row)
        width = bits_of(row["t"]) or 32
        fit = lambda flags: flags if flags is None else [f for f in flags if f[0] < width]
        bits = fit(bits)
        parts = []
        # the pattern catalog's own list and the database's list can differ: then both are shown
        other = None
        if kind:
            listed = self.data["flags" if word == "flag" else "enums"][kind]
            if word == "flag":
                listed = fit(listed)
            if listed != (bits if word == "flag" else options):
                other = listed
        link = ""
        if kind:
            link = ' <a href="%s%ss/%s/index.html">List %s</a>' % (up, word, kind_slug(kind), esc(kind))
        both = None             # the two lists in one table, where they differ and are short
        if other and (options if word == "enum" else bits):
            mine = options if word == "enum" else bits
            if len(mine) <= INLINE_LIMIT and len(other) <= INLINE_LIMIT:
                both = two_lists(word, mine, other)
        if options:
            if len(options) > INLINE_LIMIT:
                parts.append("<p>%d named values.%s</p>" % (len(options), link))
            else:
                parts.append("<p>Named values:%s</p>" % link)
                if row["t"] == "fourcc":
                    parts.append(para("Each number is the four characters read as a little-endian integer."))
                parts.append(both if both and word == "enum" else option_table(options))
                parts.append(para("A number not in this table has no name in SkQE's list.", "note"))
        set_bits = self.base["bits"].get(key + "|" + row["p"])
        if bits is not None and (bits or kind):
            parts.append("<p>Flag bits:%s</p>" % link)
            if bits:
                parts.append(both if both and word == "flag" else bit_table(bits))
                parts.append(placeholder_note(bits))
            extra = [[b, ""] for b, _, _ in self.extra_bits.get(kind, [])]
            parts.append(self.extra_names(kind, width))
            parts.append(unnamed_bits(list(bits) + extra, width, set_bits))
        elif row["t"].startswith("flags"):
            parts.append(unnamed_bits([], bits_of(row["t"]), set_bits))
        if both:
            parts.append(para("The last column shows SkQE's reference list %s, which its database uses for this field; "
                              "it differs from the pattern catalog's names." % kind, "note"))
        elif other is not None:
            parts.append("<p>SkQE's reference list %s, which its database uses for this field, differs from the "
                         "pattern catalog's names above:</p>" % esc(kind))
            if len(other) > INLINE_LIMIT:
                parts.append("<p>%d entries.%s</p>" % (len(other), link))
            elif other:
                parts.append(bit_table(other) if word == "flag" else option_table(other))
            else:
                parts.append(para("It has no entries."))
        return "\n".join(parts)

    # ---- page parts -----------------------------------------------------------------------

    def facts(self, key, up):
        rt, sig = key.split(".", 1)
        sub = self.subs[key]
        order = [o for o in self.data["order"].get(rt, []) if o[0] == sig]
        rows = [("Record type", '<a href="%sfields/%s/index.html">%s</a>' % (up, rt, esc(type_label(rt)))),
                ("Subrecord", "<code>%s</code>" % esc(shown(sig)))]
        if sig == "Record Header":
            rows.append(("Present", "every record starts with it"))
        else:
            rows.append(("In every record of the five base masters", self.presence(key)[1]))
        if sig != "Record Header" and order:
            positions = sorted({o[1] for o in order})
            rows.append(("Position%s in the Creation Kit's write order" % ("s" if len(positions) > 1 else ""),
                         ", ".join(map(str, positions))))
            groups = list(dict.fromkeys(o[2] for o in order if o[2]))
            if groups:
                rows.append(("Written as part of the group%s" % ("s" if len(groups) > 1 else ""),
                             esc(", ".join(groups))))
        elif sig != "Record Header":
            rows.append(("Write order", "not listed in SkQE's write order"))
        if sig != "Record Header":
            rows.append(("Can repeat", "yes" if sub.get("multi") else "no"))
        if sub.get("strings"):
            rows.append(("Localized text table", esc(sub["strings"])))
        note = "" if sig == "Record Header" else para(
            "Presence is counted over the five base masters' records of this type, deleted records left out. It "
            "does not say what the game's loading code requires.", "note")
        return table(["", ""], ["<tr><th>%s</th><td>%s</td></tr>" % (esc(a), b) for a, b in rows], "kv") + note

    def presence(self, key):
        """(yes, no or "-", the words) for whether the base masters' records of the type all have the subrecord."""
        found = self.base["presence"].get(key)
        if not found or not found[1]:
            return "-", "they hold no record of this type"
        lack, total = found
        if not lack:
            return "yes", "yes (all %s)" % format(total, ",")
        return "no", "no (%s of %s records lack it)" % (format(lack, ","), format(total, ","))

    # ---- the values a check accepts ------------------------------------------------------

    def rule_row(self, key, rule, place):
        """The path a check judges, or None when the catalog does not give it a name of its own."""
        leaves = self.leaves(key)
        if place.get("path") in leaves:
            return place["path"]
        sig = key.split(".", 1)[1]
        names = [plain(n).replace("[]", "") for n in place["fields"]]
        flat = {p: plain(p).replace("[]", "") for p in leaves}
        for wanted in ([sig + "." + rule["leaf"]] if rule["leaf"] else []) + [n for n in names if n != sig]:
            for p, f in flat.items():
                if f == wanted or re.sub(r"\[\d+\]", "", f) == re.sub(r"\[\d+\]", "", wanted):
                    return p
        if rule["leaf"]:
            for p, f in flat.items():
                if f.split(".")[-1] == rule["leaf"]:
                    return p
        repeated = re.fullmatch(r"/repeat(?:/case\([^)]*\)|/default)?(\[\d+\])", rule["path"] or "")
        if repeated and sig + "[n]" + repeated.group(1) in leaves:
            return sig + "[n]" + repeated.group(1)
        position = re.match(r"\[\d+\]", rule["path"] or "")
        if position and sig + position.group(0) in leaves:
            return sig + position.group(0)
        return next(iter(leaves)) if len(leaves) == 1 else None

    def names_for(self, key, path, rule):
        """number (an enum's) or bit (a flag's) -> name, for the value a check judges."""
        if rule["id"] in CHECK_NAMES:
            word, kind = CHECK_NAMES[rule["id"]]
            return {n: t for n, t in self.data["flags" if word == "flag" else "enums"][kind]}
        names = {}
        for row in self.leaves(key).get(path, []):
            options, bits, _, _ = self.lists(key, row)
            for n, t in (bits if rule["kind"] == "flags_known_bits" else options) or options or bits or []:
                names.setdefault(n, t)
            kind = self.lists(key, row)[3]
            for bit, name, _ in self.extra_bits.get(kind, []) if rule["kind"] == "flags_known_bits" else []:
                names.setdefault(bit, name)
        return names

    def accepted_block(self, key, path, rule, place, up):
        expr, rid = rule["expr"], rule["id"]
        head = "<p>%s accepts: %s.</p>" % (self.check_link(rule, place, up), esc(rule["expect"].replace("it must ", "it must ")))
        names = self.names_for(key, path, rule)
        unknown = "name not known"
        boolean = (any(r["t"].startswith("bool") for r in self.leaves(key).get(path, []))
                   or rule["leaf"] in ("single_pass", "is_snow") or rid in ("C-MATO-005", "C-MATO-006"))
        if key.endswith(".CTDA") and rid == "S-SHARED-020":
            return ""           # the list of condition functions is linked at the value
        if rid == "S-SHARED-021":
            rows = ["<tr><td>%d</td><td><code>%s</code></td></tr>" % (i, esc(t)) for i, t in enumerate(OPERATORS)]
            return (head + para("The operator is the top three bits (the byte divided by 32):") +
                    table(["Operator number", "Meaning"], rows))
        mask = re.fullmatch(r"v & ~(0x[0-9A-Fa-f]+) == 0(?: and .*)?", expr)
        if rid in ("A-CPTH-001", "S-SHARED-194"):
            if names:
                return ""       # the value's own list names every combination the check accepts
        if mask:
            value = int(mask.group(1), 16)
            bits = [b for b in range(32) if value >> b & 1]
            if bits and all(b in names for b in bits) and path is not None:
                return ""
            if path is not None and any(b in names for b in bits):
                return head + unnamed_accepted("bit", [b for b in bits if b not in names])
            rows = ["<tr><td>%d</td><td>0x%X</td><td>%s</td></tr>" % (b, 1 << b, esc(names.get(b, unknown)))
                    for b in bits]
            return head + table(["Accepted bit", "Mask", "Meaning"], rows)
        values = None
        m = re.match(r"v in \{([^}]*)\}", expr)
        r = re.fullmatch(r"(?:v == -1 or )?(?:v == 0xFFFFFFFF or )?\(?(-?\d+) <= v <= (\d+)(.*?)\)?", expr)
        if m:
            values = [int(x.strip(), 0) for x in m.group(1).split(",")]
        elif r:
            lo, hi, rest = int(r.group(1)), int(r.group(2)), r.group(3)
            step = 5 if "% 5 == 0" in rest else 1
            values = list(range(lo, hi + 1, step))
            if "v == -1" in expr:
                values.insert(0, -1)
        elif expr == "v & 3 != 3":
            values = [0, 1, 2]
        if values is None:
            return ""
        if rid == "E-WEAP-023":
            names = {0: "no flag set", 1: names.get(0, unknown)}
        if values and path is not None and len(names) <= INLINE_LIMIT and all(v in names for v in values):
            return ""
        if path is not None and len(names) <= INLINE_LIMIT and any(v in names for v in values) and len(values) <= 40:
            return head + unnamed_accepted("value", [v for v in values if v not in names])
        if len(values) > 40:
            return head
        if boolean and values == [0, 1]:
            names = {0: "false", 1: "true"}
        elif rid in ("D-PACK-004", "D-PACK-005"):
            names = {v: "Any" if v == -1 else ("the hour" if rid == "D-PACK-004" else "the minute") for v in values}
        elif rid == "S-SHARED-054":
            names = {1: "object format 1", 2: "object format 2"}
        elif rid in ("S-SHARED-059", "S-SHARED-060", "S-SHARED-061", "S-SHARED-062"):
            names = {0: "false", 1: "true"}
        rows = ["<tr><td>%s</td><td>%s</td></tr>" % (("0x%X" % v) if v > 0xFFFF else v, esc(names.get(v, unknown)))
                for v in values]
        return head + table(["Accepted value", "Meaning"], rows)

    def read_section(self, key):
        rt, sig = key.split(".", 1)
        parts = []
        cols = sorted(self.columns.get(key, []), key=lambda c: natural(c[0]))
        if sig == "Record Header":
            parts.append(para("These values are not export fields. In a database built by skqe the record flags and "
                              "form version are columns of the forms table; the other header values are not stored."))
            parts.append(code_block(BUILD_DB))
            parts.append(code_block("SELECT (SELECT name FROM plugins WHERE plugin_no = f.form_key >> 24) || ':' ||\n"
                                    "       printf('%%06X', f.form_key & 0xFFFFFF) AS form, f.edid,\n"
                                    "       printf('0x%%08X', f.flags) AS record_flags, f.form_version\n"
                                    "FROM forms f\nWHERE f.type = '%s';" % rt))
        elif rt == "TES4":
            parts.append(para("The plugin header is read with info:"))
            parts.append(code_block("skqe info MyMod.esp --json"))
        elif shown(sig) != sig:
            parts.append(para("This signature holds an unprintable byte, so it cannot be typed as an export field "
                              "name. List the record type's fields, or use the database."))
            parts.append(code_block("skqe fields MyMod.esp %s" % rt))
        elif (rt, sig) in NOT_EXPORTED:
            parts.append(para("The released SkQE 0.98.1 does not export the values of this subrecord. It lists that "
                              "records have it."))
            parts.append(code_block("skqe fields MyMod.esp %s" % rt))
        else:
            names = [sig] + [p for p, _ in cols if "[]" not in p and p != sig and not p.endswith("_unnamed_bits")
                             and (rt, p) not in EXPORT_AS]
            text = ("skqe fields MyMod.esp %s\nskqe export MyMod.esp --type %s --fields %s --csv"
                    % (rt, rt, shell_arg(",".join(["EDID"] + ([n for n in names if n != "EDID"])))))
            parts.append(code_block(text))
            parts.append(para("fields lists what this plugin's records hold; export prints the values of every record "
                              "of the type."))
            quiet = [n for n in names if (rt, n) in self.empty]
            if quiet:
                parts.append(para("On the five base masters the released SkQE 0.98.1 printed nothing for: %s. That "
                                  "column can stay empty." % ", ".join(quiet)))
        if cols:
            tables = collections.OrderedDict()
            for path, info in cols:
                tables.setdefault(info[0], []).append(info[1])
            parts.append("<h3>With SQL</h3>")
            parts.append(code_block(BUILD_DB))
            for name, columns in tables.items():
                wanted = ", ".join('c."%s"' % c.replace('"', '""') for c in columns)
                parts.append(code_block('SELECT %s,\n       %s\nFROM "%s" c;' % (FORM_SQL, wanted, name)))
        elif sig != "Record Header":
            parts.append(para("A database built by the released SkQE 0.98.1 has no column for this subrecord."))
        parts.append(para(PLACEHOLDERS + " " + SKQE_RELEASE_NOTE, "note"))
        return section("Read it with SkQE", *parts)

    def list_pages(self, site):
        up = "../../"
        for word, title, store in (("enum", "Value list", "enums"), ("flag", "Flag list", "flags")):
            links = []
            for kind, values in sorted(self.data[store].items()):
                slug = kind_slug(kind)
                body = ["<h1>%s %s</h1>" % (title, esc(kind))]
                if word == "enum":
                    body.append(para("The names SkQE gives the numbers of a choice. A number not listed has no name."))
                    body.append(option_table(values))
                else:
                    body.append(para("The names SkQE gives the bits of a flag field."))
                    body.append(bit_table(values) if values else para("No bit has a name in this list."))
                    body.append(placeholder_note(values))
                    if kind == "arma_dnam_weight_slider" or kind == "arma_dnam":
                        body.append(para("The two bytes of ARMA DNAM that SkQE links to this list are not flags: each "
                                         "is a count of weight meshes."))
                    body.append(self.extra_names(kind))
                users = sorted(self.kind_users.get((word, kind), ()))
                items = []
                for rt, path in users:
                    sig = re.split(r"[.\[]", path, maxsplit=1)[0]
                    if rt + "." + sig in self.subs:
                        leaf = path.replace("[]", "[n]")
                        items.append('<a href="%s%s#%s">%s %s</a>' % (up, field_url(rt, sig), anchor(leaf), rt,
                                                                     esc(shown(path))))
                if kind == "any__head":
                    none = ("No field page uses this list. A database built by the released SkQE 0.98.1 links it to "
                            "the flags column of its forms table.")
                else:
                    none = "No field in a database built by the released SkQE 0.98.1 is linked to this list."
                if any(v == [word, kind] for v in self.data.get("value_links", {}).values()):
                    body.append(para(NEXT_RELEASE_NAMES, "note"))
                body.append(section("Used by", bullets(items) if items else para(none)))
                site.page("%s/%s/index.html" % (store, slug), "%s %s" % (title, kind), "\n".join(body))
                links.append('<li><a href="%s/index.html">%s</a> <span>%d</span></li>' % (slug, esc(kind), len(values)))
            site.page("%s/index.html" % store, "%ss" % title,
                      '<h1>%ss</h1>\n<ul class="types wide">%s</ul>' % (title, "".join(links)))

    def function_pages(self, site):
        up = "../../"
        users = sorted((k for k in self.subs if k.endswith(".CTDA")))
        links = []
        first = {}
        for k in users:
            first.setdefault(self.same[k][0], []).append(k.split(".")[0])
        where = bullets(['<a href="%s%s">%s</a> (the condition layout of %s)' % (
            up, field_url(*k.split(".", 1)), k.replace(".", " "), ", ".join(rts)) for k, rts in sorted(first.items())])
        for index, name, p1, p2 in self.data["functions"]:
            body = ["<h1>Condition function %d: %s</h1>" % (index, esc(name)),
                    table(["", ""], ["<tr><th>Function number</th><td>%d</td></tr>" % index,
                                     "<tr><th>Parameter 1 in SkQE's table</th><td>%s</td></tr>" % esc(p1 or "none given"),
                                     "<tr><th>Parameter 2 in SkQE's table</th><td>%s</td></tr>" % esc(p2 or "none given")],
                          "kv"),
                    para("A condition names its function by this number (CTDA.func_idx)."),
                    para("Purpose not yet described.", "todo"),
                    section("Condition fields", where)]
            site.page("functions/%d/index.html" % index, "Function %d %s" % (index, name), "\n".join(body))
            links.append('<li><a href="%d/index.html">%d %s</a></li>' % (index, index, esc(name)))
        site.page("functions/index.html", "Condition functions",
                  '<h1>Condition functions</h1>\n<ul class="types wide">%s</ul>' % "".join(links))

    def build(self, site, check_types):
        from entries import load_datatypes
        for key in sorted(self.subs):
            self.field_entry(site, key)
        links = []
        names = record_names()
        for rt in sorted(self.types):
            self.type_entry(site, rt, check_types)
            links.append('<li><a href="%s/index.html">%s</a>%s <span>%d</span></li>'
                         % (rt, esc(type_label(rt)), deprecated_mark(rt), len(self.types[rt])))
        lists = ('<a href="../enums/index.html">Value lists</a> | <a href="../flags/index.html">Flag lists</a> '
                 '| <a href="../functions/index.html">Condition functions</a>')
        built = list(load_datatypes())
        self.pattern_page(site)
        for s in built:
            self.datatype_page(site, s)
        kinds = load_datatypes()
        site.page("datatypes/index.html", "Data types",
                  "<h1>Data types</h1>\n%s\n<ul class=\"types named\">%s</ul>" % (
                      para("Every value type of a field, each with a page that lists the fields which have it."),
                      "".join('<li><a href="%s/index.html">%s</a> %s</li>' % (s, esc(s), esc(" ".join(kinds[s][2][:2])))
                              for s in built)),
                  description="The data types of values in Skyrim SE plugins.")
        lists += ' | <a href="../patterns/index.html">Patterns</a>'
        lists += "".join(' | <a href="../datatypes/%s/index.html">%s data type</a>' % (s, s) for s in built)
        site.page("fields/index.html", "Record types",
                  "<h1>Record types</h1>\n%s\n<p>%s</p>\n<ul class=\"types named\">%s</ul>" % (
                      para("Every record type of SkQE's catalog, with the number of its field signatures."),
                      lists, "".join(links)))
        self.list_pages(site)
        self.function_pages(site)
        entries = [["patterns", "patterns/index.html", "the pattern language", 0, "pattern patterns"],
                   ["data types", "datatypes/index.html", "every data type", 0, "data type types value types"]]
        entries += [[s, "datatypes/%s/index.html" % s, "data type", 0, "data type"] for s in built]
        for rt in sorted(self.types):
            entries.append([rt, "fields/%s/index.html" % rt, "" if names[rt] == rt else names[rt], 0, "record type"])
        for key in sorted(self.subs):
            rt, sig = key.split(".", 1)
            values = " ".join(shown(p) for p in self.leaves(key))
            entries.append(["%s %s" % (rt, shown(sig)), field_url(rt, sig), key, 0,
                            "%s %s %s" % (type_label(rt), self.subs[key].get("display", ""), values[:160])])
        for word, store in (("value list", "enums"), ("flag list", "flags")):
            entries += [[kind, "%s/%s/index.html" % (store, kind_slug(kind)), word, 0, word]
                        for kind in sorted(self.data[store])]
        entries += [[name, "functions/%d/index.html" % i, str(i), 0, "condition function"]
                    for i, name, _, _ in self.data["functions"]]
        site.write("assets/search-fields.js", "window.SKQE_FIELDS=" +
                   json.dumps(entries, separators=(",", ":"), ensure_ascii=True) + ";\n")

        return {"field_pages_subrecord": len(self.subs), "field_pages_type": len(self.types),
                "enum_pages": len(self.data["enums"]), "flag_pages": len(self.data["flags"]),
                "function_pages": len(self.data["functions"]), "layouts": self.layouts,
                "leaf_anchors": self.leaf_count, "purpose_not_described": len(self.undescribed),
                "datatype_pages": len(built)}


def reference_condition(rows, rule_path):
    """The layout a reference rule applies in: "when ...", or "" when the field has one layout only."""
    references = [r for r in rows if r["t"] == "formid"]
    arms = re.findall(r"case\(([^)]*)\)|/(default)", rule_path or "")
    if not arms and len(references) == len(rows):
        return ""
    covered = references
    for keys, default in arms:
        if default:
            chosen = [r for r in references if any(" is not " in c or "none of" in c for c in r["c"])]
        else:
            text = keys_text(keys.split("|"))
            chosen = [r for r in references if any(c.endswith(" is " + text) for c in r["c"])]
        covered = chosen or covered
    conditions = list(dict.fromkeys(" and ".join(r["c"]) for r in covered))
    return "" if "" in conditions else " or ".join(conditions)


def two_lists(word, mine, other):
    """One table of the pattern catalog's names and, beside them, what SkQE's reference list has."""
    mine, other = dict(mine), dict(other)
    rows = []
    for n in sorted(set(mine) | set(other)):
        cells = [str(n)] + (["0x%X" % (1 << n)] if word == "flag" else [])
        name = mine.get(n)
        theirs = "not named" if n not in other else "same" if other[n] == name else other[n]
        cells += [esc(name) if name is not None else "not named", esc(theirs)]
        rows.append("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in cells))
    heads = ["Number", "Name"] if word == "enum" else ["Bit", "Mask", "Name"]
    return table(heads + ["In the reference list"], rows)


def unnamed_accepted(word, numbers):
    return para("Of the %ss it accepts, %s no known name." % (word, "%s %s has" % (word, numbers[0])
                if len(numbers) == 1 else "%ss %s have" % (word, ", ".join(map(str, numbers)))))


def option_table(options):
    return table(["Number", "Name"], ["<tr><td>%d</td><td>%s</td></tr>" % (n, esc(t)) for n, t in options])


def bit_table(bits):
    return table(["Bit", "Mask", "Name"], ["<tr><td>%d</td><td>0x%X</td><td>%s</td></tr>" % (n, 1 << n, esc(t))
                                           for n, t in bits])


def placeholder_note(bits):
    """SkQE's lists hold entries such as "Unknown 19", which name nothing."""
    found = [(n, t) for n, t in bits if re.fullmatch(r"Unknown \d+", t)]
    if not found:
        return ""
    counted = " The number in them counts bits from 1, so it is one more than the bit's own number here." if all(
        t == "Unknown %d" % (n + 1) for n, t in found) else ""
    return para("Entries such as %s are placeholders in SkQE's list, not names.%s" % (found[0][1], counted), "note")


def bit_runs(numbers):
    groups = []
    for n in numbers:
        if groups and n == groups[-1][1] + 1:
            groups[-1][1] = n
        else:
            groups.append([n, n])
    return ", ".join(str(a) if a == b else "%d to %d" % (a, b) for a, b in groups)


def unnamed_bits(bits, width, set_bits=None):
    """What is said of the bits without a name. set_bits: bit -> how many values of the base masters set it,
    or None when they were not counted."""
    named = {n for n, _ in bits}
    rest = [n for n in range(width) if n not in named]
    if not rest:
        return ""
    text = "No name is known for bit%s %s." % ("" if len(rest) == 1 else "s", bit_runs(rest))
    if set_bits is not None:
        used = [(n, set_bits[str(n)]) for n in rest if set_bits.get(str(n))]
        if not used:
            text += " The five base masters set %s." % ("it in no value" if len(rest) == 1 else "none of them")
        else:
            text += " The five base masters do set %s." % ", ".join(
                "bit %d (in %s value%s)" % (n, format(c, ","), "" if c == 1 else "s") for n, c in used)
    return para(text, "unnamed")


def display_words(text):
    words = {"x": "multiplied by ", "/": "divided by ", "+": "plus ", "-": "minus "}
    steps, _, condition = text.partition(" if:")
    if steps.startswith("SkQE shows"):
        return steps
    out = []
    for step in steps.split():
        if step == "1/x":
            out.append("1 divided by the value")
        else:
            out.append(words[step[0]] + step[1:])
    result = "the stored value " + ", then ".join(out)
    if condition:
        name, _, values = condition.partition("=")
        result += " (only when %s is %s)" % (name, values.replace(",", " or "))
    return result


def sentence_of(e):
    text = e["sentence"]
    if e["conditional"] == "yes" and e["source"] != "ck_load_neutral":
        text = "In some records, depending on other values or settings: " + text
    return text


def evidence_line(e):
    return '<p class="ck" data-path-evidence="1">%s</p>' % esc(sentence_of(e))


def build(site, catalog, code_of, check_types):
    from entries import Encyclopedia
    with open(os.path.join(ROOT, "data", "fields.json"), encoding="utf-8") as f:
        data = json.load(f)
    fields = Encyclopedia(data, catalog, code_of, os.path.join(ROOT, "data", "field_evidence_public.csv"))
    return fields.build(site, check_types)
