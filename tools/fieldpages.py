"""The field pages: one per record type, one per subrecord, the shared value and flag lists and the
condition functions. Facts come from data/fields.json, data/catalog.json (the checks) and
data/field_evidence_public.csv (what the Creation Kit was found to do)."""
import collections
import csv
import json
import os
import re

from layout import keys_text

from build import (BUILD_DB, EXPORT_AS, NOT_EXPORTED, PLACEHOLDERS, ROOT, SKQE_RELEASE_NOTE, badge, bullets, code_block,
                   esc, natural, para, record_names, report, section, shell_arg, table)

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
FIELD_NOTES = {
    ("CELL.XCLC", "XCLC.land_flags"): 'The Creation Kit\'s Cell window has four "Force Hide Land" boxes, Quad 1 to '
                                      "Quad 4; which bit is which box is not established.",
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
# type -> (what it is, how SkQE shows it when that differs from what is stored)
TYPES = {
    "float32": ("32-bit floating point number", ""),
    "float32_disp_rad2deg": ("32-bit floating point number, an angle", "Stored in radians. SkQE's display form is degrees."),
    "float_rad2deg": ("32-bit floating point number, an angle", "Stored in radians. SkQE shows degrees (0 up to 360)."),
    "float_default": ("32-bit floating point number", 'The bit pattern 0x7F7FFFFF is shown as "Default".'),
    "float_default_rad2deg": ("32-bit floating point number, an angle",
                              'Stored in radians, shown in degrees; the bit pattern 0x7F7FFFFF is shown as "Default".'),
    "float32_div100": ("32-bit floating point number", "SkQE shows the stored value divided by 100."),
    "float_color255": ("32-bit floating point number, one colour channel",
                       "SkQE shows the stored value multiplied by 255, rounded."),
    "int32_div100": ("signed 32-bit integer", "SkQE shows the stored value divided by 100."),
    "int16_div100": ("signed 16-bit integer", "SkQE shows the stored value divided by 100."),
    "uint8_div100": ("unsigned 8-bit integer", "SkQE shows the stored value divided by 100."),
    "uint16_div100": ("unsigned 16-bit integer", "SkQE shows the stored value divided by 100."),
    "uint32_div100": ("unsigned 32-bit integer", "SkQE shows the stored value divided by 100."),
    "uint16_div65535": ("unsigned 16-bit integer", "SkQE shows the stored value divided by 65535."),
    "bool": ("true or false in one byte (0 or 1)", "Another byte is shown as its number."),
    "bool32": ("true or false in four bytes (0 or 1)", "Another value is shown as its number."),
    "formid": ("FormID: 4 bytes naming a record", ""),
    "fourcc": ("four characters", ""),
    "zstring": ("text ending in a zero byte", ""),
    "lstring": ("text", "In a localized plugin the field holds a 4-byte string number; otherwise the text itself, "
                        "ending in a zero byte."),
    "str8": ("text with a 1-byte length in front", ""),
    "str16": ("text with a 2-byte length in front", ""),
    "str32": ("text with a 4-byte length in front", ""),
    "bytes": ("raw bytes", ""),
    "empty_marker": ("no data: the subrecord is a marker", ""),
    "skipped": ("bytes SkQE does not read", ""),
    "value_ref": ("not stored: SkQE repeats a value read earlier", ""),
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


def range_text(kind):
    if kind in INTEGERS:
        return "%d to %d" % INTEGERS[kind]
    if kind.startswith("float"):
        return "any 32-bit float"
    return ""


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

    def type_text(self, row):
        kind = row["t"]
        if kind.startswith("flags "):
            return "flag bits in an unsigned %d-bit integer" % bits_of(kind), ""
        if kind.startswith("packed "):
            return "an unsigned %d-bit integer holding several values" % bits_of(kind), ""
        if "bit" in kind and "," in kind:
            word, rest = kind.split(", ", 1)
            return "%s held in %s of an integer" % ({"uint": "unsigned number", "int": "signed number",
                                                     "bool": "true or false"}.get(word, word), rest), ""
        if kind in TYPES:
            return TYPES[kind]
        if kind in INTEGERS:
            names = {"enum_uint8": "unsigned 8-bit integer used as a choice",
                     "enum_uint16": "unsigned 16-bit integer used as a choice",
                     "enum_uint32": "unsigned 32-bit integer used as a choice", "hex_uint8": "byte shown in hex"}
            if kind in names:
                return names[kind], ""
            return "%s %d-bit integer" % ("unsigned" if kind.startswith("u") else "signed", bits_of(kind)), ""
        raise SystemExit("no description for type " + kind)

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
        if options:
            if len(options) > INLINE_LIMIT:
                parts.append("<p>%d named values.%s</p>" % (len(options), link))
            else:
                parts.append("<p>Named values:%s</p>" % link)
                if row["t"] == "fourcc":
                    parts.append(para("Each number is the four characters read as a little-endian integer."))
                parts.append(option_table(options))
                parts.append(para("A number not in this table has no name in SkQE's list.", "note"))
        if bits is not None and (bits or kind):
            parts.append("<p>Flag bits:%s</p>" % link)
            if bits:
                parts.append(bit_table(bits))
            parts.append(unnamed_bits(bits, width))
        elif row["t"].startswith("flags"):
            parts.append(unnamed_bits([], bits_of(row["t"])))
        if other is not None:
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
        rows = [("Record type", '<a href="%sfields/%s/index.html">%s - %s</a>' % (up, rt, rt, esc(record_names()[rt]))),
                ("Subrecord", "<code>%s</code>" % esc(shown(sig)))]
        if sig == "Record Header":
            rows.append(("Present", "every record starts with it"))
        elif order:
            rows.append(("Always present", "yes" if any(o[3] for o in order) else "no"))
            positions = sorted({o[1] for o in order})
            rows.append(("Position%s in the Creation Kit's write order" % ("s" if len(positions) > 1 else ""),
                         ", ".join(map(str, positions))))
            groups = list(dict.fromkeys(o[2] for o in order if o[2]))
            if groups:
                rows.append(("Written as part of the group%s" % ("s" if len(groups) > 1 else ""),
                             esc(", ".join(groups))))
        else:
            rows.append(("Write order", "not listed in SkQE's write order"))
        if sig != "Record Header":
            rows.append(("Can repeat", "yes" if sub.get("multi") else "no"))
        if sub.get("strings"):
            rows.append(("Localized text table", esc(sub["strings"])))
        return table(["", ""], ["<tr><th>%s</th><td>%s</td></tr>" % (esc(a), b) for a, b in rows], "kv")

    def what(self, key, up):
        rt, sig = key.split(".", 1)
        display = self.subs[key].get("display")
        parts = []
        if sig == "Record Header":
            parts.append(para("The 24 bytes in front of every record: its type, data size, flags, FormID, version "
                              "control bytes and form version."))
        elif display:
            parts.append(para('SkQE\'s catalog names this subrecord "%s".' % display))
        else:
            parts.append(para("SkQE's catalog has no name for this subrecord."))
        links, targets = [], []
        for path, rows in self.leaves(key).items():
            if not any(r["t"] == "formid" for r in rows) or path == "Record Header.form_id":
                continue
            rules = collections.OrderedDict()
            for rule, place in self.leaf_checks(key, path):
                m = re.search(r"target_type\(v\) in \{([^}]*)\}", rule["expr"])
                if m:
                    found = tuple(re.findall(r"'([A-Z0-9_]{4})'", m.group(1)))
                    rules.setdefault(found, []).append((rule, place))
            for found, group in rules.items():
                kinds = ", ".join(found[:12]) + (" and %d more" % (len(found) - 12) if len(found) > 12 else "")
                for rule, place in group:
                    when = reference_condition(rows, rule["path"])
                    targets.append('<code>%s</code>: %s expects a record of type %s%s.' % (
                        esc(shown(path)), self.check_link(rule, place, up), kinds,
                        ", " + esc(when) if when else ""))
            links.append(shown(path) + (" (in some layouts only)" if any(r["t"] != "formid" for r in rows) else ""))
        if links:
            parts.append(para("It holds references to other records (FormIDs) in: %s." %
                              ", ".join(links)))
        if targets:
            parts.append(bullets(list(dict.fromkeys(targets))))
        described = (sig == "Record Header" or bool(targets)
                     or bool(display and display != sig and not NOT_A_NAME.match(display)))
        if not described:
            parts.append(para("Purpose not yet described.", "todo"))
            self.undescribed.append(key)
        return section("What it does", *parts)

    def layout_section(self, key):
        sub = self.subs[key]
        rows = []
        for r in sub["rows"]:
            cond = list(r["c"])
            if r["r"]:
                start = ""
                if r.get("a"):
                    start = (", which starts at +%d of each outer entry" if "[n]" in r["r"][:-3]
                             else ", which starts at byte %d") % r["a"]
                cond.insert(0, "in each entry of %s (%s)%s" % (shown(r["r"]), r.get("n", ""), start))
            offset = "varies" if r["o"] is None else ("+%d" % r["o"] if r["r"] else str(r["o"]))
            name = shown(r["p"]) if r["p"] else ""
            field = "<code>%s</code>" % esc(name) if r["p"] else ""
            if r["l"] and not name.endswith(r["l"]):
                field = (field + " " if field else "") + esc(r["l"])
            rows.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                offset, "varies" if r["s"] is None else r["s"], esc(r["t"]), field, esc("; ".join(cond))))
        note = ("Offsets and sizes are in bytes, from the start of the record header." if key.endswith("Record Header")
                else "Offsets and sizes are in bytes, from the start of the subrecord's data; +n counts from the "
                     "start of an entry of a list.")
        return section("Layout", para(note, "note"),
                       table(["Offset", "Size", "Stored as", "Field", "Condition"], rows, "layout"))

    def values_section(self, key, up):
        parts = []
        for path, rows in self.leaves(key).items():
            self.leaf_count += 1
            label = " / ".join(dict.fromkeys(r["l"] for r in rows if r["l"]))
            head = "<code>%s</code>" % esc(shown(path))
            if label and not shown(path).endswith(label):
                head += " " + esc(label)
            parts.append('<h3 id="%s">%s</h3>' % (anchor(path), head))
            variants = collections.OrderedDict()
            for r in rows:
                what, show = self.type_text(r)
                options, bits, word, kind = self.lists(key, r)
                signature = json.dumps([r["t"], options, bits, r.get("d")])
                variants.setdefault(signature, [r, []])[1].append("; ".join(r["c"]))
            for r, conditions in variants.values():
                what, show = self.type_text(r)
                text = what[0].upper() + what[1:]
                span = range_text(r["t"])
                if span:
                    text += ". Stored range: " + span
                text += "."
                when = [c for c in dict.fromkeys(conditions) if c]
                if when:
                    text = "%s: %s" % (" / ".join(when), text)
                    text = text[0].upper() + text[1:]
                parts.append(para(text))
                if show:
                    parts.append(para(show, "note"))
                if r.get("d"):
                    parts.append(para("Display form: %s. The stored value is unchanged." % display_words(r["d"]), "note"))
                tables = self.value_tables(key, r, up)
                if tables:
                    parts.append(tables)
            if key.endswith(".CTDA") and path == "CTDA.func_idx":
                parts.append('<p>The number names a condition function: see the <a href="%sfunctions/index.html">'
                             'list of condition functions</a> for the name of each number.</p>' % up)
            if (key, path) in FIELD_NOTES:
                parts.append(para(FIELD_NOTES[(key, path)], "note"))
            if any(self.value_link(key, r["p"]) for r in rows):
                parts.append(para(NEXT_RELEASE_NAMES, "note"))
            for e in self.evidence.get((key, path), []):
                if e["source"] in ("ck_dialog", "corpus"):
                    parts.append(evidence_line(e))
            checks = self.leaf_checks(key, path)
            if checks:
                parts.append("<p>Checks on this value: %s</p>" % ", ".join(
                    dict.fromkeys(self.check_link(r, p, up) for r, p in checks)))
        extra = self.accepted_section(key, up)
        if extra:
            parts.append(extra)
        if not parts:
            parts.append(para("This subrecord has no named values."))
        return section("Values", *parts)

    # ---- the values a check accepts ------------------------------------------------------

    def rule_row(self, key, rule, place):
        """The path a check judges, or None when the catalog does not give it a name of its own."""
        leaves = self.leaves(key)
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

    def accepted_section(self, key, up):
        blocks, seen = [], set()
        for rule, place in sorted(self.checks.get(key, []), key=lambda x: natural(self.codes[x[0]["id"]])):
            if rule["kind"] not in ("enum", "flags_known_bits") or key.endswith(".Record Header"):
                continue
            path = self.rule_row(key, rule, place)
            block = self.accepted_block(key, path, rule, place, up)
            if not block:
                continue
            body = re.sub(r"<p><a href=.*?</a> accepts", "", block, count=1)
            if (path, body) in seen:
                continue
            seen.add((path, body))
            where = "<p>Value <code>%s</code>:</p>" % esc(shown(path)) if path else ""
            blocks.append(where + block)
        if not blocks:
            return ""
        return "<h3>Values the checks accept</h3>\n" + "\n".join(blocks)

    def ck_section(self, key):
        items, dialog = [], False
        lists = [p for p in self.lists_of(key) if p not in self.leaves(key)]
        for path in [""] + lists + list(self.leaves(key)):
            found = [e for e in self.evidence.get((key, path), []) if e["source"] not in ("ck_dialog", "corpus")]
            if not path:
                found = self.evidence.get((key, ""), [])
            dialog = dialog or len(found) < len(self.evidence.get((key, path), []))
            for e in found:
                name = shown(path) if path else "The subrecord as a whole"
                if path in lists:
                    name += " (the list)"
                items.append('<li data-path="%s"><code>%s</code>: %s</li>' % (esc(path), esc(name), esc(sentence_of(e))))
        if not items:
            if dialog:
                text = "Only the editing window limits under Values are recorded for this field."
            elif key.endswith((".EDID", ".VMAD")):
                text = ('No test result for this record type is stated here. See <a href="../../../about/index.html">'
                        'About</a> for behaviour inferred from similar fields.')
                return section("What the Creation Kit does", "<p>%s</p>" % text)
            else:
                text = "Nothing has been recorded about what the Creation Kit does with this field."
            return section("What the Creation Kit does", para(text))
        return section("What the Creation Kit does", '<ul class="evidence">%s</ul>' % "".join(dict.fromkeys(items)))

    def checks_section(self, key, up):
        parts = []
        for heading, found in (("", self.checks.get(key, [])), ("Checks on other fields that also read this one:",
                                                                self.read_by.get(key, []))):
            if not found:
                continue
            seen = {}
            for rule, place in found:
                seen.setdefault(rule["id"], (rule, place))
            items = ["%s %s %s" % (self.check_link(r, p, up), badge(r["tier"], r["settled"]), esc(r["expect"]))
                     for r, p in sorted(seen.values(), key=lambda x: natural(self.codes[x[0]["id"]]))]
            if heading:
                parts.append(para(heading))
            parts.append(bullets(items))
        if not parts:
            parts.append(para("No check of SkQE names this field."))
        return section("Checks on this field", *parts)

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
            parts.append(para("The released SkQE 0.98 does not export the values of this subrecord. It lists that "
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
                parts.append(para("On the five base masters the released SkQE 0.98 printed nothing for: %s. That "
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
            parts.append(para("A database built by the released SkQE 0.98 has no column for this subrecord."))
        parts.append(para(PLACEHOLDERS + " " + SKQE_RELEASE_NOTE, "note"))
        return section("Read it with SkQE", *parts)

    def used_by(self, key, up):
        others = [k for k in self.same[key] if k != key]
        if not others:
            return section("Used by", para("No other record type has a subrecord with this layout and these values."))
        links = ", ".join('<a href="%s%s">%s</a>' % (up, field_url(*k.split(".", 1)), k.split(".", 1)[0])
                          for k in others)
        return section("Used by", "<p>The same subrecord, with the same layout and values, is in %d other record "
                                  "types: %s.</p>" % (len(others), links))

    # ---- pages -----------------------------------------------------------------------------

    def field_page(self, site, key):
        rt, sig = key.split(".", 1)
        rel = field_url(rt, sig)
        up = "../" * rel.count("/")
        display = self.subs[key].get("display") or ("record header" if sig == "Record Header" else "unnamed")
        title = "%s %s - %s" % (rt, shown(sig), display)
        body = ["<h1>%s</h1>" % esc(title), self.facts(key, up), self.what(key, up)]
        first = self.same[key][0]
        if first == key:
            body += [self.layout_section(key).replace("<section>", '<section id="data-type">', 1), self.values_section(key, up)]
        else:
            first_rt, first_sig = first.split(".", 1)
            target = up + field_url(first_rt, first_sig)
            items = []
            for path in self.leaves(key):
                self.leaf_count += 1
                label = self.leaves(key)[path][0]["l"]
                items.append('<li id="%s"><a href="%s#%s"><code>%s</code></a>%s</li>'
                             % (anchor(path), target, anchor(path), esc(shown(path)),
                                "" if not label or shown(path).endswith(label) else " " + esc(label)))
                for e in self.evidence.get((key, path), []):
                    if e["source"] in ("ck_dialog", "corpus"):
                        items[-1] = items[-1][:-5] + "<br>%s</li>" % esc(sentence_of(e))
                checks = self.leaf_checks(key, path)
                if checks:
                    items[-1] = items[-1][:-5] + " (checks: %s)</li>" % ", ".join(
                        dict.fromkeys(self.check_link(r, p, up) for r, p in checks))
            body.append(section("Layout and values", '<p>Same as <a href="%s">%s %s</a>, where they are described.</p>'
                                % (target, first_rt, esc(shown(first_sig))),
                                '<ul class="leaves">%s</ul>' % "".join(items) if items else "")
                        .replace("<section>", '<section id="data-type">', 1))
        body += [self.ck_section(key), self.checks_section(key, up), self.read_section(key), self.used_by(key, up),
                 report("%s %s" % (rt, shown(sig)), up)]
        site.page(rel, title, "\n".join(body), description="%s: layout, values and checks." % title)

    def type_page(self, site, rt, check_types):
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
            count = len({r["id"] for r, _ in self.checks.get(key, [])})
            always = "yes" if sig == "Record Header" or any(o[3] for o in found) else "no"
            rows.append('<tr><td>%s</td><td><a href="%s/index.html">%s</a></td><td>%s</td><td>%s</td><td>%s</td>'
                        '<td>%d</td></tr>' % (", ".join(map(str, sorted({o[1] for o in found}))), sig_slug(sig), esc(shown(sig)),
                                              esc(self.subs[key].get("display", "")), always,
                                              "yes" if self.subs[key].get("multi") else "no", count))
        body = ["<h1>%s - %s records</h1>" % (rt, esc(record_names()[rt])),
                para("The subrecords SkQE's catalog knows for this record type, in the order the Creation Kit writes "
                     "them; those without a position are not in SkQE's write order."),
                table(["Order", "Subrecord", "Name", "Always", "Repeats", "Checks"], rows, "subs")]
        if rt in check_types:
            body.append('<p><a href="%stypes/%s/index.html">All checks on %s records</a></p>' % (up, rt, rt))
        site.page("fields/%s/index.html" % rt, "%s - %s fields" % (rt, record_names()[rt]), "\n".join(body))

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
                users = sorted(self.kind_users.get((word, kind), ()))
                items = []
                for rt, path in users:
                    sig = re.split(r"[.\[]", path, maxsplit=1)[0]
                    if rt + "." + sig in self.subs:
                        leaf = path.replace("[]", "[n]")
                        items.append('<a href="%s%s#%s">%s %s</a>' % (up, field_url(rt, sig), anchor(leaf), rt,
                                                                     esc(shown(path))))
                if kind == "any__head":
                    none = ("No field page uses this list. A database built by the released SkQE 0.98 links it to "
                            "the flags column of its forms table.")
                else:
                    none = "No field in a database built by the released SkQE 0.98 is linked to this list."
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
            if self.picked("fs", key):
                self.field_entry(site, key)
            else:
                self.field_page(site, key)
        links = []
        names = record_names()
        for rt in sorted(self.types):
            if self.picked("rt", rt):
                self.type_entry(site, rt, check_types)
            else:
                self.type_page(site, rt, check_types)
            links.append('<li><a href="%s/index.html">%s - %s</a> <span>%d</span></li>'
                         % (rt, rt, esc(names[rt]), len(self.types[rt])))
        lists = ('<a href="../enums/index.html">Value lists</a> | <a href="../flags/index.html">Flag lists</a> '
                 '| <a href="../functions/index.html">Condition functions</a>')
        built = [s for s in load_datatypes() if self.has_datatype(s)]
        if self.pick is not None:
            self.pattern_page(site)
            for s in built:
                self.datatype_page(site, s)
            lists += ' | <a href="../patterns/index.html">Patterns</a>'
            lists += "".join(' | <a href="../datatypes/%s/index.html">%s data type</a>' % (s, s) for s in built)
        site.page("fields/index.html", "Record types",
                  "<h1>Record types</h1>\n%s\n<p>%s</p>\n<ul class=\"types named\">%s</ul>" % (
                      para("Every record type of SkQE's catalog, with the number of its field signatures."),
                      lists, "".join(links)))
        self.list_pages(site)
        self.function_pages(site)
        entries = []
        for rt in sorted(self.types):
            entries.append([rt, "fields/%s/index.html" % rt, names[rt], 0, "record type"])
        for key in sorted(self.subs):
            rt, sig = key.split(".", 1)
            values = " ".join(shown(p) for p in self.leaves(key))
            entries.append(["%s %s" % (rt, shown(sig)), field_url(rt, sig), key, 0,
                            "%s - %s %s" % (names[rt], self.subs[key].get("display", ""), values[:160])])
        for word, store in (("value list", "enums"), ("flag list", "flags")):
            entries += [[kind, "%s/%s/index.html" % (store, kind_slug(kind)), word, 0, word]
                        for kind in sorted(self.data[store])]
        entries += [[name, "functions/%d/index.html" % i, str(i), 0, "condition function"]
                    for i, name, _, _ in self.data["functions"]]
        site.write("assets/search-fields.js", "window.SKQE_FIELDS=" +
                   json.dumps(entries, separators=(",", ":"), ensure_ascii=True) + ";\n")

        def done(what, total):
            return total if self.pick == "all" else len(self.pick[what]) if self.pick else 0
        return {"field_pages_subrecord": len(self.subs), "field_pages_type": len(self.types),
                "enum_pages": len(self.data["enums"]), "flag_pages": len(self.data["flags"]),
                "function_pages": len(self.data["functions"]), "layouts": self.layouts,
                "leaf_anchors": self.leaf_count, "purpose_not_described": len(self.undescribed),
                "entries_field": done("fs", len(self.subs)), "entries_record": done("rt", len(self.types)),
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


def option_table(options):
    return table(["Number", "Name"], ["<tr><td>%d</td><td>%s</td></tr>" % (n, esc(t)) for n, t in options])


def bit_table(bits):
    return table(["Bit", "Mask", "Name"], ["<tr><td>%d</td><td>0x%X</td><td>%s</td></tr>" % (n, 1 << n, esc(t))
                                           for n, t in bits])


def unnamed_bits(bits, width):
    named = {n for n, _ in bits}
    rest = [n for n in range(width) if n not in named]
    if not rest:
        return ""
    groups = []
    for n in rest:
        if groups and n == groups[-1][1] + 1:
            groups[-1][1] = n
        else:
            groups.append([n, n])
    text = ", ".join(str(a) if a == b else "%d to %d" % (a, b) for a, b in groups)
    if len(rest) == 1:
        return para("Bit %s is not known to be used." % text, "unnamed")
    return para("Bits %s: not known to be used." % text, "unnamed")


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


def build(site, catalog, code_of, check_types, pick):
    from entries import Encyclopedia
    with open(os.path.join(ROOT, "data", "fields.json"), encoding="utf-8") as f:
        data = json.load(f)
    fields = Encyclopedia(data, catalog, code_of, os.path.join(ROOT, "data", "field_evidence_public.csv"), pick)
    return fields.build(site, check_types)
