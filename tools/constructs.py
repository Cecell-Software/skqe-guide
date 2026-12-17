"""The words of SkQE's pattern language: which constructs a pattern uses. Shared by extract_examples.py, which
finds a real record for each, and the site build, which explains each. A construct the catalog uses and
content/constructs.json does not explain stops the build."""
import json

SELECTORS = ("$_remaining", "$_peek_u8", "$_peek_u16", "$_peek_u32", "$@FormVersion", "$@RT", "$@FSIG",
             "$@PREV", "$@EPFT", "$@EDID0", "$@ANAM", "$@Localized")


def decode(pattern):
    if isinstance(pattern, str) and pattern[:1] in '[{"':
        return json.loads(pattern)
    return pattern


def walk(node, found, nested=False):
    """found: construct -> True while every use seen is inside a union, list or optional tail."""
    def add(token):
        found[token] = found.get(token, True) and nested
    if isinstance(node, str):
        add("type:" + node)
        return
    if isinstance(node, list):
        add("array")
        for x in node:
            walk(x, found, nested)
        return
    if "bits" in node and "t" not in node:
        return
    kind = node["t"]
    add("type:" + kind)
    if "id" in node:
        add("key:id")
    for key in ("as", "disp", "enum", "bits", "aliases", "mask", "unwrap", "note"):
        if key in node:
            add("key:" + key)
    if kind == "union":
        on = node["on"]
        if on in SELECTORS:
            add("on:" + on)
        elif on.startswith("$@LAST:"):
            add("on:$@LAST")
        elif on.startswith("$_popcount_"):
            add("on:$_popcount")
        else:
            add("on:$name")
        if any(".." in k for k in node.get("cases", {})):
            add("union:range")
        if "default" in node:
            add("union:default")
        for arm in list(node.get("cases", {}).values()) + ([node["default"]] if "default" in node else []):
            walk(arm, found, True)
        return
    if kind == "repeat":
        n = node.get("n")
        add("repeat:prefix" if "n_pfx" in node else "repeat:number" if isinstance(n, int)
            else "repeat:field" if n else "repeat:end")
        walk(node["do"], found, True)
        return
    if kind == "packed":
        for member in node["do"]:
            if "t" in member:
                add("type:" + member["t"])
        return
    if "do" in node:
        walk(node["do"], found, nested or kind == "opt")


def constructs(patterns):
    """construct -> [(nested, length, record type.signature)], best examples first."""
    out = {}
    for key, pattern in patterns.items():
        if key.startswith("_"):
            continue
        node = decode(pattern)
        found = {}
        walk(node, found)
        for token, nested in found.items():
            out.setdefault(token, []).append((nested, len(json.dumps(node)), key))
    for uses in out.values():
        uses.sort()
    return out
