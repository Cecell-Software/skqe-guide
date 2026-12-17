"""Turn a pattern of SkQE's catalog into a table of rows: where each value sits, how it is stored
and under which condition. Paths are written as SkQE writes them (SIG.name, SIG[1], SIG[n].name).

A row: {"o": offset or None, "s": size or None, "t": type, "p": path or "", "l": label, "c": [conditions],
"r": repeat path the offset counts from, "e": [[number, name]], "b": [[bit, name]], "d": display transform}
"""

import re

SIZES = {
    "uint8": 1, "int8": 1, "uint16": 2, "int16": 2, "uint32": 4, "int32": 4, "uint64": 8, "float32": 4,
    "formid": 4, "enum_uint8": 1, "enum_uint16": 2, "enum_uint32": 4, "bool": 1, "bool32": 4, "fourcc": 4,
    "hex_uint8": 1, "empty_marker": 0, "color_rgb": 3, "color_rgba": 4, "value_ref": 0, "float32_disp_rad2deg": 4,
    "float_rad2deg": 4, "float_default": 4, "float_default_rad2deg": 4, "float_color255": 4, "int32_div100": 4,
    "int16_div100": 2, "uint16_div65535": 2, "uint8_div100": 1, "uint16_div100": 2, "float32_div100": 4,
    "uint32_div100": 4,
}
VARIABLE = {"zstring", "lstring", "str8", "str16", "str32"}
WIDTH = {"uint8": 1, "uint16": 2, "uint32": 4}


def number(value):
    return int(value)


def size_of(node):
    """The fixed size of a node in bytes, or None."""
    if isinstance(node, str):
        if node in SIZES:
            return SIZES[node]
        if node in VARIABLE or node == "bytes":
            return None
        raise SystemExit("unknown type " + node)
    if isinstance(node, list):
        return total(size_of(x) for x in node)
    t = node["t"]
    if t == "seq":
        return total(size_of(x) for x in node["do"])
    if t == "scaled":
        return SIZES[node["read"]]
    if t in SIZES or t in VARIABLE:
        return size_of(t)
    if t == "bytes" or t == "skip":
        n = node.get("n")
        return n if isinstance(n, int) else None
    if t == "repeat":
        n = node.get("n")
        body = size_of(node["do"])
        return n * body if isinstance(n, int) and body is not None and "n_pfx" not in node else None
    if t == "union":
        sizes = {size_of(x) for x in arms(node)}
        return sizes.pop() if len(sizes) == 1 else None
    if t == "window":
        n = node.get("n")
        return n if isinstance(n, int) and "n_pfx" not in node else None
    if t in ("bitfield", "packed"):
        return WIDTH.get(node.get("size"), 4)
    if t == "opt":
        return None
    raise SystemExit("unknown node " + t)


def total(sizes):
    out = 0
    for s in sizes:
        if s is None:
            return None
        out += s
    return out


def arms(node):
    out = list(node.get("cases", {}).values())
    if "default" in node:
        out.append(node["default"])
    return out


def is_nothing(node):
    return isinstance(node, dict) and node.get("t") == "skip" and node.get("n") == 0


def ranges(values):
    values = sorted(values)
    out = []
    for v in values:
        if out and v == out[-1][1] + 1:
            out[-1][1] = v
        else:
            out.append([v, v])
    return ", ".join(str(a) if a == b else "%d to %d" % (a, b) for a, b in out)


def keys_text(keys):
    """The selector values of one union arm, as words."""
    numbers = []
    for k in keys:
        if ".." in k:
            lo, hi = k.split("..")
            numbers += range(int(lo), int(hi) + 1)
        elif k.lstrip("-").isdigit():
            numbers.append(int(k))
        else:
            return ", ".join('"%s"' % x for x in keys)
    if len(numbers) > 8:
        have = set(numbers)
        for bit in range(8):
            if have == {n for n in range(256) if n & (1 << bit)}:
                return "a value with bit 0x%X set" % (1 << bit)
    text = ranges(numbers)
    if text.count(",") > 11:
        return "one of %d listed values (%d to %d)" % (len(numbers), min(numbers), max(numbers))
    return text


def selector(on):
    fixed = {
        "$@FormVersion": "the record's form version", "$_remaining": "the number of bytes left",
        "$@RT": "the record type", "$@FSIG": "the subrecord signature", "$@PREV": "the subrecord just before this one",
        "$@EPFT": "the value of the EPFT subrecord", "$@EDID0": "the first letter of the editor ID",
        "$@ANAM": "the value of the ANAM subrecord before it", "$_peek_u8": "the next byte",
        "$_peek_u16": "the next 2 bytes", "$_peek_u32": "the next 4 bytes",
        "$@Localized": "whether the plugin is localized",
    }
    if on in fixed:
        return fixed[on]
    if on.startswith("$@LAST:"):
        return "the last of %s before this subrecord" % " or ".join(on[7:].split(","))
    if on.startswith("$_popcount_"):
        return "the number of bits set in " + on[11:]
    return on[1:]


