"""What the five base masters hold: the stated limits of a built site, counted against a database, and what
SkQE's check, presence of subrecords and record header flags show. Shared by extract_base.py, which writes
data/base_masters.json, and check_pages.py, which compares a built site with the masters themselves."""
import collections
import html
import json
import os
import re
import sqlite3
import subprocess

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
MASTERS = ["Skyrim.esm", "Update.esm", "Dawnguard.esm", "HearthFires.esm", "Dragonborn.esm"]
FEW = 5             # a statement the base masters break in more records than this says so
NUM = r"-?\d+(?:\.\d+)?(?:e-?\d+)?"
INTERVALS = [
    (re.compile(r"^(?:-1 \((?:also written 0xFFFFFFFF|none)\) or )?from (%s) to (%s)$" % (NUM, NUM)),
     lambda m: (float(m.group(1)), float(m.group(2)), False)),
    (re.compile(r"^(%s) or more$" % NUM), lambda m: (float(m.group(1)), None, False)),
    (re.compile(r"^(%s) or less$" % NUM), lambda m: (None, float(m.group(1)), False)),
    (re.compile(r"^above (%s)$" % NUM), lambda m: (float(m.group(1)), None, True)),
]
PLACED = ("REFR", "ACHR", "PARW", "PBAR", "PBEA", "PCON", "PFLA", "PGRE", "PHZD", "PMIS")
# bytes SkQE's catalog links to a flag list although they hold a number: (subrecord, path)
NOT_FLAGS = (("ARMA.DNAM", "DNAM.weight_slider_male"), ("ARMA.DNAM", "DNAM.weight_slider_female"))
# a value that is read another way in some records: (record type, path) -> (the other column, its bit)
OTHER_READING = {("BOOK", "DATA.teaches"): ("data_flags", 4)}


def slug(sig):
    if sig == "Record Header":
        return "Record-Header"
    return "".join(c if c.isalnum() or c == "_" else "x%02X" % ord(c) for c in sig)


def shown(sig):
    return "".join(c if 32 <= ord(c) < 127 else "\\x%02X" % ord(c) for c in sig)


def fields_data():
    with open(os.path.join(ROOT, "data", "fields.json"), encoding="utf-8") as f:
        return json.load(f)


def field_page(site, key):
    rt, sig = key.split(".", 1)
    with open(os.path.join(site, "fields", rt, slug(sig), "index.html"), encoding="utf-8") as f:
        return f.read()


def valid_blocks(text):
    """(path or "", the block's HTML) of each part of the Valid Data section."""
    valid = re.search(r'<section id="valid-data">(.*?)</section>', text, re.S)
    out = []
    for number, block in enumerate(re.split(r"<h3 ", valid.group(1)) if valid else []):
        path = ""
        if number:
            head = re.match(r'id="[^"]*"><code>([^<]*)</code>', block)
            path = html.unescape(head.group(1)) if head else ""
        out.append((path, block))
    return out


def stated_limits(block):
    """(what, words) of every numeric range a block states in its limit paragraphs."""
    out = []
    for attrs, body in re.findall(r'<p class="limit"([^>]*)>(.*?)</p>', block, re.S):
        what = re.search(r'data-what="([^"]*)"', attrs)
        for words in re.findall(r"<strong>(.*?)</strong>", body):
            out.append((what.group(1) if what else "", html.unescape(words)))
    return out


def interval(words):
    for pattern, make in INTERVALS:
        m = pattern.match(words)
        if m:
            return make(m)
    return None


