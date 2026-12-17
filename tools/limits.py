"""The limits of one value, from the checks and from what the Creation Kit was found to do, so that each
range is written once, with everyone that applies it."""
import collections
import hashlib
import html
import re

NUM = r"-?\d+(?:\.\d+)?(?:e-?\d+)?"
EXPECT = re.compile(r"^(?:it|the [a-z ]+?) must be (?P<special>-1 or 0xFFFFFFFF or )?"
                    r"(?P<marker>the largest float \(the \"none\" marker\) or )?"
                    r"(?:from (?P<lo>%s) to (?P<hi>%s)|at least (?P<min>%s)|at most (?P<max>%s)|less than (?P<below>\d+))"
                    r"(?P<whole> and be a whole number)?$" % (NUM, NUM, NUM, NUM))
RANGE = r"(?:from (?P<lo>%s) to (?P<hi>%s)|(?P<min>%s) or more|(?P<max>%s) or less)" % (NUM, NUM, NUM, NUM)
# the Creation Kit's sentences that give a range (converter wording)
LOAD = re.compile(r"(?P<lead>.*?)When the Creation Kit 1\.7\.99 loads a plugin, it (?P<verb>.*?) (?:for )?some values "
                  r"of this field\. (?:Recorded limits of its load test: %s\. A value outside them is reported or "
                  r"changed\.|The values it takes without doing so are %s\.)$"
                  % (RANGE, re.sub(r"\?P<(\w+)>", r"?P<\g<1>2>", RANGE)))
WINDOW = re.compile(r"(?P<lead>.*?)The Creation Kit's editing window for this record takes values %s"
                    r"(?P<off>, or -1 \(none\))? \((?P<how>as stored in the plugin|in the units SkQE shows: [^()]*"
                    r"|as angles; the plugin stores radians|radians as stored; [^()]*|as stored in the plugin: [^()]*)\)"
                    r"(?P<tail> and [a-z ]+ outside it)?\.(?: Its entry [^.]*\.| With its box off[^.]*\.)?$"
                    % RANGE)
# the load warnings that keep the value: a range for references of interior cells, or a lower bound
WARNS_INSIDE = re.compile(r"(?P<lead>.*?)When the Creation Kit 1\.7\.99 loads a plugin, it logs a warning for a reference "
                          r"in an interior cell with this value outside (?P<lo>%s) to (?P<hi>%s); the value is kept\.$"
                          % (NUM, NUM))
WARNS_LOW = re.compile(r"(?P<lead>.*?)When the Creation Kit 1\.7\.99 loads a plugin, it logs a warning for a value of "
                       r"(?P<low>%s) or less, for a reference in an exterior or interior cell; the value is kept\.$" % NUM)
ENUM_SET = re.compile(r"^v in \{([\d, ]+)\}$")


def mark(sentence):
    """A short name for an evidence sentence, so that the check can see that it is represented."""
    return hashlib.sha1(sentence.encode("utf-8")).hexdigest()[:10]


def number(text):
    return float(text)


def span(groups, suffix=""):
    """(key, words) of the range a match holds."""
    lo, hi = groups.get("lo" + suffix), groups.get("hi" + suffix)
    low, high = groups.get("min" + suffix), groups.get("max" + suffix)
    if lo is not None:
        return (number(lo), number(hi)), "from %s to %s" % (lo, hi)
    if low is not None:
        return (number(low), None), "%s or more" % low
    if high is not None:
        return (None, number(high)), "%s or less" % high
    return None


def of_rule(rule, expect, unsigned, has_table):
    """(key, words, what the check asks besides) of the range a check accepts, or None when the check is not a
    plain range.
    has_table: the accepted values are named in a table, so a choice alone gives no range."""
    m = EXPECT.match(expect)
    if m:
        groups = m.groupdict()
        if groups["below"] is not None:
            if not unsigned:
                return None
            groups["lo"], groups["hi"] = "0", str(int(groups["below"]) - 1)
        key, words = span(groups)
        besides = []
        if groups["marker"]:
            besides.append('also takes the largest float, the "none" marker')
        if groups["whole"]:
            besides.append("takes whole numbers only")
        besides = " and ".join(besides)
        if groups["special"]:
            return (key, "-1"), "-1 (also written 0xFFFFFFFF) or " + words, besides
        return (key, ""), words, besides
    m = ENUM_SET.match(rule["expr"])
    if m:
        values = sorted(int(x) for x in m.group(1).split(","))
        if len(values) > 1 and values == list(range(values[0], values[-1] + 1)):
            return ((float(values[0]), float(values[-1])), ""), "from %d to %d" % (values[0], values[-1]), ""
    return None


def of_evidence(row):
    """(key, words, who) of the range an evidence row records, or None."""
    text = row["sentence"]
    m, low = WARNS_INSIDE.match(text), WARNS_LOW.match(text)
    if m:
        groups = m.groupdict()
        found = span(groups)
        who = ("the Creation Kit when it loads a plugin (logs a warning for a reference in an interior cell outside "
               "them; the value is kept)")
    elif low:
        groups = low.groupdict()
        found = (number(groups["low"]), None), "above %s" % groups["low"]
        who = "the Creation Kit when it loads a plugin (logs a warning at or below it; the value is kept)"
    elif LOAD.match(text):
        m = LOAD.match(text)
        groups = m.groupdict()
        found = span(groups) or span(groups, "2")
        verb = {"replaces or limits": "replaces or limits other values",
                "logs a warning": "logs a warning for other values"}.get(groups["verb"], "rejects other values")
        if "Recorded limits" in text:
            verb = "reports or changes other values"
        who = "the Creation Kit when it loads a plugin (%s)" % verb
    else:
        m = WINDOW.match(text)
        if not m:
            return None
        groups = m.groupdict()
        found = span(groups)
        tail = {" and changes an entry outside it": ", which changes an entry outside them",
                " and does not accept an entry outside it": ", which does not accept an entry outside them",
                None: ""}[groups["tail"]]
        who = "the Creation Kit's editing window" + tail
        if groups["how"] != "as stored in the plugin":
            who += " (%s)" % groups["how"]
        if groups["off"]:
            found = found[0], "-1 (none) or " + found[1]
    conditions = []
    if row["conditional"] == "yes":
        conditions.append("in some records, depending on other values or settings")
    lead = groups["lead"].strip().rstrip(":")
    if lead:
        conditions.append(lead[0].lower() + lead[1:])
    if conditions:
        who += " (%s)" % "; ".join(conditions)
    return (found[0], ""), found[1], who


def paragraph(found, what=""):
    """found: (key, words, who as HTML, evidence sentence or None). One statement for one value."""
    groups = collections.OrderedDict()
    for key, words, who, sentence in found:
        group = groups.setdefault(key, [words, [], []])
        if who not in group[1]:
            group[1].append(who)
        if sentence:
            group[2].append(mark(sentence))
    if not groups:
        return ""
    marks = " ".join(m for g in groups.values() for m in g[2])
    attribute = ' data-ev="%s"' % marks if marks else ""
    name = ""
    if what:
        attribute += ' data-what="%s"' % html.escape(what)
        name = "%s. " % html.escape(what)
    each = ["<strong>%s</strong> for %s" % (html.escape(words), " and ".join(who)) for words, who, _ in groups.values()]
    if len(each) == 1:
        return '<p class="limit"%s>%sLimit: %s.</p>' % (attribute, name, each[0])
    return '<p class="limit"%s>%sThe limits differ with who applies them: %s.</p>' % (attribute, name, "; ".join(each))