def condition(what, text):
    if text.startswith("a value with bit"):
        return "when %s has bit %s set" % (what, text.split()[4])
    return "when %s is %s" % (what, text)


class Walker:
    def __init__(self, sig, names, report=False):
        self.rows = []
        self.sig = sig
        self.names = names
        self.report = report    # also note each row's path as the internal reports write it
        self.variables = {}     # name a pattern gives a value -> the field that holds it
        self.lists = {}         # report path of a list -> the list's paths

    def add(self, off, size, kind, path, ctx, label="", **extra):
        row = {"o": off, "s": size, "t": kind, "p": path, "l": label, "c": list(ctx["cond"]), "r": ctx["repeat"]}
        row.update({k: v for k, v in extra.items() if v})
        if self.report:
            row["rp"] = ctx["rp"]
        self.rows.append(row)

    def walk(self, node, off, path, ctx, label=""):
        if node in ("color_rgb", "color_rgba"):
            for i, name in enumerate(("red", "green", "blue", "alpha")[:size_of(node)]):
                self.add(None if off is None else off + i, 1, "uint8", "%s[%d]" % (path, i), ctx, name)
            return
        if isinstance(node, str):
            self.add(off, size_of(node), node, path, ctx, label)
            return
        if isinstance(node, list):
            self.seq(node, off, path, ctx, False)
            return
        t = node["t"]
        label = node.get("id") or label
        if "as" in node:
            self.variables[node["as"]] = path
        if t in ("color_rgb", "color_rgba"):
            self.walk(t, off, path, ctx, label)
            return
        if t == "seq":
            self.seq(node["do"], off, path, ctx, node.get("unwrap", False))
        elif t == "repeat":
            self.repeat(node, off, path, ctx, label)
        elif t == "union":
            self.union(node, off, path, ctx, label)
        elif t == "opt":
            self.walk(node["do"], off, path, dict(ctx, cond=ctx["cond"] + ["only if the subrecord is long enough"]), label)
        elif t == "skip":
            if node["n"] != 0:
                self.add(off, node["n"] if isinstance(node["n"], int) else None, "skipped", "", ctx, "not read")
        elif t == "window":
            if "n_pfx" in node:
                width = WIDTH[node["n_pfx"]]
                self.add(off, width, node["n_pfx"], "", ctx, "size of the block that follows")
                off = None if off is None else off + width
            self.walk(node["do"], off, path, ctx, label)
        elif t == "bitfield":
            bits = sorted([int(k), v] for k, v in node.get("bits", {}).items())
            self.add(off, size_of(node), "flags " + node.get("size", "uint32"), path, ctx, label, b=bits)
        elif t == "packed":
            self.packed(node, off, path, ctx, label)
        elif t == "scaled":
            divisor, shift = node.get("divisor", 1), node.get("offset", 0)
            text = "SkQE shows (stored - %s) / %s" % (shift, divisor) if shift else "SkQE shows stored / %s" % divisor
            self.add(off, size_of(node), node["read"], path, ctx, label, d=text)
        elif t == "bytes":
            self.add(off, size_of(node), "bytes", path, ctx, label)
        else:
            enum = sorted(([int(k), v] for k, v in node.get("enum", {}).items()), key=lambda x: x[0])
            self.add(off, size_of(node), t, path, ctx, label, e=enum, d=node.get("disp", ""))

    def field_of(self, name):
        """The field a pattern's variable stands for, with the variable's name where the path does not say it."""
        if name.startswith("_popcount_"):
            return "the number of bits set in " + self.field_of(name[10:])
        field = self.variables.get(name, name)
        if field != name and not field.endswith("." + name):
            field = "%s (%s)" % (field, name)
        return field

    def child(self, path, name, index):
        if name:
            return path + "." + name
        return "%s[%d]" % (path, index)

    def seq(self, items, off, path, ctx, unwrap):
        spliced = lambda x: isinstance(x, dict) and x.get("t") == "packed" and "id" not in x
        ident = lambda x: x.get("id") if isinstance(x, dict) else None
        results = [x for x in items if not (isinstance(x, dict) and x.get("t") == "skip")]
        labeled = any(ident(x) or spliced(x) for x in results)
        passthrough = not labeled and unwrap and len(results) == 1
        tuple_names = self.names.get(path[len(self.sig):].replace("[n]", "[]"), [])
        index = 0
        outer = ctx
        for position, item in enumerate(items):
            own = ident(item)
            container = isinstance(item, dict) and item.get("t") in ("seq", "repeat", "opt", "union", "window",
                                                                     "packed")
            if not (container and not own):
                part = own or "[%d]" % position
                ctx = dict(outer, rp=outer["rp"] + ("." if outer["rp"] else "") + part)
            else:
                ctx = outer
            if isinstance(item, dict) and item.get("t") == "skip":
                self.walk(item, off, path, ctx)
            elif spliced(item):
                self.packed(item, off, path, ctx, "")
                index += len(item["do"])
            else:
                name, label = ident(item), ""
                if passthrough:
                    child = path
                elif labeled:
                    child = self.child(path, name or "_%d" % index, index)
                else:
                    child = "%s[%d]" % (path, index)
                    label = tuple_names[index] if index < len(tuple_names) else ""
                self.walk(item, off, child, ctx, label or (name or ""))
                index += 1
            size = size_of(item)
            off = None if off is None or size is None else off + size

    def repeat(self, node, off, path, ctx, label):
        n = node.get("n")
        first = off
        if "n_pfx" in node:
            width = WIDTH[node["n_pfx"]]
            self.add(off, width, node["n_pfx"], "", ctx, "number of entries that follow")
            how = "as many as that count says"
        elif isinstance(n, int):
            how = "%d entries" % n
        elif n:
            how = "as many as %s says" % self.field_of(n.lstrip("$"))
        else:
            how = "entries to the end of the subrecord"
        if "n_pfx" in node and first is not None:
            first += WIDTH[node["n_pfx"]]
        rp = ctx["rp"] + "[]"
        self.lists.setdefault(rp.replace(".[", "["), set()).add(path + "[n]")
        inner = dict(ctx, repeat=path + "[n]", cond=ctx["cond"], rp=rp)
        start = len(self.rows)
        self.walk(node["do"], 0, path + "[n]", inner, label)
        for row in self.rows[start:]:
            row.setdefault("n", how)
            if first:
                row.setdefault("a", first)

    def union(self, node, off, path, ctx, label):
        on = node["on"]
        what = selector(on)
        if on[:1] == "$" and on[1:] in self.variables:
            what = self.field_of(on[1:])
        elif on.startswith("$_popcount_"):
            what = self.field_of(on[1:])
        if "mask" in node:
            what = "%s with only the bits 0x%X kept" % (what, node["mask"])
        groups = []
        for key, arm in node.get("cases", {}).items():
            for g in groups:
                if g[0] == arm:
                    g[1].append(key)
                    break
            else:
                groups.append([arm, [key]])
        others = []
        for arm, keys in groups:
            text = keys_text(keys)
            others.append(text)
            if not is_nothing(arm):
                cond = condition(what, text)
                self.walk(arm, off, path, dict(ctx, cond=ctx["cond"] + [cond]), label)
        if "default" in node and not is_nothing(node["default"]):
            if groups:
                listed = ", ".join(others)
                cond = ("when %s is not %s" % (what, listed) if len(listed) <= 90
                        else "when %s is none of the values above" % what)
                ctx = dict(ctx, cond=ctx["cond"] + [cond])
            self.walk(node["default"], off, path, ctx, label)

    def packed(self, node, off, path, ctx, label):
        width = WIDTH.get(node.get("size"), 4)
        own = "id" in node
        self.add(off, width, "packed " + node.get("size", "uint32"), path if own else "", ctx,
                 label or "bit fields in one integer")
        used = 0
        for member in node["do"]:
            inside = dict(ctx, rp=ctx["rp"] + ("." if ctx["rp"] else "") + member["id"])
            if "as" in member:
                self.variables[member["as"]] = path + "." + member["id"]
            lo, _, hi = str(member["bits"]).partition("-")
            used |= ((1 << (int(hi or lo) + 1)) - 1) & ~((1 << int(lo)) - 1)
            bits = str(member["bits"])
            self.add(off, width, "%s, bit%s %s" % (member.get("t", "uint"), "s" if "-" in bits else "", bits),
                     path + "." + member["id"], inside, member["id"], d=member.get("disp", ""))
        if used != (1 << (8 * width)) - 1:
            self.add(off, width, "uint%d, bits no name covers" % (8 * width), path + "._unnamed_bits", ctx,
                     "bits not named")


CONDITION = re.compile(r"when (.*?) is (not )?(-?\d+)$")


def reachable(conditions):
    """False for conditions that cannot hold together: one value is K and is not K, or is two numbers."""
    equal, unequal = {}, set()
    for text in conditions:
        m = CONDITION.match(text)
        if not m:
            continue
        what, value = m.group(1), m.group(3)
        if m.group(2):
            unequal.add((what, value))
        elif equal.setdefault(what, value) != value:
            return False
    return not any(equal.get(what) == value for what, value in unequal)


def layout(pattern, sig, names, report=False):
    walker = Walker(sig, names, report)
    ctx = {"cond": [], "repeat": "", "rp": ""}
    if isinstance(pattern, str) and pattern[:1] in "[{\"":
        import json
        pattern = json.loads(pattern)
    walker.walk(pattern, 0, sig, ctx)
    # arms no record can reach are not shown, and a condition is said once
    walker.rows = [r for r in walker.rows if reachable(r["c"])]
    for row in walker.rows:
        row["c"] = list(dict.fromkeys(row["c"]))
    if not walker.rows:
        walker.add(0, 0, "empty_marker", sig, ctx)
    return (walker.rows, walker.lists) if report else walker.rows