class Database:
    def __init__(self, path, data=None):
        self.db = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True)
        self.data = data or fields_data()
        names = [r[0] for r in self.db.execute("select name from plugins order by plugin_no")]
        # SkyrimSE.exe: the forms the game itself defines, which skqe adds to every database
        if [n for n in names if n != "SkyrimSE.exe"] != MASTERS:
            raise SystemExit("the database must hold the five base masters and no other plugin: %s" % names)
        self.cache = {}

    def column(self, key, path):
        """(table, column) of a value in a database built by the released skqe, or None."""
        rt = key.split(".", 1)[0]
        columns = self.data["columns"]
        plain = path.replace("[n]", "[]")
        found = columns.get(rt + "." + plain)
        if found is None and plain.endswith(".flags"):
            found = columns.get(rt + "." + plain[:-6])
        return (found[0], found[1]) if found else None

    def outside(self, key, path, words):
        """{"outside": n, "total": n, and for a placed reference's position "exterior" and "interior" pairs}, or
        None when the range or the value cannot be counted."""
        rt = key.split(".", 1)[0]
        span, column = interval(words), self.column(key, path)
        if span is not None and column is None and "[n]" in path:
            return self.outside_list(key, path, words)
        only = ""
        if path == "Record Header.form_version" and rt != "TES4":
            column, only = ("forms", "form_version"), " and t.plugin_no < 5 and t.type = '%s'" % rt
        if span is None or column is None:
            return None
        lo, hi, strict = span
        table, name = column
        bad = []
        # a stored float32 is the nearest one to the limit, which may lie a little beyond it
        if lo is not None:
            bad.append('t."%s" %s %r' % (name, "<=" if strict else "<", lo if strict else lo - abs(lo) * 1e-6))
        if hi is not None:
            bad.append('t."%s" > %r' % (name, hi + abs(hi) * 1e-6))
        if words.startswith("-1 ("):
            bad = ['(%s) and t."%s" not in (-1, 4294967295)' % (" or ".join(bad), name)]
        where = 't."%s" is not null and typeof(t."%s") in (\'integer\', \'real\')' % (name, name)
        other = OTHER_READING.get((rt, path))
        if other:
            where += ' and not (t."%s" & %d)' % other
        where += only
        source = '"%s" t' % table
        count = "count(*), coalesce(sum(%s), 0)" % " or ".join("(%s)" % b for b in bad)
        if rt in PLACED and path in ("DATA.pos_x", "DATA.pos_y", "DATA.pos_z"):
            rows = self.db.execute(
                "select c.interior, %s from %s join forms f on f.form_key = t.form_key and f.plugin_no = "
                "t.plugin_no join (select form_key, max(data_flags & 1) as interior from cell group by form_key) c "
                "on c.form_key = f.parent_key where %s group by c.interior" % (count, source, where)).fetchall()
            split = {inside: [n, total] for inside, total, n in rows}
            out = {"exterior": split.get(0, [0, 0]), "interior": split.get(1, [0, 0])}
            out["outside"] = out["exterior"][0] + out["interior"][0]
            out["total"] = out["exterior"][1] + out["interior"][1]
            return out
        total, n = self.db.execute("select %s from %s where %s" % (count, source, where)).fetchone()
        out = {"outside": n, "total": total}
        if n:
            low, high = self.db.execute('select min(t."%s"), max(t."%s") from %s where %s and (%s)'
                                        % (name, name, source, where, " or ".join(bad))).fetchone()
            if low == high:
                out["one"] = low
        return out

    def outside_list(self, key, path, words):
        """outside() for a value inside a list, which the database holds as JSON in one column."""
        lo, hi, strict = interval(words)
        head, _, rest = path.partition("[n]")
        column = self.column(key, head)
        if column is None or "[n]" in rest:
            return None
        table, name = column
        total, bad = 0, []
        for (text,) in self.db.execute('select "%s" from "%s" where "%s" is not null' % (name, table, name)):
            for item in json.loads(text):
                value = item.get(rest[1:]) if rest else item
                if not isinstance(value, (int, float)):
                    continue
                total += 1
                if words.startswith("-1 (") and value == -1:
                    continue
                if ((lo is not None and (value <= lo if strict else value < lo - abs(lo) * 1e-6))
                        or (hi is not None and value > hi + abs(hi) * 1e-6)):
                    bad.append(value)
        out = {"outside": len(bad), "total": total}
        if bad and min(bad) == max(bad):
            out["one"] = bad[0]
        return out

    def values_of(self, key, path):
        """{stored value: number of records} of one value in the five base masters."""
        table, name = self.column(key, path)
        return {str(v): n for v, n in self.db.execute(
            'select "%s", count(*) from "%s" where "%s" is not null group by 1' % (name, table, name))}

    def references(self):
        """"RT.SIG|path" -> {record type: number of references} in the five base masters. Where the database does
        not tell which of several values of a path a reference came from, the path is left empty."""
        flat = lambda p: re.sub(r"\[[^\]]*\]", "", p)
        paths = collections.defaultdict(list)       # (record type, path without indexes) -> [(sig, path)]
        for key, sub in self.data["subs"].items():
            rt, sig = key.split(".", 1)
            if sig == "Record Header":
                continue
            if sig == "VMAD":
                paths[(rt, "VMAD")].append((sig, ""))
                continue
            for p in dict.fromkeys(r["p"] for r in sub["rows"] if r["t"] == "formid" and r["p"]):
                paths[(rt, flat(p))].append((sig, p))
        out = collections.defaultdict(collections.Counter)
        for rt, path, target, n in self.db.execute(
                "select p.type, p.path, t.type, count(*) from form_refs r join ref_paths p on p.path_id = r.path_id "
                "join forms t on t.form_key = r.ref_key and t.is_winner = 1 where r.plugin_no < 5 group by 1, 2, 3"):
            found = paths.get((rt, flat(path)), [])
            sigs = dict.fromkeys(sig for sig, _ in found)
            for sig in sigs:
                own = [p for s, p in found if s == sig]
                out["%s.%s|%s" % (rt, sig, own[0] if len(own) == 1 else "")][target] += n
        return {k: dict(v) for k, v in out.items()}

    def bits_set(self, key, path, width):
        """{bit: number of values that set it}, or None when the database has no column for the value."""
        rt = key.split(".", 1)[0]
        if path == "Record Header.flags":
            if rt == "TES4":
                source = ("plugins", "flags", "plugin_no < 5")
            else:
                source = ("forms", "flags", "plugin_no < 5 and type = '%s'" % rt)
        else:
            column = self.column(key, path)
            if column is None:
                return None
            source = (column[0], column[1], '"%s" is not null and typeof("%s") = \'integer\'' % (column[1], column[1]))
        if source not in self.cache:
            table, name, where = source
            sums = ", ".join('sum(("%s" >> %d) & 1)' % (name, n) for n in range(64))
            row = self.db.execute('select %s from "%s" where %s' % (sums, table, where)).fetchone()
            self.cache[source] = [x or 0 for x in row]
        return {n: c for n, c in enumerate(self.cache[source][:width]) if c}


def run(args):
    p = subprocess.run(args, capture_output=True)
    if p.returncode not in (0, 1) or not p.stdout:
        raise SystemExit("%s failed: %s" % (os.path.basename(args[0]), p.stderr.decode("utf-8", "replace")[:300]))
    return p.stdout.decode("utf-8", "replace")


def presence(skqe, data_folder, database):
    """("RT.SIG" -> [records that lack it, records], record type -> records), over the five base masters.
    Deleted records are not counted."""
    totals, have = collections.Counter(), collections.Counter()
    deleted = collections.defaultdict(list)
    for no, rt, object_id in database.db.execute(
            "select f.plugin_no, f.type, p.name || ':' || printf('%06X', f.form_key & 16777215) from forms f "
            "join plugins p on p.plugin_no = f.form_key >> 24 where f.flags & 32 and f.plugin_no < 5"):
        deleted[(MASTERS[no], rt)].append(object_id)
    for master in MASTERS:
        path = os.path.join(data_folder, master)
        types = json.loads(run([skqe, "info", path, "--json"]))["records_by_type"]
        types["TES4"] = 1
        for rt, n in types.items():
            totals[rt] += n
            for line in run([skqe, "fields", path, rt]).splitlines():
                m = re.match(r"^  (\S.{3}?)  \(in (\d+)\)\s*$", line)
                if m:
                    have[rt + "." + shown(m.group(1))] += int(m.group(2))
            # a deleted record is left out of both counts
            forms = deleted.get((master, rt))
            if forms:
                sigs = [k.split(".", 1)[1] for k in have if k.startswith(rt + ".")]
                totals[rt] -= len(forms)
                if sigs:
                    rows = json.loads(run([skqe, "export", path, "--type", rt, "--form", ",".join(forms),
                                           "--fields", ",".join(sigs), "--json"]))
                    for row in rows:
                        for sig in sigs:
                            if row["fields"].get(sig) not in (None, "", []):
                                have[rt + "." + sig] -= 1
    out = {}
    for key in database.data["subs"]:
        rt, sig = key.split(".", 1)
        if sig != "Record Header":
            out[key] = [max(totals[rt] - have[rt + "." + shown(sig)], 0), totals[rt]]
    return out, dict(totals)


def check_findings(skqew, data_folder):
    """"code|RT|SIG" -> how many values SkQE's check reports in the five base masters, each checked alone."""
    out = collections.Counter()
    for master in MASTERS:
        text = run([skqew, "check", os.path.join(data_folder, master), "--data", data_folder, "--validation", "info",
                    "--no-journal", "--json"])
        for f in json.loads(text)["findings"]:
            sig = f.get("field", "")
            sig = "Record Header" if sig.startswith("Record Header") else re.split(r"[.\[]", sig)[0]
            out["%s|%s|%s" % (f["code"], f.get("type", ""), sig)] += 1
    return dict(out)
